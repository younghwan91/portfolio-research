"""
복합 스코어 — Piotroski F-score, Altman Z-score

이진 조건을 표현식 트리로 다루기 위한 Predicate 노드를 여기서 정의한다.
산술 연산만으로는 "ROA > 0" 같은 조건을 표현할 수 없기 때문.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import pandas as pd

from opt_portfolio.factor.dsl.context import PanelContext
from opt_portfolio.factor.dsl.expr import Expr, F, Panel
from opt_portfolio.factor.library._quarterly_ops import avg_balance


@dataclass(frozen=True)
class Predicate(Expr):
    """조건 충족 시 1.0, 미충족 시 0.0, 원본이 NaN 이면 NaN 을 유지한다.

    Attributes:
        child: 조건을 검사할 표현식.
        test: (date × ticker) 프레임을 받아 같은 모양의 불리언 프레임을 돌려주는 함수.
        label: `describe()` 에 쓰는 조건 이름.
    """

    child: Expr
    test: Callable[[pd.DataFrame], pd.DataFrame]
    label: str

    def eval(self, ctx: PanelContext) -> Panel:
        """자식 표현식을 평가하고 조건을 0/1 플래그로 바꾼다.

        Args:
            ctx: 필드·메타를 공급하는 평가 컨텍스트.

        Returns:
            조건 충족 1.0, 미충족 0.0, 원본 NaN 은 NaN 인 (date × ticker) Panel.
        """
        panel = self.child.eval(ctx)
        flags = self.test(panel.data).astype("float64")
        return panel.with_data(flags.where(panel.data.notna()))

    def describe(self) -> str:
        """사람이 읽는 표현식 문자열을 만든다.

        Returns:
            `<label>(<child>)` 꼴의 문자열.
        """
        return f"{self.label}({self.child.describe()})"


def is_positive(expr: Expr) -> Expr:
    """양수인가를 0/1 로 나타내는 조건 노드를 만든다.

    Args:
        expr: 검사할 표현식.

    Returns:
        `expr > 0` 이면 1.0 인 Predicate 표현식.
    """
    return Predicate(expr, lambda df: df > 0, "positive")


def increased_yoy(expr: Expr) -> Expr:
    """전년동기 대비 증가했는가. 4분기 차분의 부호.

    Args:
        expr: 분기 그리드 표현식.

    Returns:
        `expr - expr.lag(4) > 0` 이면 1.0 인 Predicate 표현식.
    """
    return Predicate(expr - expr.lag(4), lambda df: df > 0, "increased")


def decreased_yoy(expr: Expr) -> Expr:
    """전년동기 대비 감소했는가. 4분기 차분의 부호.

    Args:
        expr: 분기 그리드 표현식.

    Returns:
        `expr - expr.lag(4) < 0` 이면 1.0 인 Predicate 표현식.
    """
    return Predicate(expr - expr.lag(4), lambda df: df < 0, "decreased")


def piotroski_f_expr() -> Expr:
    """Piotroski F-score (0~9).

    수익성 4 + 레버리지/유동성 3 + 운영효율 2.
    각 항목은 독립적으로 NaN 이 될 수 있으므로, 합산 시 한 항목이라도
    NaN 이면 전체가 NaN 이 된다. 이는 의도된 동작이다 —
    일부만 계산된 F-score 는 다른 종목의 F-score 와 비교 불가능하다.

    플로우 항목(순이익·영업현금흐름·매출·매출총이익)은 **최근 4분기 합(TTM)** 이다.
    Piotroski(2000) 는 연간 재무를 쓴다. 한 분기 값이면 계절적 적자 분기 하나로
    ROA>0·CFO>0·발생액 항목이 깎여 원 논문 F 보다 잡음이 크다(리뷰 CM-3). TTM 비율의
    분모는 연초·연말 총자산 평균 `(assets_t + assets_{t-4}) / 2` 이다. 전년 대비 항목은
    TTM 끼리 4분기 차이라 연간 대 연간 비교가 되고, 그래서 9분기 이력이 있어야 F 가 선다
    (전년 ROA 의 분모가 t-8 분기 총자산을 쓴다). 잔액 항목(장기부채·유동비율·주식수)은
    그 분기말 값이다.

    Returns:
        9개 0/1 조건의 합 표현식 (0~9, 한 항목이라도 NaN 이면 NaN).
    """
    annual_avg_assets = (F.assets + F.assets.lag(4)) / 2
    netinc = F.netinc.ttm()
    ncfo = F.ncfo.ttm()
    revenue = F.revenue.ttm()
    roa = netinc / annual_avg_assets
    leverage = F.debtnc / avg_balance(F.assets)
    current = F.assetsc / F.liabilitiesc
    gross_margin = F.gp.ttm() / revenue
    asset_turnover = revenue / annual_avg_assets

    return (
        # 수익성
        is_positive(roa)
        + is_positive(ncfo)
        + increased_yoy(roa)
        + is_positive(ncfo - netinc)  # 발생액 품질: CFO > 순이익
        # 레버리지 · 유동성 · 자금조달
        + decreased_yoy(leverage)
        + increased_yoy(current)
        + Predicate(F.sharesbas - F.sharesbas.lag(4), lambda df: df <= 0, "no_issuance")
        # 운영 효율
        + increased_yoy(gross_margin)
        + increased_yoy(asset_turnover)
    )


def altman_z_expr() -> Expr:
    """Altman Z-score (제조업 원식).

        Z = 1.2·X1 + 1.4·X2 + 3.3·X3 + 0.6·X4 + 1.0·X5

    | 항목 | 정의 |
    |---|---|
    | X1 | 운전자본 / 총자산 |
    | X2 | 이익잉여금 / 총자산 |
    | X3 | EBIT(TTM) / 총자산 |
    | X4 | 시가총액 / 총부채 |
    | X5 | 매출액(TTM) / 총자산 |

    X3·X5 의 플로우는 **최근 4분기 합(TTM)** 이다. 원식의 계수와 판정 경계(1.81/2.99)는
    연간 값으로 보정됐으므로, 한 분기 값을 쓰면 X3·X5 가 약 1/4 이 되어 Z 가 체계적으로
    낮아지고 건전한 기업이 부실로 제외된다(리뷰 CM-1). 잔액 항목(운전자본·이익잉여금·
    총자산·총부채)은 그 분기말 시점값을 그대로 쓴다. 4분기가 다 차지 않은 종목은 Z 가
    NaN 이고 유니버스 필터를 통과한다(확인된 부실만 제외).

    금융업은 자본구조가 근본적으로 달라 이 공식이 무의미하다.
    금융주 제외 유니버스를 전제로 한다.

    Returns:
        Altman Z-score 표현식 (무차원, 낮을수록 부실 위험).
    """
    x1 = F.workingcapital / F.assets
    x2 = F.retearn / F.assets
    x3 = F.ebit.ttm() / F.assets
    x4 = F.mcap / F.liabilities
    x5 = F.revenue.ttm() / F.assets
    return 1.2 * x1 + 1.4 * x2 + 3.3 * x3 + 0.6 * x4 + 1.0 * x5


#: Altman Z 부실 구간 하한 — 유니버스 필터('관리종목 제외' 대체)에서 참조
ALTMAN_DISTRESS = 1.81
