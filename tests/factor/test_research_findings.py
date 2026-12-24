"""
연구 층(`factor/research/`) 발견 사항 회귀 테스트 — 원장 2026-12-07, 이슈 #92 (G-research).

각 테스트의 docstring 이 고정하는 발견 ID 를 적는다. 전부 옛 코드에서 실패한다.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Callable

import numpy as np
import pandas as pd
import pytest

from opt_portfolio.factor.research.ic import forward_returns, forward_returns_at, summarize_ic
from opt_portfolio.factor.research.overfitting import (
    DSR_GATE_THRESHOLD,
    PBO_GATE_THRESHOLD,
    PBOResult,
    probability_of_backtest_overfitting,
)
from opt_portfolio.factor.research.quantiles import analyze_quantiles, top_quantile_turnover
from opt_portfolio.factor.research.regime import (
    MIN_REGIME_IC_OBS,
    factor_ic_by_regime,
    ic_proportional_weights,
    weights_for_regime,
)
from opt_portfolio.factor.research.selection import (
    MIN_CROSS_SECTION_FOR_REGRESSION,
    _residualize,
    select_factors,
    select_factors_residual,
    validate_select_method,
)

IC_LOGGER = "opt_portfolio.factor.research.ic"


# --------------------------------------------------------------------- IC-2 · IC-6
def _close(n_rows: int = 12) -> pd.DataFrame:
    idx = pd.bdate_range("2024-01-01", periods=n_rows)
    base = np.linspace(100.0, 111.0, n_rows)
    return pd.DataFrame({"LIVE": base, "DEAD": base * 2.0, "GAP": base * 3.0}, index=idx)


class TestForwardReturnsDelisting:
    def test_delisted_in_window_is_liquidated_at_last_price(self) -> None:
        """IC-2: 보유 중 폐지된 종목은 NaN 으로 빠지지 않고 마지막 관측가로 청산된다."""
        close = _close()
        close.iloc[6:, 1] = np.nan  # DEAD: 마지막 관측 5
        fwd = forward_returns(close, horizon=4)

        # 신호 2 → 진입 3, 청산 7 은 폐지 꼬리 → close[5]
        assert fwd["DEAD"].iloc[2] == pytest.approx(close.iloc[5, 1] / close.iloc[3, 1] - 1.0)
        # 신호 4 → 진입 5(마지막 관측), 청산 9 → close[5]/close[5] − 1
        assert fwd["DEAD"].iloc[4] == pytest.approx(0.0)
        # 신호 5 → 진입 6 이 결측 — 살 수 없는 종목이라 NaN
        assert np.isnan(fwd["DEAD"].iloc[5])

    def test_mid_series_gap_is_not_filled(self) -> None:
        """폐지가 아닌 하루 결측(뒤에 다시 관측)은 채우지 않는다."""
        close = _close()
        close.iloc[7, 2] = np.nan
        fwd = forward_returns(close, horizon=4)

        assert np.isnan(fwd["GAP"].iloc[2])  # 청산일 7 이 결측
        assert np.isfinite(fwd["GAP"].iloc[1])

    def test_exit_past_panel_end_stays_nan(self) -> None:
        """청산 위치가 패널 끝을 넘으면 폐지 종목이라도 NaN — shift 정의 그대로."""
        close = _close()
        close.iloc[9:, 1] = np.nan  # 마지막 관측 8
        fwd = forward_returns(close, horizon=4)

        assert np.isnan(fwd["DEAD"].iloc[7])  # 청산 12 는 12행 패널 밖
        assert fwd["DEAD"].iloc[4] == pytest.approx(close.iloc[8, 1] / close.iloc[5, 1] - 1.0)

    @pytest.mark.parametrize("horizon", [0, 1, 4, 7])
    def test_at_path_matches_definition(self, horizon: int) -> None:
        """IC-2 규약이 `forward_returns_at`(파이프라인 경로)에도 비트 단위로 같게 걸린다."""
        close = _close(30)
        close.iloc[11:, 1] = np.nan
        close.iloc[17, 2] = np.nan
        dates = close.index

        pd.testing.assert_frame_equal(
            forward_returns_at(close, dates, horizon),
            forward_returns(close, horizon).reindex(dates),
            check_exact=True,
        )

    def test_liquidation_count_is_logged(self, caplog: pytest.LogCaptureFixture) -> None:
        """IC-2: 몇 건을 폐지 청산했는지 로그로 남긴다(CLAUDE.md §1)."""
        close = _close()
        close.iloc[6:, 1] = np.nan
        with caplog.at_level(logging.INFO, logger=IC_LOGGER):
            forward_returns(close, horizon=4)

        assert "상장폐지 4건" in caplog.text  # 신호 1..4 가 폐지 꼬리에서 청산


class TestZeroEntryPrice:
    def test_zero_entry_gives_nan_not_inf(self) -> None:
        """IC-6: 진입가 0 의 ±inf 는 `notna` 를 통과해 순위 끝에 들어갔다 — NaN 이어야 한다."""
        close = _close()
        close.iloc[3, 0] = 0.0

        fwd = forward_returns(close, horizon=2)
        at = forward_returns_at(close, close.index[[2]], 2)

        assert np.isnan(fwd["LIVE"].iloc[2])
        assert np.isnan(at.iloc[0, 0])
        assert not np.isinf(fwd.to_numpy()).any()


# --------------------------------------------------------------------- IC-5
def test_summarize_ic_requires_horizon() -> None:
    """IC-5: 기본 horizon=21 은 일별 IC 전제라 월간 샘플에서 t 를 √21 배 줄였다."""
    param = inspect.signature(summarize_ic).parameters["horizon"]
    assert param.default is inspect.Parameter.empty
    with pytest.raises(TypeError):
        summarize_ic(pd.Series([0.1, 0.2, 0.3]))  # type: ignore[call-arg]


# --------------------------------------------------------------------- QT-2 · QT-3 · QT-4
def _daily_scores_fwd() -> tuple[pd.DataFrame, pd.DataFrame]:
    rng = np.random.default_rng(3)
    idx = pd.bdate_range("2020-01-01", periods=260)
    cols = [f"T{i:02d}" for i in range(40)]
    fwd = pd.DataFrame(rng.normal(0.0, 0.05, (len(idx), len(cols))), index=idx, columns=cols)
    scores = fwd + rng.normal(0.0, 0.02, fwd.shape)
    return scores, fwd


class TestQuantileSpreadT:
    def test_daily_grid_without_horizon_is_rejected(self) -> None:
        """QT-2: 일별 그리드에서 겹침 보정 없는 t 는 t ≥ 3 관문을 거짓 통과한다."""
        scores, fwd = _daily_scores_fwd()
        with pytest.raises(ValueError, match="horizon"):
            analyze_quantiles(scores, fwd, n_quantiles=5)

    def test_overlap_shrinks_t_by_sqrt_h(self) -> None:
        """QT-2: horizon=21 · 일별 그리드면 유효 표본이 n/21 이다."""
        scores, fwd = _daily_scores_fwd()
        one = analyze_quantiles(scores, fwd, n_quantiles=5, horizon=1)
        h21 = analyze_quantiles(scores, fwd, n_quantiles=5, horizon=21)

        assert one.overlap == 1.0
        assert h21.overlap == pytest.approx(21.0)
        assert one.spread_t / h21.spread_t == pytest.approx(np.sqrt(21.0))

    def test_report_carries_sample_size(self) -> None:
        """QT-4: 스프레드 t 를 낸 표본 수 n 을 보고서에 담는다."""
        rng = np.random.default_rng(4)
        idx = pd.date_range("2015-01-31", periods=24, freq="ME")
        cols = [f"T{i:02d}" for i in range(40)]
        fwd = pd.DataFrame(rng.normal(size=(len(idx), len(cols))), index=idx, columns=cols)
        scores = fwd + rng.normal(size=fwd.shape)
        fwd.iloc[:3] = np.nan  # 앞 3개월은 스프레드가 없다

        report = analyze_quantiles(scores, fwd, n_quantiles=5)

        assert report.n_periods == 21
        assert report.overlap == 1.0  # 월간 그리드 — 겹침 없음


class TestTopQuantileTurnover:
    def test_snapshot_uses_one_date_per_period(self) -> None:
        """QT-3: 스냅샷은 구간 마지막 날의 행 전체다 — 열마다 다른 날짜를 섞지 않는다.

        2월 마지막 날 A 가 결측이라 그날 최상위는 B 뿐이다. 예전 `resample().last()` 는
        A 의 2월 앞날 값을 가져와 {A, B} 를 만들고 회전율 0 을 냈다.
        """
        idx = pd.bdate_range("2024-01-01", "2024-02-29")
        cols = list("ABCDEFGHIJ")
        base = np.arange(10, 0, -1, dtype=float)  # A 최고 … J 최저
        scores = pd.DataFrame(np.tile(base, (len(idx), 1)), index=idx, columns=cols)
        scores.loc[idx[-1], "A"] = np.nan

        assert top_quantile_turnover(scores, n_quantiles=10) == pytest.approx(1.0)

    def test_grid_coarser_than_freq_is_rejected(self) -> None:
        """QT-3: 분기 그리드를 월간 freq 로 재면 단위가 '분기당' 으로 바뀐다 — 거부."""
        rng = np.random.default_rng(6)
        idx = pd.date_range("2020-03-31", periods=8, freq="QE")
        scores = pd.DataFrame(rng.normal(size=(len(idx), 20)), index=idx)
        with pytest.raises(ValueError, match="성깁니다"):
            top_quantile_turnover(scores, n_quantiles=5)


# --------------------------------------------------------------------- OF-2 · OF-3 · OF-4 · OF-7
def _alternating(mu: float, sigma: float, n: int = 10) -> list[float]:
    """μ±σ 가 번갈아 나오는 n 개 — 평균 μ, 표준편차 σ·√(n/(n−1))."""
    return [mu + sigma, mu - sigma] * (n // 2)


class TestPBORanking:
    RF = 0.001

    @staticmethod
    def _matrix() -> pd.DataFrame:
        # 블록 1: 원시 Sharpe 는 A(1.04 vs 0.28), 초과수익 Sharpe 는 B(0.19 vs 0.09) 가 1등.
        # 블록 2: 두 기준 모두 A 가 1등.
        a = _alternating(0.0011, 0.001) + _alternating(0.003, 0.001)
        b = _alternating(0.003, 0.01) + _alternating(0.003, 0.01)
        return pd.DataFrame({"A": a, "B": b})

    def test_raw_sharpe_ranking_is_the_old_default(self) -> None:
        result = probability_of_backtest_overfitting(self._matrix(), n_blocks=2)
        assert result.pbo == 0.0

    def test_excess_sharpe_ranking_changes_the_verdict(self) -> None:
        """OF-2: 탐색이 초과수익 Sharpe 로 고르면 PBO 도 그 기준으로 IS 최적을 정한다."""
        result = probability_of_backtest_overfitting(
            self._matrix(), n_blocks=2, risk_free_rate_per_period=self.RF
        )
        assert result.pbo == 1.0

    def test_objective_callable_is_used_for_ranking(self) -> None:
        """OF-2: 탐색 목적함수를 그대로 넘길 수 있다(`walkforward.OBJECTIVES[...]`)."""
        rf = self.RF

        def excess_sharpe(r: pd.Series) -> float:
            return float((r.mean() - rf) / r.std(ddof=1))

        objective: Callable[[pd.Series], float] = excess_sharpe
        result = probability_of_backtest_overfitting(
            self._matrix(), n_blocks=2, objective=objective
        )
        assert result.pbo == 1.0

    def test_objective_and_rf_together_are_rejected(self) -> None:
        with pytest.raises(ValueError, match="함께"):
            probability_of_backtest_overfitting(
                self._matrix(),
                n_blocks=2,
                objective=lambda r: float(r.mean()),
                risk_free_rate_per_period=self.RF,
            )

    def test_median_oos_rank_counts_as_overfit(self) -> None:
        """OF-3: 후보 3개에서 IS 최적이 OOS 정확히 중앙(λ = 0)이면 과적합으로 센다."""
        a = _alternating(0.003, 0.01) + _alternating(0.002, 0.01)
        b = _alternating(0.002, 0.01) + _alternating(0.003, 0.01)
        c = _alternating(0.001, 0.01) + _alternating(0.001, 0.01)
        result = probability_of_backtest_overfitting(
            pd.DataFrame({"A": a, "B": b, "C": c}), n_blocks=2
        )

        np.testing.assert_array_equal(result.logits, [0.0, 0.0])
        assert result.pbo == 1.0  # 예전 `λ < 0` 규약은 0.0


class TestPBOInputs:
    def test_odd_block_count_is_rejected(self) -> None:
        """OF-4: 홀수 n_blocks 는 IS/OOS 블록 수가 비대칭이 된다."""
        m = pd.DataFrame(np.random.default_rng(0).normal(size=(40, 3)))
        with pytest.raises(ValueError, match="짝수"):
            probability_of_backtest_overfitting(m, n_blocks=3)

    def test_partial_nan_fill_is_logged(self, caplog: pytest.LogCaptureFixture) -> None:
        """OF-4: 부분 결측을 0 으로 채우는 것을 조용히 하지 않는다."""
        m = pd.DataFrame(np.random.default_rng(0).normal(size=(40, 3)))
        m.iloc[5, 1] = np.nan
        with caplog.at_level(logging.WARNING, logger="opt_portfolio.factor.research.overfitting"):
            probability_of_backtest_overfitting(m, n_blocks=4)
        assert "부분 결측 1칸" in caplog.text


class TestGateConstants:
    def test_gate_thresholds(self) -> None:
        """OF-7 · OF-6: 관문 문턱은 상수 하나에서 온다 — CLI 가 import 한다."""
        assert PBO_GATE_THRESHOLD == 0.3
        assert DSR_GATE_THRESHOLD == 0.95

    @pytest.mark.parametrize(("pbo", "passes"), [(0.29, True), (0.3, False), (0.6, False)])
    def test_passes_gate_is_strict_below_threshold(self, pbo: float, passes: bool) -> None:
        r = PBOResult(pbo=pbo, logits=np.array([]), n_splits=0, oos_sharpe_of_is_best=np.array([]))
        assert r.passes_gate is passes


# --------------------------------------------------------------------- SEL-1~4 · B-12
def _selection_inputs(
    freq: str = "ME",
    n_dates: int = 48,
) -> tuple[dict[str, pd.DataFrame], pd.DataFrame, pd.DatetimeIndex]:
    rng = np.random.default_rng(11)
    dates = pd.date_range("2015-01-31", periods=n_dates, freq=freq)
    cols = [f"T{i:02d}" for i in range(60)]
    fwd = pd.DataFrame(rng.normal(size=(n_dates, len(cols))), index=dates, columns=cols)
    good = fwd + 0.5 * rng.normal(size=fwd.shape)
    empty = pd.DataFrame(np.nan, index=dates, columns=cols)
    return {"EMPTY": empty, "GOOD": good}, fwd, dates


class TestSelection:
    def test_nan_first_candidate_does_not_stop_forward_selection(self) -> None:
        """SEL-1: 데이터 없는 팩터가 맨 앞이면 NaN 이 `max` 로 뽑혀 선택이 멈췄다.

        예전에는 1회차에서 멈춰 전체 목록 ["EMPTY", "GOOD"] 으로 후퇴했다. k=2 라 잔차
        회귀 경로(B-12, numpy)도 NaN 후보만 남은 채로 지나간다.
        """
        panels, fwd, dates = _selection_inputs()
        picked = select_factors_residual(panels, fwd, end=dates[-1], k=2, lag=0, min_months=10)
        assert picked == ["GOOD"]

    @pytest.mark.parametrize("select", [select_factors, select_factors_residual])
    def test_sub_monthly_grid_is_rejected(self, select: Callable[..., list[str]]) -> None:
        """PL-10·SEL-2: lag 는 그리드 행 수 — 주간 그리드면 2행 = 2주라 미래 수익이 섞인다."""
        panels, fwd, dates = _selection_inputs(freq="W-FRI")
        with pytest.raises(ValueError, match="월간보다 촘촘한"):
            select(panels, fwd, end=dates[-1], k=1)

    def test_quarterly_grid_is_allowed(self) -> None:
        """분기 그리드는 지연이 길어지는(안전한) 쪽이라 받는다."""
        panels, fwd, dates = _selection_inputs(freq="QE")
        assert select_factors(panels, fwd, end=dates[-1], k=1, lag=0, min_months=10) == ["GOOD"]

    def test_validate_select_method(self) -> None:
        """SEL-3: 오타는 설정 로드 시점에 ValueError — 탐색 안에서 −inf 로 묻히지 않는다."""
        validate_select_method("ic")
        validate_select_method("residual")
        with pytest.raises(ValueError, match="residual"):
            validate_select_method("residul")

    def test_fallback_reasons_are_logged(self, caplog: pytest.LogCaptureFixture) -> None:
        """SEL-4: 전체 목록 후퇴(히스토리 부족·양수 IC 없음)를 조용히 하지 않는다."""
        panels, fwd, dates = _selection_inputs()
        with caplog.at_level(logging.WARNING, logger="opt_portfolio.factor.research.selection"):
            short = select_factors(panels, fwd, end=dates[3], k=1, min_months=36)
            negative = select_factors({"BAD": -panels["GOOD"]}, fwd, end=dates[-1], k=1, lag=0)

        assert short == ["EMPTY", "GOOD"]
        assert negative == ["BAD"]
        assert "min_months" in caplog.text
        assert "평균 IC >" in caplog.text


class TestResidualizeArrays:
    def test_matches_per_column_ols_on_jointly_observed_rows(self) -> None:
        """B-12: numpy 판 잔차가 후보별 OLS(고른 팩터 전부와 함께 관측된 행)와 같다."""
        rng = np.random.default_rng(5)
        n = 80
        selected = rng.normal(size=(n, 2))
        selected[:5, 0] = np.nan
        candidates = rng.normal(size=(n, 3))
        candidates[10:20, 1] = np.nan
        candidates[MIN_CROSS_SECTION_FOR_REGRESSION - 5 :, 2] = np.nan  # 관측 25 < 30

        out = _residualize(candidates, selected)

        expected = np.full(candidates.shape, np.nan)
        for col in range(2):
            ok = ~np.isnan(selected).any(axis=1) & ~np.isnan(candidates[:, col])
            x = np.column_stack([np.ones(ok.sum()), selected[ok]])
            beta, *_ = np.linalg.lstsq(x, candidates[ok, col], rcond=None)
            expected[ok, col] = candidates[ok, col] - x @ beta
        np.testing.assert_allclose(out, expected, rtol=1e-12, atol=1e-12)
        assert np.isnan(out[:, 2]).all()

    def test_thin_cross_section_is_all_nan(self) -> None:
        rng = np.random.default_rng(6)
        selected = rng.normal(size=(MIN_CROSS_SECTION_FOR_REGRESSION - 1, 1))
        candidates = rng.normal(size=(MIN_CROSS_SECTION_FOR_REGRESSION - 1, 2))
        assert np.isnan(_residualize(candidates, selected)).all()


# --------------------------------------------------------------------- D-3(레짐) · RG-2 · RG-4
class TestRegimeWeights:
    def test_matches_pipeline_inline_rule(self) -> None:
        """D-3: 운용 경로(`pipeline.regime_scores`)의 인라인 규칙과 같은 가중을 낸다."""
        mean_ic = pd.Series({"A": 0.03, "B": -0.01, "C": np.nan, "D": 0.01})
        positive = mean_ic[mean_ic > 0]
        assert ic_proportional_weights(mean_ic) == pytest.approx(
            (positive / positive.sum()).to_dict()
        )

        nothing = pd.Series({"A": -0.02, "B": np.nan})
        # 파이프라인 후퇴: dict.fromkeys(panels, 1/len(panels))
        assert ic_proportional_weights(nothing) == {"A": 0.5, "B": 0.5}

    @pytest.mark.parametrize("call", ["series", "table"])
    def test_negative_floor_is_rejected(self, call: str) -> None:
        """RG-2: floor < 0 이면 음의 IC 가 섞여 가중치가 부호를 바꾸거나 폭발한다."""
        table = pd.DataFrame({"bull_calm": {"A": 0.02, "B": -0.01}})
        weigh = {
            "series": lambda: ic_proportional_weights(table["bull_calm"], floor=-0.05),
            "table": lambda: weights_for_regime(table, "bull_calm", floor=-0.05),
        }[call]
        with pytest.raises(ValueError, match="floor"):
            weigh()


class TestFactorICByRegime:
    def test_counts_ic_observations_and_drops_unknown(self) -> None:
        """RG-4: 문턱은 레짐 날짜 수가 아니라 유효 IC 수, `unknown` 은 열이 아니다."""
        rng = np.random.default_rng(2)
        labels = (
            ["unknown"] * MIN_REGIME_IC_OBS
            + ["bull_calm"] * (MIN_REGIME_IC_OBS + 1)
            + ["bear_calm"] * MIN_REGIME_IC_OBS
        )
        dates = pd.date_range("2010-01-31", periods=len(labels), freq="ME")
        cols = [f"T{i:02d}" for i in range(25)]
        fwd = pd.DataFrame(rng.normal(size=(len(dates), len(cols))), index=dates, columns=cols)
        panel = fwd + 0.3 * rng.normal(size=fwd.shape)
        fwd.iloc[-1] = np.nan  # bear_calm 마지막 달의 IC 가 NaN → 유효 11개

        table = factor_ic_by_regime({"F": panel}, fwd, pd.Series(labels, index=dates))

        assert list(table.columns) == ["bull_calm"]  # 예전: unknown·bear_calm 도 열이었다
        assert table.loc["F", "bull_calm"] > 0
