"""분기 그리드 전용 롤링 연산 — 일별 Rolling 노드와 그리드가 다르다."""

from __future__ import annotations

from dataclasses import dataclass

from opt_portfolio.factor.dsl.context import PanelContext
from opt_portfolio.factor.dsl.expr import Expr, GridError, Panel


@dataclass(frozen=True)
class QuarterlyRolling(Expr):
    """분기 그리드에서의 롤링 통계. 일별 그리드로 호출하면 즉시 에러.

    Attributes:
        child: 롤링을 걸 분기 그리드 표현식.
        window: 롤링 창 길이 (분기 수). 최소 관측 수는 `max(4, window // 2)`.
        how: pandas Rolling 집계 메서드 이름 (`"std"`, `"mean"` 등).
    """

    child: Expr
    window: int
    how: str

    def eval(self, ctx: PanelContext) -> Panel:
        """자식 표현식을 평가하고 종목별로 분기 롤링 통계를 계산한다.

        Args:
            ctx: 필드·메타를 공급하는 평가 컨텍스트.

        Returns:
            같은 그리드·공시일(avail)을 유지한 (date × ticker) 롤링 통계 Panel.

        Raises:
            GridError: 자식 표현식이 분기 그리드가 아닐 때.
        """
        panel = self.child.eval(ctx)
        if panel.grid != "quarterly":
            raise GridError(
                f"quarterly_rolling_{self.how} 는 분기 그리드 전용입니다 "
                f"(받은 그리드: {panel.grid}). 표현식: {self.child.describe()}"
            )
        roll = panel.data.rolling(self.window, min_periods=max(4, self.window // 2))
        return panel.with_data(getattr(roll, self.how)())

    def describe(self) -> str:
        """사람이 읽는 표현식 문자열을 만든다.

        Returns:
            `q_<how><window>(<child>)` 꼴의 문자열.
        """
        return f"q_{self.how}{self.window}({self.child.describe()})"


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

    Args:
        expr: 분기 그리드의 스톡(잔액) 표현식 (예: `F.assets`).

    Returns:
        `(expr + expr.lag(1)) / 2` 표현식.
    """
    return (expr + expr.lag(1)) / 2.0
