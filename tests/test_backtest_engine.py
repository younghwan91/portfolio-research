"""
레거시 `BacktestEngine`·`DataFetcher` 회귀 테스트 — FakeCache 와 모멘텀 대역으로 돈다.

- A 1-15: 건너뛴 달 때문에 수익률 날짜 라벨이 밀리지 않는다, CAGR 은 실제 구간으로 잰다.
- A 1-17: `DataFetcher` 가 자산 일부가 빠진 패널을 받아들이지 않는다.
- `compare_with_benchmark`: 공통 달이 2개 미만이면 beta·alpha 가 NaN 이다.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from opt_portfolio.analysis import backtest as backtest_module
from opt_portfolio.analysis.backtest import (
    BacktestEngine,
    BacktestResult,
    _actual_years,
    _build_series,
)
from opt_portfolio.analysis.data_fetcher import DataFetcher
from opt_portfolio.analysis.metrics import calculate_cagr
from opt_portfolio.config import ASSETS
from opt_portfolio.strategies import momentum as momentum_module
from tests.conftest import FakeCache

ALL_TICKERS = sorted(
    set(ASSETS.AGGRESSIVE_TICKERS) | set(ASSETS.PROTECTIVE_TICKERS) | {"SPY", "TLT", "GLD", "BIL"}
)


def _prices(tickers: list[str], years: float = 3.0) -> pd.DataFrame:
    """오늘까지의 영업일 가격 — 티커마다 다른 일정 성장률."""
    end = pd.Timestamp.today().normalize()
    index = pd.bdate_range(end=end, periods=int(years * 252))
    data = {
        t: 100.0 * np.cumprod(np.full(len(index), 1.0 + 0.0001 * (i + 1)))
        for i, t in enumerate(tickers)
    }
    return pd.DataFrame(data, index=index)


class StubMomentum:
    """`MomentumAnalyzer.calculate_momentum_series` 대역.

    공격 자산 호출을 달 번호로 센다. `skip_months` 의 달에는 빈 표를 돌려준다(모멘텀 이력
    부족과 같다). `defensive_months` 의 달에는 공격 점수를 음수로 줘서 방어 모드로 만든다.
    `empty_prot_months` 의 달에는 방어 점수를 빈 표로 준다 — 전략 비교 백테스트는 방어
    모드인데 고를 자산이 없으면 그 달을 건너뛴다.
    """

    def __init__(
        self,
        skip_months: set[int],
        defensive_months: set[int] | None = None,
        empty_prot_months: set[int] | None = None,
    ) -> None:
        self.skip_months = skip_months
        self.defensive_months = defensive_months or set()
        self.empty_prot_months = empty_prot_months or set()
        self.month = 0

    def calculate_momentum_series(
        self, hist_data: pd.DataFrame, tickers: list[str]
    ) -> pd.DataFrame:
        last = hist_data.index[-1:]
        if list(tickers) == list(ASSETS.AGGRESSIVE_TICKERS):
            self.month += 1
            if self.month in self.skip_months:
                return pd.DataFrame()
            sign = -1.0 if self.month in self.defensive_months else 1.0
            scores = [sign * (len(tickers) - i) for i in range(len(tickers))]
            return pd.DataFrame([scores], index=last, columns=list(tickers))
        if self.month in self.empty_prot_months:
            return pd.DataFrame()
        scores = [float(i + 1) for i in range(len(tickers))]
        return pd.DataFrame([scores], index=last, columns=list(tickers))


@pytest.fixture()
def fake_cache(monkeypatch: pytest.MonkeyPatch) -> FakeCache:
    fake = FakeCache(_prices(ALL_TICKERS))
    monkeypatch.setattr(backtest_module, "get_cache", lambda: fake)
    monkeypatch.setattr(momentum_module, "get_cache", lambda: fake)
    return fake


def _engine(stub: StubMomentum) -> BacktestEngine:
    engine = BacktestEngine(initial_capital=10_000.0, transaction_cost=0.001)
    engine.momentum_analyzer = stub  # type: ignore[assignment]  # 덕 타이핑 대역
    return engine


class TestSkippedMonthLabels:
    """A 1-15: 예전에는 날짜를 `continue` 전에 기록해 건너뛴 달 뒤 수익률이 앞 달 라벨을 달았다."""

    def test_dynamic_returns_keep_their_own_month(self, fake_cache: FakeCache) -> None:
        stub = StubMomentum(skip_months={2})
        result = _engine(stub).run_dynamic_vaa_backtest(years=1)

        tx_dates = [t["date"] for t in result.transactions]
        assert list(result.returns.index) == tx_dates
        assert result.returns.tolist() == [t["return"] for t in result.transactions]
        assert len(result.returns) == stub.month - 1
        assert list(result.equity_curve.index[1:]) == tx_dates
        assert result.equity_curve.index[0] < result.returns.index[0]

    def test_first_months_skipped_starts_curve_at_first_rebalance(
        self, fake_cache: FakeCache
    ) -> None:
        stub = StubMomentum(skip_months={1, 2, 3})
        result = _engine(stub).run_dynamic_vaa_backtest(years=1)

        eq = result.equity_curve
        # 첫 점은 실제로 처음 리밸런싱한 날이다 — 그 다음 달 말이 첫 수익률 라벨이다
        assert eq.index[0] < result.returns.index[0]
        assert (result.returns.index[0] - eq.index[0]).days <= 31
        # CAGR 분모는 요청한 1년이 아니라 실제 구간이다
        last_price = fake_cache.prices.index.max()
        span = (min(eq.index[-1], last_price) - eq.index[0]).days / 365.25
        assert span < 1.0
        expected = calculate_cagr(result.initial_capital, result.final_capital, span)
        assert result.cagr == pytest.approx(expected)

    def test_defensive_ratio_counts_only_run_months(self, fake_cache: FakeCache) -> None:
        stub = StubMomentum(skip_months={2}, defensive_months={3})
        result = _engine(stub).run_dynamic_vaa_backtest(years=1)
        # 예전 분모는 마지막 월말·건너뛴 달까지 센 월말 수(= 돌린 달 + 2)였다
        assert result.defensive_ratio == pytest.approx(1 / len(result.returns))
        assert result.transactions[1]["mode"] == "defensive"

    def test_strategy_comparison_labels_and_defensive_count(self, fake_cache: FakeCache) -> None:
        # 2번째 달: 모멘텀 없음(전 전략 건너뜀), 4번째 달: 방어 모드인데 방어 점수 없음(건너뜀)
        stub = StubMomentum(skip_months={2}, defensive_months={4}, empty_prot_months={4})
        results = _engine(stub).run_vaa_backtest(years=1, strategies=["Current", "Delta"])

        for result in results.values():
            tx_dates = [t["date"] for t in result.transactions]
            assert list(result.returns.index) == tx_dates
            assert list(result.equity_curve.index[1:]) == tx_dates
            assert len(result.returns) == stub.month - 2
            # 건너뛴 방어 달을 방어 모드로 세지 않는다
            assert result.defensive_ratio == 0.0

    def test_no_month_computed_raises(self, fake_cache: FakeCache) -> None:
        stub = StubMomentum(skip_months=set(range(1, 100)))
        with pytest.raises(ValueError, match="하나도 없다"):
            _engine(stub).run_dynamic_vaa_backtest(years=1)


class TestSeriesHelpers:
    def test_build_series_uses_recorded_periods_only(self) -> None:
        m = pd.date_range("2020-01-31", periods=5, freq="ME")
        periods = [(m[0], m[1]), (m[2], m[3])]  # m[1]→m[2] 는 건너뛰었다
        equity, rets = _build_series(periods, [100.0, 110.0, 99.0], [0.1, -0.1], 5, "t")
        assert list(rets.index) == [m[1], m[3]]
        assert list(equity.index) == [m[0], m[1], m[3]]

    def test_build_series_length_mismatch_raises(self) -> None:
        m = pd.date_range("2020-01-31", periods=3, freq="ME")
        with pytest.raises(ValueError, match="길이 불일치"):
            _build_series([(m[0], m[1])], [100.0], [0.1], 3, "t")

    def test_actual_years_clips_future_month_end(self) -> None:
        # 마지막 라벨은 아직 끝나지 않은 달의 월말(미래 날짜)이다
        eq = pd.Series([1.0, 1.1], index=pd.to_datetime(["2025-12-31", "2026-12-31"]))
        years = _actual_years(eq, pd.Timestamp("2026-12-07"))
        assert years == pytest.approx(341 / 365.25)


class TestDataFetcherMissingTicker:
    """A 1-17: 예전에는 `empty` 만 봐서 자산 일부가 빠진 패널로 VAA 가 돌았다."""

    def test_missing_ticker_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        partial = [t for t in ALL_TICKERS if t != "EEM"]
        fake = FakeCache(_prices(partial))
        monkeypatch.setattr(momentum_module, "get_cache", lambda: fake)
        with pytest.raises(ValueError, match="EEM"):
            DataFetcher(cache=fake).fetch_all_asset_data(years=1)

    def test_complete_panel_passes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = FakeCache(_prices(ALL_TICKERS))
        monkeypatch.setattr(momentum_module, "get_cache", lambda: fake)
        out = DataFetcher(cache=fake).fetch_all_asset_data(years=1)
        assert set(out.columns) == set(ALL_TICKERS)


class TestCompareWithBenchmark:
    def test_single_common_month_gives_nan_beta_and_alpha(self, fake_cache: FakeCache) -> None:
        m = pd.date_range(end=fake_cache.prices.index.max(), periods=3, freq="ME")
        # 시작을 m[0] 열흘 전으로 둬서 벤치마크 월말 가격이 m[0]·m[1] 두 개 생긴다
        # (m[0] 이 주말이어도) → 벤치마크 월 수익률은 m[1] 하나
        start = m[0] - pd.Timedelta(days=10)
        result = BacktestResult(
            strategy_name="t",
            initial_capital=100.0,
            final_capital=101.0,
            equity_curve=pd.Series([100.0, 101.0], index=[start, m[1]]),
            returns=pd.Series([0.01], index=[m[1]]),
            transactions=[],
        )
        out = _engine(StubMomentum(set())).compare_with_benchmark(result, "SPY")
        # 관측 1개로는 beta 를 정할 수 없다 — 예전의 1.0 같은 그럴듯한 값이 아니라 NaN
        assert math.isnan(out["beta"])
        assert math.isnan(out["alpha"])
        assert math.isnan(out["information_ratio"])
        assert math.isfinite(out["benchmark_cagr"])
