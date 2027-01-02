"""
Altman Z 의 플로우 항목은 TTM 이다 — 리뷰 CM-1.

원식의 계수와 판정 경계(1.81)는 연간 EBIT·매출로 보정됐다. 한 분기 값을 쓰면 X3·X5 가
약 1/4 이 되어 건전한 기업이 부실로 제외된다. 연간 매출/자산 1.0, 연간 EBIT/자산 0.08 인
기업의 Z 가 교과서 값과 같은지, 그리고 유니버스 부실 필터가 그 값을 쓰는지 본다.
"""

from __future__ import annotations

import pandas as pd
import pytest

from opt_portfolio.factor.dsl.context import PanelContext
from opt_portfolio.factor.library._composites import ALTMAN_DISTRESS, altman_z_expr
from opt_portfolio.factor.universe.filters import UniverseConfig, build_universe

QUARTERS = pd.date_range("2020-03-31", periods=6, freq="QE")
LAG = pd.Timedelta(days=40)
CAL = pd.bdate_range("2020-01-01", "2021-12-31")

#: 종목별 분기 값 — 플로우(revenue·ebit)는 한 분기 값, 나머지는 분기말 잔액
FIRMS: dict[str, dict[str, float]] = {
    # 연간 매출/자산 1.0, 연간 EBIT/자산 0.08 — 리뷰 CM-1 의 산술 예시
    "HEALTHY": {
        "revenue": 25.0,
        "ebit": 2.0,
        "assets": 100.0,
        "workingcapital": 10.0,
        "retearn": 10.0,
        "liabilities": 100.0,
        "mcap": 100.0,
    },
    "DISTRESSED": {
        "revenue": 10.0,
        "ebit": -1.0,
        "assets": 100.0,
        "workingcapital": 0.0,
        "retearn": -20.0,
        "liabilities": 150.0,
        "mcap": 50.0,
    },
}


def _textbook_z(firm: dict[str, float], flow_quarters: int) -> float:
    """Altman(1968) 원식. flow_quarters 분기치 플로우를 쓴다(연간 = 4).

    Args:
        firm: 종목의 분기 값 사전.
        flow_quarters: 매출·EBIT 에 곱할 분기 수.

    Returns:
        Z 값.
    """
    ta = firm["assets"]
    return (
        1.2 * firm["workingcapital"] / ta
        + 1.4 * firm["retearn"] / ta
        + 3.3 * firm["ebit"] * flow_quarters / ta
        + 0.6 * firm["mcap"] / firm["liabilities"]
        + 1.0 * firm["revenue"] * flow_quarters / ta
    )


def _ctx() -> PanelContext:
    """두 종목이 매 분기 같은 값을 분기말 + 40일에 공시하는 컨텍스트.

    Returns:
        Altman 구성 필드와 일별 close·mcap 을 갖는 컨텍스트 (meta 없음).
    """
    tickers = list(FIRMS)
    quarterly = {
        name: pd.DataFrame({t: FIRMS[t][name] for t in tickers}, index=QUARTERS)
        for name in ("revenue", "ebit", "assets", "workingcapital", "retearn", "liabilities")
    }
    availability = pd.DataFrame(dict.fromkeys(tickers, QUARTERS + LAG), index=QUARTERS)
    mcap = pd.DataFrame({t: FIRMS[t]["mcap"] for t in tickers}, index=CAL)
    return PanelContext(
        quarterly=quarterly,
        availability=availability,
        daily={"close": pd.DataFrame(10.0, index=CAL, columns=tickers), "mcap": mcap},
        calendar=CAL,
    )


#: 4번째 분기가 공시된 첫 거래일 — 여기서부터 TTM 이 선다
FOURTH_FILED = CAL[CAL >= QUARTERS[3] + LAG][0]
#: 3번째 분기만 공시된 거래일 — TTM 이 아직 없다
THIRD_ONLY = CAL[(CAL >= QUARTERS[2] + LAG) & (CAL < QUARTERS[3] + LAG)][0]


class TestAltmanUsesAnnualFlows:
    def test_matches_textbook_annual_z(self) -> None:
        z = _ctx().eval_daily(altman_z_expr())
        for ticker, firm in FIRMS.items():
            assert z.loc[FOURTH_FILED, ticker] == pytest.approx(_textbook_z(firm, 4))

    def test_healthy_firm_is_not_pushed_below_distress_cut(self) -> None:
        """한 분기 값이면 1.18 로 부실 판정, 연간 값이면 2.12 로 회색지대."""
        healthy = FIRMS["HEALTHY"]
        assert _textbook_z(healthy, 1) < ALTMAN_DISTRESS <= _textbook_z(healthy, 4)  # 전제

        z = _ctx().eval_daily(altman_z_expr())
        assert z.loc[FOURTH_FILED, "HEALTHY"] == pytest.approx(2.124)
        assert z.loc[FOURTH_FILED, "HEALTHY"] >= ALTMAN_DISTRESS

    def test_nan_until_four_quarters_filed(self) -> None:
        z = _ctx().eval_daily(altman_z_expr())
        assert z.loc[THIRD_ONLY].isna().all()


class TestDistressFilterUsesTtmZ:
    CONFIG = UniverseConfig(
        index_membership=None,
        exclude_financials=False,
        exclude_china=False,
        exclude_ptp=False,
        min_price_usd=0.0,
        min_adv_usd=0.0,
    )

    def test_keeps_healthy_and_drops_distressed(self) -> None:
        mask = build_universe(_ctx(), self.CONFIG)
        assert bool(mask.loc[FOURTH_FILED, "HEALTHY"])
        assert not bool(mask.loc[FOURTH_FILED, "DISTRESSED"])

    def test_missing_z_passes(self) -> None:
        """TTM 이 아직 없으면 확인된 부실이 아니므로 통과한다."""
        mask = build_universe(_ctx(), self.CONFIG)
        assert bool(mask.loc[THIRD_ONLY].all())
