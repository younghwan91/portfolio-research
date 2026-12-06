"""
Shared Financial Metrics Module

Provides standalone utility functions for common financial calculations
(CAGR, Sharpe Ratio, Max Drawdown) used across multiple modules.
Centralizing these prevents duplication and ensures consistent formulas.

퀀트 관점:
- CAGR = (최종가치/초기가치)^(1/년수) - 1
- Sharpe = (평균수익 - 무위험수익) / 수익 표준편차 × √252(연환산)
- Max Drawdown = 고점 대비 최대 낙폭 (포트폴리오 위험의 핵심 지표)
"""

import numpy as np
import pandas as pd

from opt_portfolio.constants import MONTHS_PER_YEAR, RISK_FREE_RATE


def calculate_cagr(initial_value: float, final_value: float, years: float) -> float:
    """Calculate Compound Annual Growth Rate.

    `years` 나 `initial_value` 가 0 이하이면 0.0 을 돌려준다. 알려진 한계:
    `final_value` 가 음수면 거듭제곱이 복소수가 되어 `float()` 가 불분명한
    TypeError 를 낸다 (`tests/test_static_metrics_risk.py` 의 xfail 이 고정).

    Args:
        initial_value: Starting portfolio value
        final_value: Ending portfolio value
        years: Investment period in years

    Returns:
        CAGR as a decimal (e.g. 0.12 for 12%)
    """
    if years <= 0 or initial_value <= 0:
        return 0.0
    return float((final_value / initial_value) ** (1.0 / years) - 1)


def calculate_sharpe_ratio(
    returns: pd.Series,
    risk_free_rate: float = RISK_FREE_RATE,
    periods_per_year: int = MONTHS_PER_YEAR,
) -> float:
    """Calculate annualised Sharpe Ratio.

    무위험이자율 기본값은 프로젝트 단일 상수(`constants.RISK_FREE_RATE`)를 따른다.
    risk.py·optimizer.py 와 같은 상수를 봐야 세 모듈의 Sharpe 가 비교 가능하다.
    연 무위험이자율을 기간 단위로 나눠 초과수익을 만들고 `√periods_per_year` 로
    연율화한다. 빈 시리즈·상수 시리즈·표준편차 0 이면 0.0 을 돌려준다.

    Args:
        returns: Periodic return series (e.g. monthly)
        risk_free_rate: Annual risk-free rate (default: constants.RISK_FREE_RATE)
        periods_per_year: Number of periods per year (12 for monthly)

    Returns:
        Sharpe ratio (annualised)
    """
    # 상수 수익률(관측 1개 포함)은 변동성이 0 이라 Sharpe 가 정의되지 않는다.
    # `returns.std() == 0` 만 보면 부동소수 오차로 1e-18 이 나와 통과하고, 그 뒤
    # `excess.std()` 는 정확히 0 이 되어 inf 를 돌려주던 결함이 있었다.
    if returns.empty or returns.nunique(dropna=True) <= 1:
        return 0.0
    periodic_rf = risk_free_rate / periods_per_year
    excess = returns - periodic_rf
    std = float(excess.std())
    if not np.isfinite(std) or std == 0.0:
        return 0.0
    return float(excess.mean() / std * np.sqrt(periods_per_year))


def calculate_max_drawdown(equity_curve: pd.Series) -> float:
    """Calculate Maximum Drawdown from an equity curve.

    빈 곡선이면 0.0 을 돌려준다. 첫 원소를 기준점으로 삼으므로, 진입 원금이
    맨 앞에 없으면 첫 기간의 손실은 잡히지 않는다.

    Args:
        equity_curve: Portfolio value over time

    Returns:
        Max drawdown as a positive decimal (e.g. 0.20 for 20% drawdown)
    """
    if equity_curve.empty:
        return 0.0
    rolling_max = equity_curve.cummax()
    drawdown = (equity_curve - rolling_max) / rolling_max
    return float(abs(drawdown.min()))
