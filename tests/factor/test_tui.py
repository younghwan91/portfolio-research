"""
운용 화면 — 계산을 스스로 하지 않고 기존 경로에 위임하는지 본다.

화면이 자체 로직을 갖는 순간 백테스트와 실전이 갈라진다. 그래서 테스트도
"무엇을 계산하는가"가 아니라 **"어디로 위임하는가"**를 검사한다.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from opt_portfolio.factor.tui import (
    CONFIG_DIR_ENV,
    Session,
    _describe,
    main,
    resolve_config_dir,
    run,
)


class TestStrategySummary:
    def test_describes_key_settings(self, tmp_path: Path) -> None:
        path = tmp_path / "strategy_x.json"
        path.write_text(
            json.dumps(
                {
                    "factors": ["A", "B", "C"],
                    "backtest": {"n_stocks": 7, "rebalance": "QE", "weighting": "equal"},
                    "timing_ma_days": 200,
                }
            ),
            encoding="utf-8",
        )

        text = _describe(path)

        assert "팩터 3개" in text
        assert "7종목" in text
        assert "QE" in text
        assert "타이밍 200일" in text

    def test_unreadable_file_does_not_raise(self, tmp_path: Path) -> None:
        path = tmp_path / "broken.json"
        path.write_text("{not json", encoding="utf-8")

        assert "읽을 수 없음" in _describe(path)


class TestMenuLoop:
    def test_quit_exits_cleanly(self, monkeypatch, capsys) -> None:
        monkeypatch.setattr("builtins.input", lambda *_: "0")

        assert run(Session("s.duckdb", "c.json")) == 0
        assert "종료" in capsys.readouterr().out

    def test_unknown_choice_does_not_crash(self, monkeypatch, capsys) -> None:
        answers = iter(["99", "0"])
        monkeypatch.setattr("builtins.input", lambda *_: next(answers))

        assert run(Session("s.duckdb", "c.json")) == 0
        assert "메뉴에 없는" in capsys.readouterr().out

    def test_failure_in_action_keeps_menu_alive(self, monkeypatch, capsys) -> None:
        """한 번의 실패로 화면이 죽으면 매달 쓰는 도구가 될 수 없다."""
        answers = iter(["4", "0"])
        monkeypatch.setattr("builtins.input", lambda *_: next(answers))

        assert run(Session("없는파일.duckdb", "c.json")) == 0
        out = capsys.readouterr().out
        assert "오류" in out or "스토어가 없습니다" in out

    def test_interrupt_returns_130(self, monkeypatch) -> None:
        def boom(*_: object) -> str:
            raise KeyboardInterrupt

        monkeypatch.setattr("builtins.input", boom)

        assert run(Session("s.duckdb", "c.json")) == 130


class TestDelegation:
    # 가짜 핸들러는 `cache=` 키워드를 받는다 — 화면은 세션 패널 캐시를 넘긴다 (TUI-4).

    def test_holdings_menu_calls_cmd_holdings(self, monkeypatch) -> None:
        """화면은 계산하지 않는다 — cmd_holdings 에 그대로 넘긴다."""
        seen: dict = {}

        def fake(args, **_: object) -> int:
            seen.update(vars(args))
            return 0

        monkeypatch.setattr("opt_portfolio.factor.cli.cmd_holdings", fake)
        answers = iter(["1", "0"])
        monkeypatch.setattr("builtins.input", lambda *_: next(answers))

        run(Session("my.duckdb", "my.json", "uni.txt"))

        assert seen["store"] == "my.duckdb"
        assert seen["config"] == "my.json"
        assert seen["tickers_file"] == "uni.txt"

    def test_rebalance_menu_passes_current_file(self, monkeypatch) -> None:
        seen: dict = {}
        monkeypatch.setattr(
            "opt_portfolio.factor.cli.cmd_holdings",
            lambda args, **_: (seen.update(vars(args)), 0)[1],
        )
        answers = iter(["2", "보유.csv", "0"])
        monkeypatch.setattr("builtins.input", lambda *_: next(answers))

        run(Session("my.duckdb", "my.json"))

        assert seen["current"] == "보유.csv"

    def test_namespace_comes_from_cli_parser(self, monkeypatch) -> None:
        """TUI-8: 손으로 만든 Namespace 는 핸들러가 새 속성을 읽으면 조용히 어긋난다.

        화면이 넘기는 인자는 `opt-factor holdings` 파서가 만든 것과 속성 집합·기본값이 같다.
        """
        from opt_portfolio.factor.cli import _build_parser

        seen: dict = {}
        monkeypatch.setattr(
            "opt_portfolio.factor.cli.cmd_holdings",
            lambda args, **_: (seen.update(vars(args)), 0)[1],
        )
        answers = iter(["1", "0"])
        monkeypatch.setattr("builtins.input", lambda *_: next(answers))

        run(Session("-odd.duckdb", "my.json"))

        expected = vars(_build_parser().parse_args(["holdings", "--store=x", "--config=y"]))
        assert set(seen) == set(expected)
        assert seen["store"] == "-odd.duckdb"  # '-' 로 시작하는 경로도 옵션으로 읽히지 않는다
        assert seen["as_of"] is None
        assert seen["out"] is None

    def test_session_cache_is_shared_across_menus(self, monkeypatch) -> None:
        """TUI-4: 메뉴마다 패널을 다시 만들지 않도록 같은 세션 캐시를 넘긴다."""
        caches: list = []
        monkeypatch.setattr(
            "opt_portfolio.factor.cli.cmd_holdings",
            lambda args, cache=None: (caches.append(cache), 0)[1],
        )
        monkeypatch.setattr(
            "opt_portfolio.factor.cli.cmd_backtest",
            lambda args, cache=None: (caches.append(cache), 0)[1],
        )
        answers = iter(["1", "3", "1", "0"])
        monkeypatch.setattr("builtins.input", lambda *_: next(answers))
        session = Session("my.duckdb", "my.json")

        run(session)

        assert len(caches) == 3
        assert all(c is session.cache for c in caches)


class TestRobustness:
    def test_memory_error_is_not_swallowed(self, monkeypatch) -> None:
        """TUI-3: 메모리가 바닥난 프로세스로 메뉴 루프를 계속 돌리지 않는다."""

        def oom(*_: object, **__: object) -> int:
            raise MemoryError

        monkeypatch.setattr("opt_portfolio.factor.cli.cmd_backtest", oom)
        answers = iter(["3", "0"])
        monkeypatch.setattr("builtins.input", lambda *_: next(answers))

        with pytest.raises(MemoryError):
            run(Session("my.duckdb", "my.json"))

    def test_other_errors_are_logged_with_traceback(self, monkeypatch, caplog) -> None:
        def boom(*_: object, **__: object) -> int:
            raise RuntimeError("계산 실패")

        monkeypatch.setattr("opt_portfolio.factor.cli.cmd_backtest", boom)
        answers = iter(["3", "0"])
        monkeypatch.setattr("builtins.input", lambda *_: next(answers))

        assert run(Session("my.duckdb", "my.json")) == 0
        assert any(r.exc_info for r in caplog.records)

    @pytest.mark.parametrize("payload", [b"[1, 2]", b"\xff\xfe not utf-8", b'{"backtest": 3}'])
    def test_describe_survives_odd_files(self, tmp_path: Path, payload: bytes) -> None:
        """TUI-5: 한 파일의 인코딩·형식 문제가 목록 전체를 막지 않는다."""
        path = tmp_path / "strategy_odd.json"
        path.write_bytes(payload)

        text = _describe(path)

        assert isinstance(text, str)

    def test_main_rejects_missing_config(self, tmp_path: Path) -> None:
        """TUI-6: 잘못된 --config 는 첫 메뉴 동작이 아니라 시작할 때 드러난다."""
        store = tmp_path / "s.duckdb"
        store.write_bytes(b"")

        with pytest.raises(SystemExit, match="전략 설정이 없습니다"):
            main(["--store", str(store), "--config", str(tmp_path / "없음.json")])


class TestConfigDir:
    """TUI-7: 전략 목록 디렉터리가 소스 트리 배치(`parents[3]`)에 묶이지 않는다."""

    def test_override_wins(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.setenv(CONFIG_DIR_ENV, str(tmp_path / "env"))

        assert resolve_config_dir("a/b.json", str(tmp_path / "arg")) == tmp_path / "arg"

    def test_env_then_config_parent(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.setenv(CONFIG_DIR_ENV, str(tmp_path / "env"))
        assert resolve_config_dir(str(tmp_path / "c.json")) == tmp_path / "env"

        monkeypatch.delenv(CONFIG_DIR_ENV)
        assert resolve_config_dir(str(tmp_path / "c.json")) == tmp_path.resolve()


@pytest.mark.parametrize("choice", ["1", "3", "4"])
def test_every_action_is_read_only(choice: str, monkeypatch) -> None:
    """되돌릴 수 없는 동작은 없다 — 어떤 메뉴도 주문을 내지 않는다."""
    answers = iter([choice, "0"])
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))

    assert run(Session("없는스토어.duckdb", "없는설정.json")) == 0
