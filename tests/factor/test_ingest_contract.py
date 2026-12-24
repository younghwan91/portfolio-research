"""적재 경로(G-ingest, 이슈 #94) 리뷰 발견의 회귀 테스트 — 네트워크 없이 돈다.

구독이 해지돼 API 경로는 휴면이다. 그래서 전부 `get_json` 주입·`requests.get` 바꿔치기·
임시 CSV 로 재현한다. 테스트마다 어느 발견(`docs/code_reviews/` §5 의 ID)을 고정하는지
docstring 에 적었다. 각 테스트는 수정 전 코드에서 실패한다.
"""

from __future__ import annotations

import inspect
import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import get_args

import pandas as pd
import pytest
import requests
from tenacity import wait_none

from opt_portfolio.factor.data import provider, sharadar
from opt_portfolio.factor.data.limits import NDL_TICKER_PARAM_MAX_CHARS, SHARADAR_PAGE_LIMIT
from opt_portfolio.factor.data.provider import (
    APIRequestError,
    DataProvider,
    PitViolationTally,
    TransientAPIError,
    TruncatedDataError,
    drop_pit_violations,
    normalize_columns,
)
from opt_portfolio.factor.data.schema import FIELDS, FieldSpec, SourceTable, _f, _index_fields
from opt_portfolio.factor.data.sharadar import (
    _DIRECT_CHUNK,
    SharadarProvider,
    _aggregate_insiders,
    _csv_fundamentals,
    _csv_institutions,
)

_EMPTY = {"count": 0, "data": []}
_SHARADAR_LOGGER = "opt_portfolio.factor.data.sharadar"
_PROVIDER_LOGGER = "opt_portfolio.factor.data.provider"
_DOC = Path(__file__).resolve().parents[2] / "docs" / "factor-system" / "04-data-contract.md"


@pytest.fixture
def no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    """재시도 대기를 없앤다 — 재시도 횟수·로그만 본다."""
    monkeypatch.setattr(SharadarProvider._fetch.retry, "wait", wait_none())


def _scripted(responses: list) -> tuple[Callable[[str, dict], dict], list[dict]]:
    """응답(또는 던질 예외)을 순서대로 내놓는 가짜 get_json. 소진되면 빈 페이지."""
    calls: list[dict] = []
    seq = iter(responses)

    def fake_get(url: str, params: dict) -> dict:
        calls.append(dict(params))
        item = next(seq, _EMPTY)
        if isinstance(item, BaseException):
            raise item
        return item

    return fake_get, calls


def _provider(responses: list, **kwargs) -> tuple[SharadarProvider, list[dict]]:
    fake_get, calls = _scripted(responses)
    return SharadarProvider(api_key="t", get_json=fake_get, **kwargs), calls


def _ndl_page(rows: list[list], columns: list[str], cursor: str | None) -> dict:
    return {
        "datatable": {"columns": [{"name": c} for c in columns], "data": rows},
        "meta": {"next_cursor_id": cursor},
    }


# ------------------------------------------------------------------ SH-4 · SH-5


class TestInsiderSinceIsQuarterStart:
    """SH-4: `--since` 가 분기 중간이면 끝난 분기를 일부 신고만으로 합산해 영구 고정했다."""

    def test_mid_quarter_since_is_floored(self) -> None:
        prov, calls = _provider([])
        list(prov.insiders(since="2026-05-15", tickers=["A"]))
        assert calls[0]["filingdate.gte"] == "2026-04-01"

    def test_quarter_start_is_kept(self) -> None:
        prov, calls = _provider([])
        list(prov.insiders(since="2026-01-01", tickers=["A"]))
        assert calls[0]["filingdate.gte"] == "2026-01-01"


class TestPageSizeValidation:
    """SH-5: 상한보다 큰 page_size 는 모든 페이지를 '짧은 페이지'로 보이게 해 조용히 끝났다."""

    @pytest.mark.parametrize("size", [0, -1, SHARADAR_PAGE_LIMIT + 1])
    def test_out_of_range_rejected(self, size: int) -> None:
        with pytest.raises(ValueError, match="page_size"):
            SharadarProvider(api_key="t", page_size=size)

    def test_vendor_limit_accepted(self) -> None:
        assert SharadarProvider(api_key="t", page_size=SHARADAR_PAGE_LIMIT).page_size == 10_000


# --------------------------------------------------------------------- PV-1


class TestRawFallbackIsDropped:
    """PV-1: USD·수정 변형 없이 원시 컬럼만 오면 원시 값이 표준 필드로 조용히 통과했다."""

    def test_raw_close_without_closeadj_is_dropped_with_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        raw = pd.DataFrame({"ticker": ["A"], "date": ["2024-01-02"], "close": [10.0]})
        with caplog.at_level(logging.WARNING, logger=_PROVIDER_LOGGER):
            out = normalize_columns(raw, "sharadar")
        assert "close" not in out.columns
        assert "closeadj" in caplog.text

    def test_raw_debt_without_usd_is_dropped(self) -> None:
        raw = pd.DataFrame({"ticker": ["A"], "debt": [5.0], "cashneq": [1.0]})
        out = normalize_columns(raw, "sharadar")
        assert "debt" not in out.columns
        assert "cashneq" not in out.columns

    def test_usd_variant_still_wins(self) -> None:
        raw = pd.DataFrame({"debt": [5.0], "debtusd": [7.0], "close": [10.0], "closeadj": [4.0]})
        out = normalize_columns(raw, "sharadar")
        assert out["debt"].tolist() == [7.0]
        assert out["close"].tolist() == [4.0]


# ------------------------------------------------------------- A 1-18 · PV-3 · SH-13


def _sf1_rows(n_good: int, n_bad: int, dimension: str = "ARQ") -> list[dict]:
    good = {"calendardate": "2024-03-31", "reportperiod": "2024-03-31", "datekey": "2024-05-02"}
    bad = {"calendardate": "2024-03-31", "reportperiod": "2024-03-31", "datekey": "2024-01-15"}
    rows = [{"ticker": f"G{i}", "dimension": dimension, **good} for i in range(n_good)]
    return rows + [{"ticker": f"B{i}", "dimension": dimension, **bad} for i in range(n_bad)]


class TestCsvFundamentalsDimension:
    """A 1-18: `dimension` 열이 없으면 `KeyError: True` 로 죽었다."""

    def test_missing_dimension_column_is_explained(self) -> None:
        frame = pd.DataFrame(_sf1_rows(1, 0)).drop(columns="dimension")
        with pytest.raises(ValueError, match="dimension"):
            _csv_fundamentals(frame)

    def test_dropped_dimensions_are_counted(self, caplog: pytest.LogCaptureFixture) -> None:
        frame = pd.DataFrame(_sf1_rows(2, 0) + _sf1_rows(1, 0, dimension="MRQ"))
        with caplog.at_level(logging.INFO, logger=_SHARADAR_LOGGER):
            out = _csv_fundamentals(frame)
        assert len(out) == 2
        assert "1행 제외" in caplog.text


class TestUnifiedPitPolicy:
    """PV-3·SH-11: API 는 한 행에 멈추고 CSV 는 청크마다 1% 를 쟀다 — 같은 원본, 다른 스토어."""

    def test_api_path_drops_rare_violation_like_csv(self, caplog: pytest.LogCaptureFixture) -> None:
        rows = _sf1_rows(200, 1)
        for row in rows:
            row["date"] = row.pop("datekey")  # 직판은 SF1 의 datekey 를 'date' 로 보낸다
        prov, _ = _provider([{"data": rows}])
        with caplog.at_level(logging.WARNING, logger=_PROVIDER_LOGGER):
            frames = list(prov.fundamentals(tickers=["A"]))
        assert sum(len(f) for f in frames) == 200
        assert "PIT 위반 1행 제외" in caplog.text

    def test_csv_share_is_cumulative_not_per_chunk(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # 301행 = 50행 청크 6개 + 위반 1행짜리 마지막 청크. 청크 단위로 재면 100% 라 멈췄다
        csv = tmp_path / "SHARADAR_SF1.csv"
        pd.DataFrame(_sf1_rows(300, 1)).to_csv(csv, index=False)
        monkeypatch.setattr(sharadar, "_CSV_CHUNK_ROWS", 50)
        frames = list(SharadarProvider(api_key="unused").load_csv(csv, "fundamentals"))
        assert sum(len(f) for f in frames) == 300

    def test_cumulative_share_over_limit_still_fails(self) -> None:
        tally = PitViolationTally()
        drop_pit_violations(pd.DataFrame(_sf1_rows(150, 1)), tally=tally)
        with pytest.raises(ValueError, match="과다"):
            drop_pit_violations(pd.DataFrame(_sf1_rows(0, 2)), tally=tally)
        assert tally.violations == 3

    def test_missing_datekey_is_dropped_as_violation(self) -> None:
        # PV-2: 공시일을 모르는 행은 언제 쓸 수 있는지 모른다
        frame = pd.DataFrame(_sf1_rows(200, 0))
        frame.loc[0, "datekey"] = None
        out = drop_pit_violations(frame)
        assert len(out) == 199

    def test_csv_institutions_is_validated(self) -> None:
        # SH-13: CSV 경로만 validate_pit_frame 을 건너뛰었다 — 분기 결측이면 datekey 도 결측
        raw = pd.DataFrame({"date": [None], "ticker": ["A"], "shrunits": [1]})
        with pytest.raises(ValueError, match="PIT 계약 위반"):
            _csv_institutions(raw)


# ---------------------------------------------------------------- A 3-3 · SH-14


class TestNdlPagination:
    """A 3-3: 커서 페이지네이션에 상한·반복 검사가 없어 커서가 되풀이되면 끝나지 않았다."""

    def test_repeated_cursor_is_truncation(self) -> None:
        page = _ndl_page([["A"]], ["ticker"], "c1")
        prov, calls = _provider([page, page, page], api="ndl")
        with pytest.raises(TruncatedDataError, match="커서"):
            list(prov._paginate_ndl("SEP", {}))
        assert len(calls) == 2

    def test_page_cap_is_truncation(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sharadar, "MAX_NDL_PAGES_PER_QUERY", 3)
        counter = iter(range(100))

        def endless(url: str, params: dict) -> dict:
            return _ndl_page([["A"]], ["ticker"], f"c{next(counter)}")

        prov = SharadarProvider(api_key="t", get_json=endless, api="ndl")
        with pytest.raises(TruncatedDataError, match="상한"):
            list(prov._paginate_ndl("SEP", {}))


class TestNdlTickerParam:
    """SH-14: NDL 은 유니버스를 쿼리 값 하나로 보냈고, accessible_tickers 는 직판 URL 을 썼다."""

    def test_long_ticker_list_is_split_under_url_budget(self) -> None:
        names = [f"T{i:04d}" for i in range(1000)]
        prov, calls = _provider([], api="ndl")
        list(prov.prices(tickers=names))
        assert len(calls) > 1
        assert all(len(c["ticker"]) <= NDL_TICKER_PARAM_MAX_CHARS for c in calls)
        assert ",".join(c["ticker"] for c in calls).split(",") == names

    def test_accessible_tickers_is_direct_only(self) -> None:
        prov, calls = _provider([], api="ndl")
        with pytest.raises(ValueError, match="직판"):
            prov.accessible_tickers()
        assert calls == []


# --------------------------------------------------------------------- SH-6


class TestUnfilteredDirectRequestRejected:
    """SH-6: 무필터·`from` 없는 직판 요청은 최신 N행만 받는데 어댑터가 거부하지 않았다."""

    def test_unfiltered_prices_rejected_before_any_call(self) -> None:
        prov, calls = _provider([])
        with pytest.raises(ValueError, match="티커"):
            list(prov.prices())
        assert calls == []

    def test_event_tables_with_from_still_work(self) -> None:
        prov, calls = _provider([])
        list(prov.actions())
        assert calls[0]["from"] == "1990-01-01"


# --------------------------------------------------------------------- SH-7


class TestCsvTickerNaStrings:
    """SH-7: `read_csv` 기본값이 "NA"·"NULL" 티커를 NaN 으로 읽어 키 결측으로 사라졌다."""

    def test_na_like_tickers_survive_other_columns_keep_defaults(self, tmp_path: Path) -> None:
        csv = tmp_path / "ACTIONS.csv"
        csv.write_text(
            "date,action,ticker,value\n"
            "2024-01-02,split,NA,NA\n"
            "2024-01-03,delisted,NULL,2\n"
            "2024-01-04,split,,1\n"
        )
        out = pd.concat(SharadarProvider(api_key="unused").load_csv(csv, "actions"))
        assert out["ticker"].tolist()[:2] == ["NA", "NULL"]
        assert pd.isna(out["ticker"].iloc[2])  # 빈 칸은 여전히 결측
        assert pd.isna(out["value"].iloc[0])  # 다른 열의 "NA" 는 여전히 결측

    def test_insiders_csv_keeps_na_ticker(self, tmp_path: Path) -> None:
        csv = tmp_path / "SHARADAR_SF2.csv"
        csv.write_text("ticker,date,transactionshares\nNA,2024-01-15,100\nNULL,2024-02-15,-5\n")
        (out,) = SharadarProvider(api_key="unused").load_csv(csv, "insiders")
        assert sorted(out["ticker"]) == ["NA", "NULL"]


# ------------------------------------------------------------------ SH-8 · SH-9


class TestInsiderAggregation:
    """SH-8: 해석 불가 주식수를 세지 않았고, 전부 결측인 분기를 0 으로 저장했다."""

    def test_all_missing_quarter_is_nan_not_zero(self, caplog: pytest.LogCaptureFixture) -> None:
        raw = pd.DataFrame(
            {
                "ticker": ["A", "A", "B"],
                "filingdate": ["2024-01-15", "2024-02-15", "2024-01-20"],
                "transactionshares": ["abc", None, "10"],
            }
        )
        with caplog.at_level(logging.WARNING, logger=_SHARADAR_LOGGER):
            out = _aggregate_insiders(raw).set_index("ticker")
        assert pd.isna(out.loc["A", "insider_net_shares"])
        assert out.loc["B", "insider_net_shares"] == 10.0
        assert "1행의 transactionshares" in caplog.text
        assert "전부 결측" in caplog.text


class TestInsiderPageMerge:
    """SH-9: 전 열 `drop_duplicates` 가 한 신고 안의 같은 거래 두 줄 중 하나를 지웠다."""

    @staticmethod
    def _row(date: str, shares: str) -> dict:
        return {"ticker": "A", "date": date, "transactionshares": shares}

    def test_direct_keeps_identical_lines_but_drops_boundary_refetch(self) -> None:
        dup = self._row("2024-02-20", "-50")
        # 한 신고 안의 같은 거래 두 줄(dup)이 첫 페이지 끝에 있다. 찬 페이지라 02-20 부터 다시
        # 받으면 두 줄이 다음 페이지에 또 온다 — 남아야 하는 것은 두 줄이다.
        pages = [
            {"data": [self._row("2024-01-15", "100"), dup, dup]},
            {"data": [dup, dup, self._row("2024-03-10", "10")]},
            {"data": [self._row("2024-03-10", "10")]},
        ]
        prov, calls = _provider(pages, page_size=3)
        (out,) = prov.insiders(tickers=["A"])
        assert len(calls) == 3
        assert out["insider_net_shares"].tolist() == [100 - 50 - 50 + 10]

    def test_ndl_pages_do_not_overlap_so_nothing_is_dropped(self) -> None:
        cols = ["ticker", "filingdate", "transactionshares"]
        row = ["A", "2024-02-20", "-50"]
        prov, _ = _provider([_ndl_page([row], cols, "c1"), _ndl_page([row], cols, None)], api="ndl")
        (out,) = prov.insiders(tickers=["A"])
        assert out["insider_net_shares"].tolist() == [-100.0]


def test_unreadable_daily_values_are_counted(caplog: pytest.LogCaptureFixture) -> None:
    """백만 달러 환산이 먼저 결측으로 바꿔 스토어의 변환 실패 집계(ST-12)를 비켜 갔다."""
    raw = pd.DataFrame({"mcap": ["1234.5", "1,234.5", "", None], "ev": [1.0, 2.0, 3.0, 4.0]})
    with caplog.at_level(logging.WARNING):
        out = sharadar._millions_to_dollars(raw)
    assert out["mcap"].iloc[0] == 1234.5e6
    assert out["mcap"].isna().tolist() == [False, True, True, True]
    assert "DAILY mcap: 숫자로 읽지 못한 값 1개" in caplog.text
    assert "DAILY ev" not in caplog.text


# ----------------------------------------------------------------- SH-12 · SH-15


class _OkResponse:
    status_code = 200
    reason = "OK"

    def json(self) -> object:
        return {"data": []}


class TestHttpPolicy:
    """SH-12: 영구 요청 오류도 5회 재시도했고, DEBUG 로깅에서 urllib3 가 키를 남겼다."""

    def test_invalid_url_is_permanent_and_keyless(self, monkeypatch: pytest.MonkeyPatch) -> None:
        attempts: list[int] = []

        def fake_get(url: str, params: dict | None = None, timeout: object = None) -> object:
            attempts.append(1)
            raise requests.exceptions.InvalidURL(f"Invalid URL {url}?api_key=SECRET")

        monkeypatch.setattr(requests, "get", fake_get)
        prov = SharadarProvider(api_key="SECRET")
        with pytest.raises(APIRequestError) as info:
            prov._fetch("https://api.example.test/x", {"api_key": "SECRET"})
        assert not isinstance(info.value, TransientAPIError)
        assert "SECRET" not in str(info.value)
        assert len(attempts) == 1

    def test_urllib3_debug_is_capped(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG, logger="urllib3")  # 테스트 끝에 원래 레벨로 돌아간다
        monkeypatch.setattr(requests, "get", lambda url, params=None, timeout=None: _OkResponse())
        sharadar._default_get_json("https://api.example.test/x", {"api_key": "SECRET"})
        assert logging.getLogger("urllib3").getEffectiveLevel() >= logging.INFO

    def test_malformed_response_headers_do_not_log_the_key(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """응답 헤더가 깨지면 urllib3 가 전체 URL 을 WARNING 으로 남긴다 (2026-12-24 리뷰)."""
        import socket
        import threading

        server = socket.create_server(("127.0.0.1", 0))

        def answer() -> None:
            conn, _ = server.accept()
            with conn:
                conn.recv(65536)
                conn.sendall(b"HTTP/1.1 200 OK\r\nbroken header\r\nContent-Length: 2\r\n\r\n{}")

        thread = threading.Thread(target=answer, daemon=True)
        thread.start()
        with server, caplog.at_level(logging.DEBUG):
            port = server.getsockname()[1]
            sharadar._default_get_json(f"http://127.0.0.1:{port}/x", {"api_key": "SECRET"})
            thread.join(5)
        assert "Failed to parse headers" in caplog.text
        assert "SECRET" not in caplog.text

    def test_retry_is_logged(self, no_backoff: None, caplog: pytest.LogCaptureFixture) -> None:
        # SH-15: before_sleep 로그가 없어 재시도가 일어났는지 알 수 없었다
        prov, calls = _provider([TransientAPIError("HTTP 503: https://x"), _EMPTY])
        with caplog.at_level(logging.WARNING, logger=_SHARADAR_LOGGER):
            prov._fetch("u", {})
        assert len(calls) == 2
        assert "Retrying" in caplog.text
        assert "HTTP 503" in caplog.text


# -------------------------------------------------------------- SH-20 · PV-4


class TestSharedContract:
    def test_adapters_share_exception_classes(self) -> None:
        """SH-20·FMP-9: 같은 이름의 예외를 모듈마다 정의해 한 except 로 둘을 못 잡았다."""
        for name in ("TransientAPIError", "APIHTTPError"):
            assert getattr(sharadar, name) is getattr(provider, name)
        assert sharadar.TruncatedDataError is TruncatedDataError

    @pytest.mark.parametrize("method", ["fundamentals", "prices", "tickers"])
    def test_protocol_matches_sharadar_signature(self, method: str) -> None:
        """PV-4: 프로토콜이 실제 어댑터 인터페이스(`tickers` 인자 등)와 어긋나 있었다."""
        expected = inspect.signature(getattr(SharadarProvider, method))
        assert inspect.signature(getattr(DataProvider, method)) == expected

    def test_sharadar_satisfies_protocol(self) -> None:
        assert isinstance(SharadarProvider(api_key="t"), DataProvider)


# ------------------------------------------------------------- SC-4 ~ SC-7


class TestSchema:
    def test_mcap_and_ev_come_from_daily(self) -> None:
        """SC-4: 원천이 DAILY 인데 source 가 SEP 였고 어휘에 DAILY 가 없었다."""
        assert "DAILY" in get_args(SourceTable)
        assert FIELDS["mcap"].source == "DAILY"
        assert FIELDS["ev"].source == "DAILY"

    def test_duplicate_field_name_is_rejected(self) -> None:
        """SC-5: dict 컴프리헨션이 중복 정의를 뒤의 것으로 조용히 덮었다."""
        a = _f("x", "flow", "quarterly", "SF1", "첫 정의", sharadar="x")
        b = _f("x", "stock", "quarterly", "SF1", "둘째 정의", sharadar="x2")
        with pytest.raises(ValueError, match="중복"):
            _index_fields([a, b])

    def test_field_spec_is_hashable_and_vendor_read_only(self) -> None:
        """SC-6: frozen 인데 vendor 가 dict 라 hash() 가 TypeError 였고 바깥에서 고칠 수 있었다."""
        spec: FieldSpec = FIELDS["revenue"]
        assert hash(spec) == hash(FIELDS["revenue"])
        with pytest.raises(TypeError):
            spec.vendor["sharadar"] = "oops"  # type: ignore[index]
        assert spec.vendor["sharadar"] == "revenue"

    @pytest.mark.parametrize("name", ["invcapavg", "assetsavg", "equityavg"])
    def test_avg_fields_point_to_avg_balance(self, name: str) -> None:
        """SC-7: ARQ 에서 전부 null 인 *avg 필드의 정의에 경고가 없었다."""
        assert "avg_balance" in FIELDS[name].desc


# --------------------------------------------------------------------- SH-19


def test_documented_chunk_sizes_match_code() -> None:
    """SH-19·3-C: 04-data-contract §3 의 청크 크기(100·40·200)가 코드(상한 30)와 달랐다."""
    text = _DOC.read_text(encoding="utf-8")
    line = next(ln for ln in text.splitlines() if "청크 크기(`_DIRECT_CHUNK`)" in ln)
    documented = {int(n) for n in re.findall(r"(\d+)개", line)}
    assert documented == set(_DIRECT_CHUNK.values())
