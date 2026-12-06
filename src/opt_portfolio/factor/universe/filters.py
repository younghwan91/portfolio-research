"""
유니버스 필터 — 요청된 퀀터스식 필터의 미장 구현

퀀트 관점:
- 유동성·페니스톡 필터는 알파가 아니라 **실현 가능성**이다. 이걸 끄면
  백테스트는 체결 불가능한 종목에서 수익을 만든다.
- 적자기업 필터는 분기 데이터의 **공시일 기준**으로 적용해야 한다.
  회계기간말 기준으로 걸면 실적 발표 전에 적자를 '미리 알고' 빼는
  look-ahead 가 된다 — ctx.eval_daily() 가 이를 보장한다.
- PTP 필터는 백테스트 성과에 안 잡히는 실비용(매도액 10% 원천징수)
  방어다. 종목 식별은 IRS 공식 리스트가 정답이며, 여기의 이름 패턴 +
  시드 리스트는 휴리스틱이다 — 실전 전에 브로커 리스트로 검증할 것.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import pandas as pd

from opt_portfolio.factor.dsl.context import MissingDataError, PanelContext
from opt_portfolio.factor.dsl.expr import F
from opt_portfolio.factor.library._composites import ALTMAN_DISTRESS, altman_z_expr
from opt_portfolio.factor.universe.sectors import FINANCIAL_SECTORS, wics_mask

logger = logging.getLogger(__name__)

#: 대표적 PTP (IRS Sec.1446(f) 대상) 시드 — 휴리스틱 보조용, 완전 목록 아님
PTP_SEED = frozenset(
    {
        "ET",
        "EPD",
        "MPLX",
        "PAA",
        "WES",
        "AM",
        "CQP",
        "ARLP",
        "SUN",
        "NS",
        "GLP",
        "USAC",
        "DKL",
        "HESM",
        "MMP",
        "BSM",
        "CAPL",
        "GEL",
        "NGL",
    }
)

#: 지주사/PTP 이름 패턴 (비캡처 그룹 — str.contains 경고 방지)
_PTP_NAME = r"\b(?:L\.?P\.?|Partners)\b"
_HOLDING_NAME = r"\bHold(?:ing|ings)\b"


@dataclass(frozen=True)
class UniverseConfig:
    """유니버스 정의 — 전부 요청된 UI 항목의 미장 대응.

    Attributes:
        exclude_financials: 금융·부동산 섹터(FINANCIAL_SECTORS) 제외.
        exclude_holdings: 이름에 Holding(s) 가 든 종목 제외. 미장 의미 약함 — 기본 off.
        exclude_distressed: '관리종목 제외' 대체 — Altman Z < 1.81 제외.
        exclude_deficit_quarter: 최근 분기 순이익 ≤ 0 제외 (공시일 기준).
        exclude_deficit_ttm: TTM 순이익 ≤ 0 제외 (공시일 기준).
        exclude_china: 소재지가 China·Hong Kong 인 종목 제외.
        exclude_ptp: PTP(이름 패턴 또는 시드 리스트) 제외.
        extra_ptp_tickers: PTP 시드에 더할 티커.
        smallcap_bottom_pct: 주면 그날 시총 백분위 하위 이 비율만 남긴다 (0.2 → 하위 20%).
        min_mcap_usd: 절대 시총 하한 (USD). None 이면 없음.
        max_mcap_usd: 절대 시총 상한 (USD). None 이면 없음.
        min_price_usd: 최소 주가 (수정 전 종가, USD). 0 이면 끈다.
        min_adv_usd: 최소 20일 평균 거래대금 (USD). 0 이면 끈다.
        wics_industries: WICS 산업명 필터. 빈 튜플이면 전체.
        sectors: Sharadar 섹터명 직접 지정 (WICS 대신). 빈 튜플이면 전체.
    """

    # 일반 필터
    exclude_financials: bool = True
    exclude_holdings: bool = False  # 미장 의미 약함 — 기본 off
    exclude_distressed: bool = True  # '관리종목 제외' 대체: Altman Z < 1.81
    exclude_deficit_quarter: bool = False  # 최근 분기 순이익 ≤ 0
    exclude_deficit_ttm: bool = False  # TTM 순이익 ≤ 0
    exclude_china: bool = True
    exclude_ptp: bool = True
    extra_ptp_tickers: tuple[str, ...] = ()
    smallcap_bottom_pct: float | None = None  # 0.2 → 시총 하위 20% 만

    # 절대 시총 밴드 — "기관이 못 건드는 구간"의 조작적 정의.
    # 상대 백분위(smallcap_bottom_pct)는 유니버스가 바뀌면 기준이 흔들린다
    # (S&P500 하위 20% 는 여전히 수십억 달러다). 기관 접근 불가는 절대
    # 규모의 문제이므로 밴드로 지정한다. 하한은 선택이 아니라 방어다 —
    # Hou·Xue·Zhang(2020)이 보인 대로, 체결 불가능한 초소형이 극단 분위수를
    # 채우면 균등가중 백테스트가 조용히 부풀려진다.
    min_mcap_usd: float | None = None
    max_mcap_usd: float | None = None

    # 실현 가능성 필터 (요청에 없지만 기본 on — 끄려면 명시적으로)
    min_price_usd: float = 5.0  # 수정 전 종가 기준
    min_adv_usd: float = 1_000_000.0  # 20일 평균 거래대금

    # 산업 필터 — WICS 이름 또는 빈 튜플(전체)
    wics_industries: tuple[str, ...] = ()
    sectors: tuple[str, ...] = ()  # Sharadar 섹터명 직접 지정 (WICS 대신)

    def __post_init__(self) -> None:
        """필드 조합을 검증한다.

        Raises:
            ValueError: wics_industries 와 sectors 를 동시에 지정했거나,
                min_mcap_usd 가 max_mcap_usd 보다 클 때.
        """
        if self.wics_industries and self.sectors:
            raise ValueError("wics_industries 와 sectors 는 동시 지정 불가")
        if (
            self.min_mcap_usd is not None
            and self.max_mcap_usd is not None
            and self.min_mcap_usd > self.max_mcap_usd
        ):
            raise ValueError(
                f"min_mcap_usd({self.min_mcap_usd:,.0f}) 가 "
                f"max_mcap_usd({self.max_mcap_usd:,.0f}) 보다 큽니다 — 빈 유니버스가 됩니다"
            )


def build_universe(ctx: PanelContext, config: UniverseConfig) -> pd.DataFrame:
    """(date × ticker) 불리언 마스크.

    일별 필터는 그날 기준, 분기 필터는 공시일 기준으로 적용된다.
    필요한 일별 패널(volume·mcap)이나 메타가 없으면 그 필터는 적용되지 않는다.
    Altman Z 구성 필드가 없으면 부실 필터를 건너뛰고 경고 로그를 남긴다.

    Args:
        ctx: 일별 패널·메타·재무 평가를 제공하는 패널 문맥.
        config: 유니버스 정의.

    Returns:
        close 와 같은 모양의 (date × ticker) 불리언 편입 마스크.

    Raises:
        ValueError: ctx.daily 에 close 가 없을 때.
    """
    close = ctx.daily.get("close")
    if close is None:
        raise ValueError("유니버스 구성에 close 가 필요합니다")
    mask = close.notna()

    # ---- 실현 가능성 (일별)
    if config.min_price_usd > 0:
        price = ctx.daily.get("closeunadj", close)
        mask &= price >= config.min_price_usd

    if config.min_adv_usd > 0 and "volume" in ctx.daily:
        adv = (ctx.daily["volume"] * close).rolling(20, min_periods=5).mean()
        mask &= adv >= config.min_adv_usd

    if (config.min_mcap_usd is not None or config.max_mcap_usd is not None) and "mcap" in ctx.daily:
        mcap = ctx.daily["mcap"]
        if config.min_mcap_usd is not None:
            mask &= mcap >= config.min_mcap_usd
        if config.max_mcap_usd is not None:
            mask &= mcap <= config.max_mcap_usd

    if config.smallcap_bottom_pct is not None and "mcap" in ctx.daily:
        pct_rank = ctx.daily["mcap"].rank(axis=1, pct=True)
        mask &= pct_rank <= config.smallcap_bottom_pct

    # ---- 메타 기반 (티커 단위 → 브로드캐스트)
    static = pd.Series(True, index=close.columns)

    sector = _meta(ctx, "sector", close.columns)
    industry = _meta(ctx, "industry", close.columns)
    name = _meta(ctx, "name", close.columns).fillna("")
    location = _meta(ctx, "location", close.columns).fillna("")

    if config.exclude_financials:
        static &= ~sector.isin(FINANCIAL_SECTORS)

    if config.exclude_holdings:
        static &= ~name.str.contains(_HOLDING_NAME, case=False, regex=True)

    if config.exclude_china:
        static &= ~location.str.contains("China|Hong Kong", case=False, regex=True)

    if config.exclude_ptp:
        ptp = name.str.contains(_PTP_NAME, case=True, regex=True) | close.columns.isin(
            PTP_SEED | set(config.extra_ptp_tickers)
        ).astype(bool)
        static &= ~pd.Series(ptp, index=close.columns)

    if config.wics_industries:
        static &= wics_mask(sector, industry, list(config.wics_industries))
    elif config.sectors:
        static &= sector.isin(config.sectors)

    mask &= pd.DataFrame(
        [static.to_numpy()] * len(mask.index), index=mask.index, columns=mask.columns
    )

    # ---- 재무 기반 (분기 → 공시일 기준 일별 승격)
    if config.exclude_deficit_quarter:
        netinc_daily = ctx.eval_daily(F.netinc)
        mask &= netinc_daily.reindex_like(close) > 0

    if config.exclude_deficit_ttm:
        netinc_ttm = ctx.eval_daily(F.netinc.ttm())
        mask &= netinc_ttm.reindex_like(close) > 0

    if config.exclude_distressed:
        try:
            z = ctx.eval_daily(altman_z_expr()).reindex_like(close)
        except MissingDataError as exc:
            # 구성 필드(운전자본·유보이익 등)가 스토어에 없으면 필터를 건너뛴다
            # — 죽는 것보다 경고가 낫다. 단, 로그는 반드시 남긴다.
            logger.warning("Altman Z 필터 생략 (필드 부족): %s", exc)
        else:
            # Z 미계산(재무 미공시·금융주) 종목은 통과 — 확인된 부실만 제외
            mask &= ~(z < ALTMAN_DISTRESS)

    return mask


def _meta(ctx: PanelContext, key: str, columns: pd.Index) -> pd.Series:
    """티커 메타 열 하나를 columns 순서로 꺼낸다.

    Args:
        ctx: 패널 문맥.
        key: 메타 키 (sector·industry·name·location 등).
        columns: 결과 인덱스로 쓸 티커.

    Returns:
        (ticker → 값) 시리즈. 키가 없으면 전부 NA 인 object 시리즈.
    """
    series = ctx.meta.get(key)
    if series is None:
        return pd.Series(pd.NA, index=columns, dtype="object")
    return series.reindex(columns)
