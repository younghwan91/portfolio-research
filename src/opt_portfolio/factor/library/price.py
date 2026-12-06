"""
가격 팩터 (23개)

퀀트 관점:
- 1개월 모멘텀은 **반전(reversal)** 이 지배한다 → direction=-1.
  나머지 기간은 모멘텀 방향(+1). 부호를 통일해버리면 두 효과가 상쇄된다.
- 정통 모멘텀은 12-1(직전 1개월 제외)이다. 그냥 12개월을 쓰면 최근 1개월의
  반전 효과가 12개월 모멘텀 신호를 갉아먹는다. MOM_12_1 을 추가 등록한다.
- 수정 전 종가(`closeunadj`)는 팩터가 아니라 최소 주가 필터의 입력이다. 필터
  (`universe.filters.build_universe`)는 컨텍스트에서 직접 읽으므로 팩터로 등록하지 않는다
  — 예전의 `CLOSE_UNADJ` 는 "고가주가 좋다"는 팩터로 IC 스캔·카탈로그에 들어가
  DSR 시도 수만 늘렸다(리뷰 PR-8).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from opt_portfolio.constants import TRADING_DAYS_PER_YEAR
from opt_portfolio.factor.dsl.context import MissingDataError, PanelContext
from opt_portfolio.factor.dsl.expr import Diff, Expr, F, Panel, _require_daily
from opt_portfolio.factor.dsl.registry import factor

_SEP = ("SEP",)
_RET = F.close.pct_change(1)
_ANN: float = TRADING_DAYS_PER_YEAR**0.5

# ------------------------------------------------------------------ 모멘텀

_MOMENTUM_WINDOWS = [(1, 21), (3, 63), (6, 126), (12, 252)]

MOMENTUM_FACTORS = {
    months: factor(
        f"MOM_{months}M",
        F.close.mom(days),
        category="price",
        label=f"{months}개월 모멘텀",
        direction=-1 if months == 1 else 1,
        requires=_SEP,
        notes="단기 반전 — 낮을수록 좋음" if months == 1 else "",
    )
    for months, days in _MOMENTUM_WINDOWS
}

MOM_12_1 = factor(
    "MOM_12_1",
    F.close.mom(252, skip=21),
    category="price",
    label="12-1개월 모멘텀",
    requires=_SEP,
    notes="정통 Jegadeesh-Titman 모멘텀. 직전 1개월 반전 효과를 제거",
)

# ------------------------------------------------------- 위험조정 수익 (샤프/소르티노)


@dataclass(frozen=True)
class DownsideStd(Expr):
    """하방편차(semi-deviation) — Sortino 분모. 목표수익률 0 기준.

    `sqrt(mean(min(r, 0)²))` 를 창 안의 **모든** 관측으로 평균한다. 예전 구현은 음수
    수익률끼리의 표본표준편차였다 — 매일 같은 폭으로 잃는 종목은 분모가 0 이라 NaN 으로
    빠지고, 음수일이 드문 종목은 분모가 작아져 Sortino 가 부풀었다(리뷰 PR-3).
    창 안에 하락이 한 번도 없으면 0 이고, 그 Sortino 는 `_safe_div` 가 NaN 으로 둔다.

    Attributes:
        child: 일별 수익률 표현식.
        days: 롤링 창 길이 (영업일). 최소 관측 수는 `max(2, days // 2)` — `Rolling` 과
            같아 Sortino 의 분자(평균)와 분모가 같은 표본을 쓴다.
    """

    child: Expr
    days: int

    def eval(self, ctx: PanelContext) -> Panel:
        """종목별 롤링 하방편차를 계산한다.

        Args:
            ctx: 필드·메타를 공급하는 평가 컨텍스트.

        Returns:
            (date × ticker) 하방편차 Panel (일별, 연율화하지 않음). 결측 수익률은 관측
            수에서 빠진다.
        """
        panel = _require_daily(self.child, ctx, "downside_dev")
        shortfall = panel.data.clip(upper=0.0)
        semi_var = (shortfall**2).rolling(self.days, min_periods=max(2, self.days // 2)).mean()
        return panel.with_data(np.sqrt(semi_var))

    def describe(self) -> str:
        """사람이 읽는 표현식 문자열을 만든다.

        Returns:
            `downside_dev<days>(<child>)` 꼴의 문자열.
        """
        return f"downside_dev{self.days}({self.child.describe()})"


def sharpe_expr(days: int) -> Expr:
    """롤링 샤프비율 표현식을 만든다 (무위험수익률 0 가정).

    Args:
        days: 롤링 창 길이 (영업일).

    Returns:
        일별 수익률의 롤링 평균 / 롤링 표준편차 × √252 표현식 (연율화).
    """
    return _RET.ma(days) / _RET.rolling_std(days) * _ANN


def sortino_expr(days: int) -> Expr:
    """롤링 Sortino 비율 표현식을 만든다 (무위험수익률 0 가정).

    Args:
        days: 롤링 창 길이 (영업일).

    Returns:
        일별 수익률의 롤링 평균 / 하방편차(`DownsideStd`) × √252 표현식 (연율화).
    """
    return _RET.ma(days) / DownsideStd(_RET, days) * _ANN


SHARPE = factor("SHARPE", sharpe_expr(252), category="price", label="샤프비율", requires=_SEP)
SORTINO = factor(
    "SORTINO", sortino_expr(252), category="price", label="Sortino 비율", requires=_SEP
)

_RISK_ADJ_WINDOWS = [20, 60, 120, 200]

#: 샤프/소르티노 '모멘텀' = 해당 기간 위험조정수익의 변화량 `x_t − x_{t−d}`.
#: `Diff` 는 자식을 한 번만 평가한다 — `x - x.lag(d)` 로 쓰면 같은 롤링 식을 두 번
#: 계산한다(DSL 에 공통 부분식 제거가 없다, 리뷰 PR-7). 값은 비트 단위로 같다.
SHARPE_MOM_FACTORS = {
    d: factor(
        f"SHARPE_MOM_{d}D",
        Diff(sharpe_expr(d), periods=d, label=f"diff{d}"),
        category="price",
        label=f"샤프비율 모멘텀 ({d}일)",
        requires=_SEP,
    )
    for d in _RISK_ADJ_WINDOWS
}

SORTINO_MOM_FACTORS = {
    d: factor(
        f"SORTINO_MOM_{d}D",
        Diff(sortino_expr(d), periods=d, label=f"diff{d}"),
        category="price",
        label=f"Sortino 비율 모멘텀 ({d}일)",
        requires=_SEP,
    )
    for d in _RISK_ADJ_WINDOWS
}

# ------------------------------------------------------------------ RSI


@dataclass(frozen=True)
class RSI(Expr):
    """Wilder RSI. 지수가중 평활(alpha = 1/period)을 쓴다.

    Attributes:
        child: 일별 가격 표현식 (보통 `F.close`).
        period: RSI 기간 (영업일). 평활 계수와 최소 관측 수를 함께 정한다.
    """

    child: Expr
    period: int

    def eval(self, ctx: PanelContext) -> Panel:
        """종목별 Wilder RSI 를 계산한다.

        평균 하락폭이 0 이고 평균 상승폭이 양수면(하락 없이 오르기만 했으면) RS 는 무한대라
        RSI 는 정의상 100 이다. 상승·하락이 모두 0 이면(가격 불변) 정의되지 않아 NaN 이다.

        Args:
            ctx: 필드·메타를 공급하는 평가 컨텍스트.

        Returns:
            (date × ticker) RSI Panel (0~100).
        """
        panel = _require_daily(self.child, ctx, "RSI")
        delta = panel.data.diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        alpha = 1.0 / self.period
        avg_gain = gain.ewm(alpha=alpha, min_periods=self.period, adjust=False).mean()
        avg_loss = loss.ewm(alpha=alpha, min_periods=self.period, adjust=False).mean()
        rs = avg_gain / avg_loss.where(avg_loss > 0)
        rsi = 100.0 - 100.0 / (1.0 + rs)
        # 0 분모를 NaN 으로 바꿔 나눴으므로 하락 없는 칸은 inf 가 아니라 NaN 으로 나온다.
        # 예전 `replace(inf → 100)` 은 도달하지 않아 가장 과매수인 종목이 빠졌다(리뷰 PR-2).
        only_gains = (avg_loss == 0) & (avg_gain > 0)
        return panel.with_data(rsi.mask(only_gains, 100.0))

    def describe(self) -> str:
        """사람이 읽는 표현식 문자열을 만든다.

        Returns:
            `rsi<period>(<child>)` 꼴의 문자열.
        """
        return f"rsi{self.period}({self.child.describe()})"


RSI_FACTORS = {
    p: factor(
        f"RSI_{p}D",
        RSI(F.close, p),
        category="price",
        label=f"RSI ({p}일)",
        direction=-1,
        requires=_SEP,
        notes="과매수 회피 관점에서 낮을수록 좋음 — 방향은 IC 검증으로 확정할 것",
    )
    for p in (9, 14, 25)
}

# ------------------------------------------------------------------ 베타


@dataclass(frozen=True)
class Beta(Expr):
    """벤치마크 대비 롤링 베타. 벤치마크 수익률은 컨텍스트가 제공한다.

    공분산과 시장 분산을 **종목·시장이 둘 다 있는 날**로만 계산한다. 예전에는 공분산은
    공통 관측일, 분산은 시장 창 전체로 계산해 상장 직후·거래 공백 종목의 베타가 두 표본의
    시장 변동성 차이만큼 틀어졌다(리뷰 PR-5).

    Attributes:
        child: 일별 종목 수익률 표현식.
        days: 롤링 창 길이 (영업일). 최소 관측 수는 공통 관측일 기준 `max(20, days // 2)`.
        benchmark: 벤치마크 수익률 시리즈를 찾을 `ctx.meta` 키. 이 항목은 `meta` 의
            (ticker → 값) 규약과 달리 **날짜 인덱스** 시리즈라 `ctx.field` 로 읽으면 안 된다
            — `_benchmark_series` 가 `ctx.meta` 에서 직접 꺼내고 인덱스를 검사한다.
    """

    child: Expr
    days: int
    benchmark: str = "benchmark_return"

    def eval(self, ctx: PanelContext) -> Panel:
        """종목별 롤링 cov(종목, 시장) / var(시장) 를 공통 관측일로 계산한다.

        시장 분산이 0 이하인 날은 NaN 이 된다.

        Args:
            ctx: 필드·메타를 공급하는 평가 컨텍스트. `meta[benchmark]` 가 있어야 한다.

        Returns:
            (date × ticker) 롤링 베타 Panel.

        Raises:
            MissingDataError: 컨텍스트에 벤치마크 수익률이 없을 때.
            TypeError: 벤치마크 수익률이 날짜 인덱스 시리즈가 아닐 때.
        """
        panel = _require_daily(self.child, ctx, "beta")
        stock = panel.data
        mkt = _benchmark_series(ctx, self.benchmark, stock.index).to_numpy(dtype="float64")
        both = stock.notna().to_numpy() & ~np.isnan(mkt)[:, None]
        stock_c = stock.where(both)
        market_c = pd.DataFrame(
            np.where(both, mkt[:, None], np.nan), index=stock.index, columns=stock.columns
        )
        min_p = max(20, self.days // 2)
        cov = stock_c.rolling(self.days, min_periods=min_p).cov(market_c, pairwise=False)
        var = market_c.rolling(self.days, min_periods=min_p).var()
        return panel.with_data(cov / var.where(var > 0))

    def describe(self) -> str:
        """사람이 읽는 표현식 문자열을 만든다.

        Returns:
            `beta<days>(<child>)` 꼴의 문자열.
        """
        return f"beta{self.days}({self.child.describe()})"


def _benchmark_series(ctx: PanelContext, name: str, index: pd.Index) -> pd.Series:
    """컨텍스트 메타에서 벤치마크 수익률을 꺼내 패널 날짜에 맞춘다.

    Args:
        ctx: 평가 컨텍스트. `ctx.meta[name]` 에 일별 시장수익률 시리즈가 있어야 한다.
        name: `ctx.meta` 키.
        index: 맞출 날짜 인덱스 (패널의 date 축).

    Returns:
        `index` 로 reindex 한 일별 벤치마크 수익률 (없는 날은 NaN).

    Raises:
        MissingDataError: `ctx.meta` 에 `name` 이 없을 때 (다른 필드 결측과 같은 예외 —
            `KeyError` 의 하위 클래스라 예전 호출자도 그대로 잡힌다).
        TypeError: 시리즈의 인덱스가 날짜가 아닐 때 (ticker 인덱스 meta 를 잘못 가리킨 경우).
    """
    series = ctx.meta.get(name)
    if series is None:
        raise MissingDataError(
            f"벤치마크 수익률 '{name}' 이(가) 컨텍스트에 없습니다. "
            f"PanelContext.meta['{name}'] 에 일별 시장수익률 시리즈를 넣으세요."
        )
    if not isinstance(series.index, pd.DatetimeIndex):
        raise TypeError(
            f"meta['{name}'] 는 날짜 인덱스 시리즈여야 합니다 "
            f"(받은 인덱스: {type(series.index).__name__})"
        )
    return series.reindex(index)


BETA_252 = factor(
    "BETA",
    Beta(_RET, 252),
    category="price",
    label="베타",
    direction=-1,
    requires=_SEP,
    notes="저베타 이상현상",
)
BETA_60 = factor(
    "BETA_60D", Beta(_RET, 60), category="price", label="베타 (60일)", direction=-1, requires=_SEP
)
ABS_BETA_252 = factor(
    "ABS_BETA",
    abs(Beta(_RET, 252)),
    category="price",
    label="절대값 베타",
    direction=-1,
    requires=_SEP,
    notes="0 에 가까울수록 시장중립",
)
ABS_BETA_60 = factor(
    "ABS_BETA_60D",
    abs(Beta(_RET, 60)),
    category="price",
    label="절대값 베타 (60일)",
    direction=-1,
    requires=_SEP,
)

# ------------------------------------------------------------------ 거래대금 회전율

TURNOVER = factor(
    "TURNOVER",
    (F.volume * F.close).ma(20) / F.mcap,
    category="price",
    label="거래대금 회전율",
    direction=-1,
    requires=_SEP,
    notes="저회전율 프리미엄(유동성 프리미엄). 유동성 필터와 역할이 다름 — "
    "필터는 체결 가능성, 이 팩터는 초과수익 원천",
)
