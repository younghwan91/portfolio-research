"""
Smart Data Caching System using DuckDB

This module provides efficient storage and retrieval of historical price data
with automatic incremental updates to minimize redundant API calls.

퀀트 관점:
- DuckDB는 OLAP 쿼리에 최적화된 열 기반 DB (시계열 데이터에 적합)
- 증분 업데이트로 yfinance API 호출 최소화 (rate limit 회피)
- 자동 데이터 검증으로 데이터 무결성 보장

수정주가(`auto_adjust=True`)는 수집 시점마다 배당·분할 조정 기준이 바뀐다. 그래서 한 티커를
다시 받을 때는 캐시 구간과 요청 구간을 합친 전체를 받아 그 티커의 행을 통째로 교체한다 —
서로 다른 시점의 조정 기준이 한 시계열에 섞이면 경계에 가짜 수익률이 생긴다 (A 1-16).
요청한 티커 중 하나라도 데이터를 못 받으면 예외를 던진다 — 일부 자산이 빠진 패널을 조용히
돌려주지 않는다 (A 1-17, CLAUDE.md §1).
"""

import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd
import yfinance as yf
from tenacity import retry, stop_after_attempt, wait_exponential

from ..config import CACHE

logger = logging.getLogger(__name__)

#: yfinance 요청 하나의 타임아웃(초). 라이브러리 기본값에 기대지 않고 명시한다 (A 3-4).
YF_TIMEOUT_SECONDS = 30.0


class MissingPriceDataError(ValueError):
    """요청한 티커 중 일부의 가격을 캐시·다운로드 어디서도 얻지 못했다 (A 1-17)."""


class DataCache:
    """DuckDB-based cache manager for historical market data.

    Features:
    - Fast columnar storage optimized for time series data
    - Automatic incremental updates (only fetch missing data)
    - Metadata tracking for cache freshness
    - Built-in cache management utilities
    - Data validation and integrity checks

    Attributes:
        db_path: DuckDB 파일 경로.
        conn: 열린 DuckDB 연결. 모든 메서드가 이 연결 하나를 쓴다.
    """

    def __init__(self, db_path: str = CACHE.DB_PATH) -> None:
        """Initialize cache with DuckDB database.

        상위 디렉터리를 (없으면) 만들고, 연결을 연 뒤 테이블·인덱스를 준비한다.

        Args:
            db_path: Path to the DuckDB database file. 기본값은 `CACHE.DB_PATH`.
        """
        cache_dir = Path(db_path).parent
        cache_dir.mkdir(exist_ok=True)

        self.db_path = db_path
        self._lock = threading.Lock()
        self.conn = duckdb.connect(str(db_path))
        self._init_database()

    def _init_database(self) -> None:
        """Create database schema for price data and metadata.

        `price_data`·`cache_metadata`·`momentum_cache` 테이블과 `idx_price_date` 인덱스를
        `IF NOT EXISTS` 로 만든다 — 이미 있으면 그대로 둔다.
        """
        # Table for historical price data
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS price_data (
                ticker VARCHAR NOT NULL,
                date DATE NOT NULL,
                close DOUBLE NOT NULL,
                open DOUBLE,
                high DOUBLE,
                low DOUBLE,
                volume BIGINT,
                last_updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (ticker, date)
            )
        """)

        # Table for tracking cache metadata
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS cache_metadata (
                ticker VARCHAR PRIMARY KEY,
                earliest_date DATE,
                latest_date DATE,
                last_updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                record_count INTEGER
            )
        """)

        # Index for faster date-based queries
        self.conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_price_date
            ON price_data(date, ticker)
        """)

        # Table for storing calculated metrics (optional caching)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS momentum_cache (
                ticker VARCHAR NOT NULL,
                date DATE NOT NULL,
                momentum_1m DOUBLE,
                momentum_3m DOUBLE,
                momentum_6m DOUBLE,
                momentum_12m DOUBLE,
                momentum_score DOUBLE,
                last_updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (ticker, date)
            )
        """)

    def get_data(
        self,
        tickers: str | list[str],
        start_date: str | datetime,
        end_date: str | datetime,
    ) -> pd.DataFrame:
        """Retrieve cached price data for given tickers and date range.

        캐시에 있는 종가만 읽는다 — 빠진 구간을 내려받지는 않는다(`get_incremental_data` 가 한다).

        Args:
            tickers: List of ticker symbols or single ticker
            start_date: Start date (string or datetime), 양끝 포함.
            end_date: End date (string or datetime), 양끝 포함.

        Returns:
            DataFrame with dates as index and tickers as columns (종가, date × ticker).
            캐시에 없거나 읽기 오류가 나면 빈 DataFrame(오류는 로그로 남긴다).
        """
        if isinstance(tickers, str):
            tickers = [tickers]

        placeholders = ", ".join(["?" for _ in tickers])
        query = f"""
            SELECT date, ticker, close
            FROM price_data
            WHERE ticker IN ({placeholders})
            AND date BETWEEN ? AND ?
            ORDER BY date, ticker
        """

        try:
            result = self.conn.execute(query, [*tickers, str(start_date), str(end_date)]).df()

            if result.empty:
                return pd.DataFrame()

            # Pivot to wide format (dates x tickers)
            df = result.pivot(index="date", columns="ticker", values="close")
            df.index = pd.to_datetime(df.index)
            df.index.name = "date"

            return df
        except Exception as e:
            logger.error("Error reading from cache: %s", e)
            return pd.DataFrame()

    def get_ohlcv(
        self, ticker: str, start_date: str | datetime, end_date: str | datetime
    ) -> pd.DataFrame:
        """Retrieve full OHLCV data for a single ticker.

        Args:
            ticker: Ticker symbol
            start_date: Start date, 양끝 포함.
            end_date: End date, 양끝 포함.

        Returns:
            DataFrame with OHLCV columns (`Open`·`High`·`Low`·`Close`·`Volume`, 날짜 인덱스).
            데이터가 없거나 읽기 오류가 나면 빈 DataFrame.
        """
        query = """
            SELECT date, open, high, low, close, volume
            FROM price_data
            WHERE ticker = ?
            AND date BETWEEN ? AND ?
            ORDER BY date
        """

        try:
            result = self.conn.execute(query, [ticker, str(start_date), str(end_date)]).df()

            if result.empty:
                return pd.DataFrame()

            result["date"] = pd.to_datetime(result["date"])
            result.set_index("date", inplace=True)
            result.columns = ["Open", "High", "Low", "Close", "Volume"]

            return result
        except Exception as e:
            logger.error("Error reading OHLCV from cache: %s", e)
            return pd.DataFrame()

    def save_data(self, df: pd.DataFrame, tickers: list[str]) -> None:
        """Save price data to cache.

        넓은 표를 (date, ticker, close) 긴 형식으로 바꿔 NaN 을 버린다. 값이 하나라도 있는
        티커는 기존 행을 **통째로 지우고** 새 행으로 바꾼다 — 수정주가는 수집 시점마다 조정
        기준이 달라서, 겹치는 날짜만 덮어쓰면 두 기준이 한 시계열에 섞인다 (A 1-16).
        그다음 티커별 메타데이터(최초·최종일, 행 수)를 갱신한다. 한 트랜잭션으로 돌리고,
        실패하면 되돌린 뒤 예외를 다시 던진다 — 예전에는 로그만 남기고 삼켜서 호출자가 저장에
        성공한 줄 알았다 (A 1-17).

        값이 하나도 없는 티커(yfinance 는 티커별 실패를 예외 없이 NaN 열로 준다)는 기존 캐시를
        건드리지 않고 경고를 남긴다.

        Args:
            df: DataFrame with dates as index and tickers as columns
            tickers: 저장하려던 티커 목록. 이 중 `df` 에 값이 없는 티커를 경고로 알린다.

        Raises:
            duckdb.Error: 쓰기에 실패했을 때(트랜잭션은 되돌린다).
        """
        if df.empty:
            if tickers:
                logger.warning("save_data: 빈 표라 저장할 가격이 없다 — 티커 %s", sorted(tickers))
            return

        # Convert to long format for database storage
        df_long = df.reset_index()
        df_long.columns = ["date"] + list(df.columns)
        df_long = df_long.melt(id_vars=["date"], var_name="ticker", value_name="close")

        # Remove any NaN values
        df_long = df_long.dropna(subset=["close"])

        # Convert date to proper format
        df_long["date"] = pd.to_datetime(df_long["date"]).dt.date

        saved_tickers = [str(t) for t in df_long["ticker"].unique()]
        empty_tickers = sorted(set(tickers) - set(saved_tickers))
        if empty_tickers:
            logger.warning(
                "save_data: 값이 하나도 없는 티커는 저장하지 않는다(기존 캐시 유지): %s",
                empty_tickers,
            )
        if not saved_tickers:
            return

        placeholders = ", ".join(["?" for _ in saved_tickers])
        self.conn.execute("BEGIN TRANSACTION")
        try:
            # 티커 단위로 통째로 교체한다 — 조정 기준이 다른 옛 행을 남기지 않는다 (A 1-16)
            self.conn.execute(
                f"DELETE FROM price_data WHERE ticker IN ({placeholders})", saved_tickers
            )
            self.conn.execute("""
                INSERT OR REPLACE INTO price_data (ticker, date, close, last_updated)
                SELECT ticker, date, close, CURRENT_TIMESTAMP
                FROM df_long
            """)

            # Update metadata for each ticker
            for ticker in saved_tickers:
                self.conn.execute(
                    """
                    INSERT OR REPLACE INTO cache_metadata
                    (ticker, earliest_date, latest_date, last_updated, record_count)
                    SELECT
                        ?,
                        MIN(date),
                        MAX(date),
                        CURRENT_TIMESTAMP,
                        COUNT(*)
                    FROM price_data
                    WHERE ticker = ?
                """,
                    [ticker, ticker],
                )

            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            logger.exception("Error saving to cache (rolled back): %s", saved_tickers)
            raise
        logger.info("Cached %d price records for %d tickers", len(df_long), len(saved_tickers))

    def _cached_bounds(self, ticker: str) -> tuple[pd.Timestamp, pd.Timestamp] | None:
        """메타데이터에 기록된 티커의 캐시 구간을 돌려준다.

        Args:
            ticker: Ticker symbol

        Returns:
            (최초일, 최종일). 메타데이터가 없으면 None.
        """
        meta = self.conn.execute(
            "SELECT earliest_date, latest_date FROM cache_metadata WHERE ticker = ?",
            [ticker],
        ).df()
        if meta.empty:
            return None
        return (
            pd.Timestamp(meta["earliest_date"].iloc[0]),
            pd.Timestamp(meta["latest_date"].iloc[0]),
        )

    def find_spliced_tickers(self, tickers: list[str]) -> list[str]:
        """서로 다른 수집 시점의 행이 섞여 있는 티커를 찾는다 (A 1-16).

        한 번의 `save_data` 는 한 트랜잭션이라 모든 행의 `last_updated` 가 같다. 그러니
        `last_updated` 가 둘 이상인 티커는 이 수정 전 버전이 겹치는 날짜만 덮어쓴 캐시 —
        조정 기준이 다른 가격이 이어 붙은 시계열이다.

        Args:
            tickers: 검사할 티커 목록.

        Returns:
            섞인 티커 목록(정렬). 없으면 빈 리스트.
        """
        if not tickers:
            return []
        placeholders = ", ".join(["?" for _ in tickers])
        rows = self.conn.execute(
            f"""
            SELECT ticker
            FROM price_data
            WHERE ticker IN ({placeholders})
            GROUP BY ticker
            HAVING COUNT(DISTINCT last_updated) > 1
            ORDER BY ticker
        """,
            tickers,
        ).fetchall()
        return [str(r[0]) for r in rows]

    def get_missing_date_ranges(
        self, ticker: str, start_date: str | datetime, end_date: str | datetime
    ) -> list[tuple[datetime, datetime]]:
        """Determine what date ranges are missing from cache for a ticker.

        메타데이터의 최초·최종일만 보고 앞·뒤 구간을 판정한다 — 캐시 범위 안쪽의 빈 날짜는 보지
        않는다.

        Args:
            ticker: Ticker symbol
            start_date: Desired start date
            end_date: Desired end date

        Returns:
            List of (start, end) tuples for missing ranges. 메타데이터가 없으면 요청 구간 전체
            하나, 다 있으면 빈 리스트.
        """
        start = pd.to_datetime(start_date)
        end = pd.to_datetime(end_date)

        # Check metadata
        meta = self.conn.execute(
            """
            SELECT earliest_date, latest_date
            FROM cache_metadata
            WHERE ticker = ?
        """,
            [ticker],
        ).df()

        if meta.empty:
            return [(start, end)]

        cached_start = pd.to_datetime(meta["earliest_date"].iloc[0])
        cached_end = pd.to_datetime(meta["latest_date"].iloc[0])

        missing_ranges: list[tuple[datetime, datetime]] = []

        # Need data before cached range
        if start < cached_start:
            missing_ranges.append((start, cached_start - timedelta(days=1)))

        # Need data after cached range
        if end > cached_end:
            missing_ranges.append((cached_end + timedelta(days=1), end))

        return missing_ranges

    def get_incremental_data(
        self,
        tickers: str | list[str],
        start_date: str | datetime,
        end_date: str | datetime,
    ) -> pd.DataFrame:
        """Smart data fetching with incremental updates.

        Only downloads data that's not already cached.

        퀀트 조언:
        - 이 메서드가 yfinance API 호출을 최소화하는 핵심
        - rate limit 문제 방지 및 응답 속도 개선

        빠진 구간이 있는 티커(또는 수집 시점이 섞인 티커, `find_spliced_tickers`)는 요청
        구간과 기존 캐시 구간을 합친 전체를 다시 받아 그 티커의 행을 통째로 교체한다 — 수정주가의
        조정 기준을 한 시계열 안에서 하나로 유지한다 (A 1-16).

        Args:
            tickers: List of ticker symbols (단일 티커 문자열도 받는다).
            start_date: Desired start date
            end_date: Desired end date

        Returns:
            Complete DataFrame with all requested data (종가, date × ticker). 요청한 티커가 모두
            열로 들어 있다.

        Raises:
            RuntimeError: 다운로드가 (재시도 뒤에도) 실패했을 때. 예전에는 캐시에 있던 일부
                데이터를 조용히 돌려줬다 (A 1-17).
            MissingPriceDataError: 요청한 티커 중 요청 구간에 가격이 하나도 없는 티커가 있을 때.
        """
        if isinstance(tickers, str):
            tickers = [tickers]

        start = pd.to_datetime(start_date)
        end = pd.to_datetime(end_date)

        # Determine what's missing for each ticker
        tickers_to_fetch = [t for t in tickers if self.get_missing_date_ranges(t, start, end)]

        spliced = [t for t in self.find_spliced_tickers(tickers) if t not in tickers_to_fetch]
        if spliced:
            logger.warning(
                "수집 시점이 다른 수정주가가 섞인 캐시 — 전체 구간을 다시 받는다 (A 1-16): %s",
                spliced,
            )
            tickers_to_fetch += spliced

        if not tickers_to_fetch:
            logger.info("Using cached data for %s", ", ".join(tickers))
            return self._require_all_tickers(self.get_data(tickers, start, end), tickers)

        # 기존 캐시 구간까지 합쳐 받는다 — 티커 단위로 통째로 교체하므로 캐시가 줄지 않게 한다
        fetch_start, fetch_end = start, end
        for ticker in tickers_to_fetch:
            bounds = self._cached_bounds(ticker)
            if bounds is not None:
                fetch_start = min(fetch_start, bounds[0])
                fetch_end = max(fetch_end, bounds[1])

        logger.info(
            "Fetching data for: %s (%s ~ %s)",
            ", ".join(tickers_to_fetch),
            f"{fetch_start:%Y-%m-%d}",
            f"{fetch_end:%Y-%m-%d}",
        )
        try:
            new_data = self._download_with_retry(
                tickers_to_fetch,
                start=fetch_start,
                end=fetch_end + timedelta(days=1),
            )
        except Exception as e:
            raise RuntimeError(
                f"yfinance 다운로드 실패 — 티커 {tickers_to_fetch}, "
                f"{fetch_start:%Y-%m-%d} ~ {fetch_end:%Y-%m-%d}"
            ) from e

        if "Close" in new_data.columns:
            new_data = new_data["Close"]

        if isinstance(new_data, pd.Series):
            new_data = new_data.to_frame(name=tickers_to_fetch[0])

        # Save new data to cache (실패하면 예외가 그대로 올라간다)
        self.save_data(new_data, tickers_to_fetch)

        # 받으려던 티커가 값 없이 왔으면 캐시가 요청 구간보다 짧다 — 받은 티커는 저장한 뒤 알린다.
        # 합친 구간을 받으므로, 이미 캐시가 있는 티커가 빈 열로 오는 것도 정상이 아니다.
        received = {str(c) for c in new_data.columns if new_data[c].notna().any()}
        failed = sorted(set(tickers_to_fetch) - received)
        if failed:
            raise MissingPriceDataError(
                f"다운로드에서 값을 못 받은 티커: {failed} "
                f"({fetch_start:%Y-%m-%d} ~ {fetch_end:%Y-%m-%d})"
            )

        # Retrieve complete dataset from cache
        return self._require_all_tickers(self.get_data(tickers, start, end), tickers)

    @staticmethod
    def _require_all_tickers(data: pd.DataFrame, tickers: list[str]) -> pd.DataFrame:
        """요청한 티커가 모두 값 있는 열로 들어 있는지 확인한다 (A 1-17, CLAUDE.md §1).

        Args:
            data: `get_data` 결과(date × ticker).
            tickers: 요청한 티커 목록.

        Returns:
            `data` 그대로.

        Raises:
            MissingPriceDataError: 열이 없거나 값이 전부 NaN 인 티커가 있을 때.
        """
        present = {str(c) for c in data.columns if data[c].notna().any()}
        missing = sorted(set(tickers) - present)
        if missing:
            raise MissingPriceDataError(
                f"요청 티커 중 가격 데이터 없음: {missing} (받은 티커 {sorted(present)})"
            )
        return data

    def get_cache_stats(self) -> pd.DataFrame:
        """Get statistics about cached data.

        Returns:
            DataFrame with cache statistics per ticker (`ticker`·`earliest_date`·`latest_date`·
            `record_count`·`last_updated`). 오류가 나면 빈 DataFrame.
        """
        try:
            return self.conn.execute("""
                SELECT
                    ticker,
                    earliest_date,
                    latest_date,
                    record_count,
                    last_updated
                FROM cache_metadata
                ORDER BY ticker
            """).df()

        except Exception as e:
            logger.error("Error getting cache stats: %s", e)
            return pd.DataFrame()

    def clear_cache(
        self, older_than_days: int | None = None, tickers: list[str] | None = None
    ) -> None:
        """Clear cached data.

        `tickers` 가 있으면 그 티커만, 아니면 `older_than_days` 가 있으면 그보다 오래 갱신되지
        않은 행만, 둘 다 없으면 세 테이블 전부를 지운다. 오류는 로그만 남긴다.

        Args:
            older_than_days: Only clear data older than this (optional). `last_updated` 기준.
            tickers: Only clear specific tickers (optional). `older_than_days` 보다 우선한다.
        """
        try:
            if tickers:
                placeholders = ", ".join(["?" for _ in tickers])
                self.conn.execute(
                    f"DELETE FROM price_data WHERE ticker IN ({placeholders})", tickers
                )
                self.conn.execute(
                    f"DELETE FROM cache_metadata WHERE ticker IN ({placeholders})", tickers
                )
                logger.info("Cleared cache for: %s", ", ".join(tickers))
            elif older_than_days:
                cutoff = datetime.now() - timedelta(days=older_than_days)
                self.conn.execute("DELETE FROM price_data WHERE last_updated < ?", [cutoff])
                self.conn.execute("DELETE FROM cache_metadata WHERE last_updated < ?", [cutoff])
                logger.info("Cleared cache older than %d days", older_than_days)
            else:
                self.conn.execute("DELETE FROM price_data")
                self.conn.execute("DELETE FROM cache_metadata")
                self.conn.execute("DELETE FROM momentum_cache")
                logger.info("Cleared all cache data")

            self.conn.commit()

        except Exception as e:
            logger.error("Error clearing cache: %s", e)

    def validate_data(self, ticker: str) -> dict[str, Any]:
        """Validate cached data for a ticker.

        4일을 넘는 날짜 간격은 경고(issues 에만 기록), 데이터 없음·중복 날짜·조회 오류는
        `valid=False` 로 판정한다.

        Args:
            ticker: Ticker symbol to validate

        Returns:
            Dictionary with validation results: `ticker`(str)·`valid`(bool)·`issues`(list[str]).
        """
        result: dict[str, Any] = {"ticker": ticker, "valid": True, "issues": []}

        try:
            # Check for gaps in data
            data = self.conn.execute(
                """
                SELECT date FROM price_data
                WHERE ticker = ?
                ORDER BY date
            """,
                [ticker],
            ).df()

            if data.empty:
                result["valid"] = False
                result["issues"].append("No data found")
                return result

            # Check for date gaps (excluding weekends)
            dates = pd.to_datetime(data["date"])
            date_diff = dates.diff().dropna()

            # Flag gaps larger than 4 days (accounting for holidays)
            large_gaps = date_diff[date_diff > timedelta(days=4)]
            if not large_gaps.empty:
                result["issues"].append(f"Found {len(large_gaps)} potential data gaps")

            # Check for duplicate dates
            duplicates = data[data["date"].duplicated()]
            if not duplicates.empty:
                result["valid"] = False
                result["issues"].append(f"Found {len(duplicates)} duplicate dates")

        except Exception as e:
            result["valid"] = False
            result["issues"].append(f"Validation error: {e}")

        return result

    def optimize(self) -> None:
        """Optimize database for better performance.

        `VACUUM` 과 `ANALYZE` 를 실행한다. 오류는 로그만 남긴다.
        """
        try:
            self.conn.execute("VACUUM")
            self.conn.execute("ANALYZE")
            logger.info("Cache database optimized")
        except Exception as e:
            logger.error("Error optimizing database: %s", e)

    def close(self) -> None:
        """Close database connection."""
        self.conn.close()

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=2, min=2, max=30),
        reraise=True,
    )
    def _download_with_retry(
        self,
        tickers: list[str],
        start: datetime,
        end: datetime,
    ) -> pd.DataFrame:
        """Download data from yfinance with exponential backoff retry.

        최대 3회 시도하고(대기 2~30초 지수 증가), 마지막 실패의 예외를 그대로 다시 던진다
        (`reraise=True`). 요청마다 타임아웃 `YF_TIMEOUT_SECONDS` 를 명시한다 (A 3-4).
        yfinance 는 티커별 실패를 예외 없이 NaN 열로 주므로, 빠진 티커는 호출자
        (`get_incremental_data`)가 검사한다.

        Args:
            tickers: 내려받을 티커 목록.
            start: 시작일(포함).
            end: 종료일(yfinance 규약상 제외).

        Returns:
            수정 종가(`auto_adjust=True`) 표, date × ticker. 티커가 하나면 그 이름의 단일 열.
        """
        data = yf.download(
            tickers,
            start=start,
            end=end,
            auto_adjust=True,
            progress=False,
            timeout=YF_TIMEOUT_SECONDS,
        )
        if "Close" in data.columns:
            data = data["Close"]
        if isinstance(data, pd.Series):
            data = data.to_frame(name=tickers[0])
        return data


# Global cache instance (thread-safe)
_cache: DataCache | None = None
_cache_lock = threading.Lock()


def get_cache() -> DataCache:
    """Get or create the global cache instance (thread-safe).

    이중 확인 잠금으로 처음 호출 때 한 번만 `DataCache()` 를 만든다.

    Returns:
        프로세스 전역에서 공유하는 `DataCache`.
    """
    global _cache
    if _cache is None:
        with _cache_lock:
            if _cache is None:
                _cache = DataCache()
    return _cache


def clear_global_cache() -> None:
    """Clear and reset the global cache instance.

    전역 인스턴스가 있으면 연결을 닫고 `None` 으로 되돌린다. 캐시 데이터 자체는 지우지 않는다.
    """
    global _cache
    with _cache_lock:
        if _cache is not None:
            _cache.close()
            _cache = None
