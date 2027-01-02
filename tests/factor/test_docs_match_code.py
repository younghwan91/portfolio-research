"""문서의 명령과 설정 표가 코드와 맞는지."""

from __future__ import annotations

import re
import shlex
from dataclasses import fields
from pathlib import Path

import pytest

from opt_portfolio.factor import cli
from opt_portfolio.factor.backtest.costs import CostModel
from opt_portfolio.factor.backtest.engine import BacktestConfig
from opt_portfolio.factor.pipeline import StrategyConfig
from opt_portfolio.factor.universe.filters import UniverseConfig

ROOT = Path(__file__).resolve().parents[2]
DOCS = (
    "README.md",
    "README.ko.md",
    "ARCHITECTURE.md",
    "docs/guide.md",
    "docs/guide.ko.md",
    "docs/factor-system/04-data-contract.md",
    "configs/README.md",
    "configs/README.en.md",
)


def _commands(text: str) -> list[list[str]]:
    """```bash 블록의 `opt-factor` 명령을 인자 목록으로. 줄 이음은 붙이고 주석은 뗀다."""
    found = []
    for block in re.findall(r"```(?:bash|sh)\n(.*?)```", text, re.DOTALL):
        for line in block.replace("\\\n", " ").splitlines():
            line = re.sub(r"\$\(date[^)]*\)", "2026-01-02", line)
            words = shlex.split(line, comments=True)
            if "opt-factor" in words:
                found.append(words[words.index("opt-factor") + 1 :])
    return found


@pytest.mark.parametrize("doc", DOCS)
def test_documented_commands_parse(doc: str) -> None:
    commands = _commands((ROOT / doc).read_text(encoding="utf-8"))
    if doc != "ARCHITECTURE.md":
        assert commands, "명령을 하나도 못 찾았다 — 검사가 비었다"
    for argv in commands:
        if "--help" in argv:
            continue
        try:
            cli._build_parser().parse_args(argv)
        except SystemExit:
            pytest.fail(f"{doc}: opt-factor {shlex.join(argv)}")


@pytest.mark.parametrize("doc", DOCS)
def test_full_ingest_recipes_keep_delisted_names_and_the_default_universe(doc: str) -> None:
    """전체 적재 안내에는 `--universe store` 와 기본 유니버스가 쓰는 `sp500` 이 있어야 한다."""
    for argv in _commands((ROOT / doc).read_text(encoding="utf-8")):
        partial = {"--tickers", "--tickers-file", "--since"} & set(argv)
        if argv[:1] == ["ingest"] and "sharadar" in argv and "--tables" in argv and not partial:
            assert "--universe store" in " ".join(argv), shlex.join(argv)
            assert "sp500" in argv[argv.index("--tables") + 1].split(","), shlex.join(argv)


@pytest.mark.parametrize("schema", [StrategyConfig, UniverseConfig, BacktestConfig, CostModel])
def test_architecture_lists_every_config_key(schema: type) -> None:
    text = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    missing = [f.name for f in fields(schema) if not re.search(rf"`(cost\.)?{f.name}\b", text)]
    assert not missing, f"ARCHITECTURE.md §6 에 없는 {schema.__name__} 키: {missing}"
