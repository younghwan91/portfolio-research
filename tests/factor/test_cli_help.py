"""`opt-factor --help` — 서브커맨드마다 한 줄 help, 예시 블록은 줄바꿈 그대로 (#98 P0)."""

from __future__ import annotations

import argparse

import pytest

from opt_portfolio.factor import cli


def _subparsers(parser: argparse.ArgumentParser) -> argparse._SubParsersAction:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action
    raise AssertionError("서브파서가 없습니다")


def test_every_subcommand_has_one_line_help() -> None:
    sub = _subparsers(cli._build_parser())
    helps = {a.dest: a.help for a in sub._choices_actions}
    assert set(helps) == set(sub.choices), "help 없이 추가된 서브커맨드가 있다"
    for name, text in helps.items():
        assert text and text.strip(), f"{name}: help 가 비었다"
        assert "\n" not in text, f"{name}: help 는 한 줄이어야 한다"


@pytest.mark.parametrize("command", sorted(_subparsers(cli._build_parser()).choices))
def test_subcommand_help_has_description(command: str) -> None:
    sub = _subparsers(cli._build_parser())
    assert sub.choices[command].description


def test_top_level_help_keeps_example_layout(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    # RawDescriptionHelpFormatter — 예시 JSON 의 들여쓴 줄이 살아 있어야 한다
    assert '\n      "factors": [' in out
