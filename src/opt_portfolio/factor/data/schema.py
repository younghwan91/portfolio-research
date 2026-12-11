"""
정규화 데이터 스키마

벤더(Sharadar/FMP/Polygon)마다 필드명이 다르므로, 팩터 정의가 벤더에 묶이지
않도록 표준 필드명을 정의하고 어댑터가 여기로 매핑한다.

퀀트 관점:
- `kind` (stock/flow) 구분이 TTM 계산의 정확성을 좌우한다.
  플로우(매출·순이익)는 4분기 합, 스톡(자산·자본)은 최신값.
- `grid` 는 표현식 평가 그리드를 결정하며, 분기/일별 혼합 연산 시
  PIT 승격 경로를 강제하는 근거가 된다.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal

FieldKind = Literal["stock", "flow", "price", "ratio", "meta"]
FieldGrid = Literal["quarterly", "daily"]
#: 원천 테이블. `DAILY` 는 Sharadar 일별 지표(marketcap·ev) — 가격(SEP)과 따로 적재된다.
SourceTable = Literal["SF1", "SEP", "DAILY", "SF2", "SF3", "TICKERS", "ACTIONS", "FMP", "MACRO"]


@dataclass(frozen=True)
class FieldSpec:
    """표준 필드 하나의 메타데이터.

    `vendor` 는 읽기 전용 매핑(`MappingProxyType`)이고 해시에서 빠진다. 예전에는 `dict` 라
    frozen 인데도 `hash()` 가 `TypeError` 였고 매핑을 바깥에서 고칠 수 있었다 (리뷰 SC-6).

    Attributes:
        name: 표준 필드명 (팩터 표현식이 참조하는 이름).
        kind: 필드 성격. `flow` 는 TTM 에서 4분기 합, `stock` 은 최신값.
        grid: 평가 그리드 (`quarterly` 또는 `daily`).
        source: 원천 테이블 (SF1·SEP·DAILY·TICKERS·FMP 등).
        vendor: 벤더명 → 벤더 쪽 필드명 읽기 전용 매핑 (`{"sharadar": ..., "fmp": ...}`).
        desc: 사람이 읽는 설명.
    """

    name: str
    kind: FieldKind
    grid: FieldGrid
    source: SourceTable
    vendor: Mapping[str, str] = field(hash=False)
    desc: str


def _f(
    name: str,
    kind: FieldKind,
    grid: FieldGrid,
    source: SourceTable,
    desc: str,
    *,
    sharadar: str | None = None,
    fmp: str | None = None,
) -> FieldSpec:
    """`FieldSpec` 을 만드는 축약 생성자. 벤더 필드명이 주어진 것만 `vendor` 에 싣는다.

    Args:
        name: 표준 필드명.
        kind: 필드 성격 (stock/flow/price/ratio/meta).
        grid: 평가 그리드 (quarterly/daily).
        source: 원천 테이블.
        desc: 사람이 읽는 설명.
        sharadar: Sharadar 쪽 필드명. None 이면 매핑하지 않는다.
        fmp: FMP 쪽 필드명. None 이면 매핑하지 않는다.

    Returns:
        만들어진 `FieldSpec`.
    """
    vendor: dict[str, str] = {}
    if sharadar:
        vendor["sharadar"] = sharadar
    if fmp:
        vendor["fmp"] = fmp
    return FieldSpec(
        name=name,
        kind=kind,
        grid=grid,
        source=source,
        vendor=MappingProxyType(vendor),
        desc=desc,
    )


# --------------------------------------------------------------- 손익계산서 (flow)
_INCOME = [
    _f("revenue", "flow", "quarterly", "SF1", "매출액", sharadar="revenue", fmp="revenue"),
    _f("cor", "flow", "quarterly", "SF1", "매출원가", sharadar="cor", fmp="costOfRevenue"),
    _f("gp", "flow", "quarterly", "SF1", "매출총이익", sharadar="gp", fmp="grossProfit"),
    _f("opex", "flow", "quarterly", "SF1", "영업비용", sharadar="opex", fmp="operatingExpenses"),
    _f(
        "sgna",
        "flow",
        "quarterly",
        "SF1",
        "판매관리비",
        sharadar="sgna",
        fmp="sellingGeneralAndAdministrativeExpenses",
    ),
    _f(
        "rnd",
        "flow",
        "quarterly",
        "SF1",
        "연구개발비",
        sharadar="rnd",
        fmp="researchAndDevelopmentExpenses",
    ),
    _f("opinc", "flow", "quarterly", "SF1", "영업이익", sharadar="opinc", fmp="operatingIncome"),
    _f("ebit", "flow", "quarterly", "SF1", "EBIT", sharadar="ebit", fmp="operatingIncome"),
    _f("ebitda", "flow", "quarterly", "SF1", "EBITDA", sharadar="ebitda", fmp="ebitda"),
    _f("intexp", "flow", "quarterly", "SF1", "이자비용", sharadar="intexp", fmp="interestExpense"),
    _f(
        "taxexp",
        "flow",
        "quarterly",
        "SF1",
        "법인세비용",
        sharadar="taxexp",
        fmp="incomeTaxExpense",
    ),
    _f("netinc", "flow", "quarterly", "SF1", "당기순이익", sharadar="netinc", fmp="netIncome"),
    _f("epsdil", "flow", "quarterly", "SF1", "희석주당순이익", sharadar="epsdil", fmp="epsdiluted"),
    _f(
        "depamor",
        "flow",
        "quarterly",
        "SF1",
        "감가상각비",
        sharadar="depamor",
        fmp="depreciationAndAmortization",
    ),
    _f(
        "sbcomp",
        "flow",
        "quarterly",
        "SF1",
        "주식보상비용",
        sharadar="sbcomp",
        fmp="stockBasedCompensation",
    ),
]

# ------------------------------------------------------------- 재무상태표 (stock)
_BALANCE = [
    _f("assets", "stock", "quarterly", "SF1", "총자산", sharadar="assets", fmp="totalAssets"),
    _f(
        "assetsc",
        "stock",
        "quarterly",
        "SF1",
        "유동자산",
        sharadar="assetsc",
        fmp="totalCurrentAssets",
    ),
    _f(
        "assetsnc",
        "stock",
        "quarterly",
        "SF1",
        "비유동자산",
        sharadar="assetsnc",
        fmp="totalNonCurrentAssets",
    ),
    _f(
        "liabilities",
        "stock",
        "quarterly",
        "SF1",
        "총부채",
        sharadar="liabilities",
        fmp="totalLiabilities",
    ),
    _f(
        "liabilitiesc",
        "stock",
        "quarterly",
        "SF1",
        "유동부채",
        sharadar="liabilitiesc",
        fmp="totalCurrentLiabilities",
    ),
    _f(
        "equity",
        "stock",
        "quarterly",
        "SF1",
        "자기자본",
        sharadar="equity",
        fmp="totalStockholdersEquity",
    ),
    _f("debt", "stock", "quarterly", "SF1", "총차입금", sharadar="debtusd", fmp="totalDebt"),
    _f("debtc", "stock", "quarterly", "SF1", "단기차입금", sharadar="debtc", fmp="shortTermDebt"),
    _f("debtnc", "stock", "quarterly", "SF1", "장기차입금", sharadar="debtnc", fmp="longTermDebt"),
    _f(
        "cashneq",
        "stock",
        "quarterly",
        "SF1",
        "현금성자산",
        sharadar="cashnequsd",
        fmp="cashAndCashEquivalents",
    ),
    _f("inventory", "stock", "quarterly", "SF1", "재고자산", sharadar="inventory", fmp="inventory"),
    _f(
        "receivables",
        "stock",
        "quarterly",
        "SF1",
        "매출채권",
        sharadar="receivables",
        fmp="netReceivables",
    ),
    _f(
        "intangibles",
        "stock",
        "quarterly",
        "SF1",
        "무형자산",
        sharadar="intangibles",
        fmp="goodwillAndIntangibleAssets",
    ),
    _f("tangibles", "stock", "quarterly", "SF1", "유형자산", sharadar="tangibles"),
    _f("invcap", "stock", "quarterly", "SF1", "투하자본", sharadar="invcap"),
    # *avg 세 필드는 ARQ 차원에서 전부 null 이다 (04-data-contract §3 실측). 쓰려 하면
    # MissingDataError 로 막히니 avg_balance(F.assets) 처럼 직접 계산한다 (리뷰 SC-7).
    _f(
        "invcapavg",
        "stock",
        "quarterly",
        "SF1",
        "평균 투하자본 — ARQ 에서 전부 null, avg_balance(F.invcap) 를 쓴다",
        sharadar="invcapavg",
    ),
    _f(
        "assetsavg",
        "stock",
        "quarterly",
        "SF1",
        "평균 총자산 — ARQ 에서 전부 null, avg_balance(F.assets) 를 쓴다",
        sharadar="assetsavg",
    ),
    _f(
        "equityavg",
        "stock",
        "quarterly",
        "SF1",
        "평균 자기자본 — ARQ 에서 전부 null, avg_balance(F.equity) 를 쓴다",
        sharadar="equityavg",
    ),
    _f(
        "retearn",
        "stock",
        "quarterly",
        "SF1",
        "이익잉여금",
        sharadar="retearn",
        fmp="retainedEarnings",
    ),
    _f("workingcapital", "stock", "quarterly", "SF1", "운전자본", sharadar="workingcapital"),
    _f("sharesbas", "stock", "quarterly", "SF1", "발행주식수", sharadar="sharesbas"),
    _f("shareswadil", "stock", "quarterly", "SF1", "희석 가중평균주식수", sharadar="shareswadil"),
]

# ------------------------------------------------------------- 현금흐름표 (flow)
_CASHFLOW = [
    _f(
        "ncfo",
        "flow",
        "quarterly",
        "SF1",
        "영업활동현금흐름",
        sharadar="ncfo",
        fmp="netCashProvidedByOperatingActivities",
    ),
    _f(
        "capex",
        "flow",
        "quarterly",
        "SF1",
        "자본적지출",
        sharadar="capex",
        fmp="capitalExpenditure",
    ),
    _f("fcf", "flow", "quarterly", "SF1", "잉여현금흐름", sharadar="fcf", fmp="freeCashFlow"),
    _f(
        "ncfdiv",
        "flow",
        "quarterly",
        "SF1",
        "배당지급 (유출이라 음수)",
        sharadar="ncfdiv",
        fmp="dividendsPaid",
    ),
    _f(
        "ncfcommon",
        "flow",
        "quarterly",
        "SF1",
        "자사주매입 순액 (유출이라 음수)",
        sharadar="ncfcommon",
        fmp="commonStockRepurchased",
    ),
    _f("ncfdebt", "flow", "quarterly", "SF1", "차입금 순증감", sharadar="ncfdebt"),
    _f("dps", "flow", "quarterly", "SF1", "주당배당금", sharadar="dps"),
]

# ---------------------------------------------------------------- 가격 (daily)
_PRICE = [
    _f("close", "price", "daily", "SEP", "수정 종가", sharadar="closeadj", fmp="adjClose"),
    _f("closeunadj", "price", "daily", "SEP", "수정 전 종가", sharadar="closeunadj", fmp="close"),
    _f("open", "price", "daily", "SEP", "시가", sharadar="open", fmp="open"),
    _f("high", "price", "daily", "SEP", "고가", sharadar="high", fmp="high"),
    _f("low", "price", "daily", "SEP", "저가", sharadar="low", fmp="low"),
    _f("volume", "price", "daily", "SEP", "거래량", sharadar="volume", fmp="volume"),
    # mcap·ev 의 원천은 SEP 가 아니라 DAILY 다 (`SharadarProvider.daily_metrics`, 백만 달러 →
    # 달러 환산). DAILY 를 적재하지 않으면 이 두 필드만 통째로 빈다 (리뷰 SC-4).
    # 팩터 `requires`·전략 `subscribed` 는 구독 단위라 이를 "SEP" 로 묶어 두고 (바꾸면 SF1·SEP
    # 만 적은 설정에서 mcap 팩터가 빠져 게시 수치가 움직인다), DAILY 미적재는 스토어를 보는
    # `PITStore.build_context` 가 `MissingDataError` 로 잡는다 (이슈 #120).
    _f("mcap", "price", "daily", "DAILY", "시가총액 (일별)", sharadar="marketcap", fmp="marketCap"),
    _f("ev", "price", "daily", "DAILY", "기업가치", sharadar="ev", fmp="enterpriseValue"),
    _f("dividends", "price", "daily", "SEP", "배당락 배당금", sharadar="dividends"),
]

# ------------------------------------------------------------- 수급 프록시 / 기타
_FLOW_PROXY = [
    _f("inst_shares", "stock", "quarterly", "SF3", "13F 기관 보유 주식수 합계"),
    _f("inst_holders", "stock", "quarterly", "SF3", "13F 보고 기관 수"),
    _f("insider_net_shares", "flow", "quarterly", "SF2", "내부자 순매수 주식수 (Form 4)"),
    _f("short_interest", "stock", "daily", "FMP", "공매도 잔고 주식수"),
]

# ------------------------------------------------- 애널리스트 추정치 (FMP 전용)
_ESTIMATES = [
    _f(
        "eps_growth_fwd",
        "ratio",
        "quarterly",
        "FMP",
        "선행 EPS 성장률 (컨센서스)",
        fmp="estimatedEpsGrowth",
    ),
    _f("eps_est_fwd", "ratio", "quarterly", "FMP", "선행 EPS 컨센서스", fmp="estimatedEpsAvg"),
]

_META = [
    _f("sector", "meta", "daily", "TICKERS", "GICS 섹터", sharadar="sector"),
    _f("industry", "meta", "daily", "TICKERS", "GICS 산업", sharadar="industry"),
    _f("siccode", "meta", "daily", "TICKERS", "SIC 코드", sharadar="siccode"),
    _f(
        "location", "meta", "daily", "TICKERS", "본사 소재지 (중국기업 필터용)", sharadar="location"
    ),
    _f("category", "meta", "daily", "TICKERS", "증권 유형 (ADR/PTP 식별)", sharadar="category"),
    _f("is_delisted", "meta", "daily", "TICKERS", "상장폐지 여부", sharadar="isdelisted"),
    # `permaticker` — **종목의 안정적 식별자**다. 티커가 바뀌어도(ARIA→ARIA1 등, CLAUDE.md §2)
    # 같은 값을 유지하므로 개명 추적에 쓴다. **주식 클래스를 묶지는 못한다** — 2026-08-27
    # 원본 확인: FOX=111122 vs FOXA=111125, CRD.B=119318 vs CRD.A=199806 으로 서로 다르다.
    _f(
        "permaticker",
        "meta",
        "daily",
        "TICKERS",
        "종목 식별자 (개명 추적)",
        sharadar="permaticker",
    ),
    # `relatedtickers` — 같은 회사의 다른 주식 클래스를 묶는 **보조** 키다. 공백으로 구분된
    # 형제 티커 목록이고 서로를 명시한다 (`CRD.A` → `"CRDA CRD CRD.B"`).
    #
    # **1차 키는 `secfilings` 의 CIK 이고 이쪽은 교차검증용이다.** 이 목록은 벤더가 손으로
    # 유지하는 것이라 비대칭이거나 낡을 수 있고, 비상장 클래스까지 끌고 온다
    # (FOX/FOXA 가 `FOXAV`·`FOXBV` 를 함께 싣는다). CIK 는 SEC 발행자 식별자라 정의상
    # 회사 단위다.
    #
    # 왜 필요한가: Sharadar 는 SF1 재무를 클래스 하나에만 싣고(FOXA·CRD.A·HVT·NWSA),
    # DAILY 는 2종 주식에 시총을 아예 주지 않는다 (CLAUDE.md §2 실측). 그래서 부상장
    # 클래스는 재무·시총이 전부 결측인 채로 소비자 화면에 올라온다
    # (macro-sector-agent 2026-08-27: 한 실행에 10종목).
    #
    # 티커 문자열로 묶는 것은 안전하지 않다 — `NWS`/`NWSA` 는 몰라도 `RDY` 는 규칙이 없다.
    # 벤더가 명시한 관계를 그대로 싣는다.
    _f(
        "relatedtickers",
        "meta",
        "daily",
        "TICKERS",
        "형제 티커 (복수 주식 클래스)",
        sharadar="relatedtickers",
    ),
    # `secfilings` — SEC EDGAR URL 이고 그 안의 CIK 가 **회사 단위 정본 식별자**다.
    # 클래스가 달라도 같다 (2026-08-27 원본 확인: FOX·FOXA 둘 다 CIK=0001754301,
    # CRD.A·CRD.B 둘 다 0000025475, HVT·HVT.A 둘 다 0000216085, NWS·NWSA 둘 다 0001564708).
    # **주 티커 판정은 이것을 1차로 쓰고 `relatedtickers` 로 교차검증한다.**
    # 파싱은 소비자 쪽 몫이다 (`...&CIK=0001754301`).
    _f("secfilings", "meta", "daily", "TICKERS", "SEC EDGAR URL (CIK 포함)", sharadar="secfilings"),
]


def _index_fields(specs: Iterable[FieldSpec]) -> dict[str, FieldSpec]:
    """`FieldSpec` 들을 이름으로 색인한다. 같은 이름이 두 번 나오면 멈춘다.

    딕셔너리 컴프리헨션으로 조립하면 중복 정의가 뒤의 것으로 조용히 덮인다 — 어느 정의가
    살아남았는지 아무도 모른다 (리뷰 SC-5, `FactorRegistry` 의 중복 검사와 같은 규칙).

    Args:
        specs: 색인할 필드 정의들 (정의 순서).

    Returns:
        표준 필드명 → `FieldSpec`.

    Raises:
        ValueError: 같은 표준 필드명이 두 번 이상 정의됐을 때.
    """
    index: dict[str, FieldSpec] = {}
    for spec in specs:
        if spec.name in index:
            raise ValueError(f"표준 필드 '{spec.name}' 가 중복 정의됐습니다")
        index[spec.name] = spec
    return index


FIELDS: dict[str, FieldSpec] = _index_fields(
    (*_INCOME, *_BALANCE, *_CASHFLOW, *_PRICE, *_FLOW_PROXY, *_ESTIMATES, *_META)
)


def get_field(name: str) -> FieldSpec:
    """표준 필드명으로 `FieldSpec` 을 찾는다.

    Args:
        name: 표준 필드명.

    Returns:
        해당 필드의 `FieldSpec`.

    Raises:
        UnknownFieldError: `FIELDS` 에 없는 이름일 때.
    """
    try:
        return FIELDS[name]
    except KeyError:
        raise UnknownFieldError(
            f"알 수 없는 필드 '{name}'. 사용 가능한 필드는 schema.FIELDS 참조."
        ) from None


class UnknownFieldError(KeyError):
    """스키마에 없는 필드를 참조했을 때."""


# ------------------------------------------------------ PIT 규약 (모든 어댑터 공통)

# 재무 데이터의 가용성은 공시일(`datekey`)로 판단한다. 회계기간말(`calendardate`)로
# 조인하면 결산일과 공시일 사이 최대 90일의 미래 정보가 새어 들어간다. `calendardate` 는
# 정렬·성장률 계산의 순서 기준으로만 쓴다.

#: as-reported 분기. 재작성(restated) 값을 쓰면 look-ahead 가 발생한다.
DEFAULT_DIMENSION = "ARQ"

#: 13F 는 분기말 + 45일 공시. 프로바이더가 공시일을 주지 않으면 이 값으로 보정한다.
FILING_LAG_13F_DAYS = 45
