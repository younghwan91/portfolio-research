"""
비중 스킴 경계 — `factor/portfolio/weights.py`.

`test_quant_math.py::TestWeights`·`test_sector_cap.py` 가 최적화 성질(RC 균등, 섹터 상한)을
본다. 여기서는 합계 1·상한·빈 입력·단일 자산·NaN·0 변동성 같은 경계를 고정한다.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import pytest
from scipy.optimize import OptimizeResult

from opt_portfolio.factor.portfolio import weights as weights_mod
from opt_portfolio.factor.portfolio.covariance import DegenerateCovarianceError
from opt_portfolio.factor.portfolio.weights import (
    SCHEMES,
    _check_weights,
    _scores_to_mu,
    black_litterman,
    cap_and_normalize,
    cap_sector_weights,
    compute_weights,
    equal_weight,
    inverse_vol,
    mvo,
    risk_parity,
    value_weight,
)

WEIGHTS_LOGGER = "opt_portfolio.factor.portfolio.weights"
RNG = np.random.default_rng(23)


def _random_returns(n: int = 5, t: int = 250) -> pd.DataFrame:
    return pd.DataFrame(RNG.normal(0, 0.02, (t, n)), columns=[f"T{i}" for i in range(n)])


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

    def test_nan_weight_is_rejected(self) -> None:
        # 예전에는 NaN 이 정규화를 통과해 엔진의 fillna(0) 에서 조용히 현금이 됐다 (리뷰 WT-7)
        with pytest.raises(ValueError, match="유한하지 않은 비중"):
            cap_and_normalize(pd.Series([np.nan, 1.0, 1.0], index=list("abc")), 0.6)

    def test_infeasible_cap_warns(self, caplog: pytest.LogCaptureFixture) -> None:
        # 리뷰 WT-5 — E안(상한 6%)은 16종목 이하면 1/16 = 6.25% 로 상한을 넘는다
        w = pd.Series(1.0, index=[f"T{i}" for i in range(16)])
        with caplog.at_level(logging.WARNING, logger=WEIGHTS_LOGGER):
            out = cap_and_normalize(w, 0.06)
        assert out.tolist() == pytest.approx([1 / 16] * 16)
        assert "상한을 지킬 수 없어" in caplog.text

    def test_near_boundary_cap_is_exact(self) -> None:
        # 리뷰 WT-6 — 상한에 고정된 종목을 다음 반복에서 빼지 않던 옛 구현은 n·c ≈ 1 근처에서
        # 수렴이 기하급수적이라 64회 뒤에도 상한을 미세하게 넘었다. 이제는 n 회 안에 정확하다.
        cap = 0.10001
        w = pd.Series(np.arange(10, 0, -1, dtype=float), index=[f"T{i}" for i in range(10)])
        out = cap_and_normalize(w, cap)
        assert out.max() <= cap + 1e-12
        assert out.sum() == pytest.approx(1.0, abs=1e-12)
        assert out.iloc[:9].tolist() == pytest.approx([cap] * 9, abs=1e-12)
        assert out.iloc[9] == pytest.approx(1.0 - 9 * cap, abs=1e-12)

    def test_uncapped_names_keep_their_ratio(self) -> None:
        w = pd.Series([0.6, 0.2, 0.1, 0.05, 0.05], index=list("abcde"))
        # a 가 잘리면 b 도 0.35 로 상한을 넘어 고정되고, 남은 0.4 를 c:d:e = 2:1:1 로 나눈다
        out = cap_and_normalize(w, 0.3)
        assert out.tolist() == pytest.approx([0.3, 0.3, 0.2, 0.1, 0.1])

    def test_zero_weight_names_absorb_mass_left_by_capped_names(self) -> None:
        # 양의 비중이 한 종목뿐이면 비례 배분할 곳이 없다 — 옛 구현은 (1, 0, 0, 0) 을 돌려줘
        # 상한 0.3 을 넘겼다. 남은 몫은 비중 0 종목에 균등으로 간다.
        out = cap_and_normalize(pd.Series([1.0, 0.0, 0.0, 0.0], index=list("abcd")), 0.3)
        assert out.tolist() == pytest.approx([0.3, 0.7 / 3, 0.7 / 3, 0.7 / 3])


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


COV_SCHEMES = ["risk_parity", "hrp", "mvo", "black_litterman"]


class TestDegenerateCovariance:
    """AUDIT A 1-10 — 무변동 종목 하나가 공분산 스킴 전체를 LinAlgError 로 죽이던 결함.

    이제는 원인 종목을 담은 `DegenerateCovarianceError` 가 올라오고, 엔진이 그걸 잡아
    동일가중으로 폴백한다.
    """

    @pytest.mark.parametrize("scheme", COV_SCHEMES)
    def test_zero_variance_asset_raises_typed_error(self, scheme: str) -> None:
        rets = _random_returns()
        rets["T2"] = 0.0
        scores = pd.Series(np.arange(5.0), index=rets.columns)
        with pytest.raises(DegenerateCovarianceError) as info:
            compute_weights(scheme, rets, scores, max_weight=0.5)
        assert info.value.tickers == ("T2",)


class TestOptimizerConvergence:
    """AUDIT A 1-11 — 최적화기 `success=False` 를 무시하고 중간 해를 쓰던 결함."""

    @staticmethod
    def _failed(x: list[float]) -> OptimizeResult:
        return OptimizeResult(
            x=np.array(x), success=False, message="Iteration limit reached", nit=500
        )

    def test_mvo_falls_back_to_equal(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        failed = self._failed([0.96, 0.01, 0.01, 0.01, 0.01])
        monkeypatch.setattr(weights_mod.sp_opt, "minimize", lambda *a, **k: failed)
        rets = _random_returns()
        scores = pd.Series(np.arange(5.0), index=rets.columns)
        with caplog.at_level(logging.WARNING, logger=WEIGHTS_LOGGER):
            out = mvo(rets, scores, max_weight=0.5)
        assert out.tolist() == pytest.approx([0.2] * 5)
        assert "미수렴" in caplog.text
        assert "Iteration limit reached" in caplog.text

    def test_black_litterman_falls_back_to_equal(self, monkeypatch: pytest.MonkeyPatch) -> None:
        failed = self._failed([0.96, 0.01, 0.01, 0.01, 0.01])
        monkeypatch.setattr(weights_mod.sp_opt, "minimize", lambda *a, **k: failed)
        rets = _random_returns()
        scores = pd.Series(np.arange(5.0), index=rets.columns)
        out = black_litterman(rets, scores, max_weight=0.5)
        assert out.tolist() == pytest.approx([0.2] * 5)

    def test_risk_parity_falls_back_to_equal(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        failed = self._failed([10.0, 1.0, 1.0, 1.0, 1.0])
        monkeypatch.setattr(weights_mod.sp_opt, "minimize", lambda *a, **k: failed)
        with caplog.at_level(logging.WARNING, logger=WEIGHTS_LOGGER):
            out = risk_parity(_random_returns())
        assert out.tolist() == pytest.approx([0.2] * 5)
        assert "risk_parity" in caplog.text

    def test_non_finite_solution_is_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bad = OptimizeResult(x=np.array([np.nan] * 5), success=True, message="ok", nit=3)
        monkeypatch.setattr(weights_mod.sp_opt, "minimize", lambda *a, **k: bad)
        out = risk_parity(_random_returns())
        assert out.tolist() == pytest.approx([0.2] * 5)


class TestBlackLittermanMarketCaps:
    """리뷰 WT-9 — BL 이 시총 결측을 0 으로, value 는 중앙값으로 다루던 불일치."""

    def test_string_caps_are_coerced(self) -> None:
        rets = _random_returns(n=3)
        scores = pd.Series([1.0, 0.0, -1.0], index=rets.columns)
        numeric = pd.Series({"T0": 1.0, "T1": 2.0, "T2": 3.0})
        as_text = pd.Series({"T0": "1", "T1": "2", "T2": "3"})
        pd.testing.assert_series_equal(
            black_litterman(rets, scores, market_caps=as_text, max_weight=1.0),
            black_litterman(rets, scores, market_caps=numeric, max_weight=1.0),
        )

    def test_missing_cap_filled_with_median_like_value_weight(self) -> None:
        rets = _random_returns(n=3)
        scores = pd.Series([1.0, 0.0, -1.0], index=rets.columns)
        missing = pd.Series({"T0": 1.0, "T2": 3.0})  # T1 결측 → 중앙값 2
        filled = pd.Series({"T0": 1.0, "T1": 2.0, "T2": 3.0})
        pd.testing.assert_series_equal(
            black_litterman(rets, scores, market_caps=missing, max_weight=1.0),
            black_litterman(rets, scores, market_caps=filled, max_weight=1.0),
        )


class TestComputeWeightsContract:
    def test_unused_kwarg_is_rejected(self) -> None:
        # 리뷰 WT-10 — hrp 에 view_confidence 를 넘기면 조용히 버려졌다
        rets = _random_returns()
        with pytest.raises(TypeError, match="view_confidence"):
            compute_weights("hrp", rets, pd.Series(dtype=float), view_confidence=0.5)

    def test_unknown_mvo_kwarg_is_rejected_up_front(self) -> None:
        rets = _random_returns()
        with pytest.raises(TypeError, match="허용"):
            compute_weights("mvo", rets, pd.Series(dtype=float), tau=0.05)

    def test_allowed_kwargs_pass_through(self) -> None:
        rets = _random_returns()
        scores = pd.Series(np.arange(5.0), index=rets.columns)
        out = compute_weights(
            "black_litterman",
            rets,
            scores,
            max_weight=0.5,
            ir_scale=0.03,
            view_confidence=0.5,
            tau=0.05,
            risk_aversion=2.5,
        )
        assert out.sum() == pytest.approx(1.0)

    def test_all_zero_vol_inverse_vol_is_not_silent_cash(self) -> None:
        # 리뷰 WT-7 — 전 종목 σ=0 이면 inverse_vol 이 전부 NaN 을 내고, 엔진의 fillna(0) 에서
        # 그 세그먼트가 조용히 전량 현금이 됐다. 이제는 예외로 드러난다.
        rets = pd.DataFrame(np.zeros((30, 3)), columns=list("abc"))
        with pytest.raises(ValueError, match="유한하지 않은 비중"):
            compute_weights("inverse_vol", rets, pd.Series(dtype=float), max_weight=0.5)

    @pytest.mark.parametrize(
        ("values", "max_weight", "message"),
        [
            ([np.nan, 1.0], 1.0, "NaN"),
            ([0.5, 0.6], 1.0, "합계"),
            ([0.7, 0.3], 0.5, "상한"),
            ([1.2, -0.2], 1.0, "음수"),
        ],
    )
    def test_post_condition_check(
        self, values: list[float], max_weight: float, message: str
    ) -> None:
        w = pd.Series(values, index=list("ab"))
        with pytest.raises(RuntimeError, match=message):
            _check_weights(w, max_weight, "test")

    def test_post_condition_accepts_infeasible_cap_equal(self) -> None:
        # 실행 불가 상한(n·c < 1)의 균등 폴백은 위반이 아니다
        _check_weights(pd.Series([0.5, 0.5], index=list("ab")), 0.3, "test")
