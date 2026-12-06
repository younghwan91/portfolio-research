"""
Portfolio Management Core Module

This module provides the core Portfolio class for managing holdings,
calculating allocations, and tracking performance.

퀀트 관점:
- 포트폴리오 가치 계산은 실시간 가격 기준
- 리밸런싱 오차 분석으로 실제 vs 목표 괴리 추적
- 거래 비용을 고려한 최적화 필요
"""

import logging
import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import pandas as pd
import yfinance as yf

from ..config import ALLOCATION, ASSETS
from .cache import YF_TIMEOUT_SECONDS

logger = logging.getLogger(__name__)


class PriceFetchError(RuntimeError):
    """요청한 티커 중 일부의 현재가를 가져오지 못했다 (A 3-4)."""


@dataclass
class Position:
    """Represents a single position in the portfolio.

    Attributes:
        ticker: 티커 심볼.
        shares: 보유 주식 수(정수).
        average_cost: 주당 평균 매입가(달러). 0 이면 모르는 것으로 보고 손익을 0 으로 낸다.
        current_price: 주당 현재가(달러). `Portfolio.update_prices()` 가 채운다.
    """

    ticker: str
    shares: int
    average_cost: float = 0.0
    current_price: float = 0.0

    @property
    def market_value(self) -> float:
        """Calculate current market value.

        Returns:
            `shares × current_price`(달러).
        """
        return self.shares * self.current_price

    @property
    def unrealized_pnl(self) -> float:
        """Calculate unrealized profit/loss.

        Returns:
            `(current_price − average_cost) × shares`(달러). 평균 매입가가 0 이하면 0.0.
        """
        if self.average_cost > 0:
            return (self.current_price - self.average_cost) * self.shares
        return 0.0

    @property
    def unrealized_pnl_pct(self) -> float:
        """Calculate unrealized P&L percentage.

        Returns:
            `(current_price / average_cost − 1) × 100`(%). 평균 매입가가 0 이하면 0.0.
        """
        if self.average_cost > 0:
            return ((self.current_price / self.average_cost) - 1) * 100
        return 0.0


@dataclass
class Transaction:
    """Represents a buy or sell transaction.

    Attributes:
        ticker: 티커 심볼.
        action: `'BUY'` 또는 `'SELL'`.
        shares: 거래 주식 수(양의 정수).
        price: 주당 가격(달러).
        timestamp: 거래 생성 시각. 기본값은 객체를 만든 시각(`datetime.now`).
    """

    ticker: str
    action: str  # 'BUY' or 'SELL'
    shares: int
    price: float
    timestamp: datetime = field(default_factory=datetime.now)

    @property
    def value(self) -> float:
        """Calculate transaction value.

        Returns:
            `shares × price`(달러). 매수·매도 모두 양수.
        """
        return self.shares * self.price

    @property
    def cost(self) -> float:
        """Calculate transaction cost (for BUY).

        Returns:
            매수면 `value`, 매도면 0.0(달러).
        """
        return self.value if self.action == "BUY" else 0.0

    @property
    def proceeds(self) -> float:
        """Calculate transaction proceeds (for SELL).

        Returns:
            매도면 `value`, 매수면 0.0(달러).
        """
        return self.value if self.action == "SELL" else 0.0


class Portfolio:
    """Portfolio management class.

    퀀트 조언:
    - 포트폴리오 관리의 핵심은 목표 배분 대비 현재 상태 추적
    - 정수 주식 제약으로 인한 오차는 불가피
    - 거래 비용을 고려한 최적화가 실제 수익에 중요

    Attributes:
        positions: 티커 → `Position`.
        cash: 보유 현금(달러). 생성 시 0.0.
        transactions: 거래 기록. 이 클래스 안에서는 채우지 않는다.
    """

    def __init__(self, holdings: dict[str, int] | None = None) -> None:
        """Initialize portfolio with optional holdings.

        Args:
            holdings: Dictionary of {ticker: shares}. 0 주 이하인 티커는 건너뛴다.
                `None` 이면 빈 포트폴리오.
        """
        self.positions: dict[str, Position] = {}
        self.cash: float = 0.0
        self.transactions: list[Transaction] = []

        if holdings:
            for ticker, shares in holdings.items():
                if shares > 0:
                    self.positions[ticker] = Position(ticker=ticker, shares=shares)

    @classmethod
    def from_dict(cls, holdings: dict[str, int]) -> "Portfolio":
        """Create portfolio from holdings dictionary.

        Args:
            holdings: Dictionary of {ticker: shares}.

        Returns:
            `cls(holdings)` 로 만든 새 포트폴리오.
        """
        return cls(holdings)

    def update_prices(self) -> None:
        """Update current prices for all positions.

        yfinance 로 현재가를 가져와 `Position.current_price` 를 고친다.

        Raises:
            PriceFetchError: 보유 티커 중 하나라도 가격을 못 가져왔을 때. 예전에는 그 티커의
                이전 가격(처음이면 0)이 남아 포트폴리오 가치가 과소 계산됐다 (A 3-4).
        """
        if not self.positions:
            return

        tickers = list(self.positions.keys())
        prices = self._fetch_current_prices(tickers)

        for ticker, position in self.positions.items():
            if ticker in prices:
                position.current_price = prices[ticker]

    def _fetch_current_prices(self, tickers: list[str]) -> dict[str, float]:
        """Fetch current prices for tickers.

        `regularMarketPrice` 가 있으면 그 값, 없으면 최근 1일 종가를 쓴다(타임아웃
        `YF_TIMEOUT_SECONDS` 명시). 양의 유한한 가격을 얻지 못한 티커가 하나라도 있으면
        예외를 던진다 — 예전에는 경고만 남기고 결과에서 빼서, 보유 종목이 0 달러로 계산되거나
        리밸런싱에서 조용히 빠졌다 (A 3-4, CLAUDE.md §1).

        Args:
            tickers: List of ticker symbols

        Returns:
            Dictionary of {ticker: price}(달러). 요청한 티커가 모두 담긴다.

        Raises:
            PriceFetchError: 가격을 못 가져온 티커가 있을 때(티커별 원인을 메시지에 담는다).
        """
        price_data: dict[str, float] = {}
        failures: dict[str, str] = {}

        for ticker in tickers:
            try:
                t = yf.Ticker(ticker)
                info = t.info
                price: Any = info.get("regularMarketPrice")
                if price is None:
                    hist = t.history(period="1d", timeout=YF_TIMEOUT_SECONDS)
                    price = hist["Close"].iloc[-1] if not hist.empty else None
            except Exception as e:
                logger.warning("Could not fetch price for %s: %s", ticker, e)
                failures[ticker] = repr(e)
                continue
            try:
                value = float(price) if price is not None else math.nan
            except (TypeError, ValueError):
                value = math.nan
            if not math.isfinite(value) or value <= 0:
                failures[ticker] = f"가격 없음 또는 비정상: {price!r}"
                continue
            price_data[ticker] = value

        if failures:
            raise PriceFetchError(f"현재가를 가져오지 못한 티커 {sorted(failures)}: {failures}")

        return price_data

    @property
    def total_value(self) -> float:
        """Calculate total portfolio value including cash.

        Returns:
            포지션 시장가치 합 + 현금(달러). 마지막으로 갱신된 가격 기준.
        """
        positions_value = sum(p.market_value for p in self.positions.values())
        return positions_value + self.cash

    @property
    def positions_value(self) -> float:
        """Calculate total value of all positions.

        Returns:
            포지션 시장가치 합(달러, 현금 제외).
        """
        return sum(p.market_value for p in self.positions.values())

    def get_allocation(self) -> pd.DataFrame:
        """Calculate current allocation percentages.

        먼저 `update_prices()` 로 가격을 갱신한다. 현금이 있으면 `CASH` 행을 덧붙인다.

        Returns:
            DataFrame with allocation details: `Ticker` 인덱스, `Shares`·`Price`·`Value`·
            `Weight (%)` 열. 포지션이 없으면 빈 DataFrame.
        """
        if not self.positions:
            return pd.DataFrame()

        self.update_prices()
        total = self.total_value

        data = []
        for ticker, position in self.positions.items():
            pct = (position.market_value / total * 100) if total > 0 else 0
            data.append(
                {
                    "Ticker": ticker,
                    "Shares": position.shares,
                    "Price": position.current_price,
                    "Value": position.market_value,
                    "Weight (%)": pct,
                }
            )

        if self.cash > 0:
            data.append(
                {
                    "Ticker": "CASH",
                    "Shares": 0,
                    "Price": 1.0,
                    "Value": self.cash,
                    "Weight (%)": (self.cash / total * 100) if total > 0 else 0,
                }
            )

        df = pd.DataFrame(data)
        df.set_index("Ticker", inplace=True)
        return df

    def calculate_rebalance(
        self,
        selected_etf: str,
        additional_cash: float = 0.0,
        target_allocations: dict[str, float] | None = None,
    ) -> dict[str, Any]:
        """Calculate rebalancing transactions to reach target allocation.

        퀀트 조언:
        - 정수 주식 제약으로 완벽한 배분은 불가능
        - 우선순위: 큰 편차 먼저 교정
        - 매도 후 매수 순서로 현금 흐름 최적화

        목표에 없는 종목은 전량 매도, 목표보다 많은 종목은 초과분을 내림한 주식 수만큼 매도한다.
        그다음 부족액이 큰 종목부터 남은 현금 안에서 매수한다. 주문을 실행하지 않고 추천만 낸다.

        Args:
            selected_etf: ETF selected by VAA strategy (gets 50%). 코어 종목(SPY·TLT·GLD·BIL)과
                겹치면 그 코어 비중을 더한다.
            additional_cash: Additional cash to invest(달러).
            target_allocations: Custom target allocations (optional). 티커 → 비중(0~1).
                `None` 이면 `ALLOCATION` 의 기본 비중을 쓴다.

        Returns:
            Dictionary with rebalancing recommendations. 주요 키: `transactions`(티커 →
            action·shares·price·cost 또는 proceeds), `optimized_portfolio`(티커 → 최종 주식 수),
            `allocation_errors`(티커 → 목표·실제 % 와 오차), `remaining_cash`,
            `final_portfolio_value`, `optimization_summary`. 가격을 받을 티커가 하나도
            없으면 `{"error": ...}` 만 담는다.

        Raises:
            PriceFetchError: 보유·코어·선택 티커 중 하나라도 현재가를 못 가져왔을 때 (A 3-4).
                예전에는 그 티커를 빼고 계산해 목표 비중을 채우지 못한 추천이 나왔다.
        """
        self.update_prices()

        # Get current prices including selected ETF
        all_tickers = list(self.positions.keys())
        core_tickers = list(ASSETS.CORE_TICKERS)

        for ticker in core_tickers + [selected_etf]:
            if ticker not in all_tickers:
                all_tickers.append(ticker)

        prices = self._fetch_current_prices(all_tickers)

        if not prices:
            return {"error": "Could not fetch price data"}

        # Calculate current values
        current_value = sum(
            self.positions[t].shares * prices.get(t, 0) for t in self.positions if t in prices
        )

        total_target_value = current_value + additional_cash

        # Define target allocations
        if target_allocations is None:
            target_allocations = {
                selected_etf: ALLOCATION.VAA_SELECTED_WEIGHT,
                "SPY": ALLOCATION.SPY_WEIGHT,
                "TLT": ALLOCATION.TLT_WEIGHT,
                "GLD": ALLOCATION.GLD_WEIGHT,
                "BIL": ALLOCATION.BIL_WEIGHT,
            }

            # Remove selected_etf from core if it's there
            if selected_etf in ["SPY", "TLT", "GLD", "BIL"]:
                core_weight = getattr(ALLOCATION, f"{selected_etf}_WEIGHT")
                target_allocations[selected_etf] = ALLOCATION.VAA_SELECTED_WEIGHT + core_weight

        # Calculate target values and shares
        target_values = {
            ticker: total_target_value * weight for ticker, weight in target_allocations.items()
        }

        # Calculate transactions
        transactions = {}
        total_sales = 0.0
        total_purchases = 0.0

        # Phase 1: Calculate sells
        for ticker in self.positions:
            if ticker not in target_allocations:
                # Sell entire position
                current_shares = self.positions[ticker].shares
                if current_shares > 0 and ticker in prices:
                    proceeds = current_shares * prices[ticker]
                    total_sales += proceeds
                    transactions[ticker] = Transaction(
                        ticker=ticker, action="SELL", shares=current_shares, price=prices[ticker]
                    )
            else:
                # Check if we need to reduce
                current_value_ticker = self.positions[ticker].shares * prices.get(ticker, 0)
                target_value_ticker = target_values.get(ticker, 0)

                if current_value_ticker > target_value_ticker:
                    excess = current_value_ticker - target_value_ticker
                    shares_to_sell = int(excess / prices[ticker])
                    if shares_to_sell > 0:
                        proceeds = shares_to_sell * prices[ticker]
                        total_sales += proceeds
                        transactions[ticker] = Transaction(
                            ticker=ticker,
                            action="SELL",
                            shares=shares_to_sell,
                            price=prices[ticker],
                        )

        # Available cash after sells
        available_cash = additional_cash + total_sales

        # Phase 2: Calculate buys
        shortfalls: list[dict[str, Any]] = []
        for ticker, target_value in target_values.items():
            current_shares = self.positions.get(ticker, Position(ticker, 0)).shares
            current_value_ticker = current_shares * prices.get(ticker, 0)

            # Account for sells
            if ticker in transactions and transactions[ticker].action == "SELL":
                current_value_ticker -= transactions[ticker].value

            shortfall = target_value - current_value_ticker
            if shortfall > 0 and ticker in prices:
                max_shares = int(shortfall / prices[ticker])
                shortfalls.append(
                    {
                        "ticker": ticker,
                        "shortfall": shortfall,
                        "max_shares": max_shares,
                        "price": prices[ticker],
                    }
                )

        # Sort by shortfall (largest first)
        shortfalls.sort(key=lambda x: x["shortfall"], reverse=True)

        # Execute purchases within cash constraints
        remaining_cash = available_cash
        for item in shortfalls:
            ticker = item["ticker"]
            max_affordable = int(remaining_cash / item["price"])
            shares_to_buy = min(item["max_shares"], max_affordable)

            if shares_to_buy > 0:
                cost = shares_to_buy * item["price"]
                remaining_cash -= cost
                total_purchases += cost

                if ticker in transactions:
                    # Had a sell, update to net transaction
                    net_shares = shares_to_buy - transactions[ticker].shares
                    if net_shares > 0:
                        transactions[ticker] = Transaction(
                            ticker=ticker, action="BUY", shares=net_shares, price=item["price"]
                        )
                    elif net_shares < 0:
                        transactions[ticker].shares = abs(net_shares)
                    else:
                        del transactions[ticker]
                else:
                    transactions[ticker] = Transaction(
                        ticker=ticker, action="BUY", shares=shares_to_buy, price=item["price"]
                    )

        # Calculate final allocations
        final_portfolio = {}
        for ticker in target_values:
            current_shares = self.positions.get(ticker, Position(ticker, 0)).shares
            if ticker in transactions:
                if transactions[ticker].action == "BUY":
                    final_portfolio[ticker] = current_shares + transactions[ticker].shares
                else:
                    final_portfolio[ticker] = current_shares - transactions[ticker].shares
            else:
                final_portfolio[ticker] = current_shares

        # Calculate allocation errors
        final_value = sum(final_portfolio[t] * prices.get(t, 0) for t in final_portfolio)
        allocation_errors = {}

        for ticker, target_weight in target_allocations.items():
            actual_value = final_portfolio.get(ticker, 0) * prices.get(ticker, 0)
            actual_weight = (actual_value / final_value * 100) if final_value > 0 else 0
            target_pct = target_weight * 100

            allocation_errors[ticker] = {
                "target_percentage": target_pct,
                "actual_percentage": actual_weight,
                "percentage_error": actual_weight - target_pct,
                "target_value": total_target_value * target_weight,
                "actual_value": actual_value,
            }

        return {
            "selected_etf": selected_etf,
            "current_value": current_value,
            "additional_cash": additional_cash,
            "total_target_value": total_target_value,
            "transactions": {
                t: {
                    "action": tx.action,
                    "shares": tx.shares,
                    "price": tx.price,
                    "cost" if tx.action == "BUY" else "proceeds": tx.value,
                }
                for t, tx in transactions.items()
            },
            "optimized_portfolio": final_portfolio,
            "allocation_errors": allocation_errors,
            "remaining_cash": remaining_cash,
            "final_portfolio_value": final_value,
            "cash_from_sales": total_sales,
            "total_available_cash": available_cash,
            "optimization_summary": {
                "total_transactions": len(transactions),
                "total_sales_proceeds": total_sales,
                "total_purchase_cost": total_purchases,
                "cash_utilization_rate": ((available_cash - remaining_cash) / available_cash * 100)
                if available_cash > 0
                else 0,
            },
        }

    def to_dict(self) -> dict[str, int]:
        """Convert portfolio to holdings dictionary.

        Returns:
            티커 → 보유 주식 수. 현금은 담지 않는다.
        """
        return {ticker: pos.shares for ticker, pos in self.positions.items()}

    def __repr__(self) -> str:
        """String representation of portfolio.

        Returns:
            `Portfolio(SPY: 10, ..., cash=0.00)` 형식의 문자열.
        """
        positions_str = ", ".join(f"{t}: {p.shares}" for t, p in self.positions.items())
        return f"Portfolio({positions_str}, cash={self.cash:.2f})"
