"""
시점 기준 지수 편입 (#145) — 유니버스가 그날의 구성종목만 남기는가.

"한 번이라도 S&P 500 에 든 종목" 고정 목록은 나중에 편입될 만큼 컸다는 미래 정보를
처음부터 후보 자격에 넣었다(E안 Sharpe 0.881 → 0.327). 여기서 지키는 것:

- 편입 전·편출 후 날짜에는 후보가 아니다 (분기 스냅샷 사이의 이벤트까지).
- 첫 스냅샷 이전을 첫 스냅샷으로 채우지 않는다(그건 미래 구성이다).
- 이력이 없으면 지수 조건을 조용히 끄지 않는다.
- 미래 정보가 섞이는 'sp500_ever' 는 이름으로만 고를 수 있고 경고한다.
- 기본값이 시점 기준이다 — 설정에 아무것도 안 쓰면 'sp500'.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd
import pytest

from opt_portfolio.factor.config_schema import parse_strategy
from opt_portfolio.factor.data.store import PITStore
from opt_portfolio.factor.dsl.context import MissingDataError, PanelContext
from opt_portfolio.factor.universe.filters import UniverseConfig, build_universe
from opt_portfolio.factor.universe.membership import (
    ever_members,
    membership_index,
    reconstruct_membership,
)

CAL = pd.bdate_range("2020-01-01", "2020-12-31")


def _events() -> pd.DataFrame:
    """AAA·BBB 는 처음부터 구성종목, CCC 는 2020-05-15 편입, BBB 는 같은 날 편출.

    스냅샷은 2020-03-31(AAA·BBB)·2020-06-30(AAA·CCC). 첫 스냅샷 이전 2020-02-14 에 DDD 가
    편출됐다 — 그 전에는 DDD 가 구성종목이었다.
    """
    rows = [
        ("2020-03-31", "historical", "AAA"),
        ("2020-03-31", "historical", "BBB"),
        ("2020-06-30", "historical", "AAA"),
        ("2020-06-30", "historical", "CCC"),
        ("2020-05-15", "added", "CCC"),
        ("2020-05-15", "removed", "BBB"),
        ("2020-02-14", "removed", "DDD"),
        ("2020-02-14", "added", "BBB"),
        ("2020-09-10", "current", "ZZZ"),
    ]
    return pd.DataFrame(rows, columns=["date", "action", "ticker"])


class TestReconstruct:
    def test_events_between_snapshots_apply_on_their_date(self) -> None:
        m = reconstruct_membership(_events(), CAL)

        assert not m.loc["2020-05-14", "CCC"], "편입 발효일 전에 후보가 됐다 — 미래 편입"
        assert m.loc["2020-05-15", "CCC"]
        assert m.loc["2020-05-14", "BBB"]
        assert not m.loc["2020-05-15", "BBB"], "편출 뒤에도 남았다"

    def test_before_first_snapshot_undoes_events_instead_of_backfilling(self) -> None:
        """옛 민감도 스크립트는 첫 스냅샷을 앞으로 채웠다(bfill) — BBB 를 편입 전부터 넣었다."""
        m = reconstruct_membership(_events(), CAL)

        assert m.loc["2020-02-13", "DDD"], "편출 전 구성종목이 빠졌다"
        assert not m.loc["2020-02-13", "BBB"], "편입 전 종목이 첫 스냅샷에서 거꾸로 채워졌다"
        assert m.loc["2020-02-14", "BBB"]
        assert not m.loc["2020-02-14", "DDD"]

    def test_snapshot_resets_drift(self, caplog: pytest.LogCaptureFixture) -> None:
        """이벤트가 빠져도 다음 스냅샷에서 되맞추고, 어긋남을 로그로 남긴다."""
        events = _events()
        events = events[~((events["action"] == "added") & (events["ticker"] == "CCC"))]
        with caplog.at_level(logging.INFO):
            m = reconstruct_membership(events, CAL)

        assert not m.loc["2020-06-29", "CCC"]
        assert m.loc["2020-06-30", "CCC"], "스냅샷이 구성을 되맞추지 않았다"
        assert "최대 1종목" in caplog.text

    def test_unknown_ticker_column_is_all_false(self) -> None:
        m = reconstruct_membership(_events(), CAL, tickers=["AAA", "NOPE"])

        assert list(m.columns) == ["AAA", "NOPE"]
        assert not m["NOPE"].any()
        assert m["AAA"].all()

    def test_no_snapshot_fails_loudly(self) -> None:
        events = _events()
        with pytest.raises(ValueError, match="historical"):
            reconstruct_membership(events[events["action"] != "historical"], CAL)

    def test_ever_members_is_a_superset(self) -> None:
        assert ever_members(_events()) == {"AAA", "BBB", "CCC", "DDD"}

    def test_membership_index(self) -> None:
        assert membership_index("sp500") == "sp500"
        assert membership_index("sp500_ever") == "sp500"
        with pytest.raises(ValueError, match="nasdaq100"):
            membership_index("nasdaq100")


def _ctx(with_membership: bool = True) -> PanelContext:
    tickers = ["AAA", "BBB", "CCC", "XXX"]
    close = pd.DataFrame(10.0, index=CAL, columns=tickers)
    members = {"sp500": reconstruct_membership(_events(), CAL, tickers)} if with_membership else {}
    return PanelContext(daily={"close": close}, index_membership=members)


#: 지수 조건만 남기고 나머지 필터를 끈 설정
_ONLY_INDEX = {
    "exclude_financials": False,
    "exclude_distressed": False,
    "exclude_china": False,
    "exclude_ptp": False,
    "min_price_usd": 0.0,
    "min_adv_usd": 0.0,
}


class TestBuildUniverse:
    def test_default_is_point_in_time_sp500(self) -> None:
        assert UniverseConfig().index_membership == "sp500"
        config = parse_strategy({"factors": ["SIZE"]}, source="t")
        assert config.universe.index_membership == "sp500"

    def test_masks_non_members_on_each_day(self) -> None:
        mask = build_universe(_ctx(), UniverseConfig(**_ONLY_INDEX))

        assert not mask.loc["2020-05-14", "CCC"]
        assert mask.loc["2020-05-15", "CCC"]
        assert not mask["XXX"].any(), "지수에 한 번도 없던 종목이 후보가 됐다"

    def test_missing_history_fails_instead_of_switching_off(self) -> None:
        with pytest.raises(MissingDataError, match="index_membership"):
            build_universe(_ctx(with_membership=False), UniverseConfig(**_ONLY_INDEX))

    def test_null_turns_index_condition_off(self) -> None:
        mask = build_universe(
            _ctx(with_membership=False), UniverseConfig(**_ONLY_INDEX, index_membership=None)
        )
        assert mask.all().all()

    def test_ever_is_lookahead_and_warns(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING):
            mask = build_universe(
                _ctx(), UniverseConfig(**_ONLY_INDEX, index_membership="sp500_ever")
            )

        assert mask.loc["2020-01-02", "CCC"], "ever 는 편입 전 날짜에도 후보다 — 그래서 미래 정보다"
        assert not mask["XXX"].any()
        assert "미래 정보" in caplog.text

    def test_unknown_name_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="index_membership"):
            UniverseConfig(index_membership="sp5OO")


def _store(tmp_path: Path) -> PITStore:
    """세 종목 — BIG(시총 5억, 지수 편입), SMALL(시총 5천만, 밴드 안), PREF(우선주)."""
    store = PITStore(str(tmp_path / "s.duckdb"))
    dates = pd.bdate_range("2020-01-01", periods=5)
    rows = []
    for t, mcap, px in (("BIG", 5e8, 50.0), ("SMALL", 5e7, 3.0), ("PREF", 5e7, 25.0)):
        for d in dates:
            rows.append(
                {"ticker": t, "date": d, "close": px, "closeunadj": px, "volume": 1e6, "mcap": mcap}
            )
    store.upsert_prices(pd.DataFrame(rows))
    store.upsert_tickers(
        pd.DataFrame(
            {
                "ticker": ["BIG", "SMALL", "PREF"],
                "category": [
                    "Domestic Common Stock",
                    "ADR Common Stock",
                    "Domestic Preferred Stock",
                ],
            }
        )
    )
    store.upsert_sp500(
        pd.DataFrame(
            {
                "date": [pd.Timestamp("2019-12-31")],
                "action": ["historical"],
                "ticker": ["BIG"],
            }
        )
    )
    return store


class TestStoreCandidates:
    def test_index_candidates_are_ever_members(self, tmp_path: Path) -> None:
        with _store(tmp_path) as store:
            assert store.candidate_tickers(index="sp500") == ["BIG"]

    def test_band_candidates_are_common_stocks_that_ever_satisfied_the_band(
        self, tmp_path: Path
    ) -> None:
        with _store(tmp_path) as store:
            assert store.candidate_tickers(min_mcap_usd=1e7, max_mcap_usd=1e8) == ["SMALL"]
            assert store.candidate_tickers(min_mcap_usd=1e7, min_price_usd=5.0) == ["BIG"]

    def test_empty_candidates_fail_loudly(self, tmp_path: Path) -> None:
        with _store(tmp_path) as store, pytest.raises(MissingDataError):
            store.candidate_tickers(min_mcap_usd=1e12)

    def test_build_context_loads_point_in_time_membership(self, tmp_path: Path) -> None:
        with _store(tmp_path) as store:
            ctx = store.build_context(index_memberships=("sp500",))

        members = ctx.index_membership["sp500"]
        assert members["BIG"].all()
        assert not members["SMALL"].any()


@pytest.mark.parametrize(("end", "warned"), [("2020-06-15", False), ("2020-09-30", True)])
def test_outdated_history_is_reported(caplog, end: str, warned: bool) -> None:
    """이력 갱신이 멈추면 옛 구성을 영원히 쓴다 — 조용히 지나가지 않는다."""
    events = pd.DataFrame(
        {"date": ["2020-03-31"] * 2, "action": ["historical"] * 2, "ticker": ["A", "B"]}
    )
    with caplog.at_level("WARNING"):
        reconstruct_membership(events, pd.bdate_range("2020-03-31", end), None)
    assert ("지수 편입 이력이 2020-03-31 에서 끝났는데" in caplog.text) is warned
