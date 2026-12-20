"""2026-12 감사 수정 검증 — 벤더 HTTP 오류의 키 노출(3-1·3-2)과 SF2 분기 집계(1-4).

네트워크 없이 돈다. `_default_get_json` 은 `requests` 를 함수 안에서 import 하므로
모듈 속성 `requests.get` 을 바꿔치기하면 가짜 응답이 들어간다. tenacity 재시도는
거치지 않는다(`_fetch` 가 아니라 `_default_get_json` 을 직접 부른다).
"""

from __future__ import annotations

import logging
import traceback
from pathlib import Path
from types import ModuleType

import pandas as pd
import pytest
import requests

from opt_portfolio.factor.data import fmp, sharadar
from opt_portfolio.factor.data.provider import APIRequestError
from opt_portfolio.factor.data.sharadar import SharadarProvider, _aggregate_insiders

_KEY = "SECRET123"
_URL = "https://api.example.test/v1.0/data/sep"
_LOGGER = "opt_portfolio.factor.data.sharadar"

_MODULES = pytest.mark.parametrize("module", [sharadar, fmp], ids=["sharadar", "fmp"])


class _FakeResponse:
    """requests.Response 대역 — 키가 든 url 을 일부러 들고 있다."""

    def __init__(
        self, status_code: int, reason: str = "OK", body: object = None, bad_json: bool = False
    ) -> None:
        self.status_code = status_code
        self.reason = reason
        self.url = f"{_URL}?api_key={_KEY}&apikey={_KEY}&format=json"
        self.text = f'{{"error": "bad key {_KEY}"}}'
        self._body = body
        self._bad_json = bad_json

    def json(self) -> object:
        if self._bad_json:
            raise ValueError("Expecting value: line 1 column 1 (char 0)")
        return self._body


def _key_params() -> dict:
    return {"api_key": _KEY, "apikey": _KEY, "format": "json"}


def _full_traceback(exc: BaseException) -> str:
    """CLI 가 예외를 못 잡았을 때 터미널에 찍히는 그대로 (원인 체인 포함)."""
    return "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))


# --------------------------------------------------------------- 3-1 · 3-2


@_MODULES
class TestDefaultGetJsonHidesKey:
    def test_connection_error_becomes_transient_without_key(
        self, module: ModuleType, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict = {}

        def fake_get(url: str, params: dict | None = None, timeout: object = None) -> object:
            seen["timeout"] = timeout
            raise requests.ConnectionError(
                "HTTPSConnectionPool: Max retries exceeded with url: /v1.0/data/sep"
                f"?api_key={_KEY}&format=json"
            )

        monkeypatch.setattr(requests, "get", fake_get)
        with pytest.raises(module.TransientAPIError) as info:
            module._default_get_json(_URL, _key_params())

        exc = info.value
        assert _KEY not in str(exc)
        assert "ConnectionError" in str(exc)
        assert exc.__cause__ is None
        assert exc.__suppress_context__ is True
        # 원인 체인까지 찍는 트레이스백에도 키가 없어야 한다 — 실제로 새는 경로
        assert _KEY not in _full_traceback(exc)
        assert seen["timeout"] == (10, 60)

    def test_timeout_is_transient(
        self, module: ModuleType, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake_get(url: str, params: dict | None = None, timeout: object = None) -> object:
            raise requests.ReadTimeout(f"Read timed out. url=/x?api_key={_KEY}")

        monkeypatch.setattr(requests, "get", fake_get)
        with pytest.raises(module.TransientAPIError) as info:
            module._default_get_json(_URL, _key_params())
        assert _KEY not in _full_traceback(info.value)

    @pytest.mark.parametrize(
        ("status", "reason", "error_name"),
        [
            (401, "Unauthorized", "APIHTTPError"),
            (403, "Forbidden", "APIHTTPError"),
            (404, "Not Found", "APIHTTPError"),
            (429, "Too Many Requests", "TransientAPIError"),
            (503, "Service Unavailable", "TransientAPIError"),
        ],
    )
    def test_http_error_message_has_no_key(
        self,
        module: ModuleType,
        monkeypatch: pytest.MonkeyPatch,
        status: int,
        reason: str,
        error_name: str,
    ) -> None:
        def fake_get(url: str, params: dict | None = None, timeout: object = None) -> object:
            return _FakeResponse(status, reason)

        monkeypatch.setattr(requests, "get", fake_get)
        with pytest.raises(getattr(module, error_name)) as info:
            module._default_get_json(_URL, _key_params())

        exc = info.value
        assert _KEY not in str(exc)
        assert _KEY not in _full_traceback(exc)
        assert str(status) in str(exc)
        assert _URL in str(exc)

    def test_client_error_is_not_retried(
        self, module: ModuleType, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """401(구독 해지)은 다시 받아도 같다 — 재시도 대상 예외여선 안 된다."""

        def fake_get(url: str, params: dict | None = None, timeout: object = None) -> object:
            return _FakeResponse(401, "Unauthorized")

        monkeypatch.setattr(requests, "get", fake_get)
        with pytest.raises(module.APIHTTPError) as info:
            module._default_get_json(_URL, _key_params())
        assert not isinstance(info.value, module.TransientAPIError)
        assert "Unauthorized" in str(info.value)

    def test_truncated_json_body_is_transient(
        self, module: ModuleType, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake_get(url: str, params: dict | None = None, timeout: object = None) -> object:
            return _FakeResponse(200, bad_json=True)

        monkeypatch.setattr(requests, "get", fake_get)
        with pytest.raises(module.TransientAPIError) as info:
            module._default_get_json(_URL, _key_params())

        exc = info.value
        assert _KEY not in str(exc)
        assert exc.__cause__ is None
        assert exc.__suppress_context__ is True

    def test_success_returns_payload(
        self, module: ModuleType, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        body = {"data": [{"ticker": "AAPL"}]}

        def fake_get(url: str, params: dict | None = None, timeout: object = None) -> object:
            return _FakeResponse(200, body=body)

        monkeypatch.setattr(requests, "get", fake_get)
        assert module._default_get_json(_URL, _key_params()) == body


def test_adapters_share_one_getter() -> None:
    """HTTP 규칙은 한 곳에만 있다 — FMP 사본이 SH-12 수정을 놓친 적이 있다."""
    assert fmp._default_get_json is sharadar._default_get_json
    assert fmp.FMPProvider(api_key="k")._get_json is sharadar._default_get_json


def test_fmp_permanent_request_error_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    """다시 보내도 같은 요청 오류를 FMP 도 한 번만 보낸다 (SH-12 — 예전 사본은 5회 재시도)."""
    attempts: list[str] = []

    def fake_get(url: str, params: dict | None = None, timeout: object = None) -> object:
        attempts.append(url)
        raise requests.exceptions.InvalidURL(f"Invalid URL {url}?apikey={_KEY}")

    monkeypatch.setattr(requests, "get", fake_get)
    with pytest.raises(APIRequestError) as info:
        fmp.FMPProvider(api_key=_KEY)._fetch(_URL, _key_params())
    assert not isinstance(info.value, fmp.TransientAPIError)
    assert _KEY not in _full_traceback(info.value)
    assert len(attempts) == 1


# --------------------------------------------------------------------- 1-4


def _q1(frame: pd.DataFrame, ticker: str) -> pd.DataFrame:
    q1 = frame["calendardate"] == pd.Timestamp("2024-03-31")
    return frame[(frame["ticker"] == ticker) & q1]


class TestInsiderCsvChunkBoundary:
    def test_quarter_split_across_chunks_is_summed_once(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """
        청크 2행 → AAPL 2024Q1 거래 4건이 세 청크에 흩어진다. 예전 코드는 청크마다
        부분합(1000 / -300+200 / 50)을 내보냈고 스토어는 첫 1000 만 남겼다.
        """
        csv = tmp_path / "SHARADAR_SF2.csv"
        csv.write_text(
            "ticker,date,transactionshares\n"
            "AAPL,2024-01-15,1000\n"
            "MSFT,2024-01-20,40\n"
            "AAPL,2024-02-20,-300\n"
            "AAPL,2024-03-01,200\n"
            "AAPL,2024-03-30,50\n"
            ",2024-03-30,7\n"  # ticker 결측 — 분기를 못 정해 빠진다 (경고로 남아야 함)
            "AAPL,2024-05-01,500\n",
            encoding="utf-8",
        )
        monkeypatch.setattr(sharadar, "_CSV_CHUNK_ROWS", 2)

        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            frames = list(SharadarProvider(api_key="unused").load_csv(csv, "insiders"))

        assert len(frames) == 1, "청크마다 내보내면 스토어가 첫 부분합만 남긴다"
        out = frames[0]
        assert list(out.columns) == ["ticker", "calendardate", "insider_net_shares", "datekey"]
        assert not out.duplicated(["ticker", "calendardate"]).any()

        aapl_q1 = _q1(out, "AAPL")
        assert len(aapl_q1) == 1
        assert aapl_q1["insider_net_shares"].iloc[0] == 1000 - 300 + 200 + 50
        assert aapl_q1["datekey"].iloc[0] == pd.Timestamp("2024-04-03")
        assert _q1(out, "MSFT")["insider_net_shares"].iloc[0] == 40
        q2 = out[out["calendardate"] == pd.Timestamp("2024-06-30")]
        assert q2["insider_net_shares"].tolist() == [500]
        assert "1행 제외" in caplog.text


class TestInsiderApiPageBoundary:
    def test_boundary_row_refetched_on_next_page_is_counted_once(self) -> None:
        """
        page_size=2 라 첫 페이지가 차면 마지막 날짜(2024-02-20)부터 다시 받는다 —
        그 날짜의 거래가 두 페이지에 다 들어온다. 예전 코드는 페이지마다 집계해
        (1000-300) 과 (-300+200) 두 행을 냈다.
        """
        pages = [
            {
                "data": [
                    {"ticker": "AAPL", "date": "2024-01-15", "transactionshares": "1000"},
                    {"ticker": "AAPL", "date": "2024-02-20", "transactionshares": "-300"},
                ],
            },
            {
                "data": [
                    {"ticker": "AAPL", "date": "2024-02-20", "transactionshares": "-300"},
                    {"ticker": "AAPL", "date": "2024-03-10", "transactionshares": "200"},
                ],
            },
        ]
        calls: list[dict] = []
        seq = iter(pages)

        def fake_get(url: str, params: dict) -> dict:
            calls.append(dict(params))
            return next(seq, {"count": 0, "data": []})

        provider = SharadarProvider(api_key="t", get_json=fake_get, api="direct", page_size=2)
        frames = list(provider.insiders(tickers=["AAPL"]))

        assert len(calls) == 3  # 찬 페이지 둘 + 빈 페이지로 종료
        assert calls[1]["from"] == "2024-02-20"  # 경계 날짜부터 다시 받았다
        assert len(frames) == 1
        aapl_q1 = _q1(frames[0], "AAPL")
        assert len(aapl_q1) == 1
        assert aapl_q1["insider_net_shares"].iloc[0] == 1000 - 300 + 200


class TestInsiderOpenQuarter:
    def test_unfinished_quarter_is_dropped_with_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        raw = pd.DataFrame(
            {
                "ticker": ["AAPL", "AAPL", "AAPL"],
                "filingdate": ["2024-01-15", "2024-02-20", "2024-05-01"],
                "transactionshares": [1000.0, -300.0, 500.0],
            }
        )
        with caplog.at_level(logging.WARNING, logger=_LOGGER):
            out = _aggregate_insiders(raw, today=pd.Timestamp("2024-05-15"))

        # Q2 (datekey 2024-07-03) 는 아직 부분합 — 넣으면 최초 우선 업서트가 고정한다
        assert out["calendardate"].tolist() == [pd.Timestamp("2024-03-31")]
        assert out["insider_net_shares"].iloc[0] == 700.0
        assert "진행 중 분기 1개" in caplog.text

    def test_quarter_is_kept_from_its_datekey(self) -> None:
        raw = pd.DataFrame(
            {"ticker": ["AAPL"], "filingdate": ["2024-03-29"], "transactionshares": [10.0]}
        )
        out = _aggregate_insiders(raw, today=pd.Timestamp("2024-04-03"))
        assert out["datekey"].tolist() == [pd.Timestamp("2024-04-03")]

    def test_current_quarter_is_dropped_by_default(self) -> None:
        """기본값은 오늘 — 오늘 공시된 거래의 분기는 끝나지 않았다."""
        today = str(pd.Timestamp.today().date())
        raw = pd.DataFrame({"ticker": ["AAPL"], "filingdate": [today], "transactionshares": [10.0]})
        out = _aggregate_insiders(raw)
        assert out.empty
        assert list(out.columns) == ["ticker", "calendardate", "insider_net_shares", "datekey"]
