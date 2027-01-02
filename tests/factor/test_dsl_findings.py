"""
DSL 리뷰 발견 사항의 회귀 테스트 (G-after-PIT·a, 이슈 #93).

클래스마다 고정하는 발견 ID 를 독스트링에 적는다. 동작을 고친 항목은 옛 코드에서 실패하고,
성능 수정(B-7)은 옛 구현을 테스트 안에 그대로 두고 비트 단위로 비교한다.
"""

from __future__ import annotations

import logging
import warnings
from collections.abc import Callable

import numpy as np
import pandas as pd
import pytest

import opt_portfolio.factor.library  # noqa: F401  (레지스트리 등록)
from opt_portfolio.factor.data.schema import get_field
from opt_portfolio.factor.dsl import expr as expr_mod
from opt_portfolio.factor.dsl.context import MissingDataError, PanelContext, _promote_frame
from opt_portfolio.factor.dsl.expr import (
    Const,
    ConstantExpressionError,
    Expr,
    F,
    Field,
    Given,
    GridError,
    Growth,
    Panel,
    Reciprocal,
)
from opt_portfolio.factor.dsl.registry import REGISTRY, USD_AMOUNT_FIELDS, FactorSpec, sales_scale

QUARTERS = pd.date_range("2019-03-31", periods=8, freq="QE")
LAG = pd.Timedelta(days=40)
CAL = pd.bdate_range("2019-01-01", "2021-06-30")
TICKERS = ["AAA", "BBB", "CCC"]
FIRST_FILED = QUARTERS[0] + LAG


def _q(values: dict[str, list[float]]) -> pd.DataFrame:
    """QUARTERS 인덱스의 분기 프레임."""
    return pd.DataFrame(values, index=QUARTERS)


def _ctx(**quarterly: pd.DataFrame) -> PanelContext:
    """분기 필드(공시일 = 분기말 + 40일)와 일별 close·mcap·섹터를 갖는 최소 컨텍스트."""
    availability = pd.DataFrame(dict.fromkeys(TICKERS, QUARTERS + LAG), index=QUARTERS)
    close = pd.DataFrame(10.0, index=CAL, columns=TICKERS)
    return PanelContext(
        quarterly=dict(quarterly),
        availability=availability,
        daily={"close": close, "mcap": close * 1e8},
        meta={"sector": pd.Series({"AAA": "Tech", "BBB": "Tech", "CCC": "Health"})},
        calendar=CAL,
    )


# ---------------------------------------------------------------------- B-7
def _old_promote_frame(
    quarterly: pd.DataFrame, avail: pd.DataFrame, dates: pd.DatetimeIndex
) -> pd.DataFrame:
    """B-7 전 구현 그대로 — 종목마다 `pd.to_datetime` 을 만들고 열을 교체한다."""
    avail_aligned = avail.reindex(index=quarterly.index, columns=quarterly.columns)
    out = pd.DataFrame(np.nan, index=dates, columns=quarterly.columns, dtype="float64")
    date_values = dates.to_numpy(dtype="datetime64[ns]")
    for ticker in quarterly.columns:
        values = quarterly[ticker].to_numpy(dtype="float64")
        keys = pd.to_datetime(avail_aligned[ticker]).to_numpy(dtype="datetime64[ns]")
        valid = ~pd.isna(keys)
        if not valid.any():
            continue
        keys, values = keys[valid], values[valid]
        order = np.argsort(keys, kind="stable")
        keys, values = keys[order], values[order]
        pos = np.searchsorted(keys, date_values, side="right") - 1
        out[ticker] = np.where(pos >= 0, values[np.clip(pos, 0, None)], np.nan)
    return out


def _messy_inputs(seed: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """결측 값·결측 공시일·정정(역순) 공시·같은 날 두 분기 공시가 섞인 분기 입력."""
    rng = np.random.default_rng(seed)
    quarters = pd.date_range("2018-03-31", periods=12, freq="QE")
    tickers = [f"T{i}" for i in range(8)]
    values = pd.DataFrame(rng.normal(100.0, 30.0, (12, 8)), index=quarters, columns=tickers)
    values = values.mask(rng.random((12, 8)) < 0.15)
    lags = rng.integers(20, 120, (12, 8)).astype("timedelta64[D]")
    avail = pd.DataFrame(quarters.to_numpy()[:, None] + lags, index=quarters, columns=tickers)
    avail = avail.mask(rng.random((12, 8)) < 0.1)
    avail["T7"] = pd.Series(pd.NaT, index=quarters, dtype="datetime64[ns]")
    avail.iloc[5, 1] = quarters[3] + pd.Timedelta(days=30)  # 뒤 분기가 앞 분기보다 먼저 공시
    avail.iloc[6, 2] = avail.iloc[7, 2]  # 두 분기를 같은 날 공시
    return values, avail


class TestPromoteFrameBuffer:
    """B-7 · CTX-3: 승격을 numpy 버퍼에 쓰도록 바꿔도 값은 비트 단위로 같다."""

    @pytest.mark.parametrize("seed", [0, 1, 2])
    def test_datetime_avail_matches_old_loop(self, seed: int) -> None:
        values, avail = _messy_inputs(seed)
        assert all(pd.api.types.is_datetime64_dtype(d) for d in avail.dtypes)  # 빠른 경로
        dates = pd.bdate_range("2018-01-01", "2021-12-31")

        new = _promote_frame(values, avail, dates)
        old = _old_promote_frame(values, avail, dates)

        pd.testing.assert_frame_equal(new, old, check_exact=True)
        assert np.array_equal(new.to_numpy(), old.to_numpy(), equal_nan=True)
        assert new.notna().to_numpy().any()

    def test_string_and_missing_avail_columns_match_old_loop(self) -> None:
        values, avail = _messy_inputs(5)
        avail = avail.drop(columns="T6")  # 공시일 프레임에 없는 종목 → 전부 NaN
        avail["T0"] = avail["T0"].dt.strftime("%Y-%m-%d")  # 문자열 공시일 (결측은 NaN)
        dates = pd.bdate_range("2018-01-01", "2021-12-31")

        new = _promote_frame(values, avail, dates)
        old = _old_promote_frame(values, avail, dates)

        pd.testing.assert_frame_equal(new, old, check_exact=True)
        assert new["T6"].isna().all()

    def test_context_entry_points_match_old_loop(self) -> None:
        values, avail = _messy_inputs(3)
        ctx = PanelContext(daily={"close": pd.DataFrame(index=CAL)}, calendar=CAL)
        old = _old_promote_frame(values, avail, CAL)

        pd.testing.assert_frame_equal(ctx.to_daily(values, avail), old, check_exact=True)
        signal = CAL[::21]
        pd.testing.assert_frame_equal(
            ctx.promote_at(values, avail, signal),
            old.reindex(signal),
            check_exact=True,
            check_freq=False,
        )


# ---------------------------------------------------------------- CTX-4·5·7
class TestContextGuards:
    """CTX-4 분기 연속 통제변수 거부 · CTX-5 SF1 외 공시일 폴백 금지 · CTX-7 캘린더."""

    def test_quarterly_panel_rejects_continuous_controls(self) -> None:
        gp = _q({t: [1.0 + i] * 8 for i, t in enumerate(TICKERS)})
        ctx = _ctx(gp=gp)
        panel = Panel(gp, "quarterly", ctx.availability)

        with pytest.raises(GridError, match="size"):
            ctx.design_matrix(("sector", "size"), panel)
        assert set(ctx.design_matrix(("sector",), panel)) == {"sector=Tech"}

    def test_missing_source_avail_raises_instead_of_sf1_fallback(self) -> None:
        gp = _q({t: [1.0] * 8 for t in TICKERS})
        ctx = _ctx(gp=gp, inst_shares=gp * 1e5)

        with pytest.raises(MissingDataError, match="SF3"):
            F.inst_shares.eval(ctx)

        late = ctx.availability + pd.Timedelta(days=45)
        ctx.availability_by_source["SF3"] = late
        assert F.inst_shares.eval(ctx).avail is late
        assert F.gp.eval(ctx).avail is ctx.availability  # SF1 은 기본 프레임을 쓴다

    def test_calendar_falls_back_to_close_not_first_frame(self) -> None:
        close = pd.DataFrame(1.0, index=CAL, columns=TICKERS)
        mcap = close.drop(index=CAL[:10])  # 날짜를 버린 피벗이 먼저 들어온다

        ctx = PanelContext(daily={"mcap": mcap, "close": close})
        assert ctx.trading_calendar.equals(CAL)

        with pytest.raises(MissingDataError, match="close"):
            _ = PanelContext(daily={"mcap": mcap}).trading_calendar


# ------------------------------------------------------------------ EXP-4·5·6
class TestRowShiftNodes:
    """EXP-4 음수 이동 거부 · EXP-5 분기 pct_change 거부 · EXP-6 공백 규약."""

    @pytest.mark.parametrize(
        "build",
        [
            lambda: F.close.lag(-1),
            lambda: F.close.mom(20, skip=-1),
            lambda: F.close.mom(-5),
            lambda: F.close.pct_change(-1),
            lambda: F.revenue.yoy().accel(periods=-4),
            lambda: Growth(F.revenue, periods=-1, label="qoq"),
        ],
        ids=["lag", "mom_skip", "mom_days", "pct_change", "accel", "growth"],
    )
    def test_negative_step_is_rejected(self, build: Callable[[], Expr]) -> None:
        with pytest.raises(ValueError, match="look-ahead"):
            build()

    def test_zero_and_positive_steps_are_allowed(self) -> None:
        assert F.close.lag(0).describe() == "lag(close, 0)"
        assert F.close.mom(252, skip=21).describe() == "mom(close, 252, skip=21)"

    def test_quarterly_pct_change_is_rejected(self) -> None:
        ctx = _ctx(revenue=_q({t: [100.0] * 8 for t in TICKERS}))
        with pytest.raises(GridError, match="pct_change"):
            F.revenue.pct_change(1).eval(ctx)

    def test_gap_is_bridged_and_delisting_stays_nan(self) -> None:
        idx = pd.bdate_range("2021-01-04", periods=10)
        nan = np.nan
        close = pd.DataFrame(
            {
                "HALT": [10.0, 11.0, nan, nan, 12.0, 13.0, 13.0, 14.0, 15.0, 16.0],
                "DELIST": [20.0, 21.0, 22.0, 23.0, 24.0, 25.0, nan, nan, nan, nan],
            },
            index=idx,
        )
        ctx = PanelContext(daily={"close": close}, calendar=idx)

        with warnings.catch_warnings():
            warnings.simplefilter("error")  # pandas 기본 fill_method 폐기 경고가 나면 실패
            got = F.close.pct_change(1).eval(ctx).data

        padded = close.ffill()
        old = padded / padded.shift(1) - 1  # 예전 pad 규약
        pd.testing.assert_series_equal(got["HALT"], old["HALT"], check_exact=True)
        assert got.loc[idx[4], "HALT"] == pytest.approx(12.0 / 11.0 - 1.0)  # 재개일 누적 갭

        last = idx[5]
        pd.testing.assert_series_equal(
            got.loc[:last, "DELIST"], old.loc[:last, "DELIST"], check_exact=True
        )
        assert got.loc[idx[6] :, "DELIST"].isna().all()  # 폐지 뒤 NaN
        assert (old.loc[idx[6] :, "DELIST"] == 0.0).all()  # 예전에는 0 이 이어졌다


# ---------------------------------------------------------------------- EXP-7
def _growth_ctx() -> PanelContext:
    """AAA: 순이익이 매출의 0.0001% 에서 출발, BBB: 매출 2,000배 폭증, CCC: 평범."""
    revenue = _q(
        {
            "AAA": [1e9] * 8,
            "BBB": [1e3] * 4 + [2e6] * 4,
            "CCC": [1e8] * 4 + [1.2e8] * 4,
        }
    )
    netinc = _q(
        {
            "AAA": [1e3] * 4 + [1e6] * 4,
            "BBB": [1e5] * 8,
            "CCC": [-1e7] * 4 + [-5e6] * 4,
        }
    )
    return _ctx(revenue=revenue, netinc=netinc)


def _growth_node(expr: Expr) -> Growth:
    """성장·가속 팩터 표현식에서 Growth 노드를 꺼낸다 (가속은 Diff(Growth))."""
    node = expr
    while not isinstance(node, Growth):
        node = node.child  # type: ignore[attr-defined]
    return node


class TestGrowthRelativeGuard:
    """EXP-7 · GR-2 · acceleration#5: 성장률 분모가 매출의 0.1% 미만이면 NaN."""

    def test_tiny_prior_earnings_no_longer_explode(self) -> None:
        ctx = _growth_ctx()
        scaled = F.netinc.yoy(scale=F.revenue).eval(ctx).data.iloc[4]
        raw = F.netinc.yoy().eval(ctx).data.iloc[4]

        assert raw["AAA"] == pytest.approx(999.0)  # 옛 동작: 전년 분모가 작아 폭발
        assert np.isnan(scaled["AAA"])
        assert scaled["BBB"] == raw["BBB"] == 0.0
        assert scaled["CCC"] == raw["CCC"] == pytest.approx(0.5)

    def test_revenue_growth_beyond_1000x_is_nan_and_rest_unchanged(self) -> None:
        ctx = _growth_ctx()
        scaled = F.revenue.yoy(scale=F.revenue).eval(ctx).data
        raw = F.revenue.yoy().eval(ctx).data

        dropped = scaled.isna() & raw.notna()
        assert dropped["BBB"].sum() == 4
        assert not dropped[["AAA", "CCC"]].any().any()
        assert raw["BBB"].iloc[4] == pytest.approx(1999.0)
        pd.testing.assert_frame_equal(scaled, raw.where(~dropped), check_exact=True)

    def test_scale_filing_date_is_merged(self) -> None:
        ctx = _growth_ctx()
        late = ctx.availability + pd.Timedelta(days=30)
        scale = Given(Panel(ctx.quarterly["revenue"], "quarterly", late))

        panel = Growth(F.netinc, periods=4, label="yoy", scale=scale).eval(ctx)

        assert (panel.avail == late).all().all()  # 늦은 쪽 공시일 (CLAUDE.md §3)

    def test_registry_wires_sales_scale_to_usd_bases_only(self) -> None:
        usd = ["NETINC_GROWTH_YOY", "REVENUE_GROWTH_YOY", "NETINC_ACCEL_QOQ", "ACCRUAL_ACCEL_YOY"]
        for name in usd:
            assert _growth_node(REGISTRY.get(name).expr).scale == Field("revenue"), name
        for name in ["GP_A_GROWTH_YOY", "OPINC_DEBT_GROWTH_QOQ"]:
            assert _growth_node(REGISTRY.get(name).expr).scale is None, name

    def test_sales_scale_follows_units(self) -> None:
        assert sales_scale(F.netinc - F.ncfo) == Field("revenue")
        assert sales_scale(-F.capex) == Field("revenue")
        assert sales_scale(F.gp / F.assets) is None
        assert sales_scale(F.epsdil) is None  # 주당 값
        assert sales_scale(F.sharesbas) is None  # 주식 수

    def test_usd_fields_are_sf1_quarterly_amounts(self) -> None:
        for name in sorted(USD_AMOUNT_FIELDS):
            spec = get_field(name)
            assert (spec.source, spec.grid) == ("SF1", "quarterly"), name
            assert spec.kind in ("stock", "flow"), name


# ---------------------------------------------------------------------- EXP-8
class TestConstantExpression:
    """EXP-8: 상수만으로 된 표현식은 내부 예외가 아니라 사용자용 메시지로 실패한다."""

    @pytest.mark.parametrize(
        "expr",
        [Const(1.0), -Const(2.0), Const(1.0) + Const(2.0)],
        ids=["bare", "unary", "binop"],
    )
    def test_constant_only_expression(self, expr: Expr) -> None:
        with pytest.raises(ConstantExpressionError, match="팩터가 아닙니다"):
            expr.eval(_ctx())
        assert issubclass(ConstantExpressionError, ValueError)


# ---------------------------------------------------------------------- EXP-9
_EXPR_LOGGER = "opt_portfolio.factor.dsl.expr"


def _residual_inputs(thin_last_date: bool) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    """6종목 × 3일. 종목 F 는 통제변수가 결측. thin_last_date 면 마지막 날 관측 2개."""
    idx = pd.bdate_range("2021-01-04", periods=3)
    rng = np.random.default_rng(4)
    data = pd.DataFrame(rng.normal(size=(3, 6)), index=idx, columns=list("ABCDEF"))
    if thin_last_date:
        data.iloc[2, 2:] = np.nan
    size = pd.DataFrame(rng.normal(size=(3, 6)), index=idx, columns=data.columns)
    size["F"] = np.nan
    return data, {"size": size}


class TestResidualizeLogs:
    """EXP-9: 중립화에서 탈락한 셀·날짜 수를 로그로 남긴다 (CLAUDE.md §1)."""

    def test_dropped_date_is_a_warning(self, caplog: pytest.LogCaptureFixture) -> None:
        data, design = _residual_inputs(thin_last_date=True)
        with caplog.at_level(logging.INFO, logger=_EXPR_LOGGER):
            out = expr_mod._residualize(data, design)

        assert out.iloc[2].isna().all()
        warned = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warned) == 1
        assert "1/3" in warned[0]
        assert "셀 총 4 개" in warned[0]

    def test_dropped_cells_are_logged(self, caplog: pytest.LogCaptureFixture) -> None:
        data, design = _residual_inputs(thin_last_date=False)
        with caplog.at_level(logging.INFO, logger=_EXPR_LOGGER):
            expr_mod._residualize(data, design)

        messages = [r.getMessage() for r in caplog.records]
        assert len(messages) == 1
        assert "셀 3 개" in messages[0]

    def test_complete_input_logs_nothing(self, caplog: pytest.LogCaptureFixture) -> None:
        data, design = _residual_inputs(thin_last_date=False)
        design["size"]["F"] = 1.0
        with caplog.at_level(logging.INFO, logger=_EXPR_LOGGER):
            expr_mod._residualize(data, design)
        assert caplog.records == []


# ----------------------------------------------------------------------- VP-4
class TestReciprocalZeroDenominator:
    """VP-4: 배수형 역수가 분모 0 칸에서 NaN 이 아니라 0 이고, 나머지 칸은 예전과 같다."""

    @staticmethod
    def _ctx() -> PanelContext:
        return _ctx(netinc=_q({"AAA": [5.0] * 8, "BBB": [0.0] * 8, "CCC": [-2.0] * 8}))

    def test_zero_earnings_score_zero_yield(self) -> None:
        ctx = self._ctx()
        new = ctx.eval_daily(Reciprocal(F.mcap / F.netinc))
        old = ctx.eval_daily(1.0 / (F.mcap / F.netinc))
        filed = new.index >= FIRST_FILED

        assert (new.loc[filed, "BBB"] == 0.0).all()
        assert old.loc[filed, "BBB"].isna().all()  # 옛 동작
        assert new.loc[~filed].isna().all().all()  # 공시 전은 여전히 NaN
        pd.testing.assert_frame_equal(new[["AAA", "CCC"]], old[["AAA", "CCC"]], check_exact=True)

    def test_non_division_reciprocal_matches_old(self) -> None:
        ctx = self._ctx()
        new = ctx.eval_daily(Reciprocal(F.netinc))
        old = ctx.eval_daily(1.0 / F.netinc)
        pd.testing.assert_frame_equal(new, old, check_exact=True)

    def test_spec_signal_path_matches_full_path(self) -> None:
        spec = FactorSpec(
            name="T_PER_ZERO",
            category="value_price",
            expr=F.mcap / F.netinc,
            invert=True,
            winsor=0.0,
        )
        ctx = self._ctx()
        dates = CAL[CAL >= FIRST_FILED][::21]

        fast = spec.score_panel(ctx, dates)
        full = ctx.eval_daily(spec.scoring_expr()).reindex(dates, method="ffill")

        pd.testing.assert_frame_equal(fast, full, check_exact=True)
        assert (fast["BBB"] == 0.0).all()
        assert "1.0 /" in spec.scoring_expr().describe()


# ---------------------------------------------------------------- REG-2·3·5
class TestFactorSpecMeta:
    """REG-2 파생 팩터 derived_from · REG-3 메타 검증 · REG-5 죽은 메서드 삭제."""

    def test_derived_factors_record_their_stem(self) -> None:
        assert REGISTRY.get("NETINC_GROWTH_YOY").derived_from == "NETINC"
        assert REGISTRY.get("GP_A_GROWTH_QOQ").derived_from == "GP_A"
        assert REGISTRY.get("REVENUE_ACCEL_QOQ").derived_from == "REVENUE"

    @pytest.mark.parametrize(
        "bad",
        [
            {"direction": 0},
            {"direction": 2},
            {"winsor": 0.5},
            {"winsor": -0.01},
            {"category": "valu_price"},
        ],
        ids=["direction0", "direction2", "winsor_half", "winsor_negative", "category_typo"],
    )
    def test_invalid_meta_is_rejected(self, bad: dict[str, object]) -> None:
        kwargs: dict[str, object] = {"name": "T_BAD", "category": "quality", "expr": F.gp}
        kwargs.update(bad)
        with pytest.raises(ValueError, match="T_BAD"):
            FactorSpec(**kwargs)  # type: ignore[arg-type]

    def test_unused_formula_is_gone(self) -> None:
        assert not hasattr(FactorSpec, "formula")
