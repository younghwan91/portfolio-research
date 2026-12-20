"""
FMP 어댑터 — 보조 데이터 전용 (공매도 잔고, 애널리스트 추정치)

가격·재무의 1차 소스는 Sharadar 다. FMP 는 Sharadar 에 없는 두 가지만 맡는다:
- 공매도 잔고 (SHORT_INT_CHG 팩터) — FINRA 격주 데이터
- 선행 EPS 성장률 (PEG_FWD 팩터) — 애널리스트 컨센서스

환경변수: FMP_API_KEY (`settings.Settings.from_env()` 가 읽는다).
예외(`TransientAPIError`·`APIHTTPError`)는 Sharadar 어댑터와 같은 클래스다 — 한 `except` 로
두 어댑터를 잡는다 (`factor/data/provider.py`, 리뷰 SH-20·FMP-9).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator

import pandas as pd

from opt_portfolio.factor.data._http import _default_get_json as _default_get_json
from opt_portfolio.factor.data._http import _transient_retry
from opt_portfolio.factor.data.provider import APIHTTPError as APIHTTPError  # 재수출
from opt_portfolio.factor.data.provider import TransientAPIError as TransientAPIError  # 재수출
from opt_portfolio.settings import Settings

logger = logging.getLogger(__name__)

_BASE = "https://financialmodelingprep.com"


class FMPProvider:
    """FMP 보조 데이터 어댑터 — 공매도 잔고와 애널리스트 추정치만 맡는다.

    Attributes:
        name: 벤더 이름 (`"fmp"`).
        api_key: FMP API 키.
    """

    name = "fmp"

    def __init__(
        self,
        api_key: str | None = None,
        get_json: Callable[[str, dict[str, str]], list | dict] | None = None,
    ) -> None:
        """어댑터를 만든다.

        Args:
            api_key: FMP API 키. None 이거나 빈 값이면 환경변수 `FMP_API_KEY` 에서 읽는다.
            get_json: HTTP GET 주입 지점 — 테스트에서 가짜 응답으로 대체.
                None 이면 `_default_get_json`.
        """
        self.api_key = api_key or Settings.from_env().fmp_api_key.reveal()
        self._get_json = get_json or _default_get_json

    def short_interest(self, tickers: list[str]) -> Iterator[pd.DataFrame]:
        """종목별 공매도 잔고 시계열 → prices 테이블 병합용 (ticker, date, short_interest).

        FINRA 결제일 기준 격주 발표 + 약 8일 공표 지연이 있으나, 스토어는
        일별 그리드에 저장하고 발표일(date 컬럼) 기준으로만 노출하므로
        지연이 자연 반영된다.

        Args:
            tickers: 조회할 티커 목록. 종목마다 요청 한 번.

        Yields:
            종목 하나의 (ticker, date, short_interest) 프레임. 응답이 비었거나
            `date` 컬럼이 없는 종목은 건너뛴다.
        """
        for ticker in tickers:
            payload = self._fetch(
                f"{_BASE}/api/v4/short-interest",
                {"symbol": ticker, "apikey": self.api_key},
            )
            if not payload:
                continue
            df = pd.DataFrame(payload)
            if df.empty or "date" not in df.columns:
                continue
            yield pd.DataFrame(
                {
                    "ticker": ticker,
                    "date": pd.to_datetime(df["date"]),
                    "short_interest": pd.to_numeric(df.get("shortInterest"), errors="coerce"),
                }
            )

    def analyst_estimates(self, tickers: list[str]) -> Iterator[pd.DataFrame]:
        """분기 EPS 컨센서스 → estimates 테이블 (ticker, calendardate, datekey, eps_growth_fwd).

        선행 성장률 = (차기 분기 추정 EPS / 최근 실적 EPS) − 1.
        datekey 는 조회 시점 스냅샷 날짜 — FMP 는 추정치 이력의 PIT 를
        제공하지 않으므로, **증분 수집을 시작한 날짜부터만** PIT 가 성립한다.
        과거로 소급한 추정치 백필은 구조적으로 look-ahead 이므로 지원하지 않는다.

        Args:
            tickers: 조회할 티커 목록. 종목마다 요청 한 번.

        Yields:
            종목 하나의 (ticker, calendardate, datekey, eps_growth_fwd, eps_est_fwd)
            프레임. 차기 성장률이 없는 행(마지막 분기 등)은 빠진다.
        """
        snapshot = pd.Timestamp.now().normalize()
        for ticker in tickers:
            payload = self._fetch(
                f"{_BASE}/api/v3/analyst-estimates/{ticker}",
                {"period": "quarter", "apikey": self.api_key},
            )
            if not payload:
                continue
            df = pd.DataFrame(payload)
            if df.empty or "date" not in df.columns:
                continue
            df["date"] = pd.to_datetime(df["date"])
            df = df.sort_values("date")
            eps = pd.to_numeric(df.get("estimatedEpsAvg"), errors="coerce")
            growth = eps.pct_change(fill_method=None)
            yield pd.DataFrame(
                {
                    "ticker": ticker,
                    "calendardate": df["date"],
                    "datekey": snapshot,
                    "eps_growth_fwd": growth.shift(-1),  # t 시점의 '차기' 성장률
                    "eps_est_fwd": eps.shift(-1),
                }
            ).dropna(subset=["eps_growth_fwd"])

    @_transient_retry(logger)
    def _fetch(self, url: str, params: dict[str, str]) -> list | dict:
        """주입된 GET 으로 JSON 을 받는다. `TransientAPIError` 는 최대 5회 지수 백오프 재시도.

        Args:
            url: 쿼리스트링 없는 기본 URL.
            params: 쿼리 파라미터 (apikey 포함).

        Returns:
            해석된 JSON 응답 (list 또는 dict).
        """
        payload: list | dict = self._get_json(url, params)
        return payload
