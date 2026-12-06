"""
섹터 분류 — Sharadar 섹터 체계 + WICS(한국) 매핑

Sharadar TICKERS 테이블은 Morningstar 스타일 11개 섹터를 쓴다.
요청된 26개 WICS 산업 분류를 이 체계로 매핑해, 한국 플랫폼의
사고방식 그대로 유니버스를 정의할 수 있게 한다.

주의: WICS 는 한국 시장 구조를 반영한 분류라 1:1 대응이 없는 항목이 있다
(조선·상사 등). 매핑은 (섹터, 산업 키워드) 쌍이며, 키워드가 있으면
industry 문자열 부분일치로 좁힌다. 정밀 분류가 필요하면 siccode 를 쓸 것.
"""

from __future__ import annotations

import logging

import pandas as pd

logger = logging.getLogger(__name__)

#: '금융주 제외' 필터 대상
FINANCIAL_SECTORS = frozenset({"Financial Services", "Real Estate"})

#: WICS 산업명 → (섹터, industry 부분일치 키워드 튜플)
#: 키워드 () 는 섹터 전체를 의미한다.
WICS_TO_SECTOR: dict[str, tuple[str, tuple[str, ...]]] = {
    "건강관리": ("Healthcare", ()),
    "자동차": ("Consumer Cyclical", ("Auto",)),
    "화장품,의류,완구": ("Consumer Cyclical", ("Apparel", "Personal", "Leisure")),
    "보험": ("Financial Services", ("Insurance",)),
    "필수소비재": ("Consumer Defensive", ()),
    "운송": ("Industrials", ("Airlines", "Railroads", "Trucking", "Marine", "Logistics")),
    "상사,자본재": ("Industrials", ("Conglomerates", "Capital", "Distribution")),
    "비철,목재등": ("Basic Materials", ("Aluminum", "Copper", "Lumber", "Paper", "Metals")),
    "화학": ("Basic Materials", ("Chemicals",)),
    "건설,건축관련": ("Industrials", ("Construction", "Building", "Engineering")),
    "에너지": ("Energy", ()),
    "기계": ("Industrials", ("Machinery", "Tools")),
    "철강": ("Basic Materials", ("Steel",)),
    "반도체": ("Technology", ("Semiconductor",)),
    "IT하드웨어": ("Technology", ("Hardware", "Computer", "Electronic")),
    "통신서비스": ("Communication Services", ("Telecom",)),
    "증권": ("Financial Services", ("Capital Markets", "Brokers", "Asset Management")),
    "디스플레이": ("Technology", ("Display", "Optical")),
    "IT가전": ("Technology", ("Consumer Electronics",)),
    "소매(유통)": ("Consumer Cyclical", ("Retail", "Department", "Specialty")),
    "유틸리티": ("Utilities", ()),
    "미디어,교육": ("Communication Services", ("Media", "Entertainment", "Education")),
    "은행": ("Financial Services", ("Banks",)),
    "호텔,레저서비스": ("Consumer Cyclical", ("Lodging", "Resorts", "Restaurants", "Gambling")),
    "소프트웨어": ("Technology", ("Software", "Information Technology")),
    "조선": ("Industrials", ("Marine Shipping", "Aerospace")),  # 미장 근사 — 순수 조선업 부재
}


def wics_mask(
    sector: pd.Series,
    industry: pd.Series,
    selected: list[str],
) -> pd.Series:
    """선택된 WICS 산업명 목록 → 티커 불리언 마스크.

    WICS 산업마다 대응 섹터에 속하고, 키워드가 있으면 industry 가 그중 하나를
    부분일치(대소문자 무시)하는 티커를 True 로 하며, 산업들의 결과를 OR 한다.

    매핑은 실데이터 industry 분포로 검증되지 않았다(리뷰 SEC-1). 그래서 한 종목도
    잡지 못한 WICS 산업과 0종목 결과는 경고 로그로 드러낸다(리뷰 SEC-2) — 매핑이
    벤더 표기와 어긋나면 빈 유니버스가 조용히 만들어지기 때문이다.

    Args:
        sector: (ticker → 섹터 라벨) 시리즈 (PanelContext.meta).
        industry: (ticker → industry 라벨) 시리즈 (PanelContext.meta). NaN 은 빈 문자열로 본다.
        selected: WICS 산업명. 전체 선택이면 이 함수를 부르지 말 것.

    Returns:
        sector 와 같은 인덱스(ticker)의 불리언 시리즈.

    Raises:
        KeyError: selected 에 WICS_TO_SECTOR 에 없는 산업명이 있을 때.
    """
    unknown = [w for w in selected if w not in WICS_TO_SECTOR]
    if unknown:
        raise KeyError(f"알 수 없는 WICS 산업명: {unknown}")

    mask = pd.Series(False, index=sector.index)
    for wics in selected:
        target_sector, keywords = WICS_TO_SECTOR[wics]
        hit = sector.eq(target_sector)
        if keywords:
            pattern = "|".join(keywords)
            hit &= industry.fillna("").str.contains(pattern, case=False, regex=True)
        if not hit.any():
            logger.warning(
                "WICS '%s' → (%s, %s) 에 해당하는 종목이 없습니다 — 매핑과 데이터 표기를 확인",
                wics,
                target_sector,
                keywords or "섹터 전체",
            )
        mask |= hit
    if selected and not mask.any():
        logger.warning("WICS 산업 %s 선택 결과가 0종목입니다 — 빈 유니버스", list(selected))
    return mask
