"""
PIT 스토어 — DuckDB 기반 bitemporal 저장소

테이블 구조 (전부 정규화 필드명 — 벤더 이름은 어댑터에서 끝난다):

| 테이블 | 키 | 내용 |
|---|---|---|
| fundamentals | (ticker, calendardate, dimension) | SF1 분기 재무 + datekey |
| institutions | (ticker, calendardate) | 13F 집계 + datekey (분기말+45일) |
| insiders | (ticker, calendardate) | 내부자 분기 집계 + datekey (분기말+3일) |
| prices | (ticker, date) | 일별 가격·거래량·시총 (SEP+DAILY 컬럼 병합) |
| tickers | (ticker) | 섹터·소재지·유형 메타 |
| actions | (ticker, date, action) | 분할·배당·상장·폐지 이벤트 |
| sp500 | (date, action, ticker) | S&P500 구성종목 이력 |

13F 와 내부자를 다른 테이블에 두는 이유: 같은 분기라도 공시 지연이
다르다 (+45일 vs +3일). 한 테이블에 datekey 하나로 합치면 둘 중 하나의
가용 시점이 왜곡된다 — 실데이터 적재에서 확인된 설계 결함의 수정.

같은 키가 다시 들어올 때의 규칙 (테이블마다 다르다):

- **분기 테이블 (최초 공시 우선)**: 같은 (ticker, calendardate) 에 공시가 여러 번
  오면 (정정공시) 시장이 처음 본 숫자를 남긴다 — 정정치를 쓰면 look-ahead 다.
  정확히는 **배치 안에서는 가장 이른 datekey 행**, **배치 사이에서는 먼저 적재된
  행**이 이긴다. 나중 배치가 더 이른 datekey 를 가져와도 무시되므로 결과가 적재
  순서에 의존한다. 값과 datekey 는 같은 벤더 행에서 함께 오므로 look-ahead 는
  생기지 않는다 — 늦은 공시일로 늦게 쓰일 뿐이라 보수적 방향이다 (ST-13).
- **prices·tickers (덮어쓰기 병합)**: 없는 키는 삽입, 있는 키는 들어온 값 중
  NULL 이 아닌 컬럼만 새 값으로 바꾼다 (`COALESCE(새 값, 옛 값)`). SEP 와 DAILY 가
  같은 가격 행의 다른 컬럼을 채우고, 메타는 현재 스냅샷이라 최신 값이 맞다.
- **actions·sp500 (최신 우선)**: 같은 키의 기존 행을 지우고 새 행을 넣는다.

DB 에는 PRIMARY KEY 가 없다 — 키 유일성은 업서트 코드가 보증하고,
`assert_unique_keys()` 로 사후 확인한다.

`build_context()` 는 소스별 datekey 를 분리해 넘긴다. 13F(+45일)와
실적공시의 지연 차이가 표현식 트리의 avail 전파로 이어진다.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from opt_portfolio.factor.data import schema
from opt_portfolio.factor.dsl.context import MissingDataError, PanelContext
from opt_portfolio.factor.universe.membership import ever_members, reconstruct_membership

logger = logging.getLogger(__name__)


def _quarterly_fields(sources: tuple[str, ...]) -> list[str]:
    """주어진 원천 테이블에서 오는 분기 그리드 표준 필드명을 고른다.

    Args:
        sources: 원천 테이블 이름들 (`schema.SourceTable` 값, 예: `("SF1",)`).

    Returns:
        정렬된 필드명 목록.
    """
    return sorted(
        s.name for s in schema.FIELDS.values() if s.grid == "quarterly" and s.source in sources
    )


FUND_FIELDS = _quarterly_fields(("SF1",))
INSTITUTION_FIELDS = _quarterly_fields(("SF3",))
INSIDER_FIELDS = _quarterly_fields(("SF2",))
PRICE_FIELDS = sorted(
    s.name for s in schema.FIELDS.values() if s.grid == "daily" and s.kind in ("price", "stock")
)
#: DAILY 에서 오는 일별 필드 (mcap·ev). SEP 와 따로 적재되므로 빠져도 가격은 멀쩡해 보인다 —
#: `build_context` 가 통째로 빈 경우를 잡는다 (SC-4 잔여, 이슈 #120).
DAILY_FIELDS = sorted(
    s.name for s in schema.FIELDS.values() if s.grid == "daily" and s.source == "DAILY"
)
META_FIELDS = sorted(s.name for s in schema.FIELDS.values() if s.kind == "meta") + ["name"]

#: 스토어 메타데이터 키 — 이 스토어의 가격이 폐지 종목을 빠뜨렸는지 (`"true"`/`"false"`).
#: 무료 가격 소스는 폐지 종목을 거의 주지 않는다 (`04-data-contract.md` §6, 이슈 #98 D1).
META_SURVIVORSHIP_BIASED = "survivorship_biased"

#: 생존편향 스토어로 만든 결과마다 붙는 경고 (리포트 머리·`optimize` 출력).
SURVIVORSHIP_WARNING = (
    "SURVIVORSHIP-BIASED DATA: 이 스토어의 가격은 폐지 종목 대부분을 빠뜨렸다 — "
    "성과가 낙관 쪽으로 기운다. Sharadar 수치와 비교하지 말 것 (04-data-contract.md §6)"
)
EVENT_COLUMNS = ("ticker", "date", "action", "value", "name", "contraticker")

#: 테이블별 업서트 키 — 같은 키의 행은 한 번만 남는다 (`_upsert` 는 최초 공시 우선,
#: 이벤트 테이블은 덮어쓰기). DDL 에는 PRIMARY KEY 가 없으므로 이 표가 키의 유일한 정의다.
TABLE_KEYS: dict[str, tuple[str, ...]] = {
    "fundamentals": ("ticker", "calendardate", "dimension"),
    "institutions": ("ticker", "calendardate"),
    "insiders": ("ticker", "calendardate"),
    "prices": ("ticker", "date"),
    "tickers": ("ticker",),
    "actions": ("ticker", "date", "action"),
    "sp500": ("date", "action", "ticker"),
}

#: 수정주가 재조정 계수를 믿기 위한 최소 겹침 일수 (ST-1). 겹침이 1행이면 표준편차가
#: 0 이라 일관성 검사가 무력하다 — 과거 가격 한 행의 정정이 분할 계수로 오인된다.
MIN_ADJUSTMENT_OVERLAP = 5

#: 벤더 수정주가의 소수 자릿수 (실측: 2026-08 이후 $20 미만 102,009행 모두 셋째 자리까지).
PRICE_DECIMALS = 3

#: 경고에 이름을 늘어놓는 최대 티커 수. 나머지는 개수만 적는다.
_LOG_TICKER_LIMIT = 20

#: 업서트에서 날짜로 정규화하는 키 컬럼.
_DATE_KEY_COLUMNS = ("date", "calendardate", "datekey")


class ReadOnlyStoreError(RuntimeError):
    """읽기 전용으로 연 스토어에 쓰기를 시도했을 때."""


@dataclass(frozen=True)
class UpsertStats:
    """업서트 한 번의 행 수 분해 — 어디서 몇 행이 줄었는지 (CLAUDE.md §1, ST-12).

    Attributes:
        table: 대상 테이블.
        received: 들어온 행 수.
        dropped_null_key: 키 결측으로 버린 행 수.
        dropped_batch_dup: 배치 안 같은 키 중복으로 버린 행 수.
        coerced_to_nan: 숫자로 읽을 수 없어 NaN 이 된 값 개수 (행이 아니라 칸).
        inserted: 새로 삽입한 행 수.
        updated: 기존 행을 갱신한 행 수 (병합 테이블만).
        skipped_existing: 이미 있는 키라 건너뛴 행 수 (최초 공시 우선 테이블).
    """

    table: str
    received: int = 0
    dropped_null_key: int = 0
    dropped_batch_dup: int = 0
    coerced_to_nan: int = 0
    inserted: int = 0
    updated: int = 0
    skipped_existing: int = 0

    @property
    def written(self) -> int:
        """삽입 + 갱신 — 이번 업서트가 실제로 쓴 행 수.

        Returns:
            `inserted + updated`.
        """
        return self.inserted + self.updated


def _expected_columns() -> dict[str, tuple[str, ...]]:
    """테이블별로 있어야 할 컬럼 — DDL 과 같은 출처(모듈 상수)에서 만든다.

    Returns:
        {테이블 이름: 컬럼명 튜플}.
    """
    quarterly_keys = ("ticker", "calendardate", "datekey")
    return {
        "fundamentals": (*quarterly_keys, "dimension", *FUND_FIELDS),
        "institutions": (*quarterly_keys, *INSTITUTION_FIELDS),
        "insiders": (*quarterly_keys, *INSIDER_FIELDS),
        "prices": ("ticker", "date", *PRICE_FIELDS),
        "tickers": ("ticker", *META_FIELDS),
        "actions": EVENT_COLUMNS,
        "sp500": ("date", "action", "ticker", "name", "contraticker"),
    }


_NO_MEMBERSHIP = (
    "시점 기준 편입을 만들 수 없다. `opt-factor ingest --tables sp500` 으로 적재하거나, 지수로 "
    '거르지 않으려면 설정에 "universe": {"index_membership": null} 을 적는다'
)


def _identifier(values: pd.Series) -> pd.Series:
    """식별자를 비교할 문자열로 — `199059`·`199059.0`·`"199059"` 를 같게 본다."""
    return values.astype(str).str.strip().str.removesuffix(".0")


def _head(names: Iterable[str]) -> str:
    """경고용 티커 목록 — 앞 `_LOG_TICKER_LIMIT` 개와 나머지 개수.

    Args:
        names: 티커(또는 항목) 이름들.

    Returns:
        `"A, B, C 외 N개"` 꼴의 문자열.
    """
    items = list(names)
    shown = ", ".join(items[:_LOG_TICKER_LIMIT])
    rest = len(items) - _LOG_TICKER_LIMIT
    return f"{shown} 외 {rest}개" if rest > 0 else shown


class PITStore:
    """벤더 중립 point-in-time 저장소.

    Attributes:
        path: DuckDB 파일 경로 (문자열). `":memory:"` 면 인메모리.
        read_only: True 면 읽기 전용 연결 — DDL 을 치지 않고 쓰기 메서드는 거부한다.
        conn: 열린 DuckDB 연결.
        last_upsert: 마지막 `_upsert` 의 행 수 분해. 아직 없으면 None.
    """

    def __init__(
        self,
        path: str | Path = ":memory:",
        *,
        read_only: bool = False,
        memory_limit: str | None = None,
        threads: int | None = None,
    ) -> None:
        """DuckDB 를 연다. 쓰기 모드면 테이블이 없을 때 만들고 없는 메타 컬럼도 붙인다.

        읽기 전용 모드(ST-4)는 파일을 `read_only=True` 로 열어 쓰기 권한이 없는 정본
        스토어(예: uid 가 다른 `~/data/us_micro.duckdb`)도 읽을 수 있게 한다. 그때는
        DDL·`ALTER` 대신 스키마를 대조만 하고, 어긋나면 경고한다 — 읽기만으로 옛 DB 의
        스키마가 바뀌지 않는다.

        Args:
            path: DuckDB 파일 경로. 기본 `":memory:"` (인메모리).
            read_only: True 면 읽기 전용으로 연다. 파일이 이미 있어야 한다.
            memory_limit: DuckDB `memory_limit` (예: `"4GB"`). None 이면 DuckDB 기본값
                (물리 RAM 의 80%) — 공유 머신에서는 지정한다 (IO-3).
            threads: DuckDB 작업 스레드 수. None 이면 DuckDB 기본값.

        Raises:
            ValueError: 인메모리를 읽기 전용으로 열거나 `threads < 1` 일 때.
            FileNotFoundError: 읽기 전용인데 파일이 없을 때 (새 파일을 만들지 않는다).
        """
        self.path = str(path)
        self.read_only = read_only
        #: 이 스토어를 연 동안 가격 적재를 보류한 티커와, 이력 첫날부터 다시 받는 중인 티커
        #: (`reconcile_adjustments`).
        self._withheld: set[str] = set()
        self._reloading: set[str] = set()
        if read_only:
            if self.path == ":memory:":
                raise ValueError("인메모리 스토어는 읽기 전용으로 열 수 없다 — 읽을 내용이 없다")
            if not Path(self.path).exists():
                raise FileNotFoundError(f"스토어가 없습니다: {self.path}")
        config: dict[str, str | bool | int | float | list[str]] = {}
        if memory_limit is not None:
            config["memory_limit"] = memory_limit
        if threads is not None:
            if threads < 1:
                raise ValueError(f"threads 는 1 이상이어야 한다: {threads}")
            config["threads"] = threads
        self.conn = duckdb.connect(self.path, read_only=read_only, config=config)
        self.last_upsert: UpsertStats | None = None
        if read_only:
            self._check_schema()
        else:
            self._init_schema()
        self._columns = self._read_columns()

    def close(self) -> None:
        """DuckDB 연결을 닫는다."""
        self.conn.close()

    def __enter__(self) -> PITStore:
        """컨텍스트 매니저 진입.

        Returns:
            이 스토어 자신.
        """
        return self

    def __exit__(self, *exc: object) -> None:
        """컨텍스트 매니저 종료 — 예외 여부와 무관하게 연결을 닫는다.

        Args:
            *exc: 예외 타입·값·트레이스백 (쓰지 않는다).
        """
        self.close()

    # ------------------------------------------------------------- 스키마 조회
    def _read_columns(self) -> dict[str, set[str]]:
        """DB 에 실제로 있는 스토어 테이블과 그 컬럼.

        Returns:
            {테이블 이름: 컬럼명 집합}. `TABLE_KEYS` 의 테이블 중 있는 것만.
        """
        rows = self.conn.execute(
            "SELECT table_name, column_name FROM information_schema.columns"
        ).fetchall()
        found: dict[str, set[str]] = {}
        for table, column in rows:
            if str(table) in TABLE_KEYS:
                found.setdefault(str(table), set()).add(str(column))
        return found

    def _has_table(self, table: str) -> bool:
        """스토어 테이블이 DB 에 있는지.

        Args:
            table: 테이블 이름.

        Returns:
            있으면 True. 쓰기 모드는 DDL 뒤라 항상 True 다.
        """
        return table in self._columns

    def _check_schema(self) -> list[str]:
        """읽기 전용 모드의 스키마 대조 — 고치지 않고 어긋남을 경고한다.

        Returns:
            어긋남 설명 목록 (`"sp500: 테이블 없음"`, `"tickers.permaticker"` 등).
            맞으면 빈 목록.
        """
        have = self._read_columns()
        problems: list[str] = []
        for table, columns in _expected_columns().items():
            if table not in have:
                problems.append(f"{table}: 테이블 없음")
                continue
            problems.extend(f"{table}.{c}" for c in columns if c not in have[table])
        if problems:
            logger.warning(
                "%s: 읽기 전용으로 열어 스키마를 고치지 않았다 — 현재 스키마와 다른 곳 %d개: "
                "%s. 없는 테이블은 빈 것으로, 없는 컬럼은 값이 없는 것으로 읽는다.",
                self.path,
                len(problems),
                _head(problems),
            )
        return problems

    def _require_writable(self, operation: str) -> None:
        """쓰기 전에 연결 모드를 확인한다.

        Args:
            operation: 오류 메시지에 쓸 작업 이름.

        Raises:
            ReadOnlyStoreError: 읽기 전용으로 연 스토어일 때.
        """
        if self.read_only:
            raise ReadOnlyStoreError(
                f"읽기 전용으로 연 스토어에는 쓸 수 없다 ({operation}): {self.path}"
            )

    def _add_missing_columns(self, table: str, want: dict[str, str]) -> list[str]:
        """`table` 에 없는 컬럼만 붙이고 붙인 이름을 돌려준다 (있으면 그대로 둔다).

        스키마가 자란 뒤 옛 DB 를 열었을 때 조용히 어긋나지 않게 하는 것이 목적이다.

        **값을 채우지 않는다.** 붙은 컬럼은 NULL 로 시작하고, `tickers` 는 재적재
        (`opt-factor ingest --kind tickers`)하면 병합 업서트가 기존 행의 빈 칸을 들어온
        값으로 채운다 (ST-15). 이 함수가 값을 하는 곳은 로컬 연구용 DB·백업본처럼
        **오래 사는** 스토어다.

        Args:
            table: 대상 테이블 이름.
            want: 있어야 할 컬럼명 → DuckDB 타입 (`"VARCHAR"` 등).

        Returns:
            이번에 새로 붙인 컬럼명 목록. 붙인 것이 없으면 빈 목록.
        """
        have = {
            str(r[0])
            for r in self.conn.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name = ?",
                [table],
            ).fetchall()
        }
        added: list[str] = []
        for name, sqltype in want.items():
            if name in have:
                continue
            self.conn.execute(f'ALTER TABLE {table} ADD COLUMN "{name}" {sqltype}')
            added.append(name)
        if added:
            logger.warning(
                "%s: 스키마에 없던 컬럼 %d개를 붙였다 %s — 값은 비어 있다. 메타를 다시 "
                "적재(`--kind tickers`)하면 채워진다.",
                table,
                len(added),
                added,
            )
        return added

    # ------------------------------------------------------------------ DDL
    def _init_schema(self) -> None:
        """모든 테이블을 `CREATE TABLE IF NOT EXISTS` 로 만들고 tickers 의 빠진 컬럼을 붙인다."""

        def cols(fields: list[str]) -> str:
            """필드 목록 → `"f" DOUBLE, ...` DDL 조각.

            Args:
                fields: 컬럼으로 만들 필드명.

            Returns:
                쉼표로 이은 컬럼 정의 문자열.
            """
            return ", ".join(f'"{f}" DOUBLE' for f in fields)

        self.conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS fundamentals (
                ticker VARCHAR NOT NULL,
                calendardate DATE NOT NULL,
                datekey DATE NOT NULL,
                dimension VARCHAR NOT NULL DEFAULT 'ARQ',
                {cols(FUND_FIELDS)}
            )
            """
        )
        for table, fields in (
            ("institutions", INSTITUTION_FIELDS),
            ("insiders", INSIDER_FIELDS),
        ):
            self.conn.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {table} (
                    ticker VARCHAR NOT NULL,
                    calendardate DATE NOT NULL,
                    datekey DATE NOT NULL,
                    {cols(fields)}
                )
                """
            )
        self.conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS prices (
                ticker VARCHAR NOT NULL,
                date DATE NOT NULL,
                {cols(PRICE_FIELDS)}
            )
            """
        )
        meta_cols = ", ".join(f'"{f}" VARCHAR' for f in META_FIELDS)
        self.conn.execute(
            f"CREATE TABLE IF NOT EXISTS tickers (ticker VARCHAR NOT NULL, {meta_cols})"
        )
        # `CREATE TABLE IF NOT EXISTS` 는 **이미 있는 표에 새 컬럼을 만들지 않는다.**
        # 스키마에 필드를 하나 더해도 기존 DB 는 옛 컬럼 집합 그대로라, 업서트가 깨지거나
        # (더 나쁘게) 그 필드가 조용히 빈 채로 남는다 — 이 저장소의 지배적 실패 유형이다
        # (`CLAUDE.md` §1). 열 때마다 대조해서 없는 것만 붙이고, **붙였으면 말한다.**
        self._add_missing_columns("tickers", dict.fromkeys(META_FIELDS, "VARCHAR"))
        # 이벤트 테이블 — 문자열 action 과 수치 value 가 섞여 _upsert 의
        # 일괄 형변환에 맞지 않으므로 전용 DDL·업서트를 쓴다.
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS actions (
                ticker VARCHAR,
                date DATE NOT NULL,
                action VARCHAR NOT NULL,
                value DOUBLE,
                name VARCHAR,
                contraticker VARCHAR
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sp500 (
                date DATE NOT NULL,
                action VARCHAR NOT NULL,
                ticker VARCHAR NOT NULL,
                name VARCHAR,
                contraticker VARCHAR
            )
            """
        )
        # 스토어 전체에 걸린 사실(출처·생존편향) — 키·값 문자열. 읽기 전용으로 연 옛 DB 에는
        # 없을 수 있어 `_check_schema` 대조에는 넣지 않는다 (`store_meta()` 가 빈 dict 로 읽는다).
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS store_meta "
            "(key VARCHAR PRIMARY KEY, value VARCHAR NOT NULL)"
        )

    # ------------------------------------------------------------ 트랜잭션
    def _affected_rows(self, sql: str) -> int:
        """문장 하나를 실행하고 DuckDB 가 보고한 영향 행 수를 돌려준다.

        Args:
            sql: 실행할 SQL (INSERT·UPDATE·DELETE).

        Returns:
            영향 행 수. 결과 행이 없으면 0.
        """
        cur = self.conn.execute(sql)
        row = cur.fetchone() if cur.description else None
        return int(row[0]) if row else 0

    def _execute_atomically(self, statements: list[str]) -> list[int]:
        """여러 문장을 한 트랜잭션으로 실행한다 — 중간에 실패하면 전부 되돌린다.

        Args:
            statements: 차례로 실행할 SQL 문장.

        Returns:
            문장별 영향 행 수.

        Raises:
            Exception: 문장 실행 중 난 예외를 ROLLBACK 뒤 그대로 다시 던진다.
        """
        self.conn.execute("BEGIN TRANSACTION")
        try:
            counts = [self._affected_rows(sql) for sql in statements]
        except Exception:
            self.conn.execute("ROLLBACK")
            raise
        self.conn.execute("COMMIT")
        return counts

    # ---------------------------------------------------------------- 업서트
    def upsert_fundamentals(self, df: pd.DataFrame) -> int:
        """정규화된 분기 재무를 업서트. 필수 컬럼: ticker/calendardate/datekey.

        Args:
            df: 정규화된 분기 재무. `dimension` 이 없으면 `ARQ` 로 채운다.

        Returns:
            새로 삽입한 행 수 (같은 키의 기존 행은 유지 — 최초 공시 우선).
        """
        return self._upsert(
            "fundamentals",
            df,
            keys=TABLE_KEYS["fundamentals"],
            fields=FUND_FIELDS,
            defaults={"dimension": schema.DEFAULT_DIMENSION},
        ).inserted

    def upsert_institutions(self, df: pd.DataFrame) -> int:
        """13F 분기 집계를 업서트. 필수 컬럼: ticker/calendardate/datekey.

        Args:
            df: inst_shares·inst_holders 를 담은 프레임.

        Returns:
            새로 삽입한 행 수 (같은 키의 기존 행은 유지).
        """
        return self._upsert(
            "institutions", df, keys=TABLE_KEYS["institutions"], fields=INSTITUTION_FIELDS
        ).inserted

    def upsert_insiders(self, df: pd.DataFrame) -> int:
        """내부자 분기 집계를 업서트. 필수 컬럼: ticker/calendardate/datekey.

        Args:
            df: insider_net_shares 를 담은 프레임.

        Returns:
            새로 삽입한 행 수 (같은 키의 기존 행은 유지).
        """
        return self._upsert(
            "insiders", df, keys=TABLE_KEYS["insiders"], fields=INSIDER_FIELDS
        ).inserted

    def upsert_prices(self, df: pd.DataFrame) -> int:
        """일별 가격·시총을 업서트. 키는 (ticker, date), datekey 는 없다.

        없는 키는 삽입하고, 있는 키는 들어온 값 중 NULL 이 아닌 컬럼으로 **덮어쓴다**
        (`COALESCE(새 값, 옛 값)`) — SEP 와 DAILY 가 같은 행의 다른 컬럼을 채우고,
        벤더 정정도 반영된다 (ST-11).

        Args:
            df: 정규화된 일별 프레임.

        Returns:
            쓴 행 수 = 삽입 + 기존 행 갱신. SEP 뒤 DAILY 병합도 0 이 아니라 갱신 행 수로
            잡힌다. 분해는 `last_upsert` 에 있다.
        """
        return self._upsert(
            "prices",
            df,
            keys=TABLE_KEYS["prices"],
            fields=PRICE_FIELDS,
            has_datekey=False,
            merge_fields=True,  # SEP(가격)와 DAILY(시총)가 같은 행의 다른 컬럼을 채운다
        ).written

    def _upsert_events(self, table: str, df: pd.DataFrame, keys: tuple[str, ...]) -> int:
        """이벤트 테이블(actions/sp500) 업서트 — 최신 우선, 한 트랜잭션.

        들어온 키와 같은 기존 행은 지우고 새로 넣는다 (일반 `_upsert` 와 달리 **나중에
        적재한 값이 이긴다**). 배치 안 같은 키는 첫 행만 남긴다. DELETE 와 INSERT 는 한
        트랜잭션이라 INSERT 가 실패하면 지운 행도 되돌아온다 (A 1-19).

        키가 빈 행은 버리고 경고한다 (ST-10) — SQL 에서 `NULL = NULL` 은 거짓이라
        DELETE 가 그 행을 못 지워 재적재마다 중복이 쌓이고, NOT NULL 컬럼이면 INSERT 가
        실패한다.

        Args:
            table: `actions` 또는 `sp500`.
            df: 이벤트 프레임 (ticker·date·action·value·name·contraticker 중 일부).
            keys: 중복 판정 키 컬럼.

        Returns:
            넣은 행 수 (키 결측 제거·입력 안 중복 제거 후).

        Raises:
            ValueError: 키 컬럼이 빠졌을 때.
            ReadOnlyStoreError: 읽기 전용으로 연 스토어일 때.
        """
        self._require_writable(f"{table} 업서트")
        if df.empty:
            return 0
        cols = [c for c in EVENT_COLUMNS if c in df]
        missing = [k for k in keys if k not in cols]
        if missing:
            raise ValueError(f"{table} 업서트에 필수 컬럼 누락: {missing}")
        frame = df.loc[:, ~df.columns.duplicated()][cols].copy()
        frame["date"] = pd.to_datetime(frame["date"]).dt.date

        received = len(frame)
        frame = frame.dropna(subset=list(keys))
        dropped = received - len(frame)
        if dropped:
            logger.warning(
                "%s: 키(%s) 결측으로 %d행 제외 (수신 %d행) — 벤더 데이터 품질 문제",
                table,
                ", ".join(keys),
                dropped,
                received,
            )
        if "value" in frame:
            had = int(frame["value"].notna().sum())
            frame["value"] = pd.to_numeric(frame["value"], errors="coerce")
            lost = had - int(frame["value"].notna().sum())
            if lost:
                logger.warning("%s: 숫자로 읽을 수 없는 value %d개를 NaN 으로 바꿨다", table, lost)
        before_dedup = len(frame)
        frame = frame.drop_duplicates(subset=list(keys), keep="first").reset_index(drop=True)
        if before_dedup != len(frame):
            logger.info(
                "%s: 배치 안 같은 키 %d행 제외 (첫 행 유지)", table, before_dedup - len(frame)
            )
        if frame.empty:
            return 0

        joined = " AND ".join(f't."{k}" = s."{k}"' for k in keys)
        col_list = ",".join(cols)
        delete = f"DELETE FROM {table} t USING _events s WHERE {joined}"
        insert = f"INSERT INTO {table} ({col_list}) SELECT {col_list} FROM _events"
        self.conn.register("_events", frame)
        try:
            self._execute_atomically([delete, insert])
        finally:
            self.conn.unregister("_events")
        return len(frame)

    def upsert_actions(self, df: pd.DataFrame) -> int:
        """기업 액션 — 분할·배당·상장·폐지. 폐지일이 시점별 유니버스의 근거다.

        Args:
            df: 액션 프레임. 키는 (ticker, date, action).

        Returns:
            넣은 행 수.
        """
        return self._upsert_events("actions", df, keys=TABLE_KEYS["actions"])

    def upsert_sp500(self, df: pd.DataFrame) -> int:
        """S&P500 구성종목 이력 — current/historical/added/removed.

        Args:
            df: 구성종목 이력 프레임. 키는 (date, action, ticker).

        Returns:
            넣은 행 수.
        """
        return self._upsert_events("sp500", df, keys=TABLE_KEYS["sp500"])

    # -------------------------------------------------- 수정주가 소급 재조정
    def detect_adjustment_factors(
        self,
        incoming: pd.DataFrame,
        tol: float = 1e-4,
        min_overlap: int = MIN_ADJUSTMENT_OVERLAP,
    ) -> dict[str, float]:
        """겹치는 날짜의 수정주가 비율 → 종목별 재조정 계수.

        벤더의 `closeadj` 는 분할·배당이 생기면 과거 전체가 다시 계산된다.
        풀 히스토리를 받아두고 최근 구간만 증분 적재하면, 스토어의 옛 계수
        구간과 새로 받은 구간 사이 경계에 **가짜 수익률**이 생긴다.

        겹치는 날짜에서 (새 값 / 옛 값) 이 1 이 아니면 재조정이 일어난 것이고,
        그 비율이 곧 계수다. 다음 경우는 계수를 내지 않고 **경고한다** — 추측으로
        과거를 고치지 않되, 고치지 않았다는 사실은 알린다 (ST-1, ST-2):

        - 비율이 날짜마다 다르다 (분할이 아니라 정정·겹침 안 배당락일).
        - 겹침이 `min_overlap` 일보다 적다 (가격 한 행의 정정을 분할로 오인할 수 있다).
        - 계수가 양의 유한수가 아니다 (새 종가가 0 이하).

        Args:
            incoming: 새로 받은 일별 가격 (ticker·date·close).
            tol: 계수에 대한 상대 허용 오차. 날짜마다 소수 셋째 자리 반올림 몫을 더한다.
            min_overlap: 계수를 믿기 위한 최소 겹침 일수.

        Returns:
            {ticker: factor} — 1 에서 유의하게 벗어난 종목만. 겹침이 없으면 제외.
        """
        return self._classify_adjustments(incoming, tol, min_overlap)[0]

    def reconcile_adjustments(self, incoming: pd.DataFrame) -> tuple[pd.DataFrame, int]:
        """저장 이력을 새 수정 기준에 맞추고, 이어 붙이면 안 되는 종목을 덜어 낸다.

        계수를 정하지 못한 종목을 그대로 업서트하면 겹침 구간이 새 값으로 덮여, 경계의 가짜
        수익률이 영구히 남고 다음 적재는 비율 1 을 보고 조용히 지나간다. 그런 종목은 이번
        적재에서 뺀다 — 저장된 값이 증거로 남아, 겹침을 늘려 다시 받으면 재조정된다.

        빼는 것은 새 날짜를 이어 붙이는 종목 중 겹침 첫날의 비율이 1 이 아니고 그보다 오래된
        행이 있을 때뿐이다. 과거 행만 고치는 정정과 이력 전체를 다시 받는 적재는 그대로 넣는다.
        한 번 뺀 종목은 이 스토어를 연 동안 뒤 청크에서도 뺀다.

        Args:
            incoming: 새로 받은 일별 가격 청크.

        Returns:
            (업서트할 행, 재조정한 저장 행 수).
        """
        factors, broken, whole = self._classify_adjustments(incoming)
        # 이력을 처음부터 다시 받는 중이면 앞 청크가 이미 새 기준이다 — 다시 곱하면 안 된다
        rescaled = self.rescale_prices(
            {t: f for t, f in factors.items() if t not in self._reloading}
        )
        self._withheld |= broken - self._reloading
        self._reloading |= whole
        if not self._withheld or incoming.empty:
            return incoming, rescaled
        held = incoming["ticker"].astype(str).isin(self._withheld)
        if held.any():
            names = sorted(set(incoming.loc[held, "ticker"].astype(str)))
            logger.warning(
                "가격 적재 보류 %d종목(%d행): %s — 수정주가 기준이 바뀌었는데 계수를 정할 수 없다. "
                "더 이른 --since 로 겹침을 %d거래일 이상 늘리거나 전체 이력을 다시 받아라",
                len(names),
                int(held.sum()),
                _head(names),
                MIN_ADJUSTMENT_OVERLAP,
            )
        return incoming.loc[~held], rescaled

    def _classify_adjustments(
        self,
        incoming: pd.DataFrame,
        tol: float = 1e-4,
        min_overlap: int = MIN_ADJUSTMENT_OVERLAP,
    ) -> tuple[dict[str, float], set[str], set[str]]:
        """겹침 비율로 종목을 나눈다 (`detect_adjustment_factors` 의 규칙).

        Args:
            incoming: 새로 받은 일별 가격 (ticker·date·close).
            tol: 계수에 대한 상대 허용 오차.
            min_overlap: 계수를 믿기 위한 최소 겹침 일수.

        Returns:
            (재조정 계수, 이어 붙이면 경계가 깨지는 종목, 계수 없이 이력의 첫날부터 덮는 종목).
        """
        nothing: tuple[dict[str, float], set[str], set[str]] = ({}, set(), set())
        if incoming.empty or "close" not in incoming.columns:
            return nothing
        new = incoming[["ticker", "date", "close"]].dropna()
        if new.empty:
            return nothing
        new = new.assign(date=pd.to_datetime(new["date"]))

        # 들어온 티커·날짜 범위로 좁힌다 — 전체 스캔은 풀 히스토리에서 감당 안 된다
        names = sorted(set(new["ticker"].astype(str)))
        placeholders = ",".join("?" * len(names))
        stored = self.conn.execute(
            f"SELECT ticker, date, close FROM prices "  # noqa: S608 (placeholders 만 보간)
            f"WHERE close IS NOT NULL AND ticker IN ({placeholders}) "
            f"AND date BETWEEN ? AND ?",
            [*names, new["date"].min().date(), new["date"].max().date()],
        ).fetch_df()
        if stored.empty:
            return nothing
        stored["date"] = pd.to_datetime(stored["date"])

        merged = stored.merge(new, on=["ticker", "date"], suffixes=("_old", "_new"))
        merged = merged[merged["close_old"] > 0]
        if merged.empty:
            return nothing
        merged["ratio"] = merged["close_new"] / merged["close_old"]
        # 벤더는 수정주가를 소수 셋째 자리로 반올림한다. $1 짜리 주가에서는 그것만으로 비율이
        # 0.05% 흔들려, 고정 허용 오차로는 저가주의 분할을 '일관되지 않다' 고 보류했다.
        rounding = 0.5 * 10.0**-PRICE_DECIMALS
        merged["slack"] = rounding / merged["close_old"] + (
            rounding / merged["close_new"].where(merged["close_new"] > 0)
        ).fillna(0.0)
        spans = self.conn.execute(
            f"SELECT ticker, min(date) AS first, max(date) AS last FROM prices "  # noqa: S608
            f"WHERE close IS NOT NULL AND ticker IN ({placeholders}) GROUP BY ticker",
            names,
        ).fetch_df()
        first_stored = dict(zip(spans["ticker"], pd.to_datetime(spans["first"]), strict=True))
        last_stored = dict(zip(spans["ticker"], pd.to_datetime(spans["last"]), strict=True))
        last_new = new.assign(ticker=new["ticker"].astype(str)).groupby("ticker")["date"].max()

        broken: set[str] = set()
        whole: set[str] = set()

        def undecided(name: str, group: pd.DataFrame) -> None:
            seam = group.loc[group["date"].idxmin()]
            if seam["date"] <= first_stored[name]:
                whole.add(name)
            elif abs(seam["ratio"] - 1.0) > tol + seam["slack"] and (
                last_new[name] > last_stored[name]
            ):
                broken.add(name)

        factors: dict[str, float] = {}
        inconsistent: list[str] = []
        thin: list[str] = []
        invalid: list[str] = []
        for ticker, group in merged.groupby("ticker"):
            ratios = group["ratio"]
            name = str(ticker)
            factor = float(group["close_new"].sum() / group["close_old"].sum())
            off = (ratios - factor).abs() > (tol + group["slack"]) * abs(factor)
            if off.any():  # 일관된 배수가 아니면 분할이 아니다
                inconsistent.append(f"{name}[{ratios.min():.6g}~{ratios.max():.6g}]")
                undecided(name, group)
                continue
            if abs(factor - 1.0) <= tol:
                continue
            if not (math.isfinite(factor) and factor > 0):
                invalid.append(f"{name}[{factor:.6g}]")
                undecided(name, group)
                continue
            if len(ratios) < min_overlap:
                thin.append(f"{name}[{len(ratios)}일 ×{factor:.6g}]")
                undecided(name, group)
                continue
            factors[name] = factor

        if inconsistent:
            logger.warning(
                "수정주가 재조정 보류 — 겹침 비율이 날짜마다 달라 계수를 정할 수 없는 %d종목 "
                "(정정·배당락일일 수 있다). 재조정 없이 적재하면 경계에 가짜 수익률이 남을 수 "
                "있다: %s",
                len(inconsistent),
                _head(inconsistent),
            )
        if thin:
            logger.warning(
                "수정주가 재조정 보류 — 겹침이 %d일 미만이라 분할인지 가격 정정인지 가릴 수 "
                "없는 %d종목. 저장 이력을 고치지 않았다: %s",
                min_overlap,
                len(thin),
                _head(thin),
            )
        if invalid:
            logger.warning(
                "수정주가 재조정 거부 — 계수가 양의 유한수가 아닌 %d종목 (새 종가 0 이하): %s",
                len(invalid),
                _head(invalid),
            )
        return factors, broken, whole

    def rescale_prices(self, factors: dict[str, float]) -> int:
        """저장된 수정주가에 계수를 곱해 재조정 이전 구간을 새 기준에 맞춘다.

        `close`(=closeadj) 만 대상이다 — `closeunadj`·`open`/`high`/`low` 는
        벤더가 주는 원시값이라 재조정되지 않는다. 모든 티커를 UPDATE 한 문장으로
        처리해 테이블을 한 번만 훑는다.

        Args:
            factors: {ticker: 계수} — `detect_adjustment_factors` 의 결과.

        Returns:
            DuckDB 가 보고한 갱신 행 수. 계수가 없으면 0.

        Raises:
            ValueError: 계수가 양의 유한수가 아닐 때 (0 이면 이력이 전부 0 이 된다).
            ReadOnlyStoreError: 읽기 전용으로 연 스토어일 때.
        """
        self._require_writable("수정주가 재조정")
        if not factors:
            return 0
        bad = {t: f for t, f in factors.items() if not (math.isfinite(f) and f > 0)}
        if bad:
            raise ValueError(f"재조정 계수는 양의 유한수여야 한다: {bad}")
        frame = pd.DataFrame({"ticker": list(factors), "factor": list(factors.values())})
        sql = (
            "UPDATE prices t SET close = t.close * f.factor FROM _factors f "
            "WHERE t.ticker = f.ticker AND t.close IS NOT NULL"
        )
        self.conn.register("_factors", frame)
        try:
            (total,) = self._execute_atomically([sql])
        finally:
            self.conn.unregister("_factors")
        for ticker, factor in factors.items():
            logger.warning(
                "수정주가 소급 재조정: %s × %.6f — 벤더가 과거를 다시 계산했습니다",
                ticker,
                factor,
            )
        return total

    def upsert_tickers(self, df: pd.DataFrame) -> int:
        """티커 메타를 업서트. 값은 문자열로 저장한다.

        이미 있는 티커 행은 들어온 값 중 NULL 이 아닌 컬럼으로 갱신한다 (ST-15) —
        메타는 시점 정보가 없는 현재 스냅샷이라, 오래 사는 스토어에서도 섹터 재분류·
        폐지 플래그가 반영돼야 한다. 배치 안 같은 티커는 입력 순서상 첫 행이 남는다.

        `permaticker`(회사 식별자)가 저장된 값과 다르면 티커가 다른 회사에 재사용된 것이다.
        그 행은 쓰지 않고 경고한다 — 가격·재무가 두 회사를 이어 붙인 상태일 수 있다. 저장된
        식별자를 덮으면 다음 적재부터는 아무 표시도 남지 않는다.

        Args:
            df: 정규화된 티커 메타 프레임.

        Returns:
            쓴 행 수 = 삽입 + 기존 행 갱신.
        """
        reused = self._reused_tickers(df)
        if reused:
            logger.warning(
                "다른 회사에 재사용된 티커 %d개의 메타를 쓰지 않았다: %s — 저장된 가격·재무가 두 "
                "회사를 이어 붙였을 수 있다. 새 스토어에 다시 적재하라",
                len(reused),
                _head(sorted(reused)),
            )
            df = df[~df["ticker"].astype(str).isin(reused)]
        return self._upsert(
            "tickers",
            df,
            keys=TABLE_KEYS["tickers"],
            fields=META_FIELDS,
            has_datekey=False,
            string_fields=True,
            merge_fields=True,
        ).written

    def _reused_tickers(self, df: pd.DataFrame) -> set[str]:
        """들어온 `permaticker` 가 저장된 값과 다른 티커."""
        if "permaticker" not in df.columns or "ticker" not in df.columns:
            return set()
        stored = self.conn.execute(
            "SELECT ticker, permaticker FROM tickers WHERE permaticker IS NOT NULL"
        ).fetch_df()
        old = dict(zip(stored["ticker"], _identifier(stored["permaticker"]), strict=True))
        new = df[["ticker", "permaticker"]].dropna()
        return {
            str(ticker)
            for ticker, perma in zip(new["ticker"], _identifier(new["permaticker"]), strict=True)
            if old.get(str(ticker), perma) != perma
        }

    def _upsert(
        self,
        table: str,
        df: pd.DataFrame,
        *,
        keys: tuple[str, ...],
        fields: list[str],
        defaults: dict[str, str] | None = None,
        has_datekey: bool = True,
        string_fields: bool = False,
        merge_fields: bool = False,
    ) -> UpsertStats:
        """공통 업서트 — 없는 키는 삽입, 있는 키는 유지(최초 공시 우선) 또는 병합.

        키 결측 행은 버리되 경고로 남기고, 입력 안 같은 키는 (datekey 가 있으면 가장 이른
        datekey 의) 첫 행만 남긴다. 정렬은 안정 정렬이라 동률이면 입력 순서가 이긴다.
        날짜 키는 자정으로 맞춘다 — 시각이 붙은 값이 `DATE` 와 비교에서 어긋나 같은 키가
        두 번 들어가지 않게 한다 (ST-14). 갱신과 삽입은 한 트랜잭션이다.

        Args:
            table: 대상 테이블 이름.
            df: 들어온 프레임.
            keys: 중복 판정 키 컬럼.
            fields: 저장할 값 필드. 프레임에 있는 것만 쓴다.
            defaults: 프레임에 없을 때 채울 컬럼 → 값.
            has_datekey: True 면 `datekey` 도 필수 컬럼이고 정렬 기준이 된다.
            string_fields: True 면 값 필드를 숫자로 바꾸지 않는다.
            merge_fields: True 면 기존 행의 컬럼을 들어온 NULL 아닌 값으로 **덮어쓴다**
                (`COALESCE(새 값, 옛 값)`). False 면 기존 행을 건드리지 않는다.

        Returns:
            행 수 분해 (`last_upsert` 에도 남는다).

        Raises:
            ValueError: 필수 컬럼(키, datekey)이 빠졌거나 날짜 키에 시간대가 붙었을 때.
            ReadOnlyStoreError: 읽기 전용으로 연 스토어일 때.
        """
        self._require_writable(f"{table} 업서트")
        if df.empty:
            empty = UpsertStats(table=table)
            self.last_upsert = empty
            return empty
        frame = df.copy()
        for col, value in (defaults or {}).items():
            if col not in frame.columns:
                frame[col] = value

        required = list(keys) + (["datekey"] if has_datekey else [])
        missing = [c for c in required if c not in frame.columns]
        if missing:
            raise ValueError(f"{table} 업서트에 필수 컬럼 누락: {missing}")

        # 중복 컬럼 방어 — 어댑터 버그가 있어도 스토어는 깨지지 않게
        frame = frame.loc[:, ~frame.columns.duplicated()]

        # 키가 비어 있는 행은 저장할 수 없다 (벤더 데이터에 실재한다 —
        # DAILY 벌크 CSV 300만 행당 ticker 결측 약 44건). 조용히 버리면
        # 이 저장소의 지배적 실패 유형이 되므로 반드시 남긴다.
        received = len(frame)
        frame = frame.dropna(subset=required)
        dropped_null = received - len(frame)
        if dropped_null:
            logger.warning(
                "%s: 키 결측으로 %d행 제외 (수신 %d행) — 벤더 데이터 품질 문제",
                table,
                dropped_null,
                received,
            )
        present_fields = [f for f in fields if f in frame.columns]
        all_cols = required + present_fields
        frame = frame[all_cols]
        for col in _DATE_KEY_COLUMNS:
            if col not in frame.columns:
                continue
            if isinstance(frame[col].dtype, pd.DatetimeTZDtype):
                raise ValueError(
                    f"{table}.{col}: 시간대가 붙은 날짜는 받지 않는다 — 어느 날짜인지 "
                    "추측하지 않는다. 어댑터에서 거래소 현지 날짜로 바꿔 넘겨라"
                )
            if pd.api.types.is_datetime64_dtype(frame[col].dtype):
                frame[col] = frame[col].dt.normalize()
        coerced = 0
        if string_fields:
            for f in present_fields:
                # 벤더의 `permaticker` 는 숫자다. 문자열 열과 섞으면 DuckDB 의 COALESCE 가 거부한다
                if pd.api.types.is_numeric_dtype(frame[f].dtype):
                    frame[f] = _identifier(frame[f]).where(frame[f].notna(), None)
        else:
            for f in present_fields:
                had = int(frame[f].notna().sum())
                frame[f] = pd.to_numeric(frame[f], errors="coerce")
                coerced += had - int(frame[f].notna().sum())
        if coerced:
            logger.warning(
                "%s: 숫자로 읽을 수 없는 값 %d개를 NaN 으로 바꿨다 — 벤더 형식 변화일 수 있다",
                table,
                coerced,
            )

        # 같은 키의 재공시(정정)는 최초 datekey 를 유지한다 — PIT 원칙
        sort_cols = required if has_datekey else list(keys)
        before_dedup = len(frame)
        frame = (
            frame.sort_values(sort_cols, kind="stable")
            .drop_duplicates(subset=list(keys), keep="first")
            .reset_index(drop=True)
        )
        batch_dup = before_dedup - len(frame)

        key_match = " AND ".join(f"t.{k} = i.{k}" for k in keys)
        col_list = ", ".join(f'"{c}"' for c in all_cols)
        statements: list[str] = []
        if merge_fields and present_fields:
            # 갱신을 삽입보다 먼저 한다 — 그래야 갱신 수가 '원래 있던 행' 만 센다.
            set_clause = ", ".join(f'"{f}" = COALESCE(i."{f}", t."{f}")' for f in present_fields)
            statements.append(
                f"UPDATE {table} t SET {set_clause} FROM _incoming i WHERE {key_match}"
            )
        statements.append(
            f"""
            INSERT INTO {table} ({col_list})
            SELECT {col_list} FROM _incoming i
            WHERE NOT EXISTS (SELECT 1 FROM {table} t WHERE {key_match})
            """
        )
        self.conn.register("_incoming", frame)
        try:
            counts = self._execute_atomically(statements)
        finally:
            self.conn.unregister("_incoming")
        inserted = counts[-1]
        updated = counts[0] if len(counts) == 2 else 0
        stats = UpsertStats(
            table=table,
            received=received,
            dropped_null_key=dropped_null,
            dropped_batch_dup=batch_dup,
            coerced_to_nan=coerced,
            inserted=inserted,
            updated=updated,
            skipped_existing=len(frame) - inserted - updated,
        )
        self.last_upsert = stats
        logger.info(
            "%s: %d행 삽입 · %d행 갱신 · 기존 키 %d행 유지 · 배치 중복 %d행 · 키 결측 %d행 "
            "(수신 %d행)",
            table,
            stats.inserted,
            stats.updated,
            stats.skipped_existing,
            stats.dropped_batch_dup,
            stats.dropped_null_key,
            stats.received,
        )
        return stats

    def assert_unique_keys(self, tables: Iterable[str] | None = None) -> None:
        """테이블에 같은 키의 행이 둘 이상 없는지 확인한다 — 적재 뒤에 부른다 (ST-14).

        DB 에 PRIMARY KEY 가 없어 키 유일성은 업서트 코드만 보증한다. 형변환 불일치로
        생긴 중복은 조립 단계에서 조용히 하나로 접히고, 분기 테이블에서는 다른 행의 값과
        공시일이 섞일 수 있다.

        Args:
            tables: 확인할 테이블. None 이면 `TABLE_KEYS` 의 테이블 중 있는 것 전부.

        Raises:
            ValueError: 중복 키가 있는 테이블이 하나라도 있을 때 (테이블별 키 개수 포함).
        """
        names = list(TABLE_KEYS) if tables is None else list(tables)
        dups: dict[str, int] = {}
        for table in names:
            if not self._has_table(table):
                continue
            key_cols = ", ".join(f'"{k}"' for k in TABLE_KEYS[table])
            row = self.conn.execute(
                f"SELECT COUNT(*) FROM (SELECT 1 FROM {table} "  # noqa: S608 (내부 상수)
                f"GROUP BY {key_cols} HAVING COUNT(*) > 1)"
            ).fetchone()
            n = int(row[0]) if row else 0
            if n:
                dups[table] = n
        if dups:
            raise ValueError(
                f"키 중복 — 같은 키의 행이 둘 이상인 키 개수: {dups} (CLAUDE.md §1). "
                "어느 값을 쓸지 정할 수 없으니 중복을 지운 뒤 다시 적재하라."
            )

    # ------------------------------------------------------------ 컨텍스트 조립
    def build_context(
        self,
        start: str | pd.Timestamp | None = None,
        end: str | pd.Timestamp | None = None,
        tickers: list[str] | None = None,
        benchmark: str | None = None,
        price_fields: tuple[str, ...] | None = None,
        quarterly_fields: Iterable[str] | None = None,
        index_memberships: Iterable[str] = (),
    ) -> PanelContext:
        """저장소 → PanelContext.

        Args:
            start: 일별 데이터 시작일. None 이면 처음부터.
            end: 일별 데이터 종료일. None 이면 끝까지.
            tickers: 실을 티커. None 이면 전부. 빈 목록은 거부한다.
            benchmark: 지정 시 해당 티커의 일별 수익률을
                meta['benchmark_return'] 으로 넣는다 (베타 팩터·타이밍용).
                `close` 에 없으면 경고한다.
            price_fields: 실을 일별 필드. None 이면 전부.
                패널 하나가 6,895종목 × 7,190일 기준 약 400MB 이므로,
                안 쓰는 필드를 싣는 것만으로 GB 단위가 낭비된다.
                요청했는데 모르는 이름이거나 값이 전부 없으면 경고한다.
            quarterly_fields: 실을 분기 필드 (B-9). None 이면 전부. 분기 필드가 아닌
                이름(일별·메타)은 무시하므로 표현식이 쓰는 필드 이름을 통째로 넘겨도 된다.
                한 필드도 고르지 않은 분기 테이블은 조회하지 않는다.
            index_memberships: 실을 지수 편입 이력 (예: `("sp500",)`). 지수마다 일별
                캘린더 × close 열의 시점 기준 편입 마스크를 `ctx.index_membership` 에 넣는다.

        Returns:
            분기 패널(소스별 공시일 포함)·일별 패널(date × ticker)·티커 메타·지수 편입을
            담은 `PanelContext`.

        Raises:
            ValueError: `tickers` 가 빈 목록일 때 (None 과 달리 '종목 없음' 이다 —
                전 종목을 싣는 최대 메모리 경로로 바뀌면 안 된다), 또는 가격 테이블에 키
                중복이 있을 때.
            MissingDataError: DAILY 필드(mcap·ev)를 요청했는데 (`price_fields=None` 포함)
                범위 안에 가격 행만 있고 DAILY 값이 한 칸도 없을 때 — DAILY 미적재 (SC-4),
                지수 편입을 요청했는데 그 이력 표가 없거나 비었을 때.
        """
        if tickers is not None and len(tickers) == 0:
            raise ValueError("tickers=[] 는 빈 유니버스다 — 전 종목을 원하면 None 을 넘겨라")
        wanted_q = None if quarterly_fields is None else set(quarterly_fields)

        def pick(fields: list[str]) -> list[str]:
            """`quarterly_fields` 로 테이블 필드를 거른다.

            Args:
                fields: 테이블의 분기 필드 목록.

            Returns:
                실을 필드 목록 (순서 유지).
            """
            return fields if wanted_q is None else [f for f in fields if f in wanted_q]

        quarterly: dict[str, pd.DataFrame] = {}
        avail_by_source: dict[str, pd.DataFrame] = {}

        fund, fund_avail = self._load_quarterly(
            "fundamentals", pick(FUND_FIELDS), tickers, dimension=schema.DEFAULT_DIMENSION
        )
        quarterly.update(fund)
        if fund_avail is not None:
            avail_by_source["SF1"] = fund_avail

        inst, inst_avail = self._load_quarterly("institutions", pick(INSTITUTION_FIELDS), tickers)
        quarterly.update(inst)
        if inst_avail is not None:
            avail_by_source["SF3"] = inst_avail

        ins, ins_avail = self._load_quarterly("insiders", pick(INSIDER_FIELDS), tickers)
        quarterly.update(ins)
        if ins_avail is not None:
            avail_by_source["SF2"] = ins_avail

        daily = self._load_prices(start, end, tickers, price_fields)
        meta = self._load_meta()

        if price_fields is not None:
            unknown = sorted(set(price_fields) - set(PRICE_FIELDS))
            if unknown:
                logger.warning("모르는 일별 필드를 무시한다: %s (가능: %s)", unknown, PRICE_FIELDS)
            empty = [f for f in PRICE_FIELDS if f in price_fields and f not in daily]
            if empty:
                logger.warning(
                    "요청한 일별 필드 %s 의 값이 이 범위에 하나도 없다 — ctx.daily 에서 빠진다",
                    empty,
                )
        self._check_daily_loaded(daily, start, end, tickers, price_fields)

        calendar = None
        for frame in daily.values():
            calendar = pd.DatetimeIndex(frame.index)
            break

        if benchmark:
            close = daily.get("close")
            if close is not None and benchmark in close.columns:
                meta["benchmark_return"] = close[benchmark].pct_change(fill_method=None)
            else:
                logger.warning(
                    "벤치마크 %s 의 close 가 없다 — meta['benchmark_return'] 없이 조립한다. "
                    "스토어에 벤치마크가 적재됐는지(`scripts/ensure_benchmark.py`), "
                    "tickers·price_fields 에 빠지지 않았는지 확인하라.",
                    benchmark,
                )

        index_membership: dict[str, pd.DataFrame] = {}
        close_cols = daily["close"].columns if "close" in daily else pd.Index([])
        for index in index_memberships:
            if calendar is None:
                raise MissingDataError(f"지수 편입 '{index}' 를 펼칠 일별 캘린더가 없다")
            index_membership[index] = reconstruct_membership(
                self.index_events(index), calendar, close_cols
            )

        return PanelContext(
            quarterly=quarterly,
            availability=fund_avail,
            availability_by_source=avail_by_source,
            daily=daily,
            meta=meta,
            calendar=calendar,
            index_membership=index_membership,
        )

    def index_events(self, index: str = "sp500") -> pd.DataFrame:
        """지수 편입 이력 표를 읽는다 (스냅샷 'historical' + 'added'/'removed' 이벤트).

        Args:
            index: 지수 이름. 지금은 "sp500" 하나 — 스토어 표 이름과 같다.

        Returns:
            `date`·`action`·`ticker` 열의 프레임.

        Raises:
            ValueError: 모르는 지수일 때.
            MissingDataError: 표가 없거나 비었을 때 — 빈 이력으로 모든 종목을 조용히
                지우지 않는다 (CLAUDE.md §1).
        """
        if index != "sp500":
            raise ValueError(f"모르는 지수 {index!r} — 스토어에는 sp500 이력만 있다")
        if not self._has_table(index):
            raise MissingDataError(f"스토어에 '{index}' 표가 없다 — {_NO_MEMBERSHIP}")
        frame = self.conn.execute(f"SELECT date, action, ticker FROM {index}").df()
        if frame.empty:
            raise MissingDataError(f"스토어 '{index}' 표가 비었다 — {_NO_MEMBERSHIP}")
        return frame

    def candidate_tickers(
        self,
        *,
        index: str | None = None,
        min_mcap_usd: float | None = None,
        max_mcap_usd: float | None = None,
        min_price_usd: float = 0.0,
        start: str | pd.Timestamp | None = None,
        end: str | pd.Timestamp | None = None,
    ) -> list[str]:
        """유니버스 필터가 하루라도 통과시킬 수 있는 티커 — 패널을 미리 좁히는 상위집합.

        고정 목록 파일 대신 쓴다. 조건은 전부 **그날의 값**(일별 시총·수정 전 종가)으로 "어느
        하루라도 만족" 을 묻고, 지수는 이력에 한 번이라도 나온 종목이다. 그래서 이 목록 밖의
        종목은 유니버스 필터를 하루도 통과할 수 없다 — 좁혀도 결과가 같다(손실 없음). 실제
        자격은 `build_universe` 가 그날 기준으로 다시 판정한다. 보통주(`tickers.category` 에
        'Common Stock') 만 남긴다 — 우선주·ETF·워런트는 팩터 유니버스가 아니다.

        옛 고정 목록(`universe_quantus.txt` 등)은 이 상위집합보다 작았다 — 시총 밴드에
        잠깐이라도 들어온 보통주 9,913개 중 3,063개가 빠져 있었고, 빠진 종목은 밴드에 머문
        날이 짧았다(중앙값 104일 대 854일). 목록을 만든 기준이 남아 있지 않아 미래 정보가
        섞였는지 확인할 수 없다 (#145).

        Args:
            index: 지수 이름("sp500"). 주면 그 이력에 나온 티커로 좁힌다.
            min_mcap_usd: 일별 시총 하한 (USD). None 이면 없음.
            max_mcap_usd: 일별 시총 상한 (USD). None 이면 없음.
            min_price_usd: 수정 전 종가 하한 (USD). 0 이면 없음.
            start: 이 날짜 이후의 가격만 본다. None 이면 처음부터.
            end: 이 날짜 이전의 가격만 본다. None 이면 끝까지.

        Returns:
            정렬된 티커 목록.

        Raises:
            MissingDataError: 조건을 만족하는 티커가 하나도 없을 때, 또는 `tickers` 표가
                없어 보통주를 가를 수 없을 때.
        """
        clauses = ["close IS NOT NULL"]
        params: list[object] = []
        if min_mcap_usd is not None:
            clauses.append("mcap >= ?")
            params.append(float(min_mcap_usd))
        if max_mcap_usd is not None:
            clauses.append("mcap <= ?")
            params.append(float(max_mcap_usd))
        if min_price_usd > 0:
            clauses.append("closeunadj >= ?")
            params.append(float(min_price_usd))
        if start is not None:
            clauses.append("date >= ?")
            params.append(pd.Timestamp(start).date())
        if end is not None:
            clauses.append("date <= ?")
            params.append(pd.Timestamp(end).date())
        if not self._has_table("tickers"):
            raise MissingDataError("tickers 표가 없어 보통주를 가를 수 없다 — TICKERS 를 적재하라")
        sql = (
            "SELECT DISTINCT p.ticker FROM prices p JOIN tickers t ON p.ticker = t.ticker "
            f"WHERE t.category LIKE '%Common Stock%' AND {' AND '.join('p.' + c for c in clauses)}"
        )
        found = {r[0] for r in self.conn.execute(sql, params).fetchall()}
        if index is not None:
            found &= ever_members(self.index_events(index))
        if not found:
            raise MissingDataError(
                "후보 티커가 하나도 없다 — 유니버스 조건(지수·시총·주가)과 스토어 범위를 확인하라"
            )
        return sorted(found)

    def _load_quarterly(
        self,
        table: str,
        fields: list[str],
        tickers: list[str] | None,
        dimension: str | None = None,
    ) -> tuple[dict[str, pd.DataFrame], pd.DataFrame | None]:
        """분기 테이블 → 필드별 (calendardate × ticker) 패널과 공시일 패널.

        필요한 컬럼만 SQL 에서 고른다 (B-9) — `SELECT *` 로 44필드를 다 읽지 않는다.

        Args:
            table: 분기 테이블 이름.
            fields: 피벗할 필드. 값이 전부 결측인 필드는 빠진다. 비었으면 조회하지 않는다.
            tickers: 실을 티커. None 이면 전부.
            dimension: `dimension` 컬럼 필터 (fundamentals 만, 예: `"ARQ"`). None 이면 없음.

        Returns:
            ({필드: calendardate × ticker 패널}, calendardate × ticker 의 최초 datekey 패널).
            테이블이 비었거나 고른 필드가 없으면 ({}, None).
        """
        if not fields or not self._has_table(table):
            return {}, None
        have = self._columns[table]
        present = [f for f in fields if f in have]
        where, params = self._where(tickers=tickers)
        if dimension is not None:
            where = f"{where} AND dimension = ?" if where else "WHERE dimension = ?"
            params.append(dimension)
        cols = ", ".join(f'"{c}"' for c in ["ticker", "calendardate", "datekey", *present])
        raw = self.conn.execute(
            f"SELECT {cols} FROM {table} {where} ORDER BY ticker, calendardate",  # noqa: S608
            params,
        ).df()
        if raw.empty:
            return {}, None

        raw["calendardate"] = pd.to_datetime(raw["calendardate"])
        raw["datekey"] = pd.to_datetime(raw["datekey"])

        frames = {}
        for f in present:
            if raw[f].notna().any():
                frames[f] = raw.pivot_table(
                    index="calendardate", columns="ticker", values=f, aggfunc="first"
                )
        avail = raw.pivot_table(
            index="calendardate", columns="ticker", values="datekey", aggfunc="min"
        )
        # 분기 연산(ttm·yoy)은 "현재 행의 공시일 = 창 안의 가장 늦은 공시일" 을 전제로 한다
        # (`dsl.expr.Panel`). 앞 분기가 뒤 분기보다 늦게 공시되면 공시 전 값이 TTM 에 들어가고,
        # 최신값 승격은 옛 분기로 되돌아간다. 그런 분기는 빼서 전제를 보장한다 — 그 분기가 든
        # TTM 은 NaN 이 되고 나머지 분기의 가용일은 그대로다.
        late = avail > avail[::-1].cummin()[::-1]
        n_late = int(late.to_numpy().sum())
        if n_late:
            logger.warning(
                "%s: 뒤 분기보다 늦게 공시된 분기 %d칸을 뺀다 — 공시 순서가 뒤바뀌면 PIT 가 깨진다",
                table,
                n_late,
            )
            avail = avail.mask(late)
            frames = {
                f: p.mask(late.reindex(index=p.index, columns=p.columns, fill_value=False))
                for f, p in frames.items()
            }
        return frames, avail

    def _load_prices(
        self,
        start: str | pd.Timestamp | None,
        end: str | pd.Timestamp | None,
        tickers: list[str] | None,
        fields: tuple[str, ...] | None = None,
    ) -> dict[str, pd.DataFrame]:
        """prices 테이블 → 필드별 (date × ticker) 패널.

        B-5: 티커·날짜를 문자열이 아니라 **정수 코드**로 받아 numpy 로 산포한다.
        옛 경로(`ORDER BY date` + object 티커 열 4,570만 행 + 필드마다 `pivot_table`)와
        결과 프레임이 같다 — `tests/factor/test_store.py::TestLoadPricesEquivalence` 가
        옛 경로를 그대로 계산해 `assert_frame_equal` 로 대조한다. `pivot_table(dropna=True)`
        처럼 필드마다 값이 하나도 없는 날짜 행·티커 열은 뺀다. 옛 경로는 키 중복이 있으면
        행 순서상 첫 값을 조용히 골랐지만, 여기서는 어느 값인지 정할 수 없으므로 예외다.

        Args:
            start: 시작일 (포함). None 이면 처음부터.
            end: 종료일 (포함). None 이면 끝까지.
            tickers: 실을 티커. None 이면 전부.
            fields: 읽을 일별 필드. None 이면 `PRICE_FIELDS` 전부.

        Returns:
            {필드: date × ticker 패널}. 값이 전부 결측인 필드는 빠지고, 행이 없으면 빈 dict.

        Raises:
            ValueError: 범위 안에 같은 (ticker, date) 행이 둘 이상일 때.
        """
        if not self._has_table("prices"):
            return {}
        clauses, params = self._price_clauses(start, end, tickers)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        # 필드 선택은 **SQL 단계에서** 한다. SELECT * 로 전부 읽은 뒤 버리면
        # 피크 메모리가 그대로다 — 6,895종목 15M행 × 10컬럼을 먼저 물리면
        # 피벗 전에 이미 수 GB 다. 이 순서 때문에 OOM 이 났다 (2026-08-15).
        requested = PRICE_FIELDS if fields is None else [f for f in PRICE_FIELDS if f in fields]
        wanted = [f for f in requested if f in self._columns["prices"]]

        # 축 라벨 — 작은 질의 둘. 코드는 아래 CTE 의 row_number 와 같은 정렬로 매긴다.
        ticker_rows = self.conn.execute(
            f"SELECT DISTINCT ticker FROM prices {where} ORDER BY ticker",  # noqa: S608
            params,
        ).df()
        if ticker_rows.empty or not wanted:
            return {}
        date_rows = self.conn.execute(
            f'SELECT DISTINCT "date" FROM prices {where} ORDER BY "date"',  # noqa: S608
            params,
        ).df()
        labels_t = ticker_rows["ticker"]
        labels_d = pd.to_datetime(date_rows["date"])

        # 컬럼명은 스키마 화이트리스트, 값은 플레이스홀더만 보간한다. 가격 행 집합을
        # CTE 로 세 번 참조하면 DuckDB 가 4,570만 행을 물리화할 수 있어 서브쿼리로 쓴다
        # (WHERE 플레이스홀더가 세 번 나오므로 파라미터도 세 번).
        source_cols = ", ".join(f'"{c}"' for c in ["ticker", "date", *wanted])
        value_cols = "".join(f', s."{c}"' for c in wanted)
        codes = self.conn.execute(
            f"""
            WITH t AS (
                SELECT ticker, (row_number() OVER (ORDER BY ticker) - 1)::INTEGER AS ti
                FROM (SELECT DISTINCT ticker FROM prices {where})
            ),
            d AS (
                SELECT "date", (row_number() OVER (ORDER BY "date") - 1)::INTEGER AS di
                FROM (SELECT DISTINCT "date" FROM prices {where})
            )
            SELECT d.di, t.ti{value_cols}
            FROM (SELECT {source_cols} FROM prices {where}) s
            JOIN t ON s.ticker = t.ticker
            JOIN d ON s."date" = d."date"
            """,
            [*params, *params, *params],
        ).df()
        n_dates, n_tickers = len(labels_d), len(labels_t)
        di = codes["di"].to_numpy()
        ti = codes["ti"].to_numpy()

        seen = np.zeros((n_dates, n_tickers), dtype=bool)
        seen[di, ti] = True
        n_unique = int(seen.sum())
        del seen
        if n_unique != len(codes):
            raise ValueError(
                f"prices 에 같은 (ticker, date) 행이 {len(codes) - n_unique}개 더 있다 — "
                "어느 값을 쓸지 정할 수 없다 (CLAUDE.md §1). "
                "store.assert_unique_keys(['prices']) 로 확인하라."
            )

        index = pd.DatetimeIndex(labels_d, name="date")
        columns = pd.Index(labels_t, name="ticker")
        out: dict[str, pd.DataFrame] = {}
        for f in wanted:
            values = codes[f].to_numpy(dtype=np.float64, na_value=np.nan)
            valid = ~np.isnan(values)
            if not valid.any():
                continue
            arr = np.full((n_dates, n_tickers), np.nan)
            arr[di, ti] = values
            keep_rows = np.zeros(n_dates, dtype=bool)
            keep_rows[di[valid]] = True
            keep_cols = np.zeros(n_tickers, dtype=bool)
            keep_cols[ti[valid]] = True
            frame = pd.DataFrame(arr, index=index, columns=columns)
            if not (keep_rows.all() and keep_cols.all()):
                frame = frame.iloc[np.flatnonzero(keep_rows), np.flatnonzero(keep_cols)]
            if not frame.columns.is_monotonic_increasing:  # pivot_table 은 파이썬 순서로 정렬
                frame = frame.sort_index(axis=1)
            out[f] = frame
        return out

    def _load_meta(self) -> dict[str, pd.Series]:
        """tickers 테이블 → 메타 필드별 Series (index = ticker).

        Returns:
            {메타 필드: ticker 인덱스 Series}. 테이블이 없거나 비었으면 빈 dict.
        """
        if not self._has_table("tickers"):
            return {}
        raw = self.conn.execute("SELECT * FROM tickers").df()
        if raw.empty:
            return {}
        raw = raw.set_index("ticker")
        return {f: raw[f] for f in META_FIELDS if f in raw.columns}

    @staticmethod
    def _price_clauses(
        start: str | pd.Timestamp | None,
        end: str | pd.Timestamp | None,
        tickers: list[str] | None,
    ) -> tuple[list[str], list[str]]:
        """prices 조회의 WHERE 조건 목록과 바인드 파라미터를 만든다.

        Args:
            start: 시작일 (포함). None 이면 걸지 않는다.
            end: 종료일 (포함). None 이면 걸지 않는다.
            tickers: 티커 필터. None 이거나 비었으면 걸지 않는다.

        Returns:
            (`AND` 로 이을 조건 목록, `?` 에 순서대로 바인드할 값 목록).
        """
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
        return clauses, params

    def _has_price_rows(
        self,
        start: str | pd.Timestamp | None,
        end: str | pd.Timestamp | None,
        tickers: list[str] | None,
        extra: str | None = None,
    ) -> bool:
        """범위 안에 (추가 조건을 만족하는) prices 행이 하나라도 있는가.

        Args:
            start: 시작일 (포함). None 이면 처음부터.
            end: 종료일 (포함). None 이면 끝까지.
            tickers: 티커 필터. None 이면 전부.
            extra: 덧붙일 SQL 조건. 컬럼명은 스키마 화이트리스트에서만 온다.

        Returns:
            행이 있으면 True.
        """
        clauses, params = self._price_clauses(start, end, tickers)
        if extra:
            clauses.append(extra)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        row = self.conn.execute(
            f"SELECT 1 FROM prices {where} LIMIT 1",  # noqa: S608
            params,
        ).fetchone()
        return row is not None

    def _check_daily_loaded(
        self,
        daily: dict[str, pd.DataFrame],
        start: str | pd.Timestamp | None,
        end: str | pd.Timestamp | None,
        tickers: list[str] | None,
        price_fields: tuple[str, ...] | None,
    ) -> None:
        """DAILY(mcap·ev) 적재 누락을 조립 단계에서 드러낸다 (리뷰 SC-4 잔여, 이슈 #120).

        mcap·ev 는 SEP 가 아니라 DAILY 에서 오지만, 팩터의 `requires` 와 전략의
        `subscribed` 는 이를 `"SEP"` 로 묶는다 (구독 단위 선언이지 스토어 상태가 아니다).
        그래서 DAILY 를 한 번도 적재하지 않은 스토어도 요구사항 검사를 통과하고, mcap
        팩터·시총 가중·사이즈 중립화가 빈 시총 위에서 조용히 빠졌다 (CLAUDE.md §1).
        스토어 자체를 보는 여기가 그 누락을 잡는 자리다.

        - 요청한 DAILY 필드가 범위 안에 하나도 없고, 가격 행은 있는데 **어느 DAILY 필드도
          값이 없으면** DAILY 적재가 빠진 것이므로 멈춘다. 다른 DAILY 필드는 있는데 요청한
          필드만 빈 경우(예: `ev` 만 빈 스토어)는 필드 단위 경고가 맡는다.
        - DAILY 값이 가격보다 일찍 끝나면 (증분 적재에서 `daily` 만 빠짐) 끝 구간의 시총이
          빈다 — 멈추지는 않고 경고한다. 시작 쪽은 보지 않는다: DAILY 커버리지는 원래
          SEP 보다 늦게 시작한다 (`04-data-contract.md` §5, 1998년 결측 92%).

        Args:
            daily: `_load_prices` 결과.
            start: 일별 데이터 시작일. None 이면 처음부터.
            end: 일별 데이터 종료일. None 이면 끝까지.
            tickers: 실은 티커. None 이면 전부.
            price_fields: 요청한 일별 필드. None 이면 전부 (DAILY 필드 포함).

        Raises:
            MissingDataError: DAILY 필드를 요청했고 범위 안에 가격 행이 있는데, DAILY 값이
                한 칸도 없을 때.
        """
        wanted = [f for f in DAILY_FIELDS if price_fields is None or f in price_fields]
        if not wanted or not self._has_table("prices"):
            return
        loaded = [f for f in wanted if f in daily]
        if loaded:
            close = daily.get("close")
            if close is None or close.empty:
                return
            last_daily = pd.Timestamp(max(daily[f].index.max() for f in loaded))
            lagging = int((close.index > last_daily).sum())
            if lagging:
                logger.warning(
                    "DAILY(%s) 값이 %s 에서 끝나는데 가격(close)은 %s 까지 있다 — 끝 %d거래일의 "
                    "시총이 비어 시총 필터·가중에서 종목이 빠진다. DAILY 증분 적재가 "
                    "빠졌는지 확인하라 (`--tables ...,daily`).",
                    "·".join(loaded),
                    last_daily.date(),
                    close.index.max().date(),
                    lagging,
                )
            return
        if not daily and not self._has_price_rows(start, end, tickers):
            return  # 범위에 가격 행이 아예 없다 — DAILY 만의 문제가 아니다
        columns = [f for f in DAILY_FIELDS if f in self._columns["prices"]]
        if columns:
            any_daily = " OR ".join(f'"{f}" IS NOT NULL' for f in columns)
            if self._has_price_rows(start, end, tickers, extra=f"({any_daily})"):
                return  # DAILY 는 적재됐고 요청한 필드만 비었다 — 필드 경고로 충분하다
        raise MissingDataError(
            f"DAILY 필드({', '.join(wanted)})가 요청 범위에 한 칸도 없다 — 가격(SEP)은 있는데 "
            "DAILY 가 적재되지 않았다. 이대로 조립하면 시총 팩터·시총 필터·가중이 빈 시총 "
            "위에서 조용히 빠진다 (CLAUDE.md §1, SC-4). DAILY 를 적재하라: "
            "`opt-factor ingest --store <스토어> --provider sharadar --tables daily` 또는 "
            "`opt-factor ingest --store <스토어> --provider csv --kind daily --csv <DAILY 벌크>`. "
            "펀드(ETF)만 고른 경우라면 DAILY 가 원래 시총을 주지 않으니 price_fields 에서 "
            "mcap·ev 를 빼라."
        )

    @staticmethod
    def _where(tickers: list[str] | None) -> tuple[str, list[str]]:
        """티커 필터로 WHERE 절과 바인드 파라미터를 만든다.

        Args:
            tickers: 티커 필터. None 이거나 비었으면 걸지 않는다.

        Returns:
            (`"WHERE ..."` 또는 빈 문자열, `?` 에 바인드할 티커 목록).
        """
        if not tickers:
            return "", []
        return f"WHERE ticker IN ({', '.join('?' * len(tickers))})", list(tickers)

    # ------------------------------------------------------------------ 상태
    def known_tickers(self) -> list[str]:
        """가격 또는 재무 데이터가 실제로 적재된 티커 — 메타 수집 대상.

        `tickers` 테이블은 보지 않는다. 스토어 유니버스(`--universe store`, 적재할
        종목 목록)는 `listed_tickers()` 다 (ST-3).

        Returns:
            prices ∪ fundamentals 의 티커, 정렬된 목록.
        """
        parts = [
            f"SELECT ticker FROM {t}" for t in ("prices", "fundamentals") if self._has_table(t)
        ]
        if not parts:
            return []
        rows = self.conn.execute(" UNION ".join(parts) + " ORDER BY ticker").fetchall()
        return [r[0] for r in rows]

    def listed_tickers(self) -> list[str]:
        """`tickers` 테이블(벤더 티커 메타)의 티커 — 스토어 유니버스 (ST-3).

        데이터 계약 §4-1 의 첫 적재 절차는 TICKERS 벌크만 먼저 넣고 그 목록으로 본
        적재를 한다. 그 시점에 가격·재무는 비어 있으므로 `known_tickers()` 로는 빈
        유니버스가 되거나, 파일럿 적재가 남아 있으면 그 종목으로 조용히 좁혀진다
        (폐지 종목을 넣어 생존편향을 없애려던 목적이 무산된다).

        Returns:
            `tickers` 테이블의 티커, 정렬된 목록. 테이블이 없거나 비었으면 빈 목록.
        """
        if not self._has_table("tickers"):
            return []
        rows = self.conn.execute(
            "SELECT DISTINCT ticker FROM tickers WHERE ticker IS NOT NULL ORDER BY ticker"
        ).fetchall()
        return [r[0] for r in rows]

    def set_store_meta(self, key: str, value: str) -> None:
        """스토어 메타데이터 한 키를 쓴다 (있으면 덮어쓴다).

        Args:
            key: 메타데이터 키 (예: `META_SURVIVORSHIP_BIASED`).
            value: 문자열 값.

        Raises:
            ReadOnlyStoreError: 읽기 전용으로 연 스토어일 때.
        """
        self._require_writable("set_store_meta")
        self.conn.execute(
            "INSERT OR REPLACE INTO store_meta (key, value) VALUES (?, ?)", [key, value]
        )

    def store_meta(self) -> dict[str, str]:
        """스토어 메타데이터 전체.

        Returns:
            키 → 값. 메타 테이블이 없는 옛 DB 는 빈 dict.
        """
        # `_has_table` 은 스키마 대조 대상 테이블만 안다 — 메타 테이블은 카탈로그에서 직접 본다
        exists = self.conn.execute(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = 'store_meta'"
        ).fetchone()
        if not exists or not exists[0]:
            return {}
        rows = self.conn.execute("SELECT key, value FROM store_meta ORDER BY key").fetchall()
        return {str(k): str(v) for k, v in rows}

    def data_warnings(self) -> list[str]:
        """이 스토어로 만든 결과마다 보여야 할 데이터 경고 (§1-b).

        낙관 쪽 어긋남은 스스로 드러나지 않으므로 결과 옆에 찍는다.

        Returns:
            경고 문장 목록. 생존편향 플래그가 `"true"` 면 `SURVIVORSHIP_WARNING`.
        """
        meta = self.store_meta()
        out: list[str] = []
        if meta.get(META_SURVIVORSHIP_BIASED, "").lower() == "true":
            out.append(SURVIVORSHIP_WARNING)
        return out

    def coverage(self) -> pd.DataFrame:
        """테이블별 행수·기간 — CLI status 와 수동 점검용.

        Returns:
            테이블당 한 행 (table, rows, tickers, first, last). tickers 테이블은 기간이
            None. DB 에 없는 테이블(읽기 전용으로 연 옛 DB)은 0행으로 적는다.
        """
        rows = []
        for table, date_col in [
            ("fundamentals", "calendardate"),
            ("institutions", "calendardate"),
            ("insiders", "calendardate"),
            ("prices", "date"),
            ("actions", "date"),
            ("sp500", "date"),
        ]:
            r: tuple[object, ...] = (0, 0, None, None)
            if self._has_table(table):
                r = self.conn.execute(
                    f"SELECT COUNT(*), COUNT(DISTINCT ticker), MIN({date_col}), "
                    f"MAX({date_col}) FROM {table}"
                ).fetchone() or (0, 0, None, None)
            rows.append(
                {
                    "table": table,
                    "rows": r[0],
                    "tickers": r[1],
                    "first": r[2],
                    "last": r[3],
                }
            )
        n_meta = (
            self.conn.execute("SELECT COUNT(*) FROM tickers").fetchone()
            if self._has_table("tickers")
            else None
        )
        rows.append(
            {
                "table": "tickers",
                "rows": n_meta[0] if n_meta else 0,
                "tickers": n_meta[0] if n_meta else 0,
                "first": None,
                "last": None,
            }
        )
        return pd.DataFrame(rows)
