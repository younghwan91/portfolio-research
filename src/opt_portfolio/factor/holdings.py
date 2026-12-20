"""
현재 보유목록 산출 — 연구에서 운용으로 넘어가는 지점.

백테스트가 "과거에 무엇을 샀어야 했나"를 답한다면, 여기는 **"오늘 무엇을
사는가"**를 답한다. 두 답이 다른 규칙에서 나오면 그동안의 검증이 전부
무의미해지므로, 종목 선정(`_select`·`select_with_band`)과 비중(`_weights_for` —
공분산 관측 부족·퇴화 시 동일가중 폴백, 섹터 상한, MVO/BL 파라미터, 신호일 시총)은
백테스트 엔진의 함수를 **그대로 재사용한다** (AUDIT A 1-7). 엔진의 마지막 리밸런싱
행과 같은 답을 내는지는 `tests/factor/test_holdings.py::TestEngineParity` 가 본다.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import replace
from typing import Any

import numpy as np
import pandas as pd

from opt_portfolio.factor.backtest.engine import (
    BacktestConfig,
    _select,
    _weights_for,
    band_rank,
    close_to_close_returns,
    select_with_band,
)
from opt_portfolio.factor.io_schema import (
    COL_ACTION,
    COL_CURRENT,
    COL_DIFF,
    COL_PRICE,
    COL_SCORE,
    COL_TARGET,
    COL_WEIGHT,
    HOLDINGS_COLUMNS,
)

logger = logging.getLogger(__name__)

#: 목표 비중 합이 1 에서 이만큼 넘게 벗어나면 거부한다 (HD-6).
WEIGHT_SUM_TOL = 1e-6

#: 매매 계획 입력의 비중 합 상한 여유 (HD-7). 합이 1 + 이 값을 넘으면 레버리지가 아니라
#: 입력 오류(단위·중복 행)로 본다. 현금이 남는 합 < 1 은 정상이다.
PLAN_SUM_TOL = 1e-2


def resolve_signal_date(
    signal_dates: pd.DatetimeIndex, as_of: str | pd.Timestamp | None
) -> pd.Timestamp:
    """`as_of` 이하의 가장 최근 신호일을 고른다 — 보유목록의 기준일 하나.

    스코어·유니버스·거래 가능 여부·시총을 모두 이 날짜 하나로 맞춘다. 월중 `as_of`
    에 스코어는 지난 월말, 유니버스는 `as_of` 를 쓰면 엔진이 낼 수 없는 조합이
    된다 (HD-5).

    Args:
        signal_dates: 스코어 패널의 신호일 (오름차순).
        as_of: 기준일. None 이면 마지막 신호일.

    Returns:
        `as_of` 이하의 가장 최근 신호일.

    Raises:
        ValueError: 신호일이 없을 때, `as_of` 가 첫 신호일보다 이를 때. 옛 구현은
            `searchsorted − 1 = −1` 로 **최신** 신호일에 감겨 오늘 목록을 오류 없이
            냈다 (AUDIT A 1-8).
    """
    if len(signal_dates) == 0:
        raise ValueError("신호일이 없다 — 스코어 패널이 비었다")
    if as_of is None:
        return pd.Timestamp(signal_dates[-1])
    target = pd.Timestamp(as_of)
    pos = int(signal_dates.searchsorted(target, side="right")) - 1
    if pos < 0:
        raise ValueError(
            f"as_of {target.date()} 이 첫 신호일 {pd.Timestamp(signal_dates[0]).date()} 보다 "
            "이르다 — 그날의 보유목록은 계산할 수 없다"
        )
    return pd.Timestamp(signal_dates[pos])


def exposure_at(exposure: pd.Series | None, date: pd.Timestamp) -> float:
    """`date` 에 판정된 타이밍 노출 — 다음 거래일 종가에 체결할 값.

    엔진 규약(`run_backtest`: `reindex → ffill → shift(EXPOSURE_LAG_DAYS) → fillna(1.0)` —
    t 판정, t+1 종가 체결, t+2 수익부터)과 같게
    `date` 이하의 마지막 유효값을 쓰고, 값이 없으면 1.0(전액 투자)이다.

    Args:
        exposure: 판정일 기준 노출 시계열 (0..1). None 이면 타이밍 없음.
        date: 신호일.

    Returns:
        노출 배수.
    """
    if exposure is None:
        return 1.0
    upto = exposure.loc[:date].dropna()
    if upto.empty:
        return 1.0
    return float(upto.iloc[-1])


def _backtest_config(config: BacktestConfig | None, **overrides: Any) -> BacktestConfig:
    """기준 설정에 None 이 아닌 키워드만 덮어쓴다.

    Args:
        config: 기준 설정. None 이면 `BacktestConfig()` 기본값.
        **overrides: 덮어쓸 필드 (None 은 무시).

    Returns:
        조립된 `BacktestConfig`.
    """
    base = config if config is not None else BacktestConfig()
    changes = {k: v for k, v in overrides.items() if v is not None}
    return replace(base, **changes) if changes else base


def validate_target_weights(weights: pd.Series) -> None:
    """목표 비중이 유한하고 합이 1 인지 확인한다 (HD-6).

    엔진은 `_drift_segment` 에서 비중을 그대로 쓰므로 NaN·합 ≠ 1 은 백테스트에서도
    틀린 수익이 된다. 보유목록 CSV 로 그런 값이 나가면 주문 수량이 틀린다.

    Args:
        weights: (ticker → 비중).

    Raises:
        ValueError: 유한하지 않은 비중이 있거나 합이 1 에서 `WEIGHT_SUM_TOL` 넘게
            벗어날 때.
    """
    values = weights.to_numpy(dtype=float)
    bad = weights.index[~np.isfinite(values)]
    if len(bad):
        raise ValueError(f"유한하지 않은 목표 비중: {list(bad)[:10]}")
    total = float(values.sum())
    if abs(total - 1.0) > WEIGHT_SUM_TOL:
        raise ValueError(f"목표 비중 합이 1 이 아니다: {total!r}")


def current_holdings(
    scores: pd.DataFrame,
    close: pd.DataFrame,
    *,
    config: BacktestConfig | None = None,
    n_stocks: int | None = None,
    weighting: str | None = None,
    max_weight: float | None = None,
    cov_window: int | None = None,
    universe: pd.DataFrame | None = None,
    market_caps: pd.DataFrame | None = None,
    sectors: pd.Series | None = None,
    held: Iterable[str] | None = None,
    close_unadj: pd.DataFrame | None = None,
    as_of: str | pd.Timestamp | None = None,
) -> pd.DataFrame:
    """가장 최근(또는 지정) 신호일 기준 보유목록 — 엔진의 한 리밸런싱과 같은 규칙.

    신호일(`resolve_signal_date`)의 스코어·유니버스 행을 거래일 라벨로 고정한 뒤
    엔진과 똑같이 후보 풀을 `_select` 로 뽑고, 직전 보유(`held`)에 매매 유예구간
    (`select_with_band`)을 적용하고, `_weights_for` 로 비중을 정한다.

    Args:
        scores: (신호일 × ticker) 합성 스코어 패널. 클수록 좋음.
        close: (date × ticker) 일별 수정 종가 — 선정(거래 가능)·공분산에 쓴다.
        config: 백테스트 설정 (종목 수·비중 스킴·상한·밴드·MVO/BL 파라미터).
            None 이면 `BacktestConfig()`.
        n_stocks: `config.n_stocks` 덮어쓰기 (None 이면 그대로).
        weighting: `config.weighting` 덮어쓰기.
        max_weight: `config.max_weight` 덮어쓰기.
        cov_window: `config.cov_window` 덮어쓰기.
        universe: (date × ticker) 불리언 편입 마스크. None 이면 필터 없음.
        market_caps: (date × ticker) 시총 패널. 엔진처럼 신호일 행을 쓴다 — 마지막
            행을 쓰면 과거 `as_of` 에 미래 시총이 들어간다 (A 1-7(e)).
        sectors: (ticker → 섹터). `config.max_sector_weight < 1` 일 때 섹터 상한에 쓴다.
        held: 직전 보유 티커 (`config.hold_multiple > 1` 일 때 밴드 판정). None 이면
            보유 없음 — 밴드가 단순 상위 n 이 된다.
        close_unadj: (date × ticker) 수정 전 종가. 주면 `price` 를 이것으로 낸다 —
            수정 종가는 과거 `as_of` 의 실제 체결가가 아니다 (HD-4).
        as_of: 기준일. None 이면 scores 의 마지막 신호일.

    Returns:
        ticker 인덱스, 컬럼 = weight / score / price. 비중 내림차순. 비중 합은 1 이다 —
        타이밍 노출은 곱하지 않는다(호출자가 `exposure_at` 으로 따로 다룬다).
        고를 종목이 없으면 빈 DataFrame.

    Raises:
        ValueError: `as_of` 가 데이터보다 이를 때 (A 1-8), 유니버스가 주어졌는데
            비었거나 신호일 이전 행이 없을 때 (HD-3 — 필터 없이 고르지 않는다),
            목표 비중이 유한하지 않거나 합이 1 이 아닐 때 (HD-6).
    """
    bt = _backtest_config(
        config,
        n_stocks=n_stocks,
        weighting=weighting,
        max_weight=max_weight,
        cov_window=cov_window,
    )
    signal_date = resolve_signal_date(pd.DatetimeIndex(scores.index), as_of)
    t_pos = int(close.index.searchsorted(signal_date, side="right")) - 1
    if t_pos < 0:
        raise ValueError(f"신호일 {signal_date.date()} 이전 가격이 없다 — 가격 패널보다 이르다")
    trade_date = pd.Timestamp(close.index[t_pos])

    # 신호일이 거래일이 아니면(월말이 휴일 등) `_select` 가 한 달 전 스코어를
    # 집는다. 쓸 행을 명시적으로 고정하고 거래일 라벨을 붙여 그 사고를 막는다.
    latest = scores.loc[[signal_date]].set_axis(pd.DatetimeIndex([trade_date]))

    # 유니버스도 같은 신호일로 정렬한다 — 인덱스가 어긋나면 `_select` 가 필터를
    # 조용히 건너뛴다. 있어야 할 필터가 사라지는 쪽이 더 위험하므로 행이 없으면 멈춘다.
    mask = None
    if universe is not None:
        u_pos = -1
        if len(universe):
            u_pos = int(universe.index.searchsorted(signal_date, side="right")) - 1
        if u_pos < 0:
            raise ValueError(
                f"유니버스 마스크에 신호일 {signal_date.date()} 이전 행이 없다 — "
                "필터 없이 고르지 않는다 (HD-3)"
            )
        mask = universe.iloc[[u_pos]].set_axis(pd.DatetimeIndex([trade_date]))

    # 엔진(`run_backtest`)과 같은 후보 풀 — n 만 뽑으면 밴드 안 보유 종목이 잘린다.
    # 풀 크기와 밴드 폭은 같은 반올림 규칙(`band_rank`)이다 (EN-9: `int()` 내림이면
    # n=9, ×1.5 에서 풀 13·밴드 14 라 밴드 안 14위 보유 종목이 풀에서 잘렸다).
    pool_size = max(bt.n_stocks, band_rank(bt.n_stocks, bt.hold_multiple))
    pool = _select(latest, close, mask, trade_date, pool_size)
    if pool.empty:
        return pd.DataFrame(columns=list(HOLDINGS_COLUMNS))
    incumbents = pd.Index([] if held is None else [str(t) for t in held])
    selected = select_with_band(pool, incumbents, bt.n_stocks, bt.hold_multiple)
    names = selected.index

    # 엔진은 전 구간 `close_to_close_returns(close)` 에서 신호일까지 꼬리 cov_window
    # 행을 쓴다. 이 수익률은 공백 뒤 재개일을 마지막 관측가 대비로 재므로(A 1-13) 꼬리만
    # 잘라 계산하면 창 첫 행이 달라질 수 있다 — 선정 종목의 신호일까지 전 이력으로 잰다.
    # 공분산 퇴화(DegenerateCovarianceError)·짧은 창의 동일가중 폴백은 `_weights_for`
    # 안에서 엔진과 같이 일어난다.
    rets = close_to_close_returns(close.loc[:trade_date, names])
    weights = _weights_for(selected, rets, market_caps, trade_date, bt, sectors).reindex(names)
    validate_target_weights(weights)

    prices = close if close_unadj is None else close_unadj
    if trade_date in prices.index:
        price = prices.loc[trade_date].reindex(names)
    else:
        price = pd.Series(np.nan, index=names)
    missing = list(price.index[price.isna()])
    if missing:
        logger.warning(
            "%s 종가가 없는 선정 종목 %d개: %s", trade_date.date(), len(missing), missing
        )

    out = pd.DataFrame({COL_WEIGHT: weights, COL_SCORE: selected, COL_PRICE: price})
    return out.sort_values(COL_WEIGHT, ascending=False)


def _check_plan_side(name: str, weights: pd.Series) -> None:
    """매매 계획 한쪽 입력(목표·현재)을 검사한다 (HD-7).

    Args:
        name: 오류 메시지용 이름 ("target" | "current").
        weights: (ticker → 비중).

    Raises:
        ValueError: 유한하지 않거나 음수인 비중이 있을 때, 합이 1 + `PLAN_SUM_TOL` 을
            넘을 때.
    """
    values = weights.to_numpy(dtype=float)
    finite = np.isfinite(values)
    if not finite.all():
        raise ValueError(f"{name} 에 유한하지 않은 비중이 있다: {list(weights.index[~finite])}")
    if (values < 0).any():
        negative = list(weights.index[values < 0])
        raise ValueError(f"{name} 에 음수 비중이 있다 (공매도 미지원): {negative}")
    total = float(values.sum())
    if total > 1.0 + PLAN_SUM_TOL:
        raise ValueError(f"{name} 비중 합이 1 을 넘는다: {total:.4f} — 단위나 중복 행을 확인하라")


def rebalance_plan(target: pd.Series, current: pd.Series) -> pd.DataFrame:
    """목표 비중 대 현재 비중 → 매매 계획.

    `diff` 는 목표−현재이며, 편도 회전율은 `diff.abs().sum()/2` 다
    (비용 모델의 회전율 규약과 같다). 두 입력 모두 합이 1 이하(나머지는 현금)여야
    회전율이 엔진과 같은 뜻이 된다.

    Args:
        target: (ticker → 목표 비중). 타이밍 노출을 반영한 계좌 비중을 넘긴다.
        current: (ticker → 현재 비중). 한쪽에만 있는 종목은 다른 쪽을 0 으로 본다.

    Returns:
        ticker 인덱스, 컬럼 = target / current / diff / action. 목표·현재가 모두 0 인
        종목은 뺀다. action 은 목표가 0 이면 '매도', 현재가 0 이면 '매수', 나머지는
        '유지'. diff 내림차순.

    Raises:
        ValueError: 어느 입력이든 유한하지 않거나 음수인 비중이 있거나 합이 1 을
            넘을 때 (HD-7).
    """
    _check_plan_side("target", target)
    _check_plan_side("current", current)
    names = target.index.union(current.index)
    tgt = target.reindex(names).fillna(0.0).astype(float)
    cur = current.reindex(names).fillna(0.0).astype(float)
    # 옛 구현은 0→0 행을 '매도'로 적었다 — 할 일이 없는 행은 계획에 넣지 않는다.
    active = (tgt > 0) | (cur > 0)
    tgt, cur = tgt[active], cur[active]
    diff = tgt - cur

    action = pd.Series("유지", index=tgt.index, dtype=object)
    action[cur == 0] = "매수"
    action[tgt == 0] = "매도"

    plan = pd.DataFrame({COL_TARGET: tgt, COL_CURRENT: cur, COL_DIFF: diff, COL_ACTION: action})
    return plan.sort_values(COL_DIFF, ascending=False)
