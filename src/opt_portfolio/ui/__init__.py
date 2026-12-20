"""UI module initialization.

`run_cli` 는 처음 접근할 때 `ui.cli` 를 import 한다(PEP 562). 예전처럼 여기서 바로 import 하면
`opt_portfolio.ui.entry`(`opt-portfolio` 진입점)를 싣는 순간 yfinance 를 요구해, `vaa` extra 가
없을 때 설치 안내 대신 트레이스백이 났다.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .cli import main as run_cli

__all__ = ["run_cli"]


def __getattr__(name: str) -> Any:
    """`run_cli` 를 처음 접근할 때 `ui.cli.main` 을 돌려준다.

    Args:
        name: 접근한 속성 이름.

    Returns:
        `ui.cli.main`.

    Raises:
        AttributeError: `run_cli` 가 아닐 때.
    """
    if name == "run_cli":
        from .cli import main

        return main
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
