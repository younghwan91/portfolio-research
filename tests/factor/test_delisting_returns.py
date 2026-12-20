"""
상장폐지 수익률 (#145) — 실적 사유로 폐지된 종목을 마지막 거래가에 판 것으로 두지 않는다.

엔진은 폐지 뒤 NaN 수익률을 0(현금)으로 본다. 파산·규정 위반 폐지 종목은 마지막 거래가에
팔 수 없으므로 그대로 두면 낙관 쪽이다. 폐지 다음 거래일에 −30%(Shumway 1997)를 넣는다.
"""

from __future__ import annotations

import logging

import pandas as pd
import pytest

from opt_portfolio.factor.backtest.costs import CostModel
from opt_portfolio.factor.backtest.engine import (
    PERFORMANCE_DELISTING_RETURN,
    BacktestConfig,
    apply_delisting_returns,
    close_to_close_returns,
    run_backtest,
)
from opt_portfolio.factor.data.store import PITStore
from opt_portfolio.factor.dsl.context import PanelContext
from opt_portfolio.factor.pipeline import FactorPipeline

DATES = pd.bdate_range("2021-01-01", periods=60)
LAST = DATES[29]  # 폐지 종목의 마지막 거래일


def _close() -> pd.DataFrame:
    close = pd.DataFrame({"BUST": 10.0, "BOUGHT": 10.0, "LIVE": 10.0}, index=DATES, dtype=float)
    close.loc[close.index > LAST, ["BUST", "BOUGHT"]] = float("nan")
    return close


def _delistings() -> pd.DataFrame:
    return pd.DataFrame(
        {"date": [LAST, LAST], "kind": ["performance", "merger"]},
        index=pd.Index(["BUST", "BOUGHT"], name="ticker"),
    )


class TestApply:
    def test_performance_delisting_loses_rate_on_next_day(self) -> None:
        close = _close()
        rets = close_to_close_returns(close)
        n = apply_delisting_returns(rets, close, _delistings())

        assert n == 1
        assert PERFORMANCE_DELISTING_RETURN == pytest.approx(-0.30)
        assert rets.loc[DATES[30], "BUST"] == pytest.approx(-0.30)
        assert rets.loc[DATES[31] :, "BUST"].isna().all(), "폐지 뒤 행은 NaN 그대로여야 한다"

    def test_merger_delisting_is_untouched(self) -> None:
        close = _close()
        rets = close_to_close_returns(close)
        apply_delisting_returns(rets, close, _delistings())

        assert pd.isna(rets.loc[DATES[30], "BOUGHT"])

    def test_truncated_window_is_not_a_delisting(self) -> None:
        """--end 로 폐지 전에 자르면 마지막 관측은 폐지가 아니다."""
        close = _close().loc[: DATES[20]]
        rets = close_to_close_returns(close)

        assert apply_delisting_returns(rets, close, _delistings()) == 0

    def test_backtest_holding_a_bust_stock_takes_the_loss(self) -> None:
        close = _close()
        scores = pd.DataFrame({"BUST": 2.0, "BOUGHT": 1.0, "LIVE": 0.0}, index=DATES)
        config = BacktestConfig(n_stocks=1, rebalance="QE", max_weight=1.0, cost=CostModel.zero())
        rets = close_to_close_returns(close)
        apply_delisting_returns(rets, close, _delistings())

        with_loss = run_backtest(close, scores, config, returns=rets, start=DATES[0])
        dropped = run_backtest(close, scores, config, start=DATES[0])

        assert with_loss.returns.loc[DATES[30]] == pytest.approx(-0.30)
        assert dropped.returns.loc[DATES[30]] == 0.0, "옛 동작: 마지막 거래가에 판 셈"


class TestPipeline:
    def test_pipeline_returns_include_delisting(self) -> None:
        ctx = PanelContext(daily={"close": _close()}, delistings=_delistings())
        rets = FactorPipeline(ctx).daily_returns()

        assert rets.loc[DATES[30], "BUST"] == pytest.approx(-0.30)

    def test_missing_events_warn(self, caplog: pytest.LogCaptureFixture) -> None:
        ctx = PanelContext(daily={"close": _close()})
        with caplog.at_level(logging.WARNING):
            rets = FactorPipeline(ctx).daily_returns()

        assert pd.isna(rets.loc[DATES[30], "BUST"])
        assert "낙관" in caplog.text


class TestStoreClassification:
    def test_reasons_on_the_delisting_day(self) -> None:
        rows = [
            ("BUST", "2021-02-11", "delisted"),
            ("BUST", "2021-02-11", "bankruptcyliquidation"),
            ("BOUGHT", "2021-02-11", "delisted"),
            ("BOUGHT", "2021-02-11", "acquisitioncash"),
            ("ODD", "2021-02-11", "delisted"),
            ("OLD", "2015-01-02", "regulatorydelisting"),  # 다른 날 — 사유가 아니다
            ("OLD", "2021-02-11", "delisted"),
        ]
        with PITStore(":memory:") as store:
            store.upsert_actions(pd.DataFrame(rows, columns=["ticker", "date", "action"]))
            events = store.delisting_events()

        assert events is not None
        assert events.loc["BUST", "kind"] == "performance"
        assert events.loc["BOUGHT", "kind"] == "merger"
        assert events.loc["ODD", "kind"] == "unknown"
        assert events.loc["OLD", "kind"] == "unknown"
        assert events.loc["BUST", "date"] == pd.Timestamp("2021-02-11")
