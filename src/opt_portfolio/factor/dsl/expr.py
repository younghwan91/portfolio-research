"""
팩터 표현식 트리 (Factor DSL)

150개 팩터를 150개 함수로 구현하지 않기 위한 선언적 표현식 레이어.
팩터를 `mcap / netinc` 처럼 선언하면, TTM/QoQ/YoY/가속 파생형은
트랜스폼 체이닝으로 자동 생성된다.

퀀트 관점:
- 재무 데이터는 분기 그리드, 가격 데이터는 일별 그리드에 산다.
  두 그리드를 섞는 순간 look-ahead 가 발생하므로 Panel 이 grid 를 들고 다니며
  혼합 연산 시 PIT 맵을 통해서만 분기→일별로 승격된다.
- .ttm()/.qoq()/.yoy() 는 분기 그리드에서만 정의된다 (일별에서 호출 시 즉시 에러).
  일별 forward-fill 된 값에 QoQ 를 걸면 조용히 0 이 나오는 버그가 흔하다.
- 횡단면 연산(winsor·zscore·rank·neutralize)은 종목을 섞으므로 언제나 일별 행에서 돈다.
  분기 자식은 먼저 공시일로 승격된다 — 결과는 일별 그리드이고, 그 뒤에 분기 전용
  트랜스폼(ttm 등)을 걸면 GridError 가 난다.
- 분기 그리드의 행 이동(ttm·qoq·yoy·accel·lag)은 **달력 분기** 단위다. 스토어 피벗은 고른
  티커가 전부 결측인 calendardate 행을 버리므로 "한 행 전" 이 "한 분기 전" 이 아닐 수 있다.
  빠진 분기말을 채운 연속 분기 위에서 계산한 뒤 원래 행으로 되돌린다
  (`_on_contiguous_quarters`, 리뷰 QO-3 — 이슈 #120).
"""

from __future__ import annotations

import logging
import operator
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

import numpy as np
import pandas as pd

if TYPE_CHECKING:
    from opt_portfolio.factor.dsl.context import PanelContext

logger = logging.getLogger(__name__)

Grid = Literal["quarterly", "daily"]

#: 0 나눗셈 가드 (`_safe_div`): 분모 절대값이 이 값 이하면 NaN. 달러 단위에서는 사실상
#: "정확히 0" 검사다 — 0 근처 분모의 폭발은 막지 못한다. 성장률의 폭발은
#: `_GROWTH_DENOM_REL` 이 따로 막는다(리뷰 EXP-7·GR-2).
_DENOM_ZERO_FLOOR = 1e-9

#: 성장률 상대 분모 가드 (`Growth.scale`): 분모 절대값이 규모 기준(보통 매출)의 이 비율
#: 미만이면 NaN. `01-factor-spec.md` §5 의 "매출액의 0.1%". 전년 순이익이 우연히 0 에
#: 가까운 종목이 성장률 상단을 채우는 것을 막는다.
_GROWTH_DENOM_REL = 1e-3

#: 중립화 키 → 실제로 읽는 컨텍스트 필드 (`Neutralize._implicit_fields`). 여기 없는 키는
#: 이름 그대로 읽는다 ("beta" 는 일별 `beta`, 범주형 키는 meta). `PanelContext.design_matrix`
#: 와 맞춰 둔다.
_NEUTRALIZE_SOURCES = {"size": "mcap"}


@dataclass(frozen=True)
class Panel:
    """평가 결과 — (date × ticker) 와이드 프레임 + 소속 그리드.

    분기 그리드 패널은 `avail`(셀별 공시일)을 함께 실어 나른다.
    소스마다 공시 지연이 다르므로 (SF1 실적공시 vs 13F +45일),
    혼합 소스 표현식의 공시일은 BinOp 에서 element-wise max 로 전파된다 —
    가장 늦게 공시된 피연산자가 전체 표현식의 가용 시점을 결정한다.

    트랜스폼(TTM/Growth/Shift)은 avail 을 그대로 보존한다. 과거 분기를
    참조하지만 datekey 는 종목 내에서 단조증가하므로 현재 행의 공시일이
    곧 전체 윈도의 최댓값이다 (`PITStore._load_quarterly` 가 최초 공시로
    dedup 하고, 뒤 분기보다 늦게 공시된 분기를 빼서 보장한다).

    Attributes:
        data: (date × ticker) 값 프레임. 분기 그리드면 date 는 calendardate.
        grid: 소속 그리드 — "quarterly" 또는 "daily".
        avail: data 와 같은 모양의 셀별 공시일(datekey). 일별 그리드면 보통 None.
    """

    data: pd.DataFrame
    grid: Grid
    avail: pd.DataFrame | None = None

    def with_data(self, data: pd.DataFrame) -> Panel:
        """grid·avail 은 그대로 두고 값 프레임만 바꾼 새 Panel.

        Args:
            data: 새 (date × ticker) 값 프레임.

        Returns:
            같은 grid·avail 을 가진 새 Panel.
        """
        return Panel(data=data, grid=self.grid, avail=self.avail)


def _on_contiguous_quarters(
    data: pd.DataFrame, op: Callable[[pd.DataFrame], pd.DataFrame], name: str
) -> pd.DataFrame:
    """빠진 분기말 행을 채운 연속 분기 위에서 행 연산을 하고 원래 행으로 되돌린다.

    분기 연산(`shift`·`rolling`)은 행 단위로 돈다. 스토어의 분기 피벗은 고른 티커가 전부
    결측인 calendardate 행을 버리므로, 좁은 티커 컨텍스트에서는 "한 행 전" 이 "한 분기
    전" 이 아닐 수 있다(리뷰 QO-3). DSL 노드(`TTM`·`Growth`·`Diff`·`Shift`)와 라이브러리
    분기 노드(`library._quarterly_ops`)가 이 함수 하나를 같이 쓴다.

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


def _shift_rows(data: pd.DataFrame, periods: int, grid: Grid, name: str) -> pd.DataFrame:
    """그리드 단위로 periods 만큼 민다 — 분기는 달력 분기, 일별은 행(거래일).

    Args:
        data: (date × ticker) 프레임.
        periods: 미는 간격 (0 이상).
        grid: data 의 그리드.
        name: 분기 인덱스에 빈 분기가 있을 때 로그에 남길 연산 이름.

    Returns:
        data 와 같은 인덱스·열의 이동 결과. 분기 그리드에서 periods 분기 전 행이 없으면
        NaN 이다 — 더 먼 분기 값을 대신 쓰지 않는다(QO-3).
    """
    if grid != "quarterly":
        return data.shift(periods)
    return _on_contiguous_quarters(data, lambda frame: frame.shift(periods), name)


def _merge_avail(a: pd.DataFrame | None, b: pd.DataFrame | None) -> pd.DataFrame | None:
    """두 공시일 프레임의 element-wise max. NaT 는 관측된 쪽으로 대체.

    Args:
        a: 왼쪽 피연산자의 공시일 프레임. None 이면 b 를 그대로 돌려준다.
        b: 오른쪽 피연산자의 공시일 프레임. None 이면 a 를 그대로 돌려준다.

    Returns:
        outer join 으로 맞춘 셀별 늦은 공시일(datetime64[ns]). 둘 다 None 이면 None,
        같은 프레임 객체면 그 객체 그대로(자기 자신과의 max 는 자기 자신이다).
    """
    if a is None:
        return b
    if b is None or a is b:
        return a
    a, b = a.align(b, join="outer")
    av = a.to_numpy(dtype="datetime64[ns]")
    bv = b.to_numpy(dtype="datetime64[ns]")
    merged = np.where(np.isnat(av), bv, np.where(np.isnat(bv), av, np.maximum(av, bv)))
    return pd.DataFrame(merged, index=a.index, columns=a.columns)


class Expr(ABC):
    """팩터 표현식 트리 노드.

    산술 연산자(+ − × ÷, 단항 −, abs)는 `BinOp`/`UnaryOp` 노드를 만들고,
    트랜스폼 메서드(ttm·yoy·mom·zscore …)는 해당 노드로 감싼 새 표현식을 돌려준다.
    노드는 평가 전까지 데이터를 만지지 않는다.
    """

    # ------------------------------------------------------------------ 평가
    @abstractmethod
    def eval(self, ctx: PanelContext) -> Panel:
        """표현식을 평가해 Panel 을 반환한다.

        Args:
            ctx: 데이터와 PIT 승격을 제공하는 평가 컨텍스트.

        Returns:
            평가 결과 Panel.
        """

    @abstractmethod
    def describe(self) -> str:
        """사람이 읽는 표현식 문자열 (레지스트리 문서화용).

        Returns:
            표현식 문자열.
        """

    # ------------------------------------------------------------ 필드 수집
    def required_fields(self) -> frozenset[str] | None:
        """평가할 때 컨텍스트에서 읽는 필드 이름들 (분기·일별·메타 구분 없이).

        `PITStore.build_context(quarterly_fields=...)` 에 넘겨 쓰는 분기 필드만 싣는다
        (감사 B-9). 그래서 분기 필드에 대해서는 실제로 읽는 이름과 같거나 그보다 넓어야
        한다 — 빠진 분기 필드는 평가 때 `MissingDataError` 가 된다. 일별·메타 이름은
        `ctx.field`·그룹 키·중립화 통제변수로 읽는 것만 담는다 (노드가 `ctx.meta` 를 직접
        여는 경우, 예컨대 베타의 `benchmark_return` 은 빠진다 — 스토어는 그것들을 거르지
        않는다).

        기본 구현은 데이터클래스 노드의 속성 중 표현식(또는 표현식 튜플·리스트)을 따라
        내려가 자식 결과를 합치고, 노드가 직접 읽는 이름(`_implicit_fields`)을 더한다.
        데이터클래스가 아닌 노드는 무엇을 읽는지 알 수 없으므로 None 이다. 분기 필드를
        자식 표현식이 아닌 경로로 읽는 노드는 `_implicit_fields` 를 덮어써야 한다 —
        `tests/factor/test_context_fields.py` 가 등록된 전 팩터로 이를 검사한다.

        Returns:
            필드 이름 집합. 하나라도 알 수 없는 노드가 있으면 None (호출자는 전 필드를
            싣는다 — 메모리보다 정확성이 먼저다).
        """
        attrs = getattr(self, "__dataclass_fields__", None)
        if attrs is None:
            return None
        found = set(self._implicit_fields())
        for attr in attrs:
            for child in _child_exprs(getattr(self, attr)):
                names = child.required_fields()
                if names is None:
                    return None
                found |= names
        return frozenset(found)

    def _implicit_fields(self) -> frozenset[str]:
        """자식 표현식을 거치지 않고 이 노드가 컨텍스트에서 직접 읽는 이름.

        Returns:
            기본은 빈 집합. 그룹 키·중립화 통제변수를 읽는 노드가 덮어쓴다.
        """
        return frozenset()

    # ------------------------------------------------------- 산술 연산자 오버로딩
    def __add__(self, other: Expr | float) -> Expr:
        """`self + other` 노드.

        Args:
            other: 오른쪽 피연산자. 숫자는 `Const` 로 감싼다.

        Returns:
            덧셈 `BinOp`.
        """
        return BinOp(self, _lift(other), operator.add, "+")

    def __radd__(self, other: Expr | float) -> Expr:
        """`other + self` 노드.

        Args:
            other: 왼쪽 피연산자. 숫자는 `Const` 로 감싼다.

        Returns:
            덧셈 `BinOp`.
        """
        return BinOp(_lift(other), self, operator.add, "+")

    def __sub__(self, other: Expr | float) -> Expr:
        """`self - other` 노드.

        Args:
            other: 오른쪽 피연산자. 숫자는 `Const` 로 감싼다.

        Returns:
            뺄셈 `BinOp`.
        """
        return BinOp(self, _lift(other), operator.sub, "-")

    def __rsub__(self, other: Expr | float) -> Expr:
        """`other - self` 노드.

        Args:
            other: 왼쪽 피연산자. 숫자는 `Const` 로 감싼다.

        Returns:
            뺄셈 `BinOp`.
        """
        return BinOp(_lift(other), self, operator.sub, "-")

    def __mul__(self, other: Expr | float) -> Expr:
        """`self * other` 노드.

        Args:
            other: 오른쪽 피연산자. 숫자는 `Const` 로 감싼다.

        Returns:
            곱셈 `BinOp`.
        """
        return BinOp(self, _lift(other), operator.mul, "*")

    def __rmul__(self, other: Expr | float) -> Expr:
        """`other * self` 노드.

        Args:
            other: 왼쪽 피연산자. 숫자는 `Const` 로 감싼다.

        Returns:
            곱셈 `BinOp`.
        """
        return BinOp(_lift(other), self, operator.mul, "*")

    def __truediv__(self, other: Expr | float) -> Expr:
        """`self / other` 노드. 0 나눗셈은 NaN (`_safe_div`).

        Args:
            other: 분모. 숫자는 `Const` 로 감싼다.

        Returns:
            나눗셈 `BinOp`.
        """
        return BinOp(self, _lift(other), _safe_div, "/")

    def __rtruediv__(self, other: Expr | float) -> Expr:
        """`other / self` 노드. 0 나눗셈은 NaN (`_safe_div`).

        Args:
            other: 분자. 숫자는 `Const` 로 감싼다.

        Returns:
            나눗셈 `BinOp`.
        """
        return BinOp(_lift(other), self, _safe_div, "/")

    def __neg__(self) -> Expr:
        """부호 반전 노드.

        Returns:
            값마다 −x 를 취하는 `UnaryOp`.
        """
        return UnaryOp(self, lambda df: -df, "neg")

    def __abs__(self) -> Expr:
        """절대값 노드.

        Returns:
            값마다 |x| 를 취하는 `UnaryOp`.
        """
        return UnaryOp(self, lambda df: df.abs(), "abs")

    # -------------------------------------------------- 재무 트랜스폼 (분기 그리드)
    def ttm(self) -> Expr:
        """직전 4개 분기 합. 스톡 항목은 최신값을 그대로 쓴다.

        Returns:
            `TTM` 노드.
        """
        return TTM(self)

    def qoq(self, scale: Expr | None = None) -> Expr:
        """전분기 대비 증감률.

        Args:
            scale: 상대 분모 가드의 규모 기준(같은 단위의 분기 표현식, 보통 매출).
                None 이면 0 나눗셈 가드만 건다. `Growth` 참조.

        Returns:
            periods=1 `Growth` 노드.
        """
        return Growth(self, periods=1, label="qoq", scale=scale)

    def yoy(self, scale: Expr | None = None) -> Expr:
        """전년동기 대비 증감률.

        Args:
            scale: 상대 분모 가드의 규모 기준(같은 단위의 분기 표현식, 보통 매출).
                None 이면 0 나눗셈 가드만 건다. `Growth` 참조.

        Returns:
            periods=4 `Growth` 노드.
        """
        return Growth(self, periods=4, label="yoy", scale=scale)

    def accel(self, periods: int = 4) -> Expr:
        """성장률의 차분 = 2차 미분. 성장률 팩터 위에만 의미가 있다.

        Args:
            periods: 차분 간격(행 수, 0 이상). 분기 성장률 위면 분기 수다. 기본 4.

        Returns:
            `Diff` 노드.
        """
        return Diff(self, periods=periods, label="accel")

    def lag(self, periods: int) -> Expr:
        """값을 periods 만큼 뒤로 민다 (분기 그리드면 달력 분기, 일별이면 거래일 행).

        Args:
            periods: 미는 행 수 (0 이상 — 음수는 미래 행을 당겨 온다).

        Returns:
            `Shift` 노드.

        Raises:
            ValueError: periods 가 음수일 때.
        """
        return Shift(self, periods)

    # ------------------------------------------------------ 가격 트랜스폼 (일별)
    def mom(self, days: int, skip: int = 0) -> Expr:
        """days 영업일 모멘텀. skip>0 이면 직전 skip 일을 제외한다.

        정통 12-1 모멘텀은 mom(252, skip=21).

        Args:
            days: 시작점까지의 거리(영업일, 0 이상).
            skip: 끝점을 최근에서 뒤로 미는 영업일 수(0 이상). 0 이면 당일까지.

        Returns:
            `Momentum` 노드.

        Raises:
            ValueError: days 나 skip 이 음수일 때 (미래 행을 당겨 온다).
        """
        return Momentum(self, days=days, skip=skip)

    def ma(self, days: int) -> Expr:
        """days 영업일 이동평균.

        Args:
            days: 윈도 길이(영업일). 최소 관측 max(2, days // 2).

        Returns:
            how="mean" `Rolling` 노드.
        """
        return Rolling(self, days=days, how="mean")

    def rolling_std(self, days: int) -> Expr:
        """days 영업일 이동 표준편차.

        Args:
            days: 윈도 길이(영업일). 최소 관측 max(2, days // 2).

        Returns:
            how="std" `Rolling` 노드.
        """
        return Rolling(self, days=days, how="std")

    def pct_change(self, days: int = 1) -> Expr:
        """days 거래일 전 대비 변화율 (일별 그리드 전용).

        Args:
            days: 비교 간격(거래일, 0 이상). 기본 1.

        Returns:
            `PctChange` 노드.
        """
        return PctChange(self, days=days)

    # ------------------------------------------- 횡단면 트랜스폼 (결과는 늘 일별 그리드)
    def winsor(self, p: float = 0.01) -> Expr:
        """횡단면 상하위 p% 클리핑.

        Args:
            p: 양쪽 꼬리 분위(0..0.5). 기본 0.01.

        Returns:
            how="winsor" `CrossSection` 노드.
        """
        return CrossSection(self, how="winsor", param=p)

    def zscore(self, by: str | None = None) -> Expr:
        """횡단면 표준화. by='sector' 면 섹터 내부에서 표준화.

        Args:
            by: 그룹 키(meta 필드명). None 이면 전체 횡단면.

        Returns:
            how="zscore" `CrossSection` 노드.
        """
        return CrossSection(self, how="zscore", group=by)

    def rank(self, by: str | None = None) -> Expr:
        """횡단면 백분위 랭킹 (0~1).

        Args:
            by: 그룹 키(meta 필드명). None 이면 전체 횡단면.

        Returns:
            how="rank" `CrossSection` 노드.
        """
        return CrossSection(self, how="rank", group=by)

    def neutralize(self, by: str | tuple[str, ...]) -> Expr:
        """섹터/사이즈 중립화. 지정 그룹에 대해 횡단면 회귀 후 잔차를 취한다.

        R&D 집약도처럼 섹터 편향이 심한 팩터에 필수.

        Args:
            by: 중립화 키 하나 또는 튜플. 범주형 meta 필드는 더미,
                "size" 는 로그 시총, "beta" 는 베타 통제변수가 된다.

        Returns:
            `Neutralize` 노드.
        """
        keys = (by,) if isinstance(by, str) else tuple(by)
        return Neutralize(self, keys=keys)


# --------------------------------------------------------------------- 리프 노드


@dataclass(frozen=True)
class Field(Expr):
    """소스 데이터 필드 참조. 그리드는 스키마 메타에서 결정된다.

    Attributes:
        name: 스키마에 등록된 필드명.
    """

    name: str

    def eval(self, ctx: PanelContext) -> Panel:
        """컨텍스트에서 필드를 꺼낸다.

        Args:
            ctx: 평가 컨텍스트.

        Returns:
            필드의 Panel (분기 필드면 소스별 공시일 포함).
        """
        return ctx.field(self.name)

    def required_fields(self) -> frozenset[str]:
        """이 리프가 읽는 필드 하나.

        Returns:
            `{name}`.
        """
        return frozenset({self.name})

    def describe(self) -> str:
        """필드명 그대로.

        Returns:
            필드명.
        """
        return self.name


@dataclass(frozen=True)
class Const(Expr):
    """상수 리프. 단독으로는 평가되지 않고 `BinOp` 에서 상대 모양으로 브로드캐스트된다.

    Attributes:
        value: 상수 값.
    """

    value: float

    def eval(self, ctx: PanelContext) -> Panel:
        """상수는 단독 평가를 거부한다.

        `BinOp` 의 한쪽 상수는 `_eval_pair` 가 흡수하므로, 여기까지 오는 것은 상수만으로 된
        표현식(`Const(1.0)`, `-Const(2.0)` 등)이다.

        Args:
            ctx: 평가 컨텍스트 (쓰지 않는다).

        Returns:
            반환하지 않는다 — 항상 예외를 던진다.

        Raises:
            ConstantExpressionError: 항상. 상수만으로 된 표현식은 팩터가 아니다.
        """
        raise ConstantExpressionError(self.value)

    def describe(self) -> str:
        """상수 값의 repr.

        Returns:
            `repr(value)`.
        """
        return repr(self.value)


@dataclass(frozen=True, eq=False)
class Given(Expr):
    """이미 평가된 Panel 을 그대로 내놓는 리프.

    기본 표현식을 한 번 평가해 둔 뒤 스코어링 꼬리(역수·윈저·중립화·부호)만 다시 거는
    용도다 (`FactorSpec.score_panel`). 프레임을 들고 있으므로 값 비교·해시는 하지 않는다
    (eq=False — 객체 동일성).

    Attributes:
        panel: 미리 평가해 둔 Panel.
    """

    panel: Panel

    def eval(self, ctx: PanelContext) -> Panel:
        """들고 있는 Panel 을 그대로 돌려준다.

        Args:
            ctx: 평가 컨텍스트 (쓰지 않는다).

        Returns:
            `panel` 그대로.
        """
        return self.panel

    def describe(self) -> str:
        """고정 문자열.

        Returns:
            "<given>".
        """
        return "<given>"


class ConstantExpressionError(ValueError):
    """상수만으로 된 표현식을 평가하려 했을 때.

    예전에는 내부 예외 `_ConstOnly("bare constant 1.0")` 가 그대로 올라와 무엇이 잘못됐는지
    알 수 없었다(리뷰 EXP-8).
    """

    def __init__(self, value: float | None = None) -> None:
        """사용자가 읽을 메시지와 상수 값을 남긴다.

        Args:
            value: 단독 평가하려던 상수 값. 두 피연산자가 모두 상수면 None.
        """
        what = "두 피연산자가 모두 상수인 표현식" if value is None else f"상수 {value!r} 단독"
        super().__init__(
            f"{what}은(는) 팩터가 아닙니다 — 종목·날짜별 값이 없습니다. "
            f"표현식에 필드(F.revenue 등)를 하나 이상 넣으세요."
        )
        self.value = value


def _child_exprs(value: object) -> list[Expr]:
    """노드 속성 값에서 자식 표현식을 꺼낸다 (`Expr.required_fields`).

    Args:
        value: 데이터클래스 노드의 속성 값.

    Returns:
        value 가 Expr 이면 `[value]`, 튜플·리스트·frozenset 이면 그 안의 Expr 들,
        그 밖에는 빈 리스트.
    """
    if isinstance(value, Expr):
        return [value]
    if isinstance(value, (tuple, list, frozenset)):
        return [item for item in value if isinstance(item, Expr)]
    return []


def _lift(x: Expr | float) -> Expr:
    """숫자를 `Const` 로 감싸 표현식으로 만든다.

    Args:
        x: 표현식 또는 숫자.

    Returns:
        x 가 Expr 이면 그대로, 아니면 `Const(float(x))`.
    """
    return x if isinstance(x, Expr) else Const(float(x))


def _check_non_negative(node: str, **steps: int) -> None:
    """행 이동 간격이 음수가 아닌지 확인한다.

    `shift(-1)` 은 다음 행을, 즉 미래 값을 현재 행으로 당겨 온다. 한 줄 오타로 look-ahead
    가 생기므로 노드를 만들 때 막는다(CLAUDE.md §3, 리뷰 EXP-4).

    Args:
        node: 오류 메시지에 쓸 노드 이름.
        **steps: {인자명: 간격}.

    Raises:
        ValueError: 간격 하나라도 음수일 때.
    """
    for name, value in steps.items():
        if value < 0:
            raise ValueError(
                f"{node} 의 {name}={value} 는 음수입니다 — 음수 이동은 미래 행을 당겨 와 "
                f"look-ahead 가 됩니다. 0 이상을 쓰세요."
            )


def _safe_div(a: pd.DataFrame, b: pd.DataFrame) -> pd.DataFrame:
    """0 나눗셈을 inf 가 아니라 NaN 으로 — inf 는 랭킹을 오염시킨다.

    Args:
        a: 분자 프레임.
        b: 분모 프레임. |b| <= `_DENOM_ZERO_FLOOR` 인 칸은 NaN 으로 본다.

    Returns:
        a / b. 분모가 0 이거나 결과가 ±inf 인 칸은 NaN.
    """
    with np.errstate(divide="ignore", invalid="ignore"):
        out = a / b.where(b.abs() > _DENOM_ZERO_FLOOR)
    return out.replace([np.inf, -np.inf], np.nan)


def _safe_inverse(b: pd.DataFrame) -> pd.DataFrame:
    """`_safe_div(1.0 로 채운 프레임, b)` 와 같은 값을 1.0 프레임 없이 낸다.

    IEEE 나눗셈 `1.0 / x` 는 분자가 배열이든 스칼라든 같은 값이다. 일별 전체 그리드에서
    역수를 취할 때 D×N 짜리 1.0 프레임을 만들지 않으려는 것뿐이다.

    Args:
        b: 분모 프레임. |b| <= `_DENOM_ZERO_FLOOR` 인 칸은 NaN 으로 본다.

    Returns:
        1 / b. 분모가 0 이거나 결과가 ±inf 인 칸은 NaN.
    """
    with np.errstate(divide="ignore", invalid="ignore"):
        out = 1.0 / b.where(b.abs() > _DENOM_ZERO_FLOOR)
    return out.replace([np.inf, -np.inf], np.nan)


# ------------------------------------------------------------------- 연산자 노드


@dataclass(frozen=True)
class BinOp(Expr):
    """이항 연산 노드. 그리드가 다르면 분기 쪽을 일별로 승격한 뒤 연산한다.

    Attributes:
        left: 왼쪽 피연산자.
        right: 오른쪽 피연산자.
        fn: 정렬된 두 프레임에 적용할 연산.
        symbol: describe 에 쓰는 연산자 기호.
    """

    left: Expr
    right: Expr
    fn: Callable[[pd.DataFrame, pd.DataFrame], pd.DataFrame]
    symbol: str

    def eval(self, ctx: PanelContext) -> Panel:
        """두 피연산자를 평가·정렬하고 fn 을 적용한다.

        Args:
            ctx: 평가 컨텍스트.

        Returns:
            연산 결과 Panel. 같은 분기 그리드면 공시일은 셀별 max,
            일별로 승격됐으면 avail 은 None.
        """
        aligned_l, aligned_r, grid, avail = _eval_aligned(self.left, self.right, ctx)
        return Panel(self.fn(aligned_l, aligned_r), grid, avail)

    def describe(self) -> str:
        """괄호로 감싼 중위 표기.

        Returns:
            "(left symbol right)".
        """
        return f"({self.left.describe()} {self.symbol} {self.right.describe()})"


@dataclass(frozen=True)
class UnaryOp(Expr):
    """단항 연산 노드. 그리드·공시일은 자식 그대로.

    Attributes:
        child: 피연산자.
        fn: 값 프레임에 적용할 연산.
        label: describe 에 쓰는 이름.
    """

    child: Expr
    fn: Callable[[pd.DataFrame], pd.DataFrame]
    label: str

    def eval(self, ctx: PanelContext) -> Panel:
        """자식을 평가하고 fn 을 적용한다.

        Args:
            ctx: 평가 컨텍스트.

        Returns:
            값만 바뀐 Panel.
        """
        panel = self.child.eval(ctx)
        return panel.with_data(self.fn(panel.data))

    def describe(self) -> str:
        """함수 호출 표기.

        Returns:
            "label(child)".
        """
        return f"{self.label}({self.child.describe()})"


@dataclass(frozen=True)
class Reciprocal(Expr):
    """역수 노드 `1 / child` — 배수형 팩터(`FactorSpec.invert`)를 수익률형으로 바꾼다.

    child 가 나눗셈 `num / den`(예: `mcap / netinc`)이면, `den == 0` 칸의 비율은 NaN 이지만
    역수 `den / num` 은 0 이다(순이익 0 → 이익수익률 0). 예전 `1.0 / (mcap / netinc)` 는 첫
    나눗셈에서 NaN 이 되어 그 종목을 점수에서 뺐다(리뷰 VP-4). 이 노드는 그 칸만
    `den / num` 으로 채우고 나머지 칸은 예전 식 `1.0 / (num / den)` 과 비트 단위로 같게
    둔다 — 모든 칸을 `den / num` 으로 다시 계산하면 반올림이 달라져 배수형 팩터 전부의
    값이 ulp 단위로 바뀐다.

    Attributes:
        child: 역수를 취할 표현식.
    """

    child: Expr

    def eval(self, ctx: PanelContext) -> Panel:
        """1 / child 를 계산한다.

        Args:
            ctx: 평가 컨텍스트.

        Returns:
            child 와 같은 그리드의 Panel. 0 이나 결측의 역수는 NaN, 단 child 가 나눗셈이고
            분모가 0(|den| <= `_DENOM_ZERO_FLOOR`)이며 분자가 0 이 아닌 유한값이면
            `den / num`(0 또는 그 근처).
        """
        child = self.child
        if not (isinstance(child, BinOp) and child.fn is _safe_div):
            panel = child.eval(ctx)
            return panel.with_data(_safe_inverse(panel.data))

        num, den, grid, avail = _eval_aligned(child.left, child.right, ctx)
        out = _safe_inverse(_safe_div(num, den))
        num_ok = np.isfinite(num) & (num.abs() > _DENOM_ZERO_FLOOR)
        zero_den = den.notna() & ~(den.abs() > _DENOM_ZERO_FLOOR)
        fill = num_ok & zero_den
        if bool(fill.to_numpy().any()):
            with np.errstate(divide="ignore", invalid="ignore"):
                out = out.mask(fill, den / num)
        return Panel(out, grid, avail)

    def describe(self) -> str:
        """예전 `1.0 / expr` 와 같은 표기.

        Returns:
            "(1.0 / child)".
        """
        return f"(1.0 / {self.child.describe()})"


def reciprocal(expr: Expr) -> Expr:
    """역수 표현식 `Reciprocal(expr)` 을 만든다 (`FactorSpec.scoring_expr` 의 invert).

    Args:
        expr: 역수를 취할 표현식.

    Returns:
        `Reciprocal` 노드.
    """
    return Reciprocal(expr)


def _eval_aligned(
    left: Expr, right: Expr, ctx: PanelContext
) -> tuple[pd.DataFrame, pd.DataFrame, Grid, pd.DataFrame | None]:
    """두 피연산자를 평가하고(상수는 브로드캐스트) 같은 그리드로 맞춘다.

    Args:
        left: 왼쪽 피연산자.
        right: 오른쪽 피연산자.
        ctx: 평가 컨텍스트.

    Returns:
        `_align` 과 같은 (왼쪽 프레임, 오른쪽 프레임, 결과 그리드, 결과 공시일).
    """
    lhs, rhs = _eval_pair(left, right, ctx)
    return _align(lhs, rhs, ctx)


def _eval_pair(left: Expr, right: Expr, ctx: PanelContext) -> tuple[Panel, Panel]:
    """한쪽이 상수면 다른 쪽 모양에 맞춰 브로드캐스트한다.

    Args:
        left: 왼쪽 피연산자.
        right: 오른쪽 피연산자.
        ctx: 평가 컨텍스트.

    Returns:
        (왼쪽 Panel, 오른쪽 Panel). 상수 쪽은 상대의 grid·avail 을 물려받는다.

    Raises:
        ConstantExpressionError: 두 피연산자가 모두 상수일 때 (`ValueError` 의 하위 클래스).
    """
    if isinstance(left, Const) and isinstance(right, Const):
        raise ConstantExpressionError()
    if isinstance(left, Const):
        rhs = right.eval(ctx)
        return Panel(_broadcast(left.value, rhs.data), rhs.grid, rhs.avail), rhs
    if isinstance(right, Const):
        lhs = left.eval(ctx)
        return lhs, Panel(_broadcast(right.value, lhs.data), lhs.grid, lhs.avail)
    return left.eval(ctx), right.eval(ctx)


def _broadcast(value: float, like: pd.DataFrame) -> pd.DataFrame:
    """상수를 주어진 프레임 모양으로 채운다.

    Args:
        value: 채울 상수.
        like: 인덱스·열을 빌려올 프레임.

    Returns:
        like 와 같은 인덱스·열에 value 를 채운 프레임.
    """
    return pd.DataFrame(value, index=like.index, columns=like.columns)


def _align(
    lhs: Panel, rhs: Panel, ctx: PanelContext
) -> tuple[pd.DataFrame, pd.DataFrame, Grid, pd.DataFrame | None]:
    """그리드가 다르면 분기 → 일별로 승격한다.

    승격은 해당 패널의 공시일(avail — 소스별로 다르고 BinOp 를 거치며
    max 로 합성된 값)을 통과하므로 미래 정보가 새지 않는다.

    Args:
        lhs: 왼쪽 Panel.
        rhs: 오른쪽 Panel.
        ctx: 승격(`to_daily`)을 수행할 평가 컨텍스트.

    Returns:
        (왼쪽 프레임, 오른쪽 프레임, 결과 그리드, 결과 공시일). 같은 그리드면
        outer join 이고 분기면 공시일을 셀별 max 로 합친다. 그리드가 다르면
        일별 쪽 인덱스·열에 맞추고 공시일은 None.
    """
    if lhs.grid == rhs.grid:
        left, right = lhs.data.align(rhs.data, join="outer")
        avail = _merge_avail(lhs.avail, rhs.avail) if lhs.grid == "quarterly" else None
        return left, right, lhs.grid, avail

    quarterly = lhs if lhs.grid == "quarterly" else rhs
    promoted = ctx.to_daily(quarterly.data, quarterly.avail)
    if lhs.grid == "quarterly":
        left, right = promoted.align(rhs.data, join="right")
        return left, right, "daily", None
    left, right = lhs.data.align(promoted, join="left")
    return left, right, "daily", None


# ------------------------------------------------------------- 재무 트랜스폼 노드


@dataclass(frozen=True)
class TTM(Expr):
    """직전 4개 분기 합.

    스톡 항목(자산·자본·차입금)은 합산이 의미 없으므로 최신값을 그대로 반환한다.
    이 구분을 스키마 메타(`kind`)에서 자동으로 읽어 처리한다 —
    총자산 TTM 을 4분기 합으로 계산하면 값이 4배가 되는 흔한 버그를 원천 차단.

    Attributes:
        child: 분기 그리드 표현식.
    """

    child: Expr

    def eval(self, ctx: PanelContext) -> Panel:
        """4분기 이동합(관측 4개 필수)을 계산한다. 단일 스톡 필드면 그대로.

        창은 달력 분기 4개다 — 분기 행이 빠졌으면 그 창은 관측 3개 이하라 NaN 이다.
        예전에는 행 4개를 더해 5분기 이상에 걸친 합을 TTM 으로 냈다(QO-3, 이슈 #120).

        Args:
            ctx: 평가 컨텍스트.

        Returns:
            분기 그리드 Panel. 공시일은 자식 그대로.
        """
        panel = _require_quarterly(self.child, ctx, "ttm()")
        if _is_stock(self.child, ctx):
            return panel
        summed = _on_contiguous_quarters(
            panel.data, lambda frame: frame.rolling(4, min_periods=4).sum(), self.describe()
        )
        return panel.with_data(summed)

    def describe(self) -> str:
        """함수 호출 표기.

        Returns:
            "ttm(child)".
        """
        return f"ttm({self.child.describe()})"


@dataclass(frozen=True)
class Growth(Expr):
    """성장률 = (x_t - x_{t-n}) / |x_{t-n}|

    분모에 abs() 를 쓰는 이유: 적자 축소(-100 → -50)를 성장으로 잡기 위함.
    abs() 없이 계산하면 부호가 뒤집혀 개선을 악화로 읽는다.

    분모가 0 근처면 성장률이 폭발한다. 0 나눗셈 가드(`_DENOM_ZERO_FLOOR`)는 달러 단위에서
    사실상 정확한 0 만 거르므로, `scale` 이 있으면 상대 가드를 더 건다(`01-factor-spec.md`
    §5, 리뷰 EXP-7·GR-2): 분모 `|x_{t-n}|` 가 규모 기준 `max(|s_t|, |s_{t-n}|)` 의
    `_GROWTH_DENOM_REL`(0.1%) 미만이면 NaN. 두 시점 중 큰 쪽을 쓰므로 매출 자체의
    성장률도 1,000배 이상 폭증한 칸은 NaN 이 된다. 규모 기준이 결측인 칸은 0 나눗셈 가드만
    받는다. 단위가 다른 항목(비율·주당 값)에는 scale 을 주지 않는다.

    Attributes:
        child: 분기 그리드 표현식.
        periods: 비교 간격(분기, 0 이상). qoq=1, yoy=4.
        label: describe 에 쓰는 이름.
        scale: 상대 분모 가드의 규모 기준 — child 와 같은 단위의 분기 그리드 표현식(보통
            매출). None 이면 상대 가드를 걸지 않는다.
    """

    child: Expr
    periods: int
    label: str
    scale: Expr | None = None

    def __post_init__(self) -> None:
        """음수 간격을 거부한다.

        Raises:
            ValueError: periods 가 음수일 때.
        """
        _check_non_negative(f"{self.label}()", periods=self.periods)

    def eval(self, ctx: PanelContext) -> Panel:
        """periods 분기 전 대비 성장률을 계산한다.

        비교 대상은 달력상 periods 분기 전이다 — 그 분기 행이 없으면 NaN 이다. 예전에는
        행 단위로 밀어 분기 행이 빠지면 더 먼 분기와 비교했다(QO-3, 이슈 #120). 규모 기준의
        과거 값도 scale 자신의 분기 인덱스에서 같은 방식으로 민다.

        Args:
            ctx: 평가 컨텍스트.

        Returns:
            분기 그리드 Panel. 분모가 0 이거나 규모 기준 대비 너무 작으면 NaN. scale 이
            있으면 공시일은 child 와 scale 의 셀별 max.

        Raises:
            GridError: child 나 scale 이 분기 그리드가 아닐 때.
        """
        panel = _require_quarterly(self.child, ctx, f"{self.label}()")
        cur = panel.data
        name = self.describe()
        prev = _shift_rows(cur, self.periods, "quarterly", name)
        denom = prev.abs()
        if self.scale is None:
            return panel.with_data(_safe_div(cur - prev, denom))

        scale = _require_quarterly(self.scale, ctx, f"{self.label}() scale")
        scale_abs = scale.data.abs()
        size = scale_abs.reindex(index=cur.index, columns=cur.columns)
        size_prev = _shift_rows(scale_abs, self.periods, "quarterly", name).reindex(
            index=cur.index, columns=cur.columns
        )
        reference = np.fmax(
            size.to_numpy(dtype="float64"),
            size_prev.to_numpy(dtype="float64"),
        )
        with np.errstate(invalid="ignore"):
            tiny = denom.to_numpy(dtype="float64") < _GROWTH_DENOM_REL * reference
        denom = denom.mask(tiny)
        return Panel(
            _safe_div(cur - prev, denom), "quarterly", _merge_avail(panel.avail, scale.avail)
        )

    def describe(self) -> str:
        """함수 호출 표기.

        Returns:
            "label(child)", scale 이 있으면 "label(child, scale=s)".
        """
        tail = f", scale={self.scale.describe()}" if self.scale is not None else ""
        return f"{self.label}({self.child.describe()}{tail})"


@dataclass(frozen=True)
class Diff(Expr):
    """n기 차분. 성장률 위에 걸면 '가속'이 된다.

    간격은 **그리드 단위**다 — 분기 그리드면 달력 분기(빠진 분기 행은 NaN, QO-3), 일별
    그리드면 거래일 행이다. 같은 `periods=4` 가 분기 자식에서는 1년, 일별 자식에서는
    4거래일이다(리뷰 EXP-5). 횡단면 연산(winsor·zscore·neutralize)은 결과를 일별로
    바꾸므로 그 위에 걸면 단위가 바뀐다 — `tests/factor/test_pit_tail.py` 의 등록 팩터
    가드가 그런 조합을 막는다.

    Attributes:
        child: 차분할 표현식 (그리드 무관).
        periods: 차분 간격(분기 그리드면 분기 수, 일별이면 행 수, 0 이상).
        label: describe 에 쓰는 이름.
    """

    child: Expr
    periods: int
    label: str

    def __post_init__(self) -> None:
        """음수 간격을 거부한다.

        Raises:
            ValueError: periods 가 음수일 때 (x_t − x_{t+n} 은 미래 값이다).
        """
        _check_non_negative(f"{self.label}()", periods=self.periods)

    def eval(self, ctx: PanelContext) -> Panel:
        """x_t − x_{t−periods} 를 계산한다 (분기 그리드면 달력 분기 기준).

        Args:
            ctx: 평가 컨텍스트.

        Returns:
            자식과 같은 그리드의 Panel.
        """
        panel = self.child.eval(ctx)
        prev = _shift_rows(panel.data, self.periods, panel.grid, self.describe())
        return panel.with_data(panel.data - prev)

    def describe(self) -> str:
        """함수 호출 표기.

        Returns:
            "label(child)".
        """
        return f"{self.label}({self.child.describe()})"


@dataclass(frozen=True)
class Shift(Expr):
    """값을 periods 행 뒤로 미는 노드 (`Expr.lag`).

    간격은 그리드 단위다 — 분기 그리드면 달력 분기(빠진 분기 행은 NaN, QO-3), 일별
    그리드면 거래일 행(`Diff` 참조).

    Attributes:
        child: 밀 표현식.
        periods: 미는 간격 (분기 그리드면 분기 수, 일별이면 행 수, 0 이상).
    """

    child: Expr
    periods: int

    def __post_init__(self) -> None:
        """음수 간격을 거부한다.

        Raises:
            ValueError: periods 가 음수일 때 (`lag(-1)` 은 다음 행, 즉 미래 값이다).
        """
        _check_non_negative("lag()", periods=self.periods)

    def eval(self, ctx: PanelContext) -> Panel:
        """자식 값을 periods 만큼 민다 (분기 그리드면 달력 분기).

        Args:
            ctx: 평가 컨텍스트.

        Returns:
            자식과 같은 그리드의 Panel. 공시일은 자식 그대로.
        """
        panel = self.child.eval(ctx)
        return panel.with_data(_shift_rows(panel.data, self.periods, panel.grid, self.describe()))

    def describe(self) -> str:
        """함수 호출 표기.

        Returns:
            "lag(child, periods)".
        """
        return f"lag({self.child.describe()}, {self.periods})"


# --------------------------------------------------------------- 가격 트랜스폼 노드


@dataclass(frozen=True)
class Momentum(Expr):
    """일별 모멘텀 x[t−skip] / x[t−days] − 1.

    Attributes:
        child: 일별 그리드 표현식 (보통 가격).
        days: 시작점까지의 거리(영업일, 0 이상).
        skip: 끝점까지의 거리(영업일, 0 이상).
    """

    child: Expr
    days: int
    skip: int

    def __post_init__(self) -> None:
        """음수 거리를 거부한다.

        Raises:
            ValueError: days 나 skip 이 음수일 때 (미래 가격을 당겨 온다).
        """
        _check_non_negative("mom()", days=self.days, skip=self.skip)

    def eval(self, ctx: PanelContext) -> Panel:
        """모멘텀을 계산한다.

        Args:
            ctx: 평가 컨텍스트.

        Returns:
            일별 그리드 Panel. 시작점이 0 근처면 NaN.
        """
        panel = _require_daily(self.child, ctx, "mom()")
        end = panel.data.shift(self.skip)
        start = panel.data.shift(self.days)
        return panel.with_data(_safe_div(end, start) - 1.0)

    def describe(self) -> str:
        """함수 호출 표기.

        Returns:
            "mom(child, days)" 또는 skip 이 있으면 "mom(child, days, skip=n)".
        """
        tail = f", skip={self.skip}" if self.skip else ""
        return f"mom({self.child.describe()}, {self.days}{tail})"


@dataclass(frozen=True)
class Rolling(Expr):
    """일별 이동 통계 노드.

    Attributes:
        child: 일별 그리드 표현식.
        days: 윈도 길이(영업일). 최소 관측은 max(2, days // 2).
        how: 집계 함수 이름 — "mean"/"std"/"sum"/"min"/"max".
    """

    child: Expr
    days: int
    how: Literal["mean", "std", "sum", "min", "max"]

    def eval(self, ctx: PanelContext) -> Panel:
        """이동 윈도 집계를 계산한다.

        Args:
            ctx: 평가 컨텍스트.

        Returns:
            일별 그리드 Panel.
        """
        panel = _require_daily(self.child, ctx, f"rolling {self.how}")
        roll = panel.data.rolling(self.days, min_periods=max(2, self.days // 2))
        return panel.with_data(getattr(roll, self.how)())

    def describe(self) -> str:
        """집계명+윈도 표기.

        Returns:
            "{how}{days}(child)" — 예: "mean20(close)".
        """
        return f"{self.how}{self.days}({self.child.describe()})"


@dataclass(frozen=True)
class PctChange(Expr):
    """days 거래일 전 대비 변화율 노드 — 일별 그리드 전용.

    분기 그리드에서는 거부한다(리뷰 EXP-5). 같은 `days` 가 분기에서는 분기 수가 되고,
    분모도 `Growth` 와 달리 부호가 있어 적자 축소를 악화로 읽는다 — 분기 성장률은
    `qoq()`/`yoy()` 를 쓴다.

    공백 규약(리뷰 EXP-6·PR-4·QL-4): 첫 관측과 마지막 관측 **사이**의 결측(거래정지 등)은
    마지막 관측값으로 이어 재개일에 누적 변화를 반영하고, 마지막 관측 뒤(상장폐지)는 NaN
    으로 둔다 — 엔진 수익률의 감사 1-13 규약과 같다. 예전에는 pandas 기본
    `fill_method="pad"`(폐기 예정)에 기대 마지막 관측 뒤에도 0 변화가 끝없이 이어졌고,
    pandas 가 기본값을 바꾸면 변동성·베타 팩터가 경고 없이 바뀔 수 있었다. 관측 구간
    안의 값은 예전과 비트 단위로 같다.

    Attributes:
        child: 일별 그리드 대상 표현식.
        days: 비교 간격(거래일, 0 이상).
    """

    child: Expr
    days: int

    def __post_init__(self) -> None:
        """음수 간격을 거부한다.

        Raises:
            ValueError: days 가 음수일 때 (미래 값 대비 변화율이 된다).
        """
        _check_non_negative("pct_change()", days=self.days)

    def eval(self, ctx: PanelContext) -> Panel:
        """관측 구간 안의 공백만 앞값으로 이은 뒤 `pct_change(days, fill_method=None)`.

        Args:
            ctx: 평가 컨텍스트.

        Returns:
            일별 그리드 Panel. 첫 관측 전과 마지막 관측 뒤는 NaN.

        Raises:
            GridError: 자식이 일별 그리드가 아닐 때.
        """
        panel = _require_daily(self.child, ctx, "pct_change()")
        data = panel.data
        inside = data.ffill().where(data.bfill().notna())
        return panel.with_data(inside.pct_change(self.days, fill_method=None))

    def describe(self) -> str:
        """함수 호출 표기.

        Returns:
            "pct{days}(child)".
        """
        return f"pct{self.days}({self.child.describe()})"


# ------------------------------------------------------------- 횡단면 트랜스폼 노드


@dataclass(frozen=True)
class CrossSection(Expr):
    """날짜별 횡단면 변환(윈저·표준화·랭킹) 노드. group 이 있으면 그룹 안에서.

    자식이 분기 그리드면 **먼저 공시일 기준으로 일별 승격한 뒤** 거래일 행마다 변환한다
    (`_as_of_daily`). 분기 행(calendardate)에서 돌리면 먼저 공시한 종목의 값이 늦게
    공시한 동종 업체의 같은 분기 값으로 만든 분위수·평균을 담은 채 일찍 노출된다
    (CLAUDE.md §3, 리뷰 QL-1).

    Attributes:
        child: 대상 표현식.
        how: "winsor"/"zscore"/"rank".
        param: winsor 의 꼬리 분위. 다른 연산에서는 쓰지 않는다.
        group: 그룹 키(meta 필드명). None 이면 전체 횡단면.
    """

    child: Expr
    how: Literal["winsor", "zscore", "rank"]
    param: float = 0.01
    group: str | None = None

    def eval(self, ctx: PanelContext) -> Panel:
        """횡단면 변환을 적용한다.

        Args:
            ctx: 평가 컨텍스트. group 이 있으면 그룹 라벨을 여기서 얻는다.

        Returns:
            일별 그리드 Panel (분기 자식은 승격된 뒤 변환된다).
        """
        panel = _as_of_daily(self.child.eval(ctx), ctx)
        groups = ctx.groups(self.group, panel) if self.group else None
        return panel.with_data(_apply_cross_section(panel.data, self.how, self.param, groups))

    def _implicit_fields(self) -> frozenset[str]:
        """그룹 키(meta 필드명).

        Returns:
            group 이 있으면 `{group}`, 없으면 빈 집합.
        """
        return frozenset({self.group}) if self.group else frozenset()

    def describe(self) -> str:
        """함수 호출 표기.

        Returns:
            "how(child)" 또는 그룹이 있으면 "how(child, by=group)".
        """
        tail = f", by={self.group}" if self.group else ""
        return f"{self.how}({self.child.describe()}{tail})"


@dataclass(frozen=True)
class Neutralize(Expr):
    """횡단면 회귀 잔차. 그룹 더미(섹터) + 연속 통제변수(로그 시총)를 지원한다.

    R&D/매출 같은 팩터는 중립화 없이는 '기술주 섹터 베팅'과 구분되지 않는다.
    `CrossSection` 과 같은 이유로, 자식이 분기 그리드면 일별 승격한 뒤 회귀한다.

    Attributes:
        child: 중립화할 표현식.
        keys: 통제 키들 (`PanelContext.design_matrix` 참조).
    """

    child: Expr
    keys: tuple[str, ...]

    def eval(self, ctx: PanelContext) -> Panel:
        """설계행렬을 만들고 날짜별 OLS 잔차를 취한다.

        Args:
            ctx: 평가 컨텍스트. 설계행렬을 여기서 만든다.

        Returns:
            일별 그리드의 잔차 Panel (분기 자식은 승격된 뒤 회귀한다).
        """
        panel = _as_of_daily(self.child.eval(ctx), ctx)
        design = ctx.design_matrix(self.keys, panel)
        return panel.with_data(_residualize(panel.data, design))

    def _implicit_fields(self) -> frozenset[str]:
        """설계행렬이 읽는 이름 — "size" 는 일별 `mcap`, 나머지 키는 그 이름 그대로.

        Returns:
            통제 키가 읽는 필드 이름 집합 (`PanelContext.design_matrix` 참조).
        """
        return frozenset(_NEUTRALIZE_SOURCES.get(key, key) for key in self.keys)

    def describe(self) -> str:
        """함수 호출 표기.

        Returns:
            "neutralize(child, by=k1+k2)".
        """
        return f"neutralize({self.child.describe()}, by={'+'.join(self.keys)})"


# ------------------------------------------------------------------ 내부 헬퍼


def _require_quarterly(child: Expr, ctx: PanelContext, op: str) -> Panel:
    """자식을 평가하고 분기 그리드인지 확인한다.

    Args:
        child: 평가할 표현식.
        ctx: 평가 컨텍스트.
        op: 오류 메시지에 쓸 연산 이름 (예: "ttm()").

    Returns:
        분기 그리드 Panel.

    Raises:
        GridError: 결과가 분기 그리드가 아닐 때.
    """
    panel = child.eval(ctx)
    if panel.grid != "quarterly":
        raise GridError(
            f"{op} 는 분기 그리드에서만 정의됩니다 (받은 그리드: {panel.grid}). "
            f"일별로 forward-fill 된 값에 걸면 성장률이 0 으로 뭉개집니다. "
            f"표현식: {child.describe()}"
        )
    return panel


def _require_daily(child: Expr, ctx: PanelContext, op: str) -> Panel:
    """자식을 평가하고 일별 그리드인지 확인한다.

    Args:
        child: 평가할 표현식.
        ctx: 평가 컨텍스트.
        op: 오류 메시지에 쓸 연산 이름 (예: "mom()").

    Returns:
        일별 그리드 Panel.

    Raises:
        GridError: 결과가 일별 그리드가 아닐 때.
    """
    panel = child.eval(ctx)
    if panel.grid != "daily":
        raise GridError(
            f"{op} 는 일별 그리드에서만 정의됩니다 (받은 그리드: {panel.grid}). "
            f"표현식: {child.describe()}"
        )
    return panel


def _as_of_daily(panel: Panel, ctx: PanelContext) -> Panel:
    """횡단면 연산 직전에 분기 그리드를 공시일 기준 일별 그리드로 바꾼다.

    횡단면 연산은 한 행 안의 종목들을 섞는다. 분기 그리드의 한 행(calendardate)에는 같은
    분기를 서로 다른 날 공시한 종목이 함께 있으므로, 거기서 섞으면 늦은 공시가 이른 공시
    종목의 값으로 새어 든다. 일별 행 d 에는 `공시일 <= d` 인 값만 있으므로 섞어도 안전하다.

    Args:
        panel: 횡단면 연산의 입력 Panel.
        ctx: 승격(`to_daily`)을 수행할 평가 컨텍스트.

    Returns:
        일별 그리드면 그대로, 분기 그리드면 자신의 공시일(avail)로 승격한 일별 Panel.
    """
    if panel.grid == "daily":
        return panel
    return Panel(ctx.to_daily(panel.data, panel.avail), "daily")


def _is_stock(expr: Expr, ctx: PanelContext) -> bool:
    """단일 필드 참조이고 그 필드가 스톡이면 True.

    Args:
        expr: 검사할 표현식.
        ctx: 필드 종류(`field_kind`)를 조회할 컨텍스트.

    Returns:
        expr 가 `Field` 이고 스키마 kind 가 "stock" 이면 True.
    """
    return isinstance(expr, Field) and ctx.field_kind(expr.name) == "stock"


def _apply_cross_section(
    data: pd.DataFrame,
    how: str,
    param: float,
    groups: pd.DataFrame | None,
) -> pd.DataFrame:
    """횡단면 변환을 전체 또는 그룹별로 적용한다.

    Args:
        data: (date × ticker) 값 프레임.
        how: "winsor"/"zscore"/"rank".
        param: winsor 의 꼬리 분위.
        groups: data 와 같은 모양의 그룹 라벨. None 이면 전체 횡단면.

    Returns:
        data 와 같은 모양의 변환 결과. 그룹 라벨이 NaN 인 칸은 NaN.
    """
    if groups is None:
        return _cross_section_rows(data, how, param)

    out = pd.DataFrame(np.nan, index=data.index, columns=data.columns)
    for _, mask in _group_masks(groups):
        block = data.where(mask)
        out = out.combine_first(_cross_section_rows(block, how, param))
    return out.reindex(index=data.index, columns=data.columns)


def _cross_section_rows(data: pd.DataFrame, how: str, param: float) -> pd.DataFrame:
    """행(날짜)마다 횡단면 변환 하나를 적용한다.

    Args:
        data: (date × ticker) 값 프레임.
        how: "rank"(백분위), "winsor"(param 분위 클리핑), "zscore"(ddof=0 표준화).
        param: winsor 의 꼬리 분위.

    Returns:
        data 와 같은 모양의 결과. zscore 에서 표준편차가 0 인 행은 NaN.

    Raises:
        ValueError: how 가 알 수 없는 값일 때.
    """
    if how == "rank":
        return data.rank(axis=1, pct=True)
    if how == "winsor":
        lo = data.quantile(param, axis=1)
        hi = data.quantile(1.0 - param, axis=1)
        return data.clip(lower=lo, upper=hi, axis=0)
    if how == "zscore":
        mu = data.mean(axis=1)
        sd = data.std(axis=1, ddof=0)
        return data.sub(mu, axis=0).div(sd.where(sd > 0), axis=0)
    raise ValueError(f"알 수 없는 횡단면 연산: {how}")


def _group_masks(groups: pd.DataFrame) -> Iterator[tuple[object, pd.DataFrame]]:
    """그룹 라벨 프레임 → (라벨, 불리언 마스크) 시퀀스.

    Args:
        groups: (date × ticker) 그룹 라벨 프레임.

    Yields:
        (라벨, groups 와 같은 모양의 불리언 마스크). NaN 라벨은 건너뛴다.
    """
    labels = pd.unique(groups.to_numpy().ravel())
    for label in labels:
        if pd.isna(label):
            continue
        yield label, groups.eq(label)


def _residualize(data: pd.DataFrame, design: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """날짜별 횡단면 OLS 잔차.

    design 은 {통제변수명: (date × ticker) 프레임}. 범주형은 상위에서
    이미 원-핫 프레임들로 펼쳐져 들어온다.

    값이 있는데 통제변수가 결측이라 빠진 셀과, 관측이 모자라 통째로 빠진 날짜의 수를 로그로
    남긴다(CLAUDE.md §1, 리뷰 EXP-9). 날짜 탈락은 경고다 — 분기 그리드에 size 를 거는 식의
    전량 탈락이 조용히 NaN 팩터가 되던 경로다.

    Args:
        data: (date × ticker) 피설명 프레임.
        design: {통제변수명: (date × ticker) 프레임}. 절편은 여기서 더한다.

    Returns:
        data 와 같은 모양의 잔차. design 이 비었으면 data 그대로. 결측 없는 종목이
        통제변수 수 + 2 미만인 날짜는 NaN.
    """
    if not design:
        return data

    controls = [
        (
            c.to_numpy(),
            c.index.get_indexer(data.index),
            c.columns.get_indexer(data.columns),
        )
        for c in design.values()
    ]
    values = data.to_numpy(dtype=float)
    out = np.full(values.shape, np.nan)
    dropped_cells = 0
    dropped_dates = 0

    for i, y in enumerate(values):
        x = np.full((len(y), len(controls) + 1), np.nan)
        x[:, 0] = 1.0
        for k, (control, rows, cols) in enumerate(controls, start=1):
            if rows[i] >= 0:  # 그날 행이 없는 통제변수는 결측으로 남는다
                known = cols >= 0
                x[known, k] = control[rows[i], cols[known]]
        seen = ~np.isnan(y)
        use = seen & ~np.isnan(x).any(axis=1)
        observed, used = int(seen.sum()), int(use.sum())
        if used < len(controls) + 2:
            if observed:
                dropped_dates += 1
                dropped_cells += observed
            continue
        dropped_cells += observed - used
        beta, *_ = np.linalg.lstsq(x[use], y[use], rcond=None)
        out[i, use] = y[use] - x[use] @ beta

    keys = ", ".join(sorted({name.split("=")[0] for name in design}))
    if dropped_dates:
        logger.warning(
            "중립화(%s): 관측이 %d개 미만인 날짜 %d/%d 개를 통째로 NaN 처리했습니다 "
            "(값이 있던 셀 총 %d 개 탈락)",
            keys,
            len(controls) + 2,
            dropped_dates,
            len(data.index),
            dropped_cells,
        )
    elif dropped_cells:
        logger.info(
            "중립화(%s): 통제변수 결측으로 값이 있던 셀 %d 개를 NaN 처리했습니다 (%d 개 날짜)",
            keys,
            dropped_cells,
            len(data.index),
        )
    return pd.DataFrame(out, index=data.index, columns=data.columns)


class GridError(ValueError):
    """분기/일별 그리드를 잘못 섞었을 때. look-ahead 를 사전 차단하는 가드."""


# 팩터 정의에서 쓰는 축약 네임스페이스: `F.netinc`, `F.mcap` 형태
class _FieldNamespace:
    """`F.revenue` 처럼 점 접근으로 Field 를 만드는 편의 객체."""

    def __getattr__(self, name: str) -> Field:
        """점 접근 `F.name` → `Field(name)`.

        Args:
            name: 필드명.

        Returns:
            `Field(name)`.

        Raises:
            AttributeError: name 이 "_" 로 시작할 때 (비공개·dunder 속성은 필드가 아니다).
        """
        if name.startswith("_"):
            raise AttributeError(name)
        return Field(name)

    def __getitem__(self, name: str) -> Field:
        """첨자 접근 `F["name"]` → `Field(name)`.

        Args:
            name: 필드명 (식별자로 쓸 수 없는 이름도 가능).

        Returns:
            `Field(name)`.
        """
        return Field(name)


F = _FieldNamespace()
