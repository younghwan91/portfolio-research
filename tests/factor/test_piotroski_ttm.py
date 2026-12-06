"""
Piotroski F-score 의 플로우 항목은 TTM 이다 — 리뷰 CM-3.

원 논문(Piotroski 2000)은 연간 재무를 쓴다. 한 분기 값이면 계절적 적자 분기 하나로
ROA>0·CFO>0·발생액 항목이 깎인다. 4분기 중 셋은 흑자, 하나는 소폭 적자인 기업
(연간으로는 흑자, 영업현금흐름 > 순이익)이 적자 분기 공시 뒤에도 연간 기준 점수를
받는지 본다.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from opt_portfolio.factor.dsl.context import PanelContext
from opt_portfolio.factor.library._composites import piotroski_f_expr

QUARTERS = pd.date_range("2020-03-31", periods=12, freq="QE")
LAG = pd.Timedelta(days=40)
CAL = pd.bdate_range("2020-01-01", "2023-06-30")
TICKER = "SEASONAL"

#: 분기 순번 % 4 별 플로우 — 4분기째만 적자. 연간 순이익 8, 연간 CFO 10.
NETINC = [3.0, 3.0, 3.0, -1.0]
NCFO = [4.0, 4.0, 4.0, -2.0]

#: 매 분기 같은 값 — 잔액(총자산 100 등)과 매출·매출총이익
CONSTANT = {
    "assets": 100.0,
    "debtnc": 20.0,
    "assetsc": 50.0,
    "liabilitiesc": 25.0,
    "sharesbas": 10.0,
    "revenue": 25.0,
    "gp": 10.0,
}


def _ctx() -> PanelContext:
    """한 종목이 매 분기 분기말 + 40일에 공시하는 컨텍스트.

    Returns:
        F-score 구성 필드와 일별 close 를 갖는 컨텍스트.
    """
    seasonal = {
        "netinc": [NETINC[i % 4] for i in range(len(QUARTERS))],
        "ncfo": [NCFO[i % 4] for i in range(len(QUARTERS))],
    }
    quarterly = {
        name: pd.DataFrame({TICKER: values}, index=QUARTERS) for name, values in seasonal.items()
    }
    for name, value in CONSTANT.items():
        quarterly[name] = pd.DataFrame({TICKER: value}, index=QUARTERS)
    availability = pd.DataFrame({TICKER: QUARTERS + LAG}, index=QUARTERS)
    return PanelContext(
        quarterly=quarterly,
        availability=availability,
        daily={"close": pd.DataFrame(10.0, index=CAL, columns=[TICKER])},
        calendar=CAL,
    )


def _filed_after(quarter_idx: int) -> pd.Timestamp:
    """quarter_idx 번째 분기가 공시되고 다음 분기는 아직인 첫 거래일.

    Args:
        quarter_idx: 0 부터 센 분기 순번.

    Returns:
        그 거래일.
    """
    return CAL[CAL >= QUARTERS[quarter_idx] + LAG][0]


class TestPiotroskiUsesAnnualFlows:
    def test_loss_quarter_does_not_cost_profitability_points(self) -> None:
        """
        12번째(적자) 분기 공시 직후. TTM 기준: ROA>0, CFO>0, CFO>순이익, 신주발행 없음 = 4점.
        한 분기 값이면 ROA·CFO·발생액이 모두 깎여 1점이 된다(옛 구현).
        """
        f = _ctx().eval_daily(piotroski_f_expr())

        assert f.loc[_filed_after(11), TICKER] == 4.0

    def test_needs_nine_quarters(self) -> None:
        """전년 ROA(TTM) 의 분모가 t-8 분기 총자산을 쓰므로 9번째 분기부터 F 가 선다."""
        f = _ctx().eval_daily(piotroski_f_expr())

        assert np.isnan(f.loc[_filed_after(7), TICKER])
        assert f.loc[_filed_after(8), TICKER] == 4.0
