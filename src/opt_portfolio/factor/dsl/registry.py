"""
팩터 레지스트리

팩터를 이름·카테고리·메타와 함께 등록하고, TTM/성장/가속 파생형을
일괄 생성하는 헬퍼를 제공한다.

퀀트 관점:
- `direction` 과 `invert` 를 메타로 분리한 이유: PER 을 그대로 오름차순
  정렬하면 적자기업(음수 PER)이 최상위로 온다. 배수형 팩터는 역수
  (earnings yield 형태)로 스코어링하고 표시만 배수로 한다.
- `requires` 로 미구독 데이터셋 의존 팩터를 자동 비활성화한다.
  에러로 죽는 대신 경고 후 skip 하여 부분 구독 상태에서도 돌아가게 한다.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from dataclasses import field as dc_field
from typing import Literal, get_args

import pandas as pd

from opt_portfolio.factor.dsl.context import PanelContext
from opt_portfolio.factor.dsl.expr import BinOp, Expr, Field, Given, Panel, UnaryOp, reciprocal

logger = logging.getLogger(__name__)

Category = Literal[
    "value_price",
    "value_ev",
    "quality",
    "price",
    "growth",
    "acceleration",
    "flow_proxy",
]

#: 윈저 꼬리 분위의 상한(미포함). 0.5 면 양쪽 클리핑이 중앙값 하나로 무너진다.
_WINSOR_MAX = 0.5


@dataclass(frozen=True)
class FactorSpec:
    """팩터 하나의 완전한 정의.

    Attributes:
        name: 레지스트리 키가 되는 팩터명.
        category: 팩터 카테고리.
        expr: 원 표현식 (표시·문서화용 값).
        label: 사람이 읽는 이름. `factor()` 로 만들면 비었을 때 name.
        direction: 1 이면 클수록 좋음, 음수면 스코어링 때 부호를 뒤집는다.
        invert: True 면 스코어링 때 역수를 취한다 (배수형 → yield 형).
        neutralize: 스코어링 때 중립화할 키들. 비었으면 중립화 안 함.
        winsor: 스코어링 때 횡단면 윈저 꼬리 분위. 0 이면 생략.
        requires: 계산에 필요한 데이터셋 이름들. 기본 {"SF1"}.
        derived_from: 파생 원본 팩터명. 없으면 None.
        notes: 자유 메모.
    """

    name: str
    category: Category
    expr: Expr
    label: str = ""
    direction: int = 1
    invert: bool = False
    neutralize: tuple[str, ...] = ()
    winsor: float = 0.01
    requires: frozenset[str] = dc_field(default_factory=lambda: frozenset({"SF1"}))
    derived_from: str | None = None
    notes: str = ""

    def __post_init__(self) -> None:
        """메타 값을 검증한다 (리뷰 REG-3).

        예전에는 검증이 없어 `direction=0` 이 양 방향으로, 오타 카테고리가 그대로 등록됐다.

        Raises:
            ValueError: category 가 `Category` 밖이거나, direction 이 ±1 이 아니거나,
                winsor 가 [0, 0.5) 밖일 때.
        """
        if self.category not in get_args(Category):
            raise ValueError(
                f"팩터 '{self.name}': 알 수 없는 category '{self.category}' "
                f"(허용: {', '.join(get_args(Category))})"
            )
        if self.direction not in (1, -1):
            raise ValueError(
                f"팩터 '{self.name}': direction 은 1(클수록 좋음) 또는 -1 이어야 합니다 "
                f"(받은 값: {self.direction!r})"
            )
        if not 0.0 <= self.winsor < _WINSOR_MAX:
            raise ValueError(
                f"팩터 '{self.name}': winsor 는 [0, {_WINSOR_MAX}) 안이어야 합니다 "
                f"(받은 값: {self.winsor!r})"
            )

    def scoring_expr(self) -> Expr:
        """랭킹에 실제로 투입되는 표현식.

        배수형(invert=True)은 역수를 취해 '클수록 좋음'으로 방향을 통일하고,
        윈저라이즈·중립화를 건다. 순서는 선언과 무관하게 고정이다:
        역수 → 윈저 → 중립화 → 부호(direction < 0).

        꼬리는 전부 행(날짜) 단위다. 윈저·중립화는 종목을 섞으므로 분기 그리드 자식을
        먼저 공시일로 일별 승격한 뒤 돈다(`expr.CrossSection`·`expr.Neutralize`) — 그래서
        분기 팩터에 꼬리가 붙으면 결과는 일별 그리드다. 역수·부호는 원소별이라 승격 앞뒤
        어디서 걸어도 값이 같다. `score_panel` 의 신호일 최적화가 이 두 성질에 기댄다.

        역수는 `expr.Reciprocal` 이다 — `mcap / x` 에서 `x == 0` 인 칸을 NaN 이 아니라
        수익률 0 으로 낸다(리뷰 VP-4). 그 밖의 칸은 예전 `1.0 / expr` 와 값이 같다.

        Returns:
            스코어링 꼬리를 붙인 표현식. 꼬리가 없으면 `expr` 그대로.
        """
        return self._with_tail(self._scoring_base())

    def _scoring_base(self) -> Expr:
        """꼬리 중 원소별 첫 단계(역수)까지 건 기본 표현식.

        Returns:
            invert 면 `reciprocal(expr)`, 아니면 `expr`.
        """
        return reciprocal(self.expr) if self.invert else self.expr

    def _with_tail(self, expr: Expr) -> Expr:
        """역수 뒤의 꼬리(윈저 → 중립화 → 부호)를 붙인다.

        Args:
            expr: `_scoring_base()` 또는 그 값을 담은 `Given` 리프.

        Returns:
            꼬리를 붙인 표현식.
        """
        if self.winsor:
            expr = expr.winsor(self.winsor)
        if self.neutralize:
            expr = expr.neutralize(self.neutralize)
        if self.direction < 0:
            expr = -expr
        return expr

    def evaluate(self, ctx: PanelContext, *, scoring: bool = False) -> Panel:
        """팩터를 평가한다.

        전 거래일에서 꼬리를 건다. 신호일 몇 개만 필요하면 `score_panel` 이 같은 값을
        훨씬 싸게 낸다 (중립화 회귀를 거래일마다 돌리지 않는다).

        Args:
            ctx: 평가 컨텍스트.
            scoring: True 면 `scoring_expr()`, False 면 원 표현식을 평가한다.

        Returns:
            평가 결과 Panel. scoring=True 이고 윈저·중립화가 있으면 일별 그리드다.
        """
        return (self.scoring_expr() if scoring else self.expr).eval(ctx)

    def required_fields(self) -> frozenset[str] | None:
        """스코어링 표현식이 읽는 필드 이름들 (`Expr.required_fields`).

        스코어링 꼬리(중립화 통제변수·그룹 키)까지 포함한다.

        Returns:
            필드 이름 집합. 표현식에 무엇을 읽는지 알 수 없는 노드가 있으면 None.
        """
        return self.scoring_expr().required_fields()

    def score_panel(
        self,
        ctx: PanelContext,
        dates: pd.DatetimeIndex,
        universe: pd.DataFrame | None = None,
    ) -> pd.DataFrame:
        """주어진 날짜들에서의 스코어 패널 — 파이프라인·CLI·연구 스크립트의 공통 진입점.

        `ctx.eval_daily(self.scoring_expr()).reindex(dates, method="ffill")` 과 값이 같다.
        다만 꼬리(역수 → 윈저 → 중립화 → 부호)가 전부 행 단위이므로, 기본 표현식(역수까지
        건 `_scoring_base()` — 역수가 분모 0 칸을 알아보려면 나눗셈 피연산자가 필요하다)을
        먼저 `dates` 행으로 줄인 뒤 나머지 꼬리를 건다. 일별 D행 대신 신호일 행만 계산하고
        중립화 더미를 D×N 으로 타일링하지 않는다.

        - 일별 그리드 기본 표현식: `dates` 가 인덱스에 전부 있으면 그 행만 남긴다.
        - 분기 그리드 기본 표현식: `dates` 가 거래일 캘린더에 전부 있으면 그 날짜들에서만
          공시일 기준으로 승격한다(`PanelContext.promote_at`). 각 행에는 그날까지 공시된
          값만 있으므로 그 위의 윈저·중립화는 PIT 를 지킨다.
        - 어느 쪽이든 조건이 안 맞으면 전 거래일에서 계산한 뒤 ffill 한다 — 빠진 날의
          통제변수를 다른 날에서 읽지 않도록.

        Args:
            ctx: 평가 컨텍스트.
            dates: 스코어를 낼 날짜들 (보통 신호일).
            universe: (거래일 × ticker) 편입 마스크. 주면 그날 유니버스 밖 종목을 윈저·중립화
                **전에** NaN 으로 지운다 — 횡단면 통계에 살 수 없는 종목(나중에 편입될 종목
                포함)이 섞이지 않는다. 마스크에 없는 날짜·종목은 밖으로 본다. None 이면 패널
                전 종목이 횡단면이다(연구 스크립트).

        Returns:
            (dates × ticker) 스코어 프레임. universe 를 주면 유니버스 밖은 NaN.
        """
        base = self._scoring_base().eval(ctx)
        if base.grid == "daily":
            if bool(dates.isin(base.data.index).all()):
                base = base.with_data(base.data.reindex(dates))
        elif bool(dates.isin(ctx.trading_calendar).all()):
            base = Panel(ctx.promote_at(base.data, base.avail, dates), "daily")
        if universe is not None:
            if base.grid != "daily":
                base = Panel(ctx.to_daily(base.data, base.avail), "daily")
            base = base.with_data(base.data.where(_mask_like(universe, base.data)))
        # 기본 표현식은 한 번만 평가하고, 나머지 꼬리는 Given 리프 위에 같은 정의로 건다.
        scoring = self._with_tail(Given(base))
        del base
        out = ctx.eval_daily(scoring)
        del scoring
        out = out.reindex(dates, method="ffill")
        # ffill 로 앞 날짜의 행을 가져온 경우에도 그날의 유니버스를 지킨다
        return out if universe is None else out.where(_mask_like(universe, out))


def _mask_like(mask: pd.DataFrame, frame: pd.DataFrame) -> pd.DataFrame:
    """불리언 마스크를 frame 의 행·열에 맞춘다. 마스크에 없는 칸은 False."""
    return mask.reindex(index=frame.index, columns=frame.columns, fill_value=False)


class FactorRegistry:
    """이름 → FactorSpec 매핑. 중복 등록을 에러로 잡는다."""

    def __init__(self) -> None:
        """빈 레지스트리를 만든다."""
        self._specs: dict[str, FactorSpec] = {}

    def register(self, spec: FactorSpec) -> FactorSpec:
        """팩터 정의를 등록한다.

        Args:
            spec: 등록할 팩터 정의.

        Returns:
            넘긴 spec 그대로.

        Raises:
            DuplicateFactorError: 같은 이름이 이미 등록돼 있을 때.
        """
        if spec.name in self._specs:
            raise DuplicateFactorError(f"팩터 '{spec.name}' 이(가) 이미 등록되어 있습니다")
        self._specs[spec.name] = spec
        return spec

    def get(self, name: str) -> FactorSpec:
        """이름으로 팩터 정의를 찾는다.

        Args:
            name: 팩터명.

        Returns:
            등록된 FactorSpec.

        Raises:
            UnknownFactorError: 등록되지 않은 이름일 때.
        """
        try:
            return self._specs[name]
        except KeyError:
            raise UnknownFactorError(f"등록되지 않은 팩터: '{name}'") from None

    def all(self) -> list[FactorSpec]:
        """등록된 모든 팩터.

        Returns:
            등록 순서대로의 FactorSpec 리스트.
        """
        return list(self._specs.values())

    def by_category(self, category: Category) -> list[FactorSpec]:
        """카테고리 하나에 속한 팩터.

        Args:
            category: 찾을 카테고리.

        Returns:
            등록 순서대로의 FactorSpec 리스트.
        """
        return [s for s in self._specs.values() if s.category == category]

    def available(self, subscribed: Iterable[str]) -> list[FactorSpec]:
        """구독 중인 데이터셋만으로 계산 가능한 팩터.

        빠지는 팩터가 있으면 개수와 앞 10개 이름을 경고 로그로 남긴다.

        Args:
            subscribed: 구독 중인 데이터셋 이름들.

        Returns:
            `requires` 가 subscribed 의 부분집합인 FactorSpec 리스트(등록 순서).
        """
        have = frozenset(subscribed)
        usable: list[FactorSpec] = []
        skipped: list[FactorSpec] = []
        for spec in self._specs.values():
            (usable if spec.requires <= have else skipped).append(spec)
        if skipped:
            logger.warning(
                "미구독 데이터셋 의존으로 %d개 팩터를 비활성화합니다: %s",
                len(skipped),
                ", ".join(sorted(s.name for s in skipped)[:10]),
            )
        return usable

    def __len__(self) -> int:
        """등록된 팩터 수.

        Returns:
            팩터 수.
        """
        return len(self._specs)

    def __contains__(self, name: object) -> bool:
        """`name in registry`.

        Args:
            name: 찾을 팩터명.

        Returns:
            등록돼 있으면 True.
        """
        return name in self._specs


REGISTRY = FactorRegistry()


def factor(
    name: str,
    expr: Expr,
    *,
    category: Category,
    label: str = "",
    direction: int = 1,
    invert: bool = False,
    neutralize: tuple[str, ...] = (),
    winsor: float = 0.01,
    requires: Iterable[str] = ("SF1",),
    derived_from: str | None = None,
    notes: str = "",
) -> FactorSpec:
    """팩터를 전역 레지스트리에 등록한다.

    Args:
        name: 팩터명 (레지스트리 키).
        expr: 원 표현식.
        category: 팩터 카테고리.
        label: 사람이 읽는 이름. 비우면 name.
        direction: 1 이면 클수록 좋음, 음수면 스코어링 때 부호를 뒤집는다.
        invert: True 면 스코어링 때 역수를 취한다.
        neutralize: 스코어링 때 중립화할 키들.
        winsor: 스코어링 때 윈저 꼬리 분위. 0 이면 생략.
        requires: 필요한 데이터셋 이름들. frozenset 으로 바꿔 저장한다.
        derived_from: 파생 원본 팩터명.
        notes: 자유 메모.

    Returns:
        등록된 FactorSpec. 이름이 중복이면 `FactorRegistry.register` 가 실패한다.
    """
    return REGISTRY.register(
        FactorSpec(
            name=name,
            category=category,
            expr=expr,
            label=label or name,
            direction=direction,
            invert=invert,
            neutralize=tuple(neutralize),
            winsor=winsor,
            requires=frozenset(requires),
            derived_from=derived_from,
            notes=notes,
        )
    )


# ------------------------------------------------------------------ 자동 파생


# 주의: '팩터 전체에 ttm 을 씌우는' derive_ttm 헬퍼는 의도적으로 없다.
# ttm(mcap/netinc) 은 비율의 4분기 합이지 TTM 배수가 아니며 (올바른 정의는
# mcap / ttm(netinc)), 일별 그리드가 섞이면 GridError 로 죽는다.
# TTM 변형은 각 라이브러리 모듈에서 분자에만 ttm 을 걸어 명시적으로 정의한다.

#: 성장률 상대 분모 가드의 규모 기준 — 매출(`01-factor-spec.md` §5 "매출액의 0.1%").
SALES_SCALE_FIELD = "revenue"

#: 달러 금액인 SF1 분기 필드. 이 필드들(과 그 덧셈·뺄셈·부호 반전)의 성장률만 매출 대비
#: 상대 가드를 받는다(리뷰 EXP-7). 주당 값(epsdil·dps)·주식 수(sharesbas·shareswadil)·
#: 비율은 매출과 단위가 달라 넣지 않는다 — 넣으면 0.1% × 매출이 값 전체를 덮어 성장률이
#: 전부 NaN 이 된다. 스키마는 단위를 적지 않으므로 여기 명시한다.
USD_AMOUNT_FIELDS = frozenset(
    {
        "revenue",
        "cor",
        "gp",
        "opex",
        "sgna",
        "rnd",
        "opinc",
        "ebit",
        "ebitda",
        "intexp",
        "taxexp",
        "netinc",
        "depamor",
        "sbcomp",
        "assets",
        "assetsc",
        "assetsnc",
        "liabilities",
        "liabilitiesc",
        "equity",
        "debt",
        "debtc",
        "debtnc",
        "cashneq",
        "inventory",
        "receivables",
        "intangibles",
        "tangibles",
        "invcap",
        "invcapavg",
        "assetsavg",
        "equityavg",
        "retearn",
        "workingcapital",
        "ncfo",
        "capex",
        "fcf",
        "ncfdiv",
        "ncfcommon",
        "ncfdebt",
    }
)


def _is_usd_amount(expr: Expr) -> bool:
    """표현식이 달러 금액인지 — 금액 필드와 그 덧셈·뺄셈·부호 반전·절대값으로만 됐는지.

    Args:
        expr: 검사할 표현식.

    Returns:
        달러 금액이면 True. 곱셈·나눗셈(비율)·트랜스폼이 끼면 False.
    """
    if isinstance(expr, Field):
        return expr.name in USD_AMOUNT_FIELDS
    if isinstance(expr, BinOp) and expr.symbol in ("+", "-"):
        return _is_usd_amount(expr.left) and _is_usd_amount(expr.right)
    if isinstance(expr, UnaryOp) and expr.label in ("neg", "abs"):
        return _is_usd_amount(expr.child)
    return False


def sales_scale(base_expr: Expr) -> Expr | None:
    """성장률 상대 분모 가드에 쓸 규모 기준 (리뷰 EXP-7·GR-2).

    Args:
        base_expr: 성장률을 걸 분기 그리드 표현식.

    Returns:
        달러 금액 표현식이면 `Field("revenue")`, 아니면(비율·주당 값) None.
    """
    return Field(SALES_SCALE_FIELD) if _is_usd_amount(base_expr) else None


def derive_growth(
    base_expr: Expr,
    stem: str,
    label_ko: str,
    *,
    category: Category = "growth",
    requires: Iterable[str] = ("SF1",),
    neutralize: tuple[str, ...] = (),
) -> dict[str, FactorSpec]:
    """QoQ / YoY 성장 팩터 한 쌍을 자동 등록한다.

    성장 팩터 24개가 전부 이 함수 호출 12번으로 만들어진다. 달러 금액 기반이면 분모가
    매출의 0.1% 미만인 칸을 NaN 으로 두는 상대 가드를 건다(`sales_scale`). 매출 자체도
    포함이다 — 매출 데이터가 필요하므로 requires 의 SF1 을 그대로 쓴다.

    Args:
        base_expr: 성장률을 걸 분기 그리드 표현식.
        stem: 팩터명 접두사 — `{stem}_GROWTH_QOQ` / `{stem}_GROWTH_YOY`.
        label_ko: 한글 라벨 접두사 (뒤에 "성장률 (QoQ)" 등이 붙는다).
        category: 카테고리. 기본 "growth".
        requires: 필요한 데이터셋 이름들.
        neutralize: 스코어링 때 중립화할 키들.

    Returns:
        {"qoq": FactorSpec, "yoy": FactorSpec}. `derived_from` 은 stem 이다(`opt-factor
        factors` 의 auto 표시, 리뷰 REG-2).
    """
    scale = sales_scale(base_expr)
    return {
        "qoq": factor(
            f"{stem}_GROWTH_QOQ",
            base_expr.qoq(scale=scale),
            category=category,
            label=f"{label_ko}성장률 (QoQ)",
            requires=requires,
            neutralize=neutralize,
            derived_from=stem,
        ),
        "yoy": factor(
            f"{stem}_GROWTH_YOY",
            base_expr.yoy(scale=scale),
            category=category,
            label=f"{label_ko}성장률 (YoY)",
            requires=requires,
            neutralize=neutralize,
            derived_from=stem,
        ),
    }


def derive_acceleration(
    base_expr: Expr,
    stem: str,
    label_ko: str,
    *,
    requires: Iterable[str] = ("SF1",),
) -> dict[str, FactorSpec]:
    """성장 가속 팩터 한 쌍(QoQ/YoY)을 자동 등록한다.

    가속 = 성장률의 차분(2차 미분). 노이즈가 2번 증폭되므로 윈저라이즈를
    기본 팩터보다 강하게(2%) 건다. 성장률에는 `derive_growth` 와 같은 상대 분모 가드를
    건다 — 폭발한 성장률이 차분으로 그대로 전달되지 않도록(리뷰 acceleration#5).

    Args:
        base_expr: 성장률·가속을 걸 분기 그리드 표현식.
        stem: 팩터명 접두사 — `{stem}_ACCEL_QOQ` / `{stem}_ACCEL_YOY`.
        label_ko: 한글 라벨 접두사.
        requires: 필요한 데이터셋 이름들.

    Returns:
        {"qoq": FactorSpec, "yoy": FactorSpec}. QoQ 는 1분기, YoY 는 4분기 차분.
        `derived_from` 은 stem 이다(리뷰 REG-2).
    """
    scale = sales_scale(base_expr)
    return {
        "qoq": factor(
            f"{stem}_ACCEL_QOQ",
            base_expr.qoq(scale=scale).accel(periods=1),
            category="acceleration",
            label=f"{label_ko}성장 가속 (QoQ)",
            winsor=0.02,
            requires=requires,
            derived_from=stem,
            notes="2차 차분 — 노이즈 증폭에 주의",
        ),
        "yoy": factor(
            f"{stem}_ACCEL_YOY",
            base_expr.yoy(scale=scale).accel(periods=4),
            category="acceleration",
            label=f"{label_ko}성장 가속 (YoY)",
            winsor=0.02,
            requires=requires,
            derived_from=stem,
            notes="2차 차분 — 노이즈 증폭에 주의",
        ),
    }


def context_fields(
    specs: Iterable[FactorSpec], extra: Iterable[Expr] = ()
) -> frozenset[str] | None:
    """팩터들과 추가 표현식을 평가하는 데 필요한 필드 이름의 합집합.

    `PITStore.build_context(quarterly_fields=...)` 에 넘긴다 — 예전에는 아무도 넘기지 않아
    실행마다 분기 필드 44개를 전부 피벗했다(감사 B-9, 이슈 #120). 결과는 실제로 읽는 필드와
    같거나 그보다 넓다. 필드가 빠지면 평가가 `MissingDataError` 로 멈추므로 조용히 NaN
    팩터가 되지는 않는다(CLAUDE.md §1).

    Args:
        specs: 평가할 팩터들.
        extra: 팩터 밖에서 같은 컨텍스트로 평가할 표현식 (유니버스 필터 등).

    Returns:
        필드 이름 집합. 무엇을 읽는지 알 수 없는 팩터·표현식이 하나라도 있으면 경고를
        남기고 None — 호출자는 전 필드를 싣는다(메모리보다 정확성이 먼저다).
    """
    found: set[str] = set()
    targets = [(spec.name, spec.scoring_expr()) for spec in specs]
    targets += [(expr.describe(), expr) for expr in extra]
    for name, expr in targets:
        names = expr.required_fields()
        if names is None:
            logger.warning(
                "%s 가 읽는 필드를 표현식에서 알아낼 수 없어 분기 필드를 전부 싣습니다", name
            )
            return None
        found |= names
    return frozenset(found)


class DuplicateFactorError(ValueError):
    """같은 이름의 팩터를 두 번 등록했을 때."""


class UnknownFactorError(KeyError):
    """등록되지 않은 팩터를 조회했을 때."""
