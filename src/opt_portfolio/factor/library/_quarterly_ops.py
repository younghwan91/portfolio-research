"""분기 그리드 전용 연산 — 일별 노드(`Rolling`·`Shift`)와 그리드가 다르다.

분기 연산은 행 단위(`shift`·`rolling`)로 돈다. 스토어의 분기 피벗은 고른 티커가 전부
결측인 calendardate 행을 버리므로, 좁은 티커 컨텍스트에서는 "한 행 전"이 "한 분기 전"이
아닐 수 있다(리뷰 QO-3). 여기 노드들은 빠진 분기말을 채운 연속 분기 위에서 계산한 뒤
원래 행으로 되돌린다. 인덱스가 이미 연속이면 값은 예전과 비트 단위로 같다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, get_args

import numpy as np
import pandas as pd

from opt_portfolio.factor.dsl.context import PanelContext
from opt_portfolio.factor.dsl.expr import Expr, Panel, _require_quarterly

logger = logging.getLogger(__name__)

#: 분기 롤링 집계 이름. 일별 `Rolling.how` 와 같은 집합이다.
QuarterlyHow = Literal["mean", "std", "sum", "min", "max"]
_QUARTERLY_HOWS: tuple[str, ...] = get_args(QuarterlyHow)

#: 분기 롤링 최소 관측 수의 하한. 분기 표본이 적어 일별(2)보다 높게 둔다.
MIN_QUARTERLY_OBS = 4


def _on_contiguous_quarters(
    data: pd.DataFrame, op: Callable[[pd.DataFrame], pd.DataFrame], name: str
) -> pd.DataFrame:
    """빠진 분기말 행을 채운 연속 분기 위에서 행 연산을 하고 원래 행으로 되돌린다.

    Args:
        data: (calendardate × ticker) 분기 프레임.
        op: 행 단위 연산 (shift·rolling).
        name: 로그에 남길 연산 이름.

    Returns:
        data 와 같은 인덱스·열의 결과. 인덱스가 이미 연속 분기말이면 `op(data)` 그대로다.
        분기말이 아닌 날짜가 섞여 있으면 연속성을 판정할 수 없어 경고를 남기고 행 단위로
        계산한다.
    """
    index = data.index
    if len(index) < 2 or not isinstance(index, pd.DatetimeIndex):
        return op(data)
    full = pd.date_range(index.min(), index.max(), freq="QE")
    if not bool(index.isin(full).all()):
        logger.warning(
            "%s: 분기 인덱스에 분기말이 아닌 날짜가 있어 행 단위로 계산합니다 "
            "(행 하나가 한 분기라는 가정을 확인할 수 없음)",
            name,
        )
        return op(data)
    if len(full) == len(index):
        return op(data)
    logger.warning(
        "%s: 분기 인덱스에 빠진 분기말 %d개 — 연속 분기로 펼쳐 계산합니다 (%s ~ %s)",
        name,
        len(full) - len(index),
        index.min().date(),
        index.max().date(),
    )
    return op(data.reindex(full)).reindex(index)


@dataclass(frozen=True)
class QuarterlyLag(Expr):
    """분기 그리드의 n분기 전 값. 빠진 분기 행이 있어도 달력상 n분기 전을 가리킨다.

    `Expr.lag` 는 그리드를 가리지 않는 행 이동이라 분기 행이 빠지면 조용히 더 먼 분기를
    가리킨다(QO-3). 이 노드는 분기 그리드만 받고 연속 분기 위에서 민다.

    Attributes:
        child: 분기 그리드 표현식.
        periods: 미는 분기 수.
    """

    child: Expr
    periods: int

    def eval(self, ctx: PanelContext) -> Panel:
        """자식 값을 periods 분기 민다. 공시일(avail)은 현재 행 그대로다.

        Args:
            ctx: 필드·메타를 공급하는 평가 컨텍스트.

        Returns:
            같은 그리드·공시일의 (date × ticker) Panel.

        Raises:
            GridError: 자식 표현식이 분기 그리드가 아닐 때.
        """
        panel = _require_quarterly(self.child, ctx, "quarterly_lag")
        periods = self.periods
        shifted = _on_contiguous_quarters(
            panel.data, lambda data: data.shift(periods), self.describe()
        )
        return panel.with_data(shifted)

    def describe(self) -> str:
        """사람이 읽는 표현식 문자열을 만든다.

        Returns:
            `q_lag(<child>, <periods>)` 꼴의 문자열.
        """
        return f"q_lag({self.child.describe()}, {self.periods})"


@dataclass(frozen=True)
class QuarterlyRolling(Expr):
    """분기 그리드에서의 롤링 통계. 일별 그리드로 호출하면 즉시 에러.

    잘못된 창·집계 이름은 평가 시점이 아니라 생성 시점에 막는다(QO-1·QO-2).

    Attributes:
        child: 롤링을 걸 분기 그리드 표현식.
        window: 롤링 창 길이 (분기 수, `MIN_QUARTERLY_OBS` 이상).
            최소 관측 수는 `max(MIN_QUARTERLY_OBS, window // 2)`.
        how: 집계 이름 — "mean"/"std"/"sum"/"min"/"max".
    """

    child: Expr
    window: int
    how: QuarterlyHow

    def __post_init__(self) -> None:
        """창 길이와 집계 이름을 검사한다.

        Raises:
            ValueError: window 가 `MIN_QUARTERLY_OBS` 보다 작거나(최소 관측 수가 창보다
                커져 pandas 가 평가 시점에 실패한다) how 가 알 수 없는 이름일 때.
        """
        if self.window < MIN_QUARTERLY_OBS:
            raise ValueError(
                f"분기 롤링 창은 {MIN_QUARTERLY_OBS}분기 이상이어야 합니다: {self.window}"
            )
        if self.how not in _QUARTERLY_HOWS:
            raise ValueError(
                f"알 수 없는 분기 롤링 집계: {self.how!r} (가능한 값: {_QUARTERLY_HOWS})"
            )

    def eval(self, ctx: PanelContext) -> Panel:
        """자식 표현식을 평가하고 종목별로 분기 롤링 통계를 계산한다.

        Args:
            ctx: 필드·메타를 공급하는 평가 컨텍스트.

        Returns:
            같은 그리드·공시일(avail)을 유지한 (date × ticker) 롤링 통계 Panel.

        Raises:
            GridError: 자식 표현식이 분기 그리드가 아닐 때.
        """
        panel = _require_quarterly(self.child, ctx, f"quarterly_rolling_{self.how}")
        window, how = self.window, self.how
        min_periods = max(MIN_QUARTERLY_OBS, window // 2)

        def roll(data: pd.DataFrame) -> pd.DataFrame:
            out: pd.DataFrame = getattr(data.rolling(window, min_periods=min_periods), how)()
            return out

        return panel.with_data(_on_contiguous_quarters(panel.data, roll, self.describe()))

    def describe(self) -> str:
        """사람이 읽는 표현식 문자열을 만든다.

        Returns:
            `q_<how><window>(<child>)` 꼴의 문자열.
        """
        return f"q_{self.how}{self.window}({self.child.describe()})"


@dataclass(frozen=True)
class FillZeroAfterFirst(Expr):
    """종목의 첫 관측 분기 이후 결측을 0 으로 채운다 — '사건이 없던 분기' 를 표현한다.

    내부자 거래(SF2)처럼 사건이 있을 때만 행이 생기는 플로우는 거래가 없던 분기가 결측으로
    남는다. 그대로 `ttm()` 을 걸면 4분기 중 하나만 비어도 NaN 이다(FP-1). 첫 관측 전은
    그 종목이 소스에 잡히는지 알 수 없으므로 결측으로 둔다.

    채운 칸의 공시일(avail)은 `분기말 + known_after_days` 다 — 그 분기에 사건이 없었다는
    사실은 분기가 끝나야 확정된다. 다른 분기 필드와 섞으면 늦은 쪽 공시일을 따른다.

    Attributes:
        child: 분기 그리드 플로우 표현식.
        known_after_days: 빈 분기가 '사건 없음' 으로 확정되는 분기말 이후 일수. 기본 3 은
            SF2 분기 집계의 datekey 규약(`sharadar._aggregate_insiders`: 분기말 + 3일)과 같다.
    """

    child: Expr
    known_after_days: int = 3

    def eval(self, ctx: PanelContext) -> Panel:
        """첫 관측 이후의 결측만 0 으로 바꾸고 그 칸의 공시일을 채운다.

        Args:
            ctx: 필드·메타를 공급하는 평가 컨텍스트.

        Returns:
            같은 그리드의 (date × ticker) Panel. 자식에 공시일이 없으면 공시일도 없다.

        Raises:
            GridError: 자식 표현식이 분기 그리드가 아닐 때.
        """
        panel = _require_quarterly(self.child, ctx, "fill_zero_after_first")
        data = panel.data
        seen = data.notna().cumsum() > 0
        out = data.fillna(0.0).where(seen)
        source_avail = panel.avail
        if source_avail is None:
            return panel.with_data(out)
        filled = seen & data.isna()
        known = pd.DatetimeIndex(data.index) + pd.Timedelta(days=self.known_after_days)
        known_frame = pd.DataFrame(
            np.repeat(known.to_numpy()[:, None], len(data.columns), axis=1),
            index=data.index,
            columns=data.columns,
        )
        avail = source_avail.reindex(index=data.index, columns=data.columns)
        return Panel(out, panel.grid, avail.where(avail.notna() | ~filled, known_frame))

    def describe(self) -> str:
        """사람이 읽는 표현식 문자열을 만든다.

        Returns:
            `zero_after_first(<child>)` 꼴의 문자열.
        """
        return f"zero_after_first({self.child.describe()})"


def quarterly_rolling_std(expr: Expr, window: int) -> Expr:
    """분기 그리드 롤링 표준편차 노드를 만든다.

    Args:
        expr: 분기 그리드 표현식.
        window: 롤링 창 길이 (분기 수).

    Returns:
        `QuarterlyRolling(how="std")` 표현식.
    """
    return QuarterlyRolling(expr, window=window, how="std")


def avg_balance(expr: Expr) -> Expr:
    """기초·기말 평균 = (전분기 + 당분기) / 2.

    벤더가 주는 `equityavg`/`assetsavg`/`invcapavg` 컬럼은 ARQ(as-reported
    분기) 차원에서 전부 null 이다 — 실데이터 적재에서 확인(2026-08-05).
    ROE·ROA·ROIC 의 분모는 정의상 기간 평균이므로 스톡 계열에서 직접
    계산한다. 벤더가 채워주든 말든 결과가 같고, 계산식이 코드에 드러난다.

    전분기 값은 `QuarterlyLag` 로 읽는다 — 분기 행이 빠진 컨텍스트에서도 달력상 직전
    분기이고, 일별 표현식에 걸면 "전일·당일 평균" 대신 `GridError` 가 난다(QO-3).

    Args:
        expr: 분기 그리드의 스톡(잔액) 표현식 (예: `F.assets`).

    Returns:
        `(expr + q_lag(expr, 1)) / 2` 표현식.
    """
    return (expr + QuarterlyLag(expr, 1)) / 2.0
