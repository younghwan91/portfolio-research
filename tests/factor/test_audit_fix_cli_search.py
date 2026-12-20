"""
감사 지적 1-5·1-6 회귀 테스트.

- 1-5: `opt-factor report` 서브파서에 `--tickers-file` 이 없어 공용 `_pipeline(args)` 이
  항상 AttributeError 로 죽었다. 모든 서브커맨드에 대해 "핸들러가 읽는 `args.<속성>` 을
  서브파서가 정의하는가"를 파싱만으로 검사한다 (스토어·네트워크 없음).
- 1-6: 탐색기가 모든 예외를 로그 없이 -inf 로 삼켜, 전 시도가 실패해도 첫 랜덤 시도로
  검증 구간을 돌렸다. 잔여(SR-2·WF-2): 예외 + 정상 −inf 혼합이나 전부 정상 −inf 여도
  유한한 시도가 없으면 멈춘다.
"""

from __future__ import annotations

import argparse
import ast
import inspect
import itertools
import logging
import textwrap
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest

from opt_portfolio.factor import cli
from opt_portfolio.factor.optimize.search import search

# ------------------------------------------------------------------ 1-5. CLI 인자 정합성

#: 서브커맨드별 최소 유효 argv — 새 서브커맨드를 추가하면 여기도 채워야 한다
#: (test_table_covers_every_subcommand 가 강제한다).
MINIMAL_ARGV: dict[str, list[str]] = {
    "demo": [],
    "factors": [],
    "status": ["--store", "s.duckdb"],
    "ingest": ["--store", "s.duckdb", "--provider", "csv"],
    "validate": ["--store", "s.duckdb", "--config", "c.json"],
    "backtest": ["--store", "s.duckdb", "--config", "c.json"],
    "holdings": ["--store", "s.duckdb", "--config", "c.json"],
    "report": ["--store", "s.duckdb", "--config", "c.json"],
    "pbo": ["--store", "s.duckdb", "--config", "c.json", "--space", "sp.json"],
    "optimize": ["--store", "s.duckdb", "--config", "c.json", "--space", "sp.json"],
}

#: `_pipeline(args)` 를 타는 서브커맨드 — 전부 `--tickers-file` 을 정의해야 한다.
PIPELINE_COMMANDS = ("validate", "backtest", "holdings", "report", "pbo", "optimize")


def _subcommands(parser: argparse.ArgumentParser) -> set[str]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return set(action.choices)
    raise AssertionError("서브파서가 없습니다")


def _args_read_by(fn: Callable[..., Any], seen: set[str] | None = None) -> set[str]:
    """
    fn 이 읽는 `args.<속성>` 이름 — `args` 를 넘겨받는 cli 모듈 내부 함수까지 따라간다.

    `_pipeline(args)`·`_ingest_csv(store, args)` 처럼 Namespace 를 통째로 넘기는 헬퍼가
    읽는 속성도 그 서브커맨드의 요구 사항이다.
    """
    seen = set() if seen is None else seen
    seen.add(fn.__name__)
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    attrs: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "args"
        ):
            attrs.add(node.attr)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            callee = getattr(cli, node.func.id, None)
            passes_args = any(isinstance(a, ast.Name) and a.id == "args" for a in node.args)
            if (
                passes_args
                and inspect.isfunction(callee)
                and callee.__module__ == cli.__name__
                and callee.__name__ not in seen
            ):
                attrs |= _args_read_by(callee, seen)
    return attrs


class TestCliArgsContract:
    def test_table_covers_every_subcommand(self) -> None:
        assert _subcommands(cli._build_parser()) == set(MINIMAL_ARGV)

    @pytest.mark.parametrize("command", sorted(MINIMAL_ARGV))
    def test_minimal_argv_parses(self, command: str) -> None:
        ns = cli._build_parser().parse_args([command, *MINIMAL_ARGV[command]])
        assert ns.command == command
        assert callable(ns.fn)

    @pytest.mark.parametrize("command", PIPELINE_COMMANDS)
    def test_pipeline_commands_define_tickers_file(self, command: str) -> None:
        ns = cli._build_parser().parse_args([command, *MINIMAL_ARGV[command]])
        assert hasattr(ns, "tickers_file")
        assert ns.tickers_file is None

    @pytest.mark.parametrize("command", sorted(MINIMAL_ARGV))
    def test_every_attr_read_by_handler_is_defined(self, command: str) -> None:
        ns = cli._build_parser().parse_args([command, *MINIMAL_ARGV[command]])
        missing = sorted(a for a in _args_read_by(ns.fn) if not hasattr(ns, a))
        assert not missing, f"{command}: 서브파서에 없는 args 속성 {missing}"

    def test_walker_follows_helpers(self) -> None:
        """검사기가 헬퍼를 못 따라가면 위 테스트가 조용히 공허해진다."""
        assert "tickers_file" in _args_read_by(cli.cmd_report)  # _pipeline 경유
        assert "kind" in _args_read_by(cli.cmd_ingest)  # _ingest_csv 경유
        assert "universe" in _args_read_by(cli.cmd_ingest)  # _resolve_universe 경유

    def test_report_accepts_tickers_file(self) -> None:
        ns = cli._build_parser().parse_args(
            ["report", *MINIMAL_ARGV["report"], "--tickers-file", "u.txt"]
        )
        assert ns.tickers_file == "u.txt"


# ------------------------------------------------------------------ 1-6. 탐색 실패 처리

SPACE = {"x": ("float", 0.0, 1.0)}
METHODS = ("grid", "random", "bayesian")
SEARCH_LOGGER = "opt_portfolio.factor.optimize.search"


def _search(evaluate: Callable[[dict], float], method: str) -> Any:
    return search(evaluate, SPACE, method=method, n_trials=12, grid_steps=4, seed=0)


class TestSearchFailures:
    @pytest.mark.parametrize("method", METHODS)
    def test_partial_failures_logged_and_best_is_finite(
        self, method: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        # 파라미터가 아니라 호출 순서로 실패시킨다 — 시드·공간과 무관하게 절반은 성공한다.
        calls = itertools.count()

        def flaky(p: dict) -> float:
            if next(calls) % 2 == 0:
                raise ValueError("boom")
            return float(p["x"])

        with caplog.at_level(logging.WARNING, logger=SEARCH_LOGGER):
            result = _search(flaky, method)

        objs = result.objectives()
        assert np.isneginf(objs).any()
        assert np.isfinite(result.best_objective)
        assert result.best_objective == objs[np.isfinite(objs)].max()

        records = [r for r in caplog.records if r.name == SEARCH_LOGGER]
        per_trial = [r for r in records if "시도가 예외로 실패" in r.getMessage()]
        assert len(per_trial) == int(np.isneginf(objs).sum())
        assert all("ValueError('boom')" in r.getMessage() for r in per_trial)
        assert all("'x'" in r.getMessage() for r in per_trial)  # params 가 로그에 남는다
        assert sum(1 for r in per_trial if r.exc_info) == 1  # 트레이스백은 첫 실패만
        assert any("개가 예외로 실패" in r.getMessage() for r in records)  # 요약

    @pytest.mark.parametrize("method", METHODS)
    def test_all_trials_raise_is_runtime_error(self, method: str) -> None:
        def broken(p: dict) -> float:
            raise ValueError("boom")

        with pytest.raises(RuntimeError, match="모든 시도가 예외로 실패") as info:
            _search(broken, method)
        assert "ValueError('boom')" in str(info.value)

    @pytest.mark.parametrize("method", METHODS)
    def test_memory_error_propagates(self, method: str) -> None:
        calls = itertools.count()

        def oom(p: dict) -> float:
            next(calls)
            raise MemoryError

        with pytest.raises(MemoryError):
            _search(oom, method)
        assert next(calls) == 1  # 첫 시도에서 바로 멈췄다

    # A 1-6 잔여 · SR-2 · WF-2: 예전 테스트
    # (test_all_neg_inf_without_exception_keeps_old_behaviour)는 전부 −inf/NaN 인 탐색이 첫 시도를 best 로 내놓고 로그 없이 끝나는 동작을 고정했다. 그 best 로
    # walk-forward 가 검증 구간을 돌았다 — 임의 파라미터의 성과가 공식 OOS 에 섞이는 조용한 실패다.
    # 정상 −inf 는 여전히 '예외'로 세지 않지만, 유한한 시도가 하나도 없으면 멈춘다.
    @pytest.mark.parametrize("method", METHODS)
    def test_all_neg_inf_without_exception_is_runtime_error(self, method: str) -> None:
        """관측 부족으로 전 시도가 정상 −inf/NaN 이면 '최적' 이 없다 — 진행하지 않는다."""
        calls = itertools.count()

        def short_sample(p: dict) -> float:
            return -np.inf if next(calls) % 2 == 0 else float("nan")

        with pytest.raises(RuntimeError, match="유한한 목적값을 낸 시도가 없습니다") as info:
            _search(short_sample, method)
        assert "예외 0" in str(info.value)

    @pytest.mark.parametrize("method", METHODS)
    def test_exceptions_mixed_with_neg_inf_is_runtime_error(self, method: str) -> None:
        """예외 + 정상 −inf 혼합은 '전부 예외' 판정을 빠져나갔다 — 유한 시도 0 으로 잡는다."""
        calls = itertools.count()

        def broken_or_short(p: dict) -> float:
            if next(calls) % 2 == 0:
                raise ValueError("boom")
            return -np.inf

        with pytest.raises(RuntimeError, match="유한한 목적값을 낸 시도가 없습니다") as info:
            _search(broken_or_short, method)
        assert "비유한 반환" in str(info.value)
        assert "ValueError('boom')" in str(info.value)

    @pytest.mark.parametrize("method", METHODS)
    def test_partial_neg_inf_is_logged(self, method: str, caplog: pytest.LogCaptureFixture) -> None:
        """일부 시도의 정상 −inf 도 요청보다 적게 받은 것이다 — 요약 경고를 남긴다 (§1)."""
        calls = itertools.count()

        def half_short(p: dict) -> float:
            return -np.inf if next(calls) % 2 == 0 else float(p["x"])

        with caplog.at_level(logging.WARNING, logger=SEARCH_LOGGER):
            result = _search(half_short, method)

        assert np.isfinite(result.best_objective)
        assert any(
            "비유한 목적값" in r.getMessage() for r in caplog.records if r.name == SEARCH_LOGGER
        )
