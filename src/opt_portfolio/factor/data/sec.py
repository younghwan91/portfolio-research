"""
SEC 어댑터 — 키 없는 무료 경로 (이슈 #98 P2, 결정 D1)

재무는 SEC EDGAR **Financial Statement Data Sets**(분기 벌크 zip, 공공 데이터)에서, 가격은
Yahoo chart API(키 없음, 비공식)에서 받는다. 근거 실측은 `04-data-contract.md` §6:

- 최초 공시 우선 PIT 가 성립한다 — 공시일은 `sub.filed`, 정정(10-K/A·10-Q/A)은 버린다.
- 실사용 히스토리는 **2011Q3 부터**다(XBRL 단계 의무화). `FUNDAMENTALS_START` 로 스토어에 남긴다.
- 티커는 `company_tickers.json`(현재 상장사)만 쓴다. 인스턴스 파일명 접두어는 폐지 종목에서 54% 만
  맞고, 틀리면 **재사용된 티커의 다른 회사 가격**이 붙는다 — 결측보다 나쁘다(§1).
- 무료 가격은 폐지 종목을 거의 주지 않는다(Yahoo 6.7%) → 이 경로의 스토어는 **생존편향**이다.
  적재가 `survivorship_biased=true` 를 남기고 리포트·`optimize` 가 경고한다.
- gp 는 `GrossProfit` 또는 revenue − cor 만 쓴다. 매출원가가 없을 때 gp = revenue 로 채우면
  커버리지는 오르지만 GP_A 순위 일치가 0.974 → 0.837 로 무너진다 — 비워 두면 결측이 드러난다.

SEC fair-access: 설명형 User-Agent(개인 정보 없음)와 요청 사이 `SEC_REQUEST_INTERVAL_S` 초.
User-Agent 가 없거나 너무 일반적이면 SEC 는 HTTP 403 과 함께 **HTML** 을 준다 — 받은 바이트가
zip 인지 반드시 확인한다(상태 코드만 보면 HTML 을 zip 이름으로 저장한다).
"""

from __future__ import annotations

import csv
import io
import json
import logging
import time
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd
import requests

from opt_portfolio.factor.data._http import _transient_retry
from opt_portfolio.factor.data.limits import HTTP_TIMEOUT_S
from opt_portfolio.factor.data.provider import (
    APIHTTPError,
    PitViolationTally,
    TransientAPIError,
    drop_pit_violations,
    validate_pit_frame,
)

logger = logging.getLogger(__name__)

FSDS_URL = "https://www.sec.gov/files/dera/data/financial-statement-data-sets/{quarter}.zip"
COMPANY_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"

#: SEC 가 받아들이는 설명형 User-Agent — 개인 이름·이메일을 넣지 않는다.
SEC_USER_AGENT = "opt-factor-research/0.1 (+https://www.sec.gov/os/accessing-edgar-data)"
#: SEC 요청 사이 간격(초). fair-access 상한(초당 10회)보다 훨씬 느리게 둔다.
SEC_REQUEST_INTERVAL_S = 1.0
#: Yahoo 요청 사이 간격(초).
YAHOO_REQUEST_INTERVAL_S = 0.5
#: 가격을 받을 때 시작일보다 앞서 보는 일수 — 최신 공시 주식수의 기준일 뒤 분할을 놓치지 않을 만큼.
SPLIT_LOOKBACK_DAYS = 400
#: XBRL 의무화가 소형 보고 기업까지 끝난 시점 — 이보다 이른 분기는 폭이 좁다 (§6.2).
FUNDAMENTALS_START = "2011-07-01"
#: 원본 공시 양식. 정정(/A)은 최초 공시 우선 규칙으로 버린다.
ORIGINAL_FORMS = ("10-K", "10-Q", "10-KT", "10-QT")

# 표준 필드 → us-gaap 태그 우선순위 (앞에서부터). 근거는 04-data-contract.md §6.1.
FLOW_TAGS: dict[str, tuple[str, ...]] = {
    "revenue": (
        "Revenues",
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "SalesRevenueNet",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
        "SalesRevenueGoodsNet",
        "SalesRevenueServicesNet",
    ),
    "cor": ("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold", "CostOfServices"),
    "gp_reported": ("GrossProfit",),
    "opinc": ("OperatingIncomeLoss",),
    "netinc": ("NetIncomeLoss", "ProfitLoss"),
    "ncfo": (
        "NetCashProvidedByUsedInOperatingActivities",
        "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
    ),
    "capex_paid": (
        "PaymentsToAcquirePropertyPlantAndEquipment",
        "PaymentsToAcquireProductiveAssets",
    ),
}
STOCK_TAGS: dict[str, tuple[str, ...]] = {
    "assets": ("Assets",),
    "assetsc": ("AssetsCurrent",),
    "liabilities": ("Liabilities",),
    "liabilitiesc": ("LiabilitiesCurrent",),
    "equity": (
        "StockholdersEquity",
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    ),
    "cashneq": ("CashAndCashEquivalentsAtCarryingValue",),
    "retearn": ("RetainedEarningsAccumulatedDeficit",),
    "intangibles_total": ("IntangibleAssetsNetIncludingGoodwill",),
    "goodwill": ("Goodwill",),
    "intangibles_ex_gw": (
        "IntangibleAssetsNetExcludingGoodwill",
        "FiniteLivedIntangibleAssetsNet",
    ),
}
#: 대차대조표 발행주식수 — 클래스가 여럿이면 클래스별로만 실려 표지와 같은 합산 규칙을 쓴다.
BALANCE_SHARES_TAG = "CommonStockSharesOutstanding"
#: 표지(cover)의 발행주식수 — 날짜가 결산일이 아니라 표지 기준일이라 따로 고른다.
COVER_SHARES_TAG = "EntityCommonStockSharesOutstanding"

_ALL_TAGS = frozenset(
    {t for tags in FLOW_TAGS.values() for t in tags}
    | {t for tags in STOCK_TAGS.values() for t in tags}
    | {COVER_SHARES_TAG, BALANCE_SHARES_TAG}
)
_SUB_COLS = ["adsh", "cik", "name", "sic", "countryba", "form", "period", "fp", "filed", "accepted"]
_NUM_COLS = ["adsh", "tag", "ddate", "qtrs", "uom", "segments", "coreg", "value"]
#: 어댑터가 내보내는 표준 재무 필드.
FUNDAMENTAL_FIELDS = (
    "revenue",
    "cor",
    "gp",
    "opinc",
    "netinc",
    "ncfo",
    "capex",
    "fcf",
    "assets",
    "assetsc",
    "liabilities",
    "liabilitiesc",
    "equity",
    "cashneq",
    "retearn",
    "intangibles",
    "workingcapital",
    "sharesbas",
)

#: SIC 범위 → 섹터 (Sharadar 섹터 이름에 맞춘 **근사**). 금융 제외 필터가 쓰는
#: `Financial Services`·`Real Estate` 는 SIC 6000~6799 로 정확하다. 나머지는 중립화용 묶음.
_SIC_SECTORS: tuple[tuple[int, int, str], ...] = (
    (100, 999, "Consumer Defensive"),
    (1000, 1299, "Basic Materials"),
    (1300, 1399, "Energy"),
    (1400, 1499, "Basic Materials"),
    (1500, 1799, "Industrials"),
    (2000, 2199, "Consumer Defensive"),
    (2200, 2399, "Consumer Cyclical"),
    (2400, 2699, "Basic Materials"),
    (2700, 2799, "Communication Services"),
    (2830, 2836, "Healthcare"),
    (2800, 2899, "Basic Materials"),
    (2900, 2999, "Energy"),
    (3000, 3399, "Basic Materials"),
    (3570, 3579, "Technology"),
    (3400, 3599, "Industrials"),
    (3600, 3699, "Technology"),
    (3710, 3716, "Consumer Cyclical"),
    (3700, 3799, "Industrials"),
    (3841, 3851, "Healthcare"),
    (3800, 3849, "Technology"),
    (3850, 3999, "Consumer Cyclical"),
    (4000, 4799, "Industrials"),
    (4800, 4899, "Communication Services"),
    (4900, 4999, "Utilities"),
    (5000, 5199, "Industrials"),
    (5400, 5499, "Consumer Defensive"),
    (5200, 5999, "Consumer Cyclical"),
    (6770, 6770, "Industrials"),  # 백지수표 회사(SPAC) — Sharadar 도 Industrials 로 둔다
    (6798, 6798, "Real Estate"),  # REIT
    (6500, 6599, "Real Estate"),
    (6000, 6799, "Financial Services"),
    (7370, 7379, "Technology"),
    (7000, 7999, "Consumer Cyclical"),
    (8000, 8099, "Healthcare"),
    (8100, 8999, "Industrials"),
)
#: `sub.countryba`(ISO 2자리) → 중국기업 필터가 읽는 이름.
_COUNTRY_NAMES = {"CN": "China", "HK": "Hong Kong", "US": "U.S.A", "MO": "Macau"}


def sic_sector(sic: object) -> str | None:
    """SIC 코드 → 섹터 이름 (근사). 앞쪽 범위가 우선한다(좁은 범위를 먼저 적었다).

    Args:
        sic: SIC 코드 (문자열·숫자·결측).

    Returns:
        섹터 이름. 해석할 수 없거나 범위 밖이면 None.
    """
    try:
        code = int(float(str(sic).strip()))
    except ValueError:
        return None
    for lo, hi, name in _SIC_SECTORS:
        if lo <= code <= hi:
            return name
    return None


def fsds_quarters(start: str, end: str) -> list[str]:
    """`start`~`end` 를 덮는 FSDS 분기 이름 목록 (`2011q3` 형식).

    Args:
        start: 시작일 (YYYY-MM-DD).
        end: 종료일 (YYYY-MM-DD).

    Returns:
        분기 이름 오름차순.
    """
    periods = pd.period_range(pd.Timestamp(start), pd.Timestamp(end), freq="Q")
    return [f"{p.year}q{p.quarter}" for p in periods]


def _default_get(url: str, headers: dict[str, str]) -> requests.Response:
    """HTTP GET (테스트에서 바꿔치기한다).

    Args:
        url: 요청 URL.
        headers: 요청 헤더.

    Returns:
        응답.

    Raises:
        TransientAPIError: 연결 실패·시간 초과.
    """
    try:
        return requests.get(url, headers=headers, timeout=HTTP_TIMEOUT_S)
    except (requests.ConnectionError, requests.Timeout) as exc:
        raise TransientAPIError(f"{type(exc).__name__}: {url.split('?')[0]}") from exc


Getter = Callable[[str, dict[str, str]], requests.Response]


def _checked_bytes(resp: requests.Response, url: str) -> bytes:
    """상태 코드를 예외로 바꾼다 — 429·5xx 는 재시도 대상, 그 밖의 4xx 는 영구 오류.

    Args:
        resp: 응답.
        url: 메시지용 URL.

    Returns:
        응답 본문.

    Raises:
        TransientAPIError: 429·5xx.
        APIHTTPError: 그 밖의 4xx (404 는 호출 측이 먼저 처리한다).
    """
    if resp.status_code == 429 or resp.status_code >= 500:
        raise TransientAPIError(f"HTTP {resp.status_code}: {url}")
    if resp.status_code >= 400:
        hint = " — SEC 는 User-Agent 가 부적절하면 403 을 준다" if resp.status_code == 403 else ""
        raise APIHTTPError(f"HTTP {resp.status_code}: {url}{hint}")
    return resp.content


@_transient_retry(logger)
def _get_checked(get: Getter, url: str, headers: dict[str, str]) -> requests.Response:
    """GET + 상태 검사. 429·5xx·연결 실패는 최대 5회 지수 백오프로 재시도한다.

    Yahoo 는 수천 번 요청하는 동안 429 를 섞어 준다. 재시도가 없으면 그 한 번이 적재 전체를
    중간에 멈춘다.

    Args:
        get: HTTP GET 함수.
        url: 요청 URL.
        headers: 요청 헤더.

    Returns:
        2xx·3xx 응답, 또는 404 (뜻이 호출 측마다 달라 그대로 돌려준다).

    Raises:
        TransientAPIError: 재시도를 다 쓴 429·5xx·연결 실패.
        APIHTTPError: 404 가 아닌 4xx.
    """
    resp = get(url, headers)
    if resp.status_code != 404:
        _checked_bytes(resp, url.split("?")[0])
    return resp


def download_fsds(
    dest: Path,
    quarters: list[str],
    *,
    get: Getter | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> list[Path]:
    """FSDS 분기 zip 을 받는다. 이미 있는 온전한 zip 은 건너뛴다.

    아직 공개되지 않은 분기(404)는 경고하고 건너뛴다 — 마지막 분기는 보통 그렇다. 받은
    본문이 zip 이 아니면(SEC 의 HTML 차단 페이지) 저장하지 않고 멈춘다.

    Args:
        dest: 저장 디렉터리 (없으면 만든다).
        quarters: `fsds_quarters` 형식의 분기 이름.
        get: HTTP GET 주입 지점. None 이면 `_default_get`.
        sleep: 요청 간격 대기 주입 지점.

    Returns:
        디스크에 있는 zip 경로 (요청 순서, 404 분기는 빠진다).

    Raises:
        TransientAPIError: 429·5xx.
        APIHTTPError: 404 가 아닌 4xx.
        ValueError: 본문이 zip 이 아닐 때.
    """
    get = get or _default_get
    dest.mkdir(parents=True, exist_ok=True)
    out: list[Path] = []
    missing: list[str] = []
    for i, quarter in enumerate(quarters):
        path = dest / f"{quarter}.zip"
        if path.exists() and zipfile.is_zipfile(path):
            out.append(path)
            continue
        if i:
            sleep(SEC_REQUEST_INTERVAL_S)
        url = FSDS_URL.format(quarter=quarter)
        resp = _get_checked(get, url, {"User-Agent": SEC_USER_AGENT})
        if resp.status_code == 404:
            missing.append(quarter)
            continue
        body = resp.content
        if not zipfile.is_zipfile(io.BytesIO(body)):
            raise ValueError(
                f"{url}: zip 이 아닌 응답 ({len(body)} bytes) — SEC 차단 페이지일 수 있다"
            )
        tmp = path.with_suffix(".zip.tmp")
        tmp.write_bytes(body)
        tmp.replace(path)
        out.append(path)
    if missing:
        logger.warning("FSDS 미공개 분기 %d개 건너뜀: %s", len(missing), ", ".join(missing))
    return out


def read_fsds_zip(path: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """FSDS zip 하나 → (원본 공시 sub, 필요한 태그만 남긴 num).

    읽은 행과 남긴 행의 수를 로그로 남긴다(§1 — 필터로 줄어든 행은 말한다).

    Args:
        path: FSDS 분기 zip.

    Returns:
        (sub, num) 프레임. 값은 문자열, num.value·qtrs 만 수치.
    """
    with zipfile.ZipFile(path) as zf:
        with zf.open("sub.txt") as fh:
            sub = pd.read_csv(
                fh,
                sep="\t",
                quoting=csv.QUOTE_NONE,
                dtype=str,
                usecols=_SUB_COLS,
                keep_default_na=False,
                encoding="utf-8",
                encoding_errors="replace",
            )
        n_sub = len(sub)
        sub = sub[sub["form"].isin(ORIGINAL_FORMS)]
        keep = set(sub["adsh"])
        parts: list[pd.DataFrame] = []
        n_num = 0
        with zf.open("num.txt") as fh:
            header = fh.readline().decode("utf-8").rstrip("\r\n").split("\t")
        cols = [c for c in _NUM_COLS if c in header]
        with zf.open("num.txt") as fh:
            for chunk in pd.read_csv(
                fh,
                sep="\t",
                quoting=csv.QUOTE_NONE,
                dtype=str,
                usecols=cols,
                keep_default_na=False,
                chunksize=1_000_000,
                encoding="utf-8",
                encoding_errors="replace",
            ):
                n_num += len(chunk)
                parts.append(chunk[chunk["tag"].isin(_ALL_TAGS) & chunk["adsh"].isin(keep)])
    num = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=cols)
    for col in ("segments", "coreg"):
        if col not in num.columns:
            num[col] = ""
    num["value"] = pd.to_numeric(num["value"], errors="coerce")
    num["qtrs"] = pd.to_numeric(num["qtrs"], errors="coerce")
    logger.info(
        "%s: sub %d → 원본 공시 %d, num %d → 필요 태그 %d",
        path.name,
        n_sub,
        len(sub),
        n_num,
        len(num),
    )
    return sub, num


def _pick_sql(table: str, tags: tuple[str, ...], qtrs_cond: str) -> str:
    """태그 우선순위대로 (cik, period, qtrs) 당 한 값을 고르는 SQL."""
    order = " ".join(f"WHEN '{t}' THEN {i}" for i, t in enumerate(tags))
    tag_list = ", ".join(f"'{t}'" for t in tags)
    return f"""
        SELECT cik, period, qtrs, value FROM {table}
        WHERE tag IN ({tag_list}) AND {qtrs_cond}
        QUALIFY row_number() OVER (PARTITION BY cik, period, qtrs ORDER BY CASE tag {order} END) = 1
    """


def _shares_sql(tag: str, *, on_period: bool) -> str:
    """발행주식수 한 값을 (cik, period) 마다 고르는 SQL.

    연결 총계(segments 없음)가 있으면 그것, 없으면 `ClassOfStock=` 한 축만 가진 행의 합 —
    주식 클래스가 여럿인 회사(NKE A·B)는 클래스별로만 싣는다(2024q1 원본 확인). 날짜가 여럿이면
    가장 늦은 날짜의 값이다.

    Args:
        tag: 주식수 태그.
        on_period: True 면 결산일(`ddate == period`) 값만, False 면 공시 안의 모든 날짜(표지).

    Returns:
        cik·period·value·asof(값의 날짜, YYYYMMDD) 를 내는 SQL.
    """
    date_cond = "AND n.ddate = strftime(s1.period, '%Y%m%d')" if on_period else ""
    return f"""
        WITH c AS (
            SELECT s1.cik, s1.period, n.ddate,
                   sum(n.value) FILTER (WHERE n.segments = '') AS total,
                   sum(n.value) FILTER (
                       WHERE regexp_matches(n.segments, '^ClassOfStock=[^;]*;?$')) AS by_class
            FROM num_df n JOIN s1 USING (adsh)
            WHERE n.tag = '{tag}' AND n.coreg = '' AND n.uom = 'shares' {date_cond}
            GROUP BY 1, 2, 3
        )
        SELECT cik, period, arg_max(coalesce(total, by_class), ddate) AS value,
               max(ddate) FILTER (WHERE coalesce(total, by_class) IS NOT NULL) AS asof
        FROM c GROUP BY 1, 2
    """


def build_quarterly(sub: pd.DataFrame, num: pd.DataFrame) -> pd.DataFrame:
    """FSDS sub·num → CIK 단위 최초 공시 이산 분기 재무.

    규칙(`04-data-contract.md` §6.1):
    - (cik, period) 마다 가장 이른 원본 공시 하나. 공시일은 `filed`.
    - 그 공시 자신의 기간 값만 쓴다 (`ddate == period`, 연결 총계 — segments·coreg 없음).
    - 플로우: 3개월 값(`qtrs=1`)이 있으면 그것, 없으면 누적(YTD) − 직전 분기 공시의 누적.
      두 누적은 **같은 태그**여야 한다 — 공시마다 태그를 따로 고르면 총매출에서 세후 매출을
      빼는 식으로 정의가 섞인다. 양쪽에 다 있는 태그가 없으면 결측으로 둔다.
    - capex 는 Sharadar 부호(음수)로 바꾸고, fcf = ncfo + capex. capex 태그가 없으면 결측 그대로다.

    Args:
        sub: `read_fsds_zip` 의 sub (여러 분기를 이어 붙여도 된다).
        num: `read_fsds_zip` 의 num.

    Returns:
        cik·calendardate·reportperiod·datekey·sic·countryba·name + `FUNDAMENTAL_FIELDS`.
    """
    con = duckdb.connect()
    try:
        con.register("sub_df", sub)
        con.register("num_df", num)
        con.execute(
            """
            CREATE TABLE s1 AS
            SELECT adsh, CAST(cik AS BIGINT) AS cik, name, sic, countryba, fp,
                   strptime(period, '%Y%m%d')::DATE AS period,
                   strptime(filed, '%Y%m%d')::DATE AS filed
            FROM sub_df
            WHERE period <> '' AND filed <> ''
            QUALIFY row_number() OVER (
                PARTITION BY cik, period ORDER BY filed, accepted, adsh) = 1
            """
        )
        con.execute(
            """
            CREATE TABLE f AS
            SELECT s1.cik, s1.period, n.tag, CAST(n.qtrs AS INTEGER) AS qtrs, n.value
            FROM num_df n JOIN s1 USING (adsh)
            WHERE n.segments = '' AND n.coreg = '' AND n.uom IN ('USD', 'shares')
              AND n.ddate = strftime(s1.period, '%Y%m%d') AND n.value IS NOT NULL
            """
        )
        con.execute(
            """
            CREATE TABLE base AS SELECT cik, period, filed, name, sic, countryba,
              CASE fp WHEN 'Q1' THEN 1 WHEN 'Q2' THEN 2 WHEN 'Q3' THEN 3 WHEN 'FY' THEN 4 END AS k
            FROM s1 WHERE fp IN ('Q1', 'Q2', 'Q3', 'FY')
            """
        )
        selects = []
        for field, tags in FLOW_TAGS.items():
            con.execute(f"CREATE TABLE t_{field} AS {_pick_sql('f', tags, 'qtrs BETWEEN 1 AND 4')}")
            tag_list = ", ".join(f"'{t}'" for t in tags)
            order = " ".join(f"WHEN '{t}' THEN {i}" for i, t in enumerate(tags))
            # 직전 분기 공시: 같은 cik 의 k-1 분기, 결산일이 75~105일 앞선 것
            con.execute(
                f"""
                CREATE TABLE q_{field} AS
                WITH ytd AS (
                    SELECT b.cik, b.period, yk.value - yp.value AS value
                    FROM base b
                    JOIN f yk ON yk.cik = b.cik AND yk.period = b.period AND yk.qtrs = b.k
                    JOIN base bp ON bp.cik = b.cik AND bp.k = b.k - 1
                      AND bp.period BETWEEN b.period - INTERVAL 105 DAY
                                        AND b.period - INTERVAL 75 DAY
                    JOIN f yp ON yp.cik = bp.cik AND yp.period = bp.period
                      AND yp.qtrs = b.k - 1 AND yp.tag = yk.tag
                    WHERE yk.tag IN ({tag_list})
                    QUALIFY row_number() OVER (
                        PARTITION BY b.cik, b.period ORDER BY CASE yk.tag {order} END) = 1
                )
                SELECT b.cik, b.period, coalesce(d1.value, ytd.value) AS value
                FROM base b
                LEFT JOIN t_{field} d1 ON d1.cik = b.cik AND d1.period = b.period AND d1.qtrs = 1
                LEFT JOIN ytd ON ytd.cik = b.cik AND ytd.period = b.period
                """
            )
            selects.append(f"q_{field}.value AS {field}")
        for field, tags in STOCK_TAGS.items():
            con.execute(f"CREATE TABLE q_{field} AS {_pick_sql('f', tags, 'qtrs = 0')}")
            selects.append(f"q_{field}.value AS {field}")
        for name, tag, on_period in (
            ("q_cover", COVER_SHARES_TAG, False),
            ("q_shares_bs", BALANCE_SHARES_TAG, True),
        ):
            con.execute(f"CREATE TABLE {name} AS {_shares_sql(tag, on_period=on_period)}")
        joins = " ".join(
            f"LEFT JOIN q_{field} USING (cik, period)" for field in [*FLOW_TAGS, *STOCK_TAGS]
        )
        raw = con.execute(
            f"""
            SELECT base.cik, base.period AS reportperiod, base.filed AS datekey,
                   base.name, base.sic, base.countryba, {", ".join(selects)},
                   q_cover.value AS shares_cover, q_shares_bs.value AS shares_bs,
                   q_cover.asof AS cover_asof
            FROM base {joins} LEFT JOIN q_cover USING (cik, period)
            LEFT JOIN q_shares_bs USING (cik, period)
            """
        ).df()
    finally:
        con.close()
    return _derive(raw)


def _nearest_quarter_end(dates: pd.Series) -> pd.Series:
    """각 날짜에서 가장 가까운 달력 분기말 (Sharadar calendardate 규약 — NKE 11-30 → 12-31).

    Args:
        dates: 날짜 시리즈.

    Returns:
        분기말 날짜 시리즈.
    """
    d = pd.to_datetime(dates)
    prev_end = (d + pd.offsets.QuarterEnd(0)) - pd.offsets.QuarterEnd(1)
    prev_end = prev_end.where(d != d + pd.offsets.QuarterEnd(0), d)
    next_end = d + pd.offsets.QuarterEnd(0)
    use_next = (next_end - d) <= (d - prev_end)
    return next_end.where(use_next, prev_end).dt.normalize()


def _derive(raw: pd.DataFrame) -> pd.DataFrame:
    """태그 단위 값 → 표준 필드 (gp·intangibles·capex 부호·fcf·운전자본·주식수).

    Args:
        raw: `build_quarterly` 의 SQL 결과.

    Returns:
        표준 필드 프레임.
    """
    out = raw[["cik", "reportperiod", "datekey", "name", "sic", "countryba"]].copy()
    out["calendardate"] = _nearest_quarter_end(out["reportperiod"])
    for field in ("revenue", "cor", "opinc", "netinc", "ncfo"):
        out[field] = raw[field]
    for field in ("assets", "assetsc", "liabilities", "liabilitiesc", "equity", "cashneq"):
        out[field] = raw[field]
    out["retearn"] = raw["retearn"]
    # gp 엄격 규칙 — revenue 로 대체하지 않는다 (모듈 docstring)
    out["gp"] = raw["gp_reported"].fillna(raw["revenue"] - raw["cor"])
    # 무형자산 = 영업권 포함 총액, 없으면 영업권 + 영업권 제외 무형. 둘 다 없으면 0
    # (Sharadar 도 0 으로 둔다 — §6.2 일치 88.8%). 총자산이 없는 공시는 판단 보류(결측).
    parts = raw["goodwill"].fillna(0.0) + raw["intangibles_ex_gw"].fillna(0.0)
    out["intangibles"] = raw["intangibles_total"].fillna(parts).where(raw["assets"].notna())
    out["capex"] = -raw["capex_paid"]
    out["fcf"] = raw["ncfo"] + out["capex"]
    out["workingcapital"] = raw["assetsc"] - raw["liabilitiesc"]
    out["sharesbas"] = raw["shares_cover"].fillna(raw["shares_bs"])
    # 주식수가 어느 날의 단위인지 — 그 뒤의 분할은 시총을 낼 때 곱한다(`SecProvider.prices`).
    # 표지 값은 표지에 적힌 날짜, 대차대조표 값은 공시일이다(결산 뒤 분할은 소급해 적는다).
    cover_asof = pd.to_datetime(raw["cover_asof"], format="%Y%m%d", errors="coerce")
    out["shares_asof"] = cover_asof.where(raw["shares_cover"].notna()).fillna(
        pd.to_datetime(raw["datekey"])
    )
    return out


class SecProvider:
    """SEC FSDS 재무 + Yahoo 가격 어댑터 (`DataProvider` 계약).

    Attributes:
        name: 벤더 이름 (`"sec"`).
        survivorship_biased: 이 어댑터의 가격이 폐지 종목을 빠뜨리는지 — 항상 True (§6.2).
        fundamentals_start: 쓸 만한 재무 히스토리의 시작 (`FUNDAMENTALS_START`).
    """

    name = "sec"
    survivorship_biased = True
    fundamentals_start = FUNDAMENTALS_START

    def __init__(
        self,
        fsds_dir: str | Path,
        *,
        company_tickers: dict[int, str] | None = None,
        get: Getter | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """어댑터를 만든다. 네트워크는 메서드를 부를 때만 쓴다.

        Args:
            fsds_dir: FSDS 분기 zip 디렉터리 (`download_fsds` 로 채운다).
            company_tickers: CIK → 티커. None 이면 `fsds_dir/company_tickers.json` 을 읽고,
                없으면 SEC 에서 받아 거기 저장한다.
            get: HTTP GET 주입 지점 (테스트는 녹화한 응답을 준다). None 이면 `_default_get`.
            sleep: 요청 간격 대기 주입 지점.
        """
        self.fsds_dir = Path(fsds_dir)
        self._get = get or _default_get
        self._sleep = sleep
        self._company_tickers = company_tickers
        self._frame: pd.DataFrame | None = None

    # ------------------------------------------------------------ 티커 매핑
    def company_tickers(self) -> dict[int, str]:
        """CIK → 현재 티커 (`company_tickers.json` — 현재 상장사만, 폐지 종목은 없다).

        같은 CIK 에 티커가 여럿이면(주식 클래스) 파일에 먼저 나온 것 하나만 쓴다.

        Returns:
            CIK → 대문자 티커.

        Raises:
            ValueError: 파일 형식이 예상과 다를 때.
        """
        if self._company_tickers is not None:
            return self._company_tickers
        path = self.fsds_dir / "company_tickers.json"
        if not path.exists():
            headers = {"User-Agent": SEC_USER_AGENT}
            resp = _get_checked(self._get, COMPANY_TICKERS_URL, headers)
            body = _checked_bytes(resp, COMPANY_TICKERS_URL)
            try:
                json.loads(body)
            except ValueError as exc:
                # 저장부터 하면 차단 페이지(HTML)가 캐시로 남아 다음 실행이 전부 실패한다
                raise ValueError(
                    f"{COMPANY_TICKERS_URL}: JSON 이 아닌 응답 ({len(body)} bytes) — "
                    "SEC 차단 페이지일 수 있다"
                ) from exc
            self.fsds_dir.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        data = json.loads(path.read_text(encoding="utf-8"))
        mapping: dict[int, str] = {}
        rows = data.values() if isinstance(data, dict) else data
        for row in rows:
            if not isinstance(row, dict) or "cik_str" not in row or "ticker" not in row:
                raise ValueError(f"{path}: company_tickers 형식이 아니다: {str(row)[:80]}")
            mapping.setdefault(int(row["cik_str"]), str(row["ticker"]).upper())
        self._company_tickers = mapping
        return mapping

    # ------------------------------------------------------------- 재무
    def _quarterly(self) -> pd.DataFrame:
        """모든 FSDS zip 을 읽어 티커가 붙은 분기 재무를 만든다 (한 번만, 캐시).

        Returns:
            ticker 가 붙은 분기 재무. 티커가 없는 CIK(폐지·비상장)는 빠진다 — 그 수를 로그로 남긴다.

        Raises:
            FileNotFoundError: FSDS zip 이 하나도 없을 때.
        """
        if self._frame is not None:
            return self._frame
        zips = sorted(self.fsds_dir.glob("20[0-9][0-9]q[1-4].zip"))
        if not zips:
            raise FileNotFoundError(
                f"{self.fsds_dir} 에 FSDS zip 이 없다 — "
                "`ingest --provider sec --download` 로 받는다"
            )
        subs, nums = zip(*(read_fsds_zip(z) for z in zips), strict=True)
        frame = build_quarterly(
            pd.concat(subs, ignore_index=True), pd.concat(nums, ignore_index=True)
        )
        mapping = self.company_tickers()
        frame["ticker"] = frame["cik"].map(mapping)
        unmapped = frame["ticker"].isna()
        if unmapped.any():
            logger.warning(
                "티커 없는 CIK %d개(%d행) 제외 — company_tickers.json 은 현재 상장사만 싣는다 "
                "(생존편향, 04-data-contract.md §6.2)",
                frame.loc[unmapped, "cik"].nunique(),
                int(unmapped.sum()),
            )
        frame = frame.loc[~unmapped].copy()
        early = frame["calendardate"] < pd.Timestamp(FUNDAMENTALS_START)
        if early.any():
            logger.warning(
                "%s 이전 분기 %d행은 XBRL 의무화 전이라 폭이 좁다 (2009 년 8%%, 2010 년 23%%) — "
                "적재는 하되 성과 구간은 그 뒤로 잡는다",
                FUNDAMENTALS_START,
                int(early.sum()),
            )
        self._frame = frame
        return frame

    def fundamentals(
        self, since: str | None = None, tickers: list[str] | None = None
    ) -> Iterator[pd.DataFrame]:
        """분기 재무 청크 (표준 필드 + ticker/calendardate/datekey/reportperiod).

        PIT 위반 행(공시일 < 결산일)은 `drop_pit_violations` 로 버리고(1% 넘으면 멈춤),
        남은 프레임을 `validate_pit_frame` 으로 다시 확인한다.

        Args:
            since: 이 공시일(YYYY-MM-DD) 이후 행만. None 이면 전량.
            tickers: 대상 티커. None 이면 매핑된 전 종목.

        Yields:
            티커 500개 단위 청크.
        """
        frame = self._quarterly()
        if since is not None:
            frame = frame[frame["datekey"] >= pd.Timestamp(since)]
        if tickers is not None:
            frame = frame[frame["ticker"].isin({t.upper() for t in tickers})]
        cols = ["ticker", "calendardate", "datekey", "reportperiod", *FUNDAMENTAL_FIELDS]
        frame = frame[cols]
        # 같은 calendardate 에 두 공시(결산월 변경 등)가 있으면 이른 공시 하나 — 최초 공시 우선
        frame = frame.sort_values(["ticker", "calendardate", "datekey"]).drop_duplicates(
            ["ticker", "calendardate"], keep="first"
        )
        tally = PitViolationTally()
        names = sorted(frame["ticker"].unique())
        for i in range(0, len(names), 500):
            chunk = frame[frame["ticker"].isin(names[i : i + 500])]
            chunk = drop_pit_violations(chunk, tally=tally)
            validate_pit_frame(chunk)
            yield chunk.assign(dimension="ARQ").reset_index(drop=True)

    # ------------------------------------------------------------- 메타
    def tickers(self, tickers: list[str] | None = None) -> pd.DataFrame:
        """티커 메타 — 최신 공시의 이름·SIC·소재지에서 만든다.

        섹터는 SIC 근사(`sic_sector`)다. category 는 10-K/10-Q 를 내는 국내 공시자라
        `Domestic Common Stock` 으로 둔다(ADR 은 20-F 라 FSDS 원본 공시 필터에 안 들어온다).

        Args:
            tickers: 대상 티커. None 이면 전 종목.

        Returns:
            티커당 한 행.
        """
        frame = self._quarterly()
        latest = frame.sort_values("datekey").drop_duplicates("ticker", keep="last")
        if tickers is not None:
            latest = latest[latest["ticker"].isin({t.upper() for t in tickers})]
        country = latest["countryba"].fillna("")
        return pd.DataFrame(
            {
                "ticker": latest["ticker"].to_numpy(),
                "name": latest["name"].to_numpy(),
                "siccode": latest["sic"].to_numpy(),
                "sector": [sic_sector(s) for s in latest["sic"]],
                "location": country.map(lambda c: _COUNTRY_NAMES.get(c, c)).to_numpy(),
                "category": "Domestic Common Stock",
                "is_delisted": "N",
                "secfilings": [
                    f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={c:010d}"
                    for c in latest["cik"]
                ],
            }
        ).reset_index(drop=True)

    # ------------------------------------------------------------- 가격
    def _chart(self, symbol: str, start: pd.Timestamp, end: pd.Timestamp) -> dict[str, Any] | None:
        """Yahoo chart 응답 하나. 없는 종목(404)은 None.

        Args:
            symbol: 티커.
            start: 시작일.
            end: 종료일.

        Returns:
            `chart.result[0]` 사전, 또는 None.
        """
        url = (
            YAHOO_CHART_URL.format(symbol=symbol)
            + f"?period1={int(start.timestamp())}&period2={int(end.timestamp())}"
            + "&interval=1d&events=div%7Csplit&includeAdjustedClose=true"
        )
        resp = _get_checked(self._get, url, {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)"})
        if resp.status_code == 404:
            return None
        result = json.loads(resp.content).get("chart", {}).get("result")
        return result[0] if result else None

    def prices(
        self, since: str | None = None, tickers: list[str] | None = None
    ) -> Iterator[pd.DataFrame]:
        """일별 가격 청크 (Yahoo). 종목 하나가 한 청크다.

        - `close` = Yahoo `adjclose`(분할·배당 수정), `open/high/low/volume` = 분할 수정,
          `closeunadj` = 분할 수정 종가에 그 뒤 분할 비율을 곱해 되돌린 값.
        - `mcap` = `closeunadj` × 그날까지 **공시된**(datekey ≤ 날짜) 최신 발행주식수 × 그 주식수의
          기준일 뒤에 일어난 분할 비율. 가격은 분할일에 바로 바뀌지만 주식수는 다음 공시까지 옛
          단위라, 곱하지 않으면 10:1 분할 뒤 한 분기 동안 시총이 1/10 이 된다.
        - 가격이 없는 종목(폐지·404)은 건너뛰고 끝에 수를 경고한다 — 생존편향의 원인이다.

        Args:
            since: 시작일 (YYYY-MM-DD). None 이면 `FUNDAMENTALS_START` 의 1년 전.
            tickers: 대상 티커. None 이면 재무가 있는 전 종목.

        Yields:
            ticker·date·open·high·low·close·closeunadj·volume·dividends·mcap 프레임.
        """
        frame = self._quarterly()
        names = sorted({t.upper() for t in tickers} if tickers else set(frame["ticker"]))
        start = (
            pd.Timestamp(since)
            if since
            else pd.Timestamp(FUNDAMENTALS_START) - pd.DateOffset(years=1)
        )
        end = pd.Timestamp.now().normalize() + pd.Timedelta(days=1)
        shares = (
            frame[["ticker", "datekey", "sharesbas", "shares_asof"]].dropna().sort_values("datekey")
        )
        # 주식수 기준일과 start 사이의 분할도 알아야 하므로 앞당겨 받고, 가격은 start 부터만 낸다
        fetch_from = start - pd.Timedelta(days=SPLIT_LOOKBACK_DAYS)
        missing: list[str] = []
        for i, symbol in enumerate(names):
            if i:
                self._sleep(YAHOO_REQUEST_INTERVAL_S)
            chart = self._chart(symbol, fetch_from, end)
            px = _chart_frame(symbol, chart) if chart else None
            if px is not None:
                px = px[px["date"] >= start].reset_index(drop=True)
            if chart is None or px is None or px.empty:
                missing.append(symbol)
                continue
            sh = shares[shares["ticker"] == symbol]
            if len(sh):
                px["date"] = px["date"].astype("datetime64[ns]")
                sh = sh.assign(datekey=pd.to_datetime(sh["datekey"]).astype("datetime64[ns]"))
                px = pd.merge_asof(
                    px.sort_values("date"),
                    sh[["datekey", "sharesbas", "shares_asof"]],
                    left_on="date",
                    right_on="datekey",
                    direction="backward",
                )
                splits = _split_ratios(chart)
                since_asof = _cumulative_split(splits, px["date"]) / _cumulative_split(
                    splits, px["shares_asof"]
                )
                px["mcap"] = px["closeunadj"] * px["sharesbas"] * since_asof
                px = px.drop(columns=["datekey", "sharesbas", "shares_asof"])
            else:
                px["mcap"] = np.nan
            yield px
        if missing:
            logger.warning(
                "가격 없는 종목 %d/%d 건너뜀 (예: %s) — 무료 소스는 폐지 종목을 거의 주지 않는다",
                len(missing),
                len(names),
                ", ".join(missing[:5]),
            )


def _split_ratios(chart: dict[str, Any]) -> pd.Series:
    """Yahoo chart 의 분할 이벤트 → 날짜순 (분할일 → 비율). 2:1 분할은 2.0 이다."""
    tz = chart.get("meta", {}).get("exchangeTimezoneName", "America/New_York")
    ratios: dict[pd.Timestamp, float] = {}
    for item in chart.get("events", {}).get("splits", {}).values():
        day = pd.to_datetime(item["date"], unit="s", utc=True).tz_convert(tz).tz_localize(None)
        ratios[day.normalize()] = float(item["numerator"]) / float(item["denominator"])
    index = pd.DatetimeIndex(list(ratios))
    return pd.Series(list(ratios.values()), index=index, dtype=float).sort_index()


def _cumulative_split(splits: pd.Series, dates: pd.Series) -> np.ndarray:
    """날짜마다 그날까지(당일 포함) 일어난 분할 비율의 곱. 날짜가 결측이면 결측이다."""
    levels = np.concatenate([[1.0], splits.cumprod().to_numpy()])
    when = pd.to_datetime(dates)
    pos = splits.index.to_numpy(dtype="datetime64[ns]").searchsorted(
        when.to_numpy(dtype="datetime64[ns]"), side="right"
    )
    out: np.ndarray = np.where(when.isna(), np.nan, levels[pos])
    return out


def _chart_frame(symbol: str, chart: dict[str, Any]) -> pd.DataFrame | None:
    """Yahoo chart 결과 → 표준 가격 프레임.

    Args:
        symbol: 티커.
        chart: `chart.result[0]`.

    Returns:
        가격 프레임. 타임스탬프가 없으면 None.
    """
    stamps = chart.get("timestamp")
    if not stamps:
        return None
    quote = chart["indicators"]["quote"][0]
    adj = chart["indicators"].get("adjclose", [{}])[0].get("adjclose")
    tz = chart.get("meta", {}).get("exchangeTimezoneName", "America/New_York")
    dates = pd.to_datetime(stamps, unit="s", utc=True).tz_convert(tz).tz_localize(None).normalize()
    px = pd.DataFrame(
        {
            "ticker": symbol,
            "date": dates,
            "open": quote.get("open"),
            "high": quote.get("high"),
            "low": quote.get("low"),
            "close_split": quote.get("close"),
            "volume": quote.get("volume"),
        }
    )
    px["close"] = adj if adj is not None else px["close_split"]
    px["dividends"] = 0.0
    events = chart.get("events", {})
    for item in events.get("dividends", {}).values():
        day = pd.to_datetime(item["date"], unit="s", utc=True).tz_convert(tz).tz_localize(None)
        px.loc[px["date"] == day.normalize(), "dividends"] = float(item["amount"])
    # 분할 되돌리기: 각 날짜 이후에 일어난 분할 비율의 곱
    factor = pd.Series(1.0, index=px.index)
    for day, ratio in _split_ratios(chart).items():
        factor[px["date"] < day] *= ratio
    px["closeunadj"] = px["close_split"] * factor
    px = px.drop(columns=["close_split"]).dropna(subset=["close"])
    return px.drop_duplicates(["ticker", "date"], keep="last").reset_index(drop=True)
