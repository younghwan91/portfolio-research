"""
Sharadar 어댑터 외부 I/O 실패 시나리오 — 네트워크 없이 `get_json` 주입으로 재현.

`test_vendor_contract.py` 가 벤더 함정(문자열 숫자·백만 달러·날짜 개명·티커 리밋)을
보고, 여기서는 **실패 경로**를 본다: 일시 오류 재시도, 비정상 페이로드, 페이지네이션
전진 불가·상한 도달(CLAUDE.md §1 조용한 절단 금지), NDL 폴백 커서.

재시도는 tenacity 의 지수 백오프(2·4·8·16초)라 그대로 두면 테스트가 30초 잔다 —
`_fetch.retry.wait` 를 `wait_none()` 으로 바꿔 즉시 재시도시킨다.
"""

from __future__ import annotations

from collections.abc import Callable

import pandas as pd
import pytest
import requests
from tenacity import wait_none

from opt_portfolio.factor.data import sharadar
from opt_portfolio.factor.data.sharadar import (
    MAX_TICKERS_PER_REQUEST,
    APIHTTPError,
    SharadarProvider,
    TransientAPIError,
    TruncatedDataError,
    _aggregate_insiders,
    _drop_raw_close,
    _parse_direct_payload,
    _restore_pit_column,
    _ticker_param,
)

_EMPTY = {"count": 0, "data": []}


@pytest.fixture
def no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    """재시도 대기를 없앤다 — 재시도 횟수·예외 전파만 검증한다."""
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


# ------------------------------------------------------------------ 재시도


class TestRetry:
    def test_transient_errors_are_retried_until_success(self, no_backoff: None) -> None:
        provider, calls = _provider(
            [TransientAPIError("HTTP 503"), TransientAPIError("HTTP 429"), {"data": []}]
        )
        assert provider._fetch("u", {}) == {"data": []}
        assert len(calls) == 3

    def test_gives_up_after_five_attempts_and_reraises(self, no_backoff: None) -> None:
        provider, calls = _provider([TransientAPIError("HTTP 503")] * 10)
        with pytest.raises(TransientAPIError, match="503"):
            provider._fetch("u", {})
        assert len(calls) == 5

    def test_non_transient_error_is_not_retried(self, no_backoff: None) -> None:
        provider, calls = _provider([ValueError("HTTP 400 Too many tickers")])
        with pytest.raises(ValueError, match="400"):
            provider._fetch("u", {})
        assert len(calls) == 1

    def test_transient_error_mid_stream_recovers(self, no_backoff: None) -> None:
        page = {"data": [{"ticker": "A", "date": "2024-01-02", "closeadj": "1.0"}]}
        provider, calls = _provider([TransientAPIError("HTTP 502"), page])
        frames = list(provider.prices(tickers=["A"]))
        assert len(frames) == 1
        assert len(calls) == 2


class TestDefaultGetJson:
    """`_default_get_json` 의 상태코드 분류 — requests.get 을 가짜로 바꿔 네트워크 없이."""

    class _Resp:
        def __init__(self, status: int, payload: object = None) -> None:
            self.status_code = status
            self.reason = "reason"
            self._payload = payload

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise requests.HTTPError(f"HTTP {self.status_code}")

        def json(self) -> object:
            return self._payload

    def _patch(self, monkeypatch: pytest.MonkeyPatch, resp: object) -> list[dict]:
        seen: list[dict] = []

        def fake_get(url: str, params: dict | None = None, timeout: float | None = None) -> object:
            seen.append({"url": url, "params": params, "timeout": timeout})
            return resp

        monkeypatch.setattr(requests, "get", fake_get)
        return seen

    @pytest.mark.parametrize("status", [429, 500, 503])
    def test_rate_limit_and_5xx_are_transient(
        self, monkeypatch: pytest.MonkeyPatch, status: int
    ) -> None:
        self._patch(monkeypatch, self._Resp(status))
        with pytest.raises(TransientAPIError, match=str(status)):
            sharadar._default_get_json("https://example.invalid/x", {})

    def test_4xx_is_raised_and_not_retried(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # 4xx 는 재시도해도 같은 답이다 (429 는 위에서 일시 오류로 본다)
        self._patch(monkeypatch, self._Resp(404))
        with pytest.raises(APIHTTPError, match="HTTP 404"):
            sharadar._default_get_json("https://example.invalid/x", {})
        assert not issubclass(APIHTTPError, TransientAPIError)

    def test_ok_returns_json_with_timeout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        seen = self._patch(monkeypatch, self._Resp(200, {"data": []}))
        assert sharadar._default_get_json("https://example.invalid/x", {"a": 1}) == {"data": []}
        # 타임아웃 없는 요청은 벤더가 응답을 멈추면 적재 전체를 무한히 붙잡는다
        assert seen[0]["timeout"] is not None
        assert seen[0]["params"] == {"a": 1}


# ------------------------------------------------------------------ 페이로드 해석


class TestParseDirectPayload:
    def test_record_list(self) -> None:
        df = _parse_direct_payload([{"a": 1, "b": 2}, {"a": 3, "b": 4}])
        assert list(df.columns) == ["a", "b"]
        assert len(df) == 2

    def test_columns_as_dicts(self) -> None:
        df = _parse_direct_payload({"columns": [{"name": "a"}, {"name": "b"}], "data": [[1, 2]]})
        assert list(df.columns) == ["a", "b"]

    def test_columns_as_strings(self) -> None:
        df = _parse_direct_payload({"columns": ["a", "b"], "data": [[1, 2]]})
        assert df.iloc[0].tolist() == [1, 2]

    def test_empty_data_is_empty_frame(self) -> None:
        assert _parse_direct_payload(_EMPTY).empty

    def test_vendor_error_payload_raises(self) -> None:
        # 벤더 오류 응답(예: 티커 리밋 초과)을 빈 결과로 오인하면 안 된다
        payload = {"error": "Too many tickers", "description": "at most 30"}
        with pytest.raises(ValueError, match="해석할 수 없는"):
            _parse_direct_payload(payload)

    def test_vendor_error_payload_stops_pagination(self) -> None:
        provider, _ = _provider([{"error": "Unauthorized"}])
        with pytest.raises(ValueError, match="해석할 수 없는"):
            list(provider.prices(tickers=["A"]))


# ------------------------------------------------------------------ 페이지네이션


class TestMarchForward:
    def test_empty_first_page_yields_nothing(self) -> None:
        provider, calls = _provider([_EMPTY])
        assert list(provider.prices(tickers=["A"])) == []
        assert len(calls) == 1

    def test_full_page_advances_from_last_date(self) -> None:
        page1 = {
            "data": [
                {"ticker": "A", "date": "2024-01-02", "closeadj": "1"},
                {"ticker": "A", "date": "2024-01-03", "closeadj": "2"},
            ]
        }
        page2 = {"data": [{"ticker": "A", "date": "2024-01-04", "closeadj": "3"}]}
        provider, calls = _provider([page1, page2], page_size=2)
        frames = list(provider.prices(tickers=["A"]))
        assert len(frames) == 2
        assert len(calls) == 2
        assert "from" not in calls[0]
        # 경계 날짜는 +1일 하지 않고 같은 날부터 다시 받는다 (중복은 업서트가 흡수)
        assert calls[1]["from"] == "2024-01-03"
        assert all(c["sort"] == "date.asc" for c in calls)
        assert all(c["limit"] == 2 and c["format"] == "json" for c in calls)

    def test_single_day_overflow_raises_instead_of_truncating(self) -> None:
        same_day = {
            "data": [
                {"ticker": "A", "date": "2024-01-02", "closeadj": "1"},
                {"ticker": "B", "date": "2024-01-02", "closeadj": "2"},
            ]
        }
        provider, _ = _provider([same_day, same_day], page_size=2)
        with pytest.raises(TruncatedDataError, match="전진 불가"):
            list(provider.prices(tickers=["A", "B"]))

    def test_page_cap_raises_instead_of_truncating(self) -> None:
        start = pd.Timestamp("2000-01-01")
        pages = [
            [{"ticker": "A", "date": str((start + pd.Timedelta(days=i)).date())}]
            for i in range(600)
        ]
        provider, calls = _provider(pages, page_size=1)
        with pytest.raises(TruncatedDataError, match="상한"):
            list(provider._march_forward("u", {"ticker": "A"}, "date", "SEP"))
        assert len(calls) == 500

    def test_event_tables_always_send_from(self) -> None:
        # 무필터 요청은 from 이 없으면 최신 N행만 온다 (함정 4번)
        provider, calls = _provider([_EMPTY])
        list(provider.actions())
        assert calls[0]["from"] == "1990-01-01"
        assert "ticker" not in calls[0]

    def test_event_since_overrides_epoch(self) -> None:
        provider, calls = _provider([_EMPTY])
        list(provider.sp500(since="2020-06-30"))
        assert calls[0]["from"] == "2020-06-30"

    def test_ticker_chunks_follow_override(self) -> None:
        provider, calls = _provider([], chunk_size=3)
        list(provider.prices(tickers=[f"T{i}" for i in range(7)]))
        assert [c["ticker"] for c in calls] == ["T0,T1,T2", "T3,T4,T5", "T6"]

    def test_chunk_never_exceeds_vendor_limit(self) -> None:
        provider, calls = _provider([], chunk_size=10_000)
        list(provider.prices(tickers=[f"T{i}" for i in range(MAX_TICKERS_PER_REQUEST + 1)]))
        assert [len(c["ticker"].split(",")) for c in calls] == [MAX_TICKERS_PER_REQUEST, 1]

    def test_api_key_is_sent(self) -> None:
        provider, calls = _provider([_EMPTY])
        list(provider.prices(tickers=["A"]))
        assert calls[0]["api_key"] == "t"


class TestNdlFallback:
    def test_non_dict_payload_rejected(self) -> None:
        provider, _ = _provider([[{"ticker": "A"}]], api="ndl")
        with pytest.raises(ValueError, match="dict"):
            list(provider.prices(tickers=["A"]))

    def test_empty_page_with_cursor_keeps_paging(self) -> None:
        cols = [{"name": "ticker"}, {"name": "date"}]
        page1 = {"datatable": {"columns": cols, "data": []}, "meta": {"next_cursor_id": "c1"}}
        page2 = {
            "datatable": {"columns": cols, "data": [["A", "2024-01-02"]]},
            "meta": {"next_cursor_id": None},
        }
        provider, calls = _provider([page1, page2], api="ndl")
        frames = list(provider._paginate_ndl("SEP", {}))
        assert len(frames) == 1
        assert len(calls) == 2
        assert "qopts.cursor_id" not in calls[0]
        assert calls[1]["qopts.cursor_id"] == "c1"

    def test_missing_meta_ends_paging(self) -> None:
        page = {"datatable": {"columns": [{"name": "ticker"}], "data": [["A"]]}}
        provider, calls = _provider([page, page], api="ndl")
        assert len(list(provider._paginate_ndl("SEP", {}))) == 1
        assert len(calls) == 1

    def test_ticker_param(self) -> None:
        assert _ticker_param(["A", "B"]) == {"ticker": "A,B"}
        assert _ticker_param(None) == {}
        assert _ticker_param([]) == {}


# ------------------------------------------------------------------ 생성자·변환


class TestConstruction:
    def test_unknown_api_rejected(self) -> None:
        with pytest.raises(ValueError, match="direct"):
            SharadarProvider(api_key="t", api="rest")

    def test_key_resolution_order(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("SHARADAR_API_KEY", raising=False)
        monkeypatch.delenv("NASDAQ_DATA_LINK_API_KEY", raising=False)
        assert SharadarProvider().api_key == ""
        monkeypatch.setenv("NASDAQ_DATA_LINK_API_KEY", "ndl-key")
        assert SharadarProvider().api_key == "ndl-key"
        monkeypatch.setenv("SHARADAR_API_KEY", "direct-key")
        assert SharadarProvider().api_key == "direct-key"
        assert SharadarProvider(api_key="explicit").api_key == "explicit"


class TestTransforms:
    def test_daily_non_numeric_strings_become_nan(self) -> None:
        payload = {"data": [{"ticker": "A", "date": "2024-01-02", "marketcap": "N/A", "ev": ""}]}
        provider, _ = _provider([payload])
        frame = next(iter(provider.daily_metrics(tickers=["A"])))
        assert frame["mcap"].isna().all()
        assert frame["ev"].isna().all()

    def test_institutions_datekey_is_quarter_end_plus_45(self) -> None:
        payload = {
            "data": [{"ticker": "A", "date": "2024-03-31", "shrunits": "1000", "shrholders": "5"}]
        }
        provider, _ = _provider([payload])
        frame = next(iter(provider.institutions(tickers=["A"])))
        assert frame["datekey"].iloc[0] == pd.Timestamp("2024-05-15")
        assert {"inst_shares", "inst_holders"} <= set(frame.columns)

    def test_fundamentals_pit_violation_fails_on_api_path(self) -> None:
        # 두 경로 모두 누적 1% 이하 위반만 버린다 (PV-3) — 1행 중 1행 위반(100%)이면 멈춘다
        payload = {
            "data": [
                {
                    "ticker": "A",
                    "date": "2024-01-15",
                    "calendardate": "2024-03-31",
                    "reportperiod": "2024-03-31",
                }
            ]
        }
        provider, _ = _provider([payload])
        with pytest.raises(ValueError, match="PIT 계약 위반"):
            list(provider.fundamentals(tickers=["A"]))

    @pytest.mark.parametrize(
        ("filing", "quarter_end"),
        [("2024-03-31", "2024-03-31"), ("2024-04-01", "2024-06-30"), ("2024-12-31", "2024-12-31")],
    )
    def test_insider_quarter_bucketing(self, filing: str, quarter_end: str) -> None:
        raw = pd.DataFrame({"ticker": ["A"], "filingdate": [filing], "transactionshares": ["10"]})
        out = _aggregate_insiders(raw)
        assert out["calendardate"].iloc[0] == pd.Timestamp(quarter_end)
        assert out["datekey"].iloc[0] == pd.Timestamp(quarter_end) + pd.Timedelta(days=3)

    def test_insider_garbage_shares_are_dropped_from_sum(self) -> None:
        raw = pd.DataFrame(
            {
                "ticker": ["A", "A"],
                "filingdate": ["2024-01-15", "2024-02-15"],
                "transactionshares": ["1000", "abc"],
            }
        )
        assert _aggregate_insiders(raw)["insider_net_shares"].iloc[0] == 1000.0

    def test_drop_raw_close_only_when_both_present(self) -> None:
        both = pd.DataFrame({"close": [1.0], "closeadj": [0.5]})
        assert list(_drop_raw_close(both).columns) == ["closeadj"]
        raw_only = pd.DataFrame({"close": [1.0]})
        assert list(_drop_raw_close(raw_only).columns) == ["close"]

    def test_restore_pit_column(self) -> None:
        new_style = pd.DataFrame({"date": ["2024-05-01"], "ticker": ["A"]})
        assert "datekey" in _restore_pit_column(new_style, "fundamentals").columns
        # 예전 형식(이미 datekey 보유)은 건드리지 않는다
        old_style = pd.DataFrame({"date": ["x"], "datekey": ["2024-05-01"]})
        out = _restore_pit_column(old_style, "fundamentals")
        assert list(out.columns) == ["date", "datekey"]
        # 매핑 없는 종류는 그대로
        assert list(_restore_pit_column(new_style, "prices").columns) == ["date", "ticker"]

    def test_unknown_csv_kind_fails_on_iteration(self, tmp_path) -> None:
        provider = SharadarProvider(api_key="t", get_json=lambda u, p: _EMPTY)
        gen = provider.load_csv(tmp_path / "missing.csv", "bogus")  # 제너레이터 — 아직 안 돈다
        with pytest.raises(ValueError, match="알 수 없는 CSV 종류"):
            list(gen)
