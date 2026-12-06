"""
Optimal Portfolio Management System

A professional-grade portfolio management system implementing tactical asset allocation
strategies including VAA (Vigilant Asset Allocation) with advanced quantitative analytics.

Features:
- VAA momentum-based ETF selection
- Ornstein-Uhlenbeck process forecasting
- Smart DuckDB caching for market data
- Automated portfolio rebalancing
- Risk metrics and performance analytics

루트의 공개 이름(`DataCache`·`VAAStrategy` 등)은 처음 접근할 때 import 한다(PEP 562,
B-10). 예전에는 `import opt_portfolio.factor` 만 해도 이 파일이 구 VAA 전체와 yfinance·
`matplotlib.pyplot` 을 실었다 — 팩터 엔진·TAA 가 레거시 의존성에 실행 시점에 묶였다.
`from opt_portfolio import DataCache` 는 예전과 똑같이 동작한다.
"""

from __future__ import annotations

import importlib
import logging
from typing import TYPE_CHECKING, Any

__version__ = "3.1.0"
__author__ = "Portfolio Management Team"

if TYPE_CHECKING:
    from .analysis.backtest import BacktestEngine
    from .analysis.risk import RiskAnalyzer
    from .core.cache import DataCache, get_cache
    from .core.portfolio import Portfolio
    from .strategies.momentum import MomentumAnalyzer
    from .strategies.vaa import VAAStrategy

# Configure a NullHandler so library users can set up their own logging
logging.getLogger(__name__).addHandler(logging.NullHandler())

#: 지연 import 할 공개 이름 → (상대 모듈 경로, 그 모듈 안의 이름).
_LAZY_ATTRS: dict[str, tuple[str, str]] = {
    "BacktestEngine": (".analysis.backtest", "BacktestEngine"),
    "RiskAnalyzer": (".analysis.risk", "RiskAnalyzer"),
    "DataCache": (".core.cache", "DataCache"),
    "get_cache": (".core.cache", "get_cache"),
    "Portfolio": (".core.portfolio", "Portfolio"),
    "MomentumAnalyzer": (".strategies.momentum", "MomentumAnalyzer"),
    "VAAStrategy": (".strategies.vaa", "VAAStrategy"),
}

__all__ = [
    "DataCache",
    "get_cache",
    "Portfolio",
    "VAAStrategy",
    "MomentumAnalyzer",
    "BacktestEngine",
    "RiskAnalyzer",
]


def __getattr__(name: str) -> Any:
    """루트의 공개 이름을 처음 접근할 때 해당 모듈을 import 해 돌려준다 (PEP 562).

    한 번 찾은 값은 모듈 전역에 넣어 두므로 다음 접근부터는 이 함수를 거치지 않는다.

    Args:
        name: 접근한 속성 이름.

    Returns:
        `_LAZY_ATTRS` 가 가리키는 클래스나 함수.

    Raises:
        AttributeError: 공개 이름이 아닐 때. `from opt_portfolio import config` 같은
            서브모듈 import 는 이 예외를 보고 서브모듈을 찾으러 간다.
    """
    try:
        module_name, attr = _LAZY_ATTRS[name]
    except KeyError:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from None
    value = getattr(importlib.import_module(module_name, __name__), attr)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    """`dir(opt_portfolio)` 에 아직 import 하지 않은 공개 이름도 보이게 한다.

    Returns:
        모듈 전역 이름과 `__all__` 의 합집합(정렬).
    """
    return sorted(set(globals()) | set(__all__))
