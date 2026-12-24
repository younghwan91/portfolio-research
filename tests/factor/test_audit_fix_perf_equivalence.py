"""
감사 B-1~B-4 메모리·CPU 수정의 수치 동일성.

네 수정은 모두 "같은 값을 덜 만들기" 다. 연구 수치가 한 비트라도 움직이면 성능
수정이 아니라 다른 실험이 되므로, 옛 경로를 테스트 안에서 그대로 계산해 새 경로와
`check_exact=True` 로 비교한다.

- B-1 승격 캐시 비우기: 비운 뒤 다시 승격해도 값이 같다.
- B-2 일별 그리드 팩터는 신호일로 먼저 줄인 뒤 꼬리(역수·윈저·중립화·부호)를 건다.
  분기 그리드 팩터는 신호일에서 공시일 기준으로 승격한 뒤 꼬리를 건다(QL-1,
  `tests/factor/test_pit_tail.py`).
- B-3 합성 스코어 LRU: 같은 입력이면 같은 프레임, 가중치가 다르면 다른 프레임.
- B-4 forward_returns_at: `forward_returns(...).reindex(dates)` 와 같은 값.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

import opt_portfolio.factor.library  # noqa: F401
from opt_portfolio.factor.data.store import PITStore
from opt_portfolio.factor.dsl import expr as expr_mod
from opt_portfolio.factor.dsl.context import PanelContext
from opt_portfolio.factor.dsl.expr import F
from opt_portfolio.factor.dsl.registry import REGISTRY, FactorSpec
from opt_portfolio.factor.pipeline import FactorPipeline, StrategyConfig
from opt_portfolio.factor.portfolio.score import composite_score
from opt_portfolio.factor.research.ic import forward_returns, forward_returns_at
from opt_portfolio.factor.research.selection import SELECTORS
from opt_portfolio.factor.universe.filters import UniverseConfig
from tests.factor.conftest import BENCH

_UNIVERSE = UniverseConfig(index_membership=None, min_adv_usd=0.0, exclude_distressed=False)


def _old_panel(ctx: PanelContext, spec: FactorSpec, dates: pd.DatetimeIndex) -> pd.DataFrame:
    """B-2 전 pipeline.factor_panel 의 계산 — 전 거래일에서 꼬리를 건 뒤 신호일로 줄인다.

    QL-1 수정(2026-12-07) 뒤로 분기 팩터의 꼬리도 이 경로에서 일별 행으로 돈다
    (`expr.CrossSection`·`expr.Neutralize` 가 분기 자식을 먼저 승격한다). 그래서 분기
    팩터의 기준값은 '분기 행 꼬리 → 승격'이 아니라 '승격 → 거래일 행 꼬리'다.
    """
    return ctx.eval_daily(spec.scoring_expr()).reindex(dates, method="ffill")


def _with_sectors(ctx: PanelContext, **daily_override: pd.DataFrame) -> PanelContext:
    """
    섹터가 4개 + 라벨 결측 1종목인 컨텍스트. 합성 스토어는 섹터가 사실상 1개
    (Technology + FINCO 하나)라 중립화 회귀가 거의 아무 일도 하지 않는다.
    """
    tickers = list(ctx.daily["close"].columns)
    cycle = ["Technology", "Healthcare", "Energy", "Industrials"]
    labels: list[object] = [cycle[i % len(cycle)] for i in range(len(tickers))]
    labels[3] = None  # 라벨 결측 — 설계행렬에서 NaN 으로 빠져야 한다
    sector = pd.Series(labels, index=tickers, dtype=object)
    return PanelContext(
        quarterly=ctx.quarterly,
        availability=ctx.availability,
        daily={**ctx.daily, **daily_override},
        meta={**ctx.meta, "sector": sector},
        calendar=ctx.calendar,
        availability_by_source=ctx.availability_by_source,
    )


# --------------------------------------------------------------------- B-4
def _close_with_edge_cases() -> pd.DataFrame:
    idx = pd.bdate_range("2021-01-04", periods=40)
    rng = np.random.default_rng(7)
    close = pd.DataFrame(
        100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.02, (len(idx), 4)), axis=0)),
        index=idx,
        columns=["NANCO", "ZEROCO", "DELIST", "FLATZERO"],
    )
    close.iloc[12, 0] = np.nan  # 가격 결측 하루
    close.iloc[15, 1] = 0.0  # 0 가격 — 진입가면 ±inf
    close.iloc[25:, 2] = np.nan  # 상장폐지 — NaN 꼬리
    close.iloc[20:24, 3] = 0.0  # 연속 0 — 0/0 = NaN
    return close


class TestForwardReturnsAt:
    @pytest.mark.parametrize("horizon", [0, 1, 3, 21])
    def test_matches_full_definition_on_calendar_dates(self, horizon: int) -> None:
        close = _close_with_edge_cases()
        dates = close.index[[0, 3, 11, 14, 19, 20, 24, 30, 36, 39]]

        new = forward_returns_at(close, dates, horizon)
        old = forward_returns(close, horizon).reindex(dates)

        pd.testing.assert_frame_equal(new, old, check_exact=True)

    def test_edge_cases_are_actually_exercised(self) -> None:
        """비교가 NaN 끼리만 맞는 것이 아님을 확인 — 0 진입가·NaN·유한값이 모두 나온다.

        IC-6 이후 진입가 0 이 만드는 ±inf 는 NaN 이다(예전에는 inf 가 나오는지를 확인했다).
        """
        close = _close_with_edge_cases()
        dates = close.index[[0, 3, 11, 14, 19, 20, 24, 30, 36, 39]]
        vals = forward_returns_at(close, dates, 1).to_numpy()

        assert close.iloc[15, 1] == 0.0  # ZEROCO 진입가 0
        assert dates[3] == close.index[14]
        assert np.isnan(vals[3, 1])  # ±inf 가 아니라 NaN
        assert not np.isinf(vals).any()
        assert np.isnan(vals).any()  # 결측·0/0·폐지·끝 범위
        assert np.isfinite(vals).any()

    @pytest.mark.parametrize("horizon", [1, 3, 5])
    def test_delisting_tail_matches_definition(self, horizon: int) -> None:
        """IC-2: 폐지 청산이 실제로 일어나는 날짜에서도 정의와 비트 동일하다."""
        close = _close_with_edge_cases()
        dates = close.index[20:26]  # DELIST 의 마지막 관측(24) 직전·직후
        new = forward_returns_at(close, dates, horizon)
        old = forward_returns(close, horizon).reindex(dates)

        pd.testing.assert_frame_equal(new, old, check_exact=True)
        # 신호 22 → 진입 23, 청산 23+h ≥ 24. h > 1 이면 폐지 꼬리라 마지막 관측가(24)로 청산
        # (예전 정의는 NaN — 폐지 종목이 IC 에서 빠졌다)
        expected = close.iloc[24, 2] / close.iloc[23, 2] - 1.0
        assert new.loc[close.index[22], "DELIST"] == expected

    def test_whole_calendar(self) -> None:
        close = _close_with_edge_cases()
        new = forward_returns_at(close, close.index, 2)
        old = forward_returns(close, 2).reindex(close.index)
        pd.testing.assert_frame_equal(new, old, check_exact=True)

    def test_date_outside_index_falls_back(self) -> None:
        close = _close_with_edge_cases()
        saturday, beyond = pd.Timestamp("2021-01-09"), pd.Timestamp("2022-06-30")
        dates = pd.DatetimeIndex([close.index[3], saturday, close.index[10], beyond])

        new = forward_returns_at(close, dates, 2)
        old = forward_returns(close, 2).reindex(dates)

        pd.testing.assert_frame_equal(new, old, check_exact=True)

    def test_non_float64_falls_back(self) -> None:
        close = _close_with_edge_cases().astype("float32")
        dates = close.index[[1, 5, 30]]
        pd.testing.assert_frame_equal(
            forward_returns_at(close, dates, 1),
            forward_returns(close, 1).reindex(dates),
            check_exact=True,
        )

    def test_pipeline_cache_matches_old_formula(self, synth_ctx: PanelContext) -> None:
        pipe = FactorPipeline(synth_ctx)
        dates = pipe.signal_dates("ME")

        new = pipe._forward_returns("ME", 21)
        old = forward_returns(pipe.close, horizon=21).reindex(dates)

        pd.testing.assert_frame_equal(new, old, check_exact=True)
        assert pipe._forward_returns("ME", 21) is new  # (freq, horizon) 캐시


# --------------------------------------------------------------------- B-2
class TestFactorPanelEquivalence:
    @pytest.mark.parametrize(
        ("name", "grid"),
        [
            ("PGPR", "daily"),  # 일별, 역수, 중립화 없음
            ("SIZE", "daily"),  # 일별, 부호 반전
            ("MOM_12_1", "daily"),  # 일별, 가격만
            ("GP_A", "quarterly"),  # 분기 — 신호일에서 승격한 뒤 꼬리 (QL-1)
        ],
    )
    def test_registry_factor_matches_old_path(
        self, synth_ctx: PanelContext, name: str, grid: str
    ) -> None:
        spec = REGISTRY.get(name)
        assert spec.expr.eval(synth_ctx).grid == grid  # 전제: 의도한 경로를 타는가

        pipe = FactorPipeline(synth_ctx)
        dates = pipe.signal_dates("ME")
        new = pipe.factor_panel(spec, dates)
        old = _old_panel(synth_ctx, spec, dates)

        pd.testing.assert_frame_equal(new, old, check_exact=True)
        assert new.notna().to_numpy().any()

    @pytest.mark.parametrize(
        "spec",
        [
            FactorSpec(
                name="AUDIT_PGPR_SECTOR",
                category="value_price",
                expr=F.mcap / F.gp,
                invert=True,
                neutralize=("sector",),
                requires=frozenset({"SF1", "SEP"}),
            ),
            FactorSpec(
                name="AUDIT_MOM_SECTOR_SIZE",
                category="price",
                expr=F.close.mom(126, skip=21),
                direction=-1,
                neutralize=("sector", "size"),
                requires=frozenset({"SEP"}),
            ),
            FactorSpec(
                name="AUDIT_GPA_SECTOR",
                category="quality",
                expr=F.gp / F.assets,
                neutralize=("sector",),
            ),
        ],
        ids=lambda s: s.name,
    )
    def test_neutralized_factor_matches_old_path(
        self, synth_ctx: PanelContext, spec: FactorSpec
    ) -> None:
        """
        중립화 팩터는 레지스트리에 있는 것(PRR·PITR·EV_RD …)이 모두 합성 스토어에 없는
        필드(rnd·intangibles·capex)를 요구한다 — 같은 꼬리를 가진 임시 스펙으로 검증한다.
        """
        ctx = _with_sectors(synth_ctx)
        pipe = FactorPipeline(ctx)
        dates = pipe.signal_dates("ME")

        new = pipe.factor_panel(spec, dates)
        old = _old_panel(ctx, spec, dates)

        pd.testing.assert_frame_equal(new, old, check_exact=True)
        assert new.notna().to_numpy().any()

    def test_daily_neutralize_runs_on_signal_rows_only(
        self, synth_ctx: PanelContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """B-2 가 실제로 적용되는가 — 중립화 회귀가 신호일 행에서만 돈다."""
        ctx = _with_sectors(synth_ctx)
        pipe = FactorPipeline(ctx)
        dates = pipe.signal_dates("ME")
        spec = FactorSpec(
            name="AUDIT_PGPR_ROWS",
            category="value_price",
            expr=F.mcap / F.gp,
            invert=True,
            neutralize=("sector",),
        )
        seen: list[int] = []
        original = expr_mod._residualize

        def spy(data: pd.DataFrame, design: dict[str, pd.DataFrame]) -> pd.DataFrame:
            seen.append(len(data.index))
            return original(data, design)

        monkeypatch.setattr(expr_mod, "_residualize", spy)
        pipe.factor_panel(spec, dates)

        assert seen == [len(dates)]
        assert len(dates) < len(ctx.trading_calendar)

    def test_missing_signal_date_falls_back_to_ffill(self, synth_ctx: PanelContext) -> None:
        """
        일별 인덱스에 신호일이 빠지면(전부 NaN 인 날을 버린 mcap 피벗) 옛 경로는 앞
        행을 끌어온다. 이때는 전체에서 계산해야 같은 값이 나온다.
        """
        dates = FactorPipeline(synth_ctx).signal_dates("ME")
        mcap = synth_ctx.daily["mcap"].drop(index=[dates[5], dates[17]])
        ctx = _with_sectors(synth_ctx, mcap=mcap)
        assert not dates.isin(ctx.daily["mcap"].index).all()  # 전제

        spec = FactorSpec(
            name="AUDIT_SIZE_GAP",
            category="value_price",
            expr=F.mcap,
            direction=-1,
            neutralize=("sector", "size"),
            requires=frozenset({"SEP"}),
        )
        pipe = FactorPipeline(ctx)
        new = pipe.factor_panel(spec, dates)
        old = _old_panel(ctx, spec, dates)

        pd.testing.assert_frame_equal(new, old, check_exact=True)
        assert new.notna().to_numpy().any()


# --------------------------------------------------------------------- B-3
class TestScoreCache:
    @staticmethod
    def _config(select_top_k: int = 0) -> StrategyConfig:
        return StrategyConfig(
            factors=("PGPR", "GP_A", "MOM_12_1"),
            universe=_UNIVERSE,
            benchmark=BENCH,
            select_top_k=select_top_k,
        )

    def test_repeated_and_equivalent_calls_hit_cache(self, synth_ctx: PanelContext) -> None:
        pipe = FactorPipeline(synth_ctx)
        cfg = self._config()

        first = pipe.scores(cfg)
        assert pipe.scores(cfg) is first
        assert pipe.scores(self._config()) is first  # 새 객체지만 같은 설정

        dates = pipe.signal_dates(cfg.signal_freq)
        panels = {s.name: pipe.factor_panel(s, dates, cfg) for s in cfg.resolved_factors()}
        pd.testing.assert_frame_equal(first, composite_score(panels, None), check_exact=True)

    def test_different_weights_give_different_frame(self, synth_ctx: PanelContext) -> None:
        pipe = FactorPipeline(synth_ctx)
        cfg = self._config()
        weights = {"PGPR": 2.0, "GP_A": 1.0, "MOM_12_1": 0.5}

        equal = pipe.scores(cfg)
        weighted = pipe.scores(cfg, factor_weights=weights)

        assert weighted is not equal
        assert not weighted.equals(equal)
        assert pipe.scores(cfg, factor_weights=dict(weights)) is weighted

        dates = pipe.signal_dates(cfg.signal_freq)
        panels = {s.name: pipe.factor_panel(s, dates, cfg) for s in cfg.resolved_factors()}
        pd.testing.assert_frame_equal(weighted, composite_score(panels, weights), check_exact=True)

    def test_cache_is_bounded(self, synth_ctx: PanelContext) -> None:
        pipe = FactorPipeline(synth_ctx)
        cfg = self._config()
        for w in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0):
            pipe.scores(cfg, factor_weights={"PGPR": w, "GP_A": 1.0, "MOM_12_1": 1.0})
        assert len(pipe._score_cache) <= 4

    def test_selected_scores_match_old_path(self, synth_ctx: PanelContext) -> None:
        pipe = FactorPipeline(synth_ctx)
        cfg = self._config(select_top_k=2)
        train_end = pd.Timestamp("2021-06-30")

        first = pipe.selected_scores(cfg, train_end=train_end)
        assert pipe.selected_scores(cfg, train_end=train_end) is first

        # 옛 경로: 전체 D×N 순방향 수익으로 고르고, 고른 패널을 그대로 합성
        dates = pipe.signal_dates(cfg.signal_freq)
        panels = {s.name: pipe.factor_panel(s, dates, cfg) for s in cfg.resolved_factors()}
        old_fwd = forward_returns(pipe.close, horizon=21).reindex(dates)
        names = SELECTORS[cfg.select_method](panels, old_fwd, end=train_end, k=cfg.select_top_k)
        # 캐시 키는 (해석된 팩터, freq, horizon, k, 기준, train_end) 다 (리뷰 PL-17)
        assert list(pipe._selection_cache.values()) == [names]

        chosen = {n: p for n, p in panels.items() if n in names}
        pd.testing.assert_frame_equal(first, composite_score(chosen, None), check_exact=True)


# --------------------------------------------------------------------- B-1
class TestClearPromoteCache:
    def test_clear_then_recompute_gives_same_values(self, synth_ctx: PanelContext) -> None:
        first = synth_ctx.eval_daily(F.netinc)
        assert synth_ctx.eval_daily(F.netinc) is first  # 캐시 히트 (같은 원본 프레임)

        synth_ctx.clear_promote_cache()
        assert len(synth_ctx._promote_cache) == 0

        again = synth_ctx.eval_daily(F.netinc)
        assert again is not first  # 다시 계산했다
        pd.testing.assert_frame_equal(again, first, check_exact=True)

    def test_universe_clears_cache(self, synth_ctx: PanelContext) -> None:
        synth_ctx.eval_daily(F.netinc)
        assert len(synth_ctx._promote_cache) > 0

        FactorPipeline(synth_ctx).universe(_UNIVERSE)

        assert len(synth_ctx._promote_cache) == 0

    def test_evaluator_prewarms_panels_and_clears(
        self, synth_store: PITStore, synth_ctx: PanelContext
    ) -> None:
        cfg = StrategyConfig(
            factors=("PGPR", "GP_A", "MOM_12_1"), universe=_UNIVERSE, benchmark=BENCH
        )
        # evaluator 는 ctx.daily 의 closeunadj·volume 을 놓는다(B-8) — 모듈 공용 ctx 대신 새 ctx
        own_ctx = synth_store.build_context(benchmark=BENCH)
        warmed = FactorPipeline(own_ctx)
        warmed.evaluator(cfg)

        assert len(own_ctx._promote_cache) == 0
        assert len(warmed._panel_cache) == len(cfg.factors)

        # 미리 계산하고 캐시를 비운 패널이 지연 계산한 패널과 같다
        lazy = FactorPipeline(synth_ctx)
        dates = lazy.signal_dates(cfg.signal_freq)
        for spec in cfg.resolved_factors():
            pd.testing.assert_frame_equal(
                warmed.factor_panel(spec, dates), lazy.factor_panel(spec, dates), check_exact=True
            )
