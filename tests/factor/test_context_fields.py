"""DSL 분기 행 이동의 달력 분기 정렬(QO-3)과 컨텍스트 필드 도출(B-9) — 이슈 #120.

QO-3: `ttm`·`qoq`·`yoy`·`accel`·`lag` 는 행 단위로 밀었다. 스토어 피벗은 고른 티커가 전부
결측인 calendardate 행을 버리므로 분기 행이 빠지면 "4행 전" 이 "5분기 전" 이 되어 조용히
다른 기간과 비교했다. `TestCalendarQuarters` 는 예전 코드에서 실패한다.

B-9: `PITStore.build_context(quarterly_fields=...)` 를 아무도 넘기지 않아 실행마다 분기 필드
44개를 다 피벗했다. 도출한 필드 목록은 실제로 읽는 분기 필드를 빠짐없이 담아야 한다
(빠지면 `MissingDataError` — CLAUDE.md §1).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import opt_portfolio.factor.library  # noqa: F401  (레지스트리 등록)
from opt_portfolio.factor import cli
from opt_portfolio.factor.data.store import PITStore
from opt_portfolio.factor.dsl.context import MissingDataError, PanelContext
from opt_portfolio.factor.dsl.expr import Expr, F, Panel
from opt_portfolio.factor.dsl.registry import REGISTRY, FactorSpec, context_fields
from opt_portfolio.factor.pipeline import StrategyConfig
from opt_portfolio.factor.universe.filters import UniverseConfig, build_universe
from tests.factor.conftest import populate
from tests.factor.test_library_smoke import BENCH, _populate

QUARTERS = pd.date_range("2019-03-31", "2021-12-31", freq="QE")
#: 통째로 빠진 분기 — 좁은 티커 컨텍스트에서 피벗이 버리는 행
GAP = pd.Timestamp("2020-06-30")


def _quarterly_ctx(fields: dict[str, pd.DataFrame]) -> PanelContext:
    """분기 필드들과 SF1 공시일(분기말 + 45일)을 든 컨텍스트.

    Args:
        fields: {필드명: (calendardate × ticker) 프레임}. 첫 프레임 모양으로 공시일을 만든다.

    Returns:
        분기 그리드 `PanelContext`.
    """
    like = next(iter(fields.values()))
    avail = pd.DataFrame(
        {t: like.index + pd.Timedelta(days=45) for t in like.columns}, index=like.index
    )
    return PanelContext(quarterly=fields, availability=avail)


def _frames() -> dict[str, pd.DataFrame]:
    """연속 12분기의 순이익(부호 섞임)·매출 프레임.

    Returns:
        {"netinc": ..., "revenue": ...} — 열은 티커 A·B.
    """
    rng = np.random.default_rng(120)
    shape = (len(QUARTERS), 2)
    netinc = pd.DataFrame(rng.normal(10.0, 6.0, shape), index=QUARTERS, columns=["A", "B"])
    revenue = pd.DataFrame(rng.uniform(50.0, 100.0, shape), index=QUARTERS, columns=["A", "B"])
    return {"netinc": netinc, "revenue": revenue}


def _blank_gap(frame: pd.DataFrame) -> pd.DataFrame:
    """`GAP` 행을 지우지 않고 NaN 으로 비운 사본 — 달력 분기 기준의 정답 입력.

    Args:
        frame: 연속 분기 프레임.

    Returns:
        같은 인덱스에서 GAP 행만 NaN 인 프레임.
    """
    out = frame.copy()
    out.loc[GAP] = np.nan
    return out


_ROW_SHIFT_EXPRS = {
    "ttm": F.netinc.ttm(),
    "qoq": F.netinc.qoq(),
    "yoy": F.netinc.yoy(),
    "yoy_scaled": F.netinc.yoy(scale=F.revenue),
    "accel": F.netinc.yoy().accel(periods=4),
    "lag": F.netinc.lag(4),
    "diff_of_lag": F.netinc - F.netinc.lag(1),
}


class TestCalendarQuarters:
    """QO-3 (이슈 #120): 분기 행 이동은 행이 아니라 달력 분기 기준이다."""

    @pytest.mark.parametrize("name", sorted(_ROW_SHIFT_EXPRS))
    def test_missing_row_equals_nan_row(self, name: str) -> None:
        """분기 행이 빠진 컨텍스트 = 그 분기를 NaN 행으로 둔 연속 컨텍스트 (남은 행에서).

        예전에는 빠진 행을 건너 한 행 더 먼 분기와 비교·합산해 두 결과가 달랐다.
        """
        expr = _ROW_SHIFT_EXPRS[name]
        full = _frames()
        gapped = {k: v.drop(GAP) for k, v in full.items()}
        nan_row = {k: _blank_gap(v) for k, v in full.items()}

        got = expr.eval(_quarterly_ctx(gapped)).data
        expected = expr.eval(_quarterly_ctx(nan_row)).data.drop(GAP)

        pd.testing.assert_frame_equal(got, expected, check_freq=False)

    def test_yoy_compares_the_same_quarter_a_year_ago(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """2021Q1 은 2020Q1 과, 2021Q2 는 (빠진) 2020Q2 와 비교한다 — 후자는 NaN."""
        netinc = _frames()["netinc"].drop(GAP)
        with caplog.at_level(logging.WARNING):
            out = F.netinc.yoy().eval(_quarterly_ctx({"netinc": netinc})).data

        cur, base = netinc.loc["2021-03-31", "A"], netinc.loc["2020-03-31", "A"]
        assert out.loc["2021-03-31", "A"] == pytest.approx((cur - base) / abs(base))
        assert np.isnan(out.loc["2021-06-30", "A"])
        assert any("빠진 분기말 1개" in r.getMessage() for r in caplog.records)

    def test_ttm_window_spanning_a_missing_quarter_is_nan(self) -> None:
        """4분기 창에 빠진 분기가 있으면 관측 3개 — 예전에는 5분기에 걸친 4행 합을 냈다."""
        netinc = _frames()["netinc"].drop(GAP)
        out = F.netinc.ttm().eval(_quarterly_ctx({"netinc": netinc})).data

        assert out.loc["2020-09-30":"2021-03-31"].isna().all().all()
        # 2021Q2 의 창(2020Q3~2021Q2)은 빠진 분기를 넘지 않는다 — 4분기 합 그대로
        window = netinc.loc["2020-09-30":"2021-06-30"].sum()
        assert out.loc["2021-06-30"].to_numpy() == pytest.approx(window.to_numpy())

    def test_contiguous_quarters_are_unchanged(self, caplog: pytest.LogCaptureFixture) -> None:
        """연속 분기면 예전 행 단위 계산과 비트 단위로 같고 경고도 없다."""
        netinc = _frames()["netinc"]
        ctx = _quarterly_ctx({"netinc": netinc})
        with caplog.at_level(logging.WARNING):
            ttm = F.netinc.ttm().eval(ctx).data
            yoy = F.netinc.yoy().eval(ctx).data
            lag = F.netinc.lag(4).eval(ctx).data

        pd.testing.assert_frame_equal(ttm, netinc.rolling(4, min_periods=4).sum())
        prev = netinc.shift(4)
        old_yoy = ((netinc - prev) / prev.abs().where(prev.abs() > 1e-9)).replace(
            [np.inf, -np.inf], np.nan
        )
        pd.testing.assert_frame_equal(yoy, old_yoy)
        pd.testing.assert_frame_equal(lag, netinc.shift(4))
        assert not caplog.records

    def test_daily_grid_shifts_by_trading_day(self, caplog: pytest.LogCaptureFixture) -> None:
        """일별 그리드의 lag·accel 은 거래일 행 단위 그대로 — 분기 정렬을 타지 않는다."""
        days = pd.bdate_range("2021-01-01", periods=30)
        close = pd.DataFrame(
            {"A": np.linspace(10.0, 20.0, len(days)), "B": np.linspace(5.0, 1.0, len(days))},
            index=days,
        )
        ctx = PanelContext(daily={"close": close})
        with caplog.at_level(logging.WARNING):
            lag = F.close.lag(3).eval(ctx).data
            diff = F.close.accel(periods=2).eval(ctx).data

        pd.testing.assert_frame_equal(lag, close.shift(3))
        pd.testing.assert_frame_equal(diff, close - close.shift(2))
        assert not caplog.records


# --------------------------------------------------------------- 필드 도출 (B-9)


class _Opaque(Expr):
    """데이터클래스가 아닌 노드 — 무엇을 읽는지 표현식에서 알 수 없다."""

    def eval(self, ctx: PanelContext) -> Panel:
        """netinc 를 직접 읽는다.

        Args:
            ctx: 평가 컨텍스트.

        Returns:
            netinc Panel.
        """
        return ctx.field("netinc")

    def describe(self) -> str:
        """고정 이름.

        Returns:
            "opaque".
        """
        return "opaque"


class TestFieldCollection:
    def test_walks_children_and_tail_keys(self) -> None:
        """B-9: 자식 필드 + 그룹 키 + 중립화 통제변수("size" → mcap)를 모은다."""
        expr = (F.mcap / F.netinc.ttm()).zscore(by="sector").neutralize(("industry", "size"))
        assert expr.required_fields() == {"mcap", "netinc", "sector", "industry"}

    def test_factor_spec_includes_scoring_tail(self) -> None:
        spec = FactorSpec(
            name="T_FIELDS",
            category="quality",
            expr=F.gp / F.assets,
            invert=True,
            neutralize=("sector", "beta"),
        )
        assert spec.required_fields() == {"gp", "assets", "sector", "beta"}

    def test_unknown_node_falls_back_to_all_fields(self, caplog: pytest.LogCaptureFixture) -> None:
        """알 수 없는 노드가 끼면 None — 호출자는 전 필드를 싣는다(정확성이 먼저)."""
        spec = FactorSpec(name="T_OPAQUE", category="quality", expr=_Opaque() / F.assets)
        assert spec.required_fields() is None
        with caplog.at_level(logging.WARNING):
            assert context_fields([spec], [F.netinc]) is None
        assert "T_OPAQUE" in caplog.text

    def test_missing_field_raises_instead_of_nan(self) -> None:
        """도출이 틀려 필드가 빠지면 조용한 NaN 이 아니라 예외다 (CLAUDE.md §1)."""
        ctx = _quarterly_ctx({"revenue": _frames()["revenue"]})
        with pytest.raises(MissingDataError, match="netinc"):
            F.netinc.ttm().eval(ctx)


# ------------------------------------------------ 등록된 전 팩터 · 전략 단위 (B-9)


@pytest.fixture(scope="module")
def full_store() -> Iterator[PITStore]:
    """스키마의 모든 필드를 채운 합성 스토어 (`test_library_smoke._populate`).

    Yields:
        인메모리 `PITStore`.
    """
    store = PITStore(":memory:")
    _populate(store)
    yield store
    store.close()


@pytest.fixture(scope="module")
def full_ctx(full_store: PITStore) -> PanelContext:
    """분기 필드를 전부 실은 컨텍스트 (예전 동작).

    Args:
        full_store: 합성 스토어.

    Returns:
        `build_context(benchmark=SPY)`.
    """
    return full_store.build_context(benchmark=BENCH)


@pytest.fixture(scope="module")
def signal_dates(full_ctx: PanelContext) -> pd.DatetimeIndex:
    """마지막 4개월의 월말 거래일.

    Args:
        full_ctx: 합성 스토어 컨텍스트.

    Returns:
        거래일 캘린더에 있는 신호일 4개.
    """
    cal = full_ctx.trading_calendar
    month_last = pd.Series(cal, index=cal).groupby(cal.to_period("M")).max()
    return pd.DatetimeIndex(month_last.to_numpy()[-4:])


def _only_quarterly(ctx: PanelContext, names: frozenset[str]) -> PanelContext:
    """분기 필드만 names 로 줄인 컨텍스트 (일별·메타·공시일은 그대로).

    Args:
        ctx: 전 필드 컨텍스트.
        names: 남길 필드 이름.

    Returns:
        새 `PanelContext`.
    """
    return PanelContext(
        quarterly={k: v for k, v in ctx.quarterly.items() if k in names},
        availability=ctx.availability,
        availability_by_source=ctx.availability_by_source,
        daily=ctx.daily,
        meta=ctx.meta,
        calendar=ctx.calendar,
    )


@pytest.mark.parametrize("name", sorted(spec.name for spec in REGISTRY.all()))
def test_derived_fields_cover_every_quarterly_read(
    name: str, full_ctx: PanelContext, signal_dates: pd.DatetimeIndex
) -> None:
    """B-9: 도출한 필드만 실은 컨텍스트에서도 전 팩터의 점수가 같다.

    도출이 분기 필드 하나라도 빠뜨리면 `MissingDataError` 로 여기서 실패한다. 새 노드가
    자식 표현식이 아닌 경로로 분기 필드를 읽으면 `Expr._implicit_fields` 를 덮어써야 한다.
    """
    spec = REGISTRY.get(name)
    names = spec.required_fields()
    assert names is not None, f"{name}: 필드를 도출할 수 없다 — 전 필드 적재로 후퇴한다"

    narrow = spec.score_panel(_only_quarterly(full_ctx, names), signal_dates)
    pd.testing.assert_frame_equal(narrow, spec.score_panel(full_ctx, signal_dates))


def test_strategy_fields_load_what_the_pipeline_reads(
    full_store: PITStore,
    full_ctx: PanelContext,
    signal_dates: pd.DatetimeIndex,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """B-9: E안 팩터 + 재무 유니버스 필터 전부 — 스토어 경로로 줄여 실어도 결과가 같다.

    부실(Altman Z) 필터는 구성 필드가 없으면 경고만 남기고 건너뛴다. 도출이 그 필드를
    빠뜨리면 유니버스가 조용히 넓어지므로 경고가 없는지도 본다.
    """
    universe = UniverseConfig(
        index_membership=None,
        exclude_distressed=True,
        exclude_deficit_quarter=True,
        exclude_deficit_ttm=True,
    )
    config = StrategyConfig(
        factors=("GP_A", "IT_TURNOVER", "REVENUE_GROWTH_YOY", "PFCR", "SIZE"),
        universe=universe,
        benchmark=BENCH,
    )
    names = cli.strategy_fields(config)
    assert names is not None

    narrow = full_store.build_context(benchmark=BENCH, quarterly_fields=names)
    assert set(narrow.quarterly) < set(full_ctx.quarterly), "분기 필드를 실제로 줄였다"
    altman = {"workingcapital", "retearn", "ebit", "liabilities", "revenue", "assets"}
    assert altman | {"netinc"} <= set(narrow.quarterly)

    with caplog.at_level(logging.WARNING):
        narrow_mask = build_universe(narrow, universe)
    assert "Altman Z 필터 생략" not in caplog.text
    pd.testing.assert_frame_equal(narrow_mask, build_universe(full_ctx, universe))
    for spec in config.resolved_factors():
        pd.testing.assert_frame_equal(
            spec.score_panel(narrow, signal_dates), spec.score_panel(full_ctx, signal_dates)
        )


def test_cli_pipeline_passes_derived_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B-9: `opt-factor` 의 컨텍스트 조립이 도출한 분기 필드 목록을 스토어에 넘긴다."""
    path = tmp_path / "synth.duckdb"
    with PITStore(path) as store:
        populate(store)
    strategy = {
        "factors": ["PER_TTM", "GP_A"],
        "universe": {"index_membership": None, "min_adv_usd": 0.0, "exclude_distressed": False},
        "backtest": {"n_stocks": 5, "rebalance": "ME"},
        "benchmark": BENCH,
    }
    config_path = tmp_path / "strategy.json"
    config_path.write_text(json.dumps(strategy), encoding="utf-8")
    seen: list[frozenset[str] | None] = []
    original = PITStore.build_context

    def spy(self: PITStore, *args: object, **kwargs: object) -> PanelContext:
        seen.append(kwargs.get("quarterly_fields"))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(PITStore, "build_context", spy)
    argv = ["backtest", "--store", str(path), "--config", str(config_path)]
    pipeline, config = cli._pipeline(cli._build_parser().parse_args(argv))

    assert seen == [cli.strategy_fields(config)]
    loaded = seen[0]
    assert loaded is not None
    assert {"netinc", "gp", "assets"} <= loaded
    assert set(pipeline.ctx.quarterly) <= loaded
