from __future__ import annotations

import logging
import zipfile
from pathlib import Path

import pandas as pd
import pytest

import opt_portfolio.taa.data as data_mod
from opt_portfolio.taa.data import load_prices

HEADER = "ticker,date,open,high,low,close,volume,closeadj,closeunadj,lastupdated"


def _make_zip(tmp_path: Path, rows: list[str], encoding: str = "utf-8") -> Path:
    csv = tmp_path / "funds.csv"
    csv.write_text("\n".join([HEADER, *rows]) + "\n", encoding=encoding)
    zp = tmp_path / "funds.csv.zip"
    with zipfile.ZipFile(zp, "w") as zf:
        zf.write(csv, arcname="funds.csv")
    return zp


class TestLoadPrices:
    def test_uses_closeadj_not_close(self, tmp_path: Path) -> None:
        """배당조정가를 써야 한다 — close 를 쓰면 채권 ETF 수익이 뒤집힌다."""
        zp = _make_zip(
            tmp_path,
            [
                "TLT,2010-01-04,0,0,0,89.81,100,55.163,89.81,2026-08-14",
                "TLT,2026-08-14,0,0,0,82.04,100,82.04,82.04,2026-08-14",
            ],
        )
        px = load_prices(["TLT"], zip_path=zp)

        assert px.loc[pd.Timestamp("2010-01-04"), "TLT"] == pytest.approx(55.163)
        assert px.loc[pd.Timestamp("2026-08-14"), "TLT"] == pytest.approx(82.04)

    def test_filters_to_requested_tickers(self, tmp_path: Path) -> None:
        zp = _make_zip(
            tmp_path,
            [
                "TLT,2010-01-04,0,0,0,1,100,55.163,1,2026-08-14",
                "SPY,2010-01-04,0,0,0,1,100,90.0,1,2026-08-14",
                "QQQ,2010-01-04,0,0,0,1,100,40.0,1,2026-08-14",
            ],
        )
        px = load_prices(["TLT", "SPY"], zip_path=zp)

        assert sorted(px.columns) == ["SPY", "TLT"]

    def test_missing_ticker_fails_loudly(self, tmp_path: Path) -> None:
        """조용히 빈 컬럼을 만들지 않는다 — 이 저장소의 지배적 실패 유형이다."""
        zp = _make_zip(tmp_path, ["SPY,2010-01-04,0,0,0,1,100,90.0,1,2026-08-14"])

        with pytest.raises(ValueError, match="NOPE"):
            load_prices(["SPY", "NOPE"], zip_path=zp)

    def test_index_is_sorted_datetime(self, tmp_path: Path) -> None:
        zp = _make_zip(
            tmp_path,
            [
                "SPY,2010-01-05,0,0,0,1,100,91.0,1,2026-08-14",
                "SPY,2010-01-04,0,0,0,1,100,90.0,1,2026-08-14",
            ],
        )
        px = load_prices(["SPY"], zip_path=zp)

        assert isinstance(px.index, pd.DatetimeIndex)
        assert px.index.is_monotonic_increasing

    def test_reads_across_chunk_boundaries(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """IO-1: 청크 읽기가 청크 경계에서 행을 잃지 않는다 (청크 2행으로 강제)."""
        monkeypatch.setattr(data_mod, "_CHUNK_ROWS", 2)
        zp = _make_zip(
            tmp_path,
            [
                "SPY,2010-01-04,0,0,0,1,100,90.0,1,2026-08-14",
                "QQQ,2010-01-04,0,0,0,1,100,40.0,1,2026-08-14",
                "SPY,2010-01-05,0,0,0,1,100,91.0,1,2026-08-14",
                "SPY,2010-01-06,0,0,0,1,100,92.0,1,2026-08-14",
                "QQQ,2010-01-05,0,0,0,1,100,41.0,1,2026-08-14",
            ],
        )
        px = load_prices(["SPY", "QQQ"], zip_path=zp)

        assert px["SPY"].tolist() == [90.0, 91.0, 92.0]
        assert px["QQQ"].dropna().tolist() == [40.0, 41.0]

    def test_csv_with_bom_is_read(self, tmp_path: Path) -> None:
        """TD-5 회귀: BOM 이 붙은 CSV 에서 `KeyError: 'ticker'` 로 죽지 않는다."""
        zp = _make_zip(
            tmp_path, ["SPY,2010-01-04,0,0,0,1,100,90.0,1,2026-08-14"], encoding="utf-8-sig"
        )
        px = load_prices(["SPY"], zip_path=zp)

        assert px.loc[pd.Timestamp("2010-01-04"), "SPY"] == pytest.approx(90.0)

    def test_empty_closeadj_rows_are_counted(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """TD-2 회귀: 빈 `closeadj` 행은 건너뛰되 그 수를 경고로 남긴다."""
        caplog.set_level(logging.WARNING, logger="opt_portfolio.taa.data")
        zp = _make_zip(
            tmp_path,
            [
                "SPY,2010-01-04,0,0,0,1,100,90.0,1,2026-08-14",
                "SPY,2010-01-05,0,0,0,1,100,,1,2026-08-14",
            ],
        )
        px = load_prices(["SPY"], zip_path=zp)

        assert len(px) == 1
        assert "빈 closeadj 행 1개" in caplog.text

    def test_ticker_with_only_empty_prices_fails_loudly(self, tmp_path: Path) -> None:
        zp = _make_zip(
            tmp_path,
            [
                "SPY,2010-01-04,0,0,0,1,100,90.0,1,2026-08-14",
                "TLT,2010-01-04,0,0,0,1,100,,1,2026-08-14",
            ],
        )

        with pytest.raises(ValueError, match="TLT"):
            load_prices(["SPY", "TLT"], zip_path=zp)

    def test_duplicate_ticker_date_fails_with_location(self, tmp_path: Path) -> None:
        """TD-3 회귀: (ticker, date) 중복은 어느 행인지 알려 주며 거부한다."""
        zp = _make_zip(
            tmp_path,
            [
                "SPY,2010-01-04,0,0,0,1,100,90.0,1,2026-08-14",
                "SPY,2010-01-04,0,0,0,1,100,90.5,1,2026-08-15",
            ],
        )

        with pytest.raises(ValueError, match="중복.*2010-01-04"):
            load_prices(["SPY"], zip_path=zp)

    @pytest.mark.parametrize("bad", ["0", "-1.5"])
    def test_non_positive_price_is_rejected(self, tmp_path: Path, bad: str) -> None:
        """TD-4 회귀: 0·음수 가격은 하류 수익률을 `inf` 로 만든다 — 적재에서 거부한다."""
        zp = _make_zip(tmp_path, [f"SPY,2010-01-04,0,0,0,1,100,{bad},1,2026-08-14"])

        with pytest.raises(ValueError, match="0·음수·무한대"):
            load_prices(["SPY"], zip_path=zp)

    def test_infinite_price_is_rejected(self, tmp_path: Path) -> None:
        zp = _make_zip(tmp_path, ["SPY,2010-01-04,0,0,0,1,100,inf,1,2026-08-14"])

        with pytest.raises(ValueError, match="무한대"):
            load_prices(["SPY"], zip_path=zp)
