"""실패가 성공처럼 끝나지 않는다 (CLAUDE.md §1, 2026-12-24 리뷰)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import requests
from tenacity import wait_none

from opt_portfolio.factor import cli
from opt_portfolio.factor.data import sec
from opt_portfolio.factor.data.provider import TransientAPIError
from opt_portfolio.factor.data.store import PITStore
from opt_portfolio.factor.dsl.context import PanelContext
from opt_portfolio.factor.io_schema import read_current_weights
from opt_portfolio.factor.pipeline import BENCHMARK_MAX_LAG_DAYS, FactorPipeline, StrategyConfig

REPO = Path(__file__).resolve().parents[2]


def _prices_csv(path: Path) -> Path:
    path.write_text(
        "ticker,date,open,high,low,close,volume,closeadj,closeunadj,lastupdated\n"
        "AAPL,2024-01-02,1,1,1,1,100,1,1,2024-01-03\n",
        encoding="utf-8",
    )
    return path


def _ingest_csv(tmp_path: Path, *extra: str) -> int:
    csv = _prices_csv(tmp_path / "sep.csv")
    store = str(tmp_path / "s.duckdb")
    return cli.main(
        ["ingest", "--store", store, "--provider", "csv", "--csv", str(csv), "--kind", "prices"]
        + list(extra)
    )


class TestIngestReportsMissingTickers:
    def test_missing_names_are_listed(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _ingest_csv(tmp_path, "--tickers", "AAPL,MSFT,GOOGL") == 0
        out = capsys.readouterr().out
        assert "3종목 중 2종목" in out
        assert "GOOGL, MSFT" in out

    def test_nothing_matched_is_an_error(self, tmp_path: Path) -> None:
        with pytest.raises(SystemExit, match="하나도 없습니다"):
            _ingest_csv(tmp_path, "--tickers", "MSFT")

    def test_blank_ticker_list_does_not_mean_everything(self, tmp_path: Path) -> None:
        with pytest.raises(SystemExit, match="--tickers"):
            _ingest_csv(tmp_path, "--tickers", ",")
        assert not (tmp_path / "s.duckdb").exists()


class TestSecInterruptedIngest:
    class _Provider:
        fundamentals_start = "2011-06-30"

        def __init__(self, fsds_dir: Path) -> None:
            pass

        def tickers(self, tickers: list[str] | None = None) -> pd.DataFrame:
            return pd.DataFrame({"ticker": ["AAA"], "name": ["A"]})

        def fundamentals(self, since: str | None, tickers: list[str] | None):  # type: ignore[no-untyped-def]
            day = pd.Timestamp("2023-03-31")
            yield pd.DataFrame(
                {"ticker": ["AAA"], "calendardate": [day], "datekey": [day], "revenue": [1.0]}
            )
            raise TransientAPIError("HTTP 429")

    def test_partial_store_is_flagged_and_resumable(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sec, "SecProvider", self._Provider)
        store = str(tmp_path / "sec.duckdb")
        argv = ["ingest", "--store", store, "--provider", "sec", "--fsds-dir", str(tmp_path)]
        for _ in range(2):  # 두 번째는 옛 구현에서 "다른 출처" 로 거부됐다
            with pytest.raises(TransientAPIError):
                cli.main(argv)
            with PITStore(store, read_only=True) as s:
                assert s.store_meta()["survivorship_biased"] == "true"
                assert s.data_warnings()

    def test_rate_limit_is_retried(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sec._get_checked.retry, "wait", wait_none())  # type: ignore[attr-defined]
        codes = [429, 503, 200]

        def get(url: str, headers: dict[str, str]) -> requests.Response:
            resp = requests.Response()
            resp.status_code = codes.pop(0)
            return resp

        assert sec._get_checked(get, "https://x", {}).status_code == 200
        assert codes == []

    def test_block_page_is_not_cached(self, tmp_path: Path) -> None:
        def get(url: str, headers: dict[str, str]) -> requests.Response:
            resp = requests.Response()
            resp.status_code = 200
            resp._content = b"<html>blocked</html>"
            return resp

        with pytest.raises(ValueError, match="JSON"):
            sec.SecProvider(tmp_path, get=get).company_tickers()
        assert not (tmp_path / "company_tickers.json").exists()


class TestStaleBenchmark:
    @staticmethod
    def _pipeline(missing_tail: int) -> FactorPipeline:
        days = pd.bdate_range("2020-01-01", periods=300)
        close = pd.DataFrame({"AAA": 10.0, "SPY": np.linspace(100, 200, 300)}, index=days)
        if missing_tail:
            close.iloc[-missing_tail:, 1] = np.nan
        return FactorPipeline(PanelContext(daily={"close": close}))

    def test_long_gap_stops(self) -> None:
        config = StrategyConfig(factors=("MOM_12_1",), timing_ma_days=200)
        with pytest.raises(ValueError, match="벤치마크 'SPY'"):
            self._pipeline(BENCHMARK_MAX_LAG_DAYS + 1).exposure(config)

    def test_short_gap_only_warns(self, caplog: pytest.LogCaptureFixture) -> None:
        config = StrategyConfig(factors=("MOM_12_1",), timing_ma_days=200)
        exposure = self._pipeline(BENCHMARK_MAX_LAG_DAYS).exposure(config)
        assert exposure is not None
        assert exposure.iloc[-1] == 1.0
        assert "일찍 끝난다" in caplog.text


class TestCurrentHoldingsInput:
    def _write(self, tmp_path: Path, text: str) -> Path:
        path = tmp_path / "cur.csv"
        path.write_text("ticker,weight\n" + text, encoding="utf-8")
        return path

    def test_case_and_na_ticker(self, tmp_path: Path) -> None:
        got = read_current_weights(self._write(tmp_path, " aapl ,0.6\nNA,0.4\n"))
        assert got.to_dict() == {"AAPL": 0.6, "NA": 0.4}

    @pytest.mark.parametrize(
        ("text", "match"), [("a,0.5\nA,0.5\n", "두 번"), ("A,\n", "빈"), ("A,x\n", "숫자")]
    )
    def test_bad_rows_are_rejected(self, tmp_path: Path, text: str, match: str) -> None:
        with pytest.raises(ValueError, match=match):
            read_current_weights(self._write(tmp_path, text))


class TestArgumentsCheckedFirst:
    """실패할 인자는 스토어를 열거나 계산하기 전에 알린다 — 여기 스토어는 전부 없는 파일이다."""

    BASE = ("--store", "none.duckdb", "--config", "none.json")

    def test_missing_out_dir(self, tmp_path: Path) -> None:
        out = str(tmp_path / "nodir" / "o.json")
        with pytest.raises(SystemExit, match="--out 디렉터리"):
            cli.main(["optimize", *self.BASE, "--space", "s.json", "--out", out])

    def test_bad_date(self, capsys: pytest.CaptureFixture[str]) -> None:
        with pytest.raises(SystemExit):
            cli.main(["backtest", *self.BASE, "--start", "2020-13-01"])
        assert "날짜가 아닙니다" in capsys.readouterr().err

    def test_missing_config(self) -> None:
        with pytest.raises(SystemExit, match="설정 파일을 읽을 수 없습니다"):
            cli.main(["backtest", *self.BASE])

    def test_missing_csv_leaves_no_store(self, tmp_path: Path) -> None:
        store = tmp_path / "new.duckdb"
        argv = ["ingest", "--store", str(store), "--provider", "csv", "--kind", "prices"]
        with pytest.raises(SystemExit, match="--csv 파일이 없습니다"):
            cli.main([*argv, "--csv", str(tmp_path / "x.csv")])
        assert not store.exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX 셸 스크립트")
@pytest.mark.parametrize(
    ("jobs", "optimize_status", "code", "text"),
    [("roll5", 137, 1, "실패: roll5"), ("typo", 0, 1, "모르는 작업"), ("roll5", 0, 0, "전체 완료")],
)
def test_batch_script_exit_code(
    tmp_path: Path, jobs: str, optimize_status: int, code: int, text: str
) -> None:
    """옛 스크립트는 작업이 죽거나 이름이 틀려도 '전체 완료' 와 0 으로 끝났다."""
    stub = tmp_path / "uv"
    stub.write_text(
        f'#!/bin/sh\ncase "$*" in *ensure_benchmark*) exit 0;; esac\nexit {optimize_status}\n',
        encoding="utf-8",
    )
    stub.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "JOBS": jobs,
        "RESULTS": str(tmp_path / "r"),
        "LOGS": str(tmp_path / "l"),
        "STORE": "unused",
    }
    done = subprocess.run(
        ["sh", str(REPO / "scripts" / "run_backtests.sh")],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert (done.returncode, text in done.stdout) == (code, True), done.stdout + done.stderr
