from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import pytest

from opt_portfolio.taa.backtest import run_backtest
from opt_portfolio.taa.strategy import StrategySpec

STATIC = StrategySpec(
    name="allspy",
    canary=(),
    offensive=(),
    defensive=(),
    top_n_offensive=0,
    top_n_defensive=0,
    static_weights={"SPY": 1.0},
)

#: 정적 60/40 — 드리프트 복원 비용(TB-5)을 재는 데 쓴다.
MIX = StrategySpec(
    name="mix",
    canary=(),
    offensive=(),
    defensive=(),
    top_n_offensive=0,
    top_n_defensive=0,
    static_weights={"SPY": 0.6, "IEF": 0.4},
)

#: SMA13 으로 SPY·IEF 중 하나를 고른다. `_daily()` 에서는 SPY 가 늘 이긴다.
PICK = StrategySpec(
    name="pick",
    canary=(),
    offensive=("SPY", "IEF"),
    defensive=("SPY", "IEF"),
    top_n_offensive=1,
    top_n_defensive=1,
    selection="sma13",
)


def _daily(n_months: int = 40, monthly_step: float = 0.01) -> pd.DataFrame:
    idx = pd.date_range("2010-01-01", periods=n_months * 21, freq="B")
    ramp = (1 + monthly_step) ** (np.arange(len(idx)) / 21)
    return pd.DataFrame({"SPY": 100.0 * ramp, "IEF": 100.0 * np.ones(len(idx))}, index=idx)


class TestRunBacktest:
    def test_static_full_allocation_tracks_the_asset(self) -> None:
        daily = _daily()
        out = run_backtest(STATIC, daily, cost_bps=0.0)

        monthly = daily["SPY"].resample("ME").last()
        expected = monthly.iloc[-1] / monthly.iloc[len(monthly) - len(out.returns) - 1] - 1
        assert (1 + out.returns).prod() - 1 == pytest.approx(expected, rel=1e-6)

    def test_costs_reduce_returns(self) -> None:
        daily = _daily()
        free = run_backtest(STATIC, daily, cost_bps=0.0)
        costly = run_backtest(STATIC, daily, cost_bps=100.0)

        assert costly.equity.iloc[-1] < free.equity.iloc[-1]

    def test_static_allocation_pays_no_turnover_cost_after_entry(self) -> None:
        """비중이 안 바뀌면 회전이 없다 — 비용을 매달 물리면 안 된다."""
        daily = _daily()
        free = run_backtest(STATIC, daily, cost_bps=0.0)
        costly = run_backtest(STATIC, daily, cost_bps=100.0)

        gap = free.equity.iloc[-1] - costly.equity.iloc[-1]
        assert gap < free.equity.iloc[-1] * 0.02

    def test_no_lookahead_signal_uses_prior_month_close(self) -> None:
        """t월말 신호로 t+1월 수익을 얻는다. 같은 달 수익을 쓰면 룩어헤드다."""
        daily = _daily()
        out = run_backtest(STATIC, daily, cost_bps=0.0)
        monthly = daily["SPY"].resample("ME").last()

        assert out.returns.index[-1] == monthly.index[-1]
        assert len(out.returns) < len(monthly)

        # 인덱스 정렬만으로는 `.shift(-1)` 을 지워도(같은 달 수익 사용) 안 걸린다 —
        # 값 자체가 실제 월별 수익률과 일치하는지까지 확인한다.
        expected = monthly.pct_change(fill_method=None)
        pd.testing.assert_series_equal(
            out.returns, expected.reindex(out.returns.index), check_names=False
        )

    def test_equity_and_returns_are_consistent(self) -> None:
        out = run_backtest(STATIC, _daily(), cost_bps=10.0)

        assert out.equity.iloc[-1] == pytest.approx(
            out.equity.iloc[0] * (1 + out.returns).prod(), rel=1e-9
        )

    def test_defensive_ratio_is_zero_for_static(self) -> None:
        assert run_backtest(STATIC, _daily(), cost_bps=0.0).defensive_ratio == 0.0

    def test_mid_series_missing_price_raises_instead_of_silently_skipping(self) -> None:
        """구간 중간의 가격 공백은 조용히 건너뛰면 안 된다 — 예외로 드러나야 한다.

        pandas `pct_change` 의 기본 `fill_method='pad'` 는 결측월을 직전 값으로
        메워 0% 수익으로 둔갑시킨다. 그 상태에서는 이 결측이 절대 감지되지
        않는다 — 이 테스트는 그 절단이 새어나가지 않는지를 확인한다.
        """
        daily = _daily().copy()
        # resample("ME").last() 는 그룹 내 NaN 을 건너뛰고 직전 유효값을 쓴다 —
        # 월말 하루만 지워서는 결측이 재현되지 않는다. 구간 중간 한 달 전체를
        # 지워야 해당 월말가가 실제로 NaN 이 된다.
        months = daily.index.to_period("M")
        gap_month = months.unique()[20]  # 구간 중간의 한 달
        daily.loc[months == gap_month, "SPY"] = np.nan

        with pytest.raises(ValueError, match="수익률 결측"):
            run_backtest(STATIC, daily, cost_bps=0.0)

    def test_missing_month_of_an_unheld_ticker_leaves_no_hole(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """TB-2 회귀: 보유하지 않는 티커의 결측 월이 결정월을 조용히 지우면 안 된다.

        예전 구현은 `mom.dropna(how="any", subset=needed)` 로 IEF 의 결측 월 하나 때문에
        결정월 5개(13612W 의 1·3·6·12개월 차분)를 경고 없이 지웠다 — 출력 수익률에
        구멍이 났다. 이제 그 달들은 IEF 를 뺀 채 판정되고(늘 SPY), 경고가 남는다.
        """
        caplog.set_level(logging.WARNING, logger="opt_portfolio.taa.backtest")
        clean = _daily()
        gapped = clean.copy()
        months = gapped.index.to_period("M")
        gapped.loc[months == months.unique()[20], "IEF"] = np.nan

        base = run_backtest(PICK, clean, cost_bps=0.0)
        out = run_backtest(PICK, gapped, cost_bps=0.0)

        pd.testing.assert_series_equal(out.returns, base.returns)
        assert "결측" in caplog.text

    def test_static_mix_pays_cost_to_restore_drifted_weights(self) -> None:
        """TB-5 회귀: 회전은 직전 **목표**가 아니라 드리프트한 **실제** 비중 대비다.

        60/40 은 SPY 가 오르면 매달 60/40 으로 되돌리는 실제 매매가 있다. 예전에는
        목표가 안 바뀐다는 이유로 진입 뒤 비용이 0 이었다(낙관, CLAUDE.md §1-b).
        """
        daily = _daily()
        free = run_backtest(MIX, daily, cost_bps=0.0)
        costly = run_backtest(MIX, daily, cost_bps=100.0)
        gap = (free.returns - costly.returns).to_numpy()

        assert gap[0] == pytest.approx(0.01)  # 진입 — 회전 1
        assert (gap[1:] > 0).all()

        # 둘째 달 회전 = 첫 달 드리프트 후 비중과 60/40 의 차이 (IEF 는 평탄, 수익 0)
        g0 = float(free.returns.iloc[0])
        r_spy = g0 / 0.6
        drift_spy = 0.6 * (1 + r_spy) / (1 + g0)
        drift_ief = 0.4 / (1 + g0)
        turnover = abs(0.6 - drift_spy) + abs(0.4 - drift_ief)
        assert gap[1] == pytest.approx(turnover * 0.01)

    def test_no_month_to_realize_raises(self) -> None:
        """TB-8 회귀: 결정월이 마지막 달 하나뿐이면 빈 결과가 아니라 예외다."""
        daily = _daily()
        last = daily.resample("ME").last().index[-1]

        with pytest.raises(ValueError, match="수익을 매길 달이 없다"):
            run_backtest(STATIC, daily, start=last, cost_bps=0.0)
