"""
파이프라인 그룹(G-after-PIT b, 이슈 #93) 수정의 회귀 테스트.

각 클래스·테스트의 독스트링이 고정하는 발견 ID 를 적는다
(원장 `docs/superpowers/plans/2026-12-07-findings-ledger.md`). 옛 코드에서는 실패한다.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

import numpy as np
import pandas as pd
import pytest

import opt_portfolio.factor.library  # noqa: F401
from opt_portfolio.factor import pipeline as pipeline_mod
from opt_portfolio.factor.backtest.costs import CostModel
from opt_portfolio.factor.backtest.engine import BacktestConfig, close_to_close_returns
from opt_portfolio.factor.backtest.timing import momentum_exposure, volatility_target_exposure
from opt_portfolio.factor.config_schema import ConfigError, parse_strategy
from opt_portfolio.factor.data.store import PITStore
from opt_portfolio.factor.dsl.context import MissingDataError, PanelContext
from opt_portfolio.factor.dsl.registry import REGISTRY
from opt_portfolio.factor.pipeline import RELEASED_DAILY_FIELDS, FactorPipeline, StrategyConfig
from opt_portfolio.factor.portfolio.score import composite_score, time_varying_composite
from opt_portfolio.factor.research import selection as selection_mod
from opt_portfolio.factor.universe.filters import ADV_MIN_PERIODS, ADV_WINDOW_DAYS, UniverseConfig
from tests.factor.conftest import BENCH

_UNIVERSE = UniverseConfig(index_membership=None, min_adv_usd=0.0, exclude_distressed=False)
_FACTORS = ("PGPR", "GP_A", "MOM_12_1")
_START, _END = pd.Timestamp("2020-01-02"), pd.Timestamp("2020-12-31")
_PIPELINE_LOGGER = "opt_portfolio.factor.pipeline"


@pytest.fixture
def own_ctx(synth_store: PITStore) -> PanelContext:
    """테스트마다 새 컨텍스트 — evaluator 가 ctx.daily 필드를 놓으므로(B-8) 공유하지 않는다."""
    return synth_store.build_context(benchmark=BENCH)


def _config(**kwargs: Any) -> StrategyConfig:
    base: dict[str, Any] = {"factors": _FACTORS, "universe": _UNIVERSE, "benchmark": BENCH}
    return StrategyConfig(**{**base, **kwargs})


def _capture_backtests(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """파이프라인의 run_backtest 를 인자 기록기로 바꾼다."""
    calls: list[dict[str, Any]] = []

    def fake(
        close: pd.DataFrame, scores: pd.DataFrame, config: BacktestConfig, **kwargs: Any
    ) -> SimpleNamespace:
        calls.append({"scores": scores, "config": config, **kwargs})
        return SimpleNamespace(returns=pd.Series(dtype=float))

    monkeypatch.setattr(pipeline_mod, "run_backtest", fake)
    return calls


def _close_only_ctx(n_days: int) -> PanelContext:
    """가격만 있는 컨텍스트 (종목 30 + SPY) — 레짐 경로용."""
    rng = np.random.default_rng(11)
    idx = pd.date_range("2000-01-03", periods=n_days, freq="B")
    tickers = [f"T{i:02d}" for i in range(30)] + ["SPY"]
    rets = rng.normal(0.0004, 0.012, (n_days, len(tickers)))
    close = pd.DataFrame(100 * np.exp(np.cumsum(rets, axis=0)), index=idx, columns=tickers)
    return PanelContext(daily={"close": close}, quarterly={}, meta={})


def _timing_ctx(*, gap: bool = False) -> PanelContext:
    """벤치마크 SPY 와 종목 하나. gap 이면 SPY 가 하루 비고 재개일에 50% 뛴다."""
    rng = np.random.default_rng(5)
    idx = pd.bdate_range("2015-01-01", periods=900)
    spy = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.01, len(idx))))
    close = pd.DataFrame({"AAA": spy * 0.5, "SPY": spy}, index=idx)
    if gap:
        close.iloc[500, 1] = np.nan
        close.iloc[501:, 1] = close.iloc[501:, 1] * 1.5
    meta = {"benchmark_return": close["SPY"].pct_change(fill_method=None)}
    return PanelContext(daily={"close": close}, quarterly={}, meta=meta)


# --------------------------------------------------------------------- A 1-9
class TestFactorWeights:
    """A 1-9 · PL-5 · SCO-1: 가중치 오타·부분 지정이 조용히 통과하지 않는다."""

    @pytest.mark.parametrize("weights", [{"A": 1.0, "C": 1.0}, {"A": 1.0}], ids=["typo", "part"])
    def test_config_rejects_typo_and_partial(self, weights: dict[str, float]) -> None:
        with pytest.raises(ValueError, match="factor_weights"):
            StrategyConfig(factors=("A", "B"), factor_weights=weights)

    @pytest.mark.parametrize(
        "weights", [{"f1": 1.0, "f2": 1.0, "typo": 1.0}, {"f1": 1.0}], ids=["typo", "partial"]
    )
    def test_composite_rejects_mismatched_keys(self, weights: dict[str, float]) -> None:
        rng = np.random.default_rng(0)
        panel = pd.DataFrame(rng.normal(size=(3, 5)))
        with pytest.raises(ValueError, match="가중치"):
            composite_score({"f1": panel, "f2": panel}, weights)

    def test_evaluator_rejects_weight_key_typo(
        self, own_ctx: PanelContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _capture_backtests(monkeypatch)
        evaluate = FactorPipeline(own_ctx).evaluator(_config())
        with pytest.raises(KeyError, match="w_GP_AA"):
            evaluate({"w_GP_AA": 2.0}, _START, _END)

    def test_partial_override_keeps_other_factors_at_base_weight(
        self, own_ctx: PanelContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """옛 구현은 w_GP_A 만 주면 PGPR·MOM_12_1 가중치가 0 이 됐다."""
        calls = _capture_backtests(monkeypatch)
        pipe = FactorPipeline(own_ctx)
        evaluate = pipe.evaluator(_config())

        evaluate({"w_GP_A": 2.0}, _START, _END)

        dates = pipe.signal_dates("ME")
        panels = {n: pipe.factor_panel(REGISTRY.get(n), dates, _config()) for n in _FACTORS}
        expected = composite_score(panels, {"PGPR": 1.0, "GP_A": 2.0, "MOM_12_1": 1.0})
        pd.testing.assert_frame_equal(calls[0]["scores"], expected, check_exact=True)

    def test_weight_keys_rejected_where_unused(
        self, own_ctx: PanelContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _capture_backtests(monkeypatch)
        evaluate = FactorPipeline(own_ctx).evaluator(_config(select_top_k=2))
        with pytest.raises(ValueError, match="가중치"):
            evaluate({"w_GP_A": 2.0}, _START, _END, train_end=_START)


# --------------------------------------------------------------------- PL-8
class TestResolvedFactorsWarns:
    def test_dropped_factor_is_logged_once(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """PL-8: 구독 밖 팩터를 로그 없이 빼면 설정보다 적은 팩터로 도는 사실이 사라진다."""
        monkeypatch.setattr(pipeline_mod, "_WARNED_UNSUBSCRIBED", set())
        config = StrategyConfig(factors=("MOM_12_1", "GP_A"), subscribed=("SEP",))

        with caplog.at_level(logging.WARNING, logger=_PIPELINE_LOGGER):
            assert [s.name for s in config.resolved_factors()] == ["MOM_12_1"]
            config.resolved_factors()

        records = [r.getMessage() for r in caplog.records if "GP_A" in r.getMessage()]
        assert len(records) == 1
        assert "SF1" in records[0]


# --------------------------------------------------------------------- B-8
class TestReleaseDailyFields:
    def test_evaluator_releases_fields_after_universe_and_panels(
        self, own_ctx: PanelContext
    ) -> None:
        """B-8: 유니버스(closeunadj·volume 필터)와 패널을 만든 뒤에 놓고, 탐색은 계속 돈다."""
        config = _config(
            universe=UniverseConfig(
                index_membership=None, exclude_distressed=False
            ),  # 최소주가·ADV 필터 켬
            backtest=BacktestConfig(n_stocks=5),
        )
        pipe = FactorPipeline(own_ctx)
        evaluate = pipe.evaluator(config)

        assert not set(RELEASED_DAILY_FIELDS) & set(own_ctx.daily)
        returns = evaluate({"n_stocks": 4}, _START, _END)
        assert len(returns) > 200
        # 부작용: 놓은 필드가 필요한 새 유니버스는 조용히 꺼지지 않고 멈춘다
        with pytest.raises(MissingDataError):
            pipe.universe(
                UniverseConfig(index_membership=None, exclude_distressed=False, min_price_usd=3.0)
            )


# --------------------------------------------------------------------- A 1-13 · CO-1
class TestEngineInputs:
    def test_evaluator_uses_close_to_close_returns(
        self, own_ctx: PanelContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A 1-13(파이프라인 쪽): 하루 빈 가격 뒤 재개일 수익이 NaN 으로 사라지지 않는다."""
        gap_close = own_ctx.daily["close"].copy()
        gap_close.iloc[300, 0] = np.nan
        own_ctx.daily["close"] = gap_close
        calls = _capture_backtests(monkeypatch)

        FactorPipeline(own_ctx).evaluator(_config())({}, _START, _END)

        returns = calls[0]["returns"]
        pd.testing.assert_frame_equal(returns, close_to_close_returns(gap_close), check_exact=True)
        assert np.isfinite(returns.iloc[301, 0])

    def test_impact_cost_gets_trailing_adv(
        self, own_ctx: PanelContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """CO-1 배선: √충격 비용이 켜지면 run·evaluator 가 같은 ADV 를 엔진에 넘긴다."""
        dollar_volume = own_ctx.daily["volume"] * own_ctx.daily["close"]
        expected = dollar_volume.rolling(ADV_WINDOW_DAYS, min_periods=ADV_MIN_PERIODS).mean()
        cost = CostModel(impact_coeff=0.1, portfolio_value=1e6)
        config = _config(backtest=BacktestConfig(n_stocks=5, cost=cost))
        calls = _capture_backtests(monkeypatch)
        pipe = FactorPipeline(own_ctx)

        pipe.evaluator(config)({}, _START, _END)
        pipe.run(config, start=_START)
        pipe.run(_config())

        assert len(calls) == 3
        for call in calls[:2]:
            pd.testing.assert_frame_equal(call["adv_dollars"], expected, check_exact=True)
        assert calls[2]["adv_dollars"] is None

    def test_impact_cost_without_volume_stops(self, own_ctx: PanelContext) -> None:
        own_ctx.daily.pop("volume")
        cost = CostModel(impact_coeff=0.1, portfolio_value=1e6)
        config = _config(backtest=BacktestConfig(n_stocks=5, cost=cost))
        with pytest.raises(MissingDataError, match="volume"):
            FactorPipeline(own_ctx).run(config)


# --------------------------------------------------------------------- D-3(타이밍) · PL-16
class TestExposure:
    def test_combined_exposure_matches_old_product(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """D-3: 운용 경로가 combine_exposures 를 부르고, 옛 인라인 곱과 수치가 같다."""
        calls: list[int] = []
        original = pipeline_mod.combine_exposures

        def spy(*parts: pd.Series) -> pd.Series:
            calls.append(len(parts))
            return original(*parts)

        monkeypatch.setattr(pipeline_mod, "combine_exposures", spy)
        ctx = _timing_ctx()
        config = StrategyConfig(factors=("MOM_12_1",), timing_ma_days=200, target_vol=0.12)

        got = FactorPipeline(ctx).exposure(config)

        bench = ctx.daily["close"]["SPY"]
        timing = momentum_exposure(bench, 200, config.timing_reentry_days)
        vol = volatility_target_exposure(
            close_to_close_returns(bench.to_frame()).iloc[:, 0],
            target_vol=0.12,
            window=config.vol_window,
            min_exposure=config.vol_min_exposure,
            max_exposure=config.vol_max_exposure,
        )
        old = timing * vol.reindex(timing.index).fillna(1.0)
        pd.testing.assert_series_equal(got, old, check_exact=True, check_freq=False)
        assert calls == [2]

    def test_vol_target_sees_return_across_benchmark_gap(self) -> None:
        """PL-16: meta 수익률로 지수를 다시 만들면 공백 다음 날의 50% 수익이 사라졌다."""
        ctx = _timing_ctx(gap=True)
        config = StrategyConfig(factors=("MOM_12_1",), target_vol=0.10, vol_window=20)

        got = FactorPipeline(ctx).exposure(config)

        bench = ctx.daily["close"]["SPY"]
        expected = volatility_target_exposure(
            close_to_close_returns(bench.to_frame()).iloc[:, 0], target_vol=0.10, window=20
        )
        pd.testing.assert_series_equal(got, expected, check_names=False, check_freq=False)
        rebuilt = (1.0 + ctx.meta["benchmark_return"].fillna(0.0)).cumprod()
        old = volatility_target_exposure(rebuilt.pct_change(), target_vol=0.10, window=20)
        assert not np.allclose(got.to_numpy(), old.to_numpy())


# ------------------------------------------------ PL-9 · PL-14 · D-3(레짐) · PL-19
_REGIME_FACTORS = ("MOM_12_1", "MOM_6M", "VOL_52W")


def _regime_config() -> StrategyConfig:
    return StrategyConfig(
        factors=_REGIME_FACTORS,
        regime_conditional=True,
        subscribed=("SEP",),
        # 종가만 있는 컨텍스트 — 다른 입력이 필요한 유니버스 필터는 끈다
        universe=UniverseConfig(
            index_membership=None,
            exclude_financials=False,
            exclude_distressed=False,
            exclude_china=False,
            exclude_ptp=False,
            min_price_usd=0.0,
            min_adv_usd=0.0,
        ),
    )


class TestRegimeScores:
    def test_partial_coverage_uses_composite_rule(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """PL-9: 가중 팩터 하나만 NaN 이어도 종목을 버리던 옛 합 대신 composite 규칙."""
        pipe = FactorPipeline(_close_only_ctx(1500))
        config = _regime_config()
        dates = pipe.signal_dates("ME")
        cols = pipe.close.columns
        shape = (len(dates), len(cols))
        rng = np.random.default_rng(3)
        crafted = {
            name: pd.DataFrame(rng.normal(size=shape), index=dates, columns=cols)
            for name in _REGIME_FACTORS
        }
        crafted["VOL_52W"]["T00"] = np.nan  # 팩터 3개 중 2개 관측 → 커버리지 2/3
        crafted["VOL_52W"]["T01"] = np.nan
        crafted["MOM_6M"]["T01"] = np.nan  # 1/3 → NaN
        monkeypatch.setattr(pipe, "factor_panel", lambda spec, _dates, _config: crafted[spec.name])

        out = pipe.regime_scores(config, min_months=10_000)  # 근거 부족 → 전 신호일 1/N

        assert out["T00"].notna().all()
        assert out["T01"].isna().all()
        expected = composite_score(crafted, None).reindex(columns=cols)
        pd.testing.assert_frame_equal(out, expected, check_exact=False, rtol=1e-12, atol=1e-12)
        assert not out.to_numpy().flags.writeable  # PL-19

    def test_conditional_weights_come_from_ic_proportional_weights(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """D-3(레짐): 운용 경로가 research.regime 의 단일 가중 규칙을 부른다."""
        seen: list[pd.Series] = []
        original = pipeline_mod.ic_proportional_weights

        def spy(mean_ic: pd.Series, **kwargs: Any) -> dict[str, float]:
            seen.append(mean_ic)
            return original(mean_ic, **kwargs)

        monkeypatch.setattr(pipeline_mod, "ic_proportional_weights", spy)

        FactorPipeline(_close_only_ctx(2200)).regime_scores(_regime_config(), min_months=24)

        assert seen
        assert set(seen[0].index) == set(_REGIME_FACTORS)

    def test_cache_key_reflects_subscription(self, own_ctx: PanelContext) -> None:
        """PL-17: 팩터 목록이 같아도 구독이 다르면 다른 스코어다."""
        pipe = FactorPipeline(own_ctx)
        factors = ("MOM_12_1", "PGPR", "GP_A")
        sep_only = _config(factors=factors, regime_conditional=True, subscribed=("SEP",))
        full = _config(factors=factors, regime_conditional=True)

        first = pipe.regime_scores(sep_only, min_months=12)
        second = pipe.regime_scores(full, min_months=12)

        assert second is not first
        assert len(pipe._regime_cache) == 2


# ------------------------------------------------ PL-10 · PL-17 · SEL-3 · PL-15
class TestSelectionAndConfig:
    def test_selection_lag_and_cache_follow_horizon(
        self, own_ctx: PanelContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """PL-10: 지연은 horizon 에서, 그리드는 신호일. PL-17: horizon 이 캐시 키에 든다."""
        seen: list[tuple[int, list[pd.Timestamp]]] = []
        original = selection_mod.SELECTORS["ic"]

        def spy(
            panels: dict[str, pd.DataFrame],
            fwd: pd.DataFrame,
            *,
            end: pd.Timestamp,
            k: int,
            lag: int,
        ) -> list[str]:
            seen.append((lag, list(fwd.index)))
            return original(panels, fwd, end=end, k=k, lag=lag)

        monkeypatch.setitem(selection_mod.SELECTORS, "ic", spy)
        pipe = FactorPipeline(own_ctx)
        config = _config(select_top_k=2)
        end = pd.Timestamp("2021-06-30")

        pipe.selected_scores(config, end)
        pipe.selected_scores(config, end, horizon=42)

        assert [lag for lag, _ in seen] == [2, 3]
        assert seen[0][1] == list(pipe.signal_dates("ME"))
        assert len(pipe._selection_cache) == 2

    @pytest.mark.parametrize(
        "kwargs", [{"regime_conditional": True}, {"select_top_k": 2}], ids=["regime", "select"]
    )
    def test_sub_monthly_grid_rejected_for_ic_lag_paths(self, kwargs: dict[str, Any]) -> None:
        """PL-10: 주간 그리드에서 행 수 지연은 21거래일 순방향 수익을 다 덮지 못한다."""
        with pytest.raises(ValueError, match="월간보다 촘촘"):
            StrategyConfig(factors=("MOM_12_1",), signal_freq="W-FRI", **kwargs)
        StrategyConfig(factors=("MOM_12_1",), signal_freq="QE", **kwargs)  # 분기는 안전한 쪽
        StrategyConfig(factors=("MOM_12_1",), signal_freq="W-FRI")  # 지연을 안 쓰면 허용

    def test_unknown_signal_freq_rejected(self) -> None:
        with pytest.raises(ValueError, match="signal_freq"):
            StrategyConfig(factors=("MOM_12_1",), signal_freq="MONTHLY")

    def test_select_method_typo_rejected_at_load(self) -> None:
        """SEL-3: 오타가 탐색 중 −inf 기록으로 묻히지 않고 로드에서 멈춘다."""
        with pytest.raises(ValueError, match="select_method"):
            StrategyConfig(factors=("MOM_12_1",), select_method="residul")
        with pytest.raises(ConfigError, match="residul"):
            parse_strategy({"factors": ["PER"], "select_method": "residul"}, source="<mem>")

    def test_selection_and_regime_together_rejected(self) -> None:
        """PL-15: run 은 레짐을, evaluator 는 선택을 골라 서로 다른 스코어로 돌았다."""
        with pytest.raises(ValueError, match="함께 켤 수 없"):
            StrategyConfig(factors=("MOM_12_1",), select_top_k=2, regime_conditional=True)

    def test_run_warns_that_selection_is_walk_forward_only(
        self,
        own_ctx: PanelContext,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        _capture_backtests(monkeypatch)
        with caplog.at_level(logging.WARNING, logger=_PIPELINE_LOGGER):
            FactorPipeline(own_ctx).run(_config(select_top_k=2))
        assert any("walk-forward" in r.getMessage() for r in caplog.records)


# --------------------------------------------------------------------- PL-11
class TestMissingTrainEnd:
    def test_selection_without_train_end_warns_once(
        self,
        own_ctx: PanelContext,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """PL-11: train_end 없는 평가(cmd_pbo 경로)는 선택 전략이 아니라 1/N 을 잴 수 있다."""
        _capture_backtests(monkeypatch)
        evaluate = FactorPipeline(own_ctx).evaluator(_config(select_top_k=2))

        with caplog.at_level(logging.WARNING, logger=_PIPELINE_LOGGER):
            evaluate({}, _START, _END)
            evaluate({}, _START, _END)

        assert sum("train_end" in r.getMessage() for r in caplog.records) == 1


# --------------------------------------------------------------------- PL-18 · PL-19
class TestCaches:
    def test_panel_cache_key_covers_every_signal_date(self, own_ctx: PanelContext) -> None:
        """PL-18: 개수·첫·끝이 같은 다른 신호일 집합이 같은 패널을 돌려받지 않는다."""
        pipe = FactorPipeline(own_ctx)
        spec = REGISTRY.get("MOM_12_1")
        dates = pipe.signal_dates("ME")
        mid = len(dates) // 2
        calendar = pipe.close.index
        shifted = calendar[calendar.get_loc(dates[mid]) - 1]
        other = pd.DatetimeIndex([*dates[:mid], shifted, *dates[mid + 1 :]])

        first = pipe.factor_panel(spec, dates)
        second = pipe.factor_panel(spec, other)

        assert len(pipe._panel_cache) == 2
        assert second.index.equals(other)
        assert not first.index.equals(other)
        with pytest.raises(ValueError, match="신호일"):
            pipe.factor_panel(spec, pd.DatetimeIndex([]))

    def test_cached_scores_are_read_only(self, own_ctx: PanelContext) -> None:
        """PL-19: 캐시 프레임을 호출자끼리 공유하므로 제자리 변경을 막는다."""
        scores = FactorPipeline(own_ctx).scores(_config())
        assert not scores.to_numpy().flags.writeable


# --------------------------------------------------------------------- SCO-5 · score 단위
class TestScoreCoverage:
    @staticmethod
    def _panels() -> dict[str, pd.DataFrame]:
        rng = np.random.default_rng(1)
        idx = pd.date_range("2020-01-31", periods=3, freq="ME")
        f1 = pd.DataFrame(rng.normal(size=(3, 4)), index=idx, columns=list("ABCD"))
        f2 = pd.DataFrame(rng.normal(size=(3, 4)), index=idx, columns=list("ABCD"))
        f2["A"] = np.nan
        return {"f1": f1, "f2": f2}

    def test_coverage_drops_are_logged(self, caplog: pytest.LogCaptureFixture) -> None:
        """SCO-5: min_coverage 로 NaN 이 된 칸 수를 남긴다(CLAUDE.md §1)."""
        with caplog.at_level(logging.INFO, logger="opt_portfolio.factor.portfolio.score"):
            out = composite_score(self._panels(), min_coverage=0.75)

        assert out["A"].isna().all()
        assert any("3칸" in r.getMessage() for r in caplog.records)

    def test_time_varying_with_constant_weights_matches_composite(self) -> None:
        panels = self._panels()
        index = panels["f1"].index
        weights = pd.DataFrame({"f1": 2.0, "f2": 1.0}, index=index)

        got = time_varying_composite(panels, weights, min_coverage=0.75)

        expected = composite_score(panels, {"f1": 2.0, "f2": 1.0}, min_coverage=0.75)
        pd.testing.assert_frame_equal(got, expected, check_exact=False, rtol=1e-12, atol=1e-12)

    @pytest.mark.parametrize(
        "weights",
        [{"f1": 1.0, "typo": 1.0}, {"f1": np.nan, "f2": 1.0}],
        ids=["key", "nan"],
    )
    def test_time_varying_rejects_bad_weights(self, weights: dict[str, float]) -> None:
        panels = self._panels()
        frame = pd.DataFrame(weights, index=panels["f1"].index)
        with pytest.raises(ValueError, match="가중치"):
            time_varying_composite(panels, frame)
