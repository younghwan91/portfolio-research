"""
Unit tests for Portfolio — position management and rebalancing logic.
Tests mock external price fetching to avoid network calls.
"""

from __future__ import annotations

from typing import Any

import pandas as pd
import pytest

from opt_portfolio.core import portfolio as portfolio_module
from opt_portfolio.core.cache import YF_TIMEOUT_SECONDS
from opt_portfolio.core.portfolio import Portfolio, Position, PriceFetchError


def _stub_prices(monkeypatch: pytest.MonkeyPatch, prices: dict[str, float]) -> None:
    """`Portfolio._fetch_current_prices` 를 고정 가격으로 바꾼다 — 네트워크를 타지 않는다."""

    def fake(self: Portfolio, tickers: list[str]) -> dict[str, float]:
        return {t: prices[t] for t in tickers}

    monkeypatch.setattr(Portfolio, "_fetch_current_prices", fake)


class FakeTicker:
    """`yf.Ticker` 대역. `infos` 에 없는 티커는 `info` 접근에서 실패한다."""

    infos: dict[str, dict[str, Any]] = {}
    histories: dict[str, pd.DataFrame] = {}
    history_kwargs: list[dict[str, Any]] = []

    def __init__(self, ticker: str) -> None:
        self.ticker = ticker

    @property
    def info(self) -> dict[str, Any]:
        if self.ticker not in self.infos:
            raise ConnectionError(f"timeout for {self.ticker}")
        return self.infos[self.ticker]

    def history(self, **kwargs: Any) -> pd.DataFrame:
        FakeTicker.history_kwargs.append(kwargs)
        return self.histories.get(self.ticker, pd.DataFrame())


@pytest.fixture()
def fake_yf(monkeypatch: pytest.MonkeyPatch) -> type[FakeTicker]:
    FakeTicker.infos = {}
    FakeTicker.histories = {}
    FakeTicker.history_kwargs = []
    monkeypatch.setattr(portfolio_module.yf, "Ticker", FakeTicker)
    return FakeTicker


class TestPortfolioInit:
    def test_empty_portfolio(self) -> None:
        p = Portfolio()
        assert p.positions == {}
        assert p.cash == 0.0

    def test_holdings_dict_creates_positions(self) -> None:
        p = Portfolio({"SPY": 10, "TLT": 5})
        assert "SPY" in p.positions
        assert "TLT" in p.positions
        assert p.positions["SPY"].shares == 10

    def test_zero_shares_excluded(self) -> None:
        p = Portfolio({"SPY": 0, "TLT": 5})
        assert "SPY" not in p.positions
        assert "TLT" in p.positions

    def test_from_dict_class_method(self) -> None:
        p = Portfolio.from_dict({"GLD": 3})
        assert p.positions["GLD"].shares == 3


class TestTotalValue:
    def test_empty_portfolio_zero_value(self) -> None:
        p = Portfolio()
        assert p.total_value == 0.0

    def test_cash_included_in_total(self) -> None:
        p = Portfolio()
        p.cash = 1000.0
        assert p.total_value == 1000.0

    def test_positions_plus_cash(self) -> None:
        p = Portfolio({"SPY": 2})
        p.positions["SPY"].current_price = 400.0
        p.cash = 200.0
        assert p.total_value == 1000.0


class TestGetAllocation:
    # get_allocation() 은 update_prices() 로 현재가를 다시 받는다. 예전 테스트는 그 호출이
    # 실제 yfinance 로 나갔고, 실패해도 경고만 남아 통과했다. 이제 빠진 가격은 예외라
    # (A 3-4) 가격 조회를 고정값으로 바꾼다.
    def test_returns_dataframe(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _stub_prices(monkeypatch, {"SPY": 100.0})
        p = Portfolio({"SPY": 1})
        result = p.get_allocation()
        assert isinstance(result, pd.DataFrame)
        assert result.loc["SPY", "Price"] == 100.0

    def test_allocations_sum_to_100(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _stub_prices(monkeypatch, {"SPY": 400.0, "TLT": 140.0})
        p = Portfolio({"SPY": 2, "TLT": 3})
        df = p.get_allocation()
        pct_col = [
            c for c in df.columns if "%" in c or "weight" in c.lower() or "alloc" in c.lower()
        ]
        if pct_col:
            total = df[pct_col[0]].sum()
            assert abs(total - 100.0) < 0.1

    def test_empty_portfolio_empty_dataframe(self) -> None:
        p = Portfolio()
        result = p.get_allocation()
        assert len(result) == 0


class TestPositionValue:
    def test_market_value_computed(self) -> None:
        pos = Position(ticker="SPY", shares=10, current_price=400.0)
        assert pos.market_value == 4000.0

    def test_unrealized_pnl(self) -> None:
        pos = Position(ticker="SPY", shares=5, current_price=410.0, average_cost=400.0)
        assert pos.unrealized_pnl == 50.0

    def test_unrealized_pnl_pct(self) -> None:
        pos = Position(ticker="SPY", shares=2, current_price=110.0, average_cost=100.0)
        assert abs(pos.unrealized_pnl_pct - 10.0) < 1e-6


class TestFetchCurrentPrices:
    """A 3-4: 빠진 현재가를 경고만 남기고 빼지 않는다, 타임아웃을 명시한다."""

    def test_all_prices_returned(self, fake_yf: type[FakeTicker]) -> None:
        fake_yf.infos = {"SPY": {"regularMarketPrice": 400.0}, "TLT": {"regularMarketPrice": 90}}
        prices = Portfolio()._fetch_current_prices(["SPY", "TLT"])
        assert prices == {"SPY": 400.0, "TLT": 90.0}

    def test_failed_ticker_raises(self, fake_yf: type[FakeTicker]) -> None:
        fake_yf.infos = {"SPY": {"regularMarketPrice": 400.0}}
        # 예전에는 TLT 를 결과에서 빼고 경고만 남겼다 → 포트폴리오 가치 과소
        with pytest.raises(PriceFetchError, match="TLT"):
            Portfolio()._fetch_current_prices(["SPY", "TLT"])

    def test_history_fallback_uses_timeout(self, fake_yf: type[FakeTicker]) -> None:
        index = pd.to_datetime(["2026-12-04"])
        fake_yf.infos = {"GLD": {}}
        fake_yf.histories = {"GLD": pd.DataFrame({"Close": [250.0]}, index=index)}
        assert Portfolio()._fetch_current_prices(["GLD"]) == {"GLD": 250.0}
        assert fake_yf.history_kwargs == [{"period": "1d", "timeout": YF_TIMEOUT_SECONDS}]

    def test_no_price_anywhere_raises(self, fake_yf: type[FakeTicker]) -> None:
        fake_yf.infos = {"BIL": {"regularMarketPrice": None}}
        with pytest.raises(PriceFetchError, match="BIL"):
            Portfolio()._fetch_current_prices(["BIL"])

    @pytest.mark.parametrize("bad", [0.0, -1.0, float("nan")])
    def test_non_positive_or_nan_price_raises(self, fake_yf: type[FakeTicker], bad: float) -> None:
        fake_yf.infos = {"SPY": {"regularMarketPrice": bad}}
        with pytest.raises(PriceFetchError, match="SPY"):
            Portfolio()._fetch_current_prices(["SPY"])

    def test_update_prices_raises_instead_of_keeping_stale_price(
        self, fake_yf: type[FakeTicker]
    ) -> None:
        p = Portfolio({"SPY": 1, "TLT": 1})
        fake_yf.infos = {"SPY": {"regularMarketPrice": 400.0}}
        # 예전에는 TLT 가 0 달러로 남은 채 total_value 가 계산됐다
        with pytest.raises(PriceFetchError, match="TLT"):
            p.update_prices()

    def test_rebalance_raises_when_selected_etf_price_missing(
        self, fake_yf: type[FakeTicker]
    ) -> None:
        fake_yf.infos = {t: {"regularMarketPrice": 100.0} for t in ["SPY", "TLT", "GLD", "BIL"]}
        p = Portfolio({"SPY": 10})
        # 예전에는 EFA 를 빼고 계산해 목표 50% 가 비어 있는 추천이 나왔다
        with pytest.raises(PriceFetchError, match="EFA"):
            p.calculate_rebalance("EFA", additional_cash=1000.0)
