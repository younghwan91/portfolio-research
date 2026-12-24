"""
레거시 `DataCache` 회귀 테스트 — 네트워크 없이 임시 DuckDB 와 가짜 다운로드로 돈다.

- A 1-16: 수정주가를 다시 받으면 티커의 행을 통째로 교체한다(조정 기준이 섞이지 않는다).
- A 1-17: 저장·다운로드 실패와 빠진 티커를 삼키지 않고 예외로 알린다.
- A 3-4: yfinance 요청에 타임아웃을 명시한다.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd
import pytest

from opt_portfolio.core import cache as cache_module
from opt_portfolio.core.cache import DataCache, MissingPriceDataError

ORIGIN = pd.Timestamp("2020-01-01")


def _base_price(index: pd.DatetimeIndex) -> np.ndarray:
    """날짜마다 정해진 기준 가격(조정 계수 1.0)."""
    return 100.0 + (index - ORIGIN).days.to_numpy() * 0.1


class FakeDownloader:
    """`DataCache._download_with_retry` 대역 — 호출을 기록하고 정해진 기준의 가격을 준다.

    Attributes:
        basis: 조정 계수. 수집 시점마다 바뀌는 수정주가 기준을 흉내 낸다.
        nan_tickers: 값이 전부 NaN 인 열로 돌려줄 티커(yfinance 의 티커별 실패).
        fail: 참이면 예외를 던진다(네트워크 실패).
        calls: (티커 목록, 시작, 끝) 호출 기록.
    """

    def __init__(self) -> None:
        self.basis = 1.0
        self.nan_tickers: set[str] = set()
        self.fail = False
        self.calls: list[tuple[list[str], pd.Timestamp, pd.Timestamp]] = []

    def __call__(self, tickers: list[str], start: datetime, end: datetime) -> pd.DataFrame:
        self.calls.append((list(tickers), pd.Timestamp(start), pd.Timestamp(end)))
        if self.fail:
            raise ConnectionError("network down")
        # yfinance 규약: end 는 제외
        index = pd.bdate_range(pd.Timestamp(start), pd.Timestamp(end) - pd.Timedelta(days=1))
        data = {
            t: np.full(len(index), np.nan) if t in self.nan_tickers else _base_price(index)
            for t in tickers
        }
        frame = pd.DataFrame(data, index=index) * self.basis
        frame.index.name = "Date"
        return frame


@pytest.fixture
def cache(tmp_path: Any) -> Iterator[DataCache]:
    c = DataCache(str(tmp_path / "cache.duckdb"))
    yield c
    c.close()


@pytest.fixture
def downloader(cache: DataCache, monkeypatch: pytest.MonkeyPatch) -> FakeDownloader:
    fake = FakeDownloader()
    monkeypatch.setattr(cache, "_download_with_retry", fake)
    return fake


class TestWholeTickerReplacement:
    """A 1-16: 겹치는 날짜만 덮어쓰면 옛 조정 기준의 행이 남아 경계에 가짜 수익률이 생긴다."""

    def test_refetch_replaces_old_basis_rows(
        self, cache: DataCache, downloader: FakeDownloader
    ) -> None:
        cache.get_incremental_data(["SPY"], "2020-01-01", "2020-12-31")

        downloader.basis = 0.9  # 그 사이 배당이 나와 수정주가 기준이 바뀌었다
        cache.get_incremental_data(["SPY"], "2020-06-01", "2021-06-30")

        # 기존 캐시 구간(2020-01-01~)까지 합쳐 다시 받았다
        _, start, end = downloader.calls[-1]
        assert start == pd.Timestamp("2020-01-01")
        assert end == pd.Timestamp("2021-07-01")

        stored = cache.get_data(["SPY"], "2019-01-01", "2022-01-01")["SPY"]
        expected = 0.9 * _base_price(pd.DatetimeIndex(stored.index))
        # 예전 코드는 2020-01~05 가 기준 1.0 으로 남았다
        np.testing.assert_allclose(stored.to_numpy(), expected)

    def test_single_save_has_one_fetch_timestamp(
        self, cache: DataCache, downloader: FakeDownloader
    ) -> None:
        cache.get_incremental_data(["SPY", "TLT"], "2020-01-01", "2020-12-31")
        assert cache.find_spliced_tickers(["SPY", "TLT"]) == []

    def test_spliced_cache_is_detected_and_refetched(
        self, cache: DataCache, downloader: FakeDownloader
    ) -> None:
        # 수정 전 버전이 남긴 캐시: 두 번의 수집이 겹치는 날짜만 덮어썼다
        rows = [
            ("SPY", "2020-01-02", 100.0, "2025-01-01 00:00:00"),
            ("SPY", "2020-01-03", 101.0, "2025-01-01 00:00:00"),
            ("SPY", "2020-01-06", 95.0, "2026-06-01 00:00:00"),
        ]
        for row in rows:
            cache.conn.execute(
                "INSERT INTO price_data (ticker, date, close, last_updated) VALUES (?, ?, ?, ?)",
                list(row),
            )
        cache.conn.execute(
            "INSERT INTO cache_metadata (ticker, earliest_date, latest_date, record_count) "
            "VALUES ('SPY', '2020-01-02', '2020-01-06', 3)"
        )
        assert cache.find_spliced_tickers(["SPY"]) == ["SPY"]

        out = cache.get_incremental_data(["SPY"], "2020-01-02", "2020-01-06")

        # 메타데이터상 빠진 구간이 없어도 섞인 티커는 다시 받는다
        assert len(downloader.calls) == 1
        assert cache.find_spliced_tickers(["SPY"]) == []
        expected = _base_price(pd.DatetimeIndex(out.index))
        np.testing.assert_allclose(out["SPY"].to_numpy(), expected)


class TestFailuresAreLoud:
    """A 1-17: 실패를 삼키고 일부 티커가 빠진 패널을 돌려주지 않는다."""

    def test_download_failure_raises_instead_of_returning_stale_cache(
        self, cache: DataCache, downloader: FakeDownloader
    ) -> None:
        cache.get_incremental_data(["SPY"], "2020-01-01", "2020-06-30")
        downloader.fail = True
        # 예전에는 2020-06-30 까지만 있는 캐시를 조용히 돌려줬다
        with pytest.raises(RuntimeError, match="다운로드 실패"):
            cache.get_incremental_data(["SPY"], "2020-01-01", "2020-12-31")

    def test_ticker_missing_from_download_raises(
        self, cache: DataCache, downloader: FakeDownloader
    ) -> None:
        downloader.nan_tickers = {"EFA"}
        # 예전에는 EFA 열이 빠진 표를 성공처럼 돌려줬다
        with pytest.raises(MissingPriceDataError, match="EFA"):
            cache.get_incremental_data(["SPY", "EFA"], "2020-01-01", "2020-06-30")
        # 받은 티커는 저장됐다
        assert not cache.get_data(["SPY"], "2020-01-01", "2020-06-30").empty

    def test_nan_download_keeps_existing_cache(
        self, cache: DataCache, downloader: FakeDownloader
    ) -> None:
        cache.get_incremental_data(["SPY"], "2020-01-01", "2020-06-30")
        downloader.nan_tickers = {"SPY"}
        with pytest.raises(MissingPriceDataError):
            cache.get_incremental_data(["SPY"], "2020-01-01", "2020-12-31")
        # 실패한 재수집이 기존 행을 지우지 않았다
        kept = cache.get_data(["SPY"], "2020-01-01", "2020-06-30")
        assert kept["SPY"].notna().all()
        assert len(kept) > 100

    def test_save_failure_rolls_back_and_raises(self, cache: DataCache) -> None:
        index = pd.bdate_range("2020-01-01", "2020-03-31")
        cache.save_data(pd.DataFrame({"SPY": _base_price(index)}, index=index), ["SPY"])
        before = cache.get_data(["SPY"], "2020-01-01", "2020-03-31")

        real_conn = cache.conn

        class FailingInsertConn:
            """DELETE 는 통과시키고 INSERT 에서 실패하는 연결 대역."""

            def execute(self, sql: str, *args: Any) -> Any:
                if "INSERT OR REPLACE INTO price_data" in sql:
                    raise RuntimeError("disk full")
                return real_conn.execute(sql, *args)

        cache.conn = FailingInsertConn()  # type: ignore[assignment]
        try:
            # 예전에는 오류를 로그만 남기고 삼켰다
            with pytest.raises(RuntimeError, match="disk full"):
                cache.save_data(pd.DataFrame({"SPY": _base_price(index) * 2}, index=index), ["SPY"])
        finally:
            cache.conn = real_conn

        # DELETE 가 되돌려졌다
        after = cache.get_data(["SPY"], "2020-01-01", "2020-03-31")
        pd.testing.assert_frame_equal(after, before)


class TestTimeout:
    """A 3-4: yfinance 요청에 타임아웃을 명시한다."""

    def test_download_passes_timeout(
        self, cache: DataCache, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict[str, Any] = {}

        def fake_download(tickers: list[str], **kwargs: Any) -> pd.DataFrame:
            seen.update(kwargs)
            index = pd.bdate_range("2020-01-01", "2020-01-10")
            return pd.DataFrame({"Close": _base_price(index)}, index=index)

        monkeypatch.setattr(cache_module.yf, "download", fake_download)
        out = cache._download_with_retry(
            ["SPY"], start=datetime(2020, 1, 1), end=datetime(2020, 1, 11)
        )
        assert seen["timeout"] == cache_module.YF_TIMEOUT_SECONDS
        assert list(out.columns) == ["SPY"]
