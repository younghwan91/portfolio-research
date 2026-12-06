"""
공유 지표(`analysis/metrics.py`)·`RiskAnalyzer`(`analysis/risk.py`) 경계 조건.

`test_metrics.py`·`test_risk.py`·`test_risk_annualization.py` 가 정상 경로와 연율화
주기를 본다. 여기서는 손으로 값을 낼 수 있는 입력, NaN·빈 입력·잘못된 타입,
그리고 두 모듈이 서로 다르게 처리하는 경계를 고정한다.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest
from scipy import stats

from opt_portfolio.analysis.metrics import (
    calculate_cagr,
    calculate_max_drawdown,
    calculate_sharpe_ratio,
)
from opt_portfolio.analysis.risk import RiskAnalyzer, RiskMetrics
from opt_portfolio.config import RISK_FREE_RATE

# ------------------------------------------------------------------ metrics.py


class TestCagrEdges:
    def test_total_loss_is_minus_one(self) -> None:
        assert calculate_cagr(100.0, 0.0, 2.0) == pytest.approx(-1.0)

    def test_fractional_year_compounds_up(self) -> None:
        assert calculate_cagr(100.0, 110.0, 0.5) == pytest.approx(1.1**2 - 1.0)

    def test_negative_initial_value_returns_zero(self) -> None:
        assert calculate_cagr(-100.0, 120.0, 1.0) == 0.0

    def test_wrong_type_raises(self) -> None:
        with pytest.raises(TypeError):
            calculate_cagr("100", 120.0, 1.0)  # type: ignore[arg-type]

    @pytest.mark.xfail(
        strict=False,
        reason=(
            "analysis/metrics.py:34 — negative final value makes (ratio)**(1/years) complex "
            "and float() fails with an opaque TypeError instead of a clear ValueError"
        ),
    )
    def test_negative_final_value_fails_clearly(self) -> None:
        with pytest.raises(ValueError):
            calculate_cagr(100.0, -50.0, 2.0)


class TestSharpeEdges:
    def test_matches_definition_without_risk_free(self) -> None:
        r = pd.Series([0.01, 0.03, -0.02, 0.04, 0.0])
        expected = r.mean() / r.std() * np.sqrt(12)
        assert calculate_sharpe_ratio(r, risk_free_rate=0.0) == pytest.approx(expected)

    def test_risk_free_is_deannualised_per_period(self) -> None:
        r = pd.Series([0.01, 0.03, -0.02, 0.04, 0.0])
        expected = (r.mean() - 0.06 / 12) / r.std() * np.sqrt(12)
        assert calculate_sharpe_ratio(r, risk_free_rate=0.06) == pytest.approx(expected)

    def test_default_risk_free_is_project_constant(self) -> None:
        r = pd.Series([0.01, 0.03, -0.02, 0.04, 0.0])
        assert calculate_sharpe_ratio(r) == calculate_sharpe_ratio(r, risk_free_rate=RISK_FREE_RATE)

    def test_periods_per_year_scales_by_sqrt(self) -> None:
        r = pd.Series([0.01, 0.03, -0.02, 0.04, 0.0])
        monthly = calculate_sharpe_ratio(r, risk_free_rate=0.0, periods_per_year=12)
        daily = calculate_sharpe_ratio(r, risk_free_rate=0.0, periods_per_year=252)
        assert daily / monthly == pytest.approx(np.sqrt(252 / 12))

    def test_nan_entries_are_ignored(self) -> None:
        clean = pd.Series([0.01, 0.03, 0.02, -0.01])
        with_nan = pd.Series([0.01, np.nan, 0.03, 0.02, -0.01])
        assert calculate_sharpe_ratio(with_nan) == pytest.approx(calculate_sharpe_ratio(clean))

    def test_all_nan_returns_zero(self) -> None:
        assert calculate_sharpe_ratio(pd.Series([np.nan, np.nan, np.nan])) == 0.0

    def test_two_distinct_values_is_finite(self) -> None:
        result = calculate_sharpe_ratio(pd.Series([0.01, 0.02]))
        assert np.isfinite(result)

    def test_non_series_input_rejected(self) -> None:
        with pytest.raises(AttributeError):
            calculate_sharpe_ratio([0.01, 0.02, 0.03])  # type: ignore[arg-type]


class TestMaxDrawdownEdges:
    def test_single_point_is_zero(self) -> None:
        assert calculate_max_drawdown(pd.Series([100.0])) == 0.0

    def test_immediate_decline(self) -> None:
        assert calculate_max_drawdown(pd.Series([100.0, 50.0])) == pytest.approx(0.5)

    def test_deepest_of_several_drawdowns(self) -> None:
        # 100→50 (50%) 후 200→150 (25%) — 큰 쪽
        equity = pd.Series([100.0, 50.0, 200.0, 150.0])
        assert calculate_max_drawdown(equity) == pytest.approx(0.5)

    def test_nan_is_skipped(self) -> None:
        assert calculate_max_drawdown(pd.Series([100.0, np.nan, 80.0])) == pytest.approx(0.2)

    def test_bounded_for_positive_curves(self) -> None:
        rng = np.random.default_rng(11)
        equity = pd.Series(100 * np.cumprod(1 + rng.normal(0, 0.05, 500)))
        mdd = calculate_max_drawdown(equity)
        assert 0.0 <= mdd <= 1.0

    def test_non_series_input_rejected(self) -> None:
        with pytest.raises(AttributeError):
            calculate_max_drawdown([100.0, 90.0])  # type: ignore[arg-type]


# ------------------------------------------------------------------ risk.py


@pytest.fixture()
def analyzer() -> RiskAnalyzer:
    return RiskAnalyzer(risk_free_rate=0.02)


@pytest.fixture()
def ramp_returns() -> pd.Series:
    """-0.050 … 0.049 (100개, 0.001 간격) — 분위수를 손으로 낼 수 있다."""
    return pd.Series(np.arange(-50, 50) / 1000.0)


class TestCalculateReturns:
    def test_simple(self, analyzer: RiskAnalyzer) -> None:
        out = analyzer.calculate_returns(pd.Series([100.0, 110.0, 99.0]))
        assert out.tolist() == pytest.approx([0.1, -0.1])

    def test_log(self, analyzer: RiskAnalyzer) -> None:
        out = analyzer.calculate_returns(pd.Series([100.0, 110.0, 99.0]), method="log")
        assert out.tolist() == pytest.approx([math.log(1.1), math.log(0.9)])

    def test_unknown_method_falls_back_to_simple(self, analyzer: RiskAnalyzer) -> None:
        prices = pd.Series([100.0, 110.0, 99.0])
        out = analyzer.calculate_returns(prices, method="bogus")
        pd.testing.assert_series_equal(out, analyzer.calculate_returns(prices))

    def test_single_price_gives_empty(self, analyzer: RiskAnalyzer) -> None:
        assert analyzer.calculate_returns(pd.Series([100.0])).empty


class TestRiskSharpeEdges:
    def test_not_annualised_volatility(self, analyzer: RiskAnalyzer) -> None:
        r = pd.Series([0.01, -0.02, 0.03])
        assert analyzer.calculate_volatility(r, annualize=False) == pytest.approx(r.std())

    def test_explicit_risk_free_overrides_instance(self, analyzer: RiskAnalyzer) -> None:
        r = pd.Series([0.01, -0.02, 0.03, 0.005])
        explicit = analyzer.calculate_sharpe_ratio(r, risk_free_rate=0.0)
        assert explicit == pytest.approx(RiskAnalyzer(0.0).calculate_sharpe_ratio(r))

    @pytest.mark.xfail(
        strict=False,
        reason=(
            "analysis/risk.py:130 only guards annual_vol == 0; float noise in std() of a "
            "constant non-zero series can leave ~1e-18 and blow Sharpe up. "
            "analysis/metrics.py:59 fixed the same defect with nunique() <= 1"
        ),
    )
    def test_constant_nonzero_returns_give_zero(self, analyzer: RiskAnalyzer) -> None:
        assert analyzer.calculate_sharpe_ratio(pd.Series([0.01] * 12)) == 0.0


class TestSortino:
    def test_no_downside_is_inf(self, analyzer: RiskAnalyzer) -> None:
        assert analyzer.calculate_sortino_ratio(pd.Series([0.01, 0.02, 0.0])) == float("inf")

    def test_identical_downside_values_is_inf(self, analyzer: RiskAnalyzer) -> None:
        # 하방 값이 둘 다 -0.01 → 하방 표준편차 0
        r = pd.Series([-0.01, -0.01, 0.02])
        assert analyzer.calculate_sortino_ratio(r) == float("inf")

    def test_single_downside_value_is_nan(self, analyzer: RiskAnalyzer) -> None:
        # 관측 1개의 std(ddof=1) 은 NaN — 0 검사를 통과해 NaN 이 그대로 나온다
        r = pd.Series([0.02, -0.01, 0.03])
        assert math.isnan(analyzer.calculate_sortino_ratio(r))

    def test_known_value(self, analyzer: RiskAnalyzer) -> None:
        r = pd.Series([0.01, -0.01, 0.02, -0.03])
        downside_std = pd.Series([-0.01, -0.03]).std() * np.sqrt(252)
        expected = (r.mean() * 252 - 0.02) / downside_std
        assert analyzer.calculate_sortino_ratio(r) == pytest.approx(expected)

    def test_target_return_widens_downside(self, analyzer: RiskAnalyzer) -> None:
        r = pd.Series([0.01, -0.01, 0.02, -0.03])
        downside_std = pd.Series([0.01, -0.01, -0.03]).std() * np.sqrt(252)
        expected = (r.mean() * 252 - 0.02) / downside_std
        assert analyzer.calculate_sortino_ratio(r, target_return=0.015) == pytest.approx(expected)


class TestRiskMaxDrawdown:
    def test_returns_peak_and_trough_labels(self, analyzer: RiskAnalyzer) -> None:
        idx = pd.date_range("2024-01-31", periods=4, freq="ME")
        prices = pd.Series([100.0, 120.0, 90.0, 130.0], index=idx)
        mdd, peak, trough = analyzer.calculate_max_drawdown(prices)
        assert mdd == pytest.approx(0.25)
        assert peak == idx[1]
        assert trough == idx[2]

    def test_ndarray_input_uses_positional_labels(self, analyzer: RiskAnalyzer) -> None:
        mdd, peak, trough = analyzer.calculate_max_drawdown(np.array([100.0, 50.0, 75.0]))
        assert mdd == pytest.approx(0.5)
        assert (peak, trough) == (0, 1)

    def test_monotone_rise_points_at_first_label(self, analyzer: RiskAnalyzer) -> None:
        mdd, peak, trough = analyzer.calculate_max_drawdown(pd.Series([1.0, 2.0, 3.0]))
        assert mdd == 0.0
        assert peak == trough == 0

    def test_empty_series_raises(self, analyzer: RiskAnalyzer) -> None:
        with pytest.raises(ValueError):
            analyzer.calculate_max_drawdown(pd.Series([], dtype=float))


class TestCalmar:
    def test_known_value(self, analyzer: RiskAnalyzer) -> None:
        prices = pd.Series([100.0, 120.0, 90.0, 130.0])  # MDD 25%
        returns = pd.Series([0.001, 0.002])  # 평균 0.0015 × 252 = 0.378
        assert analyzer.calculate_calmar_ratio(returns, prices) == pytest.approx(0.378 / 0.25)

    def test_no_drawdown_is_inf(self, analyzer: RiskAnalyzer) -> None:
        prices = pd.Series([1.0, 2.0, 3.0])
        assert analyzer.calculate_calmar_ratio(pd.Series([0.01]), prices) == float("inf")


class TestVarCvar:
    def test_historical_var_linear_quantile(
        self, analyzer: RiskAnalyzer, ramp_returns: pd.Series
    ) -> None:
        # 위치 99 × 0.05 = 4.95 → -0.046 + 0.95 × 0.001
        assert analyzer.calculate_var(ramp_returns) == pytest.approx(0.04505)

    def test_parametric_var(self, analyzer: RiskAnalyzer, ramp_returns: pd.Series) -> None:
        expected = abs(stats.norm.ppf(0.05, ramp_returns.mean(), ramp_returns.std()))
        result = analyzer.calculate_var(ramp_returns, method="parametric")
        assert result == pytest.approx(expected)

    def test_cvar_is_tail_mean(self, analyzer: RiskAnalyzer, ramp_returns: pd.Series) -> None:
        # VaR 0.04505 이하 꼬리: -0.050 … -0.046 → 평균 -0.048
        assert analyzer.calculate_cvar(ramp_returns) == pytest.approx(0.048)

    def test_cvar_not_smaller_than_var(self, analyzer: RiskAnalyzer) -> None:
        r = pd.Series(np.random.default_rng(4).normal(0.0, 0.01, 1_000))
        assert analyzer.calculate_cvar(r) >= analyzer.calculate_var(r)

    @pytest.mark.xfail(
        strict=False,
        reason=(
            "analysis/risk.py:260 abs() turns a positive 5% quantile (a gain) into a "
            "reported loss — an all-gain series reports positive VaR"
        ),
    )
    def test_all_gain_series_reports_no_loss(self, analyzer: RiskAnalyzer) -> None:
        r = pd.Series(np.linspace(0.01, 0.05, 50))
        assert analyzer.calculate_var(r) <= 0.0


class TestBeta:
    def test_scaled_series_has_scaled_beta(self, analyzer: RiskAnalyzer) -> None:
        bench = pd.Series([0.01, -0.02, 0.03, -0.01, 0.02])
        assert analyzer.calculate_beta(2.0 * bench, bench) == pytest.approx(2.0)

    def test_fewer_than_two_aligned_points_defaults_to_one(self, analyzer: RiskAnalyzer) -> None:
        r = pd.Series([0.01, 0.02], index=[0, 1])
        b = pd.Series([0.03, 0.04], index=[1, 2])
        assert analyzer.calculate_beta(r, b) == 1.0

    def test_zero_variance_benchmark_defaults_to_one(self, analyzer: RiskAnalyzer) -> None:
        r = pd.Series([0.01, -0.02, 0.03])
        assert analyzer.calculate_beta(r, pd.Series([0.0, 0.0, 0.0])) == 1.0


class TestAllMetricsAndReport:
    @staticmethod
    def _series() -> tuple[pd.Series, pd.Series]:
        r = pd.Series(np.random.default_rng(8).normal(0.0005, 0.01, 252))
        return r, 100 * (1 + r).cumprod()

    def test_without_benchmark_relative_fields_are_none(self, analyzer: RiskAnalyzer) -> None:
        r, prices = self._series()
        m = analyzer.calculate_all_metrics(r, prices)
        assert m.beta is None and m.tracking_error is None and m.information_ratio is None
        assert m.volatility == pytest.approx(analyzer.calculate_volatility(r))

    def test_self_benchmark_has_zero_tracking_error(self, analyzer: RiskAnalyzer) -> None:
        r, prices = self._series()
        m = analyzer.calculate_all_metrics(r, prices, benchmark_returns=r)
        assert m.beta == pytest.approx(1.0)
        assert m.tracking_error == 0.0
        assert m.information_ratio is None  # TE 0 이면 IR 을 계산하지 않는다

    @staticmethod
    def _metrics(sharpe: float, mdd: float, beta: float | None = None) -> RiskMetrics:
        return RiskMetrics(
            volatility=0.1,
            sharpe_ratio=sharpe,
            sortino_ratio=1.0,
            max_drawdown=mdd,
            calmar_ratio=1.0,
            var_95=0.02,
            cvar_95=0.03,
            beta=beta,
        )

    @pytest.mark.parametrize(
        ("sharpe", "label"),
        [(2.5, "Excellent"), (2.0, "Good"), (1.5, "Good"), (0.7, "Fair"), (0.5, "Poor")],
    )
    def test_sharpe_quality_bands(self, analyzer: RiskAnalyzer, sharpe: float, label: str) -> None:
        report = analyzer.get_risk_report(self._metrics(sharpe, 0.1))
        assert label in report

    @pytest.mark.parametrize(
        ("mdd", "label"), [(0.1, "Low Risk"), (0.15, "Moderate"), (0.25, "High Risk")]
    )
    def test_drawdown_bands(self, analyzer: RiskAnalyzer, mdd: float, label: str) -> None:
        assert label in analyzer.get_risk_report(self._metrics(1.0, mdd))

    def test_optional_sections(self, analyzer: RiskAnalyzer) -> None:
        without = analyzer.get_risk_report(self._metrics(1.0, 0.1))
        assert "Beta:" not in without
        assert "Information Ratio" not in without
        with_beta = analyzer.get_risk_report(self._metrics(1.0, 0.1, beta=1.0))
        assert "Beta: 1.00" in with_beta
        assert "same as" in with_beta
