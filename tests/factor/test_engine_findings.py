"""G-engine 발견 회귀 방지 — `factor/backtest/engine.py`·`costs.py`.

원장 `docs/superpowers/plans/2026-12-07-findings-ledger.md` 의 G-engine 행을 하나씩 고정한다.
각 클래스 독스트링이 어느 발견을 고정하는지 적는다. 모두 옛 코드에서 실패한다.
"""

from __future__ import annotations

import logging
from collections import Counter
from typing import Any

import numpy as np
import pandas as pd
import pytest

from opt_portfolio.factor.backtest import engine
from opt_portfolio.factor.backtest.costs import CostModel
from opt_portfolio.factor.backtest.engine import (
    MIN_COV_OBS,
    BacktestConfig,
    BacktestResult,
    _drift_segment,
    _segment_returns,
    _select,
    _weights_for,
    band_rank,
    close_to_close_returns,
    run_backtest,
)
from opt_portfolio.factor.portfolio.weights import DEFAULT_IR_SCALE

ENGINE_LOG = "opt_portfolio.factor.backtest.engine"
COSTS_LOG = "opt_portfolio.factor.backtest.costs"

#: 2021-01-01(금)부터 120 영업일. 1/29(인덱스 20) 월말 신호 → 2/1(21) 첫 체결.
BDAYS = pd.date_range("2021-01-01", periods=120, freq="B")
FIRST_EXEC = pd.Timestamp("2021-02-01")


def _favor(close: pd.DataFrame, name: str) -> pd.DataFrame:
    scores = pd.DataFrame(0.0, index=close.index, columns=close.columns)
    scores[name] = 1.0
    return scores


def _one_stock(cost: CostModel | None = None) -> BacktestConfig:
    cost = cost or CostModel.zero()
    return BacktestConfig(n_stocks=1, rebalance="ME", max_weight=1.0, cost=cost)


def _growing_close() -> pd.DataFrame:
    """A 는 매일 +0.1%, B 는 고정가."""
    growth = 1.001 ** np.arange(len(BDAYS))
    return pd.DataFrame({"A": 100.0 * growth, "B": np.full(len(BDAYS), 50.0)}, index=BDAYS)


def _result(returns: list[float]) -> BacktestResult:
    r = pd.Series(returns, index=pd.date_range("2021-01-04", periods=len(returns), freq="B"))
    return BacktestResult(
        returns=r,
        equity=(1.0 + r).cumprod(),
        holdings=pd.DataFrame(),
        turnover=pd.Series(dtype=float),
        exposure=pd.Series(dtype=float),
    )


class TestGapReturn:
    """A 1-13: 거래정지 뒤 재개일 수익률은 마지막 관측가 대비로 귀속된다."""

    @staticmethod
    def _gapped() -> pd.DataFrame:
        a = np.full(len(BDAYS), 100.0)
        a[30:33] = np.nan  # 2/12~2/16 거래정지
        a[33:] = 110.0  # 2/17 재개, +10%
        return pd.DataFrame({"A": a, "B": np.full(len(BDAYS), 50.0)}, index=BDAYS)

    def test_returns_credit_the_gap_on_resume(self) -> None:
        rets = close_to_close_returns(self._gapped())
        assert rets["A"].iloc[33] == pytest.approx(0.10)
        assert rets["A"].iloc[30:33].isna().all()  # 공백 당일은 NaN (공분산 창이 버린다)
        # 옛 규약은 재개일을 NaN 으로 만들어 +10% 를 버렸다
        assert np.isnan(self._gapped().pct_change(fill_method=None)["A"].iloc[33])

    def test_delisting_tail_stays_nan(self) -> None:
        close = _growing_close()
        close.iloc[50:, 0] = np.nan
        rets = close_to_close_returns(close)
        assert rets["A"].iloc[50:].isna().all()
        assert np.isnan(rets["A"].iloc[0])

    def test_backtest_keeps_the_gap_return(self) -> None:
        close = self._gapped()
        result = run_backtest(close, _favor(close, "A"), _one_stock())
        assert result.equity.iloc[-1] == pytest.approx(1.10)
        assert result.returns.loc[BDAYS[33]] == pytest.approx(0.10)


class TestEmptyCandidateDay:
    """A 1-14: 후보 0 인 리밸런싱일에 보유를 이어 간다 (옛 구현은 그 구간 수익 0)."""

    def test_holdings_carry_over_empty_signal(self, caplog: pytest.LogCaptureFixture) -> None:
        close = _growing_close()
        scores = _favor(close, "A")
        scores.loc["2021-02-26"] = np.nan  # 2월말 신호일에 스코어가 비었다

        with caplog.at_level(logging.WARNING, logger=ENGINE_LOG):
            result = run_backtest(close, scores, _one_stock())

        # 2/26 신호 → 3/1 체결부터 다음 체결(4/1)까지도 A 를 계속 들고 있다
        march = result.returns.loc["2021-03-02":"2021-03-31"]
        assert (march - 0.001).abs().max() < 1e-12
        assert pd.Timestamp("2021-02-26") not in result.turnover.index
        assert pd.Timestamp("2021-02-26") not in result.holdings.index
        assert "후보 0" in caplog.text

    def test_empty_before_any_holding_stays_cash(self) -> None:
        close = _growing_close()
        scores = _favor(close, "A")
        scores.loc[:"2021-01-29"] = np.nan  # 첫 신호일에 후보 없음 → 다음 신호까지 현금
        result = run_backtest(close, scores, _one_stock())
        assert (result.returns.loc[:"2021-03-01"] == 0.0).all()
        assert result.returns.loc["2021-03-02"] == pytest.approx(0.001)


class TestSegmentSlicing:
    """B-6: 위치 슬라이스가 옛 불리언 마스크 + 전 종목 복사와 같은 값을 준다."""

    def test_matches_label_mask(self) -> None:
        rng = np.random.default_rng(4)
        idx = pd.date_range("2022-01-03", periods=40, freq="B")
        rets = pd.DataFrame(rng.normal(0, 0.01, (40, 6)), index=idx, columns=list("ABCDEF"))
        w0 = pd.Series([0.5, 0.3, 0.2], index=["E", "B", "C"])
        for pos, next_pos in ((3, 10), (0, 39), (20, 21)):
            mask = (idx > idx[pos]) & (idx <= idx[next_pos])
            expected = rets.loc[idx[mask]][w0.index]
            got = _segment_returns(rets, w0, pos, next_pos)
            pd.testing.assert_frame_equal(got, expected, check_exact=True)

    def test_unknown_holding_raises(self) -> None:
        rets = pd.DataFrame(0.0, index=BDAYS[:5], columns=["A"])
        with pytest.raises(KeyError, match="ZZZ"):
            _segment_returns(rets, pd.Series([1.0], index=["ZZZ"]), 0, 3)

    def test_misaligned_returns_rejected(self) -> None:
        close = _growing_close()
        rets = close_to_close_returns(close).iloc[1:]
        with pytest.raises(ValueError, match="인덱스"):
            run_backtest(close, _favor(close, "A"), _one_stock(), returns=rets)


class TestImpactCost:
    """CO-1·CO-2: √충격항이 켜지면 ADV 가 필수이고, 엔진이 신호일 ADV 를 넘긴다."""

    IMPACT = CostModel(commission_bps=5, slippage_bps=10, impact_coeff=0.1, portfolio_value=1e6)

    def test_engine_rejects_missing_adv(self) -> None:
        close = _growing_close()
        with pytest.raises(ValueError, match="adv_dollars"):
            run_backtest(close, _favor(close, "A"), _one_stock(self.IMPACT))

    def test_engine_charges_impact_from_adv(self) -> None:
        close = _growing_close()
        scores = _favor(close, "A")
        adv = pd.DataFrame(1e8, index=BDAYS, columns=close.columns)
        linear = CostModel(commission_bps=5, slippage_bps=10)
        with_impact = run_backtest(close, scores, _one_stock(self.IMPACT), adv_dollars=adv)
        without = run_backtest(close, scores, _one_stock(linear))
        diff = without.returns - with_impact.returns
        # 전량 매수 |Δw| = 1: 0.1 × √(1 × 1e6 / 1e8) = 0.01
        assert diff.loc[FIRST_EXEC] == pytest.approx(0.01, abs=1e-12)
        assert (diff.drop(FIRST_EXEC).abs() < 1e-12).all()

    def test_rebalance_cost_requires_adv(self) -> None:
        with pytest.raises(ValueError, match="adv_dollars"):
            self.IMPACT.rebalance_cost(pd.Series([1.0], index=["A"]))

    def test_zero_or_missing_adv_is_finite_and_warned(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        traded = pd.Series([0.5, 0.5], index=["A", "B"])
        adv = pd.Series([0.0], index=["A"])  # A 는 0, B 는 결측
        with caplog.at_level(logging.WARNING, logger=COSTS_LOG):
            cost = self.IMPACT.rebalance_cost(traded, adv)
        assert cost == pytest.approx(1.0 * self.IMPACT.linear_rate)
        assert "ADV" in caplog.text

    def test_linear_cost_value(self) -> None:
        traded = pd.Series([1.0, 1.0], index=["A", "B"])  # Σ|Δw| = 2
        assert CostModel().rebalance_cost(traded) == pytest.approx(0.003)


class TestCostModelValidation:
    """CO-3: 음수 비용은 거부, 비용을 끄는 설정은 경고 (§1-b)."""

    @pytest.mark.parametrize(
        "field", ["commission_bps", "slippage_bps", "impact_coeff", "portfolio_value"]
    )
    def test_negative_rejected(self, field: str) -> None:
        with pytest.raises(ValueError, match=field):
            CostModel(**{field: -1.0})

    def test_nan_rejected(self) -> None:
        with pytest.raises(ValueError, match="slippage_bps"):
            CostModel(slippage_bps=float("nan"))

    def test_zero_cost_warns(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger=COSTS_LOG):
            CostModel.zero()
        assert "0 이다" in caplog.text

    def test_impact_without_portfolio_value_warns(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger=COSTS_LOG):
            model = CostModel(impact_coeff=0.1)
        assert not model.impact_enabled
        assert "portfolio_value" in caplog.text

    def test_list_price_default_unchanged(self) -> None:
        assert CostModel().commission_bps == 5.0  # 정가 기준 (CLAUDE.md §1)


class TestBandRounding:
    """EN-9: 후보 풀 크기와 밴드 폭이 같은 반올림을 쓴다."""

    def test_band_rank_rounds_half_up(self) -> None:
        assert band_rank(9, 1.5) == 14  # 옛 풀 크기 int(13.5) == 13
        assert band_rank(5, 1.5) == 8  # 옛 풀 크기 int(7.5) == 7
        assert band_rank(25, 3.0) == 75
        assert band_rank(20, 1.0) == 20

    def test_rank_14_incumbent_survives(self) -> None:
        names = [f"T{i:02d}" for i in range(20)]
        close = pd.DataFrame(100.0, index=BDAYS, columns=names)
        # 1월: T00 이 1위, … T08 이 9위. 2월부터 T08 이 14위로 밀린다 (T09~T13 이 앞선다)
        order = names[:8] + names[9:14] + [names[8]] + names[14:]
        before = np.array([100.0 - i for i in range(20)])
        after = np.array([100.0 - order.index(n) for n in names])
        rows = np.where((BDAYS >= FIRST_EXEC)[:, None], after, before)
        scores = pd.DataFrame(rows, index=BDAYS, columns=names)
        config = BacktestConfig(
            n_stocks=9, rebalance="ME", max_weight=1.0, hold_multiple=1.5, cost=CostModel.zero()
        )

        result = run_backtest(close, scores, config)

        # 밴드 폭 14 안이므로 유지 — 옛 구현은 풀 13 에서 잘라 T08 을 팔고 T09 를 샀다
        assert result.holdings.loc["2021-02-26", "T08"] > 0.0
        assert "T09" not in result.holdings.columns  # 한 번도 사지 않았다


class TestUniverseDateMissing:
    """EN-10: 유니버스 마스크에 신호일이 없으면 필터를 건너뛰지 않고 예외."""

    def test_missing_row_raises(self) -> None:
        close = _growing_close()
        month_ends = pd.DatetimeIndex(["2021-01-29", "2021-02-26"])
        universe = pd.DataFrame(True, index=month_ends, columns=close.columns)
        with pytest.raises(ValueError, match="유니버스"):
            _select(_favor(close, "A"), close, universe, pd.Timestamp("2021-02-10"), 1)

    def test_present_row_filters(self) -> None:
        close = _growing_close()
        universe = pd.DataFrame(True, index=BDAYS, columns=close.columns)
        universe["A"] = False
        got = _select(_favor(close, "A"), close, universe, BDAYS[10], 1)
        assert list(got.index) == ["B"]


class TestStatsConventions:
    """EN-11: 05-math-spec '지표 규약' — 반편차 Sortino, 원금 기준 MDD, 전손, Calmar."""

    def test_mdd_counts_first_day_loss(self) -> None:
        stats = _result([-0.10, 0.0, 0.05]).stats(risk_free_rate=0.0)
        assert stats["max_drawdown"] == pytest.approx(-0.10)  # 옛 구현: 0
        assert stats["calmar"] == pytest.approx(stats["cagr"] / 0.10)

    def test_sortino_is_semi_deviation_over_all_observations(self) -> None:
        r = [0.01, -0.02, 0.03]  # 음수 하나 — 옛 구현은 std(ddof=1) 가 NaN
        stats = _result(r).stats(risk_free_rate=0.0)
        dd = np.sqrt((0.02**2) / 3)
        assert stats["sortino"] == pytest.approx(np.mean(r) / dd * np.sqrt(252))

    def test_sortino_mar_is_rf_per_period(self) -> None:
        r = [0.0002, 0.0003, 0.0001, 0.0004]  # 0.0001 만 MAR = rf/252 ≈ 0.000198 아래
        stats = _result(r).stats(risk_free_rate=0.05)
        excess = np.array(r) - 0.05 / 252
        dd = np.sqrt(np.mean(np.minimum(excess, 0.0) ** 2))
        assert stats["sortino"] == pytest.approx(excess.mean() / dd * np.sqrt(252))

    def test_no_downside_gives_nan_sortino_and_calmar(self) -> None:
        stats = _result([0.01, 0.02, 0.01]).stats(risk_free_rate=0.0)
        assert np.isnan(stats["sortino"])
        assert stats["max_drawdown"] == 0.0
        assert np.isnan(stats["calmar"])

    def test_total_loss(self) -> None:
        stats = _result([-0.5, -1.2, 0.1]).stats(risk_free_rate=0.0)
        assert stats["max_drawdown"] == -1.0
        assert stats["cagr"] == -1.0
        assert stats["total_return"] == -1.0
        assert stats["calmar"] == -1.0


class TestReportedTurnover:
    """EN-12: 첫 매수는 편도 1.0, 노출 0 인 리밸런싱은 0 (비용 계산은 그대로)."""

    def test_first_buy_is_full_turnover(self) -> None:
        close = _growing_close()
        result = run_backtest(close, _favor(close, "A"), _one_stock())
        assert result.turnover.iloc[0] == pytest.approx(1.0)  # 옛 구현: 0.5
        assert (result.turnover.iloc[1:] == 0.0).all()

    def test_rotation_is_one_way(self) -> None:
        close = _growing_close()
        scores = _favor(close, "A")
        scores.loc["2021-02-01":, "B"] = 2.0  # 2월말에 A → B 전량 교체
        result = run_backtest(close, scores, _one_stock())
        assert result.turnover.loc["2021-02-26"] == pytest.approx(1.0)

    def test_zero_exposure_rebalances_report_zero(self) -> None:
        close = _growing_close()
        zero = pd.Series(0.0, index=BDAYS)
        result = run_backtest(close, _favor(close, "A"), _one_stock(), exposure=zero)
        assert (result.turnover == 0.0).all()
        assert result.stats()["avg_turnover"] == 0.0


class TestDriftSegmentSum:
    """EN-13: Σw0 = 1 이 아니면 첫날 가짜 손실·레버리지 대신 예외."""

    def test_partial_weights_rejected(self) -> None:
        seg = pd.DataFrame(0.01, index=BDAYS[:3], columns=["A", "B"])
        with pytest.raises(ValueError, match="Σw0"):
            _drift_segment(pd.Series([0.5, 0.3], index=["A", "B"]), seg)

    def test_full_weights_pass(self) -> None:
        seg = pd.DataFrame(0.01, index=BDAYS[:3], columns=["A", "B"])
        ret, end_w = _drift_segment(pd.Series([0.5, 0.5], index=["A", "B"]), seg)
        assert ret.iloc[0] == pytest.approx(0.01)
        assert end_w.sum() == pytest.approx(1.0)


class TestWeightFallbacks:
    """EN-14·A 1-10·WT-11·WT-1: 설정 검증, 폴백 계수·경고, 무변동 종목 equal 폴백, 상수 한 곳."""

    def test_short_cov_window_rejected_for_covariance_schemes(self) -> None:
        with pytest.raises(ValueError, match="cov_window"):
            BacktestConfig(weighting="hrp", cov_window=MIN_COV_OBS - 1)
        BacktestConfig(weighting="equal", cov_window=MIN_COV_OBS - 1)  # 창을 안 쓴다

    def test_ir_scale_default_is_the_weights_constant(self) -> None:
        assert BacktestConfig().ir_scale == DEFAULT_IR_SCALE

    def test_value_does_not_fall_back_on_short_window(self) -> None:
        """옛 구현은 결측 없는 관측 < 60 이면 value 도 equal 로 바꿨다."""
        close = _growing_close().iloc[:20]
        rets = close_to_close_returns(close)
        caps = pd.DataFrame({"A": 3.0, "B": 1.0}, index=close.index)
        config = BacktestConfig(n_stocks=2, weighting="value", max_weight=1.0)
        selected = pd.Series([1.0, 0.5], index=["A", "B"])
        w = _weights_for(selected, rets, caps, close.index[-1], config)
        assert w.to_dict() == pytest.approx({"A": 0.75, "B": 0.25})

    def test_missing_caps_counted(self) -> None:
        close = _growing_close()
        rets = close_to_close_returns(close)
        config = BacktestConfig(n_stocks=2, weighting="value", max_weight=1.0)
        selected = pd.Series([1.0, 0.5], index=["A", "B"])
        fallbacks: Counter[str] = Counter()
        _weights_for(selected, rets, None, BDAYS[-1], config, None, fallbacks)
        assert fallbacks["missing_caps"] == 1

    def test_degenerate_covariance_falls_back_to_equal(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        rng = np.random.default_rng(8)
        idx = pd.date_range("2020-01-01", periods=200, freq="B")
        close = pd.DataFrame(
            {
                "A": 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 200))),
                "B": 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 200))),
                "FLAT": np.full(200, 10.0),  # 무변동 — 공분산 퇴화
            },
            index=idx,
        )
        config = BacktestConfig(n_stocks=3, weighting="hrp", max_weight=1.0)
        selected = pd.Series([3.0, 2.0, 1.0], index=["A", "B", "FLAT"])
        fallbacks: Counter[str] = Counter()
        with caplog.at_level(logging.WARNING, logger=ENGINE_LOG):
            w = _weights_for(
                selected, close_to_close_returns(close), None, idx[-1], config, None, fallbacks
            )
        assert w.to_numpy() == pytest.approx([1 / 3] * 3)
        assert fallbacks["degenerate_cov"] == 1
        assert "FLAT" in caplog.text

    def test_sector_cap_receives_stock_cap(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """WT-1 (엔진 쪽): 섹터 재배분이 종목 상한을 지키도록 max_weight 를 넘긴다."""
        seen: dict[str, Any] = {}

        def spy(weights: pd.Series, sectors: pd.Series, cap: float, **kw: Any) -> pd.Series:
            seen.update(kw)
            return weights

        monkeypatch.setattr(engine, "cap_sector_weights", spy)
        names = ["A", "B", "C"]
        rets = pd.DataFrame(0.0, index=BDAYS[:5], columns=names)
        config = BacktestConfig(n_stocks=3, max_weight=0.4, max_sector_weight=0.5)
        sectors = pd.Series("Tech", index=names)
        selected = pd.Series([3.0, 2.0, 1.0], index=names)
        _weights_for(selected, rets, None, BDAYS[4], config, sectors)
        assert seen == {"max_weight": 0.4}
