"""
횡단면 범위와 근거 수 — 살 수 없는 종목과 한 달짜리 IC 가 점수를 바꾸지 않는다 (2026-12-24 리뷰).

패널에는 그날 유니버스 밖인 종목(나중에 지수에 들어올 종목, 벤치마크)도 실려 있다. 순위·윈저·
중립화를 패널 전체로 하면 그 종목들이 지금 구성종목의 점수를 바꾼다 — 구성을 통한 look-ahead 다.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import pytest

import opt_portfolio.factor.library  # noqa: F401 — 팩터 등록
from opt_portfolio.factor.backtest.engine import BacktestConfig
from opt_portfolio.factor.data.store import PITStore
from opt_portfolio.factor.dsl.context import PanelContext
from opt_portfolio.factor.pipeline import FactorPipeline, StrategyConfig
from opt_portfolio.factor.research.regime import Regime
from opt_portfolio.factor.research.selection import select_factors, select_factors_residual
from opt_portfolio.factor.universe.filters import UniverseConfig

DAYS = pd.bdate_range("2016-01-01", periods=900)
MEMBERS = [f"M{i:02d}" for i in range(30)]
FUTURE = [f"F{i:02d}" for i in range(30)]  # 표본 안에서 한 번도 편입되지 않는 종목


def _universe(index: str | None) -> UniverseConfig:
    return UniverseConfig(
        index_membership=index,
        exclude_financials=False,
        exclude_distressed=False,
        exclude_china=False,
        exclude_ptp=False,
        min_price_usd=0.0,
        min_adv_usd=0.0,
    )


def _config(index: str | None = "sp500", **kwargs: object) -> StrategyConfig:
    return StrategyConfig(
        factors=("MOM_12_1", "MOM_6M", "MOM_1M"),
        subscribed=("SEP",),
        universe=_universe(index),
        backtest=BacktestConfig(n_stocks=5, rebalance="ME", max_weight=1.0),
        **kwargs,  # type: ignore[arg-type]
    )


def _ctx(tickers: list[str]) -> PanelContext:
    """티커마다 고정된 시드 — 다른 종목을 더해도 그 종목의 가격은 같다."""
    prices = {}
    for name in [*tickers, "SPY"]:
        rng = np.random.default_rng(sum(ord(c) * 31**k for k, c in enumerate(name)))
        drift = 0.002 if name.startswith("F") else 0.0003
        prices[name] = 50 * np.exp(np.cumsum(rng.normal(drift, 0.02, len(DAYS))))
    close = pd.DataFrame(prices, index=DAYS)
    member = pd.DataFrame(False, index=DAYS, columns=close.columns)
    member[MEMBERS] = True
    return PanelContext(daily={"close": close}, index_membership={"sp500": member})


class TestIneligibleNamesDoNotMoveScores:
    @pytest.mark.parametrize("regime", [False, True])
    def test_adding_future_members_changes_nothing(self, regime: bool) -> None:
        config = _config(regime_conditional=regime)
        narrow = FactorPipeline(_ctx(MEMBERS)).run(config)
        wide = FactorPipeline(_ctx(MEMBERS + FUTURE)).run(config)

        assert len(narrow.holdings) > 20
        cols = narrow.holdings.columns
        pd.testing.assert_frame_equal(wide.holdings.reindex(columns=cols), narrow.holdings)
        pd.testing.assert_series_equal(wide.returns, narrow.returns)

    def test_selected_scores_use_the_same_cross_section(self) -> None:
        config = _config(select_top_k=1)
        narrow = FactorPipeline(_ctx(MEMBERS)).selected_scores(config, DAYS[-1])
        wide = FactorPipeline(_ctx(MEMBERS + FUTURE)).selected_scores(config, DAYS[-1])

        pd.testing.assert_frame_equal(wide[MEMBERS], narrow[MEMBERS])
        assert wide[FUTURE].isna().all().all()

    @pytest.mark.parametrize("path", ["scores", "regime_scores", "selected_scores"])
    def test_universes_do_not_share_cached_scores(self, path: str) -> None:
        pipe = FactorPipeline(_ctx(MEMBERS + FUTURE))
        extra = {"train_end": DAYS[-1]} if path == "selected_scores" else {}
        members_only = getattr(pipe, path)(_config("sp500", select_top_k=1), **extra)
        everyone = getattr(pipe, path)(_config(None, select_top_k=1), **extra)
        if path == "selected_scores":  # 고른 팩터가 우연히 같아도 선택은 따로 해야 한다
            assert len(pipe._selection_cache) == 2

        assert members_only[FUTURE].isna().all().all()
        assert everyone[FUTURE].notna().any().all()


def test_benchmark_is_never_a_holding() -> None:
    """지수 조건도 시총 밴드도 없으면 SPY 가 필터를 통과해 종목처럼 담겼다."""
    ctx = _ctx(MEMBERS)
    ctx.daily["close"]["SPY"] = 50 * np.exp(0.01 * np.arange(len(DAYS)))  # 모멘텀 1위
    config = _config(None)
    pipe = FactorPipeline(ctx)

    assert not pipe.eligible(config)["SPY"].any()
    held = pipe.run(config).holdings
    assert len(held) > 20
    assert "SPY" not in held.columns or (held["SPY"] == 0).all()


class TestEvidenceCountsValidMonths:
    """`.mean()` 은 NaN 을 건너뛴다 — 행 수로 세면 한 달짜리 IC 가 60 달의 평균을 이긴다."""

    @pytest.mark.parametrize("select", [select_factors, select_factors_residual])
    def test_one_lucky_month_is_not_selected(self, select: object) -> None:
        rng = np.random.default_rng(3)
        dates = pd.date_range("2010-01-31", periods=70, freq="ME")
        cols = [f"T{i}" for i in range(60)]
        fwd = pd.DataFrame(rng.normal(size=(70, 60)), index=dates, columns=cols)
        steady = fwd * 0.3 + rng.normal(size=(70, 60))
        sparse = pd.DataFrame(np.nan, index=dates, columns=cols)
        sparse.iloc[10] = fwd.iloc[10]  # 한 달만, IC = 1

        got = select({"STEADY": steady, "SPARSE": sparse}, fwd, dates[-1], k=1)  # type: ignore[operator]
        assert got == ["STEADY"]

    def test_unknown_regime_keeps_equal_weights(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """'unknown' 은 히스토리 부족이라는 뜻이다 — 레짐처럼 묶어 가중하지 않는다."""
        import opt_portfolio.factor.pipeline as pipeline_module

        monkeypatch.setattr(
            pipeline_module,
            "classify",
            lambda close: pd.Series(Regime.UNKNOWN.value, index=close.index, dtype=object),
        )
        pipe = FactorPipeline(_ctx(MEMBERS))
        config = _config()
        conditional = pipe.regime_scores(config, min_months=12)
        equal = pipe.scores(config)
        pd.testing.assert_frame_equal(conditional[MEMBERS], equal[MEMBERS])


def test_quarter_filed_after_a_later_one_is_dropped(caplog: pytest.LogCaptureFixture) -> None:
    """3분기가 4분기보다 늦게 공시되면 뺀다 — TTM 에 공시 전 값이 들어가지 않고, 뒤 분기는 그대로 쓴다."""
    quarters = pd.to_datetime(["2019-06-30", "2019-09-30", "2019-12-31", "2020-03-31"])
    filed = pd.to_datetime(["2019-08-01", "2020-06-15", "2020-03-01", "2020-05-01"])
    rows = pd.DataFrame(
        {
            "ticker": "AAA",
            "calendardate": quarters,
            "datekey": filed,
            "revenue": [110.0, 120.0, 130.0, 140.0],
        }
    )
    with PITStore(":memory:") as store:
        store.upsert_fundamentals(rows)
        with caplog.at_level(logging.WARNING):
            frames, avail = store._load_quarterly("fundamentals", ["revenue"], None)

    assert avail is not None
    assert avail["AAA"].isna().tolist() == [False, True, False, False]
    assert frames["revenue"]["AAA"].isna().tolist() == [False, True, False, False]
    assert avail["AAA"].dropna().tolist() == [filed[0], filed[2], filed[3]]
    assert "늦게 공시된 분기 1칸" in caplog.text
