"""
walk-forward 탐색 경로의 리뷰 발견 회귀 테스트 (G-optimize, 이슈 #91).

원장 `docs/superpowers/plans/2026-12-07-findings-ledger.md` 의 행 ID 를 테스트마다 적는다.
각 테스트는 고치기 전 코드에서 실패한다 — 어느 쪽으로 실패했는지를 독스트링에 남긴다.
A 1-6 잔여(SR-2·WF-2)의 search 쪽은 `test_audit_fix_cli_search.py`, top_k_params 쪽은
`test_ensemble.py` 에 있다.
"""

from __future__ import annotations

import inspect
import io
import itertools
import logging
import types
from typing import Any

import numpy as np
import pandas as pd
import pytest

from opt_portfolio.factor.optimize import search as search_mod
from opt_portfolio.factor.optimize import walkforward as wf
from opt_portfolio.factor.optimize.search import (
    SearchResult,
    Trial,
    _propose_ei,
    grid_params,
    search,
)
from opt_portfolio.factor.optimize.walkforward import (
    Fold,
    WalkForwardResult,
    annualized_calmar,
    run_walk_forward,
    walk_forward_folds,
)

SEARCH_LOGGER = "opt_portfolio.factor.optimize.search"
WF_LOGGER = "opt_portfolio.factor.optimize.walkforward"

CAL = pd.date_range("2010-01-01", "2016-12-31", freq="B")
SPACE_X = {"x": ("float", 0.0, 1.0)}
SPACE_CAT = {"n": ("cat", [10, 20, 30])}


def _noisy(params: dict, start: pd.Timestamp, end: pd.Timestamp, **_: Any) -> pd.Series:
    """구간 일별 수익률 — 평균이 n 에 비례, 노이즈는 (구간 시작, n) 으로 결정적."""
    days = pd.date_range(start, end, freq="B")
    rng = np.random.default_rng(int(pd.Timestamp(start).value % 2**31) + int(params["n"]))
    return pd.Series(rng.normal(0.00002 * params["n"], 0.01, len(days)), index=days)


# ------------------------------------------------------------------ B-11 같은 파라미터 재평가


class TestNoReevaluation:
    def test_bayesian_evaluates_each_combo_once(self, caplog: pytest.LogCaptureFixture) -> None:
        """B-11: 범주형 3값 공간에서 24 시도가 백테스트 24번이었다 — 이제 3번."""
        evaluated: list[int] = []

        def evaluate(p: dict) -> float:
            evaluated.append(p["n"])
            return float(p["n"])

        with caplog.at_level(logging.INFO, logger=SEARCH_LOGGER):
            result = search(evaluate, SPACE_CAT, method="bayesian", n_trials=24, seed=0)

        assert result.n_trials == 24  # DSR 시도 수는 그대로 센다 (보수 쪽)
        assert sorted(evaluated) == [10, 20, 30]
        assert result.best_params == {"n": 30}
        assert any("캐시 값을 썼다" in r.getMessage() for r in caplog.records)

    def test_random_repeats_use_cache(self) -> None:
        calls = itertools.count()

        def evaluate(p: dict) -> float:
            next(calls)
            return float(p["n"])

        result = search(evaluate, SPACE_CAT, method="random", n_trials=12, seed=0)

        distinct = {t.params["n"] for t in result.trials}
        assert next(calls) == len(distinct)
        assert result.n_trials == 12

    def test_cached_exceptions_still_count_as_failures(self) -> None:
        """재사용한 예외 결과도 실패로 세야 '모든 시도가 예외' 판정이 유지된다."""

        def broken(p: dict) -> float:
            raise ValueError("boom")

        with pytest.raises(RuntimeError, match="모든 시도가 예외로 실패했습니다 \\(10/10\\)"):
            search(broken, SPACE_CAT, method="random", n_trials=10, seed=0)

    def test_walk_forward_train_calls_are_distinct_per_fold(self) -> None:
        calls: list[tuple[int, pd.Timestamp, pd.Timestamp]] = []

        def evaluate(params: dict, start: pd.Timestamp, end: pd.Timestamp) -> pd.Series:
            calls.append((params["n"], start, end))
            return _noisy(params, start, end)

        result = run_walk_forward(
            evaluate, SPACE_CAT, CAL, method="bayesian", n_trials_per_fold=24, min_train_years=3
        )

        for fold in result.folds:
            train = [n for n, s, e in calls if (s, e) == (fold.train_start, fold.train_end)]
            assert len(train) == len(set(train)) <= 3
        assert result.n_trials_total == 24 * len(result.folds)

    def test_ei_skips_already_evaluated_candidates(self) -> None:
        trials = [Trial({"n": 10}, 1.0), Trial({"n": 20}, 0.5)]

        proposed = _propose_ei(trials, SPACE_CAT, np.random.default_rng(0))

        assert proposed == {"n": 30}


# ------------------------------------------------------------------ SR-4 grid 와 n_trials


class TestGridTrials:
    def test_grid_warns_when_n_trials_is_ignored(self, caplog: pytest.LogCaptureFixture) -> None:
        """SR-4: `--method grid --trials N` 의 N 이 아무 말 없이 무시됐다."""
        with caplog.at_level(logging.WARNING, logger=SEARCH_LOGGER):
            result = search(lambda p: p["x"], SPACE_X, method="grid", n_trials=3, grid_steps=4)

        assert result.n_trials == 4
        assert any("n_trials=3" in r.getMessage() for r in caplog.records)

    def test_grid_size_is_capped(self) -> None:
        space = {f"x{i}": ("float", 0.0, 1.0) for i in range(7)}  # 4^7 = 16384

        with pytest.raises(ValueError, match="상한"):
            grid_params(space)

    def test_walk_forward_warns_once_not_per_fold(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING):
            result = run_walk_forward(
                _noisy, SPACE_CAT, CAL, method="grid", n_trials_per_fold=24, min_train_years=3
            )

        ignored = [r for r in caplog.records if "쓰지 않는다" in r.getMessage()]
        assert len(ignored) == 1
        assert "n_trials_per_fold=24" in ignored[0].getMessage()
        assert all(s.n_trials == 3 for s in result.searches)


# ------------------------------------------------------------------ SR-5 GP 제안 실패·−inf 영역


class TestProposal:
    def test_proposal_failure_falls_back_to_random(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """SR-5: 제안 단계의 LinAlgError 가 `_safe_eval` 밖이라 walk-forward 전체를 멈췄다."""

        def singular(*args: Any, **kwargs: Any) -> dict:
            raise np.linalg.LinAlgError("singular matrix")

        monkeypatch.setattr(search_mod, "_propose_ei", singular)
        with caplog.at_level(logging.WARNING, logger=SEARCH_LOGGER):
            result = search(lambda p: p["x"], SPACE_X, method="bayesian", n_trials=10, seed=0)

        assert result.n_trials == 10
        assert any("GP 제안 실패" in r.getMessage() for r in caplog.records)

    def test_failed_region_is_not_reproposed(self) -> None:
        """SR-5: −inf 시도를 GP 에서 빼면 실패 영역(여기선 x≈0.3)의 분산이 커 다시 제안됐다."""
        trials = [Trial({"x": 0.1}, 1.0), Trial({"x": 0.9}, 0.0)]
        trials += [Trial({"x": v}, -np.inf) for v in (0.25, 0.3, 0.35)]

        proposed = _propose_ei(trials, SPACE_X, np.random.default_rng(0))

        assert not 0.2 <= proposed["x"] <= 0.4


# ------------------------------------------------------------------ SR-6 · SR-7 입력 검증


class TestSearchInputs:
    @pytest.mark.parametrize("method", ["random", "bayesian"])
    def test_zero_trials_is_rejected(self, method: str) -> None:
        """SR-6: n_trials=0 이 `max() arg is an empty sequence` 로 터졌다."""
        with pytest.raises(ValueError, match="1 이상"):
            search(lambda p: p["x"], SPACE_X, method=method, n_trials=0)

    def test_grid_values_are_python_scalars(self) -> None:
        """SR-7: int 축 값이 np.int64, float 축이 np.float64 였다."""
        combos = grid_params({"n": ("int", 10, 50), "w": ("float", 0.0, 1.0)}, steps=3)

        assert all(type(c["n"]) is int for c in combos)
        assert all(type(c["w"]) is float for c in combos)

    def test_grid_rejects_unknown_kind(self) -> None:
        """SR-7: 오타 kind 를 cat 으로 읽어 grid 에서만 조용히 다르게 해석했다."""
        with pytest.raises(ValueError, match="알 수 없는 파라미터 유형"):
            grid_params({"mode": ("catt", ["fast", "slow"])})

    def test_grid_rejects_zero_steps(self) -> None:
        with pytest.raises(ValueError, match="1 이상"):
            grid_params(SPACE_X, steps=0)


# ------------------------------------------------------------------ A 1-20 · WF-7 폴드 분할


class TestFolds:
    def test_fractional_min_train_years_is_not_truncated(self) -> None:
        """A 1-20: 1.5년이 `int()` 로 1년이 됐다."""
        folds = walk_forward_folds(CAL, min_train_years=1.5)

        assert folds[0].test_start == CAL[0] + pd.DateOffset(months=18)

    def test_fractional_train_window_is_not_truncated(self) -> None:
        folds = walk_forward_folds(CAL, min_train_years=3, train_window_years=1.5)

        last = folds[-1]
        assert last.train_start == last.train_end - pd.DateOffset(months=18)

    def test_integer_years_are_unchanged(self) -> None:
        folds = walk_forward_folds(CAL, min_train_years=5)

        assert folds[0].test_start == CAL[0] + pd.DateOffset(years=5)

    @pytest.mark.parametrize(
        ("kwargs", "message"),
        [
            ({"min_train_years": 1.3}, "나눠떨어지지"),
            ({"min_train_years": 0}, "양수"),
            ({"min_train_years": 3, "train_window_years": 2.7}, "나눠떨어지지"),
            ({"min_train_years": 3, "test_months": 0}, "1 이상"),
        ],
    )
    def test_invalid_lengths_are_rejected(self, kwargs: dict, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            walk_forward_folds(CAL, **kwargs)

    def test_dropped_tail_is_logged(self, caplog: pytest.LogCaptureFixture) -> None:
        """WF-7: 60일 미만 꼬리가 OOS 에서 로그 없이 빠졌다."""
        cal = pd.date_range("2010-01-01", "2016-02-15", freq="B")

        with caplog.at_level(logging.WARNING, logger=WF_LOGGER):
            folds = walk_forward_folds(cal, min_train_years=3)

        assert folds[-1].test_end == pd.Timestamp("2016-01-01")
        assert any("마지막 검증 꼬리" in r.getMessage() for r in caplog.records)


# ------------------------------------------------------------------ A 1-6 잔여 · WF-2 폴드 중단


class TestNoFiniteTrialInFold:
    def test_fold_stops_before_test_window(self) -> None:
        """WF-2: 전 시도가 −inf 여도 첫 시도로 test 를 돌리고 성공 로그를 남겼다."""
        starts: list[pd.Timestamp] = []

        def too_short(params: dict, start: pd.Timestamp, end: pd.Timestamp) -> pd.Series:
            starts.append(start)
            days = pd.date_range(start, periods=20, freq="B")  # 목적함수 최소 관측 60 미만
            return pd.Series(np.linspace(-0.01, 0.01, 20), index=days)

        with pytest.raises(RuntimeError, match="폴드 1/.*유한한 목적값을 낸 시도가 없습니다"):
            run_walk_forward(too_short, SPACE_X, CAL, method="random", n_trials_per_fold=4)

        assert set(starts) == {CAL[0]}  # test 구간은 한 번도 안 돌았다


# ------------------------------------------------------------------ WF-5 페이지 크기


def test_rss_uses_os_page_size(monkeypatch: pytest.MonkeyPatch) -> None:
    """WF-5: 4096 을 박아 둬 16KB·64KB 페이지 커널에서 RSS 를 작게 보고했다."""
    monkeypatch.setattr(wf, "open", lambda *a, **k: io.StringIO("100 7 3 0 0 0 0\n"), raising=False)
    monkeypatch.setattr(wf.os, "sysconf", lambda name: 65536, raising=False)

    assert wf._rss_gb() == pytest.approx(7 * 65536 / 1024**3)


# ------------------------------------------------------------------ WF-9 train_end 전달


class TestTrainEndPassing:
    def _run(self, evaluate: Any, **kwargs: Any) -> None:
        run_walk_forward(
            evaluate,
            SPACE_CAT,
            CAL,
            method="grid",
            n_trials_per_fold=3,
            min_train_years=5,
            **kwargs,
        )

    def test_kwargs_evaluator_receives_train_end(self) -> None:
        """WF-9: 이름으로만 판정해 `**kwargs` 평가기가 train_end 를 못 받았다."""
        received: list[Any] = []

        def evaluate(params: dict, start: pd.Timestamp, end: pd.Timestamp, **kw: Any) -> pd.Series:
            received.append(kw.get("train_end"))
            return _noisy(params, start, end)

        self._run(evaluate)

        assert received
        assert all(isinstance(t, pd.Timestamp) for t in received)

    def test_explicit_flag_wins(self) -> None:
        received: list[Any] = []

        def evaluate(
            params: dict, start: pd.Timestamp, end: pd.Timestamp, train_end: Any = None
        ) -> pd.Series:
            received.append(train_end)
            return _noisy(params, start, end)

        self._run(evaluate, pass_train_end=False)

        assert received
        assert all(t is None for t in received)

    def test_uninspectable_evaluator_requires_flag(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def no_signature(obj: Any) -> inspect.Signature:
            raise ValueError("no signature found")

        stub = types.SimpleNamespace(signature=no_signature, Parameter=inspect.Parameter)
        monkeypatch.setattr(wf, "inspect", stub)

        with pytest.raises(TypeError, match="pass_train_end"):
            self._run(_noisy)


# ------------------------------------------------------------------ WF-10 DSR 분산 0


def test_zero_trial_variance_is_warned(caplog: pytest.LogCaptureFixture) -> None:
    """WF-10: 목적값이 전부 같으면 sr_var=0 → 디플레이션이 경고 없이 사라졌다."""
    rng = np.random.default_rng(3)
    returns = pd.Series(
        rng.normal(0.0008, 0.01, 500), index=pd.date_range("2015-01-01", periods=500, freq="B")
    )
    trials = [Trial(params={"n": i}, objective=0.5) for i in range(4)]
    fold = Fold(*pd.to_datetime(["2015-01-01", "2016-01-01", "2016-02-01", "2016-12-31"]))
    result = WalkForwardResult(
        oos_returns=returns,
        folds=[fold],
        params_per_fold=[{"n": 0}],
        searches=[SearchResult(best_params={"n": 0}, best_objective=0.5, trials=trials)],
    )

    with caplog.at_level(logging.WARNING, logger=WF_LOGGER):
        result.deflated_sharpe()

    assert any("분산이 0" in r.getMessage() for r in caplog.records)


# ------------------------------------------------------------------ WF-11 Calmar 의 MDD 규약


class TestCalmarConvention:
    """`05-math-spec.md` §5 지표 규약 — 원금 E₀ = 1 기준 MDD, 전손은 −1."""

    IDX = pd.date_range("2020-01-01", periods=100, freq="B")

    def test_first_day_loss_counts_in_drawdown(self) -> None:
        """WF-11: 첫날 손실이 자기 자신의 고점이 되어 MDD 에서 빠졌다 (1bp 하한 → −150)."""
        r = pd.Series(0.001, index=self.IDX)
        r.iloc[0] = -0.10
        cagr = (0.9 * 1.001**99) ** (252 / 100) - 1.0

        assert annualized_calmar(r) == pytest.approx(cagr / 0.10)

    def test_total_loss_is_minus_one(self) -> None:
        """WF-11: 음수 자산의 분수 거듭제곱이 복소수가 되어 TypeError 가 났다."""
        r = pd.Series(0.001, index=self.IDX)
        r.iloc[50] = -1.5

        assert annualized_calmar(r) == -1.0

    def test_no_drawdown_keeps_search_floor(self) -> None:
        r = pd.Series(0.0005, index=self.IDX)
        cagr = 1.0005**252 - 1.0

        assert annualized_calmar(r) == pytest.approx(cagr / 1e-4)


# ------------------------------------------------------------------ WF-12 앙상블 파라미터 표


class TestEnsembleStability:
    def test_table_lists_every_tested_member(self) -> None:
        """WF-12: ensemble_k>1 인데 표가 폴드별 best 하나만 보였다 (관문 ③ 의 판정 대상 불일치)."""
        result = run_walk_forward(
            _noisy,
            SPACE_CAT,
            CAL,
            method="grid",
            n_trials_per_fold=3,
            min_train_years=3,
            ensemble_k=2,
        )

        table = result.param_stability()

        assert list(table.index.names) == ["fold", "rank"]
        assert len(table) == 2 * len(result.folds)
        assert table.loc[0]["n"].tolist() == [p["n"] for p in result.test_params_per_fold[0]]

    def test_single_member_keeps_fold_index(self) -> None:
        result = run_walk_forward(
            _noisy, SPACE_CAT, CAL, method="grid", n_trials_per_fold=3, min_train_years=3
        )

        table = result.param_stability()

        assert list(table.index) == list(range(len(result.folds)))
        assert table["n"].tolist() == [p["n"] for p in result.params_per_fold]
