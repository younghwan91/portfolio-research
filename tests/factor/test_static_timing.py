"""
타이밍 오버레이 경계 — `factor/backtest/timing.py`.

`test_backtest_optimize.py` 가 200일 규칙의 대표 동작을, `test_vol_target.py` 가 변동성
타게팅을 본다. 여기서는 짧은 이평(2·3일)으로 손계산이 되는 상태기계 경로, 이평선과
같은 값(경계), 워밍업, 빈 입력, 결합 규칙을 고정한다.
"""

from __future__ import annotations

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

    def test_misaligned_signals_treat_gaps_as_inactive(self) -> None:
        d = pd.date_range("2024-01-31", periods=3, freq="ME")
        signals = {
            "a": pd.Series([True, True], index=d[:2]),
            "b": pd.Series([True, False], index=d[1:]),
        }
        out = macro_exposure(signals, reduction=0.5)
        assert list(out.index) == list(d)
        assert [float(v) for v in out] == pytest.approx([0.5, 0.25, 1.0])


class TestCombineExposures:
    def test_single_exposure_is_clipped(self) -> None:
        out = combine_exposures(_series([1.5, -0.2, 0.4]))
        assert out.tolist() == pytest.approx([1.0, 0.0, 0.4])

    def test_product_of_overlays(self) -> None:
        a = _series([1.0, 0.5, 0.0])
        b = _series([0.5, 0.5, 1.0])
        assert combine_exposures(a, b).tolist() == pytest.approx([0.5, 0.25, 0.0])

    def test_missing_dates_default_to_full_exposure(self) -> None:
        full = _series([0.5, 0.5, 0.5])
        partial = full.iloc[:1] * 0 + 0.2  # 첫날만 있음
        out = combine_exposures(full, partial)
        assert out.tolist() == pytest.approx([0.1, 0.5, 0.5])

    def test_no_exposures_rejected(self) -> None:
        with pytest.raises(IndexError):
            combine_exposures()


class TestVolatilityTargetEdges:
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
