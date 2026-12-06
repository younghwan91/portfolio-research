"""
팩터 예측력 진단 — Rank IC, IC-IR

퀀트 관점:
- Rank IC(Spearman)를 쓰는 이유: 팩터 값의 스케일·분포에 불변이고,
  극단값 하나가 Pearson IC 를 지배하는 것을 막는다.
- 순방향 수익률은 "신호 t 종가 → 진입 t+1 → 청산 t+1+h" 규약을 따른다.
  t 종가로 진입하는 규약은 신호와 체결이 동시라는 비현실적 가정이며,
  백테스트 엔진의 체결 규약과 반드시 일치해야 IC 가 실현 가능한 예측력을 재현한다.
- 일별 IC 는 자기상관이 심하다 (h일 보유면 h-1 일이 겹침). t-통계는
  겹침을 보정한 유효 표본수(n/h)로 계산한다.
- 보유 중 상장폐지된 종목은 **마지막 관측가로 청산**한다(엔진 `_drift_segment` 와 같은
  규약). 예전에는 청산가가 NaN 이라 IC·분위에서 통째로 빠졌고, 폐지 직전 손실이 예측력
  측정에 들어가지 않아 부실 노출 팩터의 IC 가 낙관 쪽으로 기울었다(IC-2, CLAUDE.md §1-b).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

#: 횡단면 IC 계산에 필요한 최소 종목 수 — 이보다 적으면 그 날짜는 NaN
MIN_CROSS_SECTION = 20


def _last_valid_positions(notna: np.ndarray) -> np.ndarray:
    """열마다 마지막 관측 행의 위치. 관측이 하나도 없는 열은 −1.

    Args:
        notna: (행 × 열) 관측 여부 bool 배열.

    Returns:
        길이 = 열 수인 정수 배열.
    """
    n_rows, n_cols = notna.shape
    if n_rows == 0:
        return np.full(n_cols, -1, dtype=np.int64)
    last = n_rows - 1 - np.argmax(notna[::-1], axis=0)
    return np.where(notna.any(axis=0), last, -1).astype(np.int64)


def _log_coverage(liquidated: int, dropped: int) -> None:
    """폐지 청산 건수와 청산가 결측으로 빠진 건수를 남긴다 (CLAUDE.md §1).

    Args:
        liquidated: 보유 중 상장폐지돼 마지막 관측가로 청산한 (신호일, 종목) 수.
        dropped: 진입가는 있으나 청산일 가격이 결측이라 NaN 으로 남은 수
            (패널 끝을 넘는 청산은 세지 않는다).
    """
    if liquidated or dropped:
        logger.info(
            "순방향 수익: 보유 중 상장폐지 %d건을 마지막 관측가로 청산, 청산가 결측 %d건 제외",
            liquidated,
            dropped,
        )


def forward_returns(close: pd.DataFrame, horizon: int) -> pd.DataFrame:
    """신호일 t 에 정렬된 순방향 수익률.

        fwd[t] = exit[t+1+h] / close[t+1] − 1

    t+1 진입이므로 신호일 종가 정보는 수익률에 포함되지 않는다. 청산가 `exit` 는 보통
    `close[t+1+h]` 이고, 종목이 보유 창 안에서 상장폐지됐으면(그 종목의 마지막 관측 행
    L 이 t+1 ≤ L < t+1+h) 마지막 관측가 `close[L]` 이다. 폐지 여부는 "L 뒤로 관측이
    없음"으로 판정한다 — 중간 공백(뒤에 다시 관측이 있음)은 채우지 않는다. 청산
    위치가 패널 끝을 넘으면 폐지 종목이라도 NaN 이다(shift 정의 그대로).

    진입가 0 처럼 ±inf 가 나오는 칸은 NaN 으로 바꾼다(IC-6). inf 는 `notna` 를 통과해
    순위 맨 끝에 들어가기 때문이다.

    Args:
        close: (date × ticker) 종가 패널. 상장폐지 종목은 폐지 이후 NaN.
        horizon: 보유기간 h(거래일).

    Returns:
        close 와 같은 모양의 순방향 수익률. 끝의 1+h 행은 NaN.
    """
    notna = close.notna().to_numpy()
    last = _last_valid_positions(notna)
    rows = np.arange(len(close.index))[:, None]
    # 폐지 꼬리: 마지막 관측 L 뒤 h 행까지(= ffill(limit=h) 가 채우는 칸)에 close[L] 을 넣는다.
    # 청산 행 t+1+h 가 이 칸이면 L ≥ t+1, 즉 보유 창 안에서 폐지된 것이다.
    fill = (rows > last[None, :]) & (rows <= last[None, :] + horizon) & (last[None, :] >= 0)

    entry = close.shift(-1)
    exit_src = close
    if fill.any():
        # ffill + mask 는 D×N 프레임 두 장을 더 만든다 — 복사본 한 장에 직접 써 넣는다
        values = close.to_numpy(copy=True)
        last_price = values[np.maximum(last, 0), np.arange(values.shape[1])]
        values[fill] = np.broadcast_to(last_price, values.shape)[fill]
        exit_src = pd.DataFrame(values, index=close.index, columns=close.columns)
    exit_ = exit_src.shift(-1 - horizon)
    fwd = exit_ / entry - 1.0

    n_sig = len(close.index) - 1 - horizon  # 청산 위치가 패널 안인 신호 행 수
    if n_sig > 0 and horizon >= 0:
        entry_ok = notna[1 : 1 + n_sig]
        exit_raw_ok = notna[1 + horizon : 1 + horizon + n_sig]
        exit_fill = fill[1 + horizon : 1 + horizon + n_sig]
        _log_coverage(
            int((entry_ok & exit_fill).sum()),
            int((entry_ok & ~exit_raw_ok & ~exit_fill).sum()),
        )
    return fwd.where(~np.isinf(fwd))


def forward_returns_at(close: pd.DataFrame, dates: pd.DatetimeIndex, horizon: int) -> pd.DataFrame:
    """`forward_returns(close, horizon).reindex(dates)` 와 비트 단위로 같은 값.

    전체를 계산하면 D×N 프레임 세 장(진입·청산·결과)을 만들고 신호일 행만 남긴다 —
    풀 히스토리에서 장당 1GB 가 넘는다. 여기서는 `dates` 행의 진입(t+1)·청산(t+1+h)
    가격만 위치로 뽑아 같은 연산(`청산 / 진입 - 1.0`)을 float64 로 한다. shift 가 위치
    기반이므로 위치 인덱싱과 정의가 같고, 범위를 벗어난 위치는 shift 처럼 NaN 이다.
    상장폐지 청산(마지막 관측가)과 ±inf → NaN 도 정의와 같은 칸에 같은 값으로 적용한다.

    캘린더 밖 날짜가 있거나, 인덱스가 중복이거나, float64 가 아닌 열이 있으면
    (shift 의 dtype 승격을 흉내 내지 않으려고) 정의 그대로 계산한다.

    Args:
        close: (date × ticker) 종가 패널.
        dates: 결과를 돌려줄 신호일.
        horizon: 보유기간(거래일).

    Returns:
        (dates × ticker) 순방향 수익률. 진입·청산 위치가 범위 밖이면 NaN.
    """
    if not close.index.is_unique or not (close.dtypes == "float64").all():
        return forward_returns(close, horizon).reindex(dates)
    pos = close.index.get_indexer(dates)
    if (pos < 0).any():  # 캘린더 밖 날짜 — reindex 는 NaN 행을 넣는다
        return forward_returns(close, horizon).reindex(dates)

    n_rows = len(close.index)
    # 관측 여부는 bool(가격 프레임의 1/8). 가격은 패널 끝 전에 끊긴 열만 한 칸씩 읽는다 —
    # 전체를 numpy 로 옮기면 블록이 여러 개인 프레임에서 D×N 복사가 생긴다(B-4 가 없앤 것).
    last = _last_valid_positions(close.notna().to_numpy())
    last_price = np.full(len(close.columns), np.nan)
    for j in np.flatnonzero((last >= 0) & (last < n_rows - 1)):
        last_price[j] = close.iat[int(last[j]), int(j)]

    p_entry = (pos + 1)[:, None]
    p_exit = (pos + 1 + horizon)[:, None]
    entry = _rows_at(close, pos + 1)
    exit_ = _rows_at(close, pos + 1 + horizon)
    # 정의 쪽 ffill(limit=h) 와 같은 칸: 청산 위치가 패널 안, 마지막 관측 뒤, 마지막 관측 ≥ 진입
    tail = (p_exit < n_rows) & (p_exit > last[None, :]) & (last[None, :] >= p_entry)
    exit_ = np.where(tail, last_price[None, :], exit_)

    entry_ok = ~np.isnan(entry)
    _log_coverage(
        int((entry_ok & tail).sum()),
        int((entry_ok & np.isnan(exit_) & (p_exit < n_rows)).sum()),
    )
    with np.errstate(divide="ignore", invalid="ignore"):
        fwd = exit_ / entry - 1.0
    fwd[np.isinf(fwd)] = np.nan  # IC-6: 진입가 0 → ±inf 는 순위에 넣지 않는다
    return pd.DataFrame(fwd, index=dates, columns=close.columns)


def _rows_at(close: pd.DataFrame, positions: np.ndarray) -> np.ndarray:
    """`positions` 행의 가격(float64). 범위 밖 위치는 NaN — shift 가 채우는 값과 같다.

    Args:
        close: (date × ticker) 종가 패널.
        positions: 뽑을 행의 정수 위치 배열. 음수·범위 초과 위치는 NaN 행이 된다.

    Returns:
        (len(positions) × ticker) float64 배열.
    """
    n_rows = len(close.index)
    out = np.full((len(positions), close.shape[1]), np.nan, dtype="float64")
    ok = (positions >= 0) & (positions < n_rows)
    if ok.any():
        out[ok] = close.iloc[positions[ok]].to_numpy(dtype="float64")
    return out


def rank_ic(scores: pd.DataFrame, fwd: pd.DataFrame) -> pd.Series:
    """날짜별 Spearman Rank IC.

    두 패널에서 동시에 관측된 종목만으로 랭킹을 다시 매긴다 —
    한쪽만 NaN 인 종목을 남겨두면 랭크가 왜곡된다.

    Args:
        scores: (date × ticker) 팩터 스코어 패널.
        fwd: (date × ticker) 순방향 수익률 패널. 두 패널은 inner join 으로 맞춘다.

    Returns:
        날짜별 Rank IC(−1..1). 공통 관측 종목이 `MIN_CROSS_SECTION` 미만이거나
        랭크 분산이 0 인 날짜는 NaN.
    """
    scores, fwd = scores.align(fwd, join="inner")
    valid = scores.notna() & fwd.notna()

    x = scores.where(valid).rank(axis=1)
    y = fwd.where(valid).rank(axis=1)

    xm = x.sub(x.mean(axis=1), axis=0)
    ym = y.sub(y.mean(axis=1), axis=0)
    cov = (xm * ym).sum(axis=1)
    den = np.sqrt((xm**2).sum(axis=1) * (ym**2).sum(axis=1))

    ic = cov / den.where(den > 0)
    return ic.where(valid.sum(axis=1) >= MIN_CROSS_SECTION)


@dataclass(frozen=True)
class ICSummary:
    """팩터 하나의 IC 프로파일 요약.

    Attributes:
        mean: IC 평균.
        std: IC 표본표준편차(ddof=1).
        ir: IC-IR = mean / std.
        t_stat: 겹침 보정 유효 표본(n/h) 기준 t-통계.
        hit_rate: IC > 0 인 날짜 비율.
        n_obs: NaN 을 뺀 IC 관측 수.
    """

    mean: float
    std: float
    ir: float  # IC-IR = mean / std
    t_stat: float  # 겹침 보정 유효 표본 기준
    hit_rate: float  # IC > 0 인 날짜 비율
    n_obs: int

    def is_significant(self, threshold: float = 2.0) -> bool:
        """t-통계 절대값이 임계값 이상인지.

        Args:
            threshold: |t| 임계값. 기본 2.0.

        Returns:
            |t_stat| >= threshold 이면 True. t_stat 이 NaN 이면 False.
        """
        return abs(self.t_stat) >= threshold


def summarize_ic(ic: pd.Series, horizon: int) -> ICSummary:
    """IC 시계열 요약.

    `horizon` 에 기본값을 두지 않는다(IC-5). 예전 기본 21 은 일별 IC 를 전제해, 월간
    샘플에서 그대로 쓰면 t 가 √21 배 작게 나왔다. 호출자가 그리드를 보고 넘긴다.

    Args:
        ic: 날짜별 Rank IC 시계열. NaN 날짜는 버린다.
        horizon: 인접 IC 관측이 겹치는 배수 — 보유기간 ÷ 그리드 간격. 일별 IC·h일
            보유면 h(h-1 일이 겹친다), 월간 그리드·21일 보유처럼 겹침이 없으면 1.
            유효 표본수를 n/horizon 으로 줄여 t-통계를 보수적으로 계산한다.

    Returns:
        평균·표준편차·IR·겹침 보정 t-통계·적중률·관측 수를 담은 `ICSummary`.
        유효 관측이 2개 미만이면 수치 필드는 모두 NaN.
    """
    clean = ic.dropna()
    n = len(clean)
    if n < 2:
        return ICSummary(np.nan, np.nan, np.nan, np.nan, np.nan, n)

    mean = float(clean.mean())
    std = float(clean.std(ddof=1))
    n_eff = max(n / max(horizon, 1), 2.0)
    t_stat = mean / std * np.sqrt(n_eff) if std > 0 else np.nan
    ir = mean / std if std > 0 else np.nan
    return ICSummary(
        mean=mean,
        std=std,
        ir=ir,
        t_stat=float(t_stat),
        hit_rate=float((clean > 0).mean()),
        n_obs=n,
    )
