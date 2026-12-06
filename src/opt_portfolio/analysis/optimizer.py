"""
Portfolio Weight Optimizer Module

Optimizes portfolio allocation weights using Sharpe Ratio as the objective function.
Supports dynamic VAA selection where the selected asset changes monthly.

퀀트 관점:
- 최적화 목표: Sharpe Ratio 최대화
- 제약 조건: 비중 합 = 1, 최소/최대 비중 제한
- 그리드 서치 + 경사하강법 조합으로 전역 최적해 탐색
"""

import logging
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from ..config import BACKTEST, RISK_FREE_RATE, AllocationConfig

logger = logging.getLogger(__name__)


@dataclass
class OptimizationResult:
    """Container for optimization results.

    Attributes:
        best_weights: 최고 Sharpe 조합의 비중(키 VAA·SPY·TLT·GLD·BIL, 합 1).
        best_sharpe: 그 조합의 연환산 Sharpe.
        best_return: 그 조합의 연환산 수익률(소수).
        best_volatility: 그 조합의 연환산 변동성(소수).
        best_max_drawdown: 그 조합의 최대 낙폭(양수 소수). 자본 곡선을 안 넘기면 0.
        all_results: 시험한 모든 조합(비중 열 + 지표 열), Sharpe 내림차순.
        optimal_config: ``best_weights`` 로 만든 ``AllocationConfig``.
    """

    best_weights: dict[str, float]
    best_sharpe: float
    best_return: float
    best_volatility: float
    best_max_drawdown: float

    # All tested combinations for analysis
    all_results: pd.DataFrame

    # Optimal allocation config
    # __post_init__ 이 best_weights 로부터 만든다 — 생성자 인자가 아니다.
    optimal_config: AllocationConfig = field(init=False)

    def __post_init__(self) -> None:
        """``best_weights`` 로 ``optimal_config`` 를 만든다.

        빠진 키는 VAA 0.5, 나머지 0.125 로 채운다.
        """
        self.optimal_config = AllocationConfig.from_weights(
            vaa=self.best_weights.get("VAA", 0.5),
            spy=self.best_weights.get("SPY", 0.125),
            tlt=self.best_weights.get("TLT", 0.125),
            gld=self.best_weights.get("GLD", 0.125),
            bil=self.best_weights.get("BIL", 0.125),
        )

    def get_summary(self) -> str:
        """Get text summary of optimization result.

        Returns:
            최적 비중과 성과 지표를 담은 여러 줄 문자열.
        """
        lines = [
            "=" * 60,
            "📊 PORTFOLIO WEIGHT OPTIMIZATION RESULT",
            "=" * 60,
            "",
            "🎯 Optimal Allocation:",
            f"   VAA Selected: {self.best_weights.get('VAA', 0) * 100:.1f}%",
            f"   SPY: {self.best_weights.get('SPY', 0) * 100:.1f}%",
            f"   TLT: {self.best_weights.get('TLT', 0) * 100:.1f}%",
            f"   GLD: {self.best_weights.get('GLD', 0) * 100:.1f}%",
            f"   BIL: {self.best_weights.get('BIL', 0) * 100:.1f}%",
            "",
            "📈 Performance Metrics:",
            f"   Sharpe Ratio: {self.best_sharpe:.3f}",
            f"   Annual Return: {self.best_return * 100:.2f}%",
            f"   Annual Volatility: {self.best_volatility * 100:.2f}%",
            f"   Max Drawdown: {self.best_max_drawdown * 100:.2f}%",
            "=" * 60,
        ]
        return "\n".join(lines)


class PortfolioOptimizer:
    """
    Portfolio weight optimizer using grid search and Sharpe Ratio maximization.

    퀀트 조언:
    - Sharpe Ratio = (Return - Risk Free Rate) / Volatility
    - 그리드 서치는 전역 최적해를 놓치지 않지만 계산량 많음
    - 5% 단위 그리드는 적절한 정밀도/계산량 균형
    """

    def __init__(
        self,
        weight_min: float = BACKTEST.OPTIMIZATION_WEIGHT_MIN,
        weight_max: float = BACKTEST.OPTIMIZATION_WEIGHT_MAX,
        weight_step: float = BACKTEST.OPTIMIZATION_STEP,
        risk_free_rate: float = RISK_FREE_RATE,
    ) -> None:
        """
        Initialize optimizer.

        Args:
            weight_min: Minimum weight for any asset
            weight_max: Maximum weight for VAA selection
            weight_step: Grid search step size
            risk_free_rate: Annual risk-free rate (default: config.RISK_FREE_RATE)
        """
        self.weight_min = weight_min
        self.weight_max = weight_max
        self.weight_step = weight_step
        self.risk_free_rate = risk_free_rate

    def generate_weight_combinations(self) -> list[dict[str, float]]:
        """
        Generate all valid weight combinations for grid search.

        퀀트 조언:
        - VAA weight: 20% ~ 70% (핵심 전술적 배분)
        - Core weights: 5% ~ 30% (전략적 배분)
        - 합이 100%가 되는 조합만 유효

        Returns:
            List of weight dictionaries (키 VAA·SPY·TLT·GLD·BIL, 소수 셋째 자리 반올림).
        """
        vaa_weights = np.arange(0.20, self.weight_max + 0.01, self.weight_step)
        core_weights = np.arange(self.weight_min, 0.35, self.weight_step)

        combinations: list[dict[str, float]] = []

        for vaa_w in vaa_weights:
            remaining = 1.0 - vaa_w

            # Generate core weight combinations
            for spy_w in core_weights:
                if spy_w > remaining:
                    continue
                for tlt_w in core_weights:
                    if spy_w + tlt_w > remaining:
                        continue
                    for gld_w in core_weights:
                        if spy_w + tlt_w + gld_w > remaining:
                            continue

                        bil_w = remaining - spy_w - tlt_w - gld_w

                        # Validate BIL weight
                        if bil_w >= self.weight_min and bil_w <= 0.35:
                            total = vaa_w + spy_w + tlt_w + gld_w + bil_w
                            if abs(total - 1.0) < 0.001:
                                combinations.append(
                                    {
                                        "VAA": float(round(vaa_w, 3)),
                                        "SPY": float(round(spy_w, 3)),
                                        "TLT": float(round(tlt_w, 3)),
                                        "GLD": float(round(gld_w, 3)),
                                        "BIL": float(round(bil_w, 3)),
                                    }
                                )

        logger.info("📊 Generated %d weight combinations for optimization", len(combinations))
        return combinations

    def calculate_portfolio_returns(
        self, vaa_returns: pd.Series, core_returns: pd.DataFrame, weights: dict[str, float]
    ) -> pd.Series:
        """
        Calculate portfolio returns with given weights.

        Args:
            vaa_returns: Monthly returns from VAA selected asset
            core_returns: DataFrame with monthly returns for SPY, TLT, GLD, BIL
            weights: Weight dictionary

        Returns:
            Portfolio monthly returns series
        """
        # VAA selected asset return
        portfolio_returns = vaa_returns * weights["VAA"]

        # Add core asset returns
        for asset in ["SPY", "TLT", "GLD", "BIL"]:
            if asset in core_returns.columns:
                portfolio_returns += core_returns[asset] * weights[asset]

        return portfolio_returns

    def calculate_sharpe_ratio(self, returns: pd.Series) -> tuple[float, float, float]:
        """
        Calculate annualized Sharpe Ratio and related metrics.

        퀀트 조언:
        - 연환산: 월간 수익률 × 12, 월간 변동성 × √12
        - Sharpe > 1.0 은 좋은 전략으로 간주
        - Sharpe > 2.0 은 매우 우수한 전략

        Args:
            returns: Monthly returns series

        Returns:
            Tuple of (sharpe_ratio, annual_return, annual_volatility). 수익률이 비었거나
            표준편차가 0 이면 (0.0, 0.0, 0.0).
        """
        if returns.empty or returns.std() == 0:
            return 0.0, 0.0, 0.0

        annual_return = returns.mean() * 12
        annual_volatility = returns.std() * np.sqrt(12)

        if annual_volatility == 0:
            return 0.0, annual_return, 0.0

        sharpe = (annual_return - self.risk_free_rate) / annual_volatility

        return sharpe, annual_return, annual_volatility

    def calculate_max_drawdown(self, equity_curve: pd.Series) -> float:
        """Calculate maximum drawdown from equity curve.

        Args:
            equity_curve: 날짜 → 자본(또는 누적 수익 배수) 곡선.

        Returns:
            최대 낙폭(양수 소수, 예: 0.2 = 20%).
        """
        running_max = equity_curve.expanding().max()
        drawdown = (equity_curve - running_max) / running_max
        return float(abs(drawdown.min()))

    def optimize(
        self,
        vaa_returns: pd.Series,
        core_returns: pd.DataFrame,
        equity_curves: dict[str, pd.Series] | None = None,
    ) -> OptimizationResult:
        """
        Find optimal portfolio weights using grid search.

        퀀트 조언:
        - 모든 조합에 대해 Sharpe Ratio 계산
        - 최고 Sharpe를 가진 조합 선택
        - 상위 10개 조합도 분석용으로 보관

        Args:
            vaa_returns: Monthly returns from VAA selected asset
            core_returns: DataFrame with SPY, TLT, GLD, BIL returns
            equity_curves: Optional dict of equity curves per asset. 내용은 쓰지 않고, None 이
                아니면 조합마다 포트폴리오 자본 곡선을 만들어 최대 낙폭을 계산한다.

        Returns:
            OptimizationResult with best weights and metrics

        Raises:
            ValueError: 유효한 비중 조합이 하나도 없을 때.
        """
        logger.info("\n🔍 Starting Portfolio Weight Optimization...")
        logger.info("%s", "=" * 50)

        combinations = self.generate_weight_combinations()

        if not combinations:
            raise ValueError("No valid weight combinations found")

        results: list[dict[str, Any]] = []

        for i, weights in enumerate(combinations):
            if (i + 1) % 100 == 0:
                logger.info("   Testing combination %d/%d...", i + 1, len(combinations))

            # Calculate portfolio returns
            port_returns = self.calculate_portfolio_returns(vaa_returns, core_returns, weights)

            # Calculate metrics
            sharpe, ann_return, ann_vol = self.calculate_sharpe_ratio(port_returns)

            # Calculate drawdown if equity curves provided
            mdd = 0.0
            if equity_curves is not None:
                # Simulate equity curve
                equity = (1 + port_returns).cumprod()
                mdd = self.calculate_max_drawdown(equity)

            results.append(
                {
                    **weights,
                    "sharpe_ratio": sharpe,
                    "annual_return": ann_return,
                    "annual_volatility": ann_vol,
                    "max_drawdown": mdd,
                }
            )

        # Convert to DataFrame and sort by Sharpe
        results_df = pd.DataFrame(results)
        results_df = results_df.sort_values("sharpe_ratio", ascending=False)

        # Get best result
        best = results_df.iloc[0]

        best_weights = {
            "VAA": best["VAA"],
            "SPY": best["SPY"],
            "TLT": best["TLT"],
            "GLD": best["GLD"],
            "BIL": best["BIL"],
        }

        result = OptimizationResult(
            best_weights=best_weights,
            best_sharpe=best["sharpe_ratio"],
            best_return=best["annual_return"],
            best_volatility=best["annual_volatility"],
            best_max_drawdown=best["max_drawdown"],
            all_results=results_df,
        )

        logger.info("\n%s", result.get_summary())

        # Print top 5 combinations
        logger.info("\n📋 Top 5 Weight Combinations:")
        logger.info("%s", "-" * 80)
        top5 = results_df.head(5)
        for _, row in top5.iterrows():
            logger.info(
                "   VAA:%4.0f%% SPY:%4.0f%% TLT:%4.0f%% GLD:%4.0f%% BIL:%4.0f%% | Sharpe:%.3f",
                row["VAA"] * 100,
                row["SPY"] * 100,
                row["TLT"] * 100,
                row["GLD"] * 100,
                row["BIL"] * 100,
                row["sharpe_ratio"],
            )

        return result


def quick_optimize(vaa_returns: pd.Series, core_returns: pd.DataFrame) -> dict[str, float]:
    """
    Quick optimization helper function.

    Args:
        vaa_returns: VAA selected asset returns
        core_returns: Core asset returns DataFrame

    Returns:
        Optimal weights dictionary
    """
    optimizer = PortfolioOptimizer()
    result = optimizer.optimize(vaa_returns, core_returns)
    return result.best_weights
