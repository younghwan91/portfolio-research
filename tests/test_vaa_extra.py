"""구 VAA 전용 의존성이 선택 extra `vaa` 에 있는지, 없을 때 `opt-portfolio` 가 안내하는지.

기본 설치(팩터 엔진·TAA)를 가볍게 하려고 yfinance·matplotlib·python-dateutil 을 `vaa` extra 로
옮겼다(#99 후속, 2026-12-20). 레거시 밖의 코드가 이 모듈들을 import 하기 시작하면 기본 설치가
조용히 깨진다 — 여기서 정적으로 막는다. wheel 단위 확인은 `scripts/check_wheel.sh`.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path
from typing import Any

import pytest

from opt_portfolio.ui import entry

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "src" / "opt_portfolio"

#: `vaa` extra 모듈을 import 해도 되는 레거시 경로(패키지 기준 상대).
LEGACY_PATHS = (
    "core/",
    "strategies/",
    "analysis/",
    "ui/cli.py",
    "utils/",
)

#: 배포 이름 → 최상위 import 이름.
DIST_TO_MODULE = {"yfinance": "yfinance", "matplotlib": "matplotlib", "python-dateutil": "dateutil"}


def _pyproject() -> dict[str, Any]:
    if sys.version_info >= (3, 11):
        import tomllib
    else:  # pragma: no cover - 3.10 only
        tomllib = pytest.importorskip("tomli")
    data: dict[str, Any] = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return data


def _names(reqs: list[str]) -> set[str]:
    return {r.split(">")[0].split("=")[0].split("[")[0].strip().lower() for r in reqs}


def test_vaa_extra_holds_legacy_only_deps() -> None:
    project = _pyproject()["project"]
    base = _names(project["dependencies"])
    vaa = _names(project["optional-dependencies"]["vaa"])
    assert vaa == set(DIST_TO_MODULE)
    assert not (base & vaa), "레거시 전용 의존성이 기본 설치에 남았다"


def test_entry_module_list_matches_extra() -> None:
    assert set(entry.VAA_EXTRA_MODULES) == set(DIST_TO_MODULE.values())


def test_console_script_goes_through_the_guard() -> None:
    scripts = _pyproject()["project"]["scripts"]
    assert scripts["opt-portfolio"] == "opt_portfolio.ui.entry:main"


def _top_level_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    mods: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            mods.add(node.module.split(".")[0])
    return mods


def test_non_legacy_code_does_not_import_vaa_extra() -> None:
    vaa_mods = set(DIST_TO_MODULE.values())
    offenders = []
    for path in PKG.rglob("*.py"):
        rel = path.relative_to(PKG).as_posix()
        if rel.startswith(LEGACY_PATHS):
            continue
        hit = _top_level_imports(path) & vaa_mods
        if hit:
            offenders.append(f"{rel}: {sorted(hit)}")
    assert not offenders, f"vaa extra 모듈을 레거시 밖에서 import 한다: {offenders}"


def test_entry_imports_only_stdlib() -> None:
    # 검사 전에 레거시 모듈을 실으면 extra 가 없을 때 안내 대신 트레이스백이 난다.
    mods = _top_level_imports(PKG / "ui" / "entry.py") - {"__future__"}
    assert mods <= set(sys.stdlib_module_names)


def test_missing_extra_prints_install_hint(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    real = entry.importlib.util.find_spec
    monkeypatch.setattr(
        entry.importlib.util,
        "find_spec",
        lambda name, *a: None if name == "yfinance" else real(name, *a),
    )
    with pytest.raises(SystemExit) as exc:
        entry.main()
    assert exc.value.code == 1
    err = capsys.readouterr().err
    # 배포 전 PyPI 이름을 그대로 안내하면 그 이름을 선점한 남의 패키지를 깔게 된다
    installs = [line for line in err.splitlines() if " install " in line]
    assert len(installs) == 2
    assert all("portfolio-research[vaa] @ git+https://github.com/" in line for line in installs)
    assert "yfinance" in err


def test_with_extra_runs_legacy_menu(monkeypatch: pytest.MonkeyPatch) -> None:
    import opt_portfolio.ui.cli as cli

    called = []
    monkeypatch.setattr(cli, "main", lambda: called.append(True))
    entry.main()
    assert called == [True]
