"""감사 1-1·1-2·1-3 회귀 방지 — DSR 초과수익 규약, 노출 전환 비용, 폴드 첫날 편입."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from opt_portfolio.config import RISK_FREE_RATE
from opt_portfolio.factor.backtest.costs import CostModel
from opt_portfolio.factor.backtest.engine import (
    EXPOSURE_LAG_DAYS,
    BacktestConfig,
    rebalance_dates,
    run_backtest,
)
from opt_portfolio.factor.optimize.search import SearchResult, Trial
from opt_portfolio.factor.optimize.walkforward import Fold, WalkForwardResult
from opt_portfolio.factor.research.overfitting import deflated_sharpe_ratio

#: 2021-01-01(금)부터 120 영업일 — 2021-06-17 까지
BDAYS = pd.date_range("2021-01-01", periods=120, freq="B")
#: 1/29(금) 월말 신호 → 2/1(월) 체결. 이 날 처음 포지션을 담는다.
FIRST_EXEC = pd.Timestamp("2021-02-01")


def _close() -> pd.DataFrame:
    """A 는 매일 +0.1%, B 는 고정가 — 기대 수익률을 손으로 셀 수 있게."""
    growth = 1.001 ** np.arange(len(BDAYS))
    return pd.DataFrame({"A": 100.0 * growth, "B": np.full(len(BDAYS), 50.0)}, index=BDAYS)


def _favor_a(close: pd.DataFrame) -> pd.DataFrame:
    scores = pd.DataFrame(0.0, index=close.index, columns=close.columns)
    scores["A"] = 1.0
    return scores


def _config(cost: CostModel) -> BacktestConfig:
    return BacktestConfig(n_stocks=1, rebalance="ME", max_weight=1.0, cost=cost)


def _flip_exposure(off: str, on: str) -> pd.Series:
    """판정일 기준 노출: [off, on) 동안 0, 나머지 1. 엔진이 하루 밀어 적용한다."""
    exposure = pd.Series(1.0, index=BDAYS)
    exposure.loc[(BDAYS >= pd.Timestamp(off)) & (BDAYS < pd.Timestamp(on))] = 0.0
    return exposure


def _wf_result(objective_is_sharpe: bool = True) -> WalkForwardResult:
    rng = np.random.default_rng(3)
    returns = pd.Series(
        rng.normal(0.0012, 0.011, 2000),
        index=pd.date_range("2015-01-01", periods=2000, freq="B"),
    )
    ann = [v * np.sqrt(252) for v in (0.02, 0.03, 0.04, 0.05)]  # 목적함수는 연율화 값
    trials = [Trial(params={"n": i}, objective=v) for i, v in enumerate(ann)]
    fold = Fold(*pd.to_datetime(["2015-01-01", "2018-01-01", "2018-02-01", "2019-01-01"]))
    return WalkForwardResult(
        oos_returns=returns,
        folds=[fold],
        params_per_fold=[{"n": 0}],
        searches=[SearchResult(best_params={"n": 0}, best_objective=max(ann), trials=trials)],
        objective_is_sharpe=objective_is_sharpe,
    )


class TestDeflatedSharpeExcessReturns:
    """감사 1-1: DSR 도 다른 Sharpe 처럼 RISK_FREE_RATE 를 뺀 초과수익으로 잰다."""

    @staticmethod
    def _returns() -> pd.Series:
        rng = np.random.default_rng(5)
        return pd.Series(rng.normal(0.0006, 0.01, 1000))

    def test_zero_rf_equals_previous_call(self) -> None:
        r = self._returns()
        old = deflated_sharpe_ratio(r, 10)
        old_with_var = deflated_sharpe_ratio(r, 10, 1e-4)
        assert np.isfinite(old)
        assert np.isfinite(old_with_var)
        assert deflated_sharpe_ratio(r, 10, risk_free_rate_per_period=0.0) == old
        assert deflated_sharpe_ratio(r, 10, 1e-4, risk_free_rate_per_period=0.0) == old_with_var

    def test_rf_is_a_shift_of_returns(self) -> None:
        r = self._returns()
        rf = RISK_FREE_RATE / 252
        via_arg = deflated_sharpe_ratio(r, 7, 1e-4, risk_free_rate_per_period=rf)
        assert via_arg == pytest.approx(deflated_sharpe_ratio(r - rf, 7, 1e-4), abs=1e-12)

    def test_positive_rf_strictly_lowers_dsr(self) -> None:
        r = self._returns()
        raw = deflated_sharpe_ratio(r, 1)
        excess = deflated_sharpe_ratio(r, 1, risk_free_rate_per_period=RISK_FREE_RATE / 252)
        assert 0.0 < excess < raw < 1.0

    def test_walkforward_dsr_uses_excess_returns(self) -> None:
        result = _wf_result()
        sr_var = float(np.var(result.searches[0].objectives())) / 252
        expected = deflated_sharpe_ratio(
            result.oos_returns, 4, sr_var, risk_free_rate_per_period=RISK_FREE_RATE / 252
        )
        assert result.deflated_sharpe() == pytest.approx(expected, abs=1e-12)
        assert result.deflated_sharpe() < deflated_sharpe_ratio(result.oos_returns, 4, sr_var)

    def test_walkforward_dsr_non_sharpe_objective_uses_excess_returns(self) -> None:
        result = _wf_result(objective_is_sharpe=False)
        expected = deflated_sharpe_ratio(
            result.oos_returns, 4, risk_free_rate_per_period=RISK_FREE_RATE / 252
        )
        assert result.deflated_sharpe() == pytest.approx(expected, abs=1e-12)


class TestExposureSwitchCost:
    """감사 1-2: 노출 전환은 |Δexposure| × linear_rate 를 전환 체결일(판정 다음 날)에 문다."""

    COST = CostModel(commission_bps=5, slippage_bps=10)

    def test_switch_days_charge_linear_rate(self) -> None:
        close = _close()
        scores = _favor_a(close)
        exposure = _flip_exposure("2021-03-10", "2021-04-14")
        costly = run_backtest(close, scores, _config(self.COST), exposure=exposure)
        free = run_backtest(close, scores, _config(CostModel.zero()), exposure=exposure)

        # 3/10 판정 → 3/11 종가 체결 → 3/12 수익부터 (1→0). 종목 신호와 같은 규약 (#145)
        off_day = pd.Timestamp("2021-03-12")
        on_day = pd.Timestamp("2021-04-16")  # 4/14 판정 → 4/15 체결 → 4/16 (0→1)
        assert costly.exposure.loc["2021-03-11"] == 1.0, "판정한 날의 다음 날 수익이 이미 바뀌었다"
        assert costly.exposure.loc[off_day] == 0.0
        assert costly.exposure.loc["2021-04-15"] == 0.0
        assert costly.exposure.loc[on_day] == 1.0

        rate = self.COST.linear_rate
        assert rate == pytest.approx(0.0015)
        diff = free.returns - costly.returns
        # 비용은 체결한 날(3/11·4/15)에 문다 — 수익이 바뀌는 다음 날이 아니다
        off_exec, on_exec = pd.Timestamp("2021-03-11"), pd.Timestamp("2021-04-15")
        assert diff.loc[off_exec] == pytest.approx(rate, abs=1e-12)
        assert diff.loc[on_exec] == pytest.approx(rate, abs=1e-12)
        # 첫 체결일: 리밸런싱 비용 (회전 |1−0| = 1) × 노출 1. 이후 리밸런싱은 같은
        # 종목을 그대로 들고 있어 회전 0 이고, 체결일(3/1·4/1·5/3·6/1)은 전환일과 겹치지 않는다.
        assert diff.loc[FIRST_EXEC] == pytest.approx(rate, abs=1e-12)
        others = diff.drop([FIRST_EXEC, off_exec, on_exec])
        assert (others.abs() < 1e-12).all()
        assert diff.sum() == pytest.approx(3 * rate, abs=1e-12)

    def test_overlay_trades_at_the_next_close_like_stock_signals(self) -> None:
        """#145 (#100 리뷰 M4): 판정한 그날 종가에 체결하면 이탈일의 하락을 공짜로 피한다.

        종목 신호는 t 판정 → t+1 종가 체결 → t+2 수익부터다. 오버레이도 같아야 한다 —
        t+1 의 수익률은 옛 노출로 남는다.
        """
        close = _close()
        scores = _favor_a(close)
        exposure = _flip_exposure("2021-03-10", "2021-04-14")
        result = run_backtest(close, scores, _config(CostModel.zero()), exposure=exposure)
        flat = run_backtest(close, scores, _config(CostModel.zero()))

        assert EXPOSURE_LAG_DAYS == 2
        assert result.returns.loc["2021-03-11"] == pytest.approx(flat.returns.loc["2021-03-11"])
        assert result.returns.loc["2021-03-12"] == 0.0

    def test_first_buy_uses_the_exposure_decided_that_day(self) -> None:
        """첫 신호일에 전환이 겹치면 체결 후 노출로 비용·회전율을 잰다.

        1→0 이면 산 것이 없으니 둘 다 0, 0→1 이면 전량 매수라 편도 1.0 이다. 수익용 노출
        (t+2 시프트)을 쓰면 앞은 사지도 않은 것에 비용을 물고 뒤는 회전율이 0 이 된다.
        """
        close = _close()
        scores = _favor_a(close)
        signal = BDAYS[BDAYS.get_loc(FIRST_EXEC) - 1]
        rate = self.COST.linear_rate

        off = pd.Series(1.0, index=BDAYS)
        off.loc[signal:] = 0.0
        result = run_backtest(close, scores, _config(self.COST), exposure=off)
        assert (result.returns == 0.0).all()
        assert result.turnover.loc[signal] == 0.0

        on = 1.0 - off
        result = run_backtest(close, scores, _config(self.COST), exposure=on)
        assert result.returns.loc[FIRST_EXEC] == pytest.approx(-rate, abs=1e-12)
        assert result.turnover.loc[signal] == pytest.approx(1.0)

    def test_switch_executed_on_the_last_day_is_charged(self) -> None:
        """구간 마지막 날에 체결한 전환도 비용을 문다 — 폴드 끝에서 공짜 매도가 되지 않는다."""
        close = _close()
        scores = _favor_a(close)
        exposure = pd.Series(1.0, index=BDAYS)
        exposure.iloc[-2:] = 0.0  # 끝에서 둘째 날 판정 → 마지막 날 체결
        costly = run_backtest(close, scores, _config(self.COST), exposure=exposure)
        free = run_backtest(close, scores, _config(CostModel.zero()), exposure=exposure)

        diff = free.returns - costly.returns
        assert diff.iloc[-1] == pytest.approx(self.COST.linear_rate, abs=1e-12)

    def test_switch_before_first_execution_is_free(self) -> None:
        """첫 체결 전에는 팔 것도 살 것도 없다 — 전환 비용이 없어야 한다."""
        close = _close()
        scores = _favor_a(close)
        exposure = _flip_exposure("2021-01-11", "2021-01-20")
        costly = run_backtest(close, scores, _config(self.COST), exposure=exposure)
        free = run_backtest(close, scores, _config(CostModel.zero()), exposure=exposure)

        diff = free.returns - costly.returns
        assert diff.loc[FIRST_EXEC] == pytest.approx(self.COST.linear_rate, abs=1e-12)
        assert (diff.drop(FIRST_EXEC).abs() < 1e-12).all()

    def test_constant_exposure_is_unchanged(self) -> None:
        close = _close()
        scores = _favor_a(close)
        config = _config(self.COST)
        base = run_backtest(close, scores, config)

        ones = run_backtest(close, scores, config, exposure=pd.Series(1.0, index=BDAYS))
        pd.testing.assert_series_equal(ones.returns, base.returns, check_exact=True)

        # 첫날 노출은 시프트로 1.0 이지만 첫 체결 전이라 전환 비용이 없다 — 비례 축소만
        half = run_backtest(close, scores, config, exposure=pd.Series(0.5, index=BDAYS))
        expected = base.returns * half.exposure.to_numpy()
        pd.testing.assert_series_equal(half.returns, expected, check_exact=True)


class TestFoldStartInvested:
    """감사 1-3: 평가 구간이 신호일이 아닌 날 시작해도 첫날 편입한다."""

    @staticmethod
    def _month_end_scores(close: pd.DataFrame) -> pd.DataFrame:
        """파이프라인처럼 월말 신호 격자에만 스코어가 있다. 1월말은 A, 2월말부터 B."""
        grid = rebalance_dates(pd.DatetimeIndex(close.index), "ME")
        scores = pd.DataFrame(0.0, index=grid, columns=close.columns)
        scores.loc[grid[0], "A"] = 1.0
        scores.loc[grid[1:], "B"] = 1.0
        return scores

    def test_mid_month_start_is_invested_before_first_month_end(self) -> None:
        close = _close()
        scores = self._month_end_scores(close)
        start = pd.Timestamp("2021-02-10")  # 수요일 — 월말 신호일이 아니다
        result = run_backtest(close, scores, _config(CostModel.zero()), start=start)

        span0 = result.returns.index[0]
        assert span0 == start
        assert result.holdings.index[0] == span0
        # 2/10 신호는 그 이전의 최근 스코어(1/29: A)만 쓴다 — 2/26 스코어(B)는 아직 모른다
        assert result.holdings.iloc[0]["A"] == pytest.approx(1.0)
        assert result.holdings.iloc[0]["B"] == 0.0
        # 2/11 체결 → 2/12 부터 A 수익(+0.1%/일)이 귀속된다. 첫 월말(2/26) 신호 이전부터다.
        assert (result.returns.loc["2021-02-10":"2021-02-11"] == 0.0).all()
        before_month_end = result.returns.loc["2021-02-12":"2021-02-26"]
        assert len(before_month_end) == 11
        np.testing.assert_allclose(before_month_end.to_numpy(), 0.001, rtol=0.0, atol=1e-12)

    def test_start_on_signal_date_adds_no_extra_rebalance(self) -> None:
        close = _close()
        scores = self._month_end_scores(close)
        start = pd.Timestamp("2021-02-26")  # 월말 신호일
        result = run_backtest(close, scores, _config(CostModel.zero()), start=start)

        assert result.holdings.index[0] == start
        # 2/26·3/31·4/30·5/31 — 마지막 날(6/17) 신호는 체결 불가라 빠진다
        assert len(result.holdings) == 4

    def test_without_start_keeps_calendar_signals(self) -> None:
        close = _close()
        result = run_backtest(close, self._month_end_scores(close), _config(CostModel.zero()))

        assert result.holdings.index[0] == pd.Timestamp("2021-01-29")
