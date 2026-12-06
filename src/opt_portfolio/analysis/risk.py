"""
Risk Analysis Module

Provides comprehensive risk metrics and analysis for portfolio management.

퀀트 관점:
- 리스크 관리는 수익률만큼 중요
- Sharpe Ratio, Max Drawdown, VaR 등 핵심 지표 제공
- 포트폴리오 최적화의 기초
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..config import MOMENTUM, RISK_FREE_RATE


@dataclass
class RiskMetrics:
    """Container for risk metrics.

    비율·변동성은 `RiskAnalyzer` 의 기본 주기(일별, 연 252)로 연율화한 값이다.

    Attributes:
        volatility: 연율 변동성 (소수).
        sharpe_ratio: 연율 Sharpe.
        sortino_ratio: 연율 Sortino (하방 수익이 없으면 inf).
        max_drawdown: 최대 낙폭 (양수 소수).
        calmar_ratio: 연환산 수익률 / MDD (MDD 0 이면 inf).
        var_95: 95% 역사적 VaR (양수 소수).
        cvar_95: 95% CVaR (양수 소수).
        beta: 벤치마크 대비 베타. 벤치마크가 없으면 None.
        tracking_error: 연율 추적오차. 벤치마크가 없으면 None.
        information_ratio: 정보비율. 벤치마크가 없거나 추적오차가 0 이면 None.
    """

    volatility: float
    sharpe_ratio: float
    sortino_ratio: float
    max_drawdown: float
    calmar_ratio: float
    var_95: float
    cvar_95: float
    beta: float | None = None
    tracking_error: float | None = None
    information_ratio: float | None = None


class RiskAnalyzer:
    """Risk analysis and metrics calculation.

    퀀트 조언:
    - 변동성: 연간화 기준 (일별 × √252)
    - Sharpe Ratio > 1.0이면 우수, > 2.0이면 탁월
    - Max Drawdown 15% 이하가 장기 투자에 적합
    - VaR/CVaR은 꼬리 위험(tail risk) 측정
    """

    def __init__(self, risk_free_rate: float = RISK_FREE_RATE) -> None:
        """Initialize risk analyzer.

        Args:
            risk_free_rate: Annual risk-free rate for ratio calculations
                (기본 `config.RISK_FREE_RATE`)
        """
        self.risk_free_rate = risk_free_rate

    def calculate_returns(self, prices: pd.Series, method: str = "simple") -> pd.Series:
        """Calculate returns from price series.

        Args:
            prices: Price series
            method: 'log' 이면 로그 수익률, 그 밖의 값은 단순 수익률 ('simple')

        Returns:
            Returns series (첫 행 등 NaN 은 제거된다)
        """
        if method == "log":
            return np.log(prices / prices.shift(1)).dropna()
        return prices.pct_change().dropna()

    def calculate_volatility(
        self,
        returns: pd.Series,
        annualize: bool = True,
        periods_per_year: int = MOMENTUM.TRADING_DAYS_PER_YEAR,
    ) -> float:
        """Calculate volatility (standard deviation of returns).

        퀀트 조언:
        - 연간화: 일별 변동성 × √252
        - 주식 평균 변동성: 15-20%
        - 채권 평균 변동성: 5-10%

        Args:
            returns: Returns series
            annualize: Whether to annualize
            periods_per_year: 연율화 주기 — 시계열 주기와 맞춘다
                (기본 252, 일별)

        Returns:
            Volatility value
        """
        vol = float(returns.std())
        if annualize:
            vol *= np.sqrt(periods_per_year)
        return vol

    def calculate_sharpe_ratio(
        self,
        returns: pd.Series,
        risk_free_rate: float | None = None,
        periods_per_year: int = MOMENTUM.TRADING_DAYS_PER_YEAR,
    ) -> float:
        """Calculate Sharpe Ratio.

        퀀트 조언:
        - Sharpe = (Return - Rf) / Volatility
        - > 1.0: 좋음, > 2.0: 매우 좋음, > 3.0: 탁월
        - 장기 투자 전략 평가의 핵심 지표

        연율화한 평균 수익에서 연 무위험이자율을 뺀다. 연율 변동성이 정확히 0 일
        때만 0.0 을 돌려준다 — 알려진 한계: 0 이 아닌 상수 시리즈는 `std()` 의
        부동소수 오차로 비율이 폭주할 수 있다 (`tests/test_static_metrics_risk.py`
        의 xfail 이 고정, `metrics.py` 는 `nunique() <= 1` 로 고쳤다).

        Args:
            returns: Returns series
            risk_free_rate: Risk-free rate (default: class rate)
            periods_per_year: 연율화 주기 — 시계열 주기와 맞춘다
                (기본 252, 일별)

        Returns:
            Sharpe ratio
        """
        if risk_free_rate is None:
            risk_free_rate = self.risk_free_rate

        # Annualize returns.
        # `periods_per_year` 를 반드시 시계열 주기와 맞춰야 한다 — 월별 수익률에
        # 252 를 쓰면 분자가 21배, 분모가 4.58배 부풀어 Sharpe 가 20.9배가 된다.
        # VAA 백테스트가 실제로 그 상태였다 (보고 3.204 / 실제 0.153).
        annual_return = returns.mean() * periods_per_year
        annual_vol = self.calculate_volatility(
            returns, annualize=True, periods_per_year=periods_per_year
        )

        if annual_vol == 0:
            return 0.0

        return float((annual_return - risk_free_rate) / annual_vol)

    def calculate_sortino_ratio(
        self, returns: pd.Series, risk_free_rate: float | None = None, target_return: float = 0.0
    ) -> float:
        """Calculate Sortino Ratio (uses downside deviation).

        퀀트 조언:
        - Sortino는 하방 위험만 고려 (상승 변동은 좋은 것)
        - 비대칭 수익 분포에서 Sharpe보다 적합
        - 헤지펀드 평가에 자주 사용

        일별 주기(연 252)를 가정해 연율화한다.

        Args:
            returns: Returns series
            risk_free_rate: Risk-free rate (default: class rate)
            target_return: Target return for downside calculation

        Returns:
            Sortino ratio. 하방 수익이 없거나 하방 편차가 0 이면 inf.
        """
        if risk_free_rate is None:
            risk_free_rate = self.risk_free_rate

        annual_return = returns.mean() * MOMENTUM.TRADING_DAYS_PER_YEAR

        # Downside deviation (only negative returns)
        downside_returns = returns[returns < target_return]
        if len(downside_returns) == 0:
            return float("inf")

        downside_std = downside_returns.std() * np.sqrt(MOMENTUM.TRADING_DAYS_PER_YEAR)

        if downside_std == 0:
            return float("inf")

        return float((annual_return - risk_free_rate) / downside_std)

    def calculate_max_drawdown(
        self, prices: pd.Series | np.ndarray
    ) -> tuple[float, pd.Timestamp, pd.Timestamp]:
        """Calculate Maximum Drawdown.

        퀀트 조언:
        - MDD = 고점에서 저점까지 최대 하락폭
        - 심리적으로 매우 중요한 지표
        - VAA 전략 목표: MDD < 15%
        - Buy & Hold S&P 500: MDD ~55% (2008-2009)

        Args:
            prices: Price series (ndarray 면 위치 인덱스 Series 로 바꾼다)

        Returns:
            Tuple of (max_drawdown, peak_date, trough_date). MDD 는 양수 소수,
            날짜는 입력 인덱스의 라벨이다 (ndarray 입력이면 정수 위치).
        """
        if isinstance(prices, np.ndarray):
            prices = pd.Series(prices)

        # Calculate running maximum
        running_max = prices.expanding().max()

        # Calculate drawdown
        drawdown = (prices - running_max) / running_max

        # Find max drawdown
        max_dd = drawdown.min()

        # Find dates
        trough_idx = drawdown.idxmin()
        peak_idx = prices.loc[:trough_idx].idxmax()

        return abs(max_dd), peak_idx, trough_idx

    def calculate_calmar_ratio(self, returns: pd.Series, prices: pd.Series) -> float:
        """Calculate Calmar Ratio (Return / Max Drawdown).

        퀀트 조언:
        - Calmar = 연환산 수익률 / MDD
        - > 1.0이면 MDD를 1년 내 회복 가능
        - 헤지펀드 목표: Calmar > 1.5

        연환산 수익률은 일별 주기(연 252)를 가정한 산술 평균이다.

        Args:
            returns: Returns series
            prices: Price series for MDD calculation

        Returns:
            Calmar ratio. MDD 가 0 이면 inf.
        """
        annual_return = returns.mean() * MOMENTUM.TRADING_DAYS_PER_YEAR
        max_dd, _, _ = self.calculate_max_drawdown(prices)

        if max_dd == 0:
            return float("inf")

        return float(annual_return / max_dd)

    def calculate_var(
        self, returns: pd.Series, confidence: float = 0.95, method: str = "historical"
    ) -> float:
        """Calculate Value at Risk.

        퀀트 조언:
        - VaR: 주어진 신뢰수준에서 최대 손실
        - 95% VaR = 5% 확률로 이보다 큰 손실 발생
        - 규제 자본 계산의 핵심 (Basel III)

        알려진 한계: 분위수에 `abs()` 를 씌우므로, 분위수가 양수(이익)인 시리즈도
        양의 손실로 보고된다 (`tests/test_static_metrics_risk.py` 의 xfail 이 고정).

        Args:
            returns: Returns series
            confidence: Confidence level
            method: 'historical' 이면 역사적 분위수, 그 밖의 값은 정규분포 가정
                ('parametric')

        Returns:
            VaR value (positive number representing loss)
        """
        if method == "historical":
            var = returns.quantile(1 - confidence)
        else:
            # Parametric (assumes normal distribution)
            from scipy import stats

            mean = returns.mean()
            std = returns.std()
            var = stats.norm.ppf(1 - confidence, mean, std)

        return float(abs(var))

    def calculate_cvar(self, returns: pd.Series, confidence: float = 0.95) -> float:
        """Calculate Conditional VaR (Expected Shortfall).

        퀀트 조언:
        - CVaR = VaR을 초과하는 손실의 평균
        - VaR보다 꼬리 위험을 더 잘 포착
        - 점점 VaR 대신 CVaR 사용 추세

        Args:
            returns: Returns series
            confidence: Confidence level

        Returns:
            CVaR value (양수 소수). 역사적 VaR 이하의 수익이 없으면 VaR 값.
        """
        var = self.calculate_var(returns, confidence)
        var_threshold = -var  # Convert to return space

        # Average of returns below VaR
        tail_returns = returns[returns <= var_threshold]

        if len(tail_returns) == 0:
            return var

        return float(abs(tail_returns.mean()))

    def calculate_beta(self, returns: pd.Series, benchmark_returns: pd.Series) -> float:
        """Calculate Beta (market sensitivity).

        퀀트 조언:
        - Beta = Cov(r, r_m) / Var(r_m)
        - β > 1: 시장보다 변동성 높음
        - β < 1: 시장보다 변동성 낮음
        - VAA 목표: β < 0.5 (시장 대비 낮은 변동성)

        Args:
            returns: Strategy returns
            benchmark_returns: Benchmark (market) returns

        Returns:
            Beta value. 날짜를 맞춘 관측이 2개 미만이거나 벤치마크 분산이 0 이면 1.0.
        """
        # Align series
        aligned = pd.concat([returns, benchmark_returns], axis=1).dropna()
        if len(aligned) < 2:
            return 1.0

        cov = aligned.iloc[:, 0].cov(aligned.iloc[:, 1])
        var = aligned.iloc[:, 1].var()

        if var == 0:
            return 1.0

        return float(cov / var)

    def calculate_all_metrics(
        self, returns: pd.Series, prices: pd.Series, benchmark_returns: pd.Series | None = None
    ) -> RiskMetrics:
        """Calculate all risk metrics.

        모든 지표를 기본 주기(일별, 연 252)와 인스턴스의 무위험이자율로 계산한다.
        벤치마크가 있으면 베타·추적오차·정보비율도 채운다.

        Args:
            returns: Strategy returns
            prices: Price series
            benchmark_returns: Optional benchmark returns

        Returns:
            RiskMetrics dataclass
        """
        vol = self.calculate_volatility(returns)
        sharpe = self.calculate_sharpe_ratio(returns)
        sortino = self.calculate_sortino_ratio(returns)
        max_dd, _, _ = self.calculate_max_drawdown(prices)
        calmar = self.calculate_calmar_ratio(returns, prices)
        var_95 = self.calculate_var(returns)
        cvar_95 = self.calculate_cvar(returns)

        beta = None
        tracking_error = None
        information_ratio = None

        if benchmark_returns is not None:
            beta = self.calculate_beta(returns, benchmark_returns)

            # Tracking error
            active_returns = returns - benchmark_returns
            tracking_error = self.calculate_volatility(active_returns.dropna())

            # Information ratio
            if tracking_error > 0:
                excess_return = (
                    returns.mean() - benchmark_returns.mean()
                ) * MOMENTUM.TRADING_DAYS_PER_YEAR
                information_ratio = excess_return / tracking_error

        return RiskMetrics(
            volatility=vol,
            sharpe_ratio=sharpe,
            sortino_ratio=sortino,
            max_drawdown=max_dd,
            calmar_ratio=calmar,
            var_95=var_95,
            cvar_95=cvar_95,
            beta=beta,
            tracking_error=tracking_error,
            information_ratio=information_ratio,
        )

    def get_risk_report(self, metrics: RiskMetrics) -> str:
        """Generate human-readable risk report.

        Args:
            metrics: RiskMetrics object

        Returns:
            Formatted report string (Sharpe·MDD 등급 라벨 포함, 여러 줄)
        """
        report: list[str] = []
        report.append("=" * 50)
        report.append("📊 RISK ANALYSIS REPORT")
        report.append("=" * 50)

        report.append(f"\n📈 Volatility: {metrics.volatility:.1%}")
        report.append("   (Annualized standard deviation of returns)")

        report.append(f"\n⚡ Sharpe Ratio: {metrics.sharpe_ratio:.2f}")
        quality = (
            "🟢 Excellent"
            if metrics.sharpe_ratio > 2
            else "🟡 Good"
            if metrics.sharpe_ratio > 1
            else "🟠 Fair"
            if metrics.sharpe_ratio > 0.5
            else "🔴 Poor"
        )
        report.append(f"   Quality: {quality}")

        report.append(f"\n📉 Max Drawdown: {metrics.max_drawdown:.1%}")
        mdd_quality = (
            "🟢 Low Risk"
            if metrics.max_drawdown < 0.15
            else "🟡 Moderate"
            if metrics.max_drawdown < 0.25
            else "🔴 High Risk"
        )
        report.append(f"   Risk Level: {mdd_quality}")

        report.append(f"\n🎯 Calmar Ratio: {metrics.calmar_ratio:.2f}")
        report.append("   (Return / Max Drawdown)")

        report.append(f"\n⚠️ VaR (95%): {metrics.var_95:.1%}")
        report.append("   (5% chance of losing more in a day)")

        report.append(f"\n💀 CVaR (95%): {metrics.cvar_95:.1%}")
        report.append("   (Expected loss when VaR is breached)")

        if metrics.beta is not None:
            report.append(f"\n📊 Beta: {metrics.beta:.2f}")
            beta_desc = (
                "more volatile than"
                if metrics.beta > 1
                else "less volatile than"
                if metrics.beta < 1
                else "same as"
            )
            report.append(f"   (Portfolio is {beta_desc} the market)")

        if metrics.information_ratio is not None:
            report.append(f"\n🎖️ Information Ratio: {metrics.information_ratio:.2f}")
            report.append("   (Active return per unit of tracking error)")

        report.append("\n" + "=" * 50)

        return "\n".join(report)
