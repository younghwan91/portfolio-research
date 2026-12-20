"""가치·퀄리티·실험·OAP 라이브러리 회귀 테스트 — 이슈 #96 (G-lib-a).

각 테스트가 고정하는 리뷰 ID 를 docstring 에 적었다. 개수 대조(모듈·문서)를 빼면 전부
예전 코드에서 실패한다.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import ModuleType

import numpy as np
import pandas as pd
import pytest

import opt_portfolio.factor.library as library
from opt_portfolio.factor.dsl.context import PanelContext
from opt_portfolio.factor.dsl.expr import reciprocal
from opt_portfolio.factor.dsl.registry import REGISTRY, FactorSpec

QUARTERS = pd.date_range("2018-03-31", periods=10, freq="QE")
LAG = pd.Timedelta(days=45)
CAL = pd.bdate_range("2018-01-01", "2020-12-31")
#: 마지막 분기가 공시된 뒤의 거래일
LAST_DAY = CAL[-1]
REPO = Path(__file__).resolve().parents[2]


def _ctx(
    quarterly: dict[str, pd.DataFrame], daily: dict[str, pd.DataFrame] | None = None
) -> PanelContext:
    """분기 필드(분기말 + 45일 공시)와 일별 필드를 든 컨텍스트.

    Args:
        quarterly: {필드명: (calendardate × ticker) 프레임}.
        daily: {필드명: (거래일 × ticker) 프레임}. 없으면 분기 필드만.

    Returns:
        `PanelContext` — 일별 필드가 있으면 캘린더는 `CAL`.
    """
    like = next(iter(quarterly.values()))
    avail = pd.DataFrame(dict.fromkeys(like.columns, like.index + LAG), index=like.index)
    if daily is None:
        return PanelContext(quarterly=quarterly, availability=avail)
    return PanelContext(quarterly=quarterly, availability=avail, daily=daily, calendar=CAL)


def _const(values: dict[str, float]) -> pd.DataFrame:
    """종목마다 매 분기 같은 값인 분기 프레임.

    Args:
        values: {ticker: 값}.

    Returns:
        (QUARTERS × ticker) 프레임.
    """
    return pd.DataFrame(dict(values), index=QUARTERS, dtype=float)


def _last_quarter(name: str, ctx: PanelContext) -> pd.Series:
    """팩터 원식(꼬리 없음)의 마지막 분기 행.

    Args:
        name: 등록된 팩터명.
        ctx: 분기 필드만 든 컨텍스트.

    Returns:
        ticker → 값.
    """
    panel = REGISTRY.get(name).expr.eval(ctx)
    assert panel.grid == "quarterly"
    return panel.data.iloc[-1]


# ------------------------------------------------- 음수 분모 가드 (QL-2·EX-3·OA-4)

#: 두 종목의 기본 분기 값 — 모든 가드 팩터가 POS 에서 유한하다(ROCE 의 사용자본 50).
BASE: dict[str, float] = {
    "netinc": 100.0,
    "ncfo": 100.0,
    "debt": 100.0,
    "retearn": 100.0,
    "assets": 100.0,
    "liabilitiesc": 50.0,
    "rnd": 100.0,
    "opinc": 100.0,
    "gp": 100.0,
    "sgna": 100.0,
    "ebit": 100.0,
    "taxexp": 20.0,
    "invcap": 100.0,
    "equity": 100.0,
}

#: 가드가 걸린 분기 팩터 → NEG 종목에서 분모를 0 이하로 만드는 필드 값.
GUARDED: dict[str, dict[str, float]] = {
    "DEBT_RATIO": {"equity": -50.0},
    "ROE": {"equity": -50.0},
    "ROE_TTM": {"equity": -50.0},
    "GP_E": {"equity": -50.0},
    "AC_E": {"equity": -50.0},
    "RETENTION": {"equity": -50.0},
    "ROIC": {"invcap": -50.0},
    "GPIC": {"invcap": -50.0},
    "RIC": {"invcap": -50.0},
    "ROCE": {"liabilitiesc": 300.0},
    "RND_GP": {"gp": -50.0},
    "RND_OPINC": {"opinc": -50.0},
    "RND_NETINC": {"netinc": -50.0},
    "SGNA_GP": {"gp": -50.0},
    "TAX_EBIT": {"ebit": -50.0},
    "BOOK_LEVERAGE": {"equity": -50.0},
    "CH_EQUITY": {"equity": -50.0},
}


@pytest.mark.parametrize("name", sorted(GUARDED))
def test_non_positive_denominator_is_nan(name: str) -> None:
    """QL-2·EX-3·OA-4: 0 이하 분모는 NaN — 예전에는 부호가 뒤집힌 유한값이었다."""
    neg = GUARDED[name]
    quarterly = {f: _const({"POS": v, "NEG": neg.get(f, v)}) for f, v in BASE.items()}
    last = _last_quarter(name, _ctx(quarterly))

    assert np.isfinite(last["POS"]), name
    assert np.isnan(last["NEG"]), f"{name}: 0 이하 분모에서 {last['NEG']}"


def test_negative_equity_no_longer_tops_debt_ratio() -> None:
    """QL-2: 자본잠식 기업이 차입금비율(direction −1) 최상위로 오지 않는다."""
    quarterly = {
        "debt": _const({"SAFE": 50.0, "LEVERED": 300.0, "WIPED": 50.0}),
        "equity": _const({"SAFE": 100.0, "LEVERED": 100.0, "WIPED": -10.0}),
    }
    ratio = _last_quarter("DEBT_RATIO", _ctx(quarterly))
    score = -ratio  # direction −1

    assert score.idxmax() == "SAFE"
    assert np.isnan(score["WIPED"])  # 예전: −(50 / −10) = +5 로 1위


# ------------------------------------------------------ TTM 비율의 분모 (QL-5)


@pytest.mark.parametrize(
    ("name", "flow", "stock"),
    [
        ("ROE_TTM", "netinc", "equity"),
        ("ROA_TTM", "netinc", "assets"),
        ("ASSET_TURNOVER_TTM", "revenue", "assets"),
    ],
)
def test_ttm_ratio_uses_annual_average_denominator(name: str, flow: str, stock: str) -> None:
    """QL-5: TTM 분자 / (x_t + x_{t-4}) / 2 — 예전 분모는 (x_t + x_{t-1}) / 2 였다."""
    balance = pd.DataFrame({"A": 100.0 + 10.0 * np.arange(len(QUARTERS))}, index=QUARTERS)
    quarterly = {flow: _const({"A": 5.0}), stock: balance}
    value = _last_quarter(name, _ctx(quarterly))["A"]

    expected = 20.0 / ((balance["A"].iloc[-1] + balance["A"].iloc[-5]) / 2.0)
    assert value == pytest.approx(expected)


# ------------------------------------------------------------ PEG (VP-1)


def test_peg_ttm_drops_non_positive_growth_and_per() -> None:
    """VP-1: 성장률 ≤ 0 이거나 PER ≤ 0 이면 NaN — 예전에는 음수 PEG 로 최상위였다."""
    step = np.arange(len(QUARTERS), dtype=float)
    quarterly = {
        "epsdil": pd.DataFrame(
            {"GROW": 1.0 + 0.1 * step, "SHRINK": 2.0 - 0.1 * step, "LOSS": -2.0 + 0.1 * step},
            index=QUARTERS,
        ),
        "netinc": _const({"GROW": 100.0, "SHRINK": 100.0, "LOSS": -100.0}),
    }
    mcap = pd.DataFrame(1000.0, index=CAL, columns=["GROW", "SHRINK", "LOSS"])
    peg = _ctx(quarterly, {"mcap": mcap}).eval_daily(REGISTRY.get("PEG_TTM").expr).loc[LAST_DAY]

    eps = quarterly["epsdil"]["GROW"]
    growth = (eps.iloc[-4:].sum() - eps.iloc[-8:-4].sum()) / eps.iloc[-8:-4].sum()
    assert peg["GROW"] == pytest.approx((1000.0 / 400.0) / (growth * 100.0))
    assert np.isnan(peg["SHRINK"])  # 흑자, EPS 감소 → 예전 음수 PEG
    assert np.isnan(peg["LOSS"])  # 적자, EPS 개선 → 예전 음수 PEG


# ------------------------------------------------------------- EV ≤ 0 (EV-1)


def test_non_positive_ev_is_nan() -> None:
    """EV-1: 순현금이 시총보다 큰 기업(EV ≤ 0)은 EV·EV 배수 모두 NaN."""
    quarterly = {
        "debt": _const({"NORMAL": 100.0, "NETCASH": 0.0}),
        "cashneq": _const({"NORMAL": 100.0, "NETCASH": 500.0}),
        "ebitda": _const({"NORMAL": 100.0, "NETCASH": 100.0}),
    }
    mcap = pd.DataFrame({"NORMAL": 1000.0, "NETCASH": 100.0}, index=CAL)
    ctx = _ctx(quarterly, {"mcap": mcap})

    ev = ctx.eval_daily(REGISTRY.get("EV").expr).loc[LAST_DAY]
    assert ev["NORMAL"] == pytest.approx(1000.0)
    assert np.isnan(ev["NETCASH"])  # 예전: −400 → direction −1 에서 최상위

    ebitda_yield = ctx.eval_daily(reciprocal(REGISTRY.get("EV_EBITDA").expr)).loc[LAST_DAY]
    assert ebitda_yield["NORMAL"] == pytest.approx(0.1)
    assert np.isnan(ebitda_yield["NETCASH"])  # 예전: 100 / −400 = −0.25


# ------------------------------------------------------------------ CBOP (EX-2)


def test_cbop_uses_ttm_gross_profit() -> None:
    """EX-2: 1년 잔액 변화와 같은 기간의 TTM GP — 예전에는 한 분기 GP 였다."""
    flat = _const({"A": 50.0})
    quarterly = {
        "gp": _const({"A": 10.0}),
        "receivables": flat,
        "inventory": flat,
        "liabilitiesc": flat,
        "assets": _const({"A": 100.0}),
    }
    assert _last_quarter("CBOP", _ctx(quarterly))["A"] == pytest.approx(0.4)


def test_earnings_vol_ttm_is_registered_as_variant() -> None:
    """QL-7: 계절성 없는 이익변동성 판이 있고 원 팩터와 같은 방향이다."""
    spec = REGISTRY.get("EARNINGS_VOL_TTM")
    assert spec.derived_from == "EARNINGS_VOL"
    assert spec.direction == REGISTRY.get("EARNINGS_VOL").direction == -1


# ------------------------------------------------------ 개수 대조 (QL-3, 문서)


def _specs_in(value: object) -> set[str]:
    """모듈 속성값에서 FactorSpec 이름을 모은다 (사전은 재귀).

    Args:
        value: 모듈 전역 값.

    Returns:
        그 안의 팩터명 집합.
    """
    if isinstance(value, FactorSpec):
        return {value.name}
    if isinstance(value, dict):
        return set().union(*(_specs_in(v) for v in value.values()))
    return set()


def _module_factors(module: ModuleType) -> set[str]:
    """모듈이 정의한 팩터 이름.

    Args:
        module: 라이브러리 모듈.

    Returns:
        모듈 전역(과 팩터 사전)에 있는 FactorSpec 이름 집합.
    """
    return set().union(*(_specs_in(v) for v in vars(module).values()))


_MODULES = [
    library.quality,
    library.value_price,
    library.value_ev,
    library.experimental,
    library.oap,
    library.price,
    library.growth,
    library.acceleration,
    library.flow_proxy,
]


@pytest.mark.parametrize("module", [library.quality, library.value_price, library.value_ev])
def test_module_docstring_count_matches_definitions(module: ModuleType) -> None:
    """QL-3: 모듈 docstring 의 "(N개)" 가 그 모듈이 정의한 팩터 수와 같다 (36 이라 적고 35)."""
    match = re.search(r"\((\d+)개\)", module.__doc__ or "")
    assert match is not None
    assert int(match.group(1)) == len(_module_factors(module))


def test_modules_cover_registry() -> None:
    """모듈별 집계의 합이 레지스트리 전체와 같다 — 위 대조가 빠뜨리는 팩터가 없다."""
    names = set().union(*(_module_factors(m) for m in _MODULES))
    assert names == {spec.name for spec in REGISTRY.all()}


@pytest.mark.parametrize(
    ("path", "pattern"),
    [
        ("docs/factor-library.md", r"— (\d+) factors"),
        ("docs/factor-library.ko.md", r"— (\d+)개"),
        ("docs/factor-system/01-factor-spec.md", r"레지스트리는 \*\*(\d+)개\*\*"),
    ],
)
def test_docs_catalogue_total_matches_registry(path: str, pattern: str) -> None:
    """문서의 팩터 총수가 레지스트리와 같다 — 158 로 남아 있던 일의 재발 방지."""
    text = (REPO / path).read_text(encoding="utf-8")
    match = re.search(pattern, text)
    assert match is not None, path
    assert int(match.group(1)) == len(REGISTRY.all())


@pytest.mark.parametrize("path", ["docs/factor-library.md", "docs/factor-library.ko.md"])
def test_docs_category_table_matches_registry(path: str) -> None:
    """factor-library 표의 카테고리별 개수가 레지스트리와 같다."""
    text = (REPO / path).read_text(encoding="utf-8")
    rows = dict(re.findall(r"^\| ([a-z_]+) \| (\d+) \|", text, flags=re.MULTILINE))
    counts: dict[str, int] = {}
    for spec in REGISTRY.all():
        counts[spec.category] = counts.get(spec.category, 0) + 1
    assert {k: int(v) for k, v in rows.items()} == counts
