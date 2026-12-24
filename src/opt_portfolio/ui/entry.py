"""`opt-portfolio` 콘솔 스크립트의 진입점 — 구 VAA 메뉴를 띄우기 전에 `vaa` extra 를 확인한다.

구 VAA(`core`·`strategies`·`analysis.backtest`·`ui.cli`)만 쓰는 의존성(yfinance·matplotlib·
python-dateutil)은 선택 extra `vaa` 에 있다 — 기본 설치는 팩터 엔진·TAA 만 돌 만큼 가볍다.
extra 없이 `opt-portfolio` 를 실행하면 `ModuleNotFoundError: yfinance` 트레이스백 대신
무엇을 설치하면 되는지 한 줄로 알려 주고 종료 코드 1 로 끝낸다.

이 모듈은 표준 라이브러리만 import 한다 — 검사 전에 레거시 모듈을 실으면 검사가 의미 없다.
"""

from __future__ import annotations

import importlib.util
import sys

#: `vaa` extra 가 설치하는 최상위 모듈(pyproject `[project.optional-dependencies].vaa` 와 짝).
VAA_EXTRA_MODULES: tuple[str, ...] = ("yfinance", "matplotlib", "dateutil")

#: 첫 PyPI 릴리스 전까지는 저장소에서 설치한다. 아직 아무도 등록하지 않은 PyPI 이름을 안내하면
#: 그 이름을 먼저 등록한 사람의 코드를 사용자가 실행하게 된다. 릴리스 뒤(#99) 짧은 이름으로 바꾼다.
_REQUIREMENT = "portfolio-research[vaa] @ git+https://github.com/younghwan91/portfolio-research"

INSTALL_HINT = (
    "opt-portfolio (legacy VAA menu) needs the optional 'vaa' extra, which is not installed "
    "(missing: {missing}).\n"
    f'  install it with:  uv tool install "{_REQUIREMENT}"\n'
    f'              or:  pip install "{_REQUIREMENT}"\n'
    "  from a clone:      uv sync --extra vaa"
)


def missing_vaa_modules() -> list[str]:
    """`vaa` extra 의 모듈 중 찾을 수 없는 것.

    Returns:
        `importlib.util.find_spec` 가 None 인 모듈 이름(없으면 빈 목록).
    """
    return [name for name in VAA_EXTRA_MODULES if importlib.util.find_spec(name) is None]


def main() -> None:
    """`vaa` extra 가 있으면 구 VAA 대화형 메뉴(`ui.cli.main`)를 띄운다.

    Raises:
        SystemExit: extra 가 없으면 설치 안내를 stderr 에 쓰고 코드 1 로.
    """
    missing = missing_vaa_modules()
    if missing:
        print(INSTALL_HINT.format(missing=", ".join(missing)), file=sys.stderr)
        raise SystemExit(1)
    from .cli import main as cli_main

    cli_main()
