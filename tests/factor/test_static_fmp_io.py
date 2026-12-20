"""
FMP 어댑터(공매도 잔고·애널리스트 추정치) — 네트워크 없이 `get_json` 주입으로 검증.

FMP 는 보조 데이터라 기존 테스트가 없다. 정상 변환, 빈 응답 건너뛰기, 벤더 오류 응답,
일시 오류 재시도, 그리고 성장률 계산의 경계(첫 분기·0 EPS)를 고정한다.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable

import pandas as pd
import pytest
import requests
from tenacity import wait_none

from opt_portfolio.factor.data import fmp, sharadar
from opt_portfolio.factor.data.fmp import FMPProvider, TransientAPIError


@pytest.fixture()
def no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(FMPProvider._fetch.retry, "wait", wait_none())


def _scripted(responses: dict[str, object]) -> tuple[Callable[[str, dict], object], list]:
    """URL 의 마지막 경로 조각(티커)·심볼 파라미터로 응답을 고른다."""
    calls: list[tuple[str, dict]] = []

    def fake_get(url: str, params: dict) -> object:
        calls.append((url, dict(params)))
        key = params.get("symbol") or url.rsplit("/", 1)[-1]
        item = responses.get(key, [])
        if isinstance(item, BaseException):
            raise item
        return item

    return fake_get, calls


def _provider(responses: dict[str, object]) -> tuple[FMPProvider, list]:
    fake_get, calls = _scripted(responses)
    return FMPProvider(api_key="k", get_json=fake_get), calls


class TestShortInterest:
    def test_normal_payload_is_typed(self) -> None:
        provider, calls = _provider({"AAPL": [{"date": "2024-01-15", "shortInterest": "1000"}]})
        frames = list(provider.short_interest(["AAPL"]))
        assert len(frames) == 1
        frame = frames[0]
        assert frame["ticker"].tolist() == ["AAPL"]
        assert frame["date"].iloc[0] == pd.Timestamp("2024-01-15")
        assert frame["short_interest"].iloc[0] == 1000.0  # 문자열 → 숫자
        url, params = calls[0]
        assert url.endswith("/api/v4/short-interest")
        assert params == {"symbol": "AAPL", "apikey": "k"}

    @pytest.mark.parametrize("empty", [[], {}, None])
    def test_empty_payload_is_skipped(self, empty: object) -> None:
        provider, _ = _provider({"AAPL": empty})
        assert list(provider.short_interest(["AAPL"])) == []

    def test_payload_without_date_is_skipped(self) -> None:
        provider, _ = _provider({"AAPL": [{"shortInterest": 5}]})
        assert list(provider.short_interest(["AAPL"])) == []

    def test_one_request_per_ticker_and_empty_ones_dropped(self) -> None:
        provider, calls = _provider({"A": [{"date": "2024-01-15", "shortInterest": 1}], "B": []})
        frames = list(provider.short_interest(["A", "B"]))
        assert [f["ticker"].iloc[0] for f in frames] == ["A"]
        assert [p["symbol"] for _, p in calls] == ["A", "B"]

    def test_non_numeric_short_interest_becomes_nan(self) -> None:
        provider, _ = _provider({"A": [{"date": "2024-01-15", "shortInterest": "n/a"}]})
        frame = next(iter(provider.short_interest(["A"])))
        assert math.isnan(frame["short_interest"].iloc[0])

    def test_vendor_error_dict_fails_loudly(self) -> None:
        # FMP 는 오류를 {"Error Message": "..."} 로 준다 — 조용히 건너뛰지 않고 터진다
        provider, _ = _provider({"A": {"Error Message": "Invalid API KEY."}})
        with pytest.raises(ValueError):
            list(provider.short_interest(["A"]))

    def test_empty_ticker_list_makes_no_request(self) -> None:
        provider, calls = _provider({})
        assert list(provider.short_interest([])) == []
        assert calls == []


class TestAnalystEstimates:
    def test_forward_growth_from_unsorted_quarters(self) -> None:
        payload = [
            {"date": "2024-09-30", "estimatedEpsAvg": "1.21"},
            {"date": "2024-03-31", "estimatedEpsAvg": "1.0"},
            {"date": "2024-06-30", "estimatedEpsAvg": "1.1"},
        ]
        provider, calls = _provider({"AAPL": payload})
        frame = next(iter(provider.analyst_estimates(["AAPL"]))).sort_values("calendardate")
        # 정렬 후 EPS 1.0 → 1.1 → 1.21, 각 시점의 '차기' 성장률은 10%, 마지막 분기는 차기 없음
        assert frame["calendardate"].tolist() == [
            pd.Timestamp("2024-03-31"),
            pd.Timestamp("2024-06-30"),
        ]
        assert frame["eps_growth_fwd"].tolist() == pytest.approx([0.1, 0.1])
        assert frame["eps_est_fwd"].tolist() == pytest.approx([1.1, 1.21])
        url, params = calls[0]
        assert url.endswith("/api/v3/analyst-estimates/AAPL")
        assert params == {"period": "quarter", "apikey": "k"}

    def test_datekey_is_normalized_snapshot(self) -> None:
        payload = [
            {"date": "2024-03-31", "estimatedEpsAvg": 1.0},
            {"date": "2024-06-30", "estimatedEpsAvg": 2.0},
        ]
        provider, _ = _provider({"A": payload})
        frame = next(iter(provider.analyst_estimates(["A"])))
        snap = frame["datekey"].iloc[0]
        assert snap == snap.normalize()
        assert frame["datekey"].nunique() == 1

    def test_single_quarter_yields_empty_frame(self) -> None:
        provider, _ = _provider({"A": [{"date": "2024-03-31", "estimatedEpsAvg": 1.0}]})
        frames = list(provider.analyst_estimates(["A"]))
        assert len(frames) == 1
        assert frames[0].empty

    @pytest.mark.parametrize("empty", [[], {}, None])
    def test_empty_payload_is_skipped(self, empty: object) -> None:
        provider, _ = _provider({"A": empty})
        assert list(provider.analyst_estimates(["A"])) == []

    @pytest.mark.xfail(
        strict=False,
        reason=(
            "factor/data/fmp.py:99 — pct_change on a zero EPS yields inf, which survives "
            "dropna(subset=['eps_growth_fwd']) and reaches the PEG_FWD factor"
        ),
    )
    def test_zero_eps_does_not_leak_infinite_growth(self) -> None:
        payload = [
            {"date": "2024-03-31", "estimatedEpsAvg": 0.0},
            {"date": "2024-06-30", "estimatedEpsAvg": 1.0},
        ]
        provider, _ = _provider({"A": payload})
        frame = next(iter(provider.analyst_estimates(["A"])))
        assert frame["eps_growth_fwd"].map(math.isfinite).all()


class TestRetryAndConstruction:
    def test_transient_error_is_retried(self, no_backoff: None) -> None:
        attempts: list[int] = []

        def flaky(url: str, params: dict) -> list:
            attempts.append(1)
            if len(attempts) < 3:
                raise TransientAPIError("HTTP 503")
            return [{"date": "2024-01-15", "shortInterest": 7}]

        provider = FMPProvider(api_key="k", get_json=flaky)
        frames = list(provider.short_interest(["A"]))
        assert len(frames) == 1
        assert len(attempts) == 3

    def test_gives_up_after_five_attempts(self, no_backoff: None) -> None:
        provider, calls = _provider({"A": TransientAPIError("HTTP 429")})
        with pytest.raises(TransientAPIError):
            list(provider.short_interest(["A"]))
        assert len(calls) == 5

    def test_retry_is_logged_under_fmp_logger(
        self, no_backoff: None, caplog: pytest.LogCaptureFixture
    ) -> None:
        # SH-15 가 FMP 사본에는 빠져 재시도가 조용했다 — 이제 같은 정책을 FMP 로거로 쓴다
        provider, calls = _provider({"A": TransientAPIError("HTTP 503: https://x")})
        with (
            caplog.at_level(logging.WARNING, logger="opt_portfolio.factor.data.fmp"),
            pytest.raises(TransientAPIError),
        ):
            list(provider.short_interest(["A"]))
        assert len(calls) == 5
        retries = [r for r in caplog.records if "Retrying" in r.getMessage()]
        assert len(retries) == 4
        assert {r.name for r in retries} == {"opt_portfolio.factor.data.fmp"}

    def test_sharadar_transient_class_is_retried_too(self, no_backoff: None) -> None:
        # SH-20·FMP-9: 예전에는 두 어댑터가 같은 이름의 다른 클래스를 따로 정의해 FMP 가
        # Sharadar 의 일시 오류를 재시도하지 않았다. 이제 provider.py 의 한 클래스다.
        assert sharadar.TransientAPIError is fmp.TransientAPIError
        provider, calls = _provider({"A": sharadar.TransientAPIError("HTTP 503")})
        with pytest.raises(sharadar.TransientAPIError):
            list(provider.short_interest(["A"]))
        assert len(calls) == 5

    def test_api_key_from_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("FMP_API_KEY", raising=False)
        assert FMPProvider().api_key == ""
        monkeypatch.setenv("FMP_API_KEY", "env-key")
        assert FMPProvider().api_key == "env-key"
        assert FMPProvider(api_key="explicit").api_key == "explicit"

    @pytest.mark.parametrize("status", [429, 502])
    def test_default_get_json_flags_transient(
        self, monkeypatch: pytest.MonkeyPatch, status: int
    ) -> None:
        class _Resp:
            status_code = status

            def raise_for_status(self) -> None:
                raise AssertionError("상태코드 분류 전에 raise_for_status 를 부르면 안 된다")

        monkeypatch.setattr(requests, "get", lambda url, params=None, timeout=None: _Resp())
        with pytest.raises(TransientAPIError):
            fmp._default_get_json("https://example.invalid/x", {})
