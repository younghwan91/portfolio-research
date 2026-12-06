"""
분위수 분석 — 스프레드, 단조성, 팩터 회전율

퀀트 관점:
- IC 는 선형 예측력만 본다. 분위수 분석은 "팩터가 상위에서만 작동하는가,
  하위에서만 작동하는가"를 드러낸다 — 롱온리 전략이면 상위 분위의
  초과수익이 전부이고, 하위 분위의 저성과는 실현할 수 없는 신호다.
- 단조성(monotonicity)이 깨진 팩터는 분위 경계 파라미터에 과적합하기 쉽다.
- 회전율은 팩터의 '실현 비용'이다. IC 가 같아도 회전율이 3배면
  비용 차감 후 알파는 전혀 다르다.
- 보유 중 상장폐지된 종목은 `ic.forward_returns` 가 마지막 관측가로 청산한 수익을
  준다(QT-1 = IC-2). 그 전에는 분위에서 통째로 빠져 하위(부실) 분위가 낙관 쪽이었다.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from opt_portfolio.factor.research.ic import MIN_CROSS_SECTION

#: 이보다 촘촘한 그리드(중앙 간격, 영업일)는 겹침 보정 없이 스프레드 t 를 낼 수 없다.
#: 월말 그리드의 간격은 19~23 영업일이다.
MIN_NON_OVERLAP_GAP_BDAYS = 15


def _median_gap_bdays(dates: pd.DatetimeIndex) -> float:
    """그리드 날짜 사이 간격의 중앙값(영업일).

    Args:
        dates: 정렬된 날짜 그리드.

    Returns:
        인접 날짜 간 영업일 수의 중앙값. 날짜가 2개 미만이면 NaN.
    """
    if len(dates) < 2:
        return float("nan")
    days = dates.to_numpy().astype("datetime64[D]")
    return float(np.median(np.busday_count(days[:-1], days[1:])))


def assign_quantiles(scores: pd.DataFrame, n_quantiles: int = 10) -> pd.DataFrame:
    """날짜별 횡단면 분위수 배정 (1 = 최하위, n = 최상위).

    랭크 백분위를 등간격으로 자른다 — pd.qcut 의 중복 경계 문제를 피하고
    모든 날짜에서 분위 정의가 동일하게 유지된다.

    Args:
        scores: (date × ticker) 팩터 스코어 패널.
        n_quantiles: 분위 수. 기본 10(십분위).

    Returns:
        scores 와 같은 모양의 분위 번호(1..n, float). 스코어가 NaN 인 칸은 NaN.
    """
    pct = scores.rank(axis=1, pct=True)
    q = np.ceil(pct * n_quantiles)
    return q.where(scores.notna())


def quantile_returns(
    scores: pd.DataFrame,
    fwd: pd.DataFrame,
    n_quantiles: int = 10,
) -> pd.DataFrame:
    """분위별 동일가중 평균 순방향 수익률 — (날짜 × 분위) 프레임.

    순방향 수익률이 관측된 종목만으로 분위를 매긴다.

    Args:
        scores: (date × ticker) 팩터 스코어 패널.
        fwd: (date × ticker) 순방향 수익률 패널. scores 와 inner join 으로 맞춘다.
        n_quantiles: 분위 수.

    Returns:
        (date × 분위 1..n) 평균 수익률. 그 분위 종목 수가
        `MIN_CROSS_SECTION // n_quantiles` 미만인 날짜는 NaN.
    """
    scores, fwd = scores.align(fwd, join="inner")
    q = assign_quantiles(scores.where(fwd.notna()), n_quantiles)

    out = {}
    for k in range(1, n_quantiles + 1):
        mask = q.eq(k)
        row_count = mask.sum(axis=1)
        out[k] = fwd.where(mask).mean(axis=1).where(row_count >= MIN_CROSS_SECTION // n_quantiles)
    return pd.DataFrame(out)


@dataclass(frozen=True)
class QuantileReport:
    """분위수 분석 종합.

    Attributes:
        mean_by_quantile: 분위별 시간평균 수익률(기간당).
        spread: 최상위 − 최하위 분위 평균 수익률(기간당).
        spread_t: 스프레드 시계열의 t-통계. 겹침 보정 유효 표본 n/overlap 기준.
        monotonicity: 분위 순서 vs 평균수익 Spearman 상관(−1..1).
        top_turnover: 최상위 분위 구성 회전율(기간당).
        n_periods: 스프레드를 낸 기간 수 n — 셀 문턱·정렬·결측으로 줄어든 뒤의 값(QT-4).
        overlap: t 에 쓴 겹침 배수(보유기간 ÷ 그리드 간격, 최소 1).
    """

    mean_by_quantile: pd.Series  # 분위별 시간평균 수익률
    spread: float  # 최상위 − 최하위 (기간당)
    spread_t: float  # 스프레드 t-통계 (겹침 보정)
    monotonicity: float  # 분위 순서 vs 평균수익 Spearman (−1..1)
    top_turnover: float  # 최상위 분위 구성 회전율 (기간당)
    n_periods: int  # 스프레드 관측 수
    overlap: float  # 겹침 배수


def analyze_quantiles(
    scores: pd.DataFrame,
    fwd: pd.DataFrame,
    n_quantiles: int = 10,
    *,
    horizon: int | None = None,
) -> QuantileReport:
    """분위별 수익·스프레드·단조성·최상위 회전율을 한 번에 계산한다.

    스프레드 t 는 인접 관측의 보유기간이 겹치면 부풀어 오른다(일별 그리드·21일 보유면
    약 √21 배 — `05-math-spec.md` §2 의 t ≥ 3 관문을 거짓 통과한다, QT-2). 그래서
    유효 표본을 n/overlap 으로 줄인다. overlap = horizon ÷ 그리드 중앙 간격(영업일),
    최소 1. `horizon` 을 안 넘기면 겹침이 없다고 보는데, 그리드가 월간보다 촘촘하면
    (중앙 간격 < `MIN_NON_OVERLAP_GAP_BDAYS`) 그 가정을 믿을 수 없어 거부한다.

    Args:
        scores: (date × ticker) 팩터 스코어 패널.
        fwd: (date × ticker) 순방향 수익률 패널.
        n_quantiles: 분위 수.
        horizon: `fwd` 의 보유기간(거래일). None 이면 겹침 없음(월간 이상 그리드 전용).

    Returns:
        `QuantileReport`. 스프레드 관측이 없으면 spread 는 NaN, 2개 미만이거나
        표준편차가 0 이면 spread_t 는 NaN.

    Raises:
        ValueError: `horizon` 없이 월간보다 촘촘한 그리드를 넣었을 때.
    """
    qret = quantile_returns(scores, fwd, n_quantiles)
    mean_by_q = qret.mean()

    gap = _median_gap_bdays(pd.DatetimeIndex(qret.index))
    if horizon is None:
        if gap < MIN_NON_OVERLAP_GAP_BDAYS:
            raise ValueError(
                f"그리드 중앙 간격 {gap:.0f}영업일 — 월간보다 촘촘한 그리드는 순방향 수익이 "
                "겹쳐 스프레드 t 가 부풀어 오릅니다. horizon(보유 거래일)을 넘기세요"
            )
        overlap = 1.0
    else:
        overlap = max(1.0, horizon / gap) if gap > 0 else 1.0

    spread_series = (qret[n_quantiles] - qret[1]).dropna()
    n = len(spread_series)
    spread = float(spread_series.mean()) if n else np.nan
    spread_t = (
        float(spread / spread_series.std(ddof=1) * np.sqrt(n / overlap))
        if n > 1 and spread_series.std(ddof=1) > 0
        else np.nan
    )

    ranks = pd.Series(range(1, n_quantiles + 1), index=mean_by_q.index, dtype=float)
    mono = float(ranks.corr(mean_by_q, method="spearman"))

    return QuantileReport(
        mean_by_quantile=mean_by_q,
        spread=spread,
        spread_t=spread_t,
        monotonicity=mono,
        top_turnover=top_quantile_turnover(scores, n_quantiles),
        n_periods=n,
        overlap=overlap,
    )


def top_quantile_turnover(
    scores: pd.DataFrame,
    n_quantiles: int = 10,
    freq: str = "ME",
) -> float:
    """최상위 분위 구성종목의 기간당 평균 교체율.

        turnover = 1 − |A_t ∩ A_{t−1}| / |A_{t−1}|

    `freq` 구간마다 마지막 날짜의 **행 전체**를 스냅샷으로 쓴다. 예전의
    `resample().last()` 는 열마다 마지막 비결측 값을 골라, 일별 입력에서 서로 다른
    날짜의 분위를 한 스냅샷에 섞었다(QT-3). 0.5 면 `freq` 마다 절반이 교체된다는 뜻 —
    비용 모델과 곱해 팩터의 실현 가능 알파를 추정하는 입력이 된다.

    Args:
        scores: (date × ticker) 팩터 스코어 패널.
        n_quantiles: 분위 수. 최상위 분위 = n_quantiles.
        freq: 스냅샷 리샘플 주기(pandas offset). 기본 "ME"(월말).

    Returns:
        스냅샷 간 평균 교체율(0..1). 비교할 스냅샷 쌍이 없으면 NaN.

    Raises:
        ValueError: 입력 그리드가 `freq` 보다 성겨 빈 구간이 있을 때 — 그대로 두면
            회전율 단위가 "`freq` 당"이 아니라 그리드 간격당이 된다.
    """
    q = assign_quantiles(scores, n_quantiles)
    snap_dates = pd.Series(q.index, index=q.index).resample(freq).last()
    empty = int(snap_dates.isna().sum())
    if empty:
        raise ValueError(
            f"입력 그리드가 freq={freq!r} 보다 성깁니다(빈 구간 {empty}개) — "
            "회전율 단위가 바뀝니다. 그리드에 맞는 freq 를 넘기세요"
        )
    snapshots = q.loc[pd.DatetimeIndex(snap_dates.to_numpy())]

    prev: set[str] | None = None
    rates = []
    for _, row in snapshots.iterrows():
        members = set(row.index[row.eq(n_quantiles)])
        if prev and members:
            rates.append(1.0 - len(members & prev) / len(prev))
        if members:
            prev = members
    return float(np.mean(rates)) if rates else np.nan
