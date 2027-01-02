"""
`utils/helpers.py` 경계 — `test_helpers.py` 가 정상 경로를 본다.

여기서는 0·NaN·잘못된 타입·전손 같은 경계와, 현재 동작이 의심스러운 두 곳(비 ASCII 티커,
-100% 미만 수익률)을 고정한다.
"""

from __future__ import annotations

import math

import pandas as pd
import pytest

from opt_portfolio.utils.helpers import (
    annualize_return,
    calculate_portfolio_value,
    calculate_trading_days,
    format_currency,
    format_number,
    format_percentage,
    get_color_for_value,
    validate_ticker,
)


class TestFormatterEdges:
    def test_zero_currency(self) -> None:
        assert format_currency(0) == "$0.00"

    def test_currency_rounds_half_cent(self) -> None:
        assert format_currency(1.005) in {"$1.00", "$1.01"}  # 이진 표현 의존 — 자릿수만 본다
        assert format_currency(999_999.999) == "$1,000,000.00"

    def test_nan_percentage_is_not_an_error(self) -> None:
        assert format_percentage(math.nan) == "nan%"

    def test_number_negative_with_grouping(self) -> None:
        assert format_number(-1234.5, decimals=1) == "-1,234.5"

    def test_currency_rejects_strings(self) -> None:
        with pytest.raises(ValueError, match="format code"):
            format_currency("12")  # type: ignore[arg-type]


class TestValidateTickerEdges:
    def test_digits_only_rejected(self) -> None:
        assert validate_ticker("123") is False

    def test_five_letters_with_padding_accepted(self) -> None:
        assert validate_ticker("  abcde\t") is True

    @pytest.mark.xfail(
        strict=True,
        reason="utils/helpers.py:38 — str.isalpha() accepts non-ASCII letters such as '삼성'",
    )
    def test_non_ascii_letters_rejected(self) -> None:
        assert validate_ticker("삼성") is False


class TestTradingDaysEdges:
    def test_leap_year_366_days(self) -> None:
        # 366 × 252 / 365 = 252.69 → 252
        start, end = pd.Timestamp("2024-01-01"), pd.Timestamp("2025-01-01")
        assert calculate_trading_days(start, end) == 252

    def test_intraday_difference_is_zero_days(self) -> None:
        start, end = pd.Timestamp("2024-01-01 09:30"), pd.Timestamp("2024-01-01 16:00")
        assert calculate_trading_days(start, end) == 0


class TestAnnualizeReturnEdges:
    def test_total_loss_is_minus_one(self) -> None:
        assert annualize_return(-1.0, 3.0) == pytest.approx(-1.0)

    def test_zero_return_is_zero(self) -> None:
        assert annualize_return(0.0, 7.0) == 0.0

    @pytest.mark.xfail(
        strict=True,
        reason=(
            "utils/helpers.py:70 — a total return below -100% makes the base negative, "
            "(base)**(1/years) is complex and float() fails with an opaque TypeError"
        ),
    )
    def test_below_total_loss_fails_clearly(self) -> None:
        with pytest.raises(ValueError, match="return"):
            annualize_return(-1.5, 2.0)


class TestPortfolioValueEdges:
    def test_fractional_shares(self) -> None:
        assert calculate_portfolio_value({"A": 0.5}, {"A": 10.0}) == pytest.approx(5.0)

    def test_empty_prices(self) -> None:
        assert calculate_portfolio_value({"A": 1}, {}) == 0.0

    def test_string_shares_rejected(self) -> None:
        with pytest.raises(TypeError):
            calculate_portfolio_value({"A": "10"}, {"A": 1.0})  # type: ignore[dict-item]


class TestColorEdges:
    def test_nan_is_neutral(self) -> None:
        assert get_color_for_value(math.nan) == "gray"

    def test_inverted_thresholds(self) -> None:
        # 양수 기준(-1)이 음수 기준(1)보다 작으면 0 은 '양수' 쪽으로 먼저 판정된다
        assert get_color_for_value(0.0, thresholds=(-1.0, 1.0)) == "green"
