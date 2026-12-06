"""모멘텀 시그널 — 순수 함수.

두 지표를 쓰는 이유가 다르다. **경보는 빠르게, 선택은 느리게** 라는 것이
BAA 논문의 표현이다.

- `momentum_13612w` : 카나리아(위험 경보) 판정용. 최근 1개월에 무게가 실린다
- `sma_ratio`       : 자산 선택용. 13개월 평균 대비라 훨씬 느리다

13612W 의 가중치 12/4/2/1 은 임의가 아니라 **연율화 계수**다 — 1개월 수익 ×12,
3개월 ×4, 6개월 ×2, 12개월 ×1 로 서로 다른 시간축의 연율 수익을 합한 값이다.
"""

from __future__ import annotations

import logging

import pandas as pd

logger = logging.getLogger(__name__)

#: (개월 수, 가중치) — Keller 13612W
_MOMENTUM_TERMS: tuple[tuple[int, int], ...] = ((1, 12), (3, 4), (6, 2), (12, 1))


def to_monthly(daily: pd.DataFrame) -> pd.DataFrame:
    """일별 패널 → 월말 종가 (각 달 **마지막 거래일 행**의 값).

    패널의 달마다 마지막 거래일(인덱스의 마지막 날짜) 행을 그대로 고른다. 그 행에서
    결측인 티커는 월말가도 NaN 이다. 예전 구현(`resample("ME").last()`)은 열마다
    마지막 **유효값**을 써서, 월말 거래일에 값이 빠진 티커를 며칠 묵은 가격으로
    조용히 메웠다(CLAUDE.md §1). 이제 그런 (월, 티커)는 NaN 으로 남고 그 수를
    경고로 남긴다 — 하류(`backtest._run_backtest_core`)가 보유 종목이면 예외로,
    아니면 경고로 드러낸다.

    Args:
        daily: 일별 가격 패널 (거래일 × 티커, `DatetimeIndex`, 중복 없음).

    Returns:
        월말 날짜 × 티커 패널. 인덱스는 `resample("ME")` 와 같은 달력 월말이고,
        패널에 거래일이 하나도 없는 달은 행 전체가 NaN 이다.
    """
    stamps = pd.Series(daily.index, index=daily.index)
    last_day = stamps.resample("ME").last()  # 달력 월말 → 그 달 마지막 거래일 (없으면 NaT)
    monthly = daily.reindex(pd.DatetimeIndex(last_day.to_numpy()))
    monthly.index = last_day.index

    # 그 달에 값이 있었는데 마지막 거래일에만 빠진 (월, 티커) — 예전이면 묵은 값으로 메워졌다.
    had_value = daily.resample("ME").count() > 0  # 빈 달은 0 — max() 는 NaN 을 낸다
    stale = had_value & monthly.isna()
    n_stale = int(stale.to_numpy().sum())
    if n_stale:
        per_ticker = stale.sum()
        logger.warning(
            "월말 거래일에 값이 없는 (월, 티커) %d개를 NaN 으로 남겼다 — 티커별: %s",
            n_stale,
            per_ticker[per_ticker > 0].to_dict(),
        )
    return monthly


def momentum_13612w(monthly: pd.DataFrame) -> pd.DataFrame:
    """13612W 모멘텀. 12개월 미만 구간은 NaN 이다.

    1·3·6·12개월 수익률에 12·4·2·1 을 곱해 더한다 (연율 수익의 합).
    **Keller 원식의 /4 정규화는 하지 않는다** — 이 값은 원식의 4배다. 부호(카나리아
    판정)와 순위(VAA 선택)에는 영향이 없지만, 원식의 값과 비교하거나 0 이 아닌
    문턱을 도입하면 4배 어긋난다.

    Args:
        monthly: 월말 가격 패널 (월말 × 티커).

    Returns:
        같은 모양의 모멘텀 점수 패널. 결측 가격이 낀 구간은 NaN 으로 남는다.
    """
    score = None
    for months, weight in _MOMENTUM_TERMS:
        # fill_method=None — 기본값(pad)은 결측 가격을 직전 값으로 메워
        # 0% 수익으로 둔갑시킨다. 결측은 NaN 으로 남아야 한다.
        term = weight * monthly.pct_change(months, fill_method=None)
        score = term if score is None else score + term
    assert score is not None  # _MOMENTUM_TERMS 가 비지 않음
    return score


def sma_ratio(monthly: pd.DataFrame, window: int = 13) -> pd.DataFrame:
    """현재가 / (현재 월을 **포함한** 최근 `window` 개 월말가의 평균).

    기본 13 이면 t 월말가를 t-12 ~ t 월말가 13개의 평균으로 나눈다. 1 보다 크면
    상승 추세.

    Args:
        monthly: 월말 가격 패널 (월말 × 티커).
        window: 평균에 넣는 월말가 개수 (기본 13, 현재 월 포함). 창 안에 결측이
            하나라도 있거나 이력이 이보다 짧으면 NaN.

    Returns:
        같은 모양의 비율 패널 (무단위).
    """
    return monthly / monthly.rolling(window, min_periods=window).mean()
