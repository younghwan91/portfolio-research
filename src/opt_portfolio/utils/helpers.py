"""
Utility helper functions for the portfolio management system.
"""

import pandas as pd


def format_currency(value: float | int, symbol: str = "$") -> str:
    """Format a number as currency.

    Args:
        value: 금액.
        symbol: 앞에 붙일 통화 기호 (기본 `$`).

    Returns:
        천 단위 쉼표와 소수 둘째 자리까지의 문자열 (예: `$1,234.50`).
    """
    return f"{symbol}{value:,.2f}"


def format_percentage(value: float, decimals: int = 1) -> str:
    """Format a decimal as percentage.

    Args:
        value: 소수 비율 (0.12 = 12%).
        decimals: 소수점 아래 자릿수.

    Returns:
        `%` 를 붙인 문자열 (예: `12.0%`).
    """
    return f"{value * 100:.{decimals}f}%"


def format_number(value: float | int, decimals: int = 2) -> str:
    """Format a number with specified decimals.

    Args:
        value: 숫자.
        decimals: 소수점 아래 자릿수.

    Returns:
        천 단위 쉼표를 넣은 문자열.
    """
    return f"{value:,.{decimals}f}"


def validate_ticker(ticker: str) -> bool:
    """Validate a ticker symbol.

    앞뒤 공백을 지운 뒤 글자만으로 된 1~5자이면 유효하다. 알려진 한계:
    `str.isalpha()` 라 비 ASCII 글자(예: '삼성')도 통과한다
    (`tests/test_static_helpers.py` 의 xfail 이 고정).

    Args:
        ticker: Ticker symbol to validate

    Returns:
        True if valid, False otherwise (빈 값·문자열이 아닌 값은 False)
    """
    if not ticker or not isinstance(ticker, str):
        return False

    # Basic validation: alphanumeric, 1-5 characters
    ticker = ticker.strip().upper()
    return ticker.isalpha() and 1 <= len(ticker) <= 5


def calculate_trading_days(start_date: pd.Timestamp, end_date: pd.Timestamp) -> int:
    """Calculate approximate trading days between two dates.

    달력일 수 × 252 / 365 를 정수로 내린다 (거래소 달력을 보지 않는 근사).

    Args:
        start_date: Start date
        end_date: End date

    Returns:
        Approximate number of trading days (end 가 start 보다 앞이면 음수)
    """
    total_days = (end_date - start_date).days
    # Rough estimate: 252 trading days per 365 calendar days
    return int(total_days * 252 / 365)


def annualize_return(total_return: float, years: float) -> float:
    """Convert total return to annualized return.

    `years` 가 0 이하이면 0.0 을 돌려준다. 알려진 한계: `total_return` 이 −100%
    미만이면 밑이 음수라 거듭제곱이 복소수가 되어 `float()` 가 불분명한
    TypeError 를 낸다 (`tests/test_static_helpers.py` 의 xfail 이 고정).

    Args:
        total_return: Total return as decimal (e.g., 0.5 for 50%)
        years: Number of years

    Returns:
        Annualized return as decimal
    """
    if years <= 0:
        return 0.0
    return float((1 + total_return) ** (1 / years) - 1)


def calculate_portfolio_value(holdings: dict[str, float], prices: dict[str, float]) -> float:
    """Calculate total portfolio value.

    가격이 없는 티커와 보유 수량이 0 이하인 티커는 건너뛴다.

    Args:
        holdings: Dictionary of {ticker: shares}
        prices: Dictionary of {ticker: price}

    Returns:
        Total portfolio value
    """
    total = 0.0
    for ticker, shares in holdings.items():
        if ticker in prices and shares > 0:
            total += shares * prices[ticker]
    return total


def get_color_for_value(
    value: float,
    thresholds: tuple[float, float] = (0, 0),
    colors: tuple[str, str, str] = ("green", "gray", "red"),
) -> str:
    """Get color based on value thresholds.

    양수 기준을 먼저 검사한다 — 기준이 뒤집혀 있으면 양수 쪽이 이긴다. NaN 은
    어느 비교도 참이 아니라 중립 색이다.

    Args:
        value: Value to evaluate
        thresholds: (positive_threshold, negative_threshold)
        colors: (positive_color, neutral_color, negative_color)

    Returns:
        Color string
    """
    if value > thresholds[0]:
        return colors[0]
    if value < thresholds[1]:
        return colors[2]
    return colors[1]
