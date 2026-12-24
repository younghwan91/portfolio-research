"""PIT 스토어 — 스키마 성장, 읽기 전용 열기, 업서트 계수, 조립 경로의 회귀 테스트.

ST-n·B-n·IO-n·A 1-n 은 `docs/superpowers/plans/2026-12-07-findings-ledger.md` 의 행 ID 다.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd
import pytest

from opt_portfolio.factor.data.schema import FIELDS
from opt_portfolio.factor.data.store import META_FIELDS, PRICE_FIELDS, PITStore, ReadOnlyStoreError
from opt_portfolio.factor.dsl.context import MissingDataError
from tests.factor.conftest import BENCH, populate


def _file_store(tmp_path: Path) -> Path:
    """합성 데이터로 채운 파일 스토어를 만들고 닫는다.

    Args:
        tmp_path: pytest 임시 디렉터리.

    Returns:
        DuckDB 파일 경로.
    """
    db = tmp_path / "s.duckdb"
    with PITStore(db) as store:
        populate(store)
    return db


def _day(text: str) -> pd.Timestamp:
    """테스트용 날짜.

    Args:
        text: `YYYY-MM-DD` 또는 시각이 붙은 문자열.

    Returns:
        시간대 없는 Timestamp.
    """
    return pd.Timestamp(text)


class TestSchemaGrowth:
    """스키마가 자란 뒤 옛 DB 를 열었을 때 조용히 어긋나지 않는다 (CLAUDE.md §1)."""

    def test_missing_column_is_added_and_announced(self, tmp_path, caplog) -> None:
        """`CREATE TABLE IF NOT EXISTS` 는 기존 표에 컬럼을 안 만든다 — 그래서 붙인다.

        붙이지 않으면 업서트가 깨지거나, 더 나쁘게 그 필드가 조용히 빈 채로 남는다.
        """
        db = tmp_path / "old.duckdb"
        # 옛 스키마 — permaticker 가 없던 시절
        old = [f for f in META_FIELDS if f != "permaticker"]
        con = duckdb.connect(str(db))
        cols = ", ".join(f'"{f}" VARCHAR' for f in old)
        con.execute(f"CREATE TABLE tickers (ticker VARCHAR NOT NULL, {cols})")
        con.execute("INSERT INTO tickers (ticker) VALUES ('FOXA')")
        con.close()

        with caplog.at_level(logging.WARNING):
            store = PITStore(db)
        have = {
            str(r[0])
            for r in store.conn.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'tickers'"
            ).fetchall()
        }
        assert "permaticker" in have, "없던 컬럼이 붙어야 한다"
        assert set(META_FIELDS) <= have

        # 기존 행은 남고, 새 컬럼은 비어 있다 — 값을 지어내지 않는다
        row = store.conn.execute("SELECT ticker, permaticker FROM tickers").fetchall()
        assert row == [("FOXA", None)]

        # **붙였으면 말한다**
        assert any("permaticker" in r.getMessage() for r in caplog.records), caplog.text
        store.close()

    def test_upsert_does_not_drop_rows_missing_a_new_field(self, tmp_path) -> None:
        """새 필드가 없는 행도 **떨어지지 않는다** — 행수가 줄면 빌드 게이트가 막힌다.

        quant-airflow 의 `sharadar_build` 는 tickers 행수가 5% 넘게 줄면 그날 공개를
        막는다. `_upsert` 의 `required` 는 키(`ticker`)뿐이라 `permaticker` 결측은
        행 제외 사유가 아니다 — 그 사실을 여기서 붙잡아 둔다.
        """
        store = PITStore(tmp_path / "s.duckdb")
        # permaticker 열이 아예 없는 프레임 (옛 어댑터가 주던 모양)
        df = pd.DataFrame({"ticker": ["FOXA", "FOX", "CRD.B"], "sector": ["a", "b", "c"]})
        assert store.upsert_tickers(df) == 3, "새 필드가 없어도 3행 전부 들어간다"

        rows = store.conn.execute("SELECT ticker, permaticker FROM tickers ORDER BY 1").fetchall()
        assert [r[0] for r in rows] == ["CRD.B", "FOX", "FOXA"]
        assert all(r[1] is None for r in rows), "없는 값을 지어내지 않는다"
        store.close()

    def test_the_share_class_key_is_relatedtickers_not_permaticker(self) -> None:
        """**`permaticker` 는 클래스를 묶지 못한다** — 2026-08-27 원본 확인으로 뒤집힌 전제.

        Sharadar tickers.csv 실측:
            FOX=111122  vs FOXA=111125
            CRD.B=119318 vs CRD.A=199806
            HVT.A=119307 vs HVT=199171
        전부 다르다. 묶는 것은 `relatedtickers`(형제 티커 목록)와 `secfilings` 안의 CIK 다
        (CRD.A·CRD.B 둘 다 CIK=0000025475).

        이 테스트는 스키마가 **실제로 묶이는 필드**를 싣고 있는지 붙잡아 둔다.
        """
        assert FIELDS["relatedtickers"].vendor["sharadar"] == "relatedtickers"
        assert FIELDS["secfilings"].vendor["sharadar"] == "secfilings"
        # permaticker 도 싣지만 용도가 다르다 — 개명 추적
        assert "개명" in FIELDS["permaticker"].desc

    def test_reingest_fills_an_added_column_and_updates_values(self, tmp_path) -> None:
        """ST-15: 메타 재적재가 기존 행을 갱신한다 — 붙인 컬럼도, 바뀐 값도.

        예전에는 `merge_fields=False` 라 기존 티커 행을 영원히 건드리지 않아서, 오래 사는
        스토어(`us_micro.local.duckdb`)에 메타를 다시 넣어도 섹터 재분류·폐지 플래그가
        반영되지 않았다. 이 테스트는 그 동작을 고정하던 옛 테스트를 뒤집은 것이다.
        들어온 프레임에 없는 컬럼(여기서는 두 번째 적재의 `industry`)은 그대로 둔다.
        """
        store = PITStore(tmp_path / "s.duckdb")
        store.upsert_tickers(
            pd.DataFrame({"ticker": ["FOXA"], "sector": ["a"], "industry": ["media"]})
        )
        written = store.upsert_tickers(
            pd.DataFrame({"ticker": ["FOXA"], "permaticker": ["199059"], "sector": ["b"]})
        )
        got = store.conn.execute("SELECT permaticker, sector, industry FROM tickers").fetchall()
        assert got == [("199059", "b", "media")]
        assert written == 1, "갱신도 쓴 행으로 센다"
        store.close()

    def test_batch_duplicates_keep_the_first_row_in_input_order(self) -> None:
        """ST-15: 배치 안 같은 티커는 입력 순서상 첫 행이 남는다 (안정 정렬).

        단일 컬럼 `sort_values` 의 기본값(quicksort)은 안정 정렬이 아니라, 같은 티커가
        여러 번 오면 어느 행이 `keep="first"` 로 남을지 입력 순서로 정해지지 않았다.
        """
        with PITStore(":memory:") as store:
            n = 300
            df = pd.DataFrame(
                {"ticker": [f"T{i % 7}" for i in range(n)], "sector": [str(i) for i in range(n)]}
            )
            store.upsert_tickers(df)
            got = dict(store.conn.execute("SELECT ticker, sector FROM tickers").fetchall())
        assert got == {f"T{k}": str(k) for k in range(7)}

    def test_opening_a_current_db_adds_nothing(self, tmp_path) -> None:
        """이미 최신이면 아무것도 하지 않는다 — 열 때마다 ALTER 를 치지 않는다."""
        db = tmp_path / "new.duckdb"
        PITStore(db).close()
        store = PITStore(db)
        assert store._add_missing_columns("tickers", dict.fromkeys(META_FIELDS, "VARCHAR")) == []
        store.close()


class TestReadOnly:
    """ST-4: 읽기 명령은 쓰기 잠금·DDL 없이 연다.

    정본 스토어 `~/data/us_micro.duckdb` 는 다른 uid 소유 644 라 이 계정이 쓸 수 없는데,
    `PITStore` 가 늘 쓰기 모드로 열어서 `opt-factor status` 조차 Permission denied 였다.
    """

    @pytest.mark.skipif(
        hasattr(os, "geteuid") and os.geteuid() == 0, reason="root 는 권한 비트를 무시한다"
    )
    def test_reads_a_file_this_account_cannot_write(self, tmp_path) -> None:
        db = _file_store(tmp_path)
        os.chmod(db, 0o400)  # read-only for the owner; nobody else needs access
        try:
            with PITStore(db, read_only=True) as store:
                cov = store.coverage().set_index("table")
                assert cov.loc["prices", "rows"] > 0
                ctx = store.build_context(price_fields=("close",), benchmark=BENCH)
                assert "close" in ctx.daily
                assert "benchmark_return" in ctx.meta
        finally:
            os.chmod(db, 0o600)

    def test_old_schema_is_reported_not_altered(self, tmp_path, caplog) -> None:
        """읽기만으로 옛 DB 의 스키마가 바뀌지 않는다 — 어긋남은 경고로 알린다."""
        db = tmp_path / "old.duckdb"
        PITStore(db).close()
        con = duckdb.connect(str(db))
        con.execute("DROP TABLE insiders")
        con.execute('ALTER TABLE tickers DROP COLUMN "permaticker"')
        con.close()

        with caplog.at_level(logging.WARNING):
            store = PITStore(db, read_only=True)
        assert "insiders" in caplog.text
        assert "permaticker" in caplog.text

        columns = {
            str(r[0])
            for r in store.conn.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'tickers'"
            ).fetchall()
        }
        table_rows = store.conn.execute("SELECT table_name FROM information_schema.tables")
        tables = {str(r[0]) for r in table_rows.fetchall()}
        assert "permaticker" not in columns, "읽기 전용인데 ALTER 했다"
        assert "insiders" not in tables, "읽기 전용인데 CREATE 했다"

        cov = store.coverage().set_index("table")
        assert cov.loc["insiders", "rows"] == 0
        ctx = store.build_context()
        assert "SF2" not in ctx.availability_by_source
        store.close()

    def test_writes_are_refused(self, tmp_path) -> None:
        db = tmp_path / "s.duckdb"
        PITStore(db).close()
        prices = pd.DataFrame({"ticker": ["A"], "date": [_day("2024-01-02")], "close": [1.0]})
        actions = pd.DataFrame({"ticker": ["A"], "date": ["2024-01-02"], "action": ["listed"]})
        with PITStore(db, read_only=True) as store:
            with pytest.raises(ReadOnlyStoreError):
                store.upsert_prices(prices)
            with pytest.raises(ReadOnlyStoreError):
                store.upsert_actions(actions)
            with pytest.raises(ReadOnlyStoreError):
                store.rescale_prices({"A": 0.5})

    def test_needs_an_existing_file(self, tmp_path) -> None:
        """오타 경로로 읽기 전용 열기를 하면 빈 DB 를 만들지 않고 실패한다."""
        missing = tmp_path / "nope.duckdb"
        with pytest.raises(FileNotFoundError):
            PITStore(missing, read_only=True)
        assert not missing.exists()
        with pytest.raises(ValueError, match="인메모리"):
            PITStore(":memory:", read_only=True)


class TestResourceLimits:
    """IO-3: DuckDB `memory_limit`·`threads` 를 정할 수 있다 (기본값은 물리 RAM 의 80%)."""

    def test_limits_are_applied(self) -> None:
        with PITStore(":memory:", memory_limit="1GB", threads=2) as store:
            threads = store.conn.execute("SELECT current_setting('threads')").fetchone()
            limited = store.conn.execute("SELECT current_setting('memory_limit')").fetchone()
        with PITStore(":memory:") as store:
            default = store.conn.execute("SELECT current_setting('memory_limit')").fetchone()
        assert threads is not None
        assert int(threads[0]) == 2
        assert limited != default

    def test_rejects_zero_threads(self) -> None:
        with pytest.raises(ValueError, match="threads"):
            PITStore(":memory:", threads=0)


class TestListedTickers:
    """ST-3: 스토어 유니버스는 `tickers` 테이블에서 나온다."""

    def test_tickers_table_only_store(self) -> None:
        """데이터 계약 §4-1: TICKERS 만 적재한 시점에도 유니버스가 비지 않는다.

        `known_tickers()` 는 가격·재무가 있는 종목만 보므로 파일럿 적재(AAA)로 좁혀진다.
        """
        with PITStore(":memory:") as store:
            store.upsert_tickers(
                pd.DataFrame({"ticker": ["ZZZ", "AAA", "DEAD"], "is_delisted": ["N", "N", "Y"]})
            )
            assert store.known_tickers() == []
            assert store.listed_tickers() == ["AAA", "DEAD", "ZZZ"]
            store.upsert_prices(
                pd.DataFrame({"ticker": ["AAA"], "date": [_day("2024-01-02")], "close": [1.0]})
            )
            assert store.known_tickers() == ["AAA"]
            assert store.listed_tickers() == ["AAA", "DEAD", "ZZZ"]


class _FailOnInsert:
    """INSERT 만 실패시키는 연결 대역 — DELETE 뒤 INSERT 가 깨지는 상황을 만든다."""

    def __init__(self, conn: duckdb.DuckDBPyConnection) -> None:
        self._conn = conn

    def execute(self, sql: str, *args: Any) -> Any:
        if sql.lstrip().upper().startswith("INSERT"):
            raise RuntimeError("INSERT 실패 주입")
        return self._conn.execute(sql, *args)

    def register(self, name: str, obj: object) -> Any:
        return self._conn.register(name, obj)

    def unregister(self, name: str) -> Any:
        return self._conn.unregister(name)


class TestEventUpsert:
    """actions·sp500 업서트 — 최신 우선, 한 트랜잭션, 키 결측 제거."""

    @staticmethod
    def _action(value: float, ticker: str | None = "A") -> pd.DataFrame:
        return pd.DataFrame(
            {"ticker": [ticker], "date": ["2024-01-02"], "action": ["delisted"], "value": [value]}
        )

    def test_later_load_wins(self) -> None:
        with PITStore(":memory:") as store:
            store.upsert_actions(self._action(1.0))
            store.upsert_actions(self._action(2.0))
            assert store.conn.execute("SELECT value FROM actions").fetchall() == [(2.0,)]

    def test_failed_insert_does_not_lose_existing_rows(self) -> None:
        """A 1-19: DELETE 가 커밋된 뒤 INSERT 가 실패하면 기존 행이 사라졌다."""
        store = PITStore(":memory:")
        store.upsert_actions(self._action(1.0))
        real = store.conn
        store.conn = _FailOnInsert(real)
        try:
            with pytest.raises(RuntimeError, match="주입"):
                store.upsert_actions(self._action(2.0))
        finally:
            store.conn = real
        assert real.execute("SELECT value FROM actions").fetchall() == [(1.0,)]
        store.close()

    def test_null_keys_are_dropped_with_warning(self, caplog) -> None:
        """ST-10: NULL ticker 행은 DELETE 가 못 지워 재적재마다 쌓였다."""
        df = pd.DataFrame(
            {
                "ticker": [None, "A", "B"],
                "date": ["2024-01-02", "2024-01-02", None],
                "action": ["listed", "listed", "listed"],
            }
        )
        with PITStore(":memory:") as store, caplog.at_level(logging.WARNING):
            assert store.upsert_actions(df) == 1
            assert store.upsert_actions(df) == 1
            rows = store.conn.execute("SELECT ticker FROM actions").fetchall()
        assert rows == [("A",)], "키 결측 행이 쌓이면 안 된다"
        assert "결측" in caplog.text


class TestUpsertAccounting:
    """ST-11·ST-12: 업서트가 몇 행을 왜 쓰고 버렸는지 숫자로 남긴다."""

    def test_daily_merge_counts_updated_rows_and_overwrites(self) -> None:
        """SEP 뒤 DAILY 병합이 '0행 적재' 로 보이던 문제 (ST-11).

        `COALESCE(새 값, 옛 값)` 은 빈 칸 채우기가 아니라 덮어쓰기다 — 들어온 프레임에
        없는 컬럼만 그대로 남는다.
        """
        day = _day("2024-01-02")
        with PITStore(":memory:") as store:
            sep = pd.DataFrame({"ticker": ["A", "B"], "date": [day, day], "close": [10.0, 20.0]})
            daily = pd.DataFrame({"ticker": ["A", "B"], "date": [day, day], "mcap": [1e9, 2e9]})
            assert store.upsert_prices(sep) == 2
            assert store.upsert_prices(daily) == 2, "병합도 쓴 행이다"
            stats = store.last_upsert
            assert stats is not None
            assert (stats.inserted, stats.updated) == (0, 2)

            store.upsert_prices(pd.DataFrame({"ticker": ["A"], "date": [day], "close": [11.0]}))
            got = store.conn.execute("SELECT close, mcap FROM prices WHERE ticker = 'A'").fetchone()
        assert got == (11.0, 1e9)

    def test_reduction_causes_are_counted(self, caplog) -> None:
        """ST-12: 배치 중복·숫자 변환 손실이 로그와 통계에 남는다."""
        df = pd.DataFrame(
            {
                "ticker": ["A", "A", "B", None],
                "calendardate": ["2024-03-31"] * 4,
                "datekey": ["2024-05-10", "2024-05-01", "2024-05-01", "2024-05-01"],
                "netinc": ["x", "5", "?", None],
            }
        )
        with PITStore(":memory:") as store, caplog.at_level(logging.INFO):
            assert store.upsert_fundamentals(df) == 2
            stats = store.last_upsert
            value = store.conn.execute(
                "SELECT netinc FROM fundamentals WHERE ticker = 'A'"
            ).fetchone()
        assert stats is not None
        assert stats.received == 4
        assert stats.dropped_null_key == 1
        assert stats.dropped_batch_dup == 1
        assert stats.coerced_to_nan == 2
        assert value == (5.0,), "배치 안에서는 가장 이른 datekey 행이 이긴다"
        assert "숫자로 읽을 수 없는" in caplog.text
        assert "배치 중복 1행" in caplog.text


class TestKeyIntegrity:
    """ST-14: DB 에 PK 가 없으니 키 유일성을 코드가 지키고, 사후에 확인한다."""

    def test_time_of_day_does_not_create_a_second_row(self) -> None:
        """시각이 붙은 날짜가 `DATE` 와 비교에서 어긋나 같은 키가 두 번 들어가던 경로."""
        with PITStore(":memory:") as store:
            store.upsert_prices(
                pd.DataFrame({"ticker": ["A"], "date": [_day("2024-01-02")], "close": [1.0]})
            )
            store.upsert_prices(
                pd.DataFrame({"ticker": ["A"], "date": [_day("2024-01-02 15:30")], "close": [2.0]})
            )
            assert store.conn.execute("SELECT close FROM prices").fetchall() == [(2.0,)]
            store.assert_unique_keys()

    def test_timezone_aware_dates_are_refused(self) -> None:
        stamp = pd.Timestamp("2024-01-02", tz="UTC")
        with PITStore(":memory:") as store, pytest.raises(ValueError, match="시간대"):
            store.upsert_prices(pd.DataFrame({"ticker": ["A"], "date": [stamp], "close": [1.0]}))

    def test_duplicate_keys_are_reported(self) -> None:
        """중복이 생기면 확인 메서드와 가격 조립이 둘 다 시끄럽게 실패한다."""
        with PITStore(":memory:") as store:
            store.upsert_prices(
                pd.DataFrame({"ticker": ["A"], "date": [_day("2024-01-02")], "close": [1.0]})
            )
            store.conn.execute(
                "INSERT INTO prices (ticker, date, close) VALUES ('A', DATE '2024-01-02', 2.0)"
            )
            with pytest.raises(ValueError, match="키 중복"):
                store.assert_unique_keys(["prices"])
            with pytest.raises(ValueError, match="같은 \\(ticker, date\\)"):
                store.build_context()


class TestCoverage:
    def test_reports_event_tables(self) -> None:
        """ST-16: 폐지일(`actions`)이 시점별 유니버스의 근거인데 status 에 안 보였다."""
        with PITStore(":memory:") as store:
            store.upsert_actions(
                pd.DataFrame(
                    {
                        "ticker": ["A", "B"],
                        "date": ["2024-01-02", "2024-02-01"],
                        "action": ["delisted", "listed"],
                    }
                )
            )
            store.upsert_sp500(
                pd.DataFrame({"ticker": ["A"], "date": ["2024-01-02"], "action": ["added"]})
            )
            cov = store.coverage().set_index("table")
        assert cov.loc["actions", "rows"] == 2
        assert cov.loc["actions", "tickers"] == 2
        assert cov.loc["sp500", "rows"] == 1


class TestBuildContextGuards:
    """ST-17: 조립 단계의 조용한 빈칸을 막는다."""

    def test_empty_ticker_list_is_not_everything(self, synth_store: PITStore) -> None:
        with pytest.raises(ValueError, match="빈 유니버스"):
            synth_store.build_context(tickers=[])

    def test_missing_benchmark_warns(self, synth_store: PITStore, caplog) -> None:
        with caplog.at_level(logging.WARNING):
            ctx = synth_store.build_context(tickers=["T00"], benchmark=BENCH)
        assert "benchmark_return" not in ctx.meta
        assert "벤치마크" in caplog.text

    def test_requested_but_empty_price_field_warns(self, synth_store: PITStore, caplog) -> None:
        with caplog.at_level(logging.WARNING):
            ctx = synth_store.build_context(price_fields=("close", "ev", "없는필드"))
        assert set(ctx.daily) == {"close"}
        assert "요청한 일별 필드 ['ev']" in caplog.text
        assert "없는필드" in caplog.text

    def test_only_the_default_dimension_is_loaded(self) -> None:
        """`'ARQ'` 리터럴 대신 `schema.DEFAULT_DIMENSION` 으로 거른다."""
        rows = [
            {"ticker": "A", "calendardate": "2024-03-31", "datekey": "2024-05-10", "netinc": 1.0},
            {
                "ticker": "A",
                "calendardate": "2024-03-31",
                "datekey": "2024-05-10",
                "dimension": "ART",
                "netinc": 4.0,
            },
        ]
        with PITStore(":memory:") as store:
            store.upsert_fundamentals(pd.DataFrame(rows[:1]))
            store.upsert_fundamentals(pd.DataFrame(rows[1:]))
            ctx = store.build_context()
        assert ctx.quarterly["netinc"].iloc[0, 0] == 1.0


def _sep_only_store(daily_until: str | None = None) -> PITStore:
    """가격(SEP)만 있고 DAILY(mcap)는 없거나 `daily_until` 까지만 있는 인메모리 스토어.

    Args:
        daily_until: DAILY 시총을 이 날짜까지만 병합한다. None 이면 DAILY 를 적재하지 않는다.

    Returns:
        2024-01-01 부터 20거래일, 티커 A 하나인 스토어. 닫는 것은 호출자 몫이다.
    """
    days = pd.bdate_range("2024-01-01", periods=20)
    store = PITStore(":memory:")
    store.upsert_prices(pd.DataFrame({"ticker": "A", "date": days, "close": 100.0, "volume": 1e6}))
    if daily_until is not None:
        held = days[days <= pd.Timestamp(daily_until)]
        store.upsert_prices(pd.DataFrame({"ticker": "A", "date": held, "mcap": 1e9}))
    return store


class TestDailyLoadGuard:
    """이슈 #120 (SC-4 잔여): DAILY 미적재를 조립 단계에서 시끄럽게 드러낸다.

    팩터 `requires` 와 전략 `subscribed` 는 mcap 을 "SEP" 로 묶으므로 구독 검사는 DAILY
    누락을 보지 못한다. 옛 `build_context` 는 mcap 없는 컨텍스트를 조용히 돌려줬고, 시총
    가중은 `market_caps=None` 으로, 시총 팩터는 빈 시총으로 빠졌다 (CLAUDE.md §1).
    DAILY 는 있는데 한 필드(`ev`)만 빈 경우는 경고로 남는다 —
    `TestBuildContextGuards.test_requested_but_empty_price_field_warns`.
    """

    def test_store_without_daily_raises(self) -> None:
        with _sep_only_store() as store, pytest.raises(MissingDataError, match="DAILY"):
            store.build_context()

    def test_cli_price_fields_raise_too(self) -> None:
        """`opt-factor backtest`·`optimize` 가 넘기는 필드 묶음 — mcap 을 명시한다."""
        with _sep_only_store() as store, pytest.raises(MissingDataError, match="--tables daily"):
            store.build_context(price_fields=("close", "closeunadj", "volume", "mcap"))

    def test_not_requesting_daily_fields_is_fine(self) -> None:
        with _sep_only_store() as store:
            ctx = store.build_context(price_fields=("close", "volume"))
        assert set(ctx.daily) == {"close", "volume"}

    def test_range_after_daily_ends_raises(self) -> None:
        """DAILY 가 앞 구간에만 있으면 그 뒤 범위만 조립할 때는 미적재와 같다."""
        with (
            _sep_only_store(daily_until="2024-01-10") as store,
            pytest.raises(MissingDataError, match="DAILY"),
        ):
            store.build_context(start="2024-01-15")

    def test_daily_ending_early_warns(self, caplog: pytest.LogCaptureFixture) -> None:
        """DAILY 가 가격보다 일찍 끝나면 끝 구간 시총이 빈다 — 멈추지 않고 경고한다."""
        with _sep_only_store(daily_until="2024-01-10") as store, caplog.at_level(logging.WARNING):
            ctx = store.build_context()
        assert "mcap" in ctx.daily
        assert "DAILY(mcap) 값이 2024-01-10 에서 끝나는데" in caplog.text
        assert "끝 12거래일" in caplog.text

    def test_normal_store_passes_quietly(
        self, synth_store: PITStore, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            ctx = synth_store.build_context(benchmark=BENCH)
        assert "mcap" in ctx.daily
        assert "DAILY" not in caplog.text


class TestQuarterlyFieldSelection:
    """B-9: 표현식이 쓰는 분기 필드만 SQL 에서 고른다."""

    def test_selected_fields_match_the_full_load(self, synth_store: PITStore) -> None:
        full = synth_store.build_context()
        some = synth_store.build_context(quarterly_fields={"netinc", "close", "sector"})

        assert set(some.quarterly) == {"netinc"}, "일별·메타 이름은 무시한다"
        assert set(some.availability_by_source) == {"SF1"}, "고른 필드가 없는 테이블은 안 읽는다"
        pd.testing.assert_frame_equal(some.quarterly["netinc"], full.quarterly["netinc"])
        pd.testing.assert_frame_equal(some.availability, full.availability)


def _old_load_prices(
    store: PITStore,
    start: str | None,
    end: str | None,
    tickers: list[str] | None,
    fields: tuple[str, ...] | None,
) -> dict[str, pd.DataFrame]:
    """B-5 전 `PITStore._load_prices` 그대로 — `ORDER BY date` + 필드마다 `pivot_table`."""
    clauses: list[str] = []
    params: list[str] = []
    if tickers:
        clauses.append(f"ticker IN ({', '.join('?' * len(tickers))})")
        params.extend(tickers)
    if start is not None:
        clauses.append("date >= ?")
        params.append(str(pd.Timestamp(start).date()))
    if end is not None:
        clauses.append("date <= ?")
        params.append(str(pd.Timestamp(end).date()))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    wanted = PRICE_FIELDS if fields is None else [f for f in PRICE_FIELDS if f in fields]
    cols = ", ".join(f'"{c}"' for c in ["ticker", "date", *wanted])
    raw = store.conn.execute(f"SELECT {cols} FROM prices {where} ORDER BY date", params).df()
    if raw.empty:
        return {}
    raw["date"] = pd.to_datetime(raw["date"])
    return {
        f: raw.pivot_table(index="date", columns="ticker", values=f, aggfunc="first")
        for f in wanted
        if f in raw.columns and raw[f].notna().any()
    }


def _tricky_store() -> PITStore:
    """`pivot_table(dropna=True)` 의 행·열 제거 규칙을 일부러 건드리는 가격 스토어.

    - CCC 는 close 가 전부 결측 → close 에서 열이 빠진다.
    - 4일째는 mcap 이 전 종목 결측 → mcap 에서 행이 빠진다.
    - ZZZ 는 5일째부터 상장, volume 은 전부 결측 → 필드가 빠진다.
    - DDD 는 다른 종목이 없는 날에 mcap 만 있다 (DAILY 에만 있는 날).

    Returns:
        인메모리 스토어.
    """
    rng = np.random.default_rng(7)
    days = pd.bdate_range("2024-01-01", periods=8)
    rows: list[dict[str, Any]] = []
    for i, day in enumerate(days):
        for ticker in ("AAA", "BB.B", "CCC", "ZZZ"):
            if ticker == "ZZZ" and i < 4:
                continue
            no_mcap = ticker in ("CCC", "ZZZ") or i == 3
            rows.append(
                {
                    "ticker": ticker,
                    "date": day,
                    "close": np.nan if ticker == "CCC" else float(rng.uniform(5, 50)),
                    "closeunadj": float(rng.uniform(5, 50)),
                    "mcap": np.nan if no_mcap else float(rng.uniform(1e8, 1e9)),
                    "volume": np.nan,
                }
            )
    rows.append(
        {
            "ticker": "DDD",
            "date": days[-1] + pd.offsets.BDay(1),
            "close": np.nan,
            "closeunadj": np.nan,
            "mcap": 3e8,
            "volume": np.nan,
        }
    )
    store = PITStore(":memory:")
    store.upsert_prices(pd.DataFrame(rows))
    return store


_LOAD_CASES: list[dict[str, Any]] = [
    {},
    {"fields": ("close", "mcap")},
    {"fields": ("volume",)},
    {"tickers": ["AAA", "CCC"]},
    {"tickers": ["NOPE"]},
    {"start": "2024-01-03", "end": "2024-01-09"},
    {"start": "2024-01-04", "fields": ("mcap",), "tickers": ["BB.B", "DDD", "ZZZ"]},
]


class TestLoadPricesEquivalence:
    """B-5: 정수 코드 산포가 옛 `pivot_table` 경로와 **같은 프레임**을 낸다.

    성능 수정이 연구 수치를 한 비트라도 움직이면 다른 실험이 되므로, 옛 경로를 테스트
    안에서 그대로 계산해 `check_exact=True` 로 비교한다.
    """

    @staticmethod
    def _compare(store: PITStore, case: dict[str, Any]) -> None:
        args = (case.get("start"), case.get("end"), case.get("tickers"), case.get("fields"))
        new = store._load_prices(*args)
        old = _old_load_prices(store, *args)
        assert list(new) == list(old)
        for field in old:
            pd.testing.assert_frame_equal(new[field], old[field], check_exact=True)

    @pytest.mark.parametrize("case", _LOAD_CASES)
    def test_tricky_store(self, case: dict[str, Any]) -> None:
        store = _tricky_store()
        try:
            self._compare(store, case)
        finally:
            store.close()

    def test_dropna_shapes_are_exercised(self) -> None:
        """위 비교가 헛돌지 않도록 — 행·열·필드 제거가 실제로 일어나는 모양인지 본다."""
        store = _tricky_store()
        try:
            got = store._load_prices(None, None, None, None)
        finally:
            store.close()
        assert "volume" not in got
        assert "CCC" not in got["close"].columns
        assert len(got["mcap"]) == len(got["close"]), "4일째가 빠지고 DDD 의 날이 더해진다"
        assert _day("2024-01-04") not in got["mcap"].index
        assert got["mcap"].index[-1] not in got["close"].index

    @pytest.mark.parametrize(
        "case",
        [{}, {"fields": ("close", "closeunadj", "volume", "mcap")}, {"tickers": ["T00", BENCH]}],
    )
    def test_synthetic_store(self, synth_store: PITStore, case: dict[str, Any]) -> None:
        self._compare(synth_store, case)
