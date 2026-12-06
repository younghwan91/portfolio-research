"""
Unit tests for analysis/metrics.py — shared financial metrics functions.

정의는 `docs/factor-system/05-math-spec.md` 'Sharpe 규약'·'지표 규약' 이다 — 정의 불가는
NaN, MDD 는 원금 시점부터 음수 부호, 전손은 CAGR·MDD 모두 −1.
"""

from __future__ import annotations

import math
import warnings

import numpy as np
import pandas as pd
import pytest

from opt_portfolio.analysis.metrics import (
    calculate_cagr,
    calculate_max_drawdown,
    calculate_sharpe_ratio,
)


class TestCalculateCagr:
    def test_known_growth(self) -> None:
        """Annual 10% CAGR over 2 years should return 0.10."""
        result = calculate_cagr(100.0, 121.0, years=2)
        assert abs(result - 0.10) < 1e-6

    def test_flat_returns_zero(self) -> None:
        result = calculate_cagr(100.0, 100.0, years=2)
        assert abs(result) < 1e-9

    def test_monotonic_growth(self) -> None:
        # 1% monthly for 60 months ≈ 12.68% CAGR
        final = 100 * (1.01**60)
        result = calculate_cagr(100.0, final, years=5)
        assert 0.12 < result < 0.14

    # MET-4: 계산할 수 없는 입력은 NaN 이다. 예전의 0.0 은 "수익 0%" 와 구분되지 않았다.
    @pytest.mark.parametrize(
        ("initial", "years"), [(100.0, 0.0), (0.0, 1.0), (100.0, -1.0), (-100.0, 1.0)]
    )
    def test_invalid_input_is_nan(self, initial: float, years: float) -> None:
        assert math.isnan(calculate_cagr(initial, 120.0, years=years))

    def test_negative_final_value_is_total_loss(self) -> None:
        # MET-4: 예전에는 음수의 분수 거듭제곱이 복소수가 되어 TypeError 가 났다.
        assert calculate_cagr(100.0, -50.0, 2.0) == -1.0


class TestCalculateSharpeRatio:
    def test_positive_returns_positive_sharpe(self) -> None:
        returns = pd.Series([0.02, 0.03, 0.01, 0.04, 0.02, 0.03] * 2)
        result = calculate_sharpe_ratio(returns, periods_per_year=12)
        assert np.isfinite(result)
        assert result > 0

    def test_negative_returns_negative_sharpe(self) -> None:
        returns = pd.Series([-0.02, -0.03, -0.01, -0.04, -0.02, -0.03] * 2)
        result = calculate_sharpe_ratio(returns, periods_per_year=12)
        assert np.isfinite(result)
        assert result < 0

    # MET-3: 정의할 수 없는 Sharpe 는 NaN 이다. 예전의 0.0 은 "rf 만큼 벌었다" 와 같은 값이었다.
    def test_zero_std_is_nan(self) -> None:
        assert math.isnan(calculate_sharpe_ratio(pd.Series([0.0] * 12), periods_per_year=12))

    @pytest.mark.parametrize("level", [0.02, -0.02, 0.005])
    def test_constant_nonzero_returns_nan_not_inf(self, level: float) -> None:
        # 상수 수익률은 변동성이 0 이라 Sharpe 가 정의되지 않는다. 예전 구현은
        # `returns.std()` 는 부동소수 오차로 0 이 아닌데 `excess.std()` 는 정확히
        # 0 이 되어 inf 를 돌려줬다 (RuntimeWarning: divide by zero).
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            result = calculate_sharpe_ratio(pd.Series([level] * 12), periods_per_year=12)
        assert math.isnan(result)

    def test_single_observation_is_nan(self) -> None:
        assert math.isnan(calculate_sharpe_ratio(pd.Series([0.05]), periods_per_year=12))

    def test_risk_free_subtracted(self) -> None:
        rng = np.random.default_rng(99)
        returns = pd.Series(rng.normal(0.01, 0.03, 60))
        sharpe_with_rf = calculate_sharpe_ratio(returns, risk_free_rate=0.06, periods_per_year=12)
        sharpe_no_rf = calculate_sharpe_ratio(returns, risk_free_rate=0.0, periods_per_year=12)
        assert sharpe_with_rf < sharpe_no_rf

    def test_empty_is_nan(self) -> None:
        assert math.isnan(calculate_sharpe_ratio(pd.Series([], dtype=float), periods_per_year=12))

    def test_missing_periods_warns_and_keeps_monthly_default(self) -> None:
        # MET-2: 기본 주기에 기대는 호출은 경고한다. 값은 예전 기본(12)과 같아 호환된다.
        r = pd.Series([0.01, 0.03, -0.02, 0.04, 0.0])
        with pytest.warns(FutureWarning, match="periods_per_year"):
            implicit = calculate_sharpe_ratio(r)
        assert implicit == pytest.approx(calculate_sharpe_ratio(r, periods_per_year=12))

    def test_explicit_periods_does_not_warn(self) -> None:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            calculate_sharpe_ratio(pd.Series([0.01, 0.03, -0.02]), periods_per_year=252)

    def test_non_positive_periods_rejected(self) -> None:
        with pytest.raises(ValueError, match="periods_per_year"):
            calculate_sharpe_ratio(pd.Series([0.01, 0.03, -0.02]), periods_per_year=0)


class TestCalculateMaxDrawdown:
    """MET-5: 음수 부호, 원금 시점부터, 전손은 −1."""

    def test_no_drawdown_flat(self) -> None:
        equity = pd.Series([100.0] * 10)
        result = calculate_max_drawdown(equity)
        assert result == 0.0

    def test_full_loss_is_near_minus_100pct(self) -> None:
        equity = pd.Series([100.0, 50.0, 0.001])
        result = calculate_max_drawdown(equity)
        assert -1.0 <= result < -0.99

    def test_known_drawdown_is_negative(self) -> None:
        # Peak 100, trough 60 → MDD = −40%
        equity = pd.Series([100.0, 90.0, 60.0, 80.0, 110.0])
        result = calculate_max_drawdown(equity)
        assert result == pytest.approx(-0.40)

    def test_monotone_growth_zero_mdd(self) -> None:
        prices = 100 * np.cumprod(np.full(60, 1.01))
        result = calculate_max_drawdown(pd.Series(prices))
        assert result == 0.0

    def test_empty_series_returns_zero(self) -> None:
        result = calculate_max_drawdown(pd.Series([], dtype=float))
        assert result == 0.0

    def test_mdd_is_within_minus_one_and_zero(self, sample_prices: pd.DataFrame) -> None:
        result = calculate_max_drawdown(sample_prices["SPY"])
        assert -1.0 <= result <= 0.0

    def test_principal_catches_first_period_loss(self) -> None:
        # 첫 수익(−10%)을 반영한 곡선만 넘기면 그 손실이 자기 자신의 고점이 되어 빠진다.
        # 원금 1.0 을 붙이면 1.0 → 0.9 → 0.81 로 −19% 다 (TAA 가 겪은 결함과 같은 모양).
        curve = pd.Series([0.9, 0.81, 0.85])
        assert calculate_max_drawdown(curve) == pytest.approx(-0.10)
        assert calculate_max_drawdown(curve, initial_value=1.0) == pytest.approx(-0.19)

    def test_negative_equity_is_total_loss(self) -> None:
        # 전손 아래로 내려가지 않는다 — 예전에는 −150% 같은 낙폭(양수 1.5)이 나왔다.
        assert calculate_max_drawdown(pd.Series([100.0, 50.0, -50.0])) == -1.0

    def test_non_positive_initial_value_rejected(self) -> None:
        with pytest.raises(ValueError, match="initial_value"):
            calculate_max_drawdown(pd.Series([1.0, 0.9]), initial_value=0.0)

    def test_non_positive_starting_value_rejected(self) -> None:
        # 기준점이 0 이면 0/0 = NaN 이 조용히 나왔다.
        with pytest.raises(ValueError, match="첫 값"):
            calculate_max_drawdown(pd.Series([0.0, 1.0, 0.5]))
