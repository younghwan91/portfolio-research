"""
공분산 추정의 실패 경로 — `factor/portfolio/covariance.py`.

`test_quant_math.py::TestCovariance` 가 수축 강도·PSD 성질을 본다. 여기서는 조용히 NaN 을
내던 입력(무변동 자산, ±inf 수익률)과 행이 줄어드는 경로를 고정한다.
"""

from __future__ import annotations

import logging
import pickle

import numpy as np
import pandas as pd
import pytest

from opt_portfolio.factor.portfolio.covariance import (
    DegenerateCovarianceError,
    ledoit_wolf_cc,
    nearest_psd,
)

RNG = np.random.default_rng(11)


def _returns(t: int = 120, n: int = 4) -> pd.DataFrame:
    return pd.DataFrame(RNG.normal(0, 0.02, (t, n)), columns=[f"T{i}" for i in range(n)])


class TestDegenerateAsset:
    """AUDIT A 1-10 — 무변동 자산 하나가 공분산 전체를 NaN 으로 만들던 결함."""

    def test_zero_return_asset_raises_with_ticker(self) -> None:
        rets = _returns()
        rets["T2"] = 0.0  # 거래정지 — 창 내내 수익률 0
        with pytest.raises(DegenerateCovarianceError) as info:
            ledoit_wolf_cc(rets)
        assert info.value.tickers == ("T2",)
        assert "T2" in str(info.value)

    def test_constant_nonzero_return_is_also_degenerate(self) -> None:
        # 상수 열은 중심화 뒤 분산이 반올림 오차로 0 이 아닐 수 있다 — 그래도 잡아야 한다
        rets = _returns()
        rets["T0"] = 0.001
        rets["T3"] = 0.001
        with pytest.raises(DegenerateCovarianceError) as info:
            ledoit_wolf_cc(rets)
        assert info.value.tickers == ("T0", "T3")

    def test_is_a_value_error(self) -> None:
        # 기존 `except ValueError` 경로(관측 부족 처리)가 그대로 잡는다
        assert issubclass(DegenerateCovarianceError, ValueError)

    def test_survives_pickling(self) -> None:
        # 병렬 워커에서 올라와도 원인 종목이 문자 단위로 쪼개지지 않는다
        err = pickle.loads(pickle.dumps(DegenerateCovarianceError(["AAA", "BBB"])))
        assert err.tickers == ("AAA", "BBB")
        assert str(err) == str(DegenerateCovarianceError(["AAA", "BBB"]))

    def test_healthy_input_still_finite(self) -> None:
        cov, delta = ledoit_wolf_cc(_returns())
        assert np.isfinite(cov.to_numpy()).all()
        assert 0.0 <= delta <= 1.0


class TestNonFiniteInput:
    """리뷰 CV-3 — inf 수익률(가격 0 → pct_change)이 NaN 공분산을 예외 없이 내던 결함."""

    def test_inf_return_raises(self) -> None:
        rets = _returns()
        rets.iloc[5, 1] = np.inf
        with pytest.raises(ValueError, match="inf") as info:
            ledoit_wolf_cc(rets)
        assert "T1" in str(info.value)

    def test_nearest_psd_names_nan_asset(self) -> None:
        # 예전에는 eigh 가 원인 종목을 말하지 않는 LinAlgError 로 터졌다
        cov = pd.DataFrame(np.eye(3), index=list("abc"), columns=list("abc"))
        cov.loc["b", "b"] = np.nan
        with pytest.raises(ValueError, match="NaN") as info:
            nearest_psd(cov)
        assert "b" in str(info.value)


class TestDroppedRowsAreLogged:
    """리뷰 CV-2 — NaN 행 제거로 창이 줄어도 흔적이 없던 문제 (CLAUDE.md §1)."""

    def test_dropped_rows_warn(self, caplog: pytest.LogCaptureFixture) -> None:
        rets = _returns(t=100)
        rets.iloc[:30, 0] = np.nan  # 신규 상장 — 앞 30행에 수익률이 없다
        with caplog.at_level(logging.WARNING, logger="opt_portfolio.factor.portfolio.covariance"):
            ledoit_wolf_cc(rets)
        assert "30개를 버렸다" in caplog.text
        assert "100 → 70" in caplog.text

    def test_no_warning_when_nothing_dropped(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger="opt_portfolio.factor.portfolio.covariance"):
            ledoit_wolf_cc(_returns())
        assert caplog.text == ""
