"""
절대 규칙을 고정하는 테스트 — 2026-12-24 변이 검사에서 살아남은 구멍을 막는다.

코드를 일부러 망가뜨려도(폴드 선택이 test 구간을 보게, 레짐 IC 지연을 없애게, 공식 경로에서 비용을
0 으로) 기존 테스트가 전부 통과했다. 여기 테스트는 각각 그런 변이 하나 이상에서 실패한다.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

import opt_portfolio.factor.library  # noqa: F401 — 팩터 등록
import opt_portfolio.factor.pipeline as pipeline_mod
from opt_portfolio.factor import cli
from opt_portfolio.factor.backtest.costs import CostModel
from opt_portfolio.factor.backtest.engine import BacktestConfig
from opt_portfolio.factor.dsl.context import PanelContext
from opt_portfolio.factor.dsl.expr import F
from opt_portfolio.factor.dsl.registry import FactorSpec
from opt_portfolio.factor.optimize.walkforward import run_walk_forward
from opt_portfolio.factor.pipeline import FactorPipeline, StrategyConfig
from opt_portfolio.factor.universe.filters import UniverseConfig

REPO = Path(__file__).resolve().parents[2]
OPEN = UniverseConfig(
    index_membership=None,
    exclude_financials=False,
    exclude_distressed=False,
    exclude_china=False,
    exclude_ptp=False,
    min_price_usd=0.0,
    min_adv_usd=0.0,
)
FACTORS = ("MOM_12_1", "MOM_6M", "VOL_52W")


def _close(n_days: int, n_names: int = 20, seed: int = 5) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2005-01-03", periods=n_days)
    names = [f"T{i:02d}" for i in range(n_names)] + ["SPY"]
    steps = rng.normal(0.0003, 0.015, (n_days, len(names)))
    return pd.DataFrame(100 * np.exp(np.cumsum(steps, axis=0)), index=days, columns=names)


def _config(**kwargs: Any) -> StrategyConfig:
    base: dict[str, Any] = {
        "factors": FACTORS,
        "subscribed": ("SEP",),
        "universe": OPEN,
        "backtest": BacktestConfig(
            n_stocks=5,
            rebalance="ME",
            max_weight=1.0,
            cost=CostModel(commission_bps=5, slippage_bps=40),
        ),
    }
    return StrategyConfig(**{**base, **kwargs})


class TestFoldIsolation:
    """폴드의 팩터 선택은 그 폴드의 학습 끝까지만 본다."""

    def test_every_call_gets_its_own_train_end(self) -> None:
        calls: list[tuple[pd.Timestamp, pd.Timestamp, pd.Timestamp]] = []

        def evaluate(
            params: dict, start: pd.Timestamp, end: pd.Timestamp, train_end: pd.Timestamp
        ) -> pd.Series:
            calls.append((start, end, train_end))
            days = pd.bdate_range(start, end)
            rng = np.random.default_rng(params["n"])
            return pd.Series(rng.normal(0.0005, 0.01, len(days)), index=days)

        result = run_walk_forward(
            evaluate,
            {"n": ("cat", [10, 20])},
            pd.bdate_range("2010-01-01", "2016-12-31"),
            method="grid",
            n_trials_per_fold=2,
            min_train_years=5,
        )

        expected = set()
        for fold in result.folds:
            expected.add((fold.train_start, fold.train_end, fold.train_end))
            expected.add((fold.test_start, fold.test_end, fold.train_end))
            assert fold.train_end < fold.test_start
        assert len(result.folds) >= 2
        assert set(calls) == expected

    def test_evaluator_selects_with_train_end(self, monkeypatch: pytest.MonkeyPatch) -> None:
        pipe = FactorPipeline(_close_ctx(1500))
        config = _config(select_top_k=1)
        seen: list[pd.Timestamp] = []
        original = pipe.selected_scores

        def spy(cfg: StrategyConfig, train_end: pd.Timestamp, **kw: Any) -> pd.DataFrame:
            seen.append(train_end)
            return original(cfg, train_end, **kw)

        monkeypatch.setattr(pipe, "selected_scores", spy)
        days = pipe.close.index
        pipe.evaluator(config)({}, days[1200], days[-1], days[1150])
        assert seen == [days[1150]]


def _close_ctx(n_days: int) -> PanelContext:
    return PanelContext(daily={"close": _close(n_days)})


def test_regime_scores_ignore_prices_after_the_signal() -> None:
    """신호일 뒤의 가격을 전부 바꿔도 그날까지의 점수는 같다.

    IC 는 순방향 수익을 쓰므로 지연을 빼먹으면 직전 달의 IC 가 신호일 이후 수익을 담는다. 신호일
    하나로는 새는 달을 놓칠 수 있어(레짐이 달라 가중에 안 들어가면 티가 안 난다) 여러 달을 본다.
    """
    close = _close(3000)
    config = _config(regime_conditional=True)
    base = FactorPipeline(PanelContext(daily={"close": close}))
    scores = base.regime_scores(config, min_months=12)
    equal = base.scores(config)
    dates = scores.index
    conditional = (scores - equal).abs().max(axis=1) > 1e-9
    assert conditional.iloc[-26:].sum() >= 15, "조건부 가중이 없으면 이 검사는 아무것도 보지 않는다"

    rng = np.random.default_rng(1)
    for cut in dates[-26:-1:2]:
        shocked = close.copy()
        after = shocked.index > cut
        jumps = rng.normal(0.0, 0.25, (int(after.sum()), shocked.shape[1]))
        shocked.loc[after] = close.loc[:cut].iloc[-1].to_numpy() * np.exp(np.cumsum(jumps, axis=0))
        got = FactorPipeline(PanelContext(daily={"close": shocked})).regime_scores(
            config, min_months=12
        )
        pd.testing.assert_frame_equal(got.loc[:cut], scores.loc[:cut], obj=f"cut={cut.date()}")


class TestOfficialPathMatchesBacktest:
    """walk-forward 평가기가 비용·타이밍·유니버스를 빠뜨리면 공식 성과가 조용히 좋아진다."""

    def test_same_returns_as_run(self, monkeypatch: pytest.MonkeyPatch) -> None:
        config = _config(timing_ma_days=60)
        close = _close(900)
        start, end = close.index[400], close.index[-1]
        expected = FactorPipeline(PanelContext(daily={"close": close})).run(config, start, end)
        assert expected.exposure.min() == 0.0
        assert expected.exposure.max() == 1.0
        assert expected.turnover.sum() > 1.0

        calls: list[dict[str, Any]] = []
        original = pipeline_mod.run_backtest

        def spy(*args: Any, **kwargs: Any) -> Any:
            calls.append(kwargs)
            return original(*args, **kwargs)

        monkeypatch.setattr(pipeline_mod, "run_backtest", spy)
        pipe = FactorPipeline(PanelContext(daily={"close": close}))
        got = pipe.evaluator(config)({}, start, end)

        pd.testing.assert_series_equal(got, expected.returns)
        assert calls[0]["universe"] is pipe.eligible(config)


class TestTailUsesOnlyEligibleNames:
    """윈저 분위수와 섹터 평균에도 유니버스 밖 종목이 들어가지 않는다."""

    MEMBERS = [f"M{i:02d}" for i in range(24)]
    OUTSIDE = [f"X{i:02d}" for i in range(24)]

    def _ctx(self, names: list[str]) -> PanelContext:
        days = pd.bdate_range("2020-01-01", periods=260)
        quarters = pd.to_datetime(["2019-12-31", "2020-03-31", "2020-06-30"])
        close, value, filed = {}, {}, {}
        for name in names:
            rng = np.random.default_rng(int(name[1:]) + (500 if name[0] == "X" else 0))
            scale = 5.0 if name[0] == "X" else 1.0
            close[name] = 50 + scale * rng.normal(size=len(days)).cumsum()
            value[name] = scale * rng.normal(size=3)
            filed[name] = quarters + pd.Timedelta(days=40)
        sector = pd.Series({n: "Tech" if int(n[1:]) % 2 else "Energy" for n in names})
        return PanelContext(
            daily={"close": pd.DataFrame(close, index=days)},
            quarterly={"netinc": pd.DataFrame(value, index=quarters)},
            availability=pd.DataFrame(filed, index=quarters),
            meta={"sector": sector},
        )

    @pytest.mark.parametrize("field", ["close", "netinc"])
    def test_members_score_the_same_with_outsiders_present(self, field: str) -> None:
        spec = FactorSpec(
            name=f"SCOPE_{field}",
            category="quality",
            expr=getattr(F, field),
            neutralize=("sector",),
            winsor=0.1,
        )
        panels = []
        for names in (self.MEMBERS, self.MEMBERS + self.OUTSIDE):
            ctx = self._ctx(names)
            days = ctx.trading_calendar
            mask = pd.DataFrame(False, index=days, columns=names)
            mask[self.MEMBERS] = True
            panels.append(spec.score_panel(ctx, days[[150, 200, 250]], mask))
        narrow, wide = panels
        assert narrow.notna().all().all()
        pd.testing.assert_frame_equal(wide[self.MEMBERS], narrow[self.MEMBERS])
        assert wide[self.OUTSIDE].isna().all().all()


@pytest.mark.parametrize(
    ("section", "expected"),
    [
        ({"backtest": {"cost": {"slippage_bps": 0.0}}}, "slippage_bps=0"),
        ({"backtest": {"cost": {"commission_bps": 0.0}}}, "commission_bps=0"),
        ({"universe": {"min_adv_usd": 0.0}}, "min_adv_usd=0"),
        ({"universe": {"min_price_usd": 0.0}}, "min_price_usd=0"),
        ({"universe": {"index_membership": "sp500_ever"}}, "index_membership=sp500_ever"),
    ],
    ids=["slippage", "commission", "adv", "price", "lookahead-index"],
)
def test_each_disabled_guard_is_named(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, section: dict, expected: str
) -> None:
    """§1-b: 장치 하나만 꺼도 그 이름이 경고에 나온다."""
    import json

    path = tmp_path / "s.json"
    path.write_text(json.dumps({"factors": ["MOM_12_1"], **section}), encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="opt_portfolio.factor.cli"):
        cli.load_strategy(path)
    assert expected in caplog.text


def _notes(node: Any) -> list[str]:
    if not isinstance(node, dict):
        return []
    own = [str(v) for k, v in node.items() if k.startswith("_") and str(v).strip()]
    return own + [n for v in node.values() for n in _notes(v)]


@pytest.mark.parametrize(
    "path", sorted((REPO / "configs").glob("strategy*.json")), ids=lambda p: p.name
)
def test_shipped_config_explains_disabled_guards(
    path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """§1-b: 방어 장치를 끈 공개 설정은 이유를 `_` 주석으로 파일 안에 남긴다."""
    import json

    with caplog.at_level(logging.WARNING, logger="opt_portfolio.factor.cli"):
        cli.load_strategy(path)
    if "방어 장치를 끈 설정" in caplog.text:
        assert _notes(json.loads(path.read_text(encoding="utf-8"))), f"{path.name}: 이유가 없다"
