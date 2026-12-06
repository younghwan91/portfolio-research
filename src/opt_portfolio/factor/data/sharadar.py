"""
Sharadar 어댑터 — 직판 API (api.sharadar.com) 1차, Nasdaq Data Link 폴백

세 가지 수급 경로:
- **direct**: sharadar.com 직판 REST.
  `https://api.sharadar.com/v1.0/data/{table}?api_key=..&format=json&limit=..`
  커서가 없고 결과가 한도를 넘으면 일부만 돌려준다. **어느 쪽 끝을 주는지가
  ticker 필터 유무로 갈린다**: 필터가 있으면 `sort=date.asc` 가 선택까지
  지배해 *가장 오래된* N행을, 필터가 없으면 정렬과 무관하게 *가장 최근* N행을
  돌려준다 (둘 다 실측 확인).
  → 항상 티커 청크로 요청하고(필터 있음 상태를 강제), `from` 을 올리며
  과거→최신으로 마칭한다. 경계 날짜 행 중복은 스토어 업서트가 멱등 처리한다.
- **ndl**: Nasdaq Data Link datatables (커서 페이지네이션). 직판 장애 시 폴백.
- **CSV**: 벌크 다운로드 파일. 초기 전체 적재용 (수 GB).

직판 스키마는 2026-08-05 실계정으로 검증됨: 슬러그 전부 200, 모든 테이블의
기준 날짜 컬럼이 'date' 로 통일 (리네임으로 복원), 숫자는 문자열, DAILY 의
marketcap/ev 는 백만 달러 단위 (달러로 환산).

환경변수: SHARADAR_API_KEY (직판) / NASDAQ_DATA_LINK_API_KEY (폴백).
`settings.Settings.from_env()` 가 읽는다.
요청 한도·타임아웃·재시도 횟수는 `factor/data/limits.py`. 예외(`TransientAPIError`·
`APIHTTPError`·`TruncatedDataError` 등)는 FMP 어댑터와 함께 쓰도록
`factor/data/provider.py` 에 있고, 예전 import 경로를 위해 이 모듈에서도 같은 이름으로 보인다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from pathlib import Path

import pandas as pd
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from opt_portfolio.factor.data.limits import (
    HTTP_TIMEOUT_S,
    MAX_NDL_PAGES_PER_QUERY,
    MAX_PAGES_PER_QUERY,
    MAX_TICKERS_PER_REQUEST,
    NDL_TICKER_PARAM_MAX_CHARS,
    RETRY_BACKOFF_MAX_S,
    RETRY_BACKOFF_MULTIPLIER,
    RETRY_MAX_ATTEMPTS,
    SHARADAR_PAGE_LIMIT,
)
from opt_portfolio.factor.data.provider import (
    APIHTTPError,
    APIRequestError,
    PitViolationTally,
    TransientAPIError,
    TruncatedDataError,
    drop_pit_violations,
    normalize_columns,
    validate_pit_frame,
)
from opt_portfolio.factor.data.schema import DEFAULT_DIMENSION, FILING_LAG_13F_DAYS
from opt_portfolio.settings import Settings

logger = logging.getLogger(__name__)

_NDL_URL = "https://data.nasdaq.com/api/v3/datatables/SHARADAR/{table}.json"
_DIRECT_URL = "https://api.sharadar.com/v1.0/data/{table}"

#: NDL 테이블 코드 → 직판 슬러그. 2026-08-05 실계정으로 전수 검증됨 (전부 200).
_DIRECT_TABLES = {
    "SF1": "fundamentals",
    "SEP": "sep",
    "DAILY": "daily",
    "SF2": "sf2",
    "SF3A": "sf3a",
    "TICKERS": "tickers",
    "ACTIONS": "actions",
    "SP500": "sp500",
}

#: 이벤트 테이블의 히스토리 시작점. 무필터 요청은 `from` 이 없으면 **최신 N행**을
#: 돌려주므로(함정 4번), 전량 수집에는 항상 이 값을 넘긴다. 2026-08-11 실측:
#: from 을 주면 무필터에서도 sort=date.asc 가 정상 동작한다.
_EVENT_EPOCH = "1990-01-01"

#: 직판 윈도잉 페이지네이션의 정렬/커서 기준 날짜 컬럼.
#: 직판 API 는 모든 테이블의 기준 날짜 컬럼명을 'date' 로 통일했다
#: (SF1 의 datekey, SF2 의 filingdate, SF3A 의 calendardate 가 전부 date).
_DIRECT_PAGE_COL: dict[str, str | None] = {
    "SF1": "date",
    "SEP": "date",
    "DAILY": "date",
    "SF2": "date",
    "SF3A": "date",
    "TICKERS": None,  # 소형 테이블 — 단일 요청
    "ACTIONS": "date",
    "SP500": "date",
}

#: 직판 응답의 'date' → NDL/스토어 표준 컬럼명 복원 (실응답으로 검증)
_DIRECT_RENAME: dict[str, dict[str, str]] = {
    "SF1": {"date": "datekey"},
    "SF2": {"date": "filingdate"},
    "SF3A": {"date": "calendardate"},
}

#: 같은 통일이 **벌크 CSV 에도 왔다** (2026-08-25 실측). 8/12 자 파일과 8/25 자
#: 파일의 헤더를 대조하면 fundamentals 는 `datekey` → `date`, insiders 는
#: `filingdate` → `date` 다. 나머지 6개 테이블은 변화 없다. 값 자체는 그대로다
#: (KTII reportperiod=2010-01-02 → 2010-03-15, 양쪽 동일) — 순수 개명이다.
#:
#: 이걸 안 맞추면 `validate_pit_frame` 이 "PIT 계약 위반: 'datekey' 컬럼 누락"
#: 으로 빌드를 세운다. **게이트가 제대로 막은 것이지 게이트의 잘못이 아니다** —
#: PIT 컬럼은 look-ahead 를 막는 근거 자체라 없으면 적재해선 안 된다.
_CSV_PIT_RENAME: dict[str, dict[str, str]] = {
    "fundamentals": {"date": "datekey"},
    "insiders": {"date": "filingdate"},
}


def _restore_pit_column(df: pd.DataFrame, kind: str) -> pd.DataFrame:
    """벌크 CSV 의 통일된 'date' 를 스토어 표준 PIT 컬럼명으로 되돌린다.

    **목적지 컬럼이 이미 있으면 건드리지 않는다** — 예전 형식(datekey 를 그대로
    가진 파일)도 계속 읽혀야 한다. 손으로 받아둔 과거 벌크가 그 형식이다.

    Args:
        df: 벌크 CSV 청크.
        kind: CSV 종류 (`fundamentals`·`insiders` 만 리네임 대상).

    Returns:
        PIT 컬럼명을 되돌린 프레임. 대상이 아니면 입력 그대로.
    """
    mapping = _CSV_PIT_RENAME.get(kind)
    if not mapping:
        return df
    rename = {
        src: dst for src, dst in mapping.items() if src in df.columns and dst not in df.columns
    }
    return df.rename(columns=rename) if rename else df


#: 테이블별 티커 청크 크기 — 요청당 행수를 페이지 한도 아래로 유지하되,
#: 벤더 리밋(`MAX_TICKERS_PER_REQUEST`)을 넘지 않는다.
#: (SEP 는 티커당 5년 ≈ 1,260행이므로 5개씩)
_DIRECT_CHUNK = {"SEP": 5, "DAILY": 5, "SF1": 30, "SF3A": 30, "SF2": 30, "TICKERS": 30}

#: 13F 집계(SF3A) 벤더 컬럼 → 표준 필드
_SF3A_RENAME = {"shrunits": "inst_shares", "shrholders": "inst_holders"}


#: 벌크 CSV 를 읽는 청크 행수. 모듈 상수로 둔 건 테스트가 작게 바꿔서 청크
#: 경계를 일부러 만들 수 있게 하기 위해서다 (내부자 분기 합계 경계 검증).
_CSV_CHUNK_ROWS = 200_000

#: pandas 2.x `read_csv` 의 기본 결측 문자열 (`pandas._libs.parsers.STR_NA_VALUES`).
#: 비공개 모듈을 import 하지 않으려고 옮겨 적었다. 티커 열에는 쓰지 않는다 —
#: "NA"·"NULL" 은 실제 티커일 수 있다 (리뷰 SH-7, `_read_csv_chunks`).
_DEFAULT_NA_STRINGS = (
    "",
    "#N/A",
    "#N/A N/A",
    "#NA",
    "-1.#IND",
    "-1.#QNAN",
    "-NaN",
    "-nan",
    "1.#IND",
    "1.#QNAN",
    "<NA>",
    "N/A",
    "NA",
    "NULL",
    "NaN",
    "None",
    "n/a",
    "nan",
    "null",
)

#: 직판 SF2 페이지를 합칠 때 쓰는 임시 컬럼 — 같은 내용의 줄이 그 페이지에서 몇 번째인가.
_OCCURRENCE_COL = "__occurrence"


def _ticker_param(tickers: list[str] | None) -> dict[str, str]:
    """티커 목록을 NDL 쿼리 파라미터로 바꾼다.

    NDL 경로 전용 — 직판은 청크 단위로 ticker 를 직접 세팅한다. 길이 상한은
    `_ndl_ticker_groups` 가 먼저 맞춘다.

    Args:
        tickers: 티커 목록. None 이거나 비었으면 필터 없음.

    Returns:
        `{"ticker": "A,B,..."}`, 티커가 없으면 빈 dict.
    """
    return {"ticker": ",".join(tickers)} if tickers else {}


def _ndl_ticker_groups(tickers: list[str] | None) -> list[list[str] | None]:
    """NDL 요청의 티커 묶음 — 쉼표로 이은 길이가 `NDL_TICKER_PARAM_MAX_CHARS` 를 넘지 않게.

    NDL 은 티커 목록 전체를 쿼리 값 하나로 받는다. 유니버스 전체(수천 종목)를 한 값으로
    보내면 URL 길이 상한을 넘어 요청 자체가 거부된다 (리뷰 SH-14).

    Args:
        tickers: 티커 목록. None 이거나 비었으면 무필터 한 묶음([None]).

    Returns:
        티커 묶음 목록. 각 묶음의 `",".join` 길이는 상한 이하다 (티커 하나가 상한보다
        길면 그 티커만 담은 묶음이 된다).
    """
    if not tickers:
        return [None]
    groups: list[list[str] | None] = []
    current: list[str] = []
    length = 0
    for ticker in tickers:
        extra = len(ticker) + (1 if current else 0)
        if current and length + extra > NDL_TICKER_PARAM_MAX_CHARS:
            groups.append(current)
            current, extra, length = [], len(ticker), 0
        current.append(ticker)
        length += extra
    groups.append(current)
    return groups


def _read_csv_chunks(path: str | Path) -> Iterator[pd.DataFrame]:
    """벌크 CSV 를 `_CSV_CHUNK_ROWS` 행씩 읽는다. 티커 열의 "NA"·"NULL" 을 결측으로 바꾸지 않는다.

    `pd.read_csv` 는 기본값으로 "NA"·"NULL"·"None" 같은 문자열을 NaN 으로 읽는다. 티커가
    그 문자열인 종목은 키 결측이 되어 스토어·집계에서 원인 없이 사라진다 (리뷰 SH-7).
    헤더를 먼저 읽어 티커 열만 빈 칸을 결측으로 보고, 나머지 열은 pandas 기본값을 그대로 쓴다.

    Args:
        path: 벌크 CSV 경로 (zip/gz 가능 — pandas 가 확장자로 처리한다).

    Yields:
        CSV 청크.
    """
    header = pd.read_csv(path, nrows=0).columns
    na_values: dict[str, list[str]] = {
        col: list(_DEFAULT_NA_STRINGS) if col != "ticker" else [""] for col in header
    }
    yield from pd.read_csv(
        path, chunksize=_CSV_CHUNK_ROWS, keep_default_na=False, na_values=na_values
    )


class SharadarProvider:
    """Sharadar 어댑터 — 직판 REST(기본) 또는 NDL 폴백, 벌크 CSV 적재.

    Attributes:
        name: 벤더 이름 (`"sharadar"`).
        api: `"direct"` 또는 `"ndl"`.
        api_key: API 키.
        page_size: 요청당 행 한도.
        chunk_size: 전 테이블 공통 티커 청크 크기 덮어쓰기. None 이면 `_DIRECT_CHUNK`.
    """

    name = "sharadar"

    def __init__(
        self,
        api_key: str | None = None,
        get_json: Callable[[str, dict], dict] | None = None,
        page_size: int = SHARADAR_PAGE_LIMIT,
        api: str = "direct",
        chunk_size: int | None = None,
    ) -> None:
        """어댑터를 만든다.

        Args:
            api_key: 미지정(또는 빈 값)이면 `Settings.from_env()` 가 환경변수
                (`SHARADAR_API_KEY`, 없으면 `NASDAQ_DATA_LINK_API_KEY`)에서 읽는다.
            get_json: HTTP GET 주입 지점 — 테스트에서 가짜 응답으로 대체.
                None 이면 `_default_get_json`.
            page_size: datatables API 페이지 크기 (최대 `SHARADAR_PAGE_LIMIT` = 10,000).
            api: "direct" (sharadar.com, 기본) 또는 "ndl" (Nasdaq Data Link 폴백)
            chunk_size: 티커 청크 크기를 전 테이블 공통으로 덮어쓴다.
                기본값(`_DIRECT_CHUNK`)은 **5년 히스토리 기준**이라, 풀
                히스토리를 받으면 티커당 행수가 늘어 청크를 줄여야 한다.

        Raises:
            ValueError: `api` 가 "direct"·"ndl" 이 아니거나, `page_size` 가 1 미만이거나
                벤더 상한(`SHARADAR_PAGE_LIMIT`)을 넘을 때.
        """
        if api not in ("direct", "ndl"):
            raise ValueError(f"api 는 'direct' 또는 'ndl' 이어야 합니다: {api!r}")
        # 상한보다 큰 limit 를 보내도 응답은 상한까지만 온다. 그러면 모든 페이지가 '짧은
        # 페이지'로 보여 첫 페이지 뒤에 조용히 끝나고, TICKERS 절단 검사도 꺼진다 (리뷰 SH-5).
        if not 1 <= page_size <= SHARADAR_PAGE_LIMIT:
            raise ValueError(
                f"page_size 는 1 이상 {SHARADAR_PAGE_LIMIT} 이하여야 합니다: {page_size} — "
                "벤더 상한보다 크면 응답이 한도를 채웠는지 판정할 수 없습니다"
            )
        self.api = api
        self.api_key = api_key or Settings.from_env().sharadar_api_key.reveal()
        self._get_json = get_json or _default_get_json
        self.page_size = page_size
        self.chunk_size = chunk_size

    # ------------------------------------------------------------------ API
    def fundamentals(
        self, since: str | None = None, tickers: list[str] | None = None
    ) -> Iterator[pd.DataFrame]:
        """SF1 분기 재무 (as-reported `ARQ`) → 정규화 + PIT 검증.

        PIT 위반 행은 벌크 CSV 경로와 같은 정책으로 다룬다 — 누적 1% 이하면 경고와 함께
        버리고, 넘으면 멈춘다 (`drop_pit_violations`, 리뷰 PV-3·SH-11).

        Args:
            since: 이 날짜(YYYY-MM-DD) 이후 갱신(`lastupdated`)분만. None 이면 전량.
            tickers: 대상 티커. None 이면 무필터.

        Yields:
            정규화되고 PIT 위반 행이 빠진 뒤 `validate_pit_frame` 을 통과한 분기 재무 청크.

        Raises:
            ValueError: 누적 PIT 위반이 1% 를 넘을 때.
        """
        params: dict[str, str] = {"dimension": DEFAULT_DIMENSION}
        if since:
            params["lastupdated.gte"] = since
        tally = PitViolationTally()
        for chunk in self._paginate("SF1", params, tickers):
            frame = drop_pit_violations(normalize_columns(chunk, "sharadar"), tally=tally)
            validate_pit_frame(frame)
            yield frame

    def prices(
        self, since: str | None = None, tickers: list[str] | None = None
    ) -> Iterator[pd.DataFrame]:
        """SEP 일별 가격 → 정규화. 원시 close 를 버리고 closeadj 를 `close` 로 쓴다.

        Args:
            since: 이 날짜(YYYY-MM-DD) 이후 갱신(`lastupdated`)분만. None 이면 전량.
            tickers: 대상 티커. None 이면 무필터.

        Yields:
            정규화된 일별 가격 청크.
        """
        params: dict[str, str] = {}
        if since:
            params["lastupdated.gte"] = since
        for chunk in self._paginate("SEP", params, tickers):
            yield normalize_columns(_drop_raw_close(chunk), "sharadar")

    def daily_metrics(
        self, since: str | None = None, tickers: list[str] | None = None
    ) -> Iterator[pd.DataFrame]:
        """DAILY 테이블 — 일별 marketcap/ev.

        ⚠️ DAILY 의 marketcap/ev 는 **백만 달러 단위**다 (SF1 은 달러 단위 —
        실응답으로 확인: AAPL 4,428,166.1 vs 4,508,288,143,800). 달러로
        환산하지 않으면 PER 등 배수가 10⁶배 틀어지므로 여기서 통일한다.

        Args:
            since: 이 날짜(YYYY-MM-DD) 이후 갱신(`lastupdated`)분만. None 이면 전량.
            tickers: 대상 티커. None 이면 무필터.

        Yields:
            정규화된 청크. `mcap`·`ev` 는 달러 단위로 환산돼 있다.
        """
        params: dict[str, str] = {}
        if since:
            params["lastupdated.gte"] = since
        for chunk in self._paginate("DAILY", params, tickers):
            frame = normalize_columns(chunk, "sharadar")
            for col in ("mcap", "ev"):
                if col in frame.columns:
                    frame[col] = pd.to_numeric(frame[col], errors="coerce") * 1e6
            yield frame

    def institutions(
        self, since: str | None = None, tickers: list[str] | None = None
    ) -> Iterator[pd.DataFrame]:
        """SF3A (13F 티커별 집계).

        SF3 에는 공시일 컬럼이 없다 — 분기말 + 45일 (법정 기한) 로 보정한다.
        실제 공시일보다 보수적(늦은) 가정이므로 look-ahead 방향으로는 안전하다.

        Args:
            since: 이 분기말(`calendardate`, YYYY-MM-DD) 이후만. None 이면 전량.
            tickers: 대상 티커. None 이면 무필터.

        Yields:
            inst_shares·inst_holders 와 datekey(분기말 + 45일)를 단 청크.
        """
        params: dict[str, str] = {}
        if since:
            params["calendardate.gte"] = since
        for chunk in self._paginate("SF3A", params, tickers):
            frame = chunk.rename(columns=_SF3A_RENAME)
            frame["datekey"] = pd.to_datetime(frame["calendardate"]) + pd.Timedelta(
                days=FILING_LAG_13F_DAYS
            )
            validate_pit_frame(frame)
            yield frame

    def insiders(
        self, since: str | None = None, tickers: list[str] | None = None
    ) -> Iterator[pd.DataFrame]:
        """SF2 (Form 4) → 분기 집계.

        거래 단위 데이터를 (ticker, 분기) 순매수 주식수로 합산한다.
        datekey = 분기말 + 3일 — 개별 신고는 분기 중에 도착하지만
        '분기 합계'는 분기가 끝나기 전엔 확정값이 아니다 (신고가 더 올 수 있음).
        Form 4 마감이 거래 후 2영업일이므로 +3일이면 전량 수집이 보장된다.

        **페이지마다 집계하지 않는다.** (ticker, 분기)가 페이지 경계에 걸리면
        페이지별 부분합이 나오고, 스토어는 최초 우선 업서트라 첫 부분합만 남긴다.
        직판 마칭은 경계 날짜 행을 다시 받으므로 그 행이 두 번 더해지기도 한다.
        그래서 직판은 티커 그룹(서로 겹치지 않음) 단위로 원시 페이지를 모아 경계 중복을
        지운 뒤(`_merge_overlapping_pages`) 한 번 집계한다 (CLAUDE.md §1). NDL 커서 페이지는
        서로 겹치지 않으므로 페이지별 부분합을 모아 한 번 합친다 — 전 유니버스 원시
        행을 메모리에 들고 있지 않는다 (리뷰 SH-9).

        **`since` 는 그 분기의 첫날로 내린다** (리뷰 SH-4). 분기 중간부터 받으면 이미 끝난
        분기를 `since` 이후 신고만으로 합산해 넣고, 최초 우선 업서트가 그 부분합을
        영구히 고정한다.

        Args:
            since: 이 공시일(`filingdate`, YYYY-MM-DD) 이후만. 그 분기의 첫날로 내려서
                요청한다. None 이면 전량.
            tickers: 대상 티커. None 이면 무필터.

        Yields:
            티커 그룹 하나(NDL 은 전체 하나)의 (ticker, calendardate, datekey,
            insider_net_shares) 집계.
        """
        params: dict[str, str] = {}
        if since:
            start = str(pd.Timestamp(since).to_period("Q").start_time.date())
            if start != since:
                logger.info("SF2 since %s → 분기 첫날 %s 로 내림 (분기 부분합 방지)", since, start)
            params["filingdate.gte"] = start
        if self.api == "ndl":
            parts: list[pd.DataFrame] = []
            dropped = 0
            for page in self._paginate("SF2", params, tickers):
                part, missing = _insider_partial_sums(page)
                parts.append(part)
                dropped += missing
            if parts:
                yield _finalize_insiders(parts, dropped)
            return
        for group in self._ticker_groups("SF2", tickers):
            pages = list(self._paginate("SF2", params, group))
            if not pages:
                continue
            yield _aggregate_insiders(_merge_overlapping_pages(pages))

    def actions(self, since: str | None = None) -> Iterator[pd.DataFrame]:
        """기업 액션 — split / dividend / listed / delisted / spinoff (2026-08-11 실측).

        폐지일(delisted)이 **시점별 유니버스**의 근거이고, split 의 `value` 가
        수정주가 소급 재조정의 독립 검증 수단이다. 티커 필터 없이 전량을 받되
        `from` 을 반드시 넘긴다 — 없으면 최신 N행만 온다.

        Args:
            since: 시작 날짜(YYYY-MM-DD). None 이면 `_EVENT_EPOCH`(1990-01-01).

        Yields:
            벤더 컬럼명 그대로인 액션 청크.
        """
        yield from self._paginate("ACTIONS", {"from": since or _EVENT_EPOCH})

    def sp500(self, since: str | None = None) -> Iterator[pd.DataFrame]:
        """S&P500 구성종목 이력 — current / historical / added / removed (실측).

        `historical` 은 과거 시점의 구성종목 스냅샷이다. 2012-12-31 조회에
        YHOO 가 들어 있는 것을 확인했다 — 즉 편출 종목이 보존돼 있고,
        '당시 지수 편입 종목' 유니버스를 재구성할 수 있다.

        Args:
            since: 시작 날짜(YYYY-MM-DD). None 이면 `_EVENT_EPOCH`(1990-01-01).

        Yields:
            벤더 컬럼명 그대로인 구성종목 이력 청크.
        """
        yield from self._paginate("SP500", {"from": since or _EVENT_EPOCH})

    def tickers(self, tickers: list[str] | None = None) -> pd.DataFrame:
        """TICKERS 메타 → 정규화. `isdelisted` 는 `is_delisted` 로 바꾼다.

        Args:
            tickers: 대상 티커. None 이면 무필터.

        Returns:
            정규화된 티커 메타 프레임. 받은 것이 없으면 빈 프레임.
        """
        # NDL 은 table=SF1 필터가 필요하지만, 직판은 이 필터에 빈 결과를
        # 반환한다 (table 컬럼 값 체계가 다름 — 실적재에서 확인)
        params: dict[str, str] = {}
        if self.api == "ndl":
            params["table"] = "SF1"
        frames = list(self._paginate("TICKERS", params, tickers))
        if not frames:
            return pd.DataFrame()
        raw = pd.concat(frames, ignore_index=True)
        out = normalize_columns(raw, "sharadar")
        if "isdelisted" in out.columns and "is_delisted" not in out.columns:
            out = out.rename(columns={"isdelisted": "is_delisted"})
        return out

    def accessible_tickers(self) -> list[str]:
        """이 API 키로 실제 재무 데이터가 조회되는 티커 목록.

        구독 티어마다 유니버스가 다르므로(무료 = S&P500 현재 구성종목) 하드코딩
        대신 최근 분기 재무를 조회해 알아낸다.

        ⚠️ **생존편향 있음 — 유니버스 확정용으로 쓰면 안 된다.**
        최근 4개 분기 SF1 을 훑는 방식이라 상장폐지 종목은 원리적으로 잡히지
        않는다. 유료 플랜은 폐지 종목을 포함하므로(2026-08 벤더 확인), 이
        목록으로 적재하면 폐지 종목을 돈 주고 받아놓고 버리게 된다.
        전체 유니버스는 TICKERS 벌크 CSV 로 확정하라.

        직판 전용이다. NDL 에서 같은 조회(`datekey` 범위 필터)가 되는지는 실측 기록이
        없어(CLAUDE.md §4) 흉내 내지 않고 거부한다 — 예전에는 `api="ndl"` 이어도 직판
        URL 로 NDL 키를 보냈다 (리뷰 SH-14).

        Returns:
            정렬된 티커 목록. 최근 분기부터 최대 4개 분기를 거슬러 가며 처음 찾은 분기의 것.

        Raises:
            ValueError: `api` 가 "ndl" 일 때.
        """
        if self.api != "direct":
            raise ValueError(
                "accessible_tickers 는 직판(api='direct') 전용입니다 — NDL 에서는 "
                "--tickers 또는 --universe store 로 유니버스를 명시하세요"
            )
        found: set[str] = set()
        for quarter_back in range(4):
            end = pd.Timestamp.today().normalize() - pd.DateOffset(months=3 * quarter_back)
            params = {"dimension": DEFAULT_DIMENSION, "fields": "ticker,calendardate"}
            params["from"] = str((end - pd.DateOffset(months=4)).date())
            for chunk in self._march_forward(
                _DIRECT_URL.format(table=_DIRECT_TABLES["SF1"]), params, "date"
            ):
                found.update(chunk["ticker"].astype(str))
            if found:
                break
        return sorted(found)

    # ------------------------------------------------------------------ CSV
    def load_csv(self, path: str | Path, kind: str) -> Iterator[pd.DataFrame]:
        """벌크 CSV 적재 (kind: fundamentals | prices | institutions | insiders).

        압축(zip/gz) 그대로 지원 — pandas 가 확장자로 처리한다.

        Args:
            path: 벌크 CSV 경로 (zip/gz 가능).
            kind: fundamentals·prices·institutions·insiders·actions·sp500·tickers·daily
                중 하나.

        Yields:
            종류별로 정규화된 청크. insiders 는 파일 전체를 한 번에 집계해 하나만 낸다.

        Raises:
            ValueError: 알 수 없는 `kind` 일 때, fundamentals 의 PIT 위반이 파일 누적 1% 를
                넘을 때.
        """
        # PIT 위반 1% 판정은 청크가 아니라 파일 누적으로 한다 (리뷰 SH-11)
        tally = PitViolationTally()
        readers: dict[str, Callable[[pd.DataFrame], Iterator[pd.DataFrame]]] = {
            "fundamentals": lambda df: iter([_csv_fundamentals(df, tally=tally)]),
            "prices": lambda df: iter([normalize_columns(_drop_raw_close(df), "sharadar")]),
            "institutions": lambda df: iter([_csv_institutions(df)]),
            # insiders 는 청크별로 내보내면 안 된다 — 아래 `_load_insiders_csv` 가 맡는다
            "insiders": lambda df: iter([_aggregate_insiders(df)]),
            # 이벤트 테이블은 벤더 컬럼명이 이미 표준형이라 그대로 통과시킨다
            "actions": lambda df: iter([df]),
            "sp500": lambda df: iter([df]),
            "tickers": lambda df: iter([_csv_tickers(df)]),
            "daily": lambda df: iter([_csv_daily(df)]),
        }
        if kind not in readers:
            raise ValueError(f"알 수 없는 CSV 종류 '{kind}'. 지원: {sorted(readers)}")
        if kind == "insiders":
            yield from _load_insiders_csv(path)
            return
        for chunk in _read_csv_chunks(path):
            yield from readers[kind](_restore_pit_column(chunk, kind))

    # ------------------------------------------------------------------ 내부
    def _paginate(
        self, table: str, params: dict, tickers: list[str] | None = None
    ) -> Iterator[pd.DataFrame]:
        """`self.api` 에 따라 직판 또는 NDL 페이지네이션으로 보낸다.

        NDL 은 티커 목록을 URL 길이 상한 안의 묶음(`_ndl_ticker_groups`)으로 나눠 보낸다.

        Args:
            table: NDL 테이블 코드 (SF1·SEP·DAILY 등).
            params: 쿼리 파라미터.
            tickers: 대상 티커. None 이면 무필터.

        Yields:
            벤더 응답 페이지 하나씩.
        """
        if self.api == "direct":
            yield from self._paginate_direct(table, params, tickers)
            return
        for group in _ndl_ticker_groups(tickers):
            yield from self._paginate_ndl(table, {**params, **_ticker_param(group)})

    def _ticker_groups(self, table: str, tickers: list[str] | None) -> list[list[str] | None]:
        """직판 요청의 티커 청크. 티커가 없으면 무필터 한 묶음([None]).

        Args:
            table: NDL 테이블 코드. 테이블별 기본 청크 크기를 고른다.
            tickers: 대상 티커. None 이거나 비었으면 무필터.

        Returns:
            티커 청크 목록. 각 청크는 `MAX_TICKERS_PER_REQUEST` 를 넘지 않는다.
        """
        if not tickers:
            return [None]
        # 벤더 하드 리밋을 넘는 값은 조용히 400 이 되므로 여기서 자른다
        default = _DIRECT_CHUNK.get(table, MAX_TICKERS_PER_REQUEST)
        size = min(self.chunk_size or default, MAX_TICKERS_PER_REQUEST)
        return [tickers[i : i + size] for i in range(0, len(tickers), size)]

    def _paginate_direct(
        self, table: str, params: dict, tickers: list[str] | None = None
    ) -> Iterator[pd.DataFrame]:
        """티커 청크 × 날짜 전진 마칭(과거 → 최신) — 전 기간 수집을 보장한다.

        Args:
            table: NDL 테이블 코드. 직판 슬러그·기준 날짜 컬럼·리네임을 고른다.
            params: 쿼리 파라미터. 청크마다 복사해 `ticker` 를 더한다.
            tickers: 대상 티커. None 이면 무필터.

        Yields:
            `_DIRECT_RENAME` 으로 PIT 컬럼명을 되돌린 페이지.

        Raises:
            ValueError: 날짜 커서가 있는 테이블을 티커 필터도 `from` 도 없이 요청할 때.
                직판은 그 요청에 **가장 최근 N행**만 돌려주므로(04-data-contract §3) 이전
                히스토리가 오류 없이 빠진다 (리뷰 SH-6). 예전에는 CLI 만 이 경로를 막았다.
        """
        slug = _DIRECT_TABLES.get(table, table.lower())
        url = _DIRECT_URL.format(table=slug)
        date_col = _DIRECT_PAGE_COL.get(table)
        rename = _DIRECT_RENAME.get(table, {})

        for group in self._ticker_groups(table, tickers):
            query = dict(params)
            if group:
                query["ticker"] = ",".join(group)
            elif date_col is not None and "from" not in query:
                raise ValueError(
                    f"{table}: 직판 무필터 요청은 `from` 없이는 가장 최근 "
                    f"{self.page_size}행만 돌려줍니다 — 티커 목록을 넘기세요"
                )
            for frame in self._march_forward(url, query, date_col, table):
                yield frame.rename(columns=rename)

    def _march_forward(
        self, url: str, params: dict, date_col: str | None, table: str = "?"
    ) -> Iterator[pd.DataFrame]:
        """과거 → 최신 방향 페이지네이션.

        ticker 필터가 걸린 요청에서 `sort=date.asc` 는 선택까지 지배하므로
        첫 페이지가 가장 오래된 구간이다. 페이지가 한도만큼 차면 그 페이지의
        마지막 날짜부터 다음 페이지를 이어받는다 (경계 날짜가 페이지 중간에서
        잘릴 수 있어 +1일 하지 않고 같은 날짜부터 다시 받는다 — 중복은
        스토어가 멱등 처리).

        Args:
            url: 직판 테이블 URL (쿼리스트링 없음).
            params: 쿼리 파라미터. `from` 이 있으면 꺼내(pop) 시작 날짜로 쓴다.
            date_col: 정렬·전진 기준 날짜 컬럼. None 이면 단일 요청 테이블.
            table: 오류 메시지용 테이블 이름.

        Yields:
            응답 페이지 하나씩. 빈 응답이 오면 끝난다.

        Raises:
            TruncatedDataError: 날짜 커서 없는 테이블이 한도를 채웠을 때, 한 날짜의 행수가
                한도를 넘어 전진할 수 없을 때, 페이지 상한에 닿았을 때.
        """
        from_date: str | None = params.pop("from", None)
        for _ in range(MAX_PAGES_PER_QUERY):  # 무한루프 방지
            query = {
                **params,
                "api_key": self.api_key,
                "format": "json",
                "limit": self.page_size,
            }
            if date_col:
                query["sort"] = f"{date_col}.asc"
                if from_date:
                    query["from"] = from_date
            frame = _parse_direct_payload(self._fetch(url, query))
            if frame.empty:
                return
            yield frame
            if date_col is None:
                # 커서가 없어 이어받을 수단이 없다. 한도만큼 찼다면 뒷부분이
                # 있는지조차 확인할 수 없으므로 절단으로 간주한다 —
                # 유료 플랜의 TICKERS(폐지 포함 ~18,000종목)가 여기 걸린다.
                if len(frame) >= self.page_size:
                    raise TruncatedDataError(
                        f"{table} 는 날짜 커서가 없어 단일 요청으로 받는데 응답이 "
                        f"한도({self.page_size})를 채웠습니다 — 전량이 아닐 수 "
                        f"있습니다. page_size 를 올리거나 티커 청크로 나눠 요청하세요."
                    )
                return
            if len(frame) < self.page_size:
                return
            newest = str(pd.to_datetime(frame[date_col]).max().date())
            if newest == from_date:
                # 한 날짜의 행수가 페이지 한도를 넘어 전진이 불가능하다.
                # 여기서 멈추면 newest 이후 구간이 통째로 누락된다.
                raise TruncatedDataError(
                    f"페이지 전진 불가 — {newest} 하루 행수가 한도({self.page_size})를 "
                    f"넘어 이후 구간을 받을 수 없습니다. 티커 청크를 줄이세요 "
                    f"(대상: {params.get('ticker', '<no ticker>')})"
                )
            from_date = newest
        raise TruncatedDataError(
            f"페이지 상한({MAX_PAGES_PER_QUERY}) 도달 — {from_date} 이후 구간이 누락됐습니다. "
            f"티커 청크를 줄이거나 기간을 나눠 요청하세요 (대상: {params})"
        )

    def _paginate_ndl(self, table: str, params: dict) -> Iterator[pd.DataFrame]:
        """Nasdaq Data Link datatables — 커서 페이지네이션 (폴백 경로).

        Args:
            table: NDL 테이블 코드.
            params: 쿼리 파라미터 (티커 필터 포함).

        Yields:
            행이 있는 페이지 하나씩. `next_cursor_id` 가 없으면 끝난다.

        Raises:
            ValueError: 응답이 dict(datatable 래퍼)가 아닐 때.
            TruncatedDataError: 이미 받은 커서가 다시 오거나 페이지 상한
                (`MAX_NDL_PAGES_PER_QUERY`)에 닿았을 때 (리뷰 A 3-3). 예전에는 상한 없는
                `while True` 라 벤더 커서가 되풀이되면 끝나지 않았다.
        """
        cursor: str | None = None
        seen: set[str] = set()
        for _ in range(MAX_NDL_PAGES_PER_QUERY):
            query = {
                **params,
                "api_key": self.api_key,
                "qopts.per_page": self.page_size,
            }
            if cursor:
                query["qopts.cursor_id"] = cursor
            payload = self._fetch(_NDL_URL.format(table=table), query)
            if not isinstance(payload, dict):
                raise ValueError("NDL 응답은 dict 여야 합니다 (datatable 래퍼)")
            dt = payload.get("datatable", {})
            columns = [c["name"] for c in dt.get("columns", [])]
            rows = dt.get("data", [])
            if rows:
                yield pd.DataFrame(rows, columns=columns)
            cursor = payload.get("meta", {}).get("next_cursor_id")
            if not cursor:
                return
            if cursor in seen:
                raise TruncatedDataError(
                    f"NDL {table}: 커서 {cursor!r} 가 다시 왔습니다 — 페이지네이션이 되풀이돼 "
                    f"이후 구간을 받을 수 없습니다 (대상: {params.get('ticker', '<no ticker>')})"
                )
            seen.add(cursor)
        raise TruncatedDataError(
            f"NDL {table}: 페이지 상한({MAX_NDL_PAGES_PER_QUERY}) 도달 — 이후 구간이 "
            "누락됐습니다. 티커를 나누거나 기간을 나눠 요청하세요"
        )

    @retry(
        retry=retry_if_exception_type(TransientAPIError),
        wait=wait_exponential(multiplier=RETRY_BACKOFF_MULTIPLIER, max=RETRY_BACKOFF_MAX_S),
        stop=stop_after_attempt(RETRY_MAX_ATTEMPTS),
        # 재시도가 일어났는지 로그로 남긴다 (리뷰 SH-15). 메시지에는 키 없는 예외 문자열만 실린다
        before_sleep=before_sleep_log(logger, logging.WARNING),
        reraise=True,
    )
    def _fetch(self, url: str, params: dict) -> dict | list:
        """주입된 GET 으로 JSON 을 받는다. `TransientAPIError` 는 최대 5회 지수 백오프 재시도.

        Args:
            url: 쿼리스트링 없는 기본 URL.
            params: 쿼리 파라미터 (api_key 포함).

        Returns:
            해석된 JSON 응답 (dict 또는 list).
        """
        payload: dict | list = self._get_json(url, params)
        return payload


def _parse_direct_payload(payload: dict | list) -> pd.DataFrame:
    """직판 JSON 응답 → DataFrame.

    문서에 응답 스키마가 명시돼 있지 않아 두 관례를 모두 받는다:
    레코드 배열([{...}, ...]) 또는 {columns: [...], data: [[...]]}.

    Args:
        payload: 직판 응답 JSON.

    Returns:
        응답 행을 담은 프레임.

    Raises:
        ValueError: 두 관례 어느 쪽도 아닌 형식일 때.
    """
    if isinstance(payload, list):
        return pd.DataFrame(payload)
    if "data" in payload:
        columns = payload.get("columns")
        names = [c["name"] if isinstance(c, dict) else c for c in columns] if columns else None
        return pd.DataFrame(payload["data"], columns=names)
    raise ValueError(f"해석할 수 없는 직판 응답 형식: {type(payload).__name__}")


def _default_get_json(url: str, params: dict) -> dict | list:
    """HTTP GET → JSON. 오류 메시지에 쿼리스트링(api_key)을 절대 담지 않는다.

    requests 의 HTTPError·ConnectionError·Timeout 문자열은 키가 든 전체 URL 을
    담고, CLI 는 예외를 잡지 않아 트레이스백이 터미널·Airflow 로그에 그대로
    남는다. 그래서 `url`(쿼리 없는 기본 URL)만 남기고 `from None` 으로 원인
    체인을 끊는다. `resp.url` 도 키를 담으므로 쓰지 않는다.

    키는 여전히 쿼리스트링으로 간다 (헤더 인증을 벤더가 받는지 실측 기록이 없다, CLAUDE.md §4).
    루트 로깅을 DEBUG 로 내리면 `urllib3` 가 요청 경로(키 포함)를 DEBUG 로 남기므로, 요청 전에
    `urllib3` 로거를 INFO 이상으로 묶는다 (`_cap_urllib3_logging`, 리뷰 SH-12).

    잘못된 URL·스킴처럼 다시 보내도 같은 결과인 요청 오류는 재시도하지 않는다
    (`APIRequestError`). 예전에는 `RequestException` 전부를 일시 오류로 보고 5회 재시도했다.

    Args:
        url: 쿼리스트링 없는 기본 URL. 오류 메시지에는 이것만 담는다.
        params: 쿼리 파라미터 (api_key 포함).

    Returns:
        해석된 JSON 응답 (dict 또는 list).

    Raises:
        TransientAPIError: 연결 오류·타임아웃, HTTP 429/5xx, JSON 해석 실패 (재시도 대상).
        APIRequestError: 잘못된 URL·스킴·헤더 (재시도하지 않는다).
        APIHTTPError: 429 를 뺀 HTTP 4xx.
    """
    import requests

    _cap_urllib3_logging()
    permanent = (
        requests.exceptions.InvalidURL,
        requests.exceptions.InvalidSchema,
        requests.exceptions.MissingSchema,
        requests.exceptions.InvalidHeader,
        requests.exceptions.URLRequired,
    )
    try:
        resp = requests.get(url, params=params, timeout=HTTP_TIMEOUT_S)
    except permanent as exc:
        raise APIRequestError(f"{type(exc).__name__}: {url}") from None
    except requests.RequestException as exc:
        raise TransientAPIError(f"{type(exc).__name__}: {url}") from None
    if resp.status_code == 429 or resp.status_code >= 500:
        raise TransientAPIError(f"HTTP {resp.status_code}: {url}")
    if resp.status_code >= 400:
        raise APIHTTPError(f"HTTP {resp.status_code} {resp.reason}: {url}")
    try:
        payload: dict | list = resp.json()
    except ValueError:  # JSONDecodeError 포함 — 잘린 본문은 다시 받으면 된다
        raise TransientAPIError(f"응답 JSON 해석 실패 (잘린 본문?): {url}") from None
    return payload


def _cap_urllib3_logging() -> None:
    """`urllib3` 로거의 실효 레벨이 INFO 보다 낮으면 INFO 로 올린다.

    `urllib3.connectionpool` 은 요청마다 쿼리스트링이 붙은 경로를 DEBUG 로 남긴다. 키가
    쿼리스트링에 있으므로, 사용자가 루트 로깅을 DEBUG 로 내리면 키가 로그 파일·Airflow
    로그로 샌다. 그 레코드만 막고 INFO 이상(경고·오류)은 그대로 둔다.
    """
    urllib3_logger = logging.getLogger("urllib3")
    if urllib3_logger.getEffectiveLevel() < logging.INFO:
        urllib3_logger.setLevel(logging.INFO)


def _drop_raw_close(df: pd.DataFrame) -> pd.DataFrame:
    """closeadj 가 있으면 원시 close 컬럼을 버린다.

    SEP 에는 close(원시)와 closeadj 가 공존한다. normalize 가 closeadj→close 로
    바꾸면 컬럼명이 중복되므로, 표준 스키마에 없는 원시 close 를 먼저 버린다.

    Args:
        df: SEP 프레임 (벤더 컬럼명).

    Returns:
        원시 close 를 뺀 프레임. closeadj 와 close 가 함께 있지 않으면 입력 그대로.
    """
    if "closeadj" in df.columns and "close" in df.columns:
        return df.drop(columns=["close"])
    return df


def _csv_fundamentals(df: pd.DataFrame, tally: PitViolationTally | None = None) -> pd.DataFrame:
    """SF1 벌크 CSV → 정규화 + PIT 검증.

    풀 히스토리 벌크에는 `datekey < reportperiod` 인 행이 극소수 섞여 있다
    (2026-08-11 실측: 수백만 행 중 4건). 이 위반은 look-ahead 를 부르므로
    적재해선 안 되지만, 4행 때문에 전량을 버리는 것도 과하다. 그래서 API 경로와
    같은 공용 판정(`drop_pit_violations`)으로 버리고 건수를 남기며, 누적 1% 를 넘으면
    멈춘다 (리뷰 PV-3·SH-11).

    `dimension` 열이 없으면 멈춘다 (리뷰 A 1-18). 예전에는 `df.get` 기본값 비교가 스칼라
    `True` 가 되어 `KeyError: True` 로 죽었다. 차원을 모르는 파일을 ARQ 로 가정하면
    재작성(MR*) 값이 섞여 look-ahead 가 된다.

    Args:
        df: SF1 벌크 CSV 청크 (벤더 컬럼명). `ARQ` 차원 행만 남긴다.
        tally: 청크를 넘어 PIT 위반을 누적할 집계. None 이면 이 청크만으로 판정한다.

    Returns:
        정규화되고 PIT 위반 행이 빠진 분기 재무 프레임.

    Raises:
        ValueError: `dimension` 열이 없을 때, PIT 위반이 누적 1% 를 넘을 때.
    """
    if "dimension" not in df.columns:
        raise ValueError(
            f"SF1 벌크에 'dimension' 열이 없습니다 — {DEFAULT_DIMENSION}(as-reported) 행을 "
            f"가를 수 없어 적재하지 않습니다. 열: {list(df.columns)[:10]}"
        )
    keep = df["dimension"] == DEFAULT_DIMENSION
    if not keep.all():
        # 벌크에는 ARQ·ARY·ART·MRQ… 가 함께 있어 줄어드는 것이 정상이다 — 그래도 수는 남긴다
        logger.info(
            "SF1 벌크: %s 외 차원 %d행 제외 (청크 %d행)",
            DEFAULT_DIMENSION,
            int((~keep).sum()),
            len(df),
        )
    frame = normalize_columns(df[keep], "sharadar")
    frame = drop_pit_violations(frame, tally=tally)
    validate_pit_frame(frame)
    return frame


def _csv_daily(df: pd.DataFrame) -> pd.DataFrame:
    """DAILY 벌크 CSV → 정규화.

    API 경로(`daily_metrics`)와 **같은 백만 달러 → 달러 환산**을 적용한다.
    이게 빠지면 mcap/ev 가 10⁶배 작아져 PER·EV 배수가 전부 틀어지고,
    시총 유니버스 필터가 모든 종목을 소형주로 오인한다.

    Args:
        df: DAILY 벌크 CSV 청크 (벤더 컬럼명).

    Returns:
        정규화된 프레임. `mcap`·`ev` 는 달러 단위.
    """
    frame = normalize_columns(df, "sharadar")
    for col in ("mcap", "ev"):
        if col in frame.columns:
            frame[col] = pd.to_numeric(frame[col], errors="coerce") * 1e6
    return frame


def _csv_tickers(df: pd.DataFrame) -> pd.DataFrame:
    """TICKERS 벌크 CSV → 정규화 메타.

    CSV 는 `isdelisted`, 스토어는 `is_delisted` 를 쓴다. API 경로만 리네임하고
    있어서 벌크로 적재하면 폐지 여부가 통째로 NULL 이 된다 — 폐지 종목을 사놓고
    어느 것이 폐지됐는지 모르게 되므로, 생존편향 제거가 여기서 무산된다.

    Args:
        df: TICKERS 벌크 CSV 청크 (벤더 컬럼명).

    Returns:
        정규화된 티커 메타 프레임 (`is_delisted` 포함).
    """
    out = normalize_columns(df, "sharadar")
    if "isdelisted" in out.columns and "is_delisted" not in out.columns:
        out = out.rename(columns={"isdelisted": "is_delisted"})
    return out


def _csv_institutions(df: pd.DataFrame) -> pd.DataFrame:
    """SF3A 벌크 CSV → 13F 티커 집계.

    **벌크 CSV 의 분기 컬럼명은 `date` 다** (`holdings_ticker.csv` 실측 헤더:
    `date,ticker,name,shrholders,…`). API 경로는 `_DIRECT_RENAME["SF3A"]` 가
    `date → calendardate` 로 바꿔주지만 CSV 경로에는 그 리네임이 없어서,
    이 함수는 실제 벌크 파일에 대해 한 번도 동작한 적이 없었다
    (`KeyError: 'calendardate'`, 2026-08-15 실측). 스토어의 `institutions` 가
    0행이었던 원인이다.

    API 경로(`institutions`)와 같이 `validate_pit_frame` 을 거친다 (리뷰 SH-13). datekey 를
    계산으로 만들어 위반은 날 수 없지만, 분기 날짜가 결측이면 datekey 도 결측이라 여기서 멈춘다.

    Args:
        df: SF3A 벌크 CSV 청크 (벤더 컬럼명).

    Returns:
        inst_shares·inst_holders·calendardate 와 datekey(분기말 + 45일)를 단 프레임.

    Raises:
        ValueError: 분기 날짜가 결측·해석 불가인 행이 있을 때 (PIT 계약 위반).
    """
    frame = df.rename(columns=_SF3A_RENAME)
    if "calendardate" not in frame.columns and "date" in frame.columns:
        frame = frame.rename(columns={"date": "calendardate"})
    frame["datekey"] = pd.to_datetime(frame["calendardate"]) + pd.Timedelta(
        days=FILING_LAG_13F_DAYS
    )
    validate_pit_frame(frame)
    return frame


def _aggregate_insiders(chunk: pd.DataFrame, today: pd.Timestamp | None = None) -> pd.DataFrame:
    """SF2 거래 단위 → (ticker, 분기) 순매수 주식수. datekey = 분기말 + 3일.

    `chunk` 에는 그 (ticker, 분기)의 거래가 **전부** 들어 있어야 한다 — 일부만
    넘기면 부분합이 나온다. 여러 조각으로 나눠 읽는 경로는
    `_insider_partial_sums` 로 조각별 합을 낸 뒤 `_finalize_insiders` 로 합친다.

    Args:
        chunk: SF2 거래 단위 프레임 (ticker·filingdate·transactionshares).
        today: 진행 중 분기 판정 기준일. None 이면 오늘.

    Returns:
        (ticker, calendardate, insider_net_shares, datekey) 분기 집계. 진행 중 분기는 빠진다.
    """
    part, dropped = _insider_partial_sums(chunk)
    return _finalize_insiders([part], dropped, today=today)


def _merge_overlapping_pages(pages: list[pd.DataFrame]) -> pd.DataFrame:
    """직판 SF2 페이지들을 합친다 — 경계 날짜를 다시 받은 중복만 지우고 진짜 같은 줄은 둔다.

    직판 마칭은 찬 페이지의 마지막 날짜부터 다음 페이지를 다시 받으므로 그 날짜의 줄이 두
    페이지에 다 들어온다. 예전에는 전 열 `drop_duplicates()` 로 지웠는데, 한 신고 안에 내용이
    같은 거래 줄이 둘이면 진짜 거래 하나까지 지웠다 (리뷰 SH-9).

    다음 페이지는 경계 날짜의 줄을 **전부** 다시 담으므로, 같은 내용의 줄이 실제로 몇 번
    있었는지는 어느 한 페이지 안에서 센 횟수의 최댓값이다. 페이지마다 '같은 내용 중 몇
    번째인가'를 붙여 (내용, 순번)으로 중복을 지우면 그 최댓값만큼 남는다. 벤더의 신고 줄
    식별자(실측 기록이 없다, CLAUDE.md §4)에 기대지 않는다.

    Args:
        pages: 한 티커 그룹의 직판 응답 페이지들 (받은 순서).

    Returns:
        경계 중복이 빠진 원시 거래 프레임.
    """
    tagged: list[pd.DataFrame] = []
    for page in pages:
        # 행 내용의 해시로 묶는다 — 결측(NaN)이 섞인 열에서도 같은 내용은 같은 해시다
        row_hash = pd.util.hash_pandas_object(page, index=False)
        occurrence = row_hash.groupby(row_hash).cumcount()
        tagged.append(page.assign(**{_OCCURRENCE_COL: occurrence.to_numpy()}))
    raw = pd.concat(tagged, ignore_index=True)
    merged = raw.drop_duplicates().drop(columns=_OCCURRENCE_COL).reset_index(drop=True)
    if len(merged) < len(raw):
        logger.info("SF2 페이지 경계 중복 %d행 제거 (수신 %d행)", len(raw) - len(merged), len(raw))
    return merged


def _insider_partial_sums(chunk: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """SF2 거래 단위 → (ticker, 분기) 부분합과, 분기를 정할 수 없어 빠진 행 수.

    주식수를 해석할 수 없는 줄은 합에서 빠지므로 수를 세어 경고한다. 주식수가 전부
    결측인 (ticker, 분기)는 0 이 아니라 결측으로 둔다 — '순매수 0' 과 '모름' 은 다르다
    (`min_count=1`, 리뷰 SH-8).

    Args:
        chunk: SF2 거래 단위 프레임 (ticker·filingdate·transactionshares).

    Returns:
        (부분합 프레임 [ticker, calendardate, insider_net_shares],
        filingdate 또는 ticker 가 결측이라 빠진 행 수).
    """
    df = chunk.copy()
    df["filingdate"] = pd.to_datetime(df["filingdate"])
    # groupby 는 키가 결측인 행을 조용히 버린다 — 버린 수를 세어 둔다 (CLAUDE.md §1)
    dropped = int((df["filingdate"].isna() | df["ticker"].isna()).sum())
    df["calendardate"] = df["filingdate"] + pd.offsets.QuarterEnd(0)
    # transactionshares: 매수 양수 / 매도 음수 (Sharadar 규약).
    # 직판 JSON 은 숫자를 문자열로 주므로 합산 전 강제 변환한다.
    raw_shares = df["transactionshares"]
    df["transactionshares"] = pd.to_numeric(raw_shares, errors="coerce")
    unparsed = int((df["transactionshares"].isna() & raw_shares.notna()).sum())
    if unparsed:
        logger.warning(
            "SF2 %d행의 transactionshares 를 숫자로 읽지 못해 합에서 뺐다 (수신 %d행)",
            unparsed,
            len(df),
        )
    grouped = (
        df.groupby(["ticker", "calendardate"])["transactionshares"]
        .sum(min_count=1)
        .rename("insider_net_shares")
        .reset_index()
    )
    return grouped, dropped


def _finalize_insiders(
    parts: list[pd.DataFrame], dropped: int = 0, today: pd.Timestamp | None = None
) -> pd.DataFrame:
    """조각별 부분합을 (ticker, 분기)로 다시 합치고 datekey 를 붙인다.

    아직 끝나지 않은 분기(datekey > 오늘)는 구조적으로 부분합이다. 스토어가
    최초 우선 업서트라 지금 넣으면 그 부분합이 영구히 고정되므로 적재하지 않고
    건수를 경고로 남긴다 — 분기가 끝난 뒤의 적재가 확정값을 넣는다.

    Args:
        parts: `_insider_partial_sums` 가 낸 부분합 프레임들.
        dropped: 앞 단계에서 키 결측으로 빠진 행 수. 0 이 아니면 경고를 남긴다.
        today: 진행 중 분기 판정 기준일. None 이면 오늘.

    Returns:
        (ticker, calendardate, insider_net_shares, datekey) 분기 집계.
        datekey = 분기말 + 3일, 진행 중 분기는 빠진다. 주식수가 전부 결측인 분기는
        `insider_net_shares` 가 결측이다.
    """
    if dropped:
        logger.warning("SF2 %d행 제외 — filingdate/ticker 결측이라 분기를 정할 수 없음", dropped)
    combined = pd.concat(parts, ignore_index=True)
    grouped = (
        combined.groupby(["ticker", "calendardate"])["insider_net_shares"]
        .sum(min_count=1)
        .reset_index()
    )
    unknown = int(grouped["insider_net_shares"].isna().sum())
    if unknown:
        logger.warning(
            "SF2 %d개 (ticker, 분기)의 주식수가 전부 결측 — 0 이 아니라 결측으로 적재한다", unknown
        )
    grouped["datekey"] = grouped["calendardate"] + pd.Timedelta(days=3)
    cutoff = (pd.Timestamp.today() if today is None else today).normalize()
    open_quarter = grouped["datekey"] > cutoff
    if open_quarter.any():
        logger.warning(
            "SF2 진행 중 분기 %d개 (ticker, 분기) 제외 — datekey > %s 라 부분합이다",
            int(open_quarter.sum()),
            cutoff.date(),
        )
        grouped = grouped.loc[~open_quarter].reset_index(drop=True)
    validate_pit_frame(grouped)
    return grouped


def _load_insiders_csv(path: str | Path) -> Iterator[pd.DataFrame]:
    """SF2 벌크 CSV → 분기 집계. 청크별 부분합을 모아 **한 번만** 합쳐 낸다.

    청크마다 집계해 내보내면 청크 경계에 걸린 (ticker, 분기)가 부분합 여러 개로
    나뉘고, 스토어는 첫 부분합만 남긴다 (2026-12 감사 1-4). 원시 행은 청크째
    버리고 작은 부분합만 들고 있으므로 메모리는 그대로 가볍다.

    Args:
        path: SF2 벌크 CSV 경로 (zip/gz 가능).

    Yields:
        파일 전체의 분기 집계 하나. 파일이 비었으면 아무것도 내지 않는다.
    """
    parts: list[pd.DataFrame] = []
    dropped = 0
    for chunk in _read_csv_chunks(path):
        part, missing = _insider_partial_sums(_restore_pit_column(chunk, "insiders"))
        parts.append(part)
        dropped += missing
    if parts:
        yield _finalize_insiders(parts, dropped)
