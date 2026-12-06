"""
Smart Data Caching System using DuckDB

This module provides efficient storage and retrieval of historical price data
with automatic incremental updates to minimize redundant API calls.

퀀트 관점:
- DuckDB는 OLAP 쿼리에 최적화된 열 기반 DB (시계열 데이터에 적합)
- 증분 업데이트로 yfinance API 호출 최소화 (rate limit 회피)
- 자동 데이터 검증으로 데이터 무결성 보장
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

        넓은 표를 (date, ticker, close) 긴 형식으로 바꿔 NaN 을 버리고 `INSERT OR REPLACE` 한 뒤
        티커별 메타데이터(최초·최종일, 행 수)를 갱신한다. 오류는 로그만 남기고 삼킨다.

        Args:
            df: DataFrame with dates as index and tickers as columns
            tickers: List of ticker symbols (used for validation). 현재 본문에서는 쓰지 않는다.
        """
        if df.empty:
            return

        try:
            # Convert to long format for database storage
            df_long = df.reset_index()
            df_long.columns = ["date"] + list(df.columns)
            df_long = df_long.melt(id_vars=["date"], var_name="ticker", value_name="close")

            # Remove any NaN values
            df_long = df_long.dropna(subset=["close"])

            # Convert date to proper format
            df_long["date"] = pd.to_datetime(df_long["date"]).dt.date

            # Insert or update data
            self.conn.execute("""
                INSERT OR REPLACE INTO price_data (ticker, date, close, last_updated)
                SELECT ticker, date, close, CURRENT_TIMESTAMP
                FROM df_long
            """)

            # Update metadata for each ticker
            for ticker in df_long["ticker"].unique():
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

            self.conn.commit()
            logger.info("Cached %d price records", len(df_long))

        except Exception as e:
            logger.error("Error saving to cache: %s", e)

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

        빠진 구간이 있는 티커는 요청 구간 전체를 다시 내려받는다(빠진 구간만이 아니다).

        Args:
            tickers: List of ticker symbols (단일 티커 문자열도 받는다).
            start_date: Desired start date
            end_date: Desired end date

        Returns:
            Complete DataFrame with all requested data (종가, date × ticker). 다운로드가 실패하면
            이미 캐시에 있던 데이터(없으면 빈 DataFrame).
        """
        if isinstance(tickers, str):
            tickers = [tickers]

        start = pd.to_datetime(start_date)
        end = pd.to_datetime(end_date)

        # Check what data we already have
        cached_data = self.get_data(tickers, start, end)

        # Determine what's missing for each ticker
        tickers_to_fetch = []
        for ticker in tickers:
            missing_ranges = self.get_missing_date_ranges(ticker, start, end)
            if missing_ranges:
                tickers_to_fetch.append(ticker)

        if not tickers_to_fetch:
            logger.info("Using cached data for %s", ", ".join(tickers))
            return cached_data

        # Fetch missing data
        logger.info("Fetching data for: %s", ", ".join(tickers_to_fetch))
        try:
            new_data = self._download_with_retry(
                tickers_to_fetch,
                start=start,
                end=end + timedelta(days=1),
            )

            if "Close" in new_data.columns:
                new_data = new_data["Close"]

            if isinstance(new_data, pd.Series):
                new_data = new_data.to_frame(name=tickers_to_fetch[0])

            # Save new data to cache
            self.save_data(new_data, tickers_to_fetch)

            # Retrieve complete dataset from cache
            return self.get_data(tickers, start, end)

        except Exception as e:
            logger.error("Error fetching data: %s", e)
            return cached_data if not cached_data.empty else pd.DataFrame()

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
        (`reraise=True`).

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
