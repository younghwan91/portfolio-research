"""
Risk Analysis Module

Provides comprehensive risk metrics and analysis for portfolio management.

퀀트 관점:
- 리스크 관리는 수익률만큼 중요
- Sharpe Ratio, Max Drawdown, VaR 등 핵심 지표 제공
- 포트폴리오 최적화의 기초

정의는 `docs/factor-system/05-math-spec.md` 의 'Sharpe 규약'·'지표 규약' 절을 따른다.
예외 하나: `calculate_max_drawdown` 은 기존 VAA 계약대로 **양수** MDD 를 돌려준다
(`analysis/backtest.py::BacktestResult` 와 시각화가 양수를 전제한다). 스펙의 음수 MDD 는
`analysis/metrics.py::calculate_max_drawdown` 이 돌려준다.

연율화 주기(`periods_per_year`)는 수익률 주기에 맞춰 넘긴다(일별 252, 월별 12).
Sharpe·Sortino·Calmar·종합 지표는 넘기지 않으면 `FutureWarning` 과 함께 예전 기본값
252 를 쓴다 — 월별 수익률에 252 를 쓰면 Sharpe 가 20.9배 부푼다(실측, MET-2·RISK-1).
"""

from __future__ import annotations

import logging
from collections.abc import Hashable
from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..config import MOMENTUM, RISK_FREE_RATE
from .metrics import _resolve_periods_per_year, calculate_cagr

logger = logging.getLogger(__name__)

#: `calculate_var`·`calculate_cvar` 가 받는 방법 이름.
VAR_METHODS = ("historical", "parametric")


@dataclass
class RiskMetrics:
    """Container for risk metrics.

    비율·변동성은 `calculate_all_metrics` 에 넘긴 주기로 연율화한 값이다. VaR·CVaR 은
    연율화하지 않은 **기간 단위** 값이다 (일별 수익률이면 하루, 월별이면 한 달).

    Attributes:
        volatility: 연율 변동성 (소수).
        sharpe_ratio: 연율 Sharpe (초과수익 기준). 정의할 수 없으면 NaN.
        sortino_ratio: 연율 Sortino (반편차 기준). 하방편차가 0 이면 NaN.
        max_drawdown: 최대 낙폭 (양수 소수 — 기존 VAA 계약).
        calmar_ratio: CAGR / MDD. MDD 가 0 이면 NaN.
        var_95: 95% 역사적 VaR (기간 단위 손실, 0 이상).
        cvar_95: 95% 역사적 CVaR (기간 단위 손실, 0 이상).
        beta: 벤치마크 대비 베타. 벤치마크가 없으면 None, 계산할 수 없으면 NaN.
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
    - 변동성: 연간화 기준 (일별 × √252, 월별 × √12)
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

        결측 가격을 직전 값으로 메우지 않는다(`fill_method=None`, RISK-7) — 메우면 결측일이
        0% 수익이 되고 다음 날에 두 기간 수익이 한꺼번에 몰린다. 결측 가격에 닿은 수익은
        NaN 이 되어 빠지고, 첫 행 외에 빠진 행이 있으면 경고 로그를 남긴다.

        Args:
            prices: Price series
            method: 'log' 이면 로그 수익률, 그 밖의 값은 단순 수익률 ('simple')

        Returns:
            Returns series (첫 행과 결측 가격에 닿은 행은 제거된다)
        """
        if method == "log":
            out = np.log(prices / prices.shift(1)).dropna()
        else:
            out = prices.pct_change(fill_method=None).dropna()
        dropped = len(prices) - 1 - len(out)
        if dropped > 0:
            logger.warning(
                "calculate_returns: 결측 가격으로 수익률 %d행이 빠졌다 (가격 %d → 수익률 %d행)",
                dropped,
                len(prices),
                len(out),
            )
        return out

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
        periods_per_year: int | None = None,
    ) -> float:
        """Calculate Sharpe Ratio.

        퀀트 조언:
        - Sharpe = (Return - Rf) / Volatility
        - > 1.0: 좋음, > 2.0: 매우 좋음, > 3.0: 탁월
        - 장기 투자 전략 평가의 핵심 지표

        Sharpe = (mean(r)·ann − rf) / (std(r)·√ann) — `analysis/metrics.py` 의
        mean(r − rf/ann)/std(r)·√ann 과 대수적으로 같은 값이다.

        `periods_per_year` 는 수익률 주기에 맞춰 반드시 넘긴다(MET-2). 넘기지 않으면
        `FutureWarning` 과 함께 예전 기본값 252(일별)를 쓴다.

        정의할 수 없으면 NaN 이다: 빈 시리즈, 값이 하나뿐인 시리즈(관측 1개 포함),
        연율 변동성이 0 이거나 유한하지 않은 경우. 예전에는 변동성 0 을 0.0 으로
        보고했고, 0 이 아닌 상수 시리즈는 `std()` 의 부동소수 오차(1e-18)로 비율이
        폭주했다.

        Args:
            returns: Returns series
            risk_free_rate: Risk-free rate (default: class rate)
            periods_per_year: 연율화 주기 — 시계열 주기와 맞춘다 (일별 252, 월별 12)

        Returns:
            Sharpe ratio. 정의할 수 없으면 NaN.
        """
        ann = _resolve_periods_per_year(
            periods_per_year, MOMENTUM.TRADING_DAYS_PER_YEAR, "RiskAnalyzer.calculate_sharpe_ratio"
        )
        if risk_free_rate is None:
            risk_free_rate = self.risk_free_rate
        if returns.empty or returns.nunique(dropna=True) <= 1:
            return float("nan")

        # Annualize returns.
        # `periods_per_year` 를 반드시 시계열 주기와 맞춰야 한다 — 월별 수익률에
        # 252 를 쓰면 분자가 21배, 분모가 4.58배 부풀어 Sharpe 가 20.9배가 된다.
        # VAA 백테스트가 실제로 그 상태였다 (보고 3.204 / 실제 0.153).
        annual_return = returns.mean() * ann
        annual_vol = self.calculate_volatility(returns, annualize=True, periods_per_year=ann)

        if not np.isfinite(annual_vol) or annual_vol == 0:
            return float("nan")

        return float((annual_return - risk_free_rate) / annual_vol)

    def calculate_sortino_ratio(
        self,
        returns: pd.Series,
        risk_free_rate: float | None = None,
        target_return: float | None = None,
        periods_per_year: int | None = None,
    ) -> float:
        """Calculate Sortino Ratio (uses downside semi-deviation).

        퀀트 조언:
        - Sortino는 하방 위험만 고려 (상승 변동은 좋은 것)
        - 비대칭 수익 분포에서 Sharpe보다 적합
        - 헤지펀드 평가에 자주 사용

        `05-math-spec.md` '지표 규약' 의 정석 정의다 (RISK-10)::

            MAR     = rf / ann   (target_return 을 주면 그 값, 기간 단위)
            DD      = √( (1/T) · Σ_t min(r_t − MAR, 0)² )     ← 전체 T 로 나눈 반편차
            Sortino = mean(r − MAR) / DD × √ann

        예전 구현은 목표 미만 관측만 골라 그 표본표준편차를 썼다 — 손실 크기가 고르면
        하방편차가 0 에 가까워 Sortino 가 폭발하고, 음수가 하나면 NaN 이었다. 또
        관측 선택(`target_return`)과 분자(rf)에 서로 다른 기준을 썼고, 주기가 252 로
        고정이라 월별 수익률에서 부풀었다 (RISK-1). NaN 관측은 건너뛴다.

        Args:
            returns: Returns series
            risk_free_rate: 연 무위험이자율 (default: class rate). `target_return` 이
                None 일 때 MAR = risk_free_rate / periods_per_year.
            target_return: 기간 단위 MAR. 주면 rf 대신 분자·하방편차 모두에 이 값을 쓴다.
            periods_per_year: 연율화 주기 — 시계열 주기와 맞춘다 (일별 252, 월별 12).
                넘기지 않으면 `FutureWarning` 과 함께 252.

        Returns:
            Sortino ratio. 빈 시리즈이거나 MAR 아래 관측이 없으면(하방편차 0) NaN.
        """
        ann = _resolve_periods_per_year(
            periods_per_year, MOMENTUM.TRADING_DAYS_PER_YEAR, "RiskAnalyzer.calculate_sortino_ratio"
        )
        if risk_free_rate is None:
            risk_free_rate = self.risk_free_rate
        mar = risk_free_rate / ann if target_return is None else target_return

        active = returns.dropna() - mar
        if active.empty:
            return float("nan")
        downside_dev = float(np.sqrt((active.clip(upper=0.0) ** 2).mean()))
        if not np.isfinite(downside_dev) or downside_dev == 0.0:
            return float("nan")
        return float(active.mean() / downside_dev * np.sqrt(ann))

    def calculate_max_drawdown(
        self, prices: pd.Series | np.ndarray
    ) -> tuple[float, Hashable, Hashable]:
        """Calculate Maximum Drawdown.

        퀀트 조언:
        - MDD = 고점에서 저점까지 최대 하락폭
        - 심리적으로 매우 중요한 지표
        - VAA 전략 목표: MDD < 15%
        - Buy & Hold S&P 500: MDD ~55% (2008-2009)

        기존 VAA 계약대로 **양수**를 돌려준다(스펙의 음수 MDD 는
        `analysis/metrics.py::calculate_max_drawdown`). 첫 값을 기준점으로 삼으므로
        가격(또는 원금부터 쌓은 자산 곡선)을 넘긴다. 가격이 0 이하로 내려가면 전손이라
        MDD 는 1 에서 멈춘다. NaN 은 건너뛴다.

        Args:
            prices: Price series. ndarray 면 위치 인덱스(0, 1, …) Series 로 바꾼다.

        Returns:
            Tuple of (max_drawdown, peak_label, trough_label). MDD 는 0 이상 1 이하의
            소수다. 고점·저점은 입력 인덱스의 라벨이다 — Series 면 그 인덱스 값
            (예: `pd.Timestamp`), ndarray 면 정수 위치다 (RISK-9).

        Raises:
            ValueError: 유효한(NaN 아닌) 가격이 하나도 없으면.
        """
        if isinstance(prices, np.ndarray):
            prices = pd.Series(prices)
        prices = prices.dropna()
        if prices.empty:
            raise ValueError("calculate_max_drawdown: 유효한 가격이 없다 (빈 입력 또는 전부 NaN)")

        # Calculate running maximum
        running_max = prices.expanding().max()

        # Calculate drawdown — 전손 아래로 내려가지 않는다
        drawdown = ((prices - running_max) / running_max).clip(lower=-1.0)

        # Find max drawdown
        max_dd = float(drawdown.min())

        # Find dates
        trough_idx = drawdown.idxmin()
        peak_idx = prices.loc[:trough_idx].idxmax()

        return abs(max_dd), peak_idx, trough_idx

    def calculate_calmar_ratio(
        self, returns: pd.Series, prices: pd.Series, periods_per_year: int | None = None
    ) -> float:
        """Calculate Calmar Ratio (CAGR / Max Drawdown).

        퀀트 조언:
        - Calmar = CAGR / MDD
        - > 1.0이면 MDD를 1년 내 회복 가능
        - 헤지펀드 목표: Calmar > 1.5

        분자는 `returns` 를 복리로 쌓은 CAGR = Π(1+r)^(ann/T) − 1 이다 (RISK-2) — 팩터
        엔진·TAA·`BacktestResult` 와 같은 정의다. 예전에는 산술평균 × 252 라 변동성이
        크면 부풀었고 월별 수익률에서는 21배가 됐다. 분모는 `prices` 의 MDD(양수)다.

        Args:
            returns: Returns series
            prices: Price series for MDD calculation
            periods_per_year: 연율화 주기 — 시계열 주기와 맞춘다 (일별 252, 월별 12).
                넘기지 않으면 `FutureWarning` 과 함께 252.

        Returns:
            Calmar ratio. 수익률이 비었거나 MDD 가 0 이면 NaN (스펙: 보고 지표의 MDD 0
            은 NaN).
        """
        ann = _resolve_periods_per_year(
            periods_per_year, MOMENTUM.TRADING_DAYS_PER_YEAR, "RiskAnalyzer.calculate_calmar_ratio"
        )
        clean = returns.dropna()
        if clean.empty:
            return float("nan")
        growth = float((1.0 + clean).prod())
        cagr = calculate_cagr(1.0, growth, len(clean) / ann)
        max_dd, _, _ = self.calculate_max_drawdown(prices)

        if not max_dd > 0:
            return float("nan")

        return float(cagr / max_dd)

    @staticmethod
    def _check_var_args(confidence: float, method: str) -> None:
        """VaR·CVaR 인자를 검증한다.

        예전에는 'historical' 이 아닌 모든 문자열(오타 포함)이 조용히 parametric 으로
        갔다 (RISK-4).

        Args:
            confidence: 신뢰수준 (0 과 1 사이).
            method: `VAR_METHODS` 중 하나.

        Raises:
            ValueError: 신뢰수준이 (0, 1) 밖이거나 방법 이름이 알 수 없는 것이면.
        """
        if not 0.0 < confidence < 1.0:
            raise ValueError(f"confidence 는 0 과 1 사이여야 한다: {confidence}")
        if method not in VAR_METHODS:
            raise ValueError(f"method 는 {VAR_METHODS} 중 하나여야 한다: {method!r}")

    def calculate_var(
        self, returns: pd.Series, confidence: float = 0.95, method: str = "historical"
    ) -> float:
        """Calculate Value at Risk.

        퀀트 조언:
        - VaR: 주어진 신뢰수준에서 최대 손실
        - 95% VaR = 5% 확률로 이보다 큰 손실 발생
        - 규제 자본 계산의 핵심 (Basel III)

        VaR = max(−q, 0), q 는 수익률의 (1 − confidence) 분위수다 (RISK-4). 예전에는
        `abs(q)` 라 최악 5% 도 이익인 시리즈(q > 0)의 이익을 손실로 보고했다. 연율화하지
        않은 기간 단위 값이다. NaN 관측은 건너뛴다.

        Args:
            returns: Returns series
            confidence: Confidence level (0 과 1 사이)
            method: 'historical'(역사적 분위수) 또는 'parametric'(정규분포 가정)

        Returns:
            VaR (0 이상의 기간 단위 손실). 유효한 수익률이 없으면 NaN.

        Raises:
            ValueError: `confidence` 가 (0, 1) 밖이거나 `method` 를 알 수 없으면.
        """
        self._check_var_args(confidence, method)
        clean = returns.dropna()
        if clean.empty:
            return float("nan")
        if method == "historical":
            q = float(clean.quantile(1 - confidence))
        else:
            # Parametric (assumes normal distribution)
            from scipy import stats

            q = float(stats.norm.ppf(1 - confidence, clean.mean(), clean.std()))

        return max(-q, 0.0)

    def calculate_cvar(
        self, returns: pd.Series, confidence: float = 0.95, method: str = "historical"
    ) -> float:
        """Calculate Conditional VaR (Expected Shortfall).

        퀀트 조언:
        - CVaR = VaR을 초과하는 손실의 평균
        - VaR보다 꼬리 위험을 더 잘 포착
        - 점점 VaR 대신 CVaR 사용 추세

        `method` 를 VaR 와 같은 방법으로 쓴다 (RISK-5 — 예전에는 전달하지 않아 항상
        historical 이었다). 부호도 VaR 와 같다 — 손실을 0 이상으로, 이익은 0 으로.

        - historical: q = (1 − c) 분위수 이하 수익의 평균 m → max(−m, 0).
        - parametric: 정규분포의 기대 손실 −μ + σ·φ(Φ⁻¹(c)) / (1 − c) → max(·, 0).

        Args:
            returns: Returns series
            confidence: Confidence level (0 과 1 사이)
            method: 'historical' 또는 'parametric'

        Returns:
            CVaR (0 이상의 기간 단위 손실, 같은 방법의 VaR 이상). 유효한 수익률이 없으면 NaN.

        Raises:
            ValueError: `confidence` 가 (0, 1) 밖이거나 `method` 를 알 수 없으면.
        """
        self._check_var_args(confidence, method)
        clean = returns.dropna()
        if clean.empty:
            return float("nan")
        if method == "historical":
            q = clean.quantile(1 - confidence)
            tail_mean = float(clean[clean <= q].mean())
            return max(-tail_mean, 0.0)

        from scipy import stats

        mu = float(clean.mean())
        sigma = float(clean.std())
        density = float(stats.norm.pdf(stats.norm.ppf(confidence)))
        expected_loss = -mu + sigma * density / (1 - confidence)
        return max(expected_loss, 0.0)

    def calculate_beta(self, returns: pd.Series, benchmark_returns: pd.Series) -> float:
        """Calculate Beta (market sensitivity).

        퀀트 조언:
        - Beta = Cov(r, r_m) / Var(r_m)
        - β > 1: 시장보다 변동성 높음
        - β < 1: 시장보다 변동성 낮음
        - VAA 목표: β < 0.5 (시장 대비 낮은 변동성)

        두 시리즈가 모두 값이 있는 날짜만 쓴다. 그 정렬로 어느 쪽이든 행이 빠지면
        경고 로그를 남긴다 (RISK-6, CLAUDE.md §1).

        Args:
            returns: Strategy returns
            benchmark_returns: Benchmark (market) returns

        Returns:
            Beta value. 날짜를 맞춘 관측이 2개 미만이거나 벤치마크 분산이 0(또는 비유한)
            이면 NaN — 예전의 1.0 은 "시장과 같다" 는 그럴듯한 값이라 실패가 숨었다.
        """
        # Align series
        aligned = pd.concat([returns, benchmark_returns], axis=1).dropna()
        lost_strategy = len(returns) - len(aligned)
        lost_benchmark = len(benchmark_returns) - len(aligned)
        if lost_strategy > 0 or lost_benchmark > 0:
            logger.warning(
                "calculate_beta: 공통 날짜 정렬로 전략 %d행, 벤치마크 %d행이 빠졌다 (남은 %d행)",
                lost_strategy,
                lost_benchmark,
                len(aligned),
            )
        if len(aligned) < 2:
            return float("nan")

        cov = float(aligned.iloc[:, 0].cov(aligned.iloc[:, 1]))
        var = float(aligned.iloc[:, 1].var())

        if not np.isfinite(var) or var == 0:
            return float("nan")

        return cov / var

    def calculate_all_metrics(
        self,
        returns: pd.Series,
        prices: pd.Series,
        benchmark_returns: pd.Series | None = None,
        periods_per_year: int | None = None,
    ) -> RiskMetrics:
        """Calculate all risk metrics.

        모든 지표를 같은 `periods_per_year` 와 인스턴스의 무위험이자율로 계산한다
        (RISK-8 — 예전에는 252 고정이었다). 벤치마크가 있으면 베타·추적오차·정보비율도
        채운다. 추적오차와 정보비율은 같은 표본(두 시리즈가 모두 있는 날짜)에서 잰다 —
        예전에는 정보비율 분자가 각 시리즈 전 구간 평균이라 분모와 표본이 달랐다.

        Args:
            returns: Strategy returns
            prices: Price series
            benchmark_returns: Optional benchmark returns
            periods_per_year: 연율화 주기 — 시계열 주기와 맞춘다 (일별 252, 월별 12).
                넘기지 않으면 `FutureWarning` 과 함께 252.

        Returns:
            RiskMetrics dataclass
        """
        ann = _resolve_periods_per_year(
            periods_per_year, MOMENTUM.TRADING_DAYS_PER_YEAR, "RiskAnalyzer.calculate_all_metrics"
        )
        vol = self.calculate_volatility(returns, periods_per_year=ann)
        sharpe = self.calculate_sharpe_ratio(returns, periods_per_year=ann)
        sortino = self.calculate_sortino_ratio(returns, periods_per_year=ann)
        max_dd, _, _ = self.calculate_max_drawdown(prices)
        calmar = self.calculate_calmar_ratio(returns, prices, periods_per_year=ann)
        var_95 = self.calculate_var(returns)
        cvar_95 = self.calculate_cvar(returns)

        beta = None
        tracking_error = None
        information_ratio = None

        if benchmark_returns is not None:
            beta = self.calculate_beta(returns, benchmark_returns)

            # 추적오차·정보비율은 공통 날짜의 초과수익 하나에서 잰다
            active_returns = (returns - benchmark_returns).dropna()
            tracking_error = self.calculate_volatility(active_returns, periods_per_year=ann)

            if tracking_error > 0:
                information_ratio = float(active_returns.mean()) * ann / tracking_error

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
        report.append("   (CAGR / Max Drawdown)")

        report.append(f"\n⚠️ VaR (95%): {metrics.var_95:.1%}")
        report.append("   (5% chance of losing more in one period)")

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
