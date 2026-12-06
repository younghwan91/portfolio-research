"""
비중 스킴 경계 — `factor/portfolio/weights.py`.

`test_quant_math.py::TestWeights`·`test_sector_cap.py` 가 최적화 성질(RC 균등, 섹터 상한)을
본다. 여기서는 합계 1·상한·빈 입력·단일 자산·NaN·0 변동성 같은 경계를 고정한다.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from opt_portfolio.factor.portfolio.weights import (
    SCHEMES,
    _scores_to_mu,
    cap_and_normalize,
    cap_sector_weights,
    compute_weights,
    equal_weight,
    inverse_vol,
    value_weight,
)


class TestCapAndNormalize:
    def test_sums_to_one_and_respects_cap(self) -> None:
        # 비중 10 : 5 : 1×18 (합 33) → 앞의 둘이 상한 0.1 에 걸리고 초과분 0.2545 가
        # 나머지 18개에 비례(=균등) 배분돼 각 0.8/18 이 된다
        index = [f"T{i}" for i in range(20)]
        w = pd.Series([10.0, 5.0] + [1.0] * 18, index=index)
        out = cap_and_normalize(w, max_weight=0.1)
        assert out.sum() == pytest.approx(1.0)
        assert out.max() <= 0.1 + 1e-9
        assert out[["T0", "T1"]].tolist() == pytest.approx([0.1, 0.1])
        assert out.iloc[2:].tolist() == pytest.approx([0.8 / 18] * 18)
        assert list(out.index) == index

    def test_infeasible_cap_falls_back_to_equal(self) -> None:
        # 3 × 0.2 < 1 — 상한을 지킬 수 없어 균등(1/3)으로 폴백, 상한을 넘는다
        out = cap_and_normalize(pd.Series([0.9, 0.05, 0.05], index=list("abc")), 0.2)
        assert out.tolist() == pytest.approx([1 / 3] * 3)

    def test_exactly_feasible_cap_gives_equal(self) -> None:
        out = cap_and_normalize(pd.Series([0.7, 0.1, 0.1, 0.1], index=list("abcd")), 0.25)
        assert out.tolist() == pytest.approx([0.25] * 4, abs=1e-9)

    def test_negative_weights_are_clipped(self) -> None:
        out = cap_and_normalize(pd.Series([-1.0, 1.0, 1.0], index=list("abc")), 0.6)
        assert out.tolist() == pytest.approx([0.0, 0.5, 0.5])

    @pytest.mark.parametrize("values", [[0.0, 0.0, 0.0, 0.0], [-1.0, -2.0, -3.0, -4.0]])
    def test_no_positive_mass_falls_back_to_equal(self, values: list[float]) -> None:
        out = cap_and_normalize(pd.Series(values, index=list("abcd")), 0.5)
        assert out.tolist() == pytest.approx([0.25] * 4)

    @pytest.mark.parametrize("cap", [1.0, 0.05])
    def test_single_asset_gets_everything(self, cap: float) -> None:
        out = cap_and_normalize(pd.Series([3.0], index=["a"]), cap)
        assert out.tolist() == pytest.approx([1.0])

    def test_input_is_not_mutated(self) -> None:
        w = pd.Series([0.9, 0.05, 0.05], index=list("abc"))
        before = w.copy()
        cap_and_normalize(w, 0.4)
        pd.testing.assert_series_equal(w, before)

    def test_empty_input_raises(self) -> None:
        with pytest.raises((ZeroDivisionError, ValueError)):
            cap_and_normalize(pd.Series([], dtype=float), 0.1)

    @pytest.mark.xfail(
        strict=False,
        reason=(
            "factor/portfolio/weights.py:56 — clip() keeps NaN and every later step skips it, "
            "so a NaN weight survives normalization instead of being zeroed or rejected"
        ),
    )
    def test_nan_weight_does_not_survive(self) -> None:
        out = cap_and_normalize(pd.Series([np.nan, 1.0, 1.0], index=list("abc")), 0.6)
        assert not out.isna().any()


class TestEqualAndValueWeight:
    def test_equal_weight(self) -> None:
        out = equal_weight(pd.Index(list("abcd")))
        assert out.tolist() == pytest.approx([0.25] * 4)

    def test_equal_weight_empty_raises(self) -> None:
        with pytest.raises((ZeroDivisionError, ValueError)):
            equal_weight(pd.Index([]))

    def test_value_without_caps_is_equal(self) -> None:
        out = value_weight(pd.Index(list("ab")), None)
        assert out.tolist() == pytest.approx([0.5, 0.5])

    def test_value_proportional_to_caps(self) -> None:
        out = value_weight(pd.Index(list("ab")), pd.Series({"a": 1.0, "b": 3.0}))
        assert out.tolist() == pytest.approx([0.25, 0.75])

    def test_missing_cap_filled_with_median(self) -> None:
        # c 의 시총 결측 → 관측된 1·3 의 중앙값 2 로 채운다 (탈락시키지 않는다)
        out = value_weight(pd.Index(list("abc")), pd.Series({"a": 1.0, "b": 3.0}))
        assert out.tolist() == pytest.approx([1 / 6, 3 / 6, 2 / 6])

    def test_non_positive_cap_treated_as_missing(self) -> None:
        caps = pd.Series({"a": 0.0, "b": 2.0, "c": 4.0})
        out = value_weight(pd.Index(list("abc")), caps)
        assert out.tolist() == pytest.approx([3 / 9, 2 / 9, 4 / 9])

    def test_all_non_positive_caps_fall_back_to_equal(self) -> None:
        caps = pd.Series({"a": 0.0, "b": -5.0})
        assert value_weight(pd.Index(list("ab")), caps).tolist() == pytest.approx([0.5, 0.5])

    def test_string_caps_are_coerced(self) -> None:
        caps = pd.Series({"a": "1", "b": "3"})
        out = value_weight(pd.Index(list("ab")), caps)
        assert out.tolist() == pytest.approx([0.25, 0.75])

    def test_extra_cap_names_are_ignored(self) -> None:
        caps = pd.Series({"a": 1.0, "b": 1.0, "zzz": 1e12})
        out = value_weight(pd.Index(list("ab")), caps)
        assert out.tolist() == pytest.approx([0.5, 0.5])


class TestInverseVol:
    @staticmethod
    def _rets(**scales: float) -> pd.DataFrame:
        base = np.array([0.01, -0.01] * 10)
        return pd.DataFrame({k: base * s for k, s in scales.items()})

    def test_weights_inverse_to_volatility(self) -> None:
        out = inverse_vol(self._rets(a=1.0, b=2.0))
        assert out["a"] == pytest.approx(2 / 3)
        assert out["b"] == pytest.approx(1 / 3)

    def test_zero_vol_asset_gets_mean_inverse(self) -> None:
        # c 의 1/σ 는 정의되지 않아 a·b 의 평균(0.75/σ)으로 채운다 → 1 : 0.5 : 0.75
        out = inverse_vol(self._rets(a=1.0, b=2.0, c=0.0))
        assert out.tolist() == pytest.approx([1 / 2.25, 0.5 / 2.25, 0.75 / 2.25])

    @pytest.mark.xfail(
        strict=False,
        reason=(
            "factor/portfolio/weights.py:109 — when every asset has zero volatility the "
            "fill value is NaN too and the scheme returns all-NaN weights"
        ),
    )
    def test_all_zero_vol_gives_valid_weights(self) -> None:
        out = inverse_vol(self._rets(a=0.0, b=0.0))
        assert not out.isna().any()
        assert out.sum() == pytest.approx(1.0)


class TestComputeWeights:
    def test_unknown_scheme_rejected(self) -> None:
        rets = pd.DataFrame({"a": [0.01, 0.02]})
        with pytest.raises(ValueError, match="알 수 없는 비중 스킴"):
            compute_weights("kelly", rets, pd.Series(dtype=float))

    def test_scheme_catalogue(self) -> None:
        assert {"equal", "value", "inverse_vol", "risk_parity", "hrp", "mvo"} <= SCHEMES

    def test_equal_with_infeasible_cap_is_still_equal(self) -> None:
        rets = pd.DataFrame(np.zeros((5, 5)), columns=list("abcde"))
        out = compute_weights("equal", rets, pd.Series(dtype=float), max_weight=0.1)
        assert out.tolist() == pytest.approx([0.2] * 5)

    def test_value_scheme_is_capped(self) -> None:
        rets = pd.DataFrame(np.zeros((3, 3)), columns=list("abc"))
        caps = pd.Series({"a": 98.0, "b": 1.0, "c": 1.0})
        out = compute_weights(
            "value", rets, pd.Series(dtype=float), max_weight=0.5, market_caps=caps
        )
        assert out.tolist() == pytest.approx([0.5, 0.25, 0.25])

    def test_single_asset_equal_is_one(self) -> None:
        rets = pd.DataFrame({"a": [0.01, -0.01, 0.02]})
        out = compute_weights("equal", rets, pd.Series(dtype=float), max_weight=1.0)
        assert out.tolist() == pytest.approx([1.0])

    @pytest.mark.parametrize("scheme", ["risk_parity", "hrp"])
    def test_covariance_schemes_reject_single_asset(self, scheme: str) -> None:
        rets = pd.DataFrame({"a": [0.01, -0.01, 0.02]})
        with pytest.raises(ValueError, match="관측 부족"):
            compute_weights(scheme, rets, pd.Series(dtype=float), max_weight=1.0)


class TestScoresToMu:
    def test_constant_scores_give_zero(self) -> None:
        mu = _scores_to_mu(pd.Series({"a": 1.0, "b": 1.0}), pd.Index(list("ab")), 0.03)
        assert mu.tolist() == [0.0, 0.0]

    def test_missing_scores_are_neutral(self) -> None:
        mu = _scores_to_mu(pd.Series({"a": 1.0, "b": 3.0}), pd.Index(list("abc")), 0.03)
        assert mu.tolist() == pytest.approx([-0.03, 0.03, 0.0])

    def test_zscore_scaling(self) -> None:
        mu = _scores_to_mu(pd.Series({"a": 1.0, "b": 3.0}), pd.Index(list("ab")), 0.03)
        assert mu.tolist() == pytest.approx([-0.03, 0.03])


class TestSectorCapGuards:
    def test_empty_weights_returned_as_is(self) -> None:
        w = pd.Series([], dtype=float)
        assert cap_sector_weights(w, pd.Series([], dtype=object), 0.3) is w

    def test_cap_of_one_is_a_no_op(self) -> None:
        w = pd.Series({"a": 0.9, "b": 0.1})
        assert cap_sector_weights(w, pd.Series({"a": "X", "b": "X"}), 1.0) is w
