"""
공유 지표(`analysis/metrics.py`)·`RiskAnalyzer`(`analysis/risk.py`) 경계 조건.

`test_metrics.py`·`test_risk.py`·`test_risk_annualization.py` 가 정상 경로와 연율화
주기를 본다. 여기서는 손으로 값을 낼 수 있는 입력, NaN·빈 입력·잘못된 타입,
그리고 두 모듈이 서로 다르게 처리하는 경계를 고정한다.
"""

from __future__ import annotations

import logging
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

    def test_negative_initial_value_is_nan(self) -> None:
        # MET-4: 예전에는 0.0("수익 0%")을 돌려줬다.
        assert math.isnan(calculate_cagr(-100.0, 120.0, 1.0))

    def test_wrong_type_raises(self) -> None:
        with pytest.raises(TypeError):
            calculate_cagr("100", 120.0, 1.0)  # type: ignore[arg-type]

    def test_negative_final_value_is_total_loss(self) -> None:
        # MET-4 (예전 xfail): 음수 최종값은 (ratio)**(1/years) 가 복소수가 되어 float() 가
        # 불분명한 TypeError 를 냈다. 스펙의 전손 규약대로 −1 이다
        # (`analysis/metrics.py::calculate_cagr`).
        assert calculate_cagr(100.0, -50.0, 2.0) == -1.0


class TestSharpeEdges:
    def test_matches_definition_without_risk_free(self) -> None:
        r = pd.Series([0.01, 0.03, -0.02, 0.04, 0.0])
        expected = r.mean() / r.std() * np.sqrt(12)
        result = calculate_sharpe_ratio(r, risk_free_rate=0.0, periods_per_year=12)
        assert result == pytest.approx(expected)

    def test_risk_free_is_deannualised_per_period(self) -> None:
        r = pd.Series([0.01, 0.03, -0.02, 0.04, 0.0])
        expected = (r.mean() - 0.06 / 12) / r.std() * np.sqrt(12)
        result = calculate_sharpe_ratio(r, risk_free_rate=0.06, periods_per_year=12)
        assert result == pytest.approx(expected)

    def test_default_risk_free_is_project_constant(self) -> None:
        r = pd.Series([0.01, 0.03, -0.02, 0.04, 0.0])
        explicit = calculate_sharpe_ratio(r, risk_free_rate=RISK_FREE_RATE, periods_per_year=12)
        assert calculate_sharpe_ratio(r, periods_per_year=12) == explicit

    def test_periods_per_year_scales_by_sqrt(self) -> None:
        r = pd.Series([0.01, 0.03, -0.02, 0.04, 0.0])
        monthly = calculate_sharpe_ratio(r, risk_free_rate=0.0, periods_per_year=12)
        daily = calculate_sharpe_ratio(r, risk_free_rate=0.0, periods_per_year=252)
        assert daily / monthly == pytest.approx(np.sqrt(252 / 12))

    def test_nan_entries_are_ignored(self) -> None:
        clean = pd.Series([0.01, 0.03, 0.02, -0.01])
        with_nan = pd.Series([0.01, np.nan, 0.03, 0.02, -0.01])
        assert calculate_sharpe_ratio(with_nan, periods_per_year=12) == pytest.approx(
            calculate_sharpe_ratio(clean, periods_per_year=12)
        )

    def test_all_nan_is_nan(self) -> None:
        # MET-3: 예전에는 0.0 이었다.
        nan_series = pd.Series([np.nan, np.nan, np.nan])
        assert math.isnan(calculate_sharpe_ratio(nan_series, periods_per_year=12))

    def test_two_distinct_values_is_finite(self) -> None:
        result = calculate_sharpe_ratio(pd.Series([0.01, 0.02]), periods_per_year=12)
        assert np.isfinite(result)

    def test_non_series_input_rejected(self) -> None:
        not_a_series = [0.01, 0.02, 0.03]
        with pytest.raises(AttributeError):
            calculate_sharpe_ratio(not_a_series, periods_per_year=12)  # type: ignore[arg-type]

    def test_same_value_as_risk_analyzer(self) -> None:
        # 두 공유 모듈의 Sharpe 는 대수적으로 같은 값이다 — 주기를 같이 넘기면 일치해야 한다.
        r = pd.Series([0.01, 0.03, -0.02, 0.04, 0.0])
        legacy = RiskAnalyzer(0.03).calculate_sharpe_ratio(r, periods_per_year=12)
        shared = calculate_sharpe_ratio(r, risk_free_rate=0.03, periods_per_year=12)
        assert legacy == pytest.approx(shared)


class TestMaxDrawdownEdges:
    """MET-5: `analysis/metrics.py::calculate_max_drawdown` 은 음수 부호로 돌려준다."""

    def test_single_point_is_zero(self) -> None:
        assert calculate_max_drawdown(pd.Series([100.0])) == 0.0

    def test_immediate_decline(self) -> None:
        assert calculate_max_drawdown(pd.Series([100.0, 50.0])) == pytest.approx(-0.5)

    def test_deepest_of_several_drawdowns(self) -> None:
        # 100→50 (−50%) 후 200→150 (−25%) — 깊은 쪽
        equity = pd.Series([100.0, 50.0, 200.0, 150.0])
        assert calculate_max_drawdown(equity) == pytest.approx(-0.5)

    def test_nan_is_skipped(self) -> None:
        assert calculate_max_drawdown(pd.Series([100.0, np.nan, 80.0])) == pytest.approx(-0.2)

    def test_bounded_for_positive_curves(self) -> None:
        rng = np.random.default_rng(11)
        equity = pd.Series(100 * np.cumprod(1 + rng.normal(0, 0.05, 500)))
        mdd = calculate_max_drawdown(equity)
        assert -1.0 <= mdd <= 0.0

    def test_initial_value_with_datetime_index(self) -> None:
        # 원금을 붙여도 날짜 인덱스 곡선을 받을 수 있어야 한다 (인덱스는 버린다).
        idx = pd.date_range("2024-01-31", periods=2, freq="ME")
        curve = pd.Series([95.0, 90.0], index=idx)
        assert calculate_max_drawdown(curve, initial_value=100.0) == pytest.approx(-0.10)

    def test_non_series_input_rejected(self) -> None:
        with pytest.raises(AttributeError):
            calculate_max_drawdown([100.0, 90.0])  # type: ignore[arg-type]


# ------------------------------------------------------------------ risk.py


@pytest.fixture
def analyzer() -> RiskAnalyzer:
    return RiskAnalyzer(risk_free_rate=0.02)


@pytest.fixture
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

    def test_missing_price_is_not_padded(
        self, analyzer: RiskAnalyzer, caplog: pytest.LogCaptureFixture
    ) -> None:
        # RISK-7: 예전 `pct_change()`(pad)는 결측일을 0% 수익으로 메워 [0.0, 0.1, 0.1] 을 냈다.
        prices = pd.Series([100.0, np.nan, 110.0, 121.0])
        with caplog.at_level(logging.WARNING, logger="opt_portfolio.analysis.risk"):
            out = analyzer.calculate_returns(prices)
        assert out.tolist() == pytest.approx([0.1])
        assert "2행이 빠졌다" in caplog.text


class TestRiskSharpeEdges:
    def test_not_annualised_volatility(self, analyzer: RiskAnalyzer) -> None:
        r = pd.Series([0.01, -0.02, 0.03])
        assert analyzer.calculate_volatility(r, annualize=False) == pytest.approx(r.std())

    def test_explicit_risk_free_overrides_instance(self, analyzer: RiskAnalyzer) -> None:
        r = pd.Series([0.01, -0.02, 0.03, 0.005])
        explicit = analyzer.calculate_sharpe_ratio(r, risk_free_rate=0.0, periods_per_year=252)
        implicit = RiskAnalyzer(0.0).calculate_sharpe_ratio(r, periods_per_year=252)
        assert explicit == pytest.approx(implicit)

    def test_constant_nonzero_returns_give_nan(self, analyzer: RiskAnalyzer) -> None:
        # 예전 xfail (`analysis/risk.py::RiskAnalyzer.calculate_sharpe_ratio`): annual_vol == 0
        # 만 막아서 상수 시리즈의 부동소수 std(≈1e-18)가 Sharpe 를 폭주시켰다.
        # `analysis/metrics.py::calculate_sharpe_ratio` 와 같은 nunique() <= 1 검사로 막고,
        # 정의 불가는 두 모듈 모두 NaN 으로 보고한다 (MET-3).
        result = analyzer.calculate_sharpe_ratio(pd.Series([0.01] * 12), periods_per_year=12)
        assert math.isnan(result)

    def test_missing_periods_warns_and_keeps_daily_default(self, analyzer: RiskAnalyzer) -> None:
        # MET-2: 기본 주기(252)에 기대는 호출은 경고한다 — 시그니처·값은 예전과 같다.
        r = pd.Series([0.01, -0.02, 0.03, 0.005])
        with pytest.warns(FutureWarning, match="periods_per_year"):
            implicit = analyzer.calculate_sharpe_ratio(r)
        assert implicit == pytest.approx(analyzer.calculate_sharpe_ratio(r, periods_per_year=252))


def _semi_deviation_sortino(r: pd.Series, mar: float, ann: int) -> float:
    """스펙 정의를 손으로 푼 Sortino — 전체 T 로 나눈 반편차."""
    shortfall = np.minimum(r.to_numpy() - mar, 0.0)
    downside_dev = np.sqrt(np.mean(shortfall**2))
    return float((r.mean() - mar) / downside_dev * np.sqrt(ann))


class TestSortino:
    """RISK-10 (정석 반편차) · RISK-1 (주기 인자). `05-math-spec.md` '지표 규약'."""

    def test_no_downside_is_nan(self, analyzer: RiskAnalyzer) -> None:
        # MAR(= 0.02/252) 아래 관측이 없으면 하방편차 0 → NaN (예전에는 inf).
        r = pd.Series([0.01, 0.02, 0.001])
        assert math.isnan(analyzer.calculate_sortino_ratio(r, periods_per_year=252))

    def test_identical_downside_values_are_finite(self, analyzer: RiskAnalyzer) -> None:
        # 예전 정의(하방 관측만의 표본표준편차)는 손실이 같으면 0 이라 inf 였다.
        r = pd.Series([-0.01, -0.01, 0.02])
        expected = _semi_deviation_sortino(r, 0.02 / 252, 252)
        assert analyzer.calculate_sortino_ratio(r, periods_per_year=252) == pytest.approx(expected)

    def test_single_downside_value_is_finite(self, analyzer: RiskAnalyzer) -> None:
        # 예전 정의는 관측 1개의 std(ddof=1) 이라 NaN 이었다.
        r = pd.Series([0.02, -0.01, 0.03])
        result = analyzer.calculate_sortino_ratio(r, periods_per_year=252)
        assert np.isfinite(result)
        assert result == pytest.approx(_semi_deviation_sortino(r, 0.02 / 252, 252))

    def test_known_value(self, analyzer: RiskAnalyzer) -> None:
        r = pd.Series([0.01, -0.01, 0.02, -0.03])
        mar = 0.02 / 252
        downside_dev = math.sqrt(((-0.01 - mar) ** 2 + (-0.03 - mar) ** 2) / 4)
        expected = (r.mean() - mar) / downside_dev * math.sqrt(252)
        assert analyzer.calculate_sortino_ratio(r, periods_per_year=252) == pytest.approx(expected)

    def test_target_return_is_the_mar(self, analyzer: RiskAnalyzer) -> None:
        # target_return 을 주면 분자와 하방편차 모두 그 기준이다 (rf 와 섞지 않는다).
        r = pd.Series([0.01, -0.01, 0.02, -0.03])
        expected = _semi_deviation_sortino(r, 0.015, 252)
        result = analyzer.calculate_sortino_ratio(r, target_return=0.015, periods_per_year=252)
        assert result == pytest.approx(expected)

    def test_monthly_periods(self, analyzer: RiskAnalyzer) -> None:
        # RISK-1: 예전에는 252 고정이라 월별 수익률의 Sortino 가 수십 배 부풀었다.
        r = pd.Series([0.01, -0.01, 0.02, -0.03, 0.015, 0.004])
        expected = _semi_deviation_sortino(r, 0.02 / 12, 12)
        assert analyzer.calculate_sortino_ratio(r, periods_per_year=12) == pytest.approx(expected)

    def test_missing_periods_warns(self, analyzer: RiskAnalyzer) -> None:
        r = pd.Series([0.01, -0.01, 0.02, -0.03])
        with pytest.warns(FutureWarning, match="periods_per_year"):
            analyzer.calculate_sortino_ratio(r)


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

    @pytest.mark.parametrize("prices", [pd.Series([], dtype=float), pd.Series([np.nan, np.nan])])
    def test_no_valid_price_raises_clearly(self, analyzer: RiskAnalyzer, prices: pd.Series) -> None:
        # RISK-9: 예전에는 pandas `idxmin` 의 불분명한 ValueError 였다.
        with pytest.raises(ValueError, match="유효한 가격"):
            analyzer.calculate_max_drawdown(prices)

    def test_negative_price_is_capped_at_total_loss(self, analyzer: RiskAnalyzer) -> None:
        mdd, _, _ = analyzer.calculate_max_drawdown(pd.Series([100.0, 50.0, -50.0]))
        assert mdd == 1.0

    def test_nan_price_is_skipped(self, analyzer: RiskAnalyzer) -> None:
        mdd, peak, trough = analyzer.calculate_max_drawdown(pd.Series([100.0, np.nan, 80.0]))
        assert mdd == pytest.approx(0.2)
        assert (peak, trough) == (0, 2)


class TestCalmar:
    """RISK-2: Calmar = CAGR / MDD (팩터 엔진·TAA·`BacktestResult` 와 같은 정의)."""

    def test_known_value(self, analyzer: RiskAnalyzer) -> None:
        prices = pd.Series([100.0, 120.0, 90.0, 130.0])  # MDD 25%
        returns = pd.Series([0.001, 0.002])  # 2일 → CAGR = (1.001·1.002)^(252/2) − 1
        cagr = (1.001 * 1.002) ** (252 / 2) - 1
        result = analyzer.calculate_calmar_ratio(returns, prices, periods_per_year=252)
        assert result == pytest.approx(cagr / 0.25)

    def test_uses_compound_growth_not_arithmetic_mean(self, analyzer: RiskAnalyzer) -> None:
        # +50% 뒤 −40% 는 산술평균 +5% 지만 복리로는 −10% 손실이다. 예전 정의(산술평균 × 252)는
        # 손실 난 전략에 양의 Calmar 를 줬다.
        returns = pd.Series([0.5, -0.4])
        prices = pd.Series([100.0, 150.0, 90.0])  # MDD 40%
        result = analyzer.calculate_calmar_ratio(returns, prices, periods_per_year=12)
        assert result == pytest.approx((0.9**6 - 1) / 0.4)
        assert result < 0

    def test_no_drawdown_is_nan(self, analyzer: RiskAnalyzer) -> None:
        # 스펙: 보고 지표의 MDD 0 Calmar 는 NaN (예전에는 inf).
        prices = pd.Series([1.0, 2.0, 3.0])
        result = analyzer.calculate_calmar_ratio(pd.Series([0.01]), prices, periods_per_year=252)
        assert math.isnan(result)

    def test_missing_periods_warns(self, analyzer: RiskAnalyzer) -> None:
        prices = pd.Series([100.0, 120.0, 90.0, 130.0])
        with pytest.warns(FutureWarning, match="periods_per_year"):
            analyzer.calculate_calmar_ratio(pd.Series([0.001, 0.002]), prices)


class TestVarCvar:
    def test_historical_var_linear_quantile(
        self, analyzer: RiskAnalyzer, ramp_returns: pd.Series
    ) -> None:
        # 위치 99 × 0.05 = 4.95 → -0.046 + 0.95 × 0.001
        assert analyzer.calculate_var(ramp_returns) == pytest.approx(0.04505)

    def test_parametric_var(self, analyzer: RiskAnalyzer, ramp_returns: pd.Series) -> None:
        q = stats.norm.ppf(0.05, ramp_returns.mean(), ramp_returns.std())
        result = analyzer.calculate_var(ramp_returns, method="parametric")
        assert result == pytest.approx(max(-q, 0.0))

    @pytest.mark.parametrize("method", ["historical", "parametric"])
    def test_all_gain_series_reports_no_loss(self, analyzer: RiskAnalyzer, method: str) -> None:
        # 예전 xfail (`analysis/risk.py::RiskAnalyzer.calculate_var`, RISK-4): abs() 가 양수인
        # 5% 분위(이익)를 손실로 보고했다. VaR = max(−q, 0) 이라 0 이다. CVaR 도 같다(RISK-5).
        r = pd.Series(np.linspace(0.01, 0.05, 50))
        assert analyzer.calculate_var(r, method=method) == 0.0
        assert analyzer.calculate_cvar(r, method=method) == 0.0

    @pytest.mark.parametrize("method", ["Historical", "bogus", ""])
    def test_unknown_method_rejected(self, analyzer: RiskAnalyzer, method: str) -> None:
        # RISK-4: 예전에는 'historical' 이 아닌 문자열(오타 포함)이 조용히 parametric 이었다.
        r = pd.Series([0.01, -0.02, 0.03])
        with pytest.raises(ValueError, match="method"):
            analyzer.calculate_var(r, method=method)
        with pytest.raises(ValueError, match="method"):
            analyzer.calculate_cvar(r, method=method)

    @pytest.mark.parametrize("confidence", [0.0, 1.0, 95.0])
    def test_confidence_out_of_range_rejected(
        self, analyzer: RiskAnalyzer, confidence: float
    ) -> None:
        with pytest.raises(ValueError, match="confidence"):
            analyzer.calculate_var(pd.Series([0.01, -0.02, 0.03]), confidence=confidence)

    def test_parametric_cvar_uses_normal_expected_shortfall(
        self, analyzer: RiskAnalyzer, ramp_returns: pd.Series
    ) -> None:
        # RISK-5: 예전에는 method 를 VaR 에 넘기지 않아 항상 historical 이었다.
        mu, sigma = ramp_returns.mean(), ramp_returns.std()
        expected = -mu + sigma * stats.norm.pdf(stats.norm.ppf(0.95)) / 0.05
        result = analyzer.calculate_cvar(ramp_returns, method="parametric")
        assert result == pytest.approx(expected)
        assert result >= analyzer.calculate_var(ramp_returns, method="parametric")
        assert result != pytest.approx(analyzer.calculate_cvar(ramp_returns))

    def test_cvar_is_tail_mean(self, analyzer: RiskAnalyzer, ramp_returns: pd.Series) -> None:
        # VaR 0.04505 이하 꼬리: -0.050 … -0.046 → 평균 -0.048
        assert analyzer.calculate_cvar(ramp_returns) == pytest.approx(0.048)

    def test_cvar_not_smaller_than_var(self, analyzer: RiskAnalyzer) -> None:
        r = pd.Series(np.random.default_rng(4).normal(0.0, 0.01, 1_000))
        assert analyzer.calculate_cvar(r) >= analyzer.calculate_var(r)


class TestBeta:
    """RISK-6: 계산 불가는 1.0 이 아니라 NaN, 정렬로 빠진 행은 로그."""

    def test_scaled_series_has_scaled_beta(self, analyzer: RiskAnalyzer) -> None:
        bench = pd.Series([0.01, -0.02, 0.03, -0.01, 0.02])
        assert analyzer.calculate_beta(2.0 * bench, bench) == pytest.approx(2.0)

    def test_fewer_than_two_aligned_points_is_nan_and_logged(
        self, analyzer: RiskAnalyzer, caplog: pytest.LogCaptureFixture
    ) -> None:
        r = pd.Series([0.01, 0.02], index=[0, 1])
        b = pd.Series([0.03, 0.04], index=[1, 2])
        with caplog.at_level(logging.WARNING, logger="opt_portfolio.analysis.risk"):
            assert math.isnan(analyzer.calculate_beta(r, b))
        assert "전략 1행, 벤치마크 1행이 빠졌다" in caplog.text

    def test_zero_variance_benchmark_is_nan(self, analyzer: RiskAnalyzer) -> None:
        r = pd.Series([0.01, -0.02, 0.03])
        assert math.isnan(analyzer.calculate_beta(r, pd.Series([0.0, 0.0, 0.0])))

    def test_full_overlap_does_not_log(
        self, analyzer: RiskAnalyzer, caplog: pytest.LogCaptureFixture
    ) -> None:
        bench = pd.Series([0.01, -0.02, 0.03, -0.01, 0.02])
        with caplog.at_level(logging.WARNING, logger="opt_portfolio.analysis.risk"):
            analyzer.calculate_beta(bench, bench)
        assert "빠졌다" not in caplog.text


class TestAllMetricsAndReport:
    @staticmethod
    def _series() -> tuple[pd.Series, pd.Series]:
        r = pd.Series(np.random.default_rng(8).normal(0.0005, 0.01, 252))
        return r, 100 * (1 + r).cumprod()

    def test_without_benchmark_relative_fields_are_none(self, analyzer: RiskAnalyzer) -> None:
        r, prices = self._series()
        m = analyzer.calculate_all_metrics(r, prices, periods_per_year=252)
        assert m.beta is None
        assert m.tracking_error is None
        assert m.information_ratio is None
        assert m.volatility == pytest.approx(analyzer.calculate_volatility(r))

    def test_self_benchmark_has_zero_tracking_error(self, analyzer: RiskAnalyzer) -> None:
        r, prices = self._series()
        m = analyzer.calculate_all_metrics(r, prices, benchmark_returns=r, periods_per_year=252)
        assert m.beta == pytest.approx(1.0)
        assert m.tracking_error == 0.0
        assert m.information_ratio is None  # TE 0 이면 IR 을 계산하지 않는다

    def test_monthly_periods_reach_every_ratio(self, analyzer: RiskAnalyzer) -> None:
        # RISK-8: 예전에는 모든 지표가 252 고정이라 월별 수익률이 일별로 연율화됐다.
        r, prices = self._series()
        m = analyzer.calculate_all_metrics(r, prices, periods_per_year=12)
        assert m.volatility == pytest.approx(analyzer.calculate_volatility(r, periods_per_year=12))
        assert m.sharpe_ratio == pytest.approx(
            analyzer.calculate_sharpe_ratio(r, periods_per_year=12)
        )
        assert m.sortino_ratio == pytest.approx(
            analyzer.calculate_sortino_ratio(r, periods_per_year=12)
        )
        assert m.calmar_ratio == pytest.approx(
            analyzer.calculate_calmar_ratio(r, prices, periods_per_year=12)
        )

    def test_information_ratio_uses_common_sample(self, analyzer: RiskAnalyzer) -> None:
        # RISK-8: 정보비율의 분자(평균 초과수익)와 분모(추적오차)는 같은 날짜에서 잰다.
        # 예전 분자는 각 시리즈 전 구간 평균이라 벤치마크가 더 길면 표본이 달랐다.
        r, prices = self._series()
        bench = pd.Series(np.random.default_rng(9).normal(0.0003, 0.012, 300))
        m = analyzer.calculate_all_metrics(r, prices, benchmark_returns=bench, periods_per_year=252)
        active = (r - bench).dropna()
        assert len(active) == len(r)
        te = active.std() * np.sqrt(252)
        assert m.tracking_error == pytest.approx(te)
        assert m.information_ratio == pytest.approx(active.mean() * 252 / te)

    def test_missing_periods_warns(self, analyzer: RiskAnalyzer) -> None:
        r, prices = self._series()
        with pytest.warns(FutureWarning, match="periods_per_year"):
            analyzer.calculate_all_metrics(r, prices)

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
