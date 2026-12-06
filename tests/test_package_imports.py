"""
패키지 루트의 지연 import (B-10)와 `run.py` 의 import 경로 (A 3-8) 회귀 테스트.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

import opt_portfolio

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"

#: 팩터 엔진·TAA 를 import 할 때 실리면 안 되는 레거시 VAA 쪽 모듈.
LEGACY_MODULES = (
    "yfinance",
    "matplotlib",
    "matplotlib.pyplot",
    "opt_portfolio.core",
    "opt_portfolio.core.cache",
    "opt_portfolio.strategies",
    "opt_portfolio.strategies.vaa",
    "opt_portfolio.analysis.backtest",
)

PUBLIC_NAMES = {
    "DataCache": "opt_portfolio.core.cache",
    "get_cache": "opt_portfolio.core.cache",
    "Portfolio": "opt_portfolio.core.portfolio",
    "VAAStrategy": "opt_portfolio.strategies.vaa",
    "MomentumAnalyzer": "opt_portfolio.strategies.momentum",
    "BacktestEngine": "opt_portfolio.analysis.backtest",
    "RiskAnalyzer": "opt_portfolio.analysis.risk",
}


def _loaded_after_import(*modules: str) -> list[str]:
    """새 인터프리터에서 `modules` 를 import 한 뒤 실린 레거시 모듈 목록을 돌려준다.

    pytest 프로세스는 이미 모든 것을 import 했으므로 하위 프로세스로 잰다. `PYTHONPATH`
    맨 앞에 이 체크아웃의 `src/` 를 둬서 설치본이 아니라 지금 코드를 검사한다.

    Args:
        modules: 차례로 import 할 모듈 이름.

    Returns:
        `LEGACY_MODULES` 중 실린 것(순서 유지). 없으면 빈 리스트.
    """
    code = "\n".join(
        [
            "import sys",
            *(f"import {m}" for m in modules),
            f"print(','.join(m for m in {LEGACY_MODULES!r} if m in sys.modules))",
        ]
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(SRC_DIR), env.get("PYTHONPATH")]))
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
        timeout=300,
    )
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout.strip()
    return out.split(",") if out else []


class TestLazyRoot:
    """B-10: `import opt_portfolio.factor` 가 구 VAA·yfinance·pyplot 을 싣지 않는다."""

    def test_factor_import_does_not_load_legacy(self) -> None:
        # 예전 `__init__.py` 는 여기서 yfinance·matplotlib.pyplot·구 VAA 전체를 실었다
        assert _loaded_after_import("opt_portfolio.factor") == []

    def test_factor_cli_and_taa_do_not_load_legacy(self) -> None:
        loaded = _loaded_after_import("opt_portfolio.factor.cli", "opt_portfolio.taa.evaluate")
        assert loaded == []

    def test_root_import_alone_is_light(self) -> None:
        assert _loaded_after_import("opt_portfolio") == []

    @pytest.mark.parametrize(("name", "module"), sorted(PUBLIC_NAMES.items()))
    def test_public_names_still_importable_from_root(self, name: str, module: str) -> None:
        value = getattr(opt_portfolio, name)
        assert value is getattr(sys.modules[module], name)

    def test_from_import_public_names(self) -> None:
        from opt_portfolio import (
            BacktestEngine,
            DataCache,
            MomentumAnalyzer,
            Portfolio,
            RiskAnalyzer,
            VAAStrategy,
            get_cache,
        )

        imported = (
            BacktestEngine,
            DataCache,
            MomentumAnalyzer,
            Portfolio,
            RiskAnalyzer,
            VAAStrategy,
            get_cache,
        )
        assert all(callable(obj) for obj in imported)

    def test_all_and_dir_list_public_names(self) -> None:
        assert set(opt_portfolio.__all__) == set(PUBLIC_NAMES)
        assert set(PUBLIC_NAMES) <= set(dir(opt_portfolio))
        assert opt_portfolio.__version__

    def test_unknown_attribute_raises(self) -> None:
        with pytest.raises(AttributeError, match="no_such_name"):
            _ = opt_portfolio.no_such_name

    def test_submodule_from_import_still_works(self) -> None:
        # `from opt_portfolio import config` 는 __getattr__ 의 AttributeError 를 보고
        # 서브모듈을 찾으러 가야 한다
        from opt_portfolio import config, constants

        assert config.__name__ == "opt_portfolio.config"
        assert constants.__name__ == "opt_portfolio.constants"


class TestRunPyImports:
    """A 3-8: `run.py` 는 `src.opt_portfolio` 가 아니라 패키지 이름으로 import 한다."""

    def test_no_src_prefixed_imports(self) -> None:
        tree = ast.parse((REPO_ROOT / "run.py").read_text(encoding="utf-8"))
        modules = [
            node.module
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module is not None
        ]
        modules += [
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        ]
        offenders = [m for m in modules if m == "src" or m.startswith("src.")]
        # 예전 run.py 는 `src.opt_portfolio.*` 로 올려 `config` 를 두 모듈 객체로 로드했다
        assert offenders == []
        assert any(m.startswith("opt_portfolio.") for m in modules)
