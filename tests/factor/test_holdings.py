"""
현재 보유목록 산출 — 연구에서 운용으로 넘어가는 지점.

가장 중요한 성질은 **백테스트와 같은 규칙으로 뽑히는가**다. 실전 목록이
다른 경로로 계산되면 그동안의 검증이 전부 무의미해진다. 그래서 엔진의
`_select`·`select_with_band`·`_weights_for` 를 그대로 재사용하고, 엔진의 마지막
리밸런싱 행과 대조한다 (`TestEngineParity`, AUDIT A 1-7).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from opt_portfolio.factor.backtest.engine import (
    BacktestConfig,
    _weights_for,
    close_to_close_returns,
)
from opt_portfolio.factor.holdings import (
    current_holdings,
    exposure_at,
    rebalance_plan,
    resolve_signal_date,
    validate_target_weights,
)
from opt_portfolio.factor.pipeline import FactorPipeline, StrategyConfig
from opt_portfolio.factor.universe.filters import UniverseConfig
from tests.factor.conftest import BENCH


@pytest.fixture
def scores_and_prices():
    dates = pd.date_range("2024-01-31", periods=6, freq="ME")
    tickers = [f"T{i:02d}" for i in range(10)]
    rng = np.random.default_rng(5)
    scores = pd.DataFrame(rng.normal(size=(len(dates), len(tickers))), index=dates, columns=tickers)
    # 마지막 신호일에 순위를 확정적으로 만든다
    scores.iloc[-1] = np.arange(len(tickers), dtype=float)
    cal = pd.date_range("2024-01-01", periods=200, freq="B")
    close = pd.DataFrame(100.0, index=cal, columns=tickers)
    return scores, close


class TestCurrentHoldings:
    def test_picks_top_n_by_score(self, scores_and_prices) -> None:
        scores, close = scores_and_prices

        held = current_holdings(scores, close, config=BacktestConfig(n_stocks=3))

        assert list(held.index) == ["T09", "T08", "T07"], "스코어 상위가 아니다"

    def test_weights_sum_to_one(self, scores_and_prices) -> None:
        scores, close = scores_and_prices

        held = current_holdings(scores, close, config=BacktestConfig(n_stocks=5))

        assert held["weight"].sum() == pytest.approx(1.0)

    def test_equal_weighting_is_equal(self, scores_and_prices) -> None:
        scores, close = scores_and_prices

        held = current_holdings(scores, close, config=BacktestConfig(n_stocks=4, weighting="equal"))

        assert held["weight"].std() == pytest.approx(0.0, abs=1e-12)

    def test_universe_mask_excludes(self, scores_and_prices) -> None:
        """유니버스에서 빠진 종목은 스코어가 높아도 담기지 않는다."""
        scores, close = scores_and_prices
        mask = pd.DataFrame(True, index=scores.index, columns=scores.columns)
        mask.loc[:, "T09"] = False

        held = current_holdings(scores, close, config=BacktestConfig(n_stocks=3), universe=mask)

        assert "T09" not in held.index


class TestRebalancePlan:
    def test_reports_buy_sell_hold(self) -> None:
        target = pd.Series({"A": 0.5, "B": 0.5})
        current = pd.Series({"B": 0.5, "C": 0.5})

        plan = rebalance_plan(target, current)

        assert plan.loc["A", "action"] == "매수"
        assert plan.loc["C", "action"] == "매도"
        assert plan.loc["B", "action"] == "유지"

    def test_resized_positions_are_not_called_hold(self) -> None:
        """50% → 12.5% 로 줄일 종목이 '유지'로 나와 행동 열만 보면 팔지 않게 됐다."""
        plan = rebalance_plan(
            pd.Series({"A": 0.125, "B": 0.5, "C": 0.2}), pd.Series({"A": 0.5, "B": 0.3, "C": 0.2})
        )

        assert plan["action"].to_dict() == {"A": "축소", "B": "확대", "C": "유지"}

    def test_turnover_is_one_way(self) -> None:
        """회전율은 편도 기준 — 비용 모델과 규약을 맞춘다."""
        target = pd.Series({"A": 1.0})
        current = pd.Series({"B": 1.0})

        plan = rebalance_plan(target, current)

        assert plan["diff"].abs().sum() / 2 == pytest.approx(1.0)

    def test_empty_current_is_all_buy(self) -> None:
        plan = rebalance_plan(pd.Series({"A": 0.6, "B": 0.4}), pd.Series(dtype=float))

        assert set(plan["action"]) == {"매수"}

    def test_zero_to_zero_row_is_dropped(self) -> None:
        """HD-7: 목표·현재 모두 0 인 종목은 '매도'가 아니라 계획에서 빠진다."""
        plan = rebalance_plan(pd.Series({"A": 1.0, "Z": 0.0}), pd.Series({"A": 1.0, "Z": 0.0}))

        assert "Z" not in plan.index
        assert plan.loc["A", "action"] == "유지"

    def test_negative_weight_is_rejected(self) -> None:
        """HD-7: 음수 비중이 '매수'로 찍히던 결함 — 공매도는 지원하지 않는다."""
        with pytest.raises(ValueError, match="음수"):
            rebalance_plan(pd.Series({"A": 1.0}), pd.Series({"A": 1.2, "B": -0.2}))

    def test_current_over_one_is_rejected(self) -> None:
        """HD-7: 현재 비중 합이 1 을 넘으면 회전율이 엔진 규약과 다른 뜻이 된다."""
        with pytest.raises(ValueError, match="합이 1 을 넘는다"):
            rebalance_plan(pd.Series({"A": 1.0}), pd.Series({"A": 0.8, "B": 0.4}))

    def test_cash_in_target_is_allowed(self) -> None:
        """노출 50% 를 곱한 목표(합 0.5)는 정상 입력이다 — 나머지는 현금."""
        plan = rebalance_plan(pd.Series({"A": 0.5}), pd.Series({"A": 1.0}))

        assert plan.loc["A", "diff"] == pytest.approx(-0.5)


class TestSignalDate:
    def test_as_of_before_data_raises(self, scores_and_prices) -> None:
        """A 1-8: 데이터 이전 as_of 가 최신 신호일로 감겨 오늘 목록을 내던 결함."""
        scores, close = scores_and_prices

        with pytest.raises(ValueError, match="이르다"):
            current_holdings(scores, close, config=BacktestConfig(n_stocks=3), as_of="1990-01-01")

    def test_resolve_picks_latest_signal_on_or_before(self) -> None:
        dates = pd.DatetimeIndex(["2024-01-31", "2024-02-29", "2024-03-29"])

        assert resolve_signal_date(dates, "2024-03-15") == pd.Timestamp("2024-02-29")
        assert resolve_signal_date(dates, None) == pd.Timestamp("2024-03-29")

    def test_mid_month_as_of_uses_signal_date_universe(self, scores_and_prices) -> None:
        """HD-5: 월중 as_of 에 스코어는 지난 월말, 유니버스는 as_of 를 쓰던 결함.

        T09 는 4월 말 신호일에는 편입, 5월 중순에는 제외된다. 기준일은 4월 말 신호일
        하나이므로 T09 가 담겨야 한다.
        """
        scores, close = scores_and_prices
        scores.loc[pd.Timestamp("2024-04-30")] = np.arange(scores.shape[1], dtype=float)
        mask = pd.DataFrame(True, index=close.index, columns=close.columns)
        mask.loc[mask.index > pd.Timestamp("2024-04-30"), "T09"] = False

        held = current_holdings(
            scores, close, config=BacktestConfig(n_stocks=3), universe=mask, as_of="2024-05-15"
        )

        assert list(held.index) == ["T09", "T08", "T07"]


class TestGuards:
    def test_universe_without_row_before_signal_raises(self, scores_and_prices) -> None:
        """HD-3: 유니버스 행이 없으면 필터 없이 고르지 않는다."""
        scores, close = scores_and_prices
        late = pd.DataFrame(True, index=[pd.Timestamp("2030-01-01")], columns=scores.columns)

        with pytest.raises(ValueError, match="HD-3"):
            current_holdings(scores, close, config=BacktestConfig(n_stocks=3), universe=late)

    def test_empty_universe_raises(self, scores_and_prices) -> None:
        scores, close = scores_and_prices

        with pytest.raises(ValueError, match="HD-3"):
            current_holdings(
                scores, close, config=BacktestConfig(n_stocks=3), universe=pd.DataFrame()
            )

    def test_price_is_unadjusted_close_when_given(self, scores_and_prices) -> None:
        """HD-4: 주문 수량에 쓰는 price 는 수정 전 종가다."""
        scores, close = scores_and_prices
        unadj = close * 3.0

        held = current_holdings(scores, close, config=BacktestConfig(n_stocks=3), close_unadj=unadj)

        assert (held["price"] == 300.0).all()

    @pytest.mark.parametrize(
        ("weights", "match"),
        [
            (pd.Series({"A": np.nan, "B": 1.0}), "유한하지 않은"),
            (pd.Series({"A": 0.5, "B": 0.4}), "합이 1 이 아니다"),
        ],
    )
    def test_target_weights_must_be_finite_and_sum_to_one(self, weights, match) -> None:
        """HD-6: NaN·합 ≠ 1 비중이 CSV 로 나가지 않는다."""
        with pytest.raises(ValueError, match=match):
            validate_target_weights(weights)


class TestExposureAt:
    def test_engine_convention(self) -> None:
        """엔진처럼 판정일 이하 마지막 유효값, 없으면 1.0(전액 투자)."""
        idx = pd.bdate_range("2024-01-01", periods=5)
        exposure = pd.Series([np.nan, 1.0, 0.0, np.nan, 0.5], index=idx)

        assert exposure_at(None, idx[2]) == 1.0
        assert exposure_at(exposure, idx[0]) == 1.0
        assert exposure_at(exposure, idx[3]) == 0.0
        assert exposure_at(exposure, idx[4]) == 0.5


@pytest.fixture(scope="module")
def synth_pipeline(synth_ctx) -> FactorPipeline:
    import opt_portfolio.factor.library  # noqa: F401

    return FactorPipeline(synth_ctx)


class TestEngineParity:
    """A 1-7: holdings 가 엔진의 한 리밸런싱과 같은 종목·비중을 내는가.

    옛 holdings 는 밴드·섹터 상한·MVO/BL 파라미터를 빼고, 관측 수를 pad·how="all" 로
    셌고, CLI 는 BL/value 시총으로 마지막 행(과거 as_of 에는 미래)을 넘겼다.
    """

    @pytest.mark.parametrize("weighting", ["inverse_vol", "value"])
    @pytest.mark.parametrize("hold_multiple", [1.0, 1.5, 1.6])
    def test_matches_last_engine_rebalance(
        self, synth_pipeline: FactorPipeline, weighting: str, hold_multiple: float
    ) -> None:
        strategy = StrategyConfig(
            factors=("PER_TTM", "GP_A", "MOM_12_1"),
            universe=UniverseConfig(
                index_membership=None, min_adv_usd=0.0, exclude_distressed=False
            ),
            backtest=BacktestConfig(
                n_stocks=5,
                rebalance="ME",
                weighting=weighting,
                max_weight=0.4,
                hold_multiple=hold_multiple,
            ),
            benchmark=BENCH,
        )
        engine = synth_pipeline.run(strategy, start="2019-06-01").holdings
        last_date = engine.index[-1]
        previous = engine.iloc[-2]

        held = current_holdings(
            synth_pipeline.scores(strategy),
            synth_pipeline.close,
            config=strategy.backtest,
            universe=synth_pipeline.universe(strategy.universe),
            market_caps=synth_pipeline.ctx.daily.get("mcap"),
            sectors=synth_pipeline.ctx.meta.get("sector"),
            held=list(previous.index[previous != 0]),
            as_of=last_date,
        )

        expected = engine.loc[last_date]
        expected = expected[expected != 0].sort_index()
        pd.testing.assert_series_equal(
            held["weight"].sort_index(), expected, check_names=False, rtol=1e-10
        )
        # 과거 as_of 다 — 마지막 시총 행을 쓰면 value 비중이 달라진다 (A 1-7(e))
        assert last_date < synth_pipeline.close.index[-1]

    def test_pool_size_follows_band_rank(self) -> None:
        """EN-9: 풀을 `int()` 로 내림하면 n=3, ×1.5 에서 풀 4·밴드 5 라 5위 보유가 팔렸다."""
        days = pd.bdate_range("2024-01-01", periods=5)
        names = ["A", "B", "C", "D", "E", "F"]
        scores = pd.DataFrame([[6.0, 5.0, 4.0, 3.0, 2.0, 1.0]], index=days[-1:], columns=names)
        close = pd.DataFrame(10.0, index=days, columns=names)
        config = BacktestConfig(n_stocks=3, weighting="equal", max_weight=0.5, hold_multiple=1.5)

        held = current_holdings(scores, close, config=config, held=["E"])

        assert sorted(held.index) == ["A", "B", "E"]

    def test_gap_returns_match_engine(self) -> None:
        """A 1-13: 공백 뒤 재개일 수익률을 엔진(`close_to_close_returns`)과 같이 잰다.

        옛 holdings 는 `pct_change(fill_method=None)` 라 재개일을 NaN 으로 버려, 공분산
        스킴의 비중이 같은 날 엔진 리밸런싱과 달랐다.
        """
        days = pd.bdate_range("2024-01-01", periods=150)
        rng = np.random.default_rng(3)
        close = pd.DataFrame(
            100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.02, (150, 3)), axis=0)),
            index=days,
            columns=["A", "B", "C"],
        )
        close.iloc[140, 1] = np.nan  # B 하루 거래정지 → 141일이 재개일
        scores = pd.DataFrame([[3.0, 2.0, 1.0]], index=days[-1:], columns=close.columns)
        config = BacktestConfig(n_stocks=3, weighting="inverse_vol", max_weight=0.5)

        held = current_holdings(scores, close, config=config)

        selected = scores.iloc[-1]
        expected = _weights_for(selected, close_to_close_returns(close), None, days[-1], config)
        pd.testing.assert_series_equal(
            held["weight"].sort_index(), expected.sort_index(), check_names=False, rtol=1e-12
        )

    def test_degenerate_covariance_falls_back_to_equal(self) -> None:
        """A 1-10: 무변동 종목이 있으면 holdings 도 엔진처럼 동일가중으로 폴백한다."""
        days = pd.bdate_range("2024-01-01", periods=100)
        rng = np.random.default_rng(4)
        close = pd.DataFrame(
            100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.02, (100, 3)), axis=0)),
            index=days,
            columns=["A", "B", "C"],
        )
        close["C"] = 50.0  # 가격이 한 번도 안 움직인 종목 — 공분산이 정의되지 않는다
        scores = pd.DataFrame([[3.0, 2.0, 1.0]], index=days[-1:], columns=close.columns)
        config = BacktestConfig(n_stocks=3, weighting="risk_parity", max_weight=0.5)

        held = current_holdings(scores, close, config=config)

        assert held["weight"].to_numpy() == pytest.approx([1 / 3] * 3)


class TestPriceFieldSelection:
    """
    일별 패널은 필요한 필드만 싣는다.

    prices 테이블에는 10개 필드가 있지만 팩터·엔진이 실제로 쓰는 것은
    close·closeunadj·volume·mcap 넷뿐이다 (EV 팩터도 벤더 ev 대신
    mcap+debt-cashneq 로 직접 계산한다). 6,895종목 × 7,190일 패널 하나가
    약 400MB 이므로 안 쓰는 5개를 싣는 것만으로 2GB 가 낭비된다 —
    이 낭비가 OOM 을 세 번 냈다 (2026-08-14~15).
    """

    def _store(self, tmp_path):
        import numpy as np
        import pandas as pd

        from opt_portfolio.factor.data.store import PITStore

        store = PITStore(str(tmp_path / "t.duckdb"))
        idx = pd.date_range("2024-01-01", periods=30, freq="B")
        frame = pd.DataFrame(
            {
                "ticker": np.repeat(["A", "B"], len(idx)),
                "date": list(idx) * 2,
                "close": 100.0,
                "closeunadj": 100.0,
                "volume": 1e6,
                "mcap": 1e9,
                "open": 99.0,
                "high": 101.0,
                "low": 98.0,
            }
        )
        store.upsert_prices(frame)
        return store

    def test_loads_only_requested_fields(self, tmp_path) -> None:
        store = self._store(tmp_path)

        ctx = store.build_context(price_fields=("close", "volume"))

        assert set(ctx.daily) == {"close", "volume"}
        store.close()

    def test_default_loads_everything_present(self, tmp_path) -> None:
        """기본값은 기존 동작 그대로 — 명시하지 않으면 아무것도 안 바뀐다."""
        store = self._store(tmp_path)

        ctx = store.build_context()

        assert {"close", "closeunadj", "volume", "mcap", "open"} <= set(ctx.daily)
        store.close()

    def test_unknown_field_is_ignored_not_fabricated(self, tmp_path) -> None:
        store = self._store(tmp_path)

        ctx = store.build_context(price_fields=("close", "없는필드"))

        assert set(ctx.daily) == {"close"}
        store.close()
