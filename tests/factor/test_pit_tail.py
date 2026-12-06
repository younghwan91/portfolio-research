"""
스코어링 꼬리의 PIT — 리뷰 QL-1 (CLAUDE.md §3).

윈저·표준화·랭킹·중립화는 한 행 안의 종목을 섞는다. 예전에는 분기 팩터의 꼬리가
분기 그리드(calendardate 행)에서 돌았다. 한 행에는 같은 분기를 서로 다른 날 공시한
종목이 함께 있으므로, 먼저 공시한 종목 A 의 점수에 나중에 공시한 B 의 같은 분기 값이
들어간 채 A 의 공시일부터 노출됐다.

지금은 횡단면 노드가 분기 자식을 공시일로 먼저 승격한 뒤 거래일 행마다 돈다. 여기서는
1. B 의 그 분기 값을 바꿔도 A 의 점수(B 공시 전 구간)가 그대로인지,
2. 같은 고정 데이터에서 옛 순서(분기 행에서 꼬리 → 승격)는 정말 새는지(픽스처 민감도),
3. 파이프라인의 신호일 경로가 전 거래일 경로와 비트 단위로 같은지,
4. 등록된 팩터에 시계열 연산 아래 횡단면 연산이 숨어 있지 않은지를 본다.
"""

from __future__ import annotations

from dataclasses import fields, is_dataclass

import numpy as np
import pandas as pd
import pytest

import opt_portfolio.factor.library  # noqa: F401  (레지스트리 등록)
from opt_portfolio.factor.dsl import expr as expr_mod
from opt_portfolio.factor.dsl.context import PanelContext
from opt_portfolio.factor.dsl.expr import (
    BinOp,
    CrossSection,
    Expr,
    F,
    GridError,
    Neutralize,
    UnaryOp,
)
from opt_portfolio.factor.dsl.registry import REGISTRY, FactorSpec
from opt_portfolio.factor.library._composites import Predicate
from opt_portfolio.factor.pipeline import FactorPipeline

QUARTERS = pd.DatetimeIndex(["2020-03-31", "2020-06-30", "2020-09-30", "2020-12-31"])
TICKERS = ["A", "B", "C", "D", "E", "F"]
SECTOR = {"A": "Tech", "B": "Tech", "C": "Tech", "D": "Health", "E": "Health", "F": "Health"}
#: 분기말 → 공시일 지연(일). A 가 가장 먼저, B 가 가장 늦게(10-K 마감 무렵) 공시한다.
LAG_DAYS = {"A": 20, "B": 80, "C": 30, "D": 30, "E": 35, "F": 40}
CAL = pd.bdate_range("2020-01-01", "2021-06-30")

#: 검사할 분기와 그 분기의 A·B 공시일
PROBE_Q = pd.Timestamp("2020-06-30")
A_FILES = PROBE_Q + pd.Timedelta(days=LAG_DAYS["A"])
B_FILES = PROBE_Q + pd.Timedelta(days=LAG_DAYS["B"])
#: A 는 공시했고 B 는 아직인 거래일 — 이 구간의 점수에 B 의 PROBE_Q 값이 들어가면 안 된다
WINDOW = CAL[(CAL >= A_FILES) & (CAL < B_FILES)]


def _staggered_ctx(b_probe_gp: float) -> PanelContext:
    """같은 분기를 종목마다 다른 날 공시하는 최소 컨텍스트.

    Args:
        b_probe_gp: B 의 PROBE_Q 분기 매출총이익. 이 값만 바꿔 두 컨텍스트를 비교한다.

    Returns:
        gp·assets 분기 필드, 종목별 공시일, 일별 close·mcap, 섹터 meta 를 갖는 컨텍스트.
    """
    gp = pd.DataFrame(
        {t: [10.0 + 3.0 * i + q for q in range(len(QUARTERS))] for i, t in enumerate(TICKERS)},
        index=QUARTERS,
    )
    gp.loc[PROBE_Q, "B"] = b_probe_gp
    assets = pd.DataFrame(100.0, index=QUARTERS, columns=TICKERS)
    availability = pd.DataFrame(
        {t: QUARTERS + pd.Timedelta(days=LAG_DAYS[t]) for t in TICKERS}, index=QUARTERS
    )
    rng = np.random.default_rng(3)
    close = pd.DataFrame(
        100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.01, (len(CAL), len(TICKERS))), axis=0)),
        index=CAL,
        columns=TICKERS,
    )
    return PanelContext(
        quarterly={"gp": gp, "assets": assets},
        availability=availability,
        daily={"close": close, "mcap": close * 1e6},
        meta={"sector": pd.Series(SECTOR)},
        calendar=CAL,
    )


_SPECS = [
    FactorSpec(name="T_GPA_WINSOR", category="quality", expr=F.gp / F.assets),
    FactorSpec(
        name="T_GPA_SECTOR",
        category="quality",
        expr=F.gp / F.assets,
        neutralize=("sector",),
    ),
    FactorSpec(
        name="T_GPA_INV_SECTOR_SIZE",
        category="quality",
        expr=F.gp / F.assets,
        invert=True,
        direction=-1,
        winsor=0.02,
        neutralize=("sector", "size"),
    ),
]

_MIXING_EXPRS = [
    (F.gp / F.assets).zscore(),
    (F.gp / F.assets).rank(),
    (F.gp / F.assets).zscore(by="sector"),
    (F.gp / F.assets).neutralize("sector"),
]


class TestFixturePremise:
    def test_window_is_between_the_two_filings(self) -> None:
        assert len(WINDOW) > 20
        ctx = _staggered_ctx(12.0)
        assert ctx.availability is not None
        assert ctx.availability.loc[PROBE_Q, "A"] == A_FILES
        assert ctx.availability.loc[PROBE_Q, "B"] == B_FILES
        # 창 안에서 C~F 는 이미 PROBE_Q 를 공시했다 — 횡단면에 A 혼자가 아니다
        assert (ctx.availability.loc[PROBE_Q, ["C", "D", "E", "F"]] < WINDOW[-1]).all()

    def test_old_order_leaks(self) -> None:
        """옛 순서(분기 행에서 표준화 → 승격)면 A 의 창 안 점수가 B 의 값에 따라 바뀐다.

        이 픽스처가 QL-1 을 잡을 만큼 민감하다는 증거다.
        """

        def old_zscore(ctx: PanelContext) -> pd.DataFrame:
            q = ctx.quarterly["gp"] / ctx.quarterly["assets"]
            return ctx.to_daily(expr_mod._cross_section_rows(q, "zscore", 0.0), ctx.availability)

        low = old_zscore(_staggered_ctx(12.0)).loc[WINDOW, "A"]
        high = old_zscore(_staggered_ctx(90.0)).loc[WINDOW, "A"]
        assert low.notna().all()
        assert not np.allclose(low.to_numpy(), high.to_numpy())


class TestTailIsPointInTime:
    @pytest.mark.parametrize("spec", _SPECS, ids=lambda s: s.name)
    def test_spec_score_ignores_unfiled_peer_value(self, spec: FactorSpec) -> None:
        low_panel = spec.evaluate(_staggered_ctx(12.0), scoring=True)
        high_panel = spec.evaluate(_staggered_ctx(90.0), scoring=True)
        assert low_panel.grid == "daily"

        low, high = low_panel.data.loc[WINDOW], high_panel.data.loc[WINDOW]
        assert low["A"].notna().all()
        # 먼저 공시한 A 를 포함해 창 안의 모든 점수가 B 의 미공시 값과 무관하다
        pd.testing.assert_frame_equal(low, high, check_exact=True)

    @pytest.mark.parametrize("expr", _MIXING_EXPRS, ids=lambda e: e.describe())
    def test_mixing_expr_ignores_unfiled_peer_value(self, expr: Expr) -> None:
        low = _staggered_ctx(12.0).eval_daily(expr)
        high = _staggered_ctx(90.0).eval_daily(expr)

        pd.testing.assert_frame_equal(low.loc[WINDOW], high.loc[WINDOW], check_exact=True)
        assert low.loc[WINDOW, "A"].notna().all()

        # 감도 확인: B 가 공시한 날부터는 B 의 값이 횡단면에 들어와 결과가 달라진다
        after = CAL[CAL >= B_FILES][0]
        assert not np.isclose(low.loc[after, "B"], high.loc[after, "B"])

    def test_peer_value_enters_once_filed(self) -> None:
        """B 공시 후에는 A 의 표준화 점수가 B 의 값을 반영한다 — 섞기 자체는 살아 있다."""
        expr = (F.gp / F.assets).zscore()
        after = CAL[CAL >= B_FILES][0]
        low = _staggered_ctx(12.0).eval_daily(expr).loc[after, "A"]
        high = _staggered_ctx(90.0).eval_daily(expr).loc[after, "A"]
        assert not np.isclose(low, high)

    def test_quarterly_only_transform_after_cross_section_raises(self) -> None:
        """횡단면 결과는 일별 그리드다 — 그 위의 분기 전용 트랜스폼은 조용히 돌지 않는다."""
        with pytest.raises(GridError):
            (F.gp / F.assets).zscore().ttm().eval(_staggered_ctx(12.0))


class TestSignalDatePathMatchesFullDaily:
    @pytest.mark.parametrize("spec", _SPECS, ids=lambda s: s.name)
    def test_staggered_quarterly_specs(self, spec: FactorSpec) -> None:
        ctx = _staggered_ctx(12.0)
        pipe = FactorPipeline(ctx)
        dates = pipe.signal_dates("ME")
        assert spec.expr.eval(ctx).grid == "quarterly"  # 전제: 분기 경로
        assert bool(dates.isin(ctx.trading_calendar).all())  # 전제: 신호일 승격 경로

        fast = pipe.factor_panel(spec, dates)
        full = ctx.eval_daily(spec.scoring_expr()).reindex(dates, method="ffill")

        pd.testing.assert_frame_equal(fast, full, check_exact=True)
        assert fast.notna().to_numpy().any()

    @pytest.mark.parametrize("name", ["GP_A", "REVENUE_GROWTH_YOY"])
    def test_registry_quarterly_factors_on_synth_store(
        self, synth_ctx: PanelContext, name: str
    ) -> None:
        tickers = list(synth_ctx.daily["close"].columns)
        cycle = ["Technology", "Healthcare", "Energy"]
        sector = pd.Series([cycle[i % len(cycle)] for i in range(len(tickers))], index=tickers)
        ctx = PanelContext(
            quarterly=synth_ctx.quarterly,
            availability=synth_ctx.availability,
            daily=synth_ctx.daily,
            meta={**synth_ctx.meta, "sector": sector},
            calendar=synth_ctx.calendar,
            availability_by_source=synth_ctx.availability_by_source,
        )
        spec = REGISTRY.get(name)
        assert spec.expr.eval(ctx).grid == "quarterly"

        pipe = FactorPipeline(ctx)
        dates = pipe.signal_dates("ME")
        fast = pipe.factor_panel(spec, dates)
        full = ctx.eval_daily(spec.scoring_expr()).reindex(dates, method="ffill")

        pd.testing.assert_frame_equal(fast, full, check_exact=True)
        assert fast.notna().to_numpy().any()

    def test_dates_off_calendar_fall_back_to_full_daily(self) -> None:
        """신호일이 거래일이 아니면(토요일) 전 거래일에서 계산한 뒤 ffill 한다."""
        ctx = _staggered_ctx(12.0)
        spec = _SPECS[1]
        dates = pd.DatetimeIndex(["2020-08-14", "2020-08-15", "2020-10-30"])  # 08-15 는 토요일
        assert not bool(dates.isin(ctx.trading_calendar).all())

        got = spec.score_panel(ctx, dates)
        full = ctx.eval_daily(spec.scoring_expr()).reindex(dates, method="ffill")

        pd.testing.assert_frame_equal(got, full, check_exact=True)
        assert got.notna().to_numpy().any()

    def test_quarterly_neutralize_runs_on_signal_rows_only(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """분기 팩터도 신호일에서 승격하므로 중립화 회귀가 신호일 행에서만 돈다."""
        ctx = _staggered_ctx(12.0)
        pipe = FactorPipeline(ctx)
        dates = pipe.signal_dates("ME")
        seen: list[int] = []
        original = expr_mod._residualize

        def spy(data: pd.DataFrame, design: dict[str, pd.DataFrame]) -> pd.DataFrame:
            seen.append(len(data.index))
            return original(data, design)

        monkeypatch.setattr(expr_mod, "_residualize", spy)
        pipe.factor_panel(_SPECS[1], dates)

        assert seen == [len(dates)]
        assert len(dates) < len(ctx.trading_calendar)


# ---------------------------------------------------------------- 등록 팩터 가드
#: 원소별 연산 — 이 노드들 아래의 횡단면 연산은 그 행의 의미를 바꾸지 않는다.
_ELEMENTWISE = (BinOp, UnaryOp, Predicate, CrossSection, Neutralize)


def _children(node: Expr) -> list[Expr]:
    """노드의 자식 표현식들.

    Args:
        node: 표현식 노드.

    Returns:
        데이터클래스 필드 중 Expr 인 값들. 데이터클래스가 아니면 빈 리스트.
    """
    if not is_dataclass(node):
        return []
    values = [getattr(node, f.name) for f in fields(node)]
    return [v for v in values if isinstance(v, Expr)]


def _cross_section_under_time_series(node: Expr, under: str | None = None) -> list[str]:
    """시계열(행 이동·롤링) 노드 아래에 있는 횡단면 노드를 찾는다.

    횡단면 노드는 분기 자식을 일별로 승격하므로, 그 위의 Shift·Diff·PctChange 는 분기가
    아니라 거래일 단위로 조용히 바뀐다. 그런 조합이 등록되면 안 된다.

    Args:
        node: 검사할 표현식.
        under: 지나온 가장 가까운 시계열 조상의 describe(). 없으면 None.

    Returns:
        "시계열 조상 > 횡단면 노드" 문자열 목록.
    """
    found: list[str] = []
    if isinstance(node, (CrossSection, Neutralize)) and under is not None:
        found.append(f"{under} > {node.describe()}")
    next_under = under if isinstance(node, _ELEMENTWISE) else node.describe()
    for child in _children(node):
        found.extend(_cross_section_under_time_series(child, next_under))
    return found


class TestRegisteredFactorsGuard:
    def test_no_cross_section_below_time_series_op(self) -> None:
        offenders = {
            spec.name: hits
            for spec in REGISTRY.all()
            if (hits := _cross_section_under_time_series(spec.expr))
        }
        assert offenders == {}

    def test_guard_catches_a_planted_case(self) -> None:
        planted = (F.gp / F.assets).zscore().lag(1)
        assert _cross_section_under_time_series(planted)
