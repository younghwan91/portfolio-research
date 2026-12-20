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
- 켠 필터의 입력(일별 패널·메타)이 없으면 필터를 조용히 끄지 않고
  `MissingDataError` 로 멈춘다(CLAUDE.md §1-b). 끄려면 설정에서 명시한다.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import pandas as pd

from opt_portfolio.factor.dsl.context import MissingDataError, PanelContext
from opt_portfolio.factor.dsl.expr import F
from opt_portfolio.factor.library._composites import ALTMAN_DISTRESS, altman_z_expr
from opt_portfolio.factor.universe.membership import (
    INDEX_MEMBERSHIPS,
    LOOKAHEAD_MEMBERSHIPS,
    membership_index,
)
from opt_portfolio.factor.universe.sectors import FINANCIAL_SECTORS, wics_mask

logger = logging.getLogger(__name__)

#: ADV(평균 거래대금) 창 길이(거래일). 약 한 달이다 — `TRADING_DAYS_PER_MONTH`(21)가
#: 아니라 20 인 것은 초판부터의 값이고, 바꾸면 유니버스와 E안 수치가 달라진다.
ADV_WINDOW_DAYS = 20

#: ADV 창의 최소 관측일. 상장 직후 이보다 거래일이 적으면 ADV 가 NaN 이라 제외된다.
ADV_MIN_PERIODS = 5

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

    켠 필터의 입력이 컨텍스트에 없으면 `build_universe` 가 `MissingDataError` 를
    던진다. 필터를 끄려면 bool 은 False, 문턱은 0 또는 None 으로 명시한다.

    Attributes:
        exclude_financials: 금융·부동산 섹터(FINANCIAL_SECTORS) 제외. 메타 `sector` 필요.
        exclude_holdings: 이름에 Holding(s) 가 든 종목 제외. 미장 의미 약함 — 기본 off.
            메타 `name` 필요.
        exclude_distressed: '관리종목 제외' 대체 — Altman Z < 1.81 제외. 구성 필드가
            없으면 경고 로그를 남기고 이 필터만 건너뛴다.
        exclude_deficit_quarter: 최근 분기 순이익 ≤ 0 제외 (공시일 기준). 순이익 미확인
            (첫 공시 전·결측)도 제외한다.
        exclude_deficit_ttm: TTM 순이익 ≤ 0 제외 (공시일 기준). 4분기 미만·결측도 제외한다.
        exclude_china: 소재지가 China·Hong Kong 인 종목 제외. 메타 `location` 필요.
        exclude_ptp: PTP(이름 패턴 또는 시드 리스트) 제외. 메타 `name` 필요.
        extra_ptp_tickers: PTP 시드에 더할 티커.
        smallcap_bottom_pct: 주면 그날 시총 백분위 하위 이 비율만 남긴다 (0.2 → 하위 20%).
            백분위는 다른 필터를 거치기 **전**, 그날 시총이 있는 전 종목 기준이다.
            (0, 1] 범위. 일별 `mcap` 필요.
        min_mcap_usd: 절대 시총 하한 (USD, 0 이상). None 이면 없음. 일별 `mcap` 필요.
        max_mcap_usd: 절대 시총 상한 (USD, 0 이상). None 이면 없음. 일별 `mcap` 필요.
        min_price_usd: 최소 주가 (수정 전 종가, USD, 0 이상). 0 이면 끈다.
            일별 `closeunadj` 필요 — 수정 종가로 대체하지 않는다.
        min_adv_usd: 최소 평균 거래대금 (USD, 0 이상, 창 `ADV_WINDOW_DAYS` 거래일).
            0 이면 끈다. 일별 `volume` 필요.
        wics_industries: WICS 산업명 필터. 빈 튜플이면 전체. 메타 `sector`·`industry` 필요.
        sectors: Sharadar 섹터명 직접 지정 (WICS 대신). 빈 튜플이면 전체.
            데이터의 섹터 값에 없는 이름이면 `build_universe` 가 ValueError 를 던진다.
        index_membership: 지수 편입 조건 (`universe.membership`). 기본 "sp500" — 그날 실제
            S&P 500 구성종목만 남긴다(시점 기준, #145). None 이면 지수 조건 없음 — 시총
            밴드처럼 그날의 값으로 정의되는 유니버스용이고, 설정에 null 로 명시해야 한다.
            "sp500_ever" 는 한 번이라도 편입된 종목 전부라 **미래 정보가 섞인다**(옛 결과
            재현용, 경고). ctx.index_membership 에 그 지수의 마스크가 필요하다.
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
    min_adv_usd: float = 1_000_000.0  # ADV_WINDOW_DAYS 일 평균 거래대금

    # 산업 필터 — WICS 이름 또는 빈 튜플(전체)
    wics_industries: tuple[str, ...] = ()
    sectors: tuple[str, ...] = ()  # Sharadar 섹터명 직접 지정 (WICS 대신)

    # 지수 편입 — 기본은 시점 기준 S&P 500 (#145). 끄려면 null 을 명시한다.
    index_membership: str | None = "sp500"

    def __post_init__(self) -> None:
        """필드 조합과 범위를 검증한다.

        NaN 은 범위 비교가 모두 거짓이라 여기서 함께 걸린다(리뷰 UF-7).

        Raises:
            ValueError: index_membership 이 모르는 이름이거나,
                wics_industries 와 sectors 를 동시에 지정했거나,
                min_mcap_usd 가 max_mcap_usd 보다 크거나, 문턱이 음수·NaN 이거나,
                smallcap_bottom_pct 가 (0, 1] 밖일 때.
        """
        if self.index_membership is not None and self.index_membership not in INDEX_MEMBERSHIPS:
            raise ValueError(
                f"index_membership {self.index_membership!r} 은 모르는 이름이다 — "
                f"가능: {sorted(INDEX_MEMBERSHIPS)} 또는 null"
            )
        if self.wics_industries and self.sectors:
            raise ValueError("wics_industries 와 sectors 는 동시 지정 불가")
        for label, value in (
            ("min_price_usd", self.min_price_usd),
            ("min_adv_usd", self.min_adv_usd),
            ("min_mcap_usd", self.min_mcap_usd),
            ("max_mcap_usd", self.max_mcap_usd),
        ):
            if value is not None and not value >= 0:
                raise ValueError(f"{label}({value}) 는 0 이상이어야 합니다 — 끄려면 0 또는 None")
        if self.smallcap_bottom_pct is not None and not 0 < self.smallcap_bottom_pct <= 1:
            raise ValueError(
                f"smallcap_bottom_pct({self.smallcap_bottom_pct}) 는 (0, 1] 범위여야 합니다"
            )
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

    일별 필터는 그날 기준, 분기 필터는 공시일 기준으로 적용된다. 필터마다 제외한
    셀·종목 수를 INFO 로그로 남긴다(CLAUDE.md §1).

    결측 처리는 필터마다 다르다(`02-universe-spec.md` §1):

    - 주가·거래대금·시총(밴드·백분위)·적자 필터: 값이 확인된 종목만 통과(결측 제외).
    - 부실(Altman Z)·메타 휴리스틱(금융·중국·지주·PTP): 확인된 것만 제외(결측 통과).

    켠 필터의 입력 자체(일별 패널 또는 메타 키)가 없으면 필터를 조용히 끄지 않고
    `MissingDataError` 를 던진다. 예외는 Altman Z 하나로, 구성 필드가 없으면 경고
    로그를 남기고 부실 필터만 건너뛴다.

    메타(섹터·사명·소재지)는 현재 스냅샷이라 과거 날짜에도 현재 분류가 적용된다
    (`02-universe-spec.md` §4 알려진 한계).

    Args:
        ctx: 일별 패널·메타·재무 평가를 제공하는 패널 문맥.
        config: 유니버스 정의.

    Returns:
        close 와 같은 모양의 (date × ticker) 불리언 편입 마스크.

    Raises:
        ValueError: ctx.daily 에 close 가 없거나, config.sectors 에 데이터의 섹터 값에
            없는 이름이 있을 때.
        MissingDataError: 켠 필터에 필요한 일별 패널(closeunadj·volume·mcap)이나
            메타 키(sector·industry·name·location)가 없거나 전부 결측일 때, 지수 편입을
            켰는데 ctx.index_membership 에 그 지수가 없을 때.
    """
    close = ctx.daily.get("close")
    if close is None:
        raise ValueError("유니버스 구성에 close 가 필요합니다")
    mask = close.notna()
    logger.info(
        "유니버스 시작: %d일 × %d종목, 가격 있는 셀 %d",
        len(mask.index),
        len(mask.columns),
        _cells(mask),
    )

    # ---- 지수 편입 (시점 기준). 다른 필터보다 먼저 — 후보 자격 자체다.
    if config.index_membership is not None:
        mask = _narrow(mask, _index_mask(ctx, config.index_membership, mask), "지수 편입")

    # ---- 실현 가능성 (일별)
    if config.min_price_usd > 0:
        # 수정 종가로 대체하면 과거일수록 값이 작아져 $5 문턱이 과거 종목을 대량으로
        # 떨어뜨린다 (감사 A 1-21). 대체하지 않고 멈춘다.
        price = _require_daily(ctx, "closeunadj", "min_price_usd")
        mask = _narrow(mask, price >= config.min_price_usd, "min_price_usd")

    if config.min_adv_usd > 0:
        volume = _require_daily(ctx, "volume", "min_adv_usd")
        adv = (volume * close).rolling(ADV_WINDOW_DAYS, min_periods=ADV_MIN_PERIODS).mean()
        mask = _narrow(mask, adv >= config.min_adv_usd, "min_adv_usd")

    if config.min_mcap_usd is not None or config.max_mcap_usd is not None:
        mcap = _require_daily(ctx, "mcap", "min_mcap_usd/max_mcap_usd")
        _log_missing_mcap(mask, mcap)
        if config.min_mcap_usd is not None:
            mask = _narrow(mask, mcap >= config.min_mcap_usd, "min_mcap_usd")
        if config.max_mcap_usd is not None:
            mask = _narrow(mask, mcap <= config.max_mcap_usd, "max_mcap_usd")

    if config.smallcap_bottom_pct is not None:
        mcap = _require_daily(ctx, "mcap", "smallcap_bottom_pct")
        # 백분위는 다른 필터를 거치기 전, 그날 시총이 있는 전 종목 기준이다 (리뷰 UF-8).
        pct_rank = mcap.rank(axis=1, pct=True)
        mask = _narrow(mask, pct_rank <= config.smallcap_bottom_pct, "smallcap_bottom_pct")

    # ---- 메타 기반 (티커 단위 → 브로드캐스트)
    static = _static_mask(ctx, config, close.columns)
    # 정적 마스크를 행 방향으로 브로드캐스트한다 — D 개 복제본을 만들지 않는다 (감사 B-12).
    mask = _narrow(mask, static.to_numpy()[None, :], "메타 필터 합계")

    # ---- 재무 기반 (분기 → 공시일 기준 일별 승격). 순이익 미확인도 제외한다.
    if config.exclude_deficit_quarter:
        netinc_daily = ctx.eval_daily(F.netinc)
        mask = _narrow(mask, netinc_daily.reindex_like(close) > 0, "exclude_deficit_quarter")

    if config.exclude_deficit_ttm:
        netinc_ttm = ctx.eval_daily(F.netinc.ttm())
        mask = _narrow(mask, netinc_ttm.reindex_like(close) > 0, "exclude_deficit_ttm")

    if config.exclude_distressed:
        try:
            z = ctx.eval_daily(altman_z_expr()).reindex_like(close)
        except MissingDataError as exc:
            # 구성 필드(운전자본·유보이익 등)가 스토어에 없으면 필터를 건너뛴다
            # — 죽는 것보다 경고가 낫다. 단, 로그는 반드시 남긴다.
            logger.warning("Altman Z 필터 생략 (필드 부족): %s", exc)
        else:
            # Z 미계산(재무 미공시·금융주) 종목은 통과 — 확인된 부실만 제외
            mask = _narrow(mask, ~(z < ALTMAN_DISTRESS), f"Altman Z < {ALTMAN_DISTRESS}")

    return mask


def _index_mask(ctx: PanelContext, name: str, mask: pd.DataFrame) -> pd.DataFrame:
    """지수 편입 조건을 mask 와 같은 모양의 bool 프레임으로 만든다.

    Args:
        ctx: 패널 문맥. `index_membership[지수]` 에 (거래일 × 티커) 편입 마스크가 있어야 한다.
        name: `UniverseConfig.index_membership` 값.
        mask: 지금까지의 편입 마스크 (모양 기준).

    Returns:
        mask 와 같은 라벨의 bool 프레임. 이력에 없는 날짜·티커는 False.

    Raises:
        MissingDataError: ctx 에 그 지수의 편입 마스크가 없을 때 — 지수 조건을 조용히
            끄지 않는다 (CLAUDE.md §1-b).
    """
    index = membership_index(name)
    members = ctx.index_membership.get(index)
    if members is None:
        raise MissingDataError(
            f"유니버스 index_membership={name!r} 에 '{index}' 편입 이력이 필요한데 컨텍스트에 "
            f"없습니다 (보유: {sorted(ctx.index_membership)}). 스토어 `{index}` 표를 적재하고 "
            "`build_context(index_memberships=...)` 로 실으세요. 지수 조건을 조용히 끄지 "
            "않습니다 — 끄려면 설정에서 index_membership 을 null 로 명시하세요 (CLAUDE.md §1-b)"
        )
    aligned = members.reindex(index=mask.index, columns=mask.columns, fill_value=False)
    aligned = aligned.fillna(False).astype(bool)
    if name in LOOKAHEAD_MEMBERSHIPS:
        logger.warning(
            "유니버스 index_membership=%r — 한 번이라도 편입된 종목 전부라 미래 정보가 섞인다 "
            "(나중에 편입될 만큼 컸다는 사실이 처음부터 후보 자격이 된다, #145). 옛 결과 재현 "
            "외에는 쓰지 마라. 시점 기준은 %r 다.",
            name,
            index,
        )
        ever = aligned.any(axis=0).to_numpy()[None, :]
        return pd.DataFrame(
            ever.repeat(len(aligned.index), axis=0), index=mask.index, columns=mask.columns
        )
    return aligned


def _static_mask(ctx: PanelContext, config: UniverseConfig, columns: pd.Index) -> pd.Series:
    """메타(섹터·사명·소재지) 기반 티커 단위 편입 마스크를 만든다.

    켠 필터마다 필요한 메타 키만 꺼내고, 필터별 제외 종목 수를 로그로 남긴다.
    키 단위 부재는 예외, 종목 단위 결측은 통과(확인된 것만 제외)다.

    Args:
        ctx: 패널 문맥.
        config: 유니버스 정의.
        columns: 결과 인덱스로 쓸 티커 (close 의 열).

    Returns:
        (ticker → bool) 시리즈. True = 편입 가능.

    Raises:
        MissingDataError: 켠 필터의 메타 키가 없거나 전부 결측일 때.
        ValueError: config.sectors 에 데이터의 섹터 값에 없는 이름이 있을 때.
    """
    static = pd.Series(True, index=columns)

    if config.exclude_financials:
        sector = _require_meta(ctx, "sector", columns, "exclude_financials")
        static = _narrow_static(static, ~sector.isin(FINANCIAL_SECTORS), "금융·부동산 섹터")

    if config.exclude_holdings:
        name = _require_meta(ctx, "name", columns, "exclude_holdings").fillna("")
        holding = name.str.contains(_HOLDING_NAME, case=False, regex=True)
        static = _narrow_static(static, ~holding, "지주사 사명")

    if config.exclude_china:
        location = _require_meta(ctx, "location", columns, "exclude_china").fillna("")
        china = location.str.contains("China|Hong Kong", case=False, regex=True)
        static = _narrow_static(static, ~china, "중국·홍콩 소재지")

    if config.exclude_ptp:
        name = _require_meta(ctx, "name", columns, "exclude_ptp").fillna("")
        seeds = PTP_SEED | set(config.extra_ptp_tickers)
        by_name = name.str.contains(_PTP_NAME, case=True, regex=True)
        by_seed = pd.Series(columns.isin(seeds), index=columns)
        static = _narrow_static(static, ~(by_name | by_seed), "PTP")

    if config.wics_industries:
        sector = _require_meta(ctx, "sector", columns, "wics_industries")
        industry = _require_meta(ctx, "industry", columns, "wics_industries")
        static = _narrow_static(
            static, wics_mask(sector, industry, list(config.wics_industries)), "WICS 산업"
        )
    elif config.sectors:
        sector = _require_meta(ctx, "sector", columns, "sectors")
        # 섹터명 오타는 0종목 유니버스를 조용히 만든다 (리뷰 UF-7). 어휘는 하드코딩하지
        # 않고 데이터(전체 메타)의 섹터 값에서 읽는다 — 벤더 표기를 추측하지 않는다(§4).
        known = {str(s) for s in ctx.meta["sector"].dropna().unique()}
        unknown = sorted(set(config.sectors) - known)
        if unknown:
            raise ValueError(f"데이터에 없는 섹터명 {unknown} — 데이터의 섹터: {sorted(known)}")
        static = _narrow_static(static, sector.isin(config.sectors), "섹터 지정")

    return static


def _require_daily(ctx: PanelContext, field: str, option: str) -> pd.DataFrame:
    """켠 필터에 필요한 일별 패널을 꺼낸다. 없으면 필터를 끄지 않고 멈춘다.

    Args:
        ctx: 패널 문맥.
        field: 일별 필드명 (closeunadj·volume·mcap).
        option: 이 필드를 요구하는 UniverseConfig 필드명 (오류 메시지용).

    Returns:
        (date × ticker) 일별 프레임.

    Raises:
        MissingDataError: ctx.daily 에 field 가 없을 때 (리뷰 UF-1, 감사 A 1-21).
    """
    frame = ctx.daily.get(field)
    if frame is None:
        raise MissingDataError(
            f"유니버스 필터 {option} 에 일별 '{field}' 패널이 필요합니다 "
            f"(보유: {sorted(ctx.daily)}). 방어 필터를 조용히 끄지 않습니다 — "
            f"끄려면 설정에서 {option} 를 0 또는 None 으로 명시하세요 (CLAUDE.md §1-b)"
        )
    return frame


def _require_meta(ctx: PanelContext, key: str, columns: pd.Index, option: str) -> pd.Series:
    """켠 필터에 필요한 티커 메타 열을 columns 순서로 꺼낸다.

    키가 없거나 값이 전부 결측이면 그 필터가 모든 종목을 통과시켜 조용히 꺼지므로
    멈춘다. 일부 종목의 결측은 그대로 둔다(호출자가 '확인된 것만 제외'로 처리).

    Args:
        ctx: 패널 문맥.
        key: 메타 키 (sector·industry·name·location).
        columns: 결과 인덱스로 쓸 티커.
        option: 이 키를 요구하는 UniverseConfig 필드명 (오류 메시지용).

    Returns:
        (ticker → 값) 시리즈. 메타에 없는 종목은 NaN.

    Raises:
        MissingDataError: 메타에 key 가 없거나 전부 결측일 때 (리뷰 UF-1).
    """
    series = ctx.meta.get(key)
    if series is None or not series.notna().any():
        raise MissingDataError(
            f"유니버스 필터 {option} 에 메타 '{key}' 가 필요한데 "
            f"{'없습니다' if series is None else '전부 결측입니다'} (TICKERS 미적재?). "
            f"방어 필터를 조용히 끄지 않습니다 — 끄려면 설정에서 {option} 를 명시적으로 "
            "끄세요 (CLAUDE.md §1-b)"
        )
    aligned = series.reindex(columns)
    n_missing = int(aligned.isna().sum())
    if n_missing:
        logger.info(
            "메타 '%s' 결측 %d/%d종목 — %s 판정에서 통과(확인된 것만 제외)",
            key,
            n_missing,
            len(columns),
            option,
        )
    return aligned


def _cells(mask: pd.DataFrame) -> int:
    """편입 마스크의 True 셀 수. 정렬로 생긴 결측 칸은 세지 않는다.

    Args:
        mask: (date × ticker) 편입 마스크.

    Returns:
        True 셀 수.
    """
    return int(mask.eq(True).to_numpy().sum())


def _narrow(mask: pd.DataFrame, keep: object, label: str) -> pd.DataFrame:
    """마스크에 조건을 AND 하고 줄어든 셀·종목 수를 로그로 남긴다 (리뷰 UF-2).

    결합은 예전 `mask &= keep` 과 같다 — pandas `&`(라벨 정렬) 뒤 mask 의 라벨로
    되돌린다. 로그의 '전 기간 제외'는 결합 전에는 하루라도 편입됐는데 결합 뒤
    하루도 편입되지 않는 종목 수다.

    Args:
        mask: 현재 (date × ticker) 편입 마스크.
        keep: 남길 조건 — 같은 모양의 불리언 프레임 또는 (1 × ticker) 배열.
        label: 로그에 쓸 필터 이름.

    Returns:
        mask 와 같은 라벨의 mask & keep.
    """
    before_cells = _cells(mask)
    before_any = mask.eq(True).any()
    narrowed: pd.DataFrame = (mask & keep).reindex_like(mask)
    after_any = narrowed.eq(True).any()
    lost_tickers = int((before_any & ~after_any).sum())
    after_cells = _cells(narrowed)
    logger.info(
        "유니버스 필터 [%s]: 편입 셀 %d → %d (−%d), 전 기간 제외 %d종목",
        label,
        before_cells,
        after_cells,
        before_cells - after_cells,
        lost_tickers,
    )
    return narrowed


def _narrow_static(static: pd.Series, keep: pd.Series, label: str) -> pd.Series:
    """티커 단위 마스크에 조건을 AND 하고 새로 빠진 종목 수를 로그로 남긴다.

    Args:
        static: 현재 (ticker → bool) 마스크.
        keep: 남길 조건 (ticker → bool). 같은 인덱스여야 한다.
        label: 로그에 쓸 필터 이름.

    Returns:
        static & keep.
    """
    narrowed = static & keep.astype(bool)
    logger.info(
        "유니버스 메타 필터 [%s]: %d → %d종목",
        label,
        int(static.sum()),
        int(narrowed.sum()),
    )
    return narrowed


def _log_missing_mcap(mask: pd.DataFrame, mcap: pd.DataFrame) -> None:
    """시총 밴드가 시총 결측 셀을 제외한다는 사실을 수치로 남긴다.

    보통주 약 6% 는 시총 결측이 정상이다(CLAUDE.md §2). 밴드는 확인된 시총만
    판정하므로 이들은 빠진다 — 그 규모를 드러낸다 (리뷰 UF-2).

    Args:
        mask: 현재 (date × ticker) 편입 마스크.
        mcap: (date × ticker) 일별 시총.
    """
    missing = mcap.reindex_like(mask).isna() & mask
    n_cells = _cells(missing)
    if n_cells:
        logger.info(
            "시총 밴드: 시총 결측 %d셀(%d종목)을 제외 — 확인된 시총만 판정",
            n_cells,
            int(missing.any().sum()),
        )
