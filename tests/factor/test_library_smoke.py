"""등록된 전 팩터 스모크 테스트 — 리뷰 GR-1·AC-1 의 재발 방지 (이슈 #96).

GR-1(`DIVYIELD_GROWTH_*` 가 평가할 때마다 `GridError`)과 AC-1(`MA_ACCEL_3_3_10` 이 항상 0)은
등록은 성공하고 평가에서만 드러났다. 연구 스크립트가 팩터별 예외를 삼켜서 몇 달 동안 아무도
몰랐고, 그동안 두 팩터는 카탈로그와 DSR 시도 수에만 들어갔다.

여기서는 스키마의 **모든** 필드를 난수로 채운 합성 스토어에서 레지스트리의 전 팩터를
파이프라인 진입점(`FactorSpec.score_panel`)으로 평가하고, 예외 없이 신호일 횡단면에 서로 다른
값이 나오는지 본다. 공용 `synth_store` 픽스처는 필드 일부만 채우고 결정론적 추세라
(예: `equity` 상수) 이 검사에 쓸 수 없다.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

import numpy as np
import pandas as pd
import pytest

import opt_portfolio.factor.library as library
from opt_portfolio.factor.data.store import (
    ESTIMATE_FIELDS,
    FUND_FIELDS,
    INSIDER_FIELDS,
    INSTITUTION_FIELDS,
    PITStore,
)
from opt_portfolio.factor.dsl.context import PanelContext
from opt_portfolio.factor.dsl.registry import REGISTRY

BENCH = "SPY"
TICKERS = [f"S{i:02d}" for i in range(30)]
SECTORS = ["Technology", "Healthcare", "Industrials"]
#: 35분기 — `COMPOSITE_DEBT_ISSUANCE` 가 20분기 전 값을 쓴다.
QUARTERS = pd.date_range("2011-03-31", "2019-09-30", freq="QE")
#: 약 4년 — `SHARPE_MOM_200D` 는 200일 창 + 200일 lag 가 필요하다.
DAYS = pd.bdate_range("2016-01-04", "2019-12-31")

#: 현금 유출이라 음수로 기록되는 필드 (Sharadar 규약)
_OUTFLOWS = {"ncfdiv", "capex"}
#: 부호가 섞이는 필드
_SIGNED = {"ncfcommon", "ncfdebt", "insider_net_shares"}

#: 등록에서 뺀 팩터 — 다시 들어오면 안 된다.
REMOVED = {
    "DIVYIELD_GROWTH_QOQ": "GR-1: 일별 그리드 base 의 qoq — 매번 GridError",
    "DIVYIELD_GROWTH_YOY": "GR-1: 일별 그리드 base 의 yoy — 매번 GridError",
    "MA_ACCEL_3_3_10": "AC-1: MA63/MA63 ≡ 1 — 항상 0",
    "CLOSE_UNADJ": "PR-8: 필터 입력이지 팩터가 아니다",
}


def _quarterly_rows(
    rng: np.random.Generator, fields: list[str], lag_days: tuple[int, int]
) -> pd.DataFrame:
    """(ticker, calendardate) 마다 모든 필드를 독립 난수로 채운 분기 행.

    Args:
        rng: 난수 생성기.
        fields: 채울 표준 필드명.
        lag_days: 공시 지연 범위 [하한, 상한) 일.

    Returns:
        ticker·calendardate·datekey·dimension 과 필드 컬럼을 가진 프레임.
    """
    frames = []
    for ticker in TICKERS:
        values = rng.lognormal(np.log(1e8), 0.4, (len(QUARTERS), len(fields)))
        frame = pd.DataFrame(values, columns=fields)
        for name in fields:
            if name in _OUTFLOWS:
                frame[name] = -frame[name]
            elif name in _SIGNED:
                frame[name] = frame[name] * rng.choice([-1.0, 1.0], len(QUARTERS))
        lags = pd.to_timedelta(rng.integers(lag_days[0], lag_days[1], len(QUARTERS)), unit="D")
        frame["ticker"] = ticker
        frame["calendardate"] = QUARTERS
        frame["datekey"] = QUARTERS + lags
        frame["dimension"] = "ARQ"
        frames.append(frame)
    return pd.concat(frames, ignore_index=True)


def _populate(store: PITStore, seed: int = 96) -> None:
    """스키마의 모든 분기·일별 필드와 티커 메타를 채운다.

    Args:
        store: 빈 스토어.
        seed: 난수 시드.
    """
    rng = np.random.default_rng(seed)
    names = [*TICKERS, BENCH]
    shape = (len(DAYS), len(names))

    rets = rng.normal(0.0003, 0.02, shape)
    close = pd.DataFrame(50.0 * np.exp(np.cumsum(rets, axis=0)), index=DAYS, columns=names)
    shares = rng.uniform(5e7, 5e8, len(names))
    daily = {
        "close": close,
        "closeunadj": close,
        "open": close,
        "high": close * 1.01,
        "low": close * 0.99,
        "volume": pd.DataFrame(rng.lognormal(np.log(1e6), 0.5, shape), index=DAYS, columns=names),
        "mcap": close * shares,
        "ev": close * shares * 1.1,
        "dividends": pd.DataFrame(0.0, index=DAYS, columns=names),
        "short_interest": pd.DataFrame(rng.uniform(1e6, 2e7, shape), index=DAYS, columns=names),
    }
    prices = pd.concat([frame.stack().rename(name) for name, frame in daily.items()], axis=1)
    store.upsert_prices(prices.rename_axis(["date", "ticker"]).reset_index())

    store.upsert_fundamentals(_quarterly_rows(rng, FUND_FIELDS, (30, 80)))
    store.upsert_institutions(_quarterly_rows(rng, INSTITUTION_FIELDS, (45, 76)))
    store.upsert_insiders(_quarterly_rows(rng, INSIDER_FIELDS, (3, 4)))
    store.upsert_estimates(_quarterly_rows(rng, ESTIMATE_FIELDS, (1, 30)))

    store.upsert_tickers(
        pd.DataFrame(
            {
                "ticker": names,
                "sector": [SECTORS[i % len(SECTORS)] for i in range(len(names))],
                "industry": "Software - Application",
                "location": "California; U.S.A",
                "category": ["Domestic Common Stock"] * len(TICKERS) + ["ETF"],
                "name": [f"{t} Inc" for t in names],
                "siccode": "7372",
                "is_delisted": "N",
            }
        )
    )


@pytest.fixture(scope="module")
def full_ctx() -> Iterator[PanelContext]:
    """모든 필드가 채워진 합성 스토어의 컨텍스트 (벤치마크 포함).

    Yields:
        `PITStore.build_context(benchmark=SPY)` — 스토어 경로를 그대로 탄다.
    """
    store = PITStore(":memory:")
    _populate(store)
    yield store.build_context(benchmark=BENCH)
    store.close()


@pytest.fixture(scope="module")
def signal_dates(full_ctx: PanelContext) -> pd.DatetimeIndex:
    """마지막 6개월의 월말 거래일.

    Args:
        full_ctx: 합성 스토어 컨텍스트.

    Returns:
        거래일 캘린더에 있는 신호일 6개.
    """
    cal = full_ctx.trading_calendar
    month_last = pd.Series(cal, index=cal).groupby(cal.to_period("M")).max()
    return pd.DatetimeIndex(month_last.to_numpy()[-6:])


_FACTORS = sorted(spec.name for spec in REGISTRY.all())


@pytest.mark.parametrize("name", _FACTORS)
def test_every_registered_factor_scores_and_varies(
    name: str, full_ctx: PanelContext, signal_dates: pd.DatetimeIndex
) -> None:
    """GR-1·AC-1: 전 팩터가 예외 없이 평가되고 신호일 횡단면이 상수가 아니다."""
    spec = REGISTRY.get(name)
    scores = spec.score_panel(full_ctx, signal_dates)

    assert scores.index.equals(signal_dates)
    varies = [np.unique(row[np.isfinite(row)]).size > 1 for row in scores.to_numpy(dtype=float)]
    assert any(varies), f"{name}: 신호일 횡단면 값이 전부 같거나 결측 — {spec.formula()}"


@pytest.mark.parametrize("name", sorted(REMOVED))
def test_removed_factors_stay_out_of_catalogue(name: str) -> None:
    """GR-1·AC-1·PR-8: 평가할 수 없거나 상수이거나 팩터가 아닌 항목은 등록하지 않는다."""
    assert name not in REGISTRY, REMOVED[name]


#: 카테고리 → 그 카테고리만 등록하는 모듈 (모듈 docstring 의 "(N개)" 를 대조한다)
_SINGLE_CATEGORY_MODULES = {
    "price": library.price,
    "growth": library.growth,
    "acceleration": library.acceleration,
    "flow_proxy": library.flow_proxy,
}


@pytest.mark.parametrize("category", sorted(_SINGLE_CATEGORY_MODULES))
def test_module_docstring_count_matches_registry(category: str) -> None:
    """PR-6: 모듈 docstring 의 팩터 수가 실제 등록 수와 같다 ("27개" 라 적고 24개였다)."""
    doc = _SINGLE_CATEGORY_MODULES[category].__doc__ or ""
    match = re.search(r"\((\d+)개\)", doc)
    assert match is not None, f"{category} 모듈 docstring 에 '(N개)' 가 없다"
    assert int(match.group(1)) == len(REGISTRY.by_category(category))  # type: ignore[arg-type]
