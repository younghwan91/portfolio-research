"""
시장 레짐 분류 — "지금과 비슷했던 때 무엇이 통했나"를 묻기 위한 상태 정의.

퀀트 관점:
- 레짐을 HMM 같은 잠재변수 모형으로 추정할 수도 있지만, 여기서는 **관측
  가능한 두 축**으로 나눈다: 추세(벤치마크 12개월 수익 부호)와 변동성
  (실현변동성의 과거 대비 위치). 이유는 강건성이다 — 잠재 레짐은 추정
  오차와 라벨 스위칭이 있고, 그 오차가 팩터 선택 오차와 곱해진다.
  DeMiguel et al.(2009) 이후 '1/N 을 이기기'가 최적화의 기준선인 것과
  같은 논리로, 레짐도 단순한 쪽이 먼저다.
- **모든 판정은 그 시점까지의 데이터만 쓴다.** 변동성 임계값을 전체 표본의
  중앙값으로 잡으면 미래를 보는 것이므로, 확장 윈도 분위수를 쓴다.
- 레짐은 예측이 아니라 **조건부 학습의 조건**이다. "지금이 어떤 상태인가"만
  말하고 "다음에 무엇이 온다"는 말하지 않는다.
"""

from __future__ import annotations

from enum import Enum

import numpy as np
import pandas as pd

from opt_portfolio.constants import TRADING_DAYS_PER_YEAR

#: 추세 판정 기간 (거래일). 12개월 — 모멘텀 문헌의 표준.
TREND_DAYS = TRADING_DAYS_PER_YEAR

#: 변동성 측정 기간 (거래일). 3개월 — 레짐 전환에 반응하되 노이즈는 걸러낸다.
VOL_DAYS = 63

#: 변동성 '높음' 판정 분위수. 확장 윈도로 계산해 look-ahead 를 막는다.
VOL_QUANTILE = 0.6

#: 분위수 추정에 필요한 최소 관측 — 이보다 짧으면 레짐을 말하지 않는다.
MIN_HISTORY = 504

#: 레짐별 평균 IC 를 믿는 최소 **IC 관측 수**(NaN IC 제외). 월간 그리드에서 1년.
MIN_REGIME_IC_OBS = 12


class Regime(str, Enum):
    """추세 × 변동성 2×2. 값은 로그·설정에 그대로 쓰이는 문자열이다.

    Attributes:
        BULL_CALM: 12개월 수익 양(+), 변동성 낮음.
        BULL_TURBULENT: 12개월 수익 양(+), 변동성 높음.
        BEAR_CALM: 12개월 수익 0 이하, 변동성 낮음.
        BEAR_TURBULENT: 12개월 수익 0 이하, 변동성 높음.
        UNKNOWN: 히스토리 부족으로 판정하지 않음.
    """

    BULL_CALM = "bull_calm"
    BULL_TURBULENT = "bull_turbulent"
    BEAR_CALM = "bear_calm"
    BEAR_TURBULENT = "bear_turbulent"
    UNKNOWN = "unknown"  # 히스토리 부족


def classify(benchmark_close: pd.Series) -> pd.Series:
    """벤치마크 종가 → 일자별 레짐.

    Args:
        benchmark_close: 벤치마크(예: SPY) 종가. 결측 행은 버린다(앞값으로 채우지 않는다).

    Returns:
        결측을 뺀 인덱스의 `Regime` 값 시리즈. 히스토리가 부족한 앞 구간은 UNKNOWN.
    """
    close = benchmark_close.dropna().astype(float)
    if close.empty:
        return pd.Series(dtype=object)

    trend_up = close.pct_change(TREND_DAYS) > 0
    realized_vol = close.pct_change().rolling(VOL_DAYS).std() * np.sqrt(TRADING_DAYS_PER_YEAR)

    # 확장 윈도 분위수 — 그 시점까지의 분포만 본다 (look-ahead 차단)
    threshold = realized_vol.expanding(min_periods=MIN_HISTORY).quantile(VOL_QUANTILE)
    turbulent = realized_vol > threshold

    out = pd.Series(Regime.UNKNOWN.value, index=close.index, dtype=object)
    known = threshold.notna() & realized_vol.notna() & close.pct_change(TREND_DAYS).notna()
    out[known & trend_up & ~turbulent] = Regime.BULL_CALM.value
    out[known & trend_up & turbulent] = Regime.BULL_TURBULENT.value
    out[known & ~trend_up & ~turbulent] = Regime.BEAR_CALM.value
    out[known & ~trend_up & turbulent] = Regime.BEAR_TURBULENT.value
    return out


def factor_ic_by_regime(
    panels: dict[str, pd.DataFrame],
    forward_returns: pd.DataFrame,
    regimes: pd.Series,
) -> pd.DataFrame:
    """레짐별 팩터 Rank IC 평균 — **연구 전용**.

    "지금과 비슷했던 때 무엇이 통했나"의 답을 만드는 표다. 행=팩터, 열=레짐.

    ⚠️ 전체 표본을 한 번에 평균한 표라 look-ahead 다(RG-4). 2008년 칸에 2020년
    수익이 섞인다. 탐색·백테스트 가중에 쓰면 안 된다 — 운용 경로
    `pipeline.regime_scores` 는 신호일마다 그때까지 확정된 IC 만 쓴다.

    Args:
        panels: {팩터명: (date × ticker) 스코어 패널}.
        forward_returns: (date × ticker) 순방향 수익률. 이 인덱스가 날짜 그리드다.
        regimes: 일자별 레짐 값(`classify` 의 결과). 그리드에 앞값으로 맞춘다.

    Returns:
        (팩터 × 레짐) 평균 IC 표. 셀마다 유효(NaN 아닌) IC 관측이
        `MIN_REGIME_IC_OBS` 미만이면 NaN 이고, 모든 팩터에서 NaN 인 레짐 열은 빠진다.
        `unknown`(히스토리 부족) 은 레짐이 아니므로 열로 내지 않는다.
    """
    from opt_portfolio.factor.research.ic import rank_ic

    dates = forward_returns.index
    aligned = regimes.reindex(dates, method="ffill")
    labels = [r for r in aligned.dropna().unique() if str(r) != Regime.UNKNOWN.value]
    rows: dict[str, dict[str, float]] = {}
    for name, panel in panels.items():
        ic = rank_ic(panel.reindex(dates), forward_returns)
        row: dict[str, float] = {}
        for reg in labels:
            obs = ic[aligned == reg].dropna()
            # 날짜 수가 아니라 IC 관측 수로 센다 — 횡단면이 얇아 NaN 인 달은 근거가 아니다
            row[str(reg)] = float(obs.mean()) if len(obs) >= MIN_REGIME_IC_OBS else np.nan
        rows[name] = row
    return pd.DataFrame(rows).T.dropna(axis=1, how="all").sort_index()


def _check_floor(floor: float) -> None:
    """IC 문턱이 음수가 아닌지 확인한다(RG-2).

    Args:
        floor: 가중에 남길 IC 의 하한.

    Raises:
        ValueError: `floor` 가 음수일 때.
    """
    if floor < 0:
        raise ValueError(
            f"floor 는 0 이상이어야 합니다 (현재 {floor}) — 음의 IC 가 가중에 섞입니다"
        )


def ic_proportional_weights(mean_ic: pd.Series, *, floor: float = 0.0) -> dict[str, float]:
    """팩터별 평균 IC → 가중치. 레짐 가중의 **단일 정의**다(D-3).

    IC 가 `floor` 보다 큰 팩터만 남기고 IC 에 비례해 배분한다. 음(−)인 팩터를
    부호 뒤집어 쓰지 않는 이유는, 그 반전이 표본 특유의 잡음일 가능성이
    크기 때문이다 — 뒤집어 쓰려면 사전 근거가 따로 있어야 한다.

    남는 팩터가 없으면 **1/N 균등 가중으로 후퇴**한다(합 1). 조건부 판단이 근거를
    잃었을 때 돌아갈 곳은 1/N 이다(DeMiguel et al. 2009). 운용 경로
    `pipeline.regime_scores` 가 신호일마다 이 함수를 불러야 테스트가 실제 경로를 지킨다.

    Args:
        mean_ic: {팩터명: 평균 IC}. NaN(관측 없음)은 배분에서 빠지되 1/N 후퇴의
            N 에는 들어간다 — 후퇴는 "근거 없음"이므로 모든 팩터를 같게 다룬다.
        floor: 이 값보다 큰 IC 만 남긴다. 0 이상이어야 한다.

    Returns:
        {팩터명: 가중치}. 가중치 합은 1(`mean_ic` 가 비어 있으면 빈 dict).

    Raises:
        ValueError: `floor` 가 음수일 때 — 음의 IC 가 섞여 분모가 0 근처로 가거나
            부호가 뒤집힌 가중치가 나온다(RG-2).
    """
    _check_floor(floor)
    ic = mean_ic.dropna()
    positive = ic[ic > floor]
    if positive.empty:
        n = len(mean_ic)
        return dict.fromkeys(map(str, mean_ic.index), 1.0 / n) if n else {}
    return {str(name): float(v) for name, v in (positive / positive.sum()).items()}


def weights_for_regime(
    ic_table: pd.DataFrame,
    regime: str,
    *,
    floor: float = 0.0,
) -> dict[str, float]:
    """레짐별 IC 표의 한 열 → 팩터 가중치 (`ic_proportional_weights`).

    Args:
        ic_table: (팩터 × 레짐) 평균 IC 표. 운용 경로에서는 그 신호일까지 확정된
            IC 로 만든 표여야 한다(`factor_ic_by_regime` 은 연구 전용).
        regime: 가중치를 만들 레짐 값(열 이름).
        floor: 이 값보다 큰 IC 만 남긴다. 0 이상. 기본 0.0.

    Returns:
        {팩터명: 가중치}, 합 1. 레짐 열이 없으면 빈 dict, floor 를 넘는 팩터가
        없으면 모든 팩터에 1/N.

    Raises:
        ValueError: `floor` 가 음수일 때.
    """
    _check_floor(floor)
    if regime not in ic_table.columns:
        return {}
    return ic_proportional_weights(ic_table[regime], floor=floor)
