"""
수정주가 소급 재조정 탐지 — 증분 적재로 가격이 조용히 썩는 것을 막는다.

벤더의 `closeadj` 는 분할·배당이 생기면 **과거 전체가 다시 계산된다.**
풀 히스토리를 한 번 받아두고 이후 최근 구간만 증분 적재하면:

    [1998 ~ 2021] 스토어에 남은 옛 계수  |  [2021 ~ 현재] 새로 받은 새 계수

경계에서 분할 배수만큼의 **가짜 수익률**이 하루 생긴다. 에러는 나지 않는다.
겹치는 날짜의 비율을 보면 재조정 여부와 그 계수를 알 수 있으므로,
비율이 1 이 아니면 재조정 이전 구간을 같은 계수로 맞춘다.

계수를 믿으려면 겹침이 `MIN_ADJUSTMENT_OVERLAP`(5)일 이상이어야 하고(ST-1),
믿지 못해 고치지 않을 때는 반드시 경고한다(ST-2).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from opt_portfolio.factor.data.store import MIN_ADJUSTMENT_OVERLAP, PITStore

#: 7거래일. 앞 6일이 저장분, 뒤 6일(겹치는 5일 + 새 하루)이 증분분이다.
DAYS = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2024-01-02", periods=7)]


def _prices(ticker: str, dates: list[str], closes: list[float]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ticker": ticker,
            "date": pd.to_datetime(dates),
            "close": closes,
            "closeunadj": closes,
        }
    )


def _history(ticker: str) -> pd.DataFrame:
    """저장분 — 하루 +2 씩 오르는 6거래일 (100, 102, …, 110)."""
    return _prices(ticker, DAYS[:6], [100.0 + 2.0 * i for i in range(6)])


def _incremental(ticker: str, factor: float) -> pd.DataFrame:
    """증분분 — 겹치는 5일을 `factor` 배로 다시 계산해 주고 새 하루를 붙인다."""
    return _prices(ticker, DAYS[1:], [(100.0 + 2.0 * i) * factor for i in range(1, 7)])


def _closes(store: PITStore, ticker: str) -> list[float]:
    rows = store.conn.execute(
        "SELECT close FROM prices WHERE ticker = ? ORDER BY date", [ticker]
    ).fetchall()
    return [r[0] for r in rows]


@pytest.fixture
def store():
    with PITStore(":memory:") as s:
        yield s


class TestDetectAdjustmentFactors:
    def test_overlap_fixture_is_long_enough(self) -> None:
        assert len(DAYS[1:6]) >= MIN_ADJUSTMENT_OVERLAP

    def test_no_split_gives_no_factor(self, store: PITStore) -> None:
        store.upsert_prices(_prices("AAPL", ["2024-01-02", "2024-01-03"], [100.0, 101.0]))
        incoming = _prices("AAPL", ["2024-01-03", "2024-01-04"], [101.0, 102.0])

        assert store.detect_adjustment_factors(incoming) == {}

    def test_two_for_one_split_detected(self, store: PITStore) -> None:
        """분할 후 벤더는 과거 수정주가를 절반으로 다시 준다."""
        store.upsert_prices(_history("AAPL"))

        factors = store.detect_adjustment_factors(_incremental("AAPL", 0.5))

        assert factors["AAPL"] == pytest.approx(0.5)

    def test_only_affected_tickers_reported(self, store: PITStore) -> None:
        store.upsert_prices(_history("AAPL"))
        store.upsert_prices(_history("MSFT"))
        incoming = pd.concat([_incremental("AAPL", 0.5), _incremental("MSFT", 1.0)])

        assert set(store.detect_adjustment_factors(incoming)) == {"AAPL"}

    def test_no_overlap_gives_no_factor(self, store: PITStore) -> None:
        """겹치는 날짜가 없으면 비교할 근거가 없다 — 추측하지 않는다."""
        store.upsert_prices(_prices("AAPL", ["2024-01-02"], [100.0]))
        incoming = _prices("AAPL", ["2024-02-01"], [50.0])

        assert store.detect_adjustment_factors(incoming) == {}

    def test_single_row_correction_is_not_taken_for_a_split(self, store: PITStore, caplog) -> None:
        """ST-1: 겹침이 1행이면 std=0 이라 어떤 비율이든 분할 계수로 받아들였다.

        일간 증분(`lastupdated.gte`)이 정정된 과거 가격 한 행만 가져오면, 그 정정 비율로
        티커 전체 이력을 재조정해 경계에 가짜 수익률을 만들었다. 이제는 경고만 하고
        이력을 고치지 않는다 — 정정 행 하나만 업서트로 바뀐다.
        """
        store.upsert_prices(_history("AAPL"))
        correction = _prices("AAPL", [DAYS[2]], [104.0 * 1.05])

        with caplog.at_level("WARNING"):
            factors = store.detect_adjustment_factors(correction)
        store.rescale_prices(factors)
        store.upsert_prices(correction)

        assert factors == {}
        assert "겹침이" in caplog.text
        assert "AAPL" in caplog.text
        expected = [100.0 + 2.0 * i for i in range(6)]
        expected[2] = 104.0 * 1.05
        assert _closes(store, "AAPL") == pytest.approx(expected)

    def test_min_overlap_is_a_parameter(self, store: PITStore) -> None:
        store.upsert_prices(_history("AAPL"))
        correction = _prices("AAPL", [DAYS[2]], [104.0 * 1.05])

        factors = store.detect_adjustment_factors(correction, min_overlap=1)

        assert factors["AAPL"] == pytest.approx(1.05)

    def test_inconsistent_ratios_are_reported(self, store: PITStore, caplog) -> None:
        """ST-2: 비율이 날짜마다 다르면 아무 말 없이 건너뛰었다.

        건너뛴 티커는 재조정 없이 업서트돼 이 메서드가 막으려던 경계 가짜 수익률이
        조용히 남는다. 고치지 않는 것은 맞지만 알리지 않는 것은 틀렸다.
        """
        store.upsert_prices(_history("AAPL"))
        incoming = _incremental("AAPL", 0.5)
        incoming.loc[incoming.index[:2], "close"] *= 2  # 앞 이틀은 옛 계수 그대로

        with caplog.at_level("WARNING"):
            factors = store.detect_adjustment_factors(incoming)

        assert factors == {}
        assert "날짜마다 달라" in caplog.text
        assert "AAPL" in caplog.text

    def test_non_positive_factor_is_refused(self, store: PITStore, caplog) -> None:
        """새 종가가 0 이면 계수 0 — 이력 전체를 0 으로 만들던 경로."""
        store.upsert_prices(_history("AAPL"))

        with caplog.at_level("WARNING"):
            factors = store.detect_adjustment_factors(_incremental("AAPL", 0.0))

        assert factors == {}
        assert "양의 유한수" in caplog.text


class TestRescalePrices:
    def test_rescale_applies_to_stored_history(self, store: PITStore) -> None:
        store.upsert_prices(_prices("AAPL", ["2024-01-02", "2024-01-03"], [100.0, 200.0]))

        store.rescale_prices({"AAPL": 0.5})

        assert _closes(store, "AAPL") == [50.0, 100.0]

    def test_rescale_leaves_unadjusted_close_alone(self, store: PITStore) -> None:
        """closeunadj 는 원시값이라 재조정 대상이 아니다 (페니스톡 필터용)."""
        store.upsert_prices(_prices("AAPL", ["2024-01-02"], [100.0]))

        store.rescale_prices({"AAPL": 0.5})

        got = store.conn.execute("SELECT closeunadj FROM prices WHERE ticker='AAPL'").fetchone()
        assert got[0] == 100.0

    def test_rescale_only_named_tickers(self, store: PITStore) -> None:
        store.upsert_prices(_prices("AAPL", ["2024-01-02"], [100.0]))
        store.upsert_prices(_prices("MSFT", ["2024-01-02"], [100.0]))

        store.rescale_prices({"AAPL": 0.5})

        got = store.conn.execute("SELECT close FROM prices WHERE ticker='MSFT'").fetchone()
        assert got[0] == 100.0

    def test_many_tickers_in_one_statement(self, store: PITStore) -> None:
        store.upsert_prices(_prices("AAPL", ["2024-01-02", "2024-01-03"], [100.0, 200.0]))
        store.upsert_prices(_prices("MSFT", ["2024-01-02"], [50.0]))

        assert store.rescale_prices({"AAPL": 0.5, "MSFT": 2.0}) == 3

        assert _closes(store, "AAPL") == [50.0, 100.0]
        assert _closes(store, "MSFT") == [100.0]

    @pytest.mark.parametrize("factor", [0.0, -0.5, float("nan"), float("inf")])
    def test_rejects_non_positive_or_non_finite(self, store: PITStore, factor: float) -> None:
        """ST-18: 계수 검증이 없어 0·음수·NaN 이 이력 전체를 망가뜨릴 수 있었다."""
        store.upsert_prices(_prices("AAPL", ["2024-01-02"], [100.0]))

        with pytest.raises(ValueError, match="양의 유한수"):
            store.rescale_prices({"AAPL": factor})

        assert _closes(store, "AAPL") == [100.0]


class TestEndToEnd:
    def test_incremental_update_after_split_has_no_fake_return(self, store: PITStore) -> None:
        """
        이 테스트가 이 기능의 존재 이유다.

        100 → 102 (실제 +2%) 로 움직이던 종목이 2:1 분할하면, 벤더는 과거를
        51 → 52 로 다시 준다. 재조정 없이 최근 구간만 덮어쓰면 스토어는
        100 → 51 이 되어 경계에 -49% 라는 가짜 수익률이 생긴다.
        """
        store.upsert_prices(_history("AAPL"))
        incoming = _incremental("AAPL", 0.5)

        store.rescale_prices(store.detect_adjustment_factors(incoming))
        store.upsert_prices(incoming)

        returns = pd.Series(_closes(store, "AAPL")).pct_change().dropna()

        assert (returns.abs() < 0.30).all(), f"경계에 가짜 수익률이 남았다: {list(returns)}"


class TestNullKeyRows:
    """
    벤더 데이터에 키가 빈 행이 실재한다 (DAILY 벌크 CSV 300만 행당 약 44건).

    NOT NULL 제약에 걸려 적재 전체가 죽거나, 조용히 사라지거나 둘 중
    하나인데 둘 다 안 된다 — 걸러내되 반드시 로그를 남긴다.
    """

    def test_null_ticker_rows_are_dropped_with_warning(self, store: PITStore, caplog) -> None:
        df = pd.DataFrame(
            {
                "ticker": ["AAPL", None],
                "date": pd.to_datetime(["2024-01-02", "2024-01-02"]),
                "close": [100.0, 50.0],
            }
        )

        with caplog.at_level("WARNING"):
            n = store.upsert_prices(df)

        assert n == 1, "정상 행은 들어가야 한다"
        assert "키 결측" in caplog.text, "조용히 버리면 안 된다"


class TestReconcileAdjustments:
    """이어 붙이면 경계가 깨지는 종목은 넣지 않는다 (2026-12-24 리뷰)."""

    def test_short_overlap_is_withheld_until_it_can_be_decided(self, store, caplog) -> None:
        store.upsert_prices(_history("AAPL"))
        store.upsert_prices(_history("MSFT"))
        split = pd.concat([_incremental("AAPL", 0.5).tail(3), _incremental("MSFT", 1.0)])

        for _ in range(2):  # 옛 구현은 첫 적재가 증거를 덮어 두 번째부터 조용했다
            caplog.clear()
            with caplog.at_level("WARNING"):
                kept, _n = store.reconcile_adjustments(split)
            store.upsert_prices(kept)
            assert set(kept["ticker"]) == {"MSFT"}
            assert "가격 적재 보류 1종목" in caplog.text

    def test_wider_overlap_repairs_a_withheld_ticker(self, tmp_path) -> None:
        path = tmp_path / "s.duckdb"
        with PITStore(path) as store:
            store.upsert_prices(_history("AAPL"))
            kept, _n = store.reconcile_adjustments(_incremental("AAPL", 0.5).tail(2))
            assert kept.empty
        with PITStore(path) as store:
            kept, n = store.reconcile_adjustments(_incremental("AAPL", 0.5))
            store.upsert_prices(kept)
            assert n > 0
            closes = pd.Series(_closes(store, "AAPL"))
        assert closes.pct_change().abs().max() < 0.05

    def test_correction_of_old_rows_still_goes_in(self, store) -> None:
        store.upsert_prices(_history("AAPL"))
        kept, n = store.reconcile_adjustments(_prices("AAPL", [DAYS[2]], [104.0 * 1.05]))
        assert (len(kept), n) == (1, 0)

    @pytest.mark.parametrize("price", [0.8, 3.0, 8.0])
    def test_rounding_of_a_cheap_stock_is_not_inconsistency(self, store, price) -> None:
        """소수 셋째 자리 반올림 때문에 1:10 병합이 보류되고 +900% 수익률이 남았다."""
        days = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2024-01-01", periods=30)]
        walk = price * np.exp(np.cumsum(np.random.default_rng(0).normal(0, 0.02, 30)))
        store.upsert_prices(_prices("REV", days[:20], list(np.round(walk[:20], 3))))
        kept, _n = store.reconcile_adjustments(
            _prices("REV", days[10:], list(np.round(walk[10:] * 10, 3)))
        )
        store.upsert_prices(kept)
        closes = pd.Series(_closes(store, "REV"))
        assert len(closes) == 30
        assert closes.pct_change().abs().max() < 0.1

    def test_full_reload_split_across_chunks_is_not_scaled_twice(self, store) -> None:
        days = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2024-01-01", periods=20)]
        store.upsert_prices(_prices("AAPL", days, [100.0] * 20))
        reload = _prices("AAPL", days, [50.0] * 20)
        for chunk in (reload.iloc[:3], reload.iloc[3:]):  # 청크 경계가 이력 앞쪽을 자른다
            kept, _n = store.reconcile_adjustments(chunk)
            store.upsert_prices(kept)
        assert _closes(store, "AAPL") == pytest.approx([50.0] * 20)


def test_reused_ticker_is_not_merged_into_the_old_company(store, caplog) -> None:
    meta = pd.DataFrame(
        {"ticker": ["ABC", "XYZ"], "permaticker": ["111", "5"], "name": ["Old", "X"]}
    )
    store.upsert_tickers(meta)
    fresh = pd.DataFrame(
        {"ticker": ["ABC", "XYZ"], "permaticker": ["999", "5"], "name": ["New", "Y"]}
    )
    for _ in range(2):
        caplog.clear()
        with caplog.at_level("WARNING"):
            store.upsert_tickers(fresh)
        assert "재사용된 티커 1개" in caplog.text
    names = dict(store.conn.execute("SELECT ticker, name FROM tickers").fetchall())
    assert names == {"ABC": "Old", "XYZ": "Y"}
