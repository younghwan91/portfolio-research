"""
과최적화 정산(DSR·PBO) 경계 조건 — `factor/research/overfitting.py`.

`test_quant_math.py::TestOverfitting` 가 통계적 성질(노이즈 PBO ≈ 0.5 등)을 보므로
여기서는 손으로 계산 가능한 결정론적 입력과 가드 분기만 고정한다.
"""

from __future__ import annotations

import dataclasses
from itertools import pairwise

import numpy as np
import pandas as pd
import pytest
from scipy import stats

from opt_portfolio.factor.research.overfitting import (
    PBOResult,
    deflated_sharpe_ratio,
    expected_max_sharpe,
    probability_of_backtest_overfitting,
)

_EULER_GAMMA = 0.5772156649015329


def _two_point(high: float, low: float, n_pairs: int = 50) -> pd.Series:
    """두 값이 번갈아 나오는 시계열 — 왜도 0, (Pearson) 첨도 1 로 손계산이 된다."""
    return pd.Series([high, low] * n_pairs)


class TestExpectedMaxSharpe:
    @pytest.mark.parametrize("n_trials", [1, 0, -5])
    def test_single_or_no_trial_is_zero(self, n_trials: int) -> None:
        assert expected_max_sharpe(n_trials, 1.0) == 0.0

    @pytest.mark.parametrize("sr_var", [0.0, -1.0])
    def test_non_positive_variance_is_zero(self, sr_var: float) -> None:
        assert expected_max_sharpe(100, sr_var) == 0.0

    def test_two_trials_matches_formula(self) -> None:
        # n=2: Φ⁻¹(1 − 1/2) = 0 이라 두 번째 항만 남는다
        expected = _EULER_GAMMA * stats.norm.ppf(1.0 - 1.0 / (2.0 * np.e))
        assert expected_max_sharpe(2, 1.0) == pytest.approx(expected, rel=1e-12)

    def test_increases_with_trials(self) -> None:
        values = [expected_max_sharpe(n, 0.01) for n in (2, 10, 100, 1_000, 10_000)]
        assert all(a < b for a, b in pairwise(values))
        assert values[0] > 0.0

    def test_scales_with_sqrt_variance(self) -> None:
        assert expected_max_sharpe(50, 0.04) == pytest.approx(
            2.0 * expected_max_sharpe(50, 0.01), rel=1e-12
        )


class TestDeflatedSharpeRatio:
    def test_fewer_than_ten_observations_is_nan(self) -> None:
        assert np.isnan(deflated_sharpe_ratio(pd.Series([0.01, -0.02] * 4 + [0.01]), 1))

    def test_nans_are_dropped_before_length_check(self) -> None:
        # 관측 9개 + NaN 5개 → 유효 관측 9개 → NaN
        r = pd.Series([0.01, -0.02] * 4 + [0.01] + [np.nan] * 5)
        assert np.isnan(deflated_sharpe_ratio(r, 1))

    def test_zero_volatility_is_nan(self) -> None:
        assert np.isnan(deflated_sharpe_ratio(pd.Series([0.0] * 50), 10))

    def test_exact_value_for_symmetric_two_point_series(self) -> None:
        # 평균 0.005, 편차 ±0.015 → SR = √99/30, 왜도 0, 첨도 1 → 분모 1
        # z = SR·√(T−1) = 99/30 = 3.3 (n_trials=1 → SR₀ = 0)
        dsr = deflated_sharpe_ratio(_two_point(0.02, -0.01), n_trials=1)
        assert dsr == pytest.approx(stats.norm.cdf(3.3), abs=1e-9)

    def test_negative_mean_mirrors_positive(self) -> None:
        dsr = deflated_sharpe_ratio(_two_point(-0.02, 0.01), n_trials=1)
        assert dsr == pytest.approx(stats.norm.cdf(-3.3), abs=1e-9)
        assert dsr < 0.5

    def test_zero_trials_behaves_like_one(self) -> None:
        r = _two_point(0.02, -0.01)
        assert deflated_sharpe_ratio(r, 0) == deflated_sharpe_ratio(r, 1)

    def test_sr_var_irrelevant_for_single_trial(self) -> None:
        r = _two_point(0.02, -0.01)
        assert deflated_sharpe_ratio(r, 1, sr_var_across_trials=0.5) == pytest.approx(
            deflated_sharpe_ratio(r, 1)
        )

    def test_strictly_decreasing_in_trials(self) -> None:
        r = _two_point(0.02, -0.01)
        values = [deflated_sharpe_ratio(r, n) for n in (1, 10, 1_000)]
        assert values[0] > values[1] > values[2]

    def test_larger_trial_variance_deflates_more(self) -> None:
        r = _two_point(0.02, -0.01)
        low = deflated_sharpe_ratio(r, 10, sr_var_across_trials=0.001)
        high = deflated_sharpe_ratio(r, 10, sr_var_across_trials=0.01)
        assert high < low

    def test_result_is_a_probability(self) -> None:
        rng = np.random.default_rng(3)
        for _ in range(5):
            r = pd.Series(rng.normal(0.0, 0.01, 300))
            dsr = deflated_sharpe_ratio(r, 25)
            assert 0.0 <= dsr <= 1.0

    def test_non_series_input_rejected(self) -> None:
        with pytest.raises(AttributeError):
            deflated_sharpe_ratio([0.01, -0.02] * 10, 1)  # type: ignore[arg-type]


class TestPBOGuards:
    def test_empty_frame_rejected(self) -> None:
        with pytest.raises(ValueError, match="필요"):
            probability_of_backtest_overfitting(pd.DataFrame())

    def test_too_few_observations_rejected(self) -> None:
        m = pd.DataFrame(np.random.default_rng(0).normal(size=(19, 3)))
        with pytest.raises(ValueError, match="20"):
            probability_of_backtest_overfitting(m, n_blocks=10)

    def test_exact_minimum_observations_accepted(self) -> None:
        m = pd.DataFrame(np.random.default_rng(0).normal(size=(20, 3)))
        result = probability_of_backtest_overfitting(m, n_blocks=10)
        assert result.n_splits == 252  # C(10,5)

    def test_all_nan_rows_do_not_count_as_observations(self) -> None:
        data = np.random.default_rng(0).normal(size=(25, 3))
        data[:10] = np.nan  # 전 행 NaN 은 dropna(how="all") 로 제거 → 15 < 20
        with pytest.raises(ValueError, match="필요"):
            probability_of_backtest_overfitting(pd.DataFrame(data), n_blocks=10)

    def test_non_frame_input_rejected(self) -> None:
        with pytest.raises(AttributeError):
            probability_of_backtest_overfitting(np.ones((40, 3)))  # type: ignore[arg-type]


class TestPBOOutputs:
    def test_shapes_and_bounds(self) -> None:
        m = pd.DataFrame(np.random.default_rng(5).normal(0, 0.01, (60, 5)))
        result = probability_of_backtest_overfitting(m, n_blocks=6)
        assert result.n_splits == 20  # C(6,3)
        assert len(result.logits) == result.n_splits
        assert len(result.oos_sharpe_of_is_best) == result.n_splits
        assert 0.0 <= result.pbo <= 1.0
        assert np.isfinite(result.logits).all()

    def test_max_splits_caps_sampled_combinations(self) -> None:
        m = pd.DataFrame(np.random.default_rng(5).normal(0, 0.01, (64, 4)))
        result = probability_of_backtest_overfitting(m, n_blocks=8, max_splits=10)
        assert result.n_splits == 10  # C(8,4)=70 중 10개 표집

    def test_same_seed_is_deterministic(self) -> None:
        m = pd.DataFrame(np.random.default_rng(5).normal(0, 0.01, (64, 4)))
        a = probability_of_backtest_overfitting(m, n_blocks=8, max_splits=10, seed=42)
        b = probability_of_backtest_overfitting(m, n_blocks=8, max_splits=10, seed=42)
        np.testing.assert_array_equal(a.logits, b.logits)
        assert a.pbo == b.pbo

    def test_persistent_winner_has_zero_pbo(self) -> None:
        # 열 0 은 모든 블록에서 평균 +0.01, 나머지는 모든 블록에서 평균 0 —
        # IS 최고가 항상 열 0 이고 OOS 에서도 단독 1등 → ω = 5/6 → λ > 0
        cols = {0: [0.02, 0.0] * 20}
        for k in range(1, 5):
            cols[k] = [0.01 * k, -0.01 * k] * 20
        result = probability_of_backtest_overfitting(pd.DataFrame(cols), n_blocks=4)
        assert result.pbo == 0.0
        assert not result.is_overfit
        assert result.logits == pytest.approx(np.full(result.n_splits, np.log(5.0)))
        assert (result.oos_sharpe_of_is_best > 0).all()

    def test_regime_flip_has_full_pbo(self) -> None:
        # 전반부 A 가 이기고 후반부 B 가 이긴다 — IS 승자가 매번 OOS 꼴찌
        a = [0.02, 0.0] * 5 + [-0.02, 0.0] * 5
        b = [-x for x in a]
        result = probability_of_backtest_overfitting(pd.DataFrame({"A": a, "B": b}), n_blocks=2)
        assert result.n_splits == 2
        assert result.pbo == 1.0
        assert result.is_overfit
        assert (result.oos_sharpe_of_is_best < 0).all()


class TestPBOResult:
    @pytest.mark.parametrize(("pbo", "overfit"), [(0.51, True), (0.5, False), (0.0, False)])
    def test_is_overfit_threshold_is_strict(self, pbo: float, overfit: bool) -> None:
        r = PBOResult(
            pbo=pbo,
            logits=np.array([]),
            n_splits=0,
            oos_sharpe_of_is_best=np.array([]),
        )
        assert r.is_overfit is overfit

    def test_frozen(self) -> None:
        r = PBOResult(
            pbo=0.1,
            logits=np.array([]),
            n_splits=0,
            oos_sharpe_of_is_best=np.array([]),
        )
        with pytest.raises(dataclasses.FrozenInstanceError):
            r.pbo = 0.9  # type: ignore[misc]
