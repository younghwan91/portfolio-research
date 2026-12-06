"""
타이밍 오버레이 경계 — `factor/backtest/timing.py`.

`test_backtest_optimize.py` 가 200일 규칙의 대표 동작을, `test_vol_target.py` 가 변동성
타게팅을 본다. 여기서는 짧은 이평(2·3일)으로 손계산이 되는 상태기계 경로, 이평선과
같은 값(경계), 워밍업, 빈 입력, 결합 규칙을 고정한다.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import pytest

from opt_portfolio.factor.backtest.timing import (
    combine_exposures,
    macro_exposure,
    momentum_exposure,
    volatility_target_exposure,
)


def _series(values: list[float]) -> pd.Series:
    return pd.Series(values, index=pd.date_range("2024-01-01", periods=len(values), freq="B"))


class TestMomentumExposure:
    def test_pure_rule_with_equality_boundary(self) -> None:
        # 3일 이평: [nan, nan, 2, 3, 4, 10/3, 7/3, 1]
        # 마지막 날 종가 1 == 이평 1 → '상회' 가 아니므로 0
        close = _series([1, 2, 3, 4, 5, 1, 1, 1])
        out = momentum_exposure(close, ma_days=3)
        assert out.tolist() == [1.0, 1.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0]

    def test_warmup_is_invested(self) -> None:
        close = _series([5.0, 4.0, 3.0, 2.0])  # 하락 중이지만 이평이 아직 없다
        assert momentum_exposure(close, ma_days=10).tolist() == [1.0] * 4
        assert momentum_exposure(close, ma_days=10, reentry_days=3).tolist() == [1.0] * 4

    def test_reentry_hysteresis_delays_return(self) -> None:
        # 2일 이평: [nan, 10, 9.5, 10, 11.5, 12.5] / 상회: [-, F, F, T, T, T]
        close = _series([10.0, 10.0, 9.0, 11.0, 12.0, 13.0])
        immediate = momentum_exposure(close, ma_days=2, reentry_days=0)
        delayed = momentum_exposure(close, ma_days=2, reentry_days=2)
        assert immediate.tolist() == [1.0, 0.0, 0.0, 1.0, 1.0, 1.0]
        assert delayed.tolist() == [1.0, 0.0, 0.0, 0.0, 1.0, 1.0]

    def test_streak_resets_on_a_miss(self) -> None:
        # 2일 이평 상회: idx3 T, idx4 F, idx5 T, idx6 T → 재진입은 idx6
        close = _series([10.0, 9.0, 8.0, 9.0, 8.0, 9.0, 10.0])
        out = momentum_exposure(close, ma_days=2, reentry_days=2)
        assert out.tolist() == [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0]

    def test_output_is_binary_and_aligned(self) -> None:
        rng = np.random.default_rng(2)
        close = _series(list(100 * np.exp(np.cumsum(rng.normal(0, 0.02, 300)))))
        for reentry in (0, 5):
            out = momentum_exposure(close, ma_days=50, reentry_days=reentry)
            assert out.index.equals(close.index)
            assert set(out.unique()) <= {0.0, 1.0}

    @pytest.mark.parametrize("reentry", [0, 3])
    def test_empty_input_gives_empty_output(self, reentry: int) -> None:
        out = momentum_exposure(pd.Series([], dtype=float), ma_days=3, reentry_days=reentry)
        assert out.empty

    def test_non_series_input_rejected(self) -> None:
        with pytest.raises(AttributeError):
            momentum_exposure([1.0, 2.0, 3.0], ma_days=2)  # type: ignore[arg-type]

    @pytest.mark.parametrize("reentry", [0, 2])
    def test_interior_nan_carries_previous_state(
        self, reentry: int, caplog: pytest.LogCaptureFixture
    ) -> None:
        """리뷰 TM-2: 중간 NaN 하나가 ma_days 행 동안 노출을 1.0 으로 강제하면 안 된다."""
        values = list(np.linspace(100.0, 50.0, 30))  # 꾸준한 하락 — 워밍업 뒤 0
        clean = momentum_exposure(_series(values), ma_days=5, reentry_days=reentry)
        values[15] = float("nan")
        with caplog.at_level(logging.WARNING, logger="opt_portfolio.factor.backtest.timing"):
            gapped = momentum_exposure(_series(values), ma_days=5, reentry_days=reentry)

        assert (clean.iloc[4:] == 0.0).all()
        # 옛 구현은 idx 15~19 가 1.0 (rolling 창 NaN → 워밍업 취급)
        assert (gapped.iloc[4:] == 0.0).all()
        assert "결측 1일" in caplog.text

    def test_leading_and_trailing_nan(self) -> None:
        close = _series([np.nan, np.nan, 1.0, 2.0, 3.0, 1.0, np.nan])
        out = momentum_exposure(close, ma_days=2)
        # 관측 1,2,3,1 → 2일 이평 [nan, 1.5, 2.5, 2] → [1, 1, 1, 0]
        # 앞 NaN 은 워밍업 1.0, 끝 NaN 은 직전 판정 0.0
        assert out.tolist() == [1.0, 1.0, 1.0, 1.0, 1.0, 0.0, 0.0]


class TestMacroExposure:
    def test_no_signals_rejected(self) -> None:
        with pytest.raises(ValueError, match="신호"):
            macro_exposure({})

    def test_reduction_compounds_per_active_signal(self) -> None:
        idx = pd.date_range("2024-01-31", periods=3, freq="ME")
        signals = {
            "curve": pd.Series([True, False, True], index=idx),
            "jobs": pd.Series([True, False, False], index=idx),
        }
        out = macro_exposure(signals, reduction=0.5)
        assert out.tolist() == pytest.approx([0.25, 1.0, 0.5])

    def test_zero_reduction_is_full_exit(self) -> None:
        idx = pd.date_range("2024-01-31", periods=2, freq="ME")
        out = macro_exposure({"x": pd.Series([True, False], index=idx)}, reduction=0.0)
        assert out.tolist() == pytest.approx([0.0, 1.0])

    def test_misaligned_signals_treat_gaps_as_risk(self, caplog: pytest.LogCaptureFixture) -> None:
        """리뷰 TM-4: 모르는 날을 '위험 없음'으로 채우면 낙관 쪽이다 — 위험으로 본다."""
        d = pd.date_range("2024-01-31", periods=3, freq="ME")
        signals = {
            "a": pd.Series([True, True], index=d[:2]),
            "b": pd.Series([True, False], index=d[1:]),
        }
        with caplog.at_level(logging.WARNING, logger="opt_portfolio.factor.backtest.timing"):
            out = macro_exposure(signals, reduction=0.5)
        assert list(out.index) == list(d)
        # 1월: a=T, b=결측(위험) → 0.25 / 2월: T, T → 0.25 / 3월: a=결측(위험), b=F → 0.5
        assert [float(v) for v in out] == pytest.approx([0.25, 0.25, 0.5])
        assert "2칸" in caplog.text

    @pytest.mark.parametrize("reduction", [-0.1, 1.5])
    def test_reduction_outside_unit_interval_rejected(self, reduction: float) -> None:
        idx = pd.date_range("2024-01-31", periods=2, freq="ME")
        with pytest.raises(ValueError, match="reduction"):
            macro_exposure({"x": pd.Series([True, False], index=idx)}, reduction=reduction)


class TestCombineExposures:
    """D-3: `combine_exposures` 가 유일한 결합 규칙 — 곱, 결측 1.0, 클립 없음, 음수 거부."""

    def test_single_exposure_passes_through_unclipped(self) -> None:
        # 옛 구현은 [0, 1] 로 클립해 vol_max_exposure > 1 의 레버리지를 조용히 잘랐다
        out = combine_exposures(_series([1.5, 0.0, 0.4]))
        assert out.tolist() == pytest.approx([1.5, 0.0, 0.4])

    def test_negative_exposure_rejected(self) -> None:
        with pytest.raises(ValueError, match="0 이상"):
            combine_exposures(_series([1.0, -0.2, 0.4]))

    def test_product_of_overlays(self) -> None:
        a = _series([1.0, 0.5, 0.0])
        b = _series([0.5, 0.5, 1.0])
        assert combine_exposures(a, b).tolist() == pytest.approx([0.5, 0.25, 0.0])

    def test_missing_dates_default_to_full_exposure(self) -> None:
        full = _series([0.5, 0.5, 0.5])
        partial = full.iloc[:1] * 0 + 0.2  # 첫날만 있음
        out = combine_exposures(full, partial)
        assert out.tolist() == pytest.approx([0.1, 0.5, 0.5])

    def test_matches_operational_pipeline_formula(self) -> None:
        """운용 경로(`pipeline.FactorPipeline.exposure`)의 현재 식과 같다 — 옮겨도 숫자 불변."""
        rng = np.random.default_rng(3)
        bench = _series(list(100 * np.exp(np.cumsum(rng.normal(0, 0.003, 300)))))
        timing = momentum_exposure(bench, ma_days=50, reentry_days=3)
        vol = volatility_target_exposure(
            bench.pct_change(), target_vol=0.1, window=20, max_exposure=1.5
        )
        pipeline_formula = timing * vol.reindex(timing.index).fillna(1.0)
        pd.testing.assert_series_equal(
            combine_exposures(timing, vol), pipeline_formula, check_names=False, check_freq=False
        )
        assert vol.max() > 1.0  # 레버리지 구간이 실제로 있어 클립 차이를 잡는다

    def test_no_exposures_rejected(self) -> None:
        with pytest.raises(ValueError, match="익스포저"):
            combine_exposures()


class TestVolatilityTargetEdges:
    def test_warmup_respects_bounds(self) -> None:
        """리뷰 TM-3: 워밍업 중립값도 [min, max] 안이다 (옛 구현은 클립 뒤 1.0 을 채웠다)."""
        rng = np.random.default_rng(9)
        returns = _series(list(rng.normal(0, 0.05, 20)))
        capped = volatility_target_exposure(returns, window=10, max_exposure=0.6)
        floored = volatility_target_exposure(returns, window=10, min_exposure=1.2, max_exposure=2.0)
        assert capped.iloc[:9].tolist() == [0.6] * 9
        assert floored.iloc[:9].tolist() == [1.2] * 9

    @pytest.mark.parametrize(
        ("kwargs", "match"),
        [
            ({"target_vol": 0.0}, "target_vol"),
            ({"target_vol": -0.1}, "target_vol"),
            ({"window": 1}, "window"),
            ({"min_exposure": -0.1}, "min_exposure"),
            ({"min_exposure": 0.8, "max_exposure": 0.5}, "min_exposure"),
        ],
    )
    def test_invalid_arguments_rejected(self, kwargs: dict[str, float], match: str) -> None:
        with pytest.raises(ValueError, match=match):
            volatility_target_exposure(_series([0.01, -0.01] * 10), **kwargs)

    def test_zero_volatility_is_neutral_not_max(self) -> None:
        # 실현변동성 0 → 비율이 발산하므로 NaN 처리 후 중립 1.0 (상한 2.0 이 아니다)
        out = volatility_target_exposure(_series([0.0] * 30), window=5, max_exposure=2.0)
        assert out.tolist() == [1.0] * 30

    def test_warmup_is_neutral(self) -> None:
        rng = np.random.default_rng(9)
        returns = _series(list(rng.normal(0, 0.05, 20)))
        out = volatility_target_exposure(returns, target_vol=0.15, window=10)
        assert out.iloc[:9].tolist() == [1.0] * 9
        assert ((out >= 0.0) & (out <= 1.0)).all()

    def test_empty_input(self) -> None:
        assert volatility_target_exposure(pd.Series([], dtype=float)).empty
