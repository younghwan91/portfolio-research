"""
Backtesting Engine Module

Provides comprehensive backtesting capabilities for portfolio strategies.
Now supports dynamic VAA selection and portfolio weight optimization.

퀀트 관점:
- 백테스트는 전략 검증의 필수 단계
- 과적합(overfitting) 주의: Out-of-sample 테스트 필요
- 거래비용, 슬리피지 등 현실적 가정 포함
- 동적 VAA 선택: 매월 모멘텀 기반 ETF 선택 변경
"""

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from ..config import ASSETS, BACKTEST, MOMENTUM, AllocationConfig
from ..core.cache import get_cache
from ..strategies.momentum import MomentumAnalyzer
from ..strategies.ou_process import OUForecaster
from .data_fetcher import DataFetcher
from .metrics import calculate_cagr
from .risk import RiskAnalyzer

if TYPE_CHECKING:
    from .optimizer import OptimizationResult

logger = logging.getLogger(__name__)

#: 이 모듈의 백테스트는 월 1회 리밸런싱이므로 수익률 시계열이 월별이다.
PERIODS_PER_YEAR_MONTHLY = 12

#: 달력일 → 년 환산(윤년 평균). 실제 백테스트 구간의 CAGR 분모에 쓴다.
DAYS_PER_YEAR = 365.25


def _build_series(
    periods: list[tuple[pd.Timestamp, pd.Timestamp]],
    equity_curve: list[float],
    returns: list[float],
    n_month_ends: int,
    label: str,
) -> tuple[pd.Series, pd.Series]:
    """실제로 돌린 달만으로 자본 곡선과 월 수익률 시계열을 만든다 (A 1-15).

    자본 곡선의 첫 점은 처음 실제로 리밸런싱한 날, 이후 점과 수익률은 그 달의 다음 달 말
    라벨을 단다. 건너뛴 달이 있으면 경고를 남긴다 (CLAUDE.md §1).

    Args:
        periods: 기록한 달마다 (리밸런싱일, 다음 달 말).
        equity_curve: 시작 자본 + 기록한 달마다의 자본. 길이는 `len(periods) + 1`.
        returns: 기록한 달마다의 수익률. 길이는 `len(periods)`.
        n_month_ends: 백테스트 구간의 월말 수(리밸런싱 후보는 이보다 하나 적다).
        label: 로그·오류 메시지에 쓸 전략 이름.

    Returns:
        (자본 곡선, 월 수익률) Series.

    Raises:
        ValueError: 수익률을 계산한 달이 하나도 없을 때, 또는 길이가 맞지 않을 때.
    """
    if not periods:
        raise ValueError(
            f"{label}: 수익률을 계산한 달이 하나도 없다 (월말 {n_month_ends}개) — "
            "모멘텀 이력이 부족하거나 점수를 못 냈다"
        )
    if len(equity_curve) != len(periods) + 1 or len(returns) != len(periods):
        raise ValueError(
            f"{label}: 길이 불일치 — 기간 {len(periods)}, 자본 {len(equity_curve)}, "
            f"수익률 {len(returns)}"
        )
    skipped = max(n_month_ends - 1, 0) - len(periods)
    if skipped > 0:
        logger.warning(
            "%s: 리밸런싱 후보 %d개월 중 %d개월을 건너뛰었다(모멘텀·점수 없음)",
            label,
            max(n_month_ends - 1, 0),
            skipped,
        )
    end_labels = [end for _, end in periods]
    equity = pd.Series(equity_curve, index=[periods[0][0], *end_labels])
    rets = pd.Series(returns, index=end_labels)
    return equity, rets


def _actual_years(equity_curve: pd.Series, last_price_date: pd.Timestamp) -> float:
    """자본 곡선이 실제로 덮는 기간(년)을 잰다 — CAGR 의 분모 (A 1-15).

    예전에는 요청한 `years` 를 분모로 썼다. 첫 달을 모멘텀 이력 부족으로 건너뛰거나 상장이
    늦은 자산이 있으면 실제 구간이 더 짧아 CAGR 이 낮게 나왔다. 마지막 라벨이 아직 끝나지
    않은 달의 월말(미래 날짜)일 수 있으므로 끝은 마지막 가격 날짜로 자른다.

    Args:
        equity_curve: `_build_series` 가 만든 자본 곡선.
        last_price_date: 백테스트에 쓴 가격 데이터의 마지막 날짜.

    Returns:
        기간(년). 시작과 끝이 같으면 0(그때 CAGR 은 NaN 이 된다).
    """
    start = pd.Timestamp(equity_curve.index[0])
    end = min(pd.Timestamp(equity_curve.index[-1]), pd.Timestamp(last_price_date))
    days = int((end - start).days)
    return max(days, 0) / DAYS_PER_YEAR


@dataclass
class BacktestResult:
    """Container for backtest results.

    지표 필드는 0 으로 시작하고 ``calculate_metrics`` 가 채운다.

    Attributes:
        strategy_name: 전략 이름(보고서·범례 라벨).
        initial_capital: 시작 자본($).
        final_capital: 마지막 자본($).
        equity_curve: 날짜 → 자본($) 곡선. 첫 값은 시작 자본.
        returns: 날짜 → 월 수익률(소수, 거래비용 차감 후).
        transactions: 월별 거래 기록(date·선택 자산·mode·return 키를 가진 dict).
        total_return: 총수익률(소수).
        cagr: 연복리 수익률(소수).
        volatility: 연환산 변동성(월 수익률 기준, 연 12회).
        sharpe_ratio: 연환산 Sharpe(월 수익률 기준, 연 12회).
        max_drawdown: 최대 낙폭(양수 소수).
        calmar_ratio: CAGR / 최대 낙폭. 낙폭이 0 이면 0.
        win_rate: 수익률이 양수인 달의 비율.
        defensive_ratio: 방어 모드였던 달의 비율.
        vaa_selections: 매달 VAA 로 선택한 티커 목록.
        allocation_weights: 사용한 배분 비중(키 VAA·SPY·TLT·GLD·BIL). 없으면 None.
    """

    strategy_name: str
    initial_capital: float
    final_capital: float
    equity_curve: pd.Series
    returns: pd.Series
    transactions: list[dict[str, Any]]

    # Calculated metrics
    total_return: float = 0.0
    cagr: float = 0.0
    volatility: float = 0.0
    sharpe_ratio: float = 0.0
    max_drawdown: float = 0.0
    calmar_ratio: float = 0.0
    win_rate: float = 0.0
    defensive_ratio: float = 0.0

    # VAA selection history
    vaa_selections: list[str] = field(default_factory=list)

    # Allocation weights used
    allocation_weights: dict[str, float] | None = None

    def calculate_metrics(self, years: float) -> None:
        """Calculate all performance metrics.

        총수익률·CAGR·변동성·Sharpe·최대 낙폭·Calmar·승률을 계산해 필드에 채운다.
        수익률이 비어 있으면 변동성·Sharpe·낙폭·Calmar 는 0 으로 남는다.

        Args:
            years: 백테스트 기간(년). CAGR 의 분모.
        """
        self.total_return = (self.final_capital / self.initial_capital) - 1
        self.cagr = calculate_cagr(self.initial_capital, self.final_capital, years)

        if not self.returns.empty:
            risk_analyzer = RiskAnalyzer()
            # VAA 백테스트는 **월별** 리밸런싱이라 수익률도 월별이다.
            # 기본값(252)을 그대로 쓰면 Sharpe 가 20.9배, 변동성이 4.58배 부푼다.
            self.volatility = risk_analyzer.calculate_volatility(
                self.returns, periods_per_year=PERIODS_PER_YEAR_MONTHLY
            )
            self.sharpe_ratio = risk_analyzer.calculate_sharpe_ratio(
                self.returns, periods_per_year=PERIODS_PER_YEAR_MONTHLY
            )
            self.max_drawdown, _, _ = risk_analyzer.calculate_max_drawdown(self.equity_curve)
            if self.max_drawdown > 0:
                self.calmar_ratio = self.cagr / self.max_drawdown

        # Win rate
        winning_months = (self.returns > 0).sum()
        total_months = len(self.returns)
        self.win_rate = winning_months / total_months if total_months > 0 else 0

    def get_selection_summary(self) -> pd.Series:
        """Get summary of VAA selections.

        Returns:
            티커 → 선택 빈도 비율(합 1). 선택 기록이 없으면 빈 Series.
        """
        if not self.vaa_selections:
            return pd.Series()
        return pd.Series(self.vaa_selections).value_counts(normalize=True)


class BacktestEngine:
    """
    Strategy backtesting engine with dynamic VAA and weight optimization.

    퀀트 조언:
    - 백테스트 기간은 최소 10년 (2개 이상의 경기 사이클)
    - Look-ahead bias 주의: 미래 데이터 사용 금지
    - Survivorship bias 주의: 상장폐지 종목 포함 필요
    - 거래비용 0.1%는 ETF 평균 수준
    - 동적 VAA: 매월 모멘텀 기반으로 ETF 선택 변경
    """

    def __init__(
        self,
        initial_capital: float = BACKTEST.INITIAL_CAPITAL,
        transaction_cost: float = BACKTEST.TRANSACTION_COST,
        allocation_config: AllocationConfig | None = None,
    ) -> None:
        """
        Initialize backtest engine.

        Args:
            initial_capital: Starting capital
            transaction_cost: Transaction cost as decimal
            allocation_config: Optional custom allocation weights
        """
        self.initial_capital = initial_capital
        self.transaction_cost = transaction_cost
        self.allocation_config = allocation_config or AllocationConfig()
        self.cache = get_cache()
        self.momentum_analyzer = MomentumAnalyzer(use_cache=True)
        self.forecaster = OUForecaster()
        self._data_fetcher = DataFetcher(cache=self.cache)

    def run_dynamic_vaa_backtest(
        self,
        years: int = BACKTEST.DEFAULT_YEARS,
        allocation_weights: dict[str, float] | None = None,
    ) -> BacktestResult:
        """
        Run dynamic VAA backtest with mixed portfolio.

        동적 VAA 백테스트:
        - 매월 VAA 로직으로 ETF 선택 (공격/방어 전환)
        - 선택된 ETF에 VAA_WEIGHT 비중 배분
        - 나머지는 SPY, TLT, GLD, BIL에 각각 배분
        - 월간 리밸런싱

        Args:
            years: Backtest period in years
            allocation_weights: Custom weights (optional)

        Returns:
            BacktestResult with comprehensive metrics

        Raises:
            ValueError: 가격 데이터를 하나도 받지 못했을 때, 또는 수익률을 계산한 달이 하나도
                없을 때. 요청 티커 일부가 빠지면 캐시가 `MissingPriceDataError`(ValueError)를
                던진다.
        """
        logger.info("\n🚀 Starting Dynamic VAA Backtest (%s years)", years)
        logger.info("%s", "=" * 60)

        # Setup weights
        if allocation_weights:
            weights = allocation_weights
        else:
            weights = {
                "VAA": self.allocation_config.VAA_SELECTED_WEIGHT,
                "SPY": self.allocation_config.SPY_WEIGHT,
                "TLT": self.allocation_config.TLT_WEIGHT,
                "GLD": self.allocation_config.GLD_WEIGHT,
                "BIL": self.allocation_config.BIL_WEIGHT,
            }

        logger.info("📊 Portfolio Weights:")
        logger.info("   VAA Selected: %.1f%%", weights["VAA"] * 100)
        logger.info("   SPY: %.1f%%", weights["SPY"] * 100)
        logger.info("   TLT: %.1f%%", weights["TLT"] * 100)
        logger.info("   GLD: %.1f%%", weights["GLD"] * 100)
        logger.info("   BIL: %.1f%%", weights["BIL"] * 100)

        # All tickers needed
        agg_tickers = list(ASSETS.AGGRESSIVE_TICKERS)
        prot_tickers = list(ASSETS.PROTECTIVE_TICKERS)
        core_tickers = ["SPY", "TLT", "GLD", "BIL"]
        all_tickers = list(set(agg_tickers + prot_tickers + core_tickers))

        end_date = pd.Timestamp.today()
        start_date = end_date - pd.DateOffset(years=years)
        fetch_start = start_date - pd.DateOffset(days=400)

        # Fetch data
        logger.info("\n📥 Fetching data for %s...", all_tickers)
        price_data = self.cache.get_incremental_data(all_tickers, fetch_start, end_date)

        if price_data.empty:
            raise ValueError(
                f"❌ No data found: no price data available for {sorted(all_tickers)} "
                f"from {fetch_start:%Y-%m-%d} to {end_date:%Y-%m-%d}"
            )

        # Setup timeline
        monthly_prices = price_data.resample("ME").last()
        monthly_dates = monthly_prices.index[monthly_prices.index >= start_date]

        logger.info("📅 Running backtest over %d months...", len(monthly_dates))

        # Initialize tracking
        capital = self.initial_capital
        equity_curve = [capital]
        monthly_returns = []
        transactions = []
        vaa_selections = []
        defensive_count = 0
        # 수익률을 실제로 기록한 달의 (리밸런싱일, 다음 달 말)만 담는다 — 건너뛴 달의 날짜를
        # 먼저 넣으면 뒤의 수익률이 모두 앞 달 라벨을 단다 (A 1-15)
        periods: list[tuple[pd.Timestamp, pd.Timestamp]] = []

        # Run backtest
        for i in range(len(monthly_dates) - 1):
            rebal_date = monthly_dates[i]
            next_date = monthly_dates[i + 1]

            # Get historical data up to rebalance date
            hist_data = price_data.loc[:rebal_date]

            # Calculate momentum for VAA selection
            agg_mom_df = self.momentum_analyzer.calculate_momentum_series(hist_data, agg_tickers)
            if agg_mom_df.empty:
                continue

            prot_mom_df = self.momentum_analyzer.calculate_momentum_series(hist_data, prot_tickers)

            # VAA Selection Logic: Any negative aggressive → go defensive
            agg_current_scores = agg_mom_df.iloc[-1]
            is_defensive = (agg_current_scores < 0).any()

            if is_defensive:
                defensive_count += 1
                # Select best protective asset
                if not prot_mom_df.empty:
                    prot_scores = prot_mom_df.iloc[-1]
                    vaa_selected = prot_scores.idxmax()
                else:
                    vaa_selected = "SHY"  # Default safe asset
            else:
                # Select best aggressive asset
                vaa_selected = agg_current_scores.idxmax()

            vaa_selections.append(vaa_selected)

            # Calculate portfolio return for this month
            price_start = monthly_prices.loc[rebal_date]
            price_end = monthly_prices.loc[next_date]

            # VAA selected asset return
            vaa_return = (price_end[vaa_selected] / price_start[vaa_selected]) - 1

            # Core assets return
            portfolio_return = vaa_return * weights["VAA"]

            for asset in ["SPY", "TLT", "GLD", "BIL"]:
                if asset in price_start.index and asset in price_end.index:
                    asset_return = (price_end[asset] / price_start[asset]) - 1
                    portfolio_return += asset_return * weights[asset]

            # Apply transaction cost (simplified - assume rebalance each month)
            portfolio_return -= self.transaction_cost

            # Update capital
            capital *= 1 + portfolio_return
            equity_curve.append(capital)
            monthly_returns.append(portfolio_return)
            periods.append((rebal_date, next_date))

            transactions.append(
                {
                    "date": next_date,
                    "vaa_selected": vaa_selected,
                    "mode": "defensive" if is_defensive else "aggressive",
                    "return": portfolio_return,
                }
            )

        # Create result
        equity_series, returns_series = _build_series(
            periods, equity_curve, monthly_returns, len(monthly_dates), "Dynamic VAA"
        )

        result = BacktestResult(
            strategy_name=f"Dynamic VAA (VAA:{weights['VAA'] * 100:.0f}%)",
            initial_capital=self.initial_capital,
            final_capital=capital,
            equity_curve=equity_series,
            returns=returns_series,
            transactions=transactions,
            # 분모는 실제로 돌린 달 수다 — 예전에는 마지막 달 말(리밸런싱 없음)과 건너뛴
            # 달까지 센 `len(monthly_dates)` 라 방어 비율이 낮게 나왔다 (A 1-15)
            defensive_ratio=defensive_count / len(periods),
            vaa_selections=vaa_selections,
            allocation_weights=weights,
        )
        result.calculate_metrics(_actual_years(equity_series, price_data.index.max()))

        # Print summary
        self._print_dynamic_summary(result, years)

        return result

    def run_optimized_backtest(
        self, years: int = BACKTEST.DEFAULT_YEARS
    ) -> tuple[BacktestResult, "OptimizationResult"]:
        """
        Run backtest and optimize portfolio weights for best Sharpe Ratio.

        퀀트 조언:
        - 2단계 최적화: 1) VAA 선택 수익률 계산 2) 비중 최적화
        - 과적합 주의: 최적화 결과는 Out-of-sample에서 검증 필요

        Args:
            years: Backtest period

        Returns:
            Tuple of (BacktestResult with optimal weights, OptimizationResult)

        Raises:
            ValueError: VAA 선택 수익률이나 핵심 자산 수익률을 계산하지 못했을 때.
        """
        from .optimizer import PortfolioOptimizer

        logger.info("\n🔬 Starting Optimized Backtest (%s years)", years)
        logger.info("%s", "=" * 60)

        # First, get VAA returns and core returns
        vaa_returns, core_returns = self._get_component_returns(years)

        if vaa_returns.empty or core_returns.empty:
            raise ValueError("Could not calculate component returns")

        # Optimize weights
        optimizer = PortfolioOptimizer()
        opt_result = optimizer.optimize(vaa_returns, core_returns)

        # Run backtest with optimized weights
        result = self.run_dynamic_vaa_backtest(
            years=years, allocation_weights=opt_result.best_weights
        )

        return result, opt_result

    def _get_component_returns(self, years: int) -> tuple[pd.Series, pd.DataFrame]:
        """
        Get VAA selected asset returns and core asset returns separately.

        Delegates to DataFetcher; kept for backward compatibility.

        Args:
            years: 기간(년).

        Returns:
            (VAA 선택 자산의 월 수익률 Series, 핵심 자산 월 수익률 DataFrame(date × ticker)).
        """
        return self._data_fetcher.get_component_returns(years)

    def _print_dynamic_summary(self, result: BacktestResult, years: int) -> None:
        """Print summary of dynamic VAA backtest. Delegates to BacktestReporter.

        Args:
            result: 요약할 백테스트 결과.
            years: 백테스트 기간(년).
        """
        from .report import BacktestReporter

        BacktestReporter().print_dynamic_summary(result, years)

    def run_vaa_backtest(
        self, years: int = BACKTEST.DEFAULT_YEARS, strategies: list[str] | None = None
    ) -> dict[str, BacktestResult]:
        """
        Run VAA backtest with multiple strategies.

        퀀트 조언:
        - Current: 기본 VAA (Keller 원본)
        - Forecast_1M: OU 1개월 예측 기반
        - Delta: 모멘텀 변화율 기반 (상승 추세 선호)

        Args:
            years: Backtest period in years
            strategies: List of strategy names to test

        Returns:
            Dictionary of strategy_name -> BacktestResult. 캐시가 빈 표를 주면 ERROR 로그를
            남기고 빈 dict.

        Raises:
            ValueError: 어떤 전략이 수익률을 계산한 달이 하나도 없을 때. 요청 티커 일부가
                빠지면 캐시가 `MissingPriceDataError`(ValueError)를 던진다.
        """
        if strategies is None:
            strategies = ["Current", "Forecast_1M", "Forecast_3M", "Forecast_6M", "Delta"]

        logger.info("🚀 Starting VAA Backtest (%s years)", years)
        logger.info("%s", "=" * 60)

        # Setup
        agg_tickers = list(ASSETS.AGGRESSIVE_TICKERS)
        prot_tickers = list(ASSETS.PROTECTIVE_TICKERS)
        all_tickers = list(set(agg_tickers + prot_tickers))

        end_date = pd.Timestamp.today()
        start_date = end_date - pd.DateOffset(years=years)
        fetch_start = start_date - pd.DateOffset(days=400)

        # Fetch data
        logger.info("📥 Fetching data for %s...", all_tickers)
        price_data = self.cache.get_incremental_data(all_tickers, fetch_start, end_date)

        if price_data.empty:
            logger.error("❌ No data found")
            return {}

        # Setup timeline
        monthly_prices = price_data.resample("ME").last()
        monthly_dates = monthly_prices.index[monthly_prices.index >= start_date]

        logger.info("📅 Running backtest over %d months...", len(monthly_dates))

        # Initialize results
        results: dict[str, BacktestResult] = {}
        capitals = dict.fromkeys(strategies, self.initial_capital)
        equity_curves = {s: [self.initial_capital] for s in strategies}
        monthly_returns: dict[str, list[float]] = {s: [] for s in strategies}
        transactions_log: dict[str, list[dict[str, Any]]] = {s: [] for s in strategies}
        defensive_counts = dict.fromkeys(strategies, 0)
        vaa_selections_log: dict[str, list[str]] = {s: [] for s in strategies}

        # 전략마다 수익률을 실제로 기록한 달만 담는다 — 전략별로 건너뛰는 달이 다를 수 있다
        # (모멘텀 없음은 전 전략, 점수 없음은 그 전략만). 공용 날짜 목록을 먼저 채우면
        # 건너뛴 달 뒤의 수익률이 앞 달 라벨을 단다 (A 1-15)
        periods_log: dict[str, list[tuple[pd.Timestamp, pd.Timestamp]]] = {
            s: [] for s in strategies
        }

        # Run backtest
        for i in range(len(monthly_dates) - 1):
            rebal_date = monthly_dates[i]
            next_date = monthly_dates[i + 1]

            # Get historical data up to rebalance date
            hist_data = price_data.loc[:rebal_date]

            # Calculate momentum
            agg_mom_df = self.momentum_analyzer.calculate_momentum_series(hist_data, agg_tickers)
            if agg_mom_df.empty:
                continue

            prot_mom_df = self.momentum_analyzer.calculate_momentum_series(hist_data, prot_tickers)

            # Get scores for all strategies
            agg_scores = self._get_universe_scores(agg_mom_df)
            prot_scores = self._get_universe_scores(prot_mom_df) if not prot_mom_df.empty else {}

            # Select and calculate returns for each strategy
            for strategy in strategies:
                # Determine defensive mode
                safety_metric = "Forecast_1M" if strategy == "Delta" else strategy
                is_defensive = (agg_scores.get(safety_metric, agg_scores["Current"]) < 0).any()

                if is_defensive:
                    scores = prot_scores.get(strategy, prot_scores.get("Current", pd.Series()))
                else:
                    scores = agg_scores.get(strategy, agg_scores["Current"])

                if scores.empty:
                    continue

                # 실제로 돌린 달만 센다 — 건너뛴 달을 방어 모드로 세지 않는다 (A 1-15)
                if is_defensive:
                    defensive_counts[strategy] += 1
                selected = scores.idxmax()
                vaa_selections_log[strategy].append(selected)

                # Calculate return
                price_start = monthly_prices.loc[rebal_date, selected]
                price_end = monthly_prices.loc[next_date, selected]

                gross_return = (price_end / price_start) - 1
                net_return = gross_return - self.transaction_cost  # Apply transaction cost

                capitals[strategy] *= 1 + net_return
                equity_curves[strategy].append(capitals[strategy])
                monthly_returns[strategy].append(net_return)
                periods_log[strategy].append((rebal_date, next_date))

                transactions_log[strategy].append(
                    {
                        "date": next_date,
                        "asset": selected,
                        "mode": "defensive" if is_defensive else "aggressive",
                        "return": gross_return,
                    }
                )

        # Create results
        for strategy in strategies:
            equity_series, returns_series = _build_series(
                periods_log[strategy],
                equity_curves[strategy],
                monthly_returns[strategy],
                len(monthly_dates),
                strategy,
            )

            result = BacktestResult(
                strategy_name=strategy,
                initial_capital=self.initial_capital,
                final_capital=capitals[strategy],
                equity_curve=equity_series,
                returns=returns_series,
                transactions=transactions_log[strategy],
                defensive_ratio=defensive_counts[strategy] / len(periods_log[strategy]),
                vaa_selections=vaa_selections_log[strategy],
            )
            result.calculate_metrics(_actual_years(equity_series, price_data.index.max()))
            results[strategy] = result

        # Print summary
        self._print_backtest_summary(results, years)

        return results

    def _get_universe_scores(self, momentum_df: pd.DataFrame) -> dict[str, pd.Series]:
        """Calculate scores for all strategies.

        "Current" 는 마지막 모멘텀 점수, "Forecast_1M/3M/6M" 은 티커별 최근
        ``MOMENTUM.CALIBRATION_WINDOW`` 관측의 OU 예측, "Delta" 는 1개월 예측 − 현재 점수다.

        Args:
            momentum_df: 날짜 × 티커 모멘텀 점수.

        Returns:
            전략 이름 → 티커별 점수 Series. 입력이 비면 빈 dict.
        """
        if momentum_df.empty:
            return {}

        scores = {
            "Current": momentum_df.iloc[-1],
            "Forecast_1M": pd.Series(dtype=float),
            "Forecast_3M": pd.Series(dtype=float),
            "Forecast_6M": pd.Series(dtype=float),
            "Delta": pd.Series(dtype=float),
        }

        current_vals = momentum_df.iloc[-1]

        for ticker in momentum_df.columns:
            series = momentum_df[ticker].tail(MOMENTUM.CALIBRATION_WINDOW)

            f1 = self.forecaster.forecast(series, months=1)
            f3 = self.forecaster.forecast(series, months=3)
            f6 = self.forecaster.forecast(series, months=6)

            scores["Forecast_1M"][ticker] = f1
            scores["Forecast_3M"][ticker] = f3
            scores["Forecast_6M"][ticker] = f6
            scores["Delta"][ticker] = f1 - current_vals[ticker]

        return scores

    def _print_backtest_summary(self, results: dict[str, BacktestResult], years: int) -> None:
        """Print backtest results summary. Delegates to BacktestReporter.

        Args:
            results: 전략 이름 → 백테스트 결과.
            years: 백테스트 기간(년).
        """
        from .report import BacktestReporter

        BacktestReporter().print_comparison_summary(results, years)

    def plot_results(
        self,
        results: dict[str, BacktestResult],
        benchmark: pd.Series | None = None,
        figsize: tuple[int, int] = (14, 8),
    ) -> None:
        """
        Plot backtest results.

        자본 곡선·낙폭·월 수익률 분포·지표 비교 네 패널을 그리고 ``plt.show()`` 한다.

        Args:
            results: Backtest results dictionary
            benchmark: Optional benchmark equity curve
            figsize: Figure size
        """
        fig, axes = plt.subplots(2, 2, figsize=figsize)

        # Equity curves
        ax1 = axes[0, 0]
        for name, result in results.items():
            ax1.plot(result.equity_curve.index, result.equity_curve.values, label=name, linewidth=2)

        if benchmark is not None:
            ax1.plot(
                benchmark.index,
                benchmark.values,
                label="Benchmark",
                linestyle="--",
                color="gray",
                linewidth=2,
            )

        ax1.set_title("Equity Curves", fontsize=12, fontweight="bold")
        ax1.set_ylabel("Portfolio Value ($)")
        ax1.legend()
        ax1.grid(True, alpha=0.3)

        # Drawdown
        ax2 = axes[0, 1]
        for name, result in results.items():
            running_max = result.equity_curve.expanding().max()
            drawdown = (result.equity_curve - running_max) / running_max * 100
            ax2.fill_between(drawdown.index, drawdown.values, alpha=0.3, label=name)

        ax2.set_title("Drawdown", fontsize=12, fontweight="bold")
        ax2.set_ylabel("Drawdown (%)")
        ax2.legend()
        ax2.grid(True, alpha=0.3)

        # Monthly returns distribution
        ax3 = axes[1, 0]
        for name, result in results.items():
            ax3.hist(result.returns * 100, bins=30, alpha=0.5, label=name)

        ax3.axvline(x=0, color="black", linestyle="--", alpha=0.5)
        ax3.set_title("Monthly Returns Distribution", fontsize=12, fontweight="bold")
        ax3.set_xlabel("Return (%)")
        ax3.legend()
        ax3.grid(True, alpha=0.3)

        # Performance metrics comparison
        ax4 = axes[1, 1]
        metrics = ["CAGR", "Sharpe", "MDD", "Win Rate"]
        x = np.arange(len(metrics))
        width = 0.15

        for i, (name, result) in enumerate(results.items()):
            values = [
                result.cagr * 100,
                result.sharpe_ratio,
                result.max_drawdown * 100,
                result.win_rate * 100,
            ]
            ax4.bar(x + i * width, values, width, label=name)

        ax4.set_ylabel("Value")
        ax4.set_title("Performance Metrics Comparison", fontsize=12, fontweight="bold")
        ax4.set_xticks(x + width * (len(results) - 1) / 2)
        ax4.set_xticklabels(metrics)
        ax4.legend()
        ax4.grid(True, alpha=0.3)

        plt.tight_layout()
        plt.show()

    def compare_with_benchmark(
        self, result: BacktestResult, benchmark_ticker: str = "SPY"
    ) -> dict[str, float]:
        """
        Compare strategy with benchmark.

        퀀트 조언:
        - Alpha: 벤치마크 대비 초과 수익
        - Beta: 시장 민감도
        - Information Ratio: 추적오차 대비 초과 수익

        Args:
            result: Backtest result
            benchmark_ticker: Benchmark ticker

        Returns:
            Comparison metrics: strategy_cagr·benchmark_cagr·alpha·beta·tracking_error·
            information_ratio·correlation. 벤치마크 가격을 못 받으면 캐시가
            `MissingPriceDataError` 를 던진다(빈 표가 오면 빈 dict). 공통 달이 2개
            미만이면 beta 가 NaN 이고(`RiskAnalyzer.calculate_beta`), 그러면 alpha 도 NaN 이다.
            추적오차가 0 이면 information_ratio 는 NaN 이다 — 0 은 "초과수익 없음" 이라는
            그럴듯한 값이라 실패가 숨는다 (MET-3 규약).
            benchmark_cagr 는 공통 달의 벤치마크 월 수익률을 복리로 쌓아 실제 구간으로 연환산한
            값이다 — 예전에는 산술 평균 × 12 를 CAGR 이라고 불렀다.
        """
        # Get benchmark data
        start_date = result.equity_curve.index[0]
        end_date = result.equity_curve.index[-1]

        benchmark_data = self.cache.get_incremental_data([benchmark_ticker], start_date, end_date)

        if benchmark_data.empty:
            return {}

        benchmark_monthly = benchmark_data.resample("ME").last()
        benchmark_returns = benchmark_monthly.pct_change().dropna()[benchmark_ticker]

        risk_analyzer = RiskAnalyzer()

        # Align returns
        common_dates = result.returns.index.intersection(benchmark_returns.index)
        if len(common_dates) < len(result.returns):
            logger.warning(
                "compare_with_benchmark: 전략 %d개월 중 %d개월만 %s 와 날짜가 맞는다",
                len(result.returns),
                len(common_dates),
                benchmark_ticker,
            )
        strategy_returns = result.returns.loc[common_dates]
        benchmark_returns = benchmark_returns.loc[common_dates]

        # Calculate comparison metrics — beta 가 NaN 이면 alpha 도 NaN 으로 흘러간다
        beta = risk_analyzer.calculate_beta(strategy_returns, benchmark_returns)

        strategy_annual = strategy_returns.mean() * PERIODS_PER_YEAR_MONTHLY
        benchmark_annual = benchmark_returns.mean() * PERIODS_PER_YEAR_MONTHLY
        alpha = strategy_annual - (beta * benchmark_annual)

        tracking_error = (strategy_returns - benchmark_returns).std() * np.sqrt(
            PERIODS_PER_YEAR_MONTHLY
        )
        information_ratio = (
            (strategy_annual - benchmark_annual) / tracking_error
            if np.isfinite(tracking_error) and tracking_error > 0
            else float("nan")
        )
        benchmark_cagr = calculate_cagr(
            1.0,
            float((1 + benchmark_returns).prod()),
            len(benchmark_returns) / PERIODS_PER_YEAR_MONTHLY,
        )

        return {
            "strategy_cagr": result.cagr,
            "benchmark_cagr": benchmark_cagr,
            "alpha": alpha,
            "beta": beta,
            "tracking_error": tracking_error,
            "information_ratio": information_ratio,
            "correlation": strategy_returns.corr(benchmark_returns),
        }
