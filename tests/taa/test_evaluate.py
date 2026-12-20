from __future__ import annotations

import logging
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import opt_portfolio.taa.evaluate as ev_mod
from opt_portfolio.factor.research.overfitting import deflated_sharpe_ratio
from opt_portfolio.taa.evaluate import ADOPTION, common_window, evaluate_all, summarize, verdict
from opt_portfolio.taa.registry import N_TRIALS


def _returns(mu: float, sd: float, n: int = 200, seed: int = 0) -> pd.Series:
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2007-06-30", periods=n, freq="ME")
    return pd.Series(rng.normal(mu, sd, n), index=idx)


class TestSummarize:
    def test_reports_cagr_mdd_calmar(self) -> None:
        row = summarize("x", _returns(0.008, 0.03))

        assert {"cagr", "mdd", "calmar", "sharpe", "vol"} <= set(row)
        assert row["calmar"] == row["cagr"] / abs(row["mdd"])

    def test_mdd_captures_the_drawdown_from_principal(self) -> None:
        """첫 달에 큰 손실을 낸 뒤 계속 오르기만 하는 시계열.

        equity 를 `(1 + returns).cumprod()` 로만 만들면 첫 원소가 곧 자기
        자신의 cummax 가 되어 첫 달 손실이 낙폭 계산에서 통째로 빠진다 —
        이후 값이 전부 그 위로만 움직이므로 mdd 가 0 으로 보고된다. 원금
        (1.0)을 맨 앞에 붙여야 첫 달 손실이 낙폭으로 잡힌다.
        """
        idx = pd.date_range("2007-06-30", periods=4, freq="ME")
        returns = pd.Series([-0.30, 0.05, 0.05, 0.05], index=idx)

        row = summarize("x", returns)

        assert abs(row["mdd"] - (-0.30)) < 1e-9

    def test_annualizes_monthly_with_twelve(self) -> None:
        """월별인데 252 로 연율화하면 이 저장소가 세 번째로 같은 실수를 한다."""
        r = _returns(0.008, 0.03)
        row = summarize("x", r)

        assert row["vol"] == float(r.std() * np.sqrt(12))

    def test_sharpe_and_dsr_are_measured_on_excess_returns(self) -> None:
        """EVA-1 회귀: Sharpe·DSR 은 기간당 rf(연 5% / 12)를 뺀 초과수익으로 잰다.

        팩터 엔진 DSR(A 1-1, #86)·`analysis/metrics.py` 와 같은 규약이다. 예전에는
        원수익률로 재서 SR 이 rf/σ 만큼 부풀고 DSR 이 낙관 쪽으로 기울었다.
        """
        r = _returns(0.008, 0.03)
        rf = 0.05 / 12
        row = summarize("x", r)

        expected_sharpe = (r.mean() - rf) / r.std() * np.sqrt(12)
        expected_dsr = deflated_sharpe_ratio(r, N_TRIALS, risk_free_rate_per_period=rf)
        assert row["sharpe"] == pytest.approx(expected_sharpe)
        assert row["dsr"] == pytest.approx(expected_dsr)
        assert row["dsr"] < deflated_sharpe_ratio(r, N_TRIALS)

    def test_zero_risk_free_rate_recovers_raw_ratios(self) -> None:
        r = _returns(0.008, 0.03)
        row = summarize("x", r, risk_free_rate=0.0)

        assert row["sharpe"] == pytest.approx(r.mean() / r.std() * np.sqrt(12))
        assert row["dsr"] == pytest.approx(deflated_sharpe_ratio(r, N_TRIALS))


def _one_row(**values: float) -> pd.DataFrame:
    return pd.DataFrame([{"name": "a", **values}]).set_index("name")


class TestVerdict:
    def test_rejects_when_drawdown_exceeds_limit(self) -> None:
        m = _one_row(mdd=-0.35, calmar=2.0, dsr=0.99)
        out = verdict(m, pbo=0.1, baseline_calmar=0.5)

        assert not out.loc["a", "adopted"]
        assert "MDD" in out.loc["a", "reason"]

    def test_rejects_when_dsr_below_gate(self) -> None:
        m = _one_row(mdd=-0.15, calmar=2.0, dsr=0.80)
        out = verdict(m, pbo=0.1, baseline_calmar=0.5)

        assert not out.loc["a", "adopted"]
        assert "DSR" in out.loc["a", "reason"]

    def test_rejects_when_calmar_below_baseline(self) -> None:
        """기준선 이름을 안 넘기면 사유에 "기준선" 이라 적는다 (EVA-6)."""
        m = _one_row(mdd=-0.15, calmar=0.4, dsr=0.99)
        out = verdict(m, pbo=0.1, baseline_calmar=0.5)

        assert not out.loc["a", "adopted"]
        assert "Calmar 0.40 가 기준선(0.50) 이하" in out.loc["a", "reason"]

    def test_adopts_only_when_all_gates_pass(self) -> None:
        m = _one_row(mdd=-0.15, calmar=0.9, dsr=0.99)
        out = verdict(m, pbo=0.1, baseline_calmar=0.5)

        assert out.loc["a", "adopted"]

    def test_high_pbo_rejects_everything(self) -> None:
        """PBO 가 주 관문이다 — 넘으면 개별 성적과 무관하게 전부 기각."""
        m = _one_row(mdd=-0.10, calmar=3.0, dsr=1.0)
        out = verdict(m, pbo=0.6, baseline_calmar=0.5)

        assert not out.loc["a", "adopted"]
        assert "PBO" in out.loc["a", "reason"]

    @pytest.mark.parametrize("column", ["mdd", "dsr", "calmar"])
    def test_nan_metric_is_a_rejection_reason(self, column: str) -> None:
        """EVA-3 회귀: NaN 지표는 관문 통과가 아니라 기각 사유다.

        예전에는 NaN 과의 비교가 늘 False 라 계산 못 한 지표가 관문을 조용히 통과했다.
        """
        values = {"mdd": -0.15, "calmar": 0.9, "dsr": 0.99}
        values[column] = float("nan")
        out = verdict(_one_row(**values), pbo=0.1, baseline_calmar=0.5)

        assert not out.loc["a", "adopted"]
        assert "불가" in out.loc["a", "reason"]

    def test_nan_pbo_rejects_everything(self) -> None:
        m = _one_row(mdd=-0.15, calmar=0.9, dsr=0.99)
        out = verdict(m, pbo=float("nan"), baseline_calmar=0.5)

        assert not out.loc["a", "adopted"]
        assert "PBO 계산 불가" in out.loc["a", "reason"]

    def test_adoption_constants_match_the_spec(self) -> None:
        assert ADOPTION["mdd_limit"] == -0.20
        assert ADOPTION["dsr_gate"] == 0.95
        assert ADOPTION["pbo_limit"] == 0.5

    def test_adoption_constants_are_read_only(self) -> None:
        """EVA-8 회귀: "결과를 보고 바꾸지 않는다"는 관문이 가변 dict 이면 안 된다."""
        with pytest.raises(TypeError):
            ADOPTION["pbo_limit"] = 0.9  # type: ignore[index]

    def test_baseline_row_is_not_rejected_against_its_own_calmar(self) -> None:
        """`baseline_calmar` 는 static_60_40 자신의 Calmar 에서 뽑는다. 그
        행에도 `calmar <= baseline_calmar` 를 그대로 적용하면 자기 자신과
        비교해 "초과"가 성립할 수 없어 다른 성적과 무관하게 항상 기각된다
        — `baseline_name` 으로 그 행만 이 관문에서 뺀다.
        """
        m = pd.DataFrame(
            [
                {"name": "static_60_40", "mdd": -0.15, "calmar": 0.5, "dsr": 0.99},
                {"name": "b", "mdd": -0.15, "calmar": 0.4, "dsr": 0.99},
            ]
        ).set_index("name")
        out = verdict(m, pbo=0.1, baseline_calmar=0.5, baseline_name="static_60_40")

        assert out.loc["static_60_40", "adopted"]
        assert "Calmar" not in out.loc["static_60_40", "reason"]

    def test_baseline_exclusion_does_not_change_other_rows(self) -> None:
        """`baseline_name` 은 그 이름의 행에만 영향을 준다 — 다른 후보는
        여전히 기준선 대비 Calmar 관문을 통과해야 하고, 사유에는 기준선 이름이
        적힌다 (EVA-6 — 예전에는 이름과 무관하게 "60/40" 을 하드코딩했다).
        """
        m = pd.DataFrame(
            [
                {"name": "static_60_40", "mdd": -0.15, "calmar": 0.5, "dsr": 0.99},
                {"name": "b", "mdd": -0.15, "calmar": 0.4, "dsr": 0.99},
            ]
        ).set_index("name")
        out = verdict(m, pbo=0.1, baseline_calmar=0.5, baseline_name="static_60_40")

        assert not out.loc["b", "adopted"]
        assert "static_60_40(0.50) 이하" in out.loc["b", "reason"]

    def test_without_baseline_name_behavior_is_unchanged(self) -> None:
        """`baseline_name` 을 안 넘기면(기본 `None`) 기존 동작 그대로 —
        어떤 행 이름도 예외 없이 관문을 통과해야 한다."""
        m = pd.DataFrame(
            [{"name": "static_60_40", "mdd": -0.15, "calmar": 0.5, "dsr": 0.99}]
        ).set_index("name")
        out = verdict(m, pbo=0.1, baseline_calmar=0.5)

        assert not out.loc["static_60_40", "adopted"]
        assert "Calmar" in out.loc["static_60_40", "reason"]


class TestCommonWindow:
    """9개 구성이 서로 다른 시작일을 가질 때 — BAA 는 BIL 상장 + 12개월
    모멘텀 워밍업 때문에 spy/60-40/vaa_g4 보다 늦게 시작한다. 절단 없이
    평가하면 "60/40 을 이겼다"는 채택 기준이 서로 다른 구간 위에서 비교된다.
    """

    def test_intersects_indices_of_all_series(self) -> None:
        idx_long = pd.date_range("2007-07-31", periods=230, freq="ME")
        idx_short = pd.date_range("2008-06-30", periods=219, freq="ME")

        window = common_window(
            {"spy": pd.Series(0.0, index=idx_long), "baa_bal": pd.Series(0.0, index=idx_short)}
        )

        assert window.min() == idx_short.min()
        assert window.max() == idx_long.max()
        assert len(window) == 219

    def test_truncating_to_common_window_drops_no_dates_from_the_short_series(self) -> None:
        idx_long = pd.date_range("2007-07-31", periods=230, freq="ME")
        idx_short = pd.date_range("2008-06-30", periods=219, freq="ME")
        window = common_window(
            {"a": pd.Series(0.0, index=idx_long), "b": pd.Series(0.0, index=idx_short)}
        )

        assert set(window) <= set(idx_short)

    def test_hole_in_the_middle_of_a_series_raises(self) -> None:
        """EVA-4 회귀: 중간 구멍은 교집합이 모든 구성에서 조용히 지운다 — 예외로 드러낸다.

        뒤따르는 `matrix.isna()` 검사는 교집합 위에서만 보므로 정의상 못 잡는다.
        """
        full = pd.date_range("2008-06-30", periods=24, freq="ME")
        holed = full.delete(10)

        with pytest.raises(ValueError, match="빠진 월말"):
            common_window({"a": pd.Series(0.0, index=full), "b": pd.Series(0.0, index=holed)})

    def test_edge_trimming_is_logged_per_configuration(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """EVA-4: 앞뒤 가장자리에서 잘린 행 수(워밍업 차이)를 구성별로 로그한다."""
        caplog.set_level(logging.INFO, logger="opt_portfolio.taa.evaluate")
        idx_long = pd.date_range("2007-07-31", periods=230, freq="ME")
        idx_short = pd.date_range("2008-06-30", periods=219, freq="ME")

        common_window(
            {"spy": pd.Series(0.0, index=idx_long), "baa_bal": pd.Series(0.0, index=idx_short)}
        )

        assert "[spy] 공통 구간으로 앞 11개월" in caplog.text
        assert "[baa_bal]" not in caplog.text


def _fake_output(idx: pd.DatetimeIndex, defensive: pd.Series | None = None) -> SimpleNamespace:
    """`BacktestOutput` 에서 `evaluate_all` 이 읽는 두 필드만 가진 가짜."""
    rng = np.random.default_rng(0)
    returns = pd.Series(rng.normal(0.005, 0.02, len(idx)), index=idx)
    by_month = defensive if defensive is not None else pd.Series(0.0, index=idx)
    return SimpleNamespace(returns=returns, defensive_by_month=by_month)


class TestEvaluateAll:
    """`run_spec` 을 흉내내는 페이크로 구성들이 서로 다른 길이의 수익률을 낼 때
    `evaluate_all` 이 공통 구간으로 자르는지 확인한다. 실제 가격 데이터·레지스트리에
    의존하지 않는다 — 그건 `scripts/run_taa.py` 를 실제로 돌려서 확인한다. 디스패치
    (스펙 필드 → 진입점)는 `test_variants.py::TestRunSpec` 이 본다.
    """

    def test_truncates_all_series_to_the_shared_window(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        long_idx = pd.date_range("2007-07-31", periods=10, freq="ME")
        short_idx = pd.date_range("2007-09-30", periods=6, freq="ME")
        registry = {"long": SimpleNamespace(name="long"), "short": SimpleNamespace(name="short")}

        def _fake_run_spec(spec: SimpleNamespace, daily: object, **kw: object) -> SimpleNamespace:
            return _fake_output(long_idx if spec.name == "long" else short_idx)

        monkeypatch.setattr(ev_mod, "REGISTERED", registry)
        monkeypatch.setattr(ev_mod, "run_spec", _fake_run_spec)

        metrics, matrix = evaluate_all(pd.DataFrame(), start=None, end=None, cost_bps=10.0)

        assert len(matrix) == len(short_idx)
        assert metrics.loc["long", "months"] == float(len(short_idx))
        assert metrics.loc["short", "months"] == float(len(short_idx))
        assert not matrix.isna().any().any()

    def test_defensive_ratio_is_measured_on_the_shared_window(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """EVA-2 회귀: `defensive` 열도 다른 열과 같은 공통 구간에서 잰다.

        예전에는 각 구성의 전체 실행 구간 `defensive_ratio` 를 그대로 실어, 공통 구간
        밖(여기서는 앞 4개월, 전부 방어)이 섞였다.
        """
        long_idx = pd.date_range("2007-07-31", periods=10, freq="ME")
        short_idx = long_idx[4:]
        flags = pd.Series([1.0] * 4 + [0.0] * 6, index=long_idx)
        registry = {"long": SimpleNamespace(name="long"), "short": SimpleNamespace(name="short")}

        def _fake_run_spec(spec: SimpleNamespace, daily: object, **kw: object) -> SimpleNamespace:
            if spec.name == "long":
                return _fake_output(long_idx, flags)
            return _fake_output(short_idx)

        monkeypatch.setattr(ev_mod, "REGISTERED", registry)
        monkeypatch.setattr(ev_mod, "run_spec", _fake_run_spec)

        metrics, _ = evaluate_all(pd.DataFrame(), start=None, end=None, cost_bps=10.0)

        assert metrics.loc["long", "defensive"] == 0.0


class TestTaaPbo:
    """PBO 순위가 Sharpe·DSR 과 같은 초과수익 규약인지 (#120, 2026-12-20 결정)."""

    def _matrix(self) -> pd.DataFrame:
        rng = np.random.default_rng(7)
        n = 240
        # 변동성이 다른 구성들 — 원수익률/초과수익 Sharpe 순위가 갈리는 상황.
        cols = {f"c{i}": rng.normal(0.004 + 0.0005 * i, 0.01 + 0.01 * i, n) for i in range(6)}
        idx = pd.date_range("2005-01-31", periods=n, freq="ME")
        return pd.DataFrame(cols, index=idx)

    def test_uses_excess_returns_by_default(self) -> None:
        from opt_portfolio.constants import MONTHS_PER_YEAR, RISK_FREE_RATE
        from opt_portfolio.factor.research.overfitting import (
            probability_of_backtest_overfitting,
        )
        from opt_portfolio.taa.evaluate import taa_pbo

        m = self._matrix()
        expected = probability_of_backtest_overfitting(
            m, risk_free_rate_per_period=RISK_FREE_RATE / MONTHS_PER_YEAR
        ).pbo
        assert taa_pbo(m) == pytest.approx(expected)

    def test_zero_rf_is_raw_ranking(self) -> None:
        from opt_portfolio.factor.research.overfitting import (
            probability_of_backtest_overfitting,
        )
        from opt_portfolio.taa.evaluate import taa_pbo

        m = self._matrix()
        assert taa_pbo(m, risk_free_rate=0.0) == pytest.approx(
            probability_of_backtest_overfitting(m).pbo
        )

    def test_run_taa_script_uses_taa_pbo(self) -> None:
        # 스크립트가 원수익률 PBO 를 직접 부르면 게시 수치가 규약과 어긋난다.
        from pathlib import Path

        src = (Path(__file__).resolve().parents[2] / "scripts" / "run_taa.py").read_text()
        assert "taa_pbo(matrix)" in src
        assert "probability_of_backtest_overfitting" not in src
