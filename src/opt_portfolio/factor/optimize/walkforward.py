"""
Walk-Forward 파라미터 최적화 — 이 시스템에서 PO 의 유일한 공식 경로

프로토콜:
    ┌─ train (확장 윈도) ─┐ embargo ┌─ test ─┐
    │  탐색: 여기서만      │  h일    │ 평가만  │
    └─────────────────────┘         └────────┘
    폴드마다 train 에서 최적 파라미터를 고르고, 그 파라미터로 test 를
    한 번만 실행한다. 모든 폴드의 test 수익률을 이어붙인 것이
    전략의 유일한 공식 성과다.

퀀트 관점:
- embargo 는 train 끝과 test 시작 사이의 **달력일** 여유 간격이다(기본 21).
  월간(≈30 달력일)·분기(≈91 달력일) 보유기간보다 짧으므로 "embargo ≥ 보유기간"
  계약이 아니다. 그래도 누수가 없는 이유는 train 목적함수가 `train_end` 까지
  실현된 일별 수익만 쓰는 백테스트라 순방향 수익 겹침이 목적값에 들어가지
  않고, 순방향 수익을 쓰는 팩터 선택은 IC 확정 지연을 따로 두기 때문이다
  (`05-math-spec.md` §5 "embargo", WF-8).
- 전체 표본 최적화 함수는 이 모듈에 **없다**. 원하면 search() 를 직접
  쓸 수 있지만, 그 결과에는 OOS 성과가 없으므로 보고할 수 없다.
- 최종 보고는 DSR 로 정산한다: n_trials = 전 폴드 시도 합계.
  같은 데이터에서 실험을 반복할수록 DSR 은 스스로 나빠진다 — 정직한 설계.
"""

from __future__ import annotations

import inspect
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from opt_portfolio.constants import (
    RISK_FREE_RATE,
    TRADING_DAYS_PER_MONTH,
    TRADING_DAYS_PER_YEAR,
)
from opt_portfolio.factor.optimize.search import (
    Params,
    ParamsKey,
    ParamSpace,
    SearchResult,
    grid_params,
    params_key,
    search,
)
from opt_portfolio.factor.research.overfitting import deflated_sharpe_ratio

#: evaluate(params, start, end) → 해당 구간의 일별 수익률
Evaluator = Callable[..., pd.Series]

logger = logging.getLogger(__name__)

#: 목적함수가 값을 내는 최소 관측 수 (거래일). 이보다 짧으면 -inf 로 탐색에서 도태된다.
MIN_OBJECTIVE_OBS = 60

#: 검증 구간의 최소 길이 (달력일). 이보다 짧아지는 꼬리 폴드는 만들지 않는다.
MIN_TEST_DAYS = 60


def _years_to_months(years: float, name: str) -> int:
    """연수를 개월 수로 정확히 바꾼다 — 잘라내지 않는다 (A 1-20).

    `int(1.5)` 는 1 이라 `--min-train-years 1.5` 가 조용히 1년 학습이 됐다.
    월 단위로 나눠떨어지는 값(1.5 → 18, 0.25 → 3)만 받고, 그 밖(1.3년 = 15.6개월)은
    어떻게 반올림할지 호출자가 정하도록 거절한다.

    Args:
        years: 연수 (양수).
        name: 오류 메시지에 쓸 인자 이름.

    Returns:
        개월 수 (1 이상).

    Raises:
        ValueError: 양수가 아니거나 유한하지 않거나, 12배가 정수가 아닐 때.
    """
    months = float(years) * 12.0
    if not np.isfinite(months) or months <= 0:
        raise ValueError(f"{name} 는 양수여야 합니다: {years}")
    whole = round(months)
    if abs(months - whole) > 1e-9:
        raise ValueError(
            f"{name}={years} 는 {months:g}개월이라 월 단위로 나눠떨어지지 않습니다 — "
            "개월 수가 정수가 되는 값(예: 1.5, 0.25)을 쓰십시오"
        )
    return int(whole)


def _rss_gb() -> float:
    """현재 프로세스 RSS (GB). psutil 없이 procfs 로 — 의존성을 늘리지 않는다.

    statm 은 페이지 수를 주므로 페이지 크기를 OS 에 묻는다. 4096 으로 박아 두면
    16KB·64KB 페이지 커널(arm64 등)에서 RSS 를 4~16배 작게 보고한다 (WF-5).

    Returns:
        RSS (GiB). /proc 나 페이지 크기를 읽을 수 없으면(리눅스가 아니면) NaN.
    """
    try:
        with open("/proc/self/statm", encoding="ascii") as fh:
            pages = int(fh.read().split()[1])
        page_size = os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, AttributeError):
        # 리눅스가 아니면 계측을 포기한다 (실행은 막지 않는다)
        return float("nan")
    return pages * page_size / 1024**3


class InsufficientHistoryError(ValueError):
    """데이터 기간이 walk-forward 폴드 하나를 만들기에도 짧을 때."""


@dataclass(frozen=True)
class Fold:
    """walk-forward 폴드 하나의 구간 경계 (모두 달력일, 양끝 포함).

    Attributes:
        train_start: 학습 구간 시작.
        train_end: 학습 구간 끝 (test_start − embargo).
        test_start: 검증 구간 시작.
        test_end: 검증 구간 끝.
    """

    train_start: pd.Timestamp
    train_end: pd.Timestamp
    test_start: pd.Timestamp
    test_end: pd.Timestamp


def walk_forward_folds(
    calendar: pd.DatetimeIndex,
    *,
    min_train_years: float = 5.0,
    test_months: int = 12,
    embargo_days: int = TRADING_DAYS_PER_MONTH,
    train_window_years: float | None = None,
) -> list[Fold]:
    """확장 윈도(기본) 또는 롤링 윈도 분할.

    확장 vs 롤링은 시장 비정상성(non-stationarity)에 대한 가정 차이다:
    - 확장: 과거 관계가 지속된다고 보고 표본을 최대한 쓴다 (추정 분산 ↓)
    - 롤링: 시장 구조가 변한다고 보고 최근만 쓴다 (편향 ↓, 분산 ↑)
    어느 쪽이 맞는지는 **데이터가 답할 문제**다 — 둘 다 돌려 OOS 를 비교하면
    된다. 단 그 비교 자체가 긴 히스토리를 요구한다 (5년이면 폴드가 2개뿐이라
    두 방식을 구분할 검정력이 없다).

    어느 쪽이든 **검증 구간은 항상 학습 구간 이후**다 — 오래된 데이터가
    최근 예측에 섞여 들어가지 않는다. 긴 히스토리가 사는 것은 '옛날 신호'가
    아니라 '독립적인 검증 횟수'다.

    Args:
        calendar: 전체 거래일 인덱스. 첫날·마지막 날이 표본 경계다.
        min_train_years: 첫 검증 구간 전 최소 학습 기간 (년, 양수). 월 단위로
            나눠떨어지는 소수는 그대로 쓴다(1.5년 = 18개월). 예전에는 `int()` 로
            잘려 1.5년이 조용히 1년이 됐다 (A 1-20).
        test_months: 검증 구간 길이 (개월, 1 이상). 마지막 폴드는 표본 끝에서 잘린다.
        embargo_days: train 종료와 test 시작 사이 간격 (거래일 아님, 달력일). 보유기간
            이상이라는 계약이 **아니다** — 기본 21 달력일은 월간 보유기간(≈30일)보다
            짧다. 누수 방지는 train 목적값이 `train_end` 까지 실현된 수익만 쓰는 데서
            오고, embargo 는 그 위의 여유 간격이다 (모듈 독스트링, WF-8).
        train_window_years: None 이면 **확장 윈도** (학습 구간이 계속 자란다).
            숫자를 주면 **롤링 윈도** — 각 폴드가 직전 N년만 학습한다 (양수, 월 단위로
            나눠떨어져야 한다 — min_train_years 와 같은 규칙).

    Returns:
        시간순 폴드 목록. 검증 구간이 60일 미만이 되는 꼬리 폴드는 만들지 않고,
        그 꼬리가 OOS 에서 빠진다는 경고를 남긴다 (WF-7).

    Raises:
        ValueError: 연수가 양수가 아니거나 월 단위로 나눠떨어지지 않을 때, test_months 가
            1 미만일 때, 폴드를 하나도 만들 수 없을 만큼 표본이 짧을 때.
    """
    if test_months < 1:
        raise ValueError(f"test_months 는 1 이상이어야 합니다: {test_months}")
    train_months = _years_to_months(min_train_years, "min_train_years")
    window_months = (
        None
        if train_window_years is None
        else _years_to_months(train_window_years, "train_window_years")
    )
    start, end = calendar[0], calendar[-1]
    first_test = start + pd.DateOffset(months=train_months)
    folds = []
    test_start = first_test
    while test_start < end:
        test_end = min(test_start + pd.DateOffset(months=test_months), end)
        train_end = test_start - pd.Timedelta(days=embargo_days)
        if train_end <= start:
            break
        if (test_end - test_start).days < MIN_TEST_DAYS:
            # 조용히 버리면 OOS 가 표본 끝보다 일찍 끝난 이유가 어디에도 남지 않는다 (§1)
            logger.warning(
                "마지막 검증 꼬리 %s~%s (%d 달력일) 는 최소 %d일 미만이라 폴드로 만들지 않는다 "
                "— 이 구간은 OOS 수익률에서 빠진다",
                test_start.date(),
                test_end.date(),
                (test_end - test_start).days,
                MIN_TEST_DAYS,
            )
            break
        train_start = (
            start
            if window_months is None
            else max(start, train_end - pd.DateOffset(months=window_months))
        )
        folds.append(Fold(train_start, train_end, test_start, test_end))
        test_start = test_end
    if not folds:
        raise InsufficientHistoryError(
            f"표본이 부족합니다: {start.date()} ~ {end.date()} 에서 "
            f"train {min_train_years}년 + test {test_months}개월 분할 불가 — "
            "최소 학습 기간(`--min-train-years`)을 줄이거나 데이터를 더 적재하세요"
        )
    return folds


@dataclass
class WalkForwardResult:
    """walk-forward 실행 결과.

    Attributes:
        oos_returns: 모든 폴드의 검증 구간 일별 수익률을 이어붙인 것 — 공식 성과.
        folds: 폴드 목록.
        params_per_fold: 폴드별 최적 파라미터 (탐색의 best_params).
        searches: 폴드별 탐색 결과 (전 시도 로그 — DSR 정산용).
        objective_is_sharpe: 목적함수가 연율화 Sharpe 인가 — DSR 의 sr_var 단위
            변환 여부를 가른다.
        test_params_per_fold: 폴드별로 검증 구간을 실제로 돈 파라미터 집합
            (`ensemble_k` 개, 목적값 내림차순). 비어 있으면 params_per_fold 와 같다고 본다.
    """

    oos_returns: pd.Series  # 이어붙인 OOS 수익률 — 공식 성과
    folds: list[Fold]
    params_per_fold: list[Params]
    searches: list[SearchResult] = field(repr=False, default_factory=list)
    #: 목적함수가 연율화 Sharpe 인가 — DSR 의 sr_var 단위 변환 여부를 가른다
    objective_is_sharpe: bool = True
    #: 폴드별로 test 를 실제로 돈 파라미터 집합 — ensemble_k > 1 이면 best 하나가 아니다
    test_params_per_fold: list[list[Params]] = field(default_factory=list)

    @property
    def n_trials_total(self) -> int:
        """전 폴드 시도 횟수 합계 — DSR 의 n_trials.

        Returns:
            searches 의 n_trials 합.
        """
        return sum(s.n_trials for s in self.searches)

    def deflated_sharpe(self, ann: int = TRADING_DAYS_PER_YEAR) -> float:
        """전 시도 횟수를 반영한 DSR.

        시도 간 SR 분산은 폴드별 탐색 로그에서 직접 추정한다 —
        보수적 기본값보다 실측이 낫다.

        ⚠️ **단위**: `deflated_sharpe_ratio` 는 sr_var 를 기간(일별) 단위로
        요구한다. 목적함수 `annualized_sharpe` 는 연율화 값을 내므로 분산이
        ann 배 부풀려져 있다. 그대로 넘기면 SR₀ 가 √ann ≈ 15.9배 커져
        DSR 이 실제와 무관하게 0 으로 짜부라진다 (2026-08-12 실측: 같은
        수익률에서 0.000 vs 0.910). 목적함수가 Sharpe 가 아니면(예: Calmar)
        분산의 의미가 달라지므로 아예 추정하지 않고 보수적 기본값에 맡긴다.

        **초과수익 기준**: SR 은 `constants.RISK_FREE_RATE / ann` 을 뺀 수익률로 잰다.
        `sharpe()`·목적함수 `annualized_sharpe` 와 같은 규약이고, sr_var 도
        초과수익 Sharpe 인 목적함수 값에서 추정하므로 한 식 안의 두 항이 같은
        규약이 된다. 원시 수익률로 재면 일별 SR 이 rf/σ 만큼 부풀어 DSR 이
        낙관 쪽으로 기운다 (CLAUDE.md §1-b).

        **분산이 0 이면 경고한다 (WF-10).** 유한 목적값이 전부 같으면 sr_var = 0 →
        SR₀ = 0 이라 시도 수가 아무리 많아도 디플레이션이 사라진다. 유한 목적값이
        2개 미만이면 분산을 추정하지 못해 기본값(귀무 하 최소값, 보수적이지 않다)을
        쓴다 — 이것도 경고로 남긴다.

        Args:
            ann: 연율화 계수 (연간 관측 수).

        Returns:
            Deflated Sharpe Ratio (확률, 0~1).
        """
        rf_per_period = RISK_FREE_RATE / ann
        if not self.objective_is_sharpe:
            return deflated_sharpe_ratio(
                self.oos_returns,
                max(self.n_trials_total, 1),
                risk_free_rate_per_period=rf_per_period,
            )
        objectives = np.concatenate(
            [s.objectives()[np.isfinite(s.objectives())] for s in self.searches]
        )
        sr_var = float(np.var(objectives)) / ann if len(objectives) > 1 else None
        if sr_var is None:
            logger.warning(
                "DSR: 유한 목적값이 %d개라 시도 간 SR 분산을 추정하지 못해 기본값을 쓴다 "
                "— 디플레이션이 가장 약한 쪽이다",
                len(objectives),
            )
        elif sr_var == 0.0:
            logger.warning(
                "DSR: 유한 목적값 %d개가 전부 같아 시도 간 SR 분산이 0 이다 — SR₀ = 0 이라 "
                "시도 수 %d 의 디플레이션이 사라진다",
                len(objectives),
                self.n_trials_total,
            )
        return deflated_sharpe_ratio(
            self.oos_returns,
            max(self.n_trials_total, 1),
            sr_var,
            risk_free_rate_per_period=rf_per_period,
        )

    def sharpe(
        self, ann: int = TRADING_DAYS_PER_YEAR, risk_free_rate: float = RISK_FREE_RATE
    ) -> float:
        """OOS Sharpe — 초과수익 기준 (`constants.RISK_FREE_RATE`).

        Args:
            ann: 연율화 계수 (연간 관측 수).
            risk_free_rate: 연 무위험 이자율 (소수).

        Returns:
            연율화 Sharpe. 수익률 표준편차가 0 이하면 NaN.
        """
        r = self.oos_returns.dropna()
        sd = r.std(ddof=1)
        if sd <= 0:
            return np.nan
        excess = r - risk_free_rate / ann
        return float(excess.mean() / sd * np.sqrt(ann))

    def param_stability(self) -> pd.DataFrame:
        """폴드별로 검증 구간을 실제로 돈 파라미터.

        폴드마다 최적값이 널뛰면 그 파라미터는
        신호가 아니라 노이즈를 피팅하고 있다는 강한 경고다.

        `ensemble_k > 1` 이면 폴드마다 상위 k개가 test 를 돌았으므로 그 집합 전체를
        보인다 — best 하나만 보이면 관문 ③ 이 OOS 를 만든 파라미터가 아닌 것을
        판정한다 (WF-12).

        Returns:
            ensemble_k = 1 이면 (폴드 번호 × 파라미터명) 표. 폴드에 2개 이상이 있으면
            (폴드, 순위) MultiIndex 의 (구성원 × 파라미터명) 표.
        """
        members = self.test_params_per_fold or [[p] for p in self.params_per_fold]
        if all(len(m) == 1 for m in members):
            return pd.DataFrame([m[0] for m in members], index=range(len(members)))
        index = pd.MultiIndex.from_tuples(
            [(k, rank) for k, m in enumerate(members) for rank in range(len(m))],
            names=["fold", "rank"],
        )
        return pd.DataFrame([p for m in members for p in m], index=index)


def annualized_sharpe(
    returns: pd.Series,
    ann: int = TRADING_DAYS_PER_YEAR,
    risk_free_rate: float = RISK_FREE_RATE,
) -> float:
    """기본 목적함수 — 초과수익 기준 Sharpe. 관측 60일 미만이면 -inf (탐색에서 자연 도태).

    무위험이자율을 빼지 않으면 채택 관문(OOS Sharpe > 0.5)이 rf/변동성 만큼
    느슨해지고, 기존 VAA 쪽 지표와도 숫자를 비교할 수 없다.

    Args:
        returns: 일별 수익률. NaN 은 뺀다.
        ann: 연율화 계수 (연간 관측 수).
        risk_free_rate: 연 무위험 이자율 (소수).

    Returns:
        연율화 초과수익 Sharpe. 관측 60일 미만이거나 표준편차가 0 이면 -inf.
    """
    r = returns.dropna()
    sd = r.std(ddof=1)
    if len(r) < MIN_OBJECTIVE_OBS or sd == 0:
        return -np.inf
    excess = r - risk_free_rate / ann
    return float(excess.mean() / sd * np.sqrt(ann))


#: 낙폭이 사실상 0 일 때 Calmar 가 발산하는 것을 막는 하한 (1bp).
_MIN_DRAWDOWN = 1e-4


def annualized_calmar(returns: pd.Series, ann: int = TRADING_DAYS_PER_YEAR) -> float:
    """Calmar = CAGR / |최대낙폭|. 관측 60일 미만이면 -inf.

    Sharpe 는 변동성으로 나누므로 위아래 흔들림을 같게 벌하지만, Calmar 는
    **낙폭**으로 나눈다. 같은 변동성이라도 한 번에 깊게 빠지는 전략을 더
    강하게 벌하므로, '실제로 들고 버틸 수 있는가'에 가까운 목적함수다.

    낙폭이 0 에 가까우면 값이 발산한다 — 탐색기가 그 점을 붙잡으면 표본이
    짧아 낙폭이 안 나온 구간을 최적해로 고르게 되므로 하한을 둔다. 이 1bp 하한은
    탐색 목적함수에만 있다 — 보고 지표의 Calmar 는 MDD = 0 이면 NaN 이다.

    규약은 `05-math-spec.md` §5 "지표 규약" 이다 (WF-11):

    - MDD 는 원금 시점 E₀ = 1 을 곡선 맨 앞에 붙여 잰다. 예전에는 첫 수익부터 재서
      첫날 손실이 자기 자신의 고점이 되어 낙폭에서 빠졌다.
    - 자산이 0 이하가 되면 전손이다 — CAGR = −1, MDD = −1 → Calmar = −1. 예전에는
      음수 자산의 분수 거듭제곱이 복소수가 되어 `float()` 에서 TypeError 가 났다.

    Args:
        returns: 일별 수익률. NaN 은 뺀다.
        ann: 연율화 계수 (연간 관측 수).

    Returns:
        CAGR / max(|MDD|, 1bp). 관측 60일 미만이면 -inf, 전손이면 -1.
    """
    r = returns.dropna()
    if len(r) < MIN_OBJECTIVE_OBS:
        return -np.inf
    equity = (1.0 + r).cumprod()
    if bool((equity <= 0.0).any()):
        return -1.0  # 전손: CAGR −1 / |MDD| 1
    cagr = float(equity.iloc[-1]) ** (ann / len(r)) - 1.0
    peak = np.maximum(equity.cummax().to_numpy(), 1.0)  # 원금 E₀ = 1 이 첫 고점
    drawdown = min(float((equity.to_numpy() / peak - 1.0).min()), 0.0)
    return float(cagr / max(abs(drawdown), _MIN_DRAWDOWN))


#: CLI `--objective` 가 고르는 목적함수들
OBJECTIVES: dict[str, Callable[[pd.Series], float]] = {
    "sharpe": annualized_sharpe,
    "calmar": annualized_calmar,
}


def top_k_params(result: SearchResult, k: int = 1) -> list[Params]:
    """탐색 결과에서 상위 k개 파라미터.

    폴드마다 '최적값 하나'를 쓰면 그 선택 오차를 검증 구간 전체가 떠안는다.
    실측에서 `n_stocks` 가 폴드에 따라 15↔47 로 널뛰었는데, 목적함수가 거의
    같은 조합 중 하나를 고르는 것은 동전던지기다 — 여러 번 던져 평균 내는
    편이 낫다.

    -inf 는 탐색에서 도태된 조합(관측 부족 등)이므로 제외한다. 같은 파라미터가
    여러 번 시도됐으면(베이지안 재제안) 한 번만 센다 — 같은 조합이 앙상블에 두 번
    들어가면 평균이 그 조합 쪽으로 기운다 (B-11).

    Args:
        result: 폴드 하나의 탐색 결과.
        k: 고를 개수 (1 이상).

    Returns:
        목적값 내림차순 상위 k개(서로 다른) 파라미터.

    Raises:
        ValueError: k 가 1 미만일 때.
        RuntimeError: 유한한 시도가 하나도 없을 때. 예전에는 `[best_params]` 를 돌려줘
            임의 파라미터로 검증 구간이 돌았다 (A 1-6 잔여 · WF-2). `search()` 가 먼저
            막지만, 직접 만든 SearchResult 도 같은 규칙을 따른다.
    """
    if k < 1:
        raise ValueError(f"ensemble_k 는 1 이상이어야 합니다: {k}")
    finite = [t for t in result.trials if np.isfinite(t.objective)]
    if not finite:
        raise RuntimeError(
            f"유한한 목적값을 낸 시도가 없습니다 ({len(result.trials)}개) — "
            "임의 파라미터로 검증 구간을 돌리지 않는다"
        )
    ranked = sorted(finite, key=lambda t: t.objective, reverse=True)
    picked: list[Params] = []
    seen: set[ParamsKey] = set()
    for t in ranked:
        key = params_key(t.params)
        if key in seen:
            continue
        seen.add(key)
        picked.append(t.params)
        if len(picked) == k:
            break
    return picked


def run_walk_forward(
    evaluate: Evaluator,
    space: ParamSpace,
    calendar: pd.DatetimeIndex,
    *,
    objective: Callable[[pd.Series], float] = annualized_sharpe,
    method: str = "bayesian",
    n_trials_per_fold: int = 24,
    min_train_years: float = 5.0,
    test_months: int = 12,
    embargo_days: int = TRADING_DAYS_PER_MONTH,
    train_window_years: float | None = None,
    ensemble_k: int = 1,
    seed: int = 0,
    pass_train_end: bool | None = None,
) -> WalkForwardResult:
    """Walk-forward PO 실행.

    폴드마다 train 구간에서 탐색하고, 상위 ensemble_k 개 파라미터의 test 구간
    수익률 평균을 이어붙인다. 폴드 경계가 겹치는 날은 앞 폴드 값을 남긴다.

    Args:
        evaluate: (params, start, end) → 그 구간 일별 수익률.
            내부에서 백테스트를 돌리는 클로저 — 데이터 바인딩은 호출 측 책임.
            pass_train_end 가 참이면 `train_end=` 키워드로 폴드의 학습 종료일도 넘긴다.
        space: 파라미터 공간 정의.
        calendar: 전체 거래일 인덱스 (폴드 분할 기준).
        objective: train 수익률 → 스칼라 (클수록 좋음)
        method: 탐색 방법 — "grid" | "random" | "bayesian".
        n_trials_per_fold: 폴드당 탐색 시도 수 (random·bayesian). grid 는 격자 크기가
            시도 수를 정하므로, 이 값과 다르면 한 번 경고하고 격자를 그대로 쓴다 (SR-4).
        min_train_years: 첫 검증 전 최소 학습 기간 (년, 월 단위로 나눠떨어져야 한다).
        test_months: 검증 구간 길이 (개월).
        embargo_days: 학습 종료와 검증 시작 사이 간격 (달력일).
        train_window_years: None 이면 확장 윈도, 숫자면 롤링 윈도 길이 (년, 월 단위로
            나눠떨어져야 한다).
        ensemble_k: 검증 구간에서 평균 낼 상위 파라미터 수. 1 이면 최적값 하나.
        seed: 탐색 시드. 폴드 k 는 seed + k 를 쓴다.
        pass_train_end: 평가기에 `train_end=` 를 넘길지. None 이면 시그니처로 추론한다
            — `train_end` 매개변수나 `**kwargs` 가 있으면 넘긴다. 예전에는 이름만 봐서
            `**kwargs` 평가기가 train_end 를 못 받고 선택 기준일이 test 시작으로
            조용히 바뀌었다 (WF-9). 추론할 수 없는 호출 객체면 명시해야 한다.

    Returns:
        WalkForwardResult. `.oos_returns` 가 공식 성과,
        `.deflated_sharpe()` 가 공식 유의성이다.

    Raises:
        ValueError: 폴드를 만들 수 없거나(`walk_forward_folds`), 탐색 입력이 잘못됐을 때.
        TypeError: pass_train_end 가 None 인데 평가기의 시그니처를 읽을 수 없을 때.
        RuntimeError: 어느 폴드에서 유한한 목적값을 낸 시도가 하나도 없을 때 — 그 폴드를
            임의 파라미터로 검증하지 않고 멈춘다 (A 1-6 잔여 · WF-2).
    """
    if ensemble_k < 1:
        # 첫 폴드 탐색(수십 분)을 다 돌린 뒤에 터지지 않게 입력에서 막는다
        raise ValueError(f"ensemble_k 는 1 이상이어야 합니다: {ensemble_k}")
    folds = walk_forward_folds(
        calendar,
        min_train_years=min_train_years,
        test_months=test_months,
        embargo_days=embargo_days,
        train_window_years=train_window_years,
    )

    wants_fold = _accepts_train_end(evaluate) if pass_train_end is None else pass_train_end
    logger.info("평가기에 train_end 를 %s", "넘긴다" if wants_fold else "넘기지 않는다")

    # grid 는 격자 크기가 시도 수다. 폴드마다 같은 경고를 찍지 않도록 여기서 한 번만.
    trials_arg: int | None = n_trials_per_fold
    if method == "grid":
        grid_size = len(grid_params(space))
        if grid_size != n_trials_per_fold:
            logger.warning(
                "grid 탐색은 n_trials_per_fold=%d 를 쓰지 않는다 — 폴드당 실제 시도 수는 "
                "격자 크기 %d 다",
                n_trials_per_fold,
                grid_size,
            )
        trials_arg = None

    def call(
        params: Params,
        start: pd.Timestamp,
        stop: pd.Timestamp,
        train_end: pd.Timestamp,
    ) -> pd.Series:
        """폴드 문맥이 필요한 평가기에만 train_end 를 넘긴다.

        Args:
            params: 평가할 파라미터.
            start: 평가 구간 시작.
            stop: 평가 구간 끝.
            train_end: 현재 폴드의 학습 종료일.

        Returns:
            evaluate 가 돌려준 구간 일별 수익률.
        """
        return (
            evaluate(params, start, stop, train_end=train_end)
            if wants_fold
            else evaluate(params, start, stop)
        )

    oos_parts: list[pd.Series] = []
    chosen: list[Params] = []
    tested: list[list[Params]] = []
    searches: list[SearchResult] = []

    for k, fold in enumerate(folds):
        try:
            result = search(
                # fold 는 같은 반복 안에서 search() 가 즉시 소비한다 (지연 평가 없음)
                lambda p: objective(
                    call(p, fold.train_start, fold.train_end, fold.train_end)  # noqa: B023
                ),
                space,
                method=method,
                n_trials=trials_arg,
                seed=seed + k,  # 폴드마다 다른 시드 — 같은 초기점 반복 방지
            )
        except RuntimeError as exc:
            # 어느 폴드인지 없이 '유한 시도 없음' 만 남으면 원인(짧은 train 등)을 못 찾는다
            raise RuntimeError(
                f"폴드 {k + 1}/{len(folds)} (train {fold.train_start.date()}~"
                f"{fold.train_end.date()}) 탐색 실패: {exc}"
            ) from exc
        searches.append(result)
        chosen.append(result.best_params)
        # 상위 k개 파라미터의 검증 수익률을 평균 — k=1 이면 기존 동작 그대로다.
        picked = top_k_params(result, ensemble_k)
        tested.append(picked)
        members = [call(p, fold.test_start, fold.test_end, fold.train_end) for p in picked]
        oos_parts.append(
            members[0] if len(members) == 1 else pd.concat(members, axis=1).mean(axis=1)
        )
        # 폴드 단위 진행 로그 — 풀 히스토리에서는 한 번 돌리는 데 시간 단위가
        # 걸린다. 진행률이 없으면 멈춘 것인지 도는 중인지 구분할 수 없다.
        #
        # RSS 를 같이 찍는 이유: 풀 히스토리 walk-forward 가 폴드 13에서
        # OOM 으로 두 번 죽었는데, 로그에 진행률만 있어서 **메모리가 폴드마다
        # 자라는 것인지 그냥 높은 것인지 구분할 수 없었다.** 사후에 커널
        # 로그로 알 수 있는 것은 "죽었다" 뿐이다. 기울기는 여기서만 보인다.
        logger.info(
            "폴드 %d/%d 완료 — test %s~%s, 최적 %s, RSS %.1fGB",
            k + 1,
            len(folds),
            fold.test_start.date(),
            fold.test_end.date(),
            result.best_params,
            _rss_gb(),
        )

    oos = pd.concat(oos_parts).sort_index()
    oos = oos[~oos.index.duplicated(keep="first")]
    return WalkForwardResult(
        oos_returns=oos,
        folds=folds,
        params_per_fold=chosen,
        searches=searches,
        objective_is_sharpe=objective is annualized_sharpe,
        test_params_per_fold=tested,
    )


def _accepts_train_end(evaluate: Evaluator) -> bool:
    """평가기가 `train_end=` 키워드를 받는지 시그니처로 추론한다 (WF-9).

    `train_end` 라는 이름의 매개변수(위치·키워드 겸용 또는 키워드 전용)나
    `**kwargs` 가 있으면 받는다고 본다. `functools.partial` 은 `inspect.signature`
    가 남은 매개변수를 보여 주므로 같은 규칙이 통한다.

    Args:
        evaluate: 평가기.

    Returns:
        train_end 를 넘겨도 되면 True.

    Raises:
        TypeError: 시그니처를 읽을 수 없을 때 — `pass_train_end` 를 명시해야 한다.
    """
    try:
        params = inspect.signature(evaluate).parameters
    except (TypeError, ValueError) as exc:
        raise TypeError(
            "평가기의 시그니처를 읽을 수 없습니다 — run_walk_forward(pass_train_end=...) 로 "
            f"train_end 전달 여부를 명시하십시오: {exc}"
        ) from exc
    named = params.get("train_end")
    if named is not None and named.kind in (
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
        inspect.Parameter.KEYWORD_ONLY,
    ):
        return True
    return any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
