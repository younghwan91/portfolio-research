"""
PIT 스토어 — DuckDB 기반 bitemporal 저장소

테이블 구조 (전부 정규화 필드명 — 벤더 이름은 어댑터에서 끝난다):

| 테이블 | 키 | 내용 |
|---|---|---|
| fundamentals | (ticker, calendardate, dimension) | SF1 분기 재무 + datekey |
| institutions | (ticker, calendardate) | 13F 집계 + datekey (분기말+45일) |
| insiders | (ticker, calendardate) | 내부자 분기 집계 + datekey (분기말+3일) |
| estimates | (ticker, calendardate) | 애널리스트 추정치 + datekey |
| prices | (ticker, date) | 일별 가격·거래량·시총 (SEP+DAILY 컬럼 병합) |
| tickers | (ticker) | 섹터·소재지·유형 메타 |

13F 와 내부자를 다른 테이블에 두는 이유: 같은 분기라도 공시 지연이
다르다 (+45일 vs +3일). 한 테이블에 datekey 하나로 합치면 둘 중 하나의
가용 시점이 왜곡된다 — 실데이터 적재에서 확인된 설계 결함의 수정.

퀀트 관점:
- 같은 (ticker, calendardate) 에 공시가 여러 번 오면 (정정공시)
  **최초 datekey 의 값**을 유지한다 — 시장이 처음 본 숫자가 백테스트가
  봐야 하는 숫자다. 정정치를 쓰면 look-ahead 다.
- build_context() 는 소스별 datekey 를 분리해 넘긴다. 13F(+45일)와
  실적공시의 지연 차이가 표현식 트리의 avail 전파로 이어진다.
"""

from __future__ import annotations

import logging
from pathlib import Path

import duckdb
import pandas as pd

from opt_portfolio.factor.data import schema
from opt_portfolio.factor.dsl.context import PanelContext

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
ESTIMATE_FIELDS = _quarterly_fields(("FMP",))
PRICE_FIELDS = sorted(
    s.name for s in schema.FIELDS.values() if s.grid == "daily" and s.kind in ("price", "stock")
)
META_FIELDS = sorted(s.name for s in schema.FIELDS.values() if s.kind == "meta") + ["name"]

#: 테이블별 업서트 키 — 같은 키의 행은 한 번만 남는다 (`_upsert` 는 최초 공시 우선,
#: 이벤트 테이블은 덮어쓰기). DDL 에는 PRIMARY KEY 가 없으므로 이 표가 키의 유일한 정의다.
TABLE_KEYS: dict[str, tuple[str, ...]] = {
    "fundamentals": ("ticker", "calendardate", "dimension"),
    "institutions": ("ticker", "calendardate"),
    "insiders": ("ticker", "calendardate"),
    "estimates": ("ticker", "calendardate"),
    "prices": ("ticker", "date"),
    "tickers": ("ticker",),
    "actions": ("ticker", "date", "action"),
    "sp500": ("date", "action", "ticker"),
}


class PITStore:
    """벤더 중립 point-in-time 저장소.

    Attributes:
        path: DuckDB 파일 경로 (문자열). `":memory:"` 면 인메모리.
        conn: 열린 DuckDB 연결 (쓰기 모드).
    """

    def __init__(self, path: str | Path = ":memory:") -> None:
        """DuckDB 를 열고 테이블이 없으면 만든다 (없는 메타 컬럼도 붙인다).

        Args:
            path: DuckDB 파일 경로. 기본 `":memory:"` (인메모리).
        """
        self.path = str(path)
        self.conn = duckdb.connect(self.path)
        self._init_schema()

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

    def _add_missing_columns(self, table: str, want: dict[str, str]) -> list[str]:
        """`table` 에 없는 컬럼만 붙이고 붙인 이름을 돌려준다 (있으면 그대로 둔다).

        스키마가 자란 뒤 옛 DB 를 열었을 때 조용히 어긋나지 않게 하는 것이 목적이다.

        **값을 채우지 않고, 재적재로도 안 채워진다.** `tickers` 업서트는 `merge_fields=False`
        라 `INSERT ... WHERE NOT EXISTS` 만 한다 — 이미 있는 티커 행은 건드리지 않으므로
        `opt-factor ingest --kind tickers` 를 다시 돌려도 새 컬럼은 NULL 로 남는다.
        채우려면 **스토어를 새로 짓거나** 해당 행을 지우고 다시 넣어야 한다.
        (`~/data/us_micro.duckdb` 는 Airflow DAG 가 날마다 통째로 새로 지으므로 이 경로를
        탈 일이 없다 — 이 함수가 값을 하는 곳은 로컬 연구용 DB·백업본처럼 **오래 사는**
        스토어다.)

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
                "%s: 스키마에 없던 컬럼 %d개를 붙였다 %s — 값은 비어 있고 **재적재로도 "
                "안 채워진다** (기존 행은 업서트가 건드리지 않는다). 채우려면 스토어를 "
                "새로 짓거나 해당 행을 지우고 다시 넣어라.",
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
            CREATE TABLE IF NOT EXISTS estimates (
                ticker VARCHAR NOT NULL,
                calendardate DATE NOT NULL,
                datekey DATE NOT NULL,
                {cols(ESTIMATE_FIELDS)}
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
        self._add_missing_columns("tickers", {f: "VARCHAR" for f in META_FIELDS})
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
        )

    def upsert_institutions(self, df: pd.DataFrame) -> int:
        """13F 분기 집계를 업서트. 필수 컬럼: ticker/calendardate/datekey.

        Args:
            df: inst_shares·inst_holders 를 담은 프레임.

        Returns:
            새로 삽입한 행 수 (같은 키의 기존 행은 유지).
        """
        return self._upsert(
            "institutions", df, keys=TABLE_KEYS["institutions"], fields=INSTITUTION_FIELDS
        )

    def upsert_insiders(self, df: pd.DataFrame) -> int:
        """내부자 분기 집계를 업서트. 필수 컬럼: ticker/calendardate/datekey.

        Args:
            df: insider_net_shares 를 담은 프레임.

        Returns:
            새로 삽입한 행 수 (같은 키의 기존 행은 유지).
        """
        return self._upsert("insiders", df, keys=TABLE_KEYS["insiders"], fields=INSIDER_FIELDS)

    def upsert_estimates(self, df: pd.DataFrame) -> int:
        """애널리스트 추정치를 업서트. 필수 컬럼: ticker/calendardate/datekey.

        Args:
            df: eps_growth_fwd·eps_est_fwd 를 담은 프레임.

        Returns:
            새로 삽입한 행 수 (같은 키의 기존 행은 유지).
        """
        return self._upsert("estimates", df, keys=TABLE_KEYS["estimates"], fields=ESTIMATE_FIELDS)

    def upsert_prices(self, df: pd.DataFrame) -> int:
        """일별 가격·시총을 업서트. 키는 (ticker, date), datekey 는 없다.

        기존 행의 빈 컬럼은 들어온 값으로 채운다 — SEP 와 DAILY 가 같은 행을 나눠 채운다.

        Args:
            df: 정규화된 일별 프레임.

        Returns:
            새로 삽입한 행 수 (기존 행을 채운 것은 세지 않는다).
        """
        return self._upsert(
            "prices",
            df,
            keys=TABLE_KEYS["prices"],
            fields=PRICE_FIELDS,
            has_datekey=False,
            merge_fields=True,  # SEP(가격)와 DAILY(시총)가 같은 행의 다른 컬럼을 채운다
        )

    def _upsert_events(self, table: str, df: pd.DataFrame, keys: tuple[str, ...]) -> int:
        """이벤트 테이블(actions/sp500) 업서트 — 같은 키의 중복은 최초 1건만.

        들어온 키와 같은 기존 행은 지우고 새로 넣는다 (일반 `_upsert` 와 달리 덮어쓴다).

        Args:
            table: `actions` 또는 `sp500`.
            df: 이벤트 프레임 (ticker·date·action·value·name·contraticker 중 일부).
            keys: 중복 판정 키 컬럼.

        Returns:
            넣은 행 수 (입력 안 중복 제거 후).

        Raises:
            ValueError: 키 컬럼이 빠졌을 때.
        """
        if df.empty:
            return 0
        cols = [c for c in ("ticker", "date", "action", "value", "name", "contraticker") if c in df]
        missing = [k for k in keys if k not in cols]
        if missing:
            raise ValueError(f"{table} 업서트에 필수 컬럼 누락: {missing}")
        frame = df.loc[:, ~df.columns.duplicated()][cols].copy()
        frame["date"] = pd.to_datetime(frame["date"]).dt.date
        if "value" in frame:
            frame["value"] = pd.to_numeric(frame["value"], errors="coerce")
        frame = frame.drop_duplicates(subset=list(keys), keep="first").reset_index(drop=True)

        self.conn.register("_events", frame)
        joined = " AND ".join(f't."{k}" = s."{k}"' for k in keys)
        self.conn.execute(
            f"DELETE FROM {table} t USING _events s WHERE {joined}"  # noqa: S608
        )
        self.conn.execute(
            f"INSERT INTO {table} ({','.join(cols)}) SELECT {','.join(cols)} FROM _events"  # noqa: S608
        )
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
        self, incoming: pd.DataFrame, tol: float = 1e-4
    ) -> dict[str, float]:
        """겹치는 날짜의 수정주가 비율 → 종목별 재조정 계수.

        벤더의 `closeadj` 는 분할·배당이 생기면 과거 전체가 다시 계산된다.
        풀 히스토리를 받아두고 최근 구간만 증분 적재하면, 스토어의 옛 계수
        구간과 새로 받은 구간 사이 경계에 **가짜 수익률**이 생긴다.

        겹치는 날짜에서 (새 값 / 옛 값) 이 1 이 아니면 재조정이 일어난 것이고,
        그 비율이 곧 계수다. 비율이 날짜마다 다르면(분할이 아니라 데이터 정정)
        판단 근거가 없으므로 보고하지 않는다 — 추측으로 과거를 고치지 않는다.

        Args:
            incoming: 새로 받은 일별 가격 (ticker·date·close).
            tol: 비율의 표준편차와 1 로부터의 거리에 쓰는 허용 오차.

        Returns:
            {ticker: factor} — 1 에서 유의하게 벗어난 종목만. 겹침이 없으면 제외.
        """
        if incoming.empty or "close" not in incoming.columns:
            return {}
        new = incoming[["ticker", "date", "close"]].dropna()
        if new.empty:
            return {}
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
            return {}
        stored["date"] = pd.to_datetime(stored["date"])

        merged = stored.merge(new, on=["ticker", "date"], suffixes=("_old", "_new"))
        merged = merged[merged["close_old"] > 0]
        if merged.empty:
            return {}
        merged["ratio"] = merged["close_new"] / merged["close_old"]

        factors: dict[str, float] = {}
        for ticker, group in merged.groupby("ticker"):
            ratios = group["ratio"]
            if ratios.std(ddof=0) > tol:  # 일관된 배수가 아니면 분할이 아니다
                continue
            factor = float(ratios.mean())
            if abs(factor - 1.0) > tol:
                factors[str(ticker)] = factor
        return factors

    def rescale_prices(self, factors: dict[str, float]) -> int:
        """저장된 수정주가에 계수를 곱해 재조정 이전 구간을 새 기준에 맞춘다.

        `close`(=closeadj) 만 대상이다 — `closeunadj`·`open`/`high`/`low` 는
        벤더가 주는 원시값이라 재조정되지 않는다.

        Args:
            factors: {ticker: 계수} — `detect_adjustment_factors` 의 결과.

        Returns:
            DuckDB 가 보고한 갱신 행 수의 합. 계수가 없으면 0.
        """
        if not factors:
            return 0
        total = 0
        for ticker, factor in factors.items():
            cur = self.conn.execute(
                "UPDATE prices SET close = close * ? WHERE ticker = ? AND close IS NOT NULL",
                [factor, ticker],
            )
            row = cur.fetchone() if cur.description else None
            total += int(row[0]) if row else 0
            logger.warning(
                "수정주가 소급 재조정: %s × %.6f — 벤더가 과거를 다시 계산했습니다",
                ticker,
                factor,
            )
        return total

    def upsert_tickers(self, df: pd.DataFrame) -> int:
        """티커 메타를 업서트. 값은 문자열로 저장하고, 이미 있는 티커 행은 건드리지 않는다.

        Args:
            df: 정규화된 티커 메타 프레임.

        Returns:
            새로 삽입한 행 수.
        """
        return self._upsert(
            "tickers",
            df,
            keys=TABLE_KEYS["tickers"],
            fields=META_FIELDS,
            has_datekey=False,
            string_fields=True,
        )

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
    ) -> int:
        """공통 업서트 — 없는 키만 삽입한다 (같은 키의 기존 행은 유지, 최초 공시 우선).

        키 결측 행은 버리되 경고로 남기고, 입력 안 같은 키는 (datekey 가 있으면 가장 이른
        datekey 의) 첫 행만 남긴다.

        Args:
            table: 대상 테이블 이름.
            df: 들어온 프레임.
            keys: 중복 판정 키 컬럼.
            fields: 저장할 값 필드. 프레임에 있는 것만 쓴다.
            defaults: 프레임에 없을 때 채울 컬럼 → 값.
            has_datekey: True 면 `datekey` 도 필수 컬럼이고 정렬 기준이 된다.
            string_fields: True 면 값 필드를 숫자로 바꾸지 않는다.
            merge_fields: True 면 기존 행의 컬럼을 들어온 값으로 채운다
                (`COALESCE(새 값, 옛 값)`).

        Returns:
            새로 삽입한 행 수.

        Raises:
            ValueError: 필수 컬럼(키, datekey)이 빠졌을 때.
        """
        if df.empty:
            return 0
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
        before = len(frame)
        frame = frame.dropna(subset=required)
        if before != len(frame):
            logger.warning(
                "%s: 키 결측으로 %d행 제외 (수신 %d행) — 벤더 데이터 품질 문제",
                table,
                before - len(frame),
                before,
            )
        present_fields = [f for f in fields if f in frame.columns]
        all_cols = required + present_fields
        frame = frame[all_cols]
        if not string_fields:
            for f in present_fields:
                frame[f] = pd.to_numeric(frame[f], errors="coerce")

        # 같은 키의 재공시(정정)는 최초 datekey 를 유지한다 — PIT 원칙
        sort_cols = required if has_datekey else list(keys)
        frame = (
            frame.sort_values(sort_cols)
            .drop_duplicates(subset=list(keys), keep="first")
            .reset_index(drop=True)
        )

        self.conn.register("_incoming", frame)
        key_match = " AND ".join(f"t.{k} = i.{k}" for k in keys)
        col_list = ", ".join(f'"{c}"' for c in all_cols)
        # 없는 행 삽입. PIT 테이블은 기존 행 유지(최초 공시 우선),
        # merge_fields 테이블은 기존 행의 빈 컬럼을 추가로 채운다.
        result = self.conn.execute(
            f"""
            INSERT INTO {table} ({col_list})
            SELECT {col_list} FROM _incoming i
            WHERE NOT EXISTS (SELECT 1 FROM {table} t WHERE {key_match})
            """
        ).fetchone()
        if merge_fields and present_fields:
            set_clause = ", ".join(f'"{f}" = COALESCE(i."{f}", t."{f}")' for f in present_fields)
            self.conn.execute(
                f"UPDATE {table} t SET {set_clause} FROM _incoming i WHERE {key_match}"
            )
        self.conn.unregister("_incoming")
        count = int(result[0]) if result else 0  # DuckDB INSERT 는 삽입 행수를 반환
        logger.info("%s: %d행 삽입 (%d행 수신)", table, count, len(df))
        return count

    # ------------------------------------------------------------ 컨텍스트 조립
    def build_context(
        self,
        start: str | pd.Timestamp | None = None,
        end: str | pd.Timestamp | None = None,
        tickers: list[str] | None = None,
        benchmark: str | None = None,
        price_fields: tuple[str, ...] | None = None,
    ) -> PanelContext:
        """저장소 → PanelContext.

        Args:
            start: 일별 데이터 시작일. None 이면 처음부터.
            end: 일별 데이터 종료일. None 이면 끝까지.
            tickers: 실을 티커. None 이면 전부.
            benchmark: 지정 시 해당 티커의 일별 수익률을
                meta['benchmark_return'] 으로 넣는다 (베타 팩터·타이밍용).
            price_fields: 실을 일별 필드. None 이면 전부.
                패널 하나가 6,895종목 × 7,190일 기준 약 400MB 이므로,
                안 쓰는 필드를 싣는 것만으로 GB 단위가 낭비된다.

        Returns:
            분기 패널(소스별 공시일 포함)·일별 패널(date × ticker)·티커 메타를 담은
            `PanelContext`.
        """
        quarterly: dict[str, pd.DataFrame] = {}
        avail_by_source: dict[str, pd.DataFrame] = {}

        fund, fund_avail = self._load_quarterly(
            "fundamentals", FUND_FIELDS, tickers, extra="dimension = 'ARQ'"
        )
        quarterly.update(fund)
        if fund_avail is not None:
            avail_by_source["SF1"] = fund_avail

        inst, inst_avail = self._load_quarterly("institutions", INSTITUTION_FIELDS, tickers)
        quarterly.update(inst)
        if inst_avail is not None:
            avail_by_source["SF3"] = inst_avail

        ins, ins_avail = self._load_quarterly("insiders", INSIDER_FIELDS, tickers)
        quarterly.update(ins)
        if ins_avail is not None:
            avail_by_source["SF2"] = ins_avail

        est, est_avail = self._load_quarterly("estimates", ESTIMATE_FIELDS, tickers)
        quarterly.update(est)
        if est_avail is not None:
            avail_by_source["FMP"] = est_avail

        daily = self._load_prices(start, end, tickers, price_fields)
        meta = self._load_meta()

        calendar = None
        for frame in daily.values():
            calendar = pd.DatetimeIndex(frame.index)
            break

        if benchmark and "close" in daily and benchmark in daily["close"].columns:
            meta["benchmark_return"] = daily["close"][benchmark].pct_change(fill_method=None)

        return PanelContext(
            quarterly=quarterly,
            availability=fund_avail,
            availability_by_source=avail_by_source,
            daily=daily,
            meta=meta,
            calendar=calendar,
        )

    def _load_quarterly(
        self,
        table: str,
        fields: list[str],
        tickers: list[str] | None,
        extra: str | None = None,
    ) -> tuple[dict[str, pd.DataFrame], pd.DataFrame | None]:
        """분기 테이블 → 필드별 (calendardate × ticker) 패널과 공시일 패널.

        Args:
            table: 분기 테이블 이름.
            fields: 피벗할 필드. 값이 전부 결측인 필드는 빠진다.
            tickers: 실을 티커. None 이면 전부.
            extra: WHERE 에 덧붙일 SQL 조건 (예: `"dimension = 'ARQ'"`).

        Returns:
            ({필드: calendardate × ticker 패널}, calendardate × ticker 의 최초 datekey 패널).
            테이블이 비었으면 ({}, None).
        """
        where, params = self._where(tickers=tickers, extra=extra)
        raw = self.conn.execute(
            f"SELECT * FROM {table} {where} ORDER BY ticker, calendardate", params
        ).df()
        if raw.empty:
            return {}, None

        raw["calendardate"] = pd.to_datetime(raw["calendardate"])
        raw["datekey"] = pd.to_datetime(raw["datekey"])

        frames = {}
        for f in fields:
            if f in raw.columns and raw[f].notna().any():
                frames[f] = raw.pivot_table(
                    index="calendardate", columns="ticker", values=f, aggfunc="first"
                )
        avail = raw.pivot_table(
            index="calendardate", columns="ticker", values="datekey", aggfunc="min"
        )
        return frames, avail

    def _load_prices(
        self,
        start: str | pd.Timestamp | None,
        end: str | pd.Timestamp | None,
        tickers: list[str] | None,
        fields: tuple[str, ...] | None = None,
    ) -> dict[str, pd.DataFrame]:
        """prices 테이블 → 필드별 (date × ticker) 패널.

        Args:
            start: 시작일 (포함). None 이면 처음부터.
            end: 종료일 (포함). None 이면 끝까지.
            tickers: 실을 티커. None 이면 전부.
            fields: 읽을 일별 필드. None 이면 `PRICE_FIELDS` 전부.

        Returns:
            {필드: date × ticker 패널}. 값이 전부 결측인 필드는 빠지고, 행이 없으면 빈 dict.
        """
        clauses, params = [], []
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

        # 필드 선택은 **SQL 단계에서** 한다. SELECT * 로 전부 읽은 뒤 버리면
        # 피크 메모리가 그대로다 — 6,895종목 15M행 × 10컬럼을 먼저 물리면
        # 피벗 전에 이미 수 GB 다. 이 순서 때문에 OOM 이 났다 (2026-08-15).
        wanted = PRICE_FIELDS if fields is None else [f for f in PRICE_FIELDS if f in fields]
        cols = ", ".join(f'"{c}"' for c in ["ticker", "date", *wanted])
        raw = self.conn.execute(
            f"SELECT {cols} FROM prices {where} ORDER BY date",  # noqa: S608 (컬럼명은 화이트리스트)
            params,
        ).df()
        if raw.empty:
            return {}
        raw["date"] = pd.to_datetime(raw["date"])
        return {
            f: raw.pivot_table(index="date", columns="ticker", values=f, aggfunc="first")
            for f in wanted
            if f in raw.columns and raw[f].notna().any()
        }

    def _load_meta(self) -> dict[str, pd.Series]:
        """tickers 테이블 → 메타 필드별 Series (index = ticker).

        Returns:
            {메타 필드: ticker 인덱스 Series}. 테이블이 비었으면 빈 dict.
        """
        raw = self.conn.execute("SELECT * FROM tickers").df()
        if raw.empty:
            return {}
        raw = raw.set_index("ticker")
        return {f: raw[f] for f in META_FIELDS if f in raw.columns}

    @staticmethod
    def _where(tickers: list[str] | None, extra: str | None) -> tuple[str, list[str]]:
        """티커 필터와 추가 조건으로 WHERE 절과 바인드 파라미터를 만든다.

        Args:
            tickers: 티커 필터. None 이거나 비었으면 걸지 않는다.
            extra: 덧붙일 SQL 조건. None 이면 없음.

        Returns:
            (`"WHERE ..."` 또는 빈 문자열, `?` 에 바인드할 티커 목록).
        """
        clauses, params = [], []
        if tickers:
            clauses.append(f"ticker IN ({', '.join('?' * len(tickers))})")
            params.extend(tickers)
        if extra:
            clauses.append(extra)
        return (f"WHERE {' AND '.join(clauses)}" if clauses else ""), params

    # ------------------------------------------------------------------ 상태
    def known_tickers(self) -> list[str]:
        """가격 또는 재무 데이터가 실제로 적재된 티커 — 메타 수집 대상.

        Returns:
            prices ∪ fundamentals 의 티커, 정렬된 목록.
        """
        rows = self.conn.execute(
            "SELECT ticker FROM prices UNION SELECT ticker FROM fundamentals ORDER BY ticker"
        ).fetchall()
        return [r[0] for r in rows]

    def coverage(self) -> pd.DataFrame:
        """테이블별 행수·기간 — CLI status 와 수동 점검용.

        Returns:
            테이블당 한 행 (table, rows, tickers, first, last). tickers 테이블은 기간이 None.
        """
        rows = []
        for table, date_col in [
            ("fundamentals", "calendardate"),
            ("institutions", "calendardate"),
            ("insiders", "calendardate"),
            ("estimates", "calendardate"),
            ("prices", "date"),
        ]:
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
        n_meta = self.conn.execute("SELECT COUNT(*) FROM tickers").fetchone()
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
