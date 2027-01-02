"""빠르게 바꾼 계산이 옛 pandas 계산과 같은 값을 낸다 (2026-12-25 성능 리뷰)."""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import pytest

from opt_portfolio.factor.backtest.engine import (
    MIN_COV_OBS,
    BacktestConfig,
    _drift_segment,
    _weights_for,
)
from opt_portfolio.factor.dsl.expr import _residualize

DAYS = pd.bdate_range("2020-01-01", periods=400)
NAMES = [f"T{i:02d}" for i in range(12)]


def _returns(seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    out = pd.DataFrame(rng.normal(0, 0.02, (400, 12)), index=DAYS, columns=NAMES)
    out.iloc[300:, 3] = np.nan  # 상장폐지
    return out


@pytest.mark.parametrize("seed", range(5))
def test_drift_segment_matches_pandas(seed: int) -> None:
    segment = _returns(seed).iloc[290:312]
    raw = np.random.default_rng(seed).random(8)
    w0 = pd.Series(raw / raw.sum(), index=NAMES[:8][::-1])

    growth = (1.0 + segment[w0.index].fillna(0.0)).cumprod()
    value = growth.mul(w0, axis=1).sum(axis=1)
    expected = value.pct_change()
    expected.iloc[0] = value.iloc[0] - 1.0

    returns, end = _drift_segment(w0, segment)
    pd.testing.assert_series_equal(returns, expected, rtol=1e-13, atol=1e-15)
    pd.testing.assert_series_equal(end, growth.iloc[-1] * w0 / value.iloc[-1], rtol=1e-13)


@pytest.mark.parametrize("scheme", ["equal", "value", "inverse_vol", "risk_parity"])
@pytest.mark.parametrize("day", [DAYS[30], DAYS[200], pd.Timestamp("2021-02-06")])
def test_weights_use_only_the_window_up_to_the_signal(scheme: str, day: pd.Timestamp) -> None:
    """창은 신호일(휴장일이면 그 직전)에서 끝나는 `cov_window` 행이다. 뒤의 행은 결과를 못 바꾼다."""
    rets = _returns()
    picked = pd.Series(1.0, index=NAMES[4:9])
    config = BacktestConfig(n_stocks=5, weighting=scheme, max_weight=1.0, cov_window=100)
    window = rets.loc[:day].tail(100)

    got = _weights_for(picked, rets, None, day, config)
    pd.testing.assert_series_equal(got, _weights_for(picked, window, None, day, config))
    if scheme == "inverse_vol" and len(window) >= MIN_COV_OBS:
        inverse = 1.0 / window[picked.index].std(ddof=1)
        pd.testing.assert_series_equal(got, inverse / inverse.sum(), check_names=False)


def test_residuals_match_per_date_regression(caplog: pytest.LogCaptureFixture) -> None:
    rng = np.random.default_rng(1)
    dates = DAYS[:6]
    data = pd.DataFrame(rng.normal(size=(6, 12)), index=dates, columns=NAMES)
    data = data.mask(rng.random(data.shape) < 0.1)
    sector = pd.DataFrame(np.tile(np.arange(12) % 2, (6, 1)), index=dates, columns=NAMES)
    size = pd.DataFrame(rng.normal(size=(5, 12)), index=dates[1:], columns=NAMES[::-1])
    size.iloc[2, 4] = np.nan

    with caplog.at_level(logging.WARNING):
        got = _residualize(data, {"sector=1": sector.astype(float), "size": size})

    assert "날짜 1/6 개" in caplog.text  # size 행이 없는 첫날
    assert got.iloc[0].isna().all()
    for day in dates[1:]:
        frame = pd.DataFrame({"y": data.loc[day], "s": sector.loc[day], "z": size.loc[day]})
        frame = frame.reindex(NAMES).dropna()
        x = np.column_stack([np.ones(len(frame)), frame["s"], frame["z"]])
        beta = np.linalg.lstsq(x, frame["y"].to_numpy(), rcond=None)[0]
        expected = (frame["y"] - x @ beta).reindex(NAMES)
        np.testing.assert_allclose(got.loc[day].to_numpy(), expected.to_numpy(), atol=1e-12)
