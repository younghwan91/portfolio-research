"""
마켓 타이밍 오버레이 — 모멘텀 / 재진입 히스테리시스 / 매크로

퀀트 관점:
- 200일 이평 타이밍의 가치는 수익률 향상이 아니라 **좌측 꼬리 절단**이다
  (Faber 2007). 기대수익은 비슷하거나 낮아지고 MDD 가 줄어든다.
- 이평선 근처에서 매일 사고파는 휩쏘(whipsaw)가 이 전략의 실질 비용이다.
  재진입 히스테리시스(연속 k 일 상회 시에만 복귀)가 그 방어책.
- 상태 의존 로직이라 벡터화하지 않고 명시적 상태기계로 쓴다 — numpy 배열 위의
  순수 파이썬 루프라 날짜별 `.loc` 인덱싱 비용이 없다.

결합 규칙(D-3): 여러 오버레이는 `combine_exposures` 하나로 곱한다. 운용 경로
(`pipeline.FactorPipeline.exposure`)도 이 함수를 불러야 한다 — 규칙이 두 곳에 있으면
테스트가 복제본만 검증하게 된다.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from opt_portfolio.constants import TRADING_DAYS_PER_YEAR

logger = logging.getLogger(__name__)


def momentum_exposure(
    benchmark_close: pd.Series,
    ma_days: int = 200,
    reentry_days: int = 0,
) -> pd.Series:
    """지수 vs 이동평균 기반 익스포저 (0.0 = 전량 현금, 1.0 = 전량 투자).

    신호는 t 종가로 판정하고 **t+1 종가에 체결, t+2 수익부터 적용해야 한다** — 시프트는
    엔진이 담당하므로 여기서는 판정일 기준 그대로 반환한다.

    결측 규칙(리뷰 TM-2): 이평과 상태기계는 **관측된 가격만으로** 계산한다. 가격이 빈
    날은 직전 판정을 그대로 잇고, 첫 관측 전은 워밍업(1.0)이다. 옛 구현은 중간 NaN
    하나가 `rolling(min_periods=ma_days)` 창을 ma_days 행 동안 NaN 으로 만들어 그 기간
    노출을 1.0 으로 강제했다(히스테리시스 경로는 내부 상태 '이탈'과 출력 1.0 이 어긋났다).
    중간 결측이 있으면 경고를 남긴다. 종가가 이평과 같으면 '상회'가 아니다(0).

    Args:
        benchmark_close: 벤치마크 (S&P500 등) 종가.
        ma_days: 이동평균 기간 (관측 수).
        reentry_days: 청산 후 재진입에 필요한 연속 상회 일수.
            0 이면 히스테리시스 없이 즉시 재진입 (순수 Faber 규칙).

    Returns:
        benchmark_close 와 같은 인덱스의 익스포저 시리즈 (0.0 또는 1.0).
        이평이 아직 없는 워밍업 구간은 1.0.
    """
    observed = benchmark_close.dropna()
    if len(observed) < len(benchmark_close) and len(observed) > 0:
        first, last = observed.index[0], observed.index[-1]
        inner = benchmark_close.loc[first:last]
        n_gaps = int(inner.isna().sum())
        if n_gaps:
            logger.warning(
                "momentum_exposure: 벤치마크 종가 중간 결측 %d일 — 그날은 직전 판정을 잇는다.",
                n_gaps,
            )

    ma = observed.rolling(ma_days, min_periods=ma_days).mean()
    above = (observed > ma).to_numpy(dtype=bool)
    has_ma = ma.notna().to_numpy(dtype=bool)

    if reentry_days <= 0:
        values = np.where(has_ma, above.astype(float), 1.0)
    else:
        # 리뷰 TM-7: 날짜별 .loc 읽기·쓰기 대신 배열 위에서 돈다
        values = np.ones(len(observed), dtype=float)
        invested = True
        streak = 0
        for k in range(len(observed)):
            if not has_ma[k]:
                continue  # 워밍업 구간은 투자 상태로 시작
            if invested:
                if not above[k]:
                    invested, streak = False, 0
            else:
                streak = streak + 1 if above[k] else 0
                if streak >= reentry_days:
                    invested = True
            values[k] = 1.0 if invested else 0.0

    exposure = pd.Series(values, index=observed.index, dtype=float)
    return exposure.reindex(benchmark_close.index).ffill().fillna(1.0)


def macro_exposure(
    signals: dict[str, pd.Series],
    reduction: float = 0.5,
) -> pd.Series:
    """매크로 리스크오프 신호의 합성 익스포저.

    데이터 어댑터가 붙기 전에도 인터페이스를 고정해 두는 목적 —
    신호 시리즈는 반드시 **발표일 기준**으로 정렬되어 있어야 한다
    (실업률 통계는 익월 발표: 발표 전 값을 쓰면 look-ahead).

    결측 신호는 **위험 신호로 본다**(리뷰 TM-4). 신호를 모르는 날을 '위험 없음'으로 채우면
    노출이 낙관 쪽으로 기운다(CLAUDE.md §1-b). 결측 칸 수는 경고로 남긴다.

    Args:
        signals: {신호명: 불리언 시리즈 (True = 위험 신호)}.
            예: 장단기금리차 역전, 실업률 12개월 이평 상회.
        reduction: 위험 신호 1개당 익스포저 축소 배율, [0, 1].
            신호 k개 발동 시 exposure = reduction^k.

    Returns:
        신호들의 합집합 인덱스 위 익스포저 시리즈.

    Raises:
        ValueError: signals 가 비어 있거나 reduction 이 [0, 1] 밖일 때 (1 초과면
            위험 신호가 노출을 키운다).
    """
    if not signals:
        raise ValueError("매크로 신호가 없습니다")
    if not 0.0 <= reduction <= 1.0:
        raise ValueError(f"reduction 은 [0, 1] 이어야 한다 (받은 값 {reduction})")
    aligned = pd.concat(signals.values(), axis=1)
    missing = aligned.isna()
    n_missing = int(missing.to_numpy().sum())
    if n_missing:
        logger.warning(
            "macro_exposure: 결측 신호 %d칸을 위험 신호로 본다 (발표 전·정렬 어긋남).",
            n_missing,
        )
    active = aligned.astype("boolean").fillna(True).astype(bool)
    n_active = active.sum(axis=1)
    return pd.Series(reduction, index=aligned.index) ** n_active


def combine_exposures(*exposures: pd.Series) -> pd.Series:
    """복수 오버레이의 단일 결합 규칙 — 곱. 가장 보수적인 신호가 지배한다.

    규칙(D-3 에서 확정, 운용 경로 `pipeline.FactorPipeline.exposure` 가 이 함수를 쓴다):

    - 인덱스는 합집합(outer)으로 맞추고, 한쪽에 없는 날짜와 NaN 은 1.0(중립)이다.
      같은 벤치마크에서 만든 오버레이끼리는 인덱스가 같아 left 조인과 결과가 같다.
    - **클립하지 않는다.** 변동성 타게팅은 `vol_max_exposure > 1` 로 레버리지를 의도할 수
      있다 — 옛 구현의 [0, 1] 클립은 그 상한을 조용히 1 로 잘랐다(운용 경로는 클립이
      없어 둘이 갈렸다).
    - 음수·무한 노출은 정의되지 않으므로 거부한다.

    Args:
        *exposures: 익스포저 시리즈들. 최소 1개.

    Returns:
        곱한 익스포저 시리즈 (합집합 인덱스).

    Raises:
        ValueError: 익스포저가 하나도 없거나, 음수·무한 값이 있을 때.
    """
    if not exposures:
        raise ValueError("결합할 익스포저가 없습니다")
    for e in exposures:
        values = e.to_numpy(dtype=float)
        bad = ~np.isnan(values) & ~(np.isfinite(values) & (values >= 0.0))
        if bool(bad.any()):
            raise ValueError(f"익스포저는 0 이상의 유한한 수여야 한다 — {int(bad.sum())}칸 위반")
    combined = exposures[0].fillna(1.0)
    for e in exposures[1:]:
        combined, other = combined.align(e, join="outer")
        combined = combined.fillna(1.0) * other.fillna(1.0)
    return combined.astype(float)


def volatility_target_exposure(
    returns: pd.Series,
    target_vol: float = 0.15,
    *,
    window: int = 63,
    max_exposure: float = 1.0,
    min_exposure: float = 0.0,
    ann: int = TRADING_DAYS_PER_YEAR,
) -> pd.Series:
    """변동성 타게팅 익스포저 — 이진 타이밍의 연속판.

        exposure_t = clip(target_vol / realized_vol_t, min, max)

    실현변동성이 목표보다 높으면 줄이고 낮으면 늘린다. Moreira & Muir(2017)의
    변동성 관리 포트폴리오와 같은 형태다. 이진 오버레이가 못 하는 두 가지를
    한다 — 변동성이 서서히 오를 때 점진적으로 줄이고, 조용한 구간에서
    노출을 회복한다.

    관측이 모자란 초기 구간과 실현변동성 0 인 날은 **1.0(중립)을 [min, max] 로 클립한
    값**이다 — 0 을 주면 그 기간이 통째로 사라진다. 옛 구현은 클립 뒤에 1.0 을 채워
    `max_exposure < 1` 설계에서 워밍업이 상한을 넘었다(리뷰 TM-3). 신호는 판정일
    기준이며 시프트는 엔진이 담당한다.

    Args:
        returns: 벤치마크 또는 전략의 일별 수익률.
        target_vol: 목표 연율화 변동성 (소수, 0.15 = 15%). 0 보다 커야 한다.
        window: 실현변동성 측정 창 (거래일). 2 이상.
        max_exposure: 상한. 기본 1.0 = 레버리지 없음. 변동성이 0 에 가까우면
            비율이 발산하므로 상한이 없으면 위험하다.
        min_exposure: 하한 (0 이상, max_exposure 이하). 0 이면 완전 청산을 허용한다.
            이진 타이밍이 2009년 반등 초입을 놓친 것이 완전 청산의 대가였다.
        ann: 연율화 계수 (연간 거래일 수).

    Returns:
        returns 와 같은 인덱스의 익스포저 시리즈 [min_exposure, max_exposure].

    Raises:
        ValueError: target_vol ≤ 0, window < 2, min_exposure < 0, min_exposure >
            max_exposure 일 때 — 오타가 '타이밍 없음'처럼 조용히 돌지 않게 한다.
    """
    if not target_vol > 0.0:
        raise ValueError(f"target_vol 은 0 보다 커야 한다 (받은 값 {target_vol})")
    if window < 2:
        raise ValueError(f"window 는 2 이상이어야 한다 (받은 값 {window})")
    if not 0.0 <= min_exposure <= max_exposure:
        raise ValueError(
            f"0 ≤ min_exposure ≤ max_exposure 이어야 한다 (min={min_exposure}, max={max_exposure})"
        )
    realized = returns.rolling(window, min_periods=window).std(ddof=1) * (ann**0.5)
    raw = target_vol / realized.where(realized > 0)
    return raw.fillna(1.0).clip(min_exposure, max_exposure)
