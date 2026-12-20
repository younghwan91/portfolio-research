"""Repo hygiene checks that keep the G-repo audit rows (A 3-5, A 3-6, 3-C) from coming back.

Each of these was fixed once in #103 by hand. Nothing stopped them from drifting again: a new
workflow could gate on `github.actor`, a `.gitignore` cleanup could drop a vendor-data pattern,
a new factor module could go unlisted in the overview tree, and the guide could fall behind the
Makefile. These tests read the files as text, so they run without network or git.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))


# --- A 3-6: .gitignore ---------------------------------------------------------------------

# Vendor data (DuckDB WAL, parquet, sqlite) and credentials. The repo is public and Sharadar
# data cannot be redistributed, so losing any of these is a licence leak, not a style issue.
REQUIRED_IGNORES = [
    "*.duckdb",
    "*.wal",
    "*.parquet",
    "*.sqlite",
    "*.zip",
    ".env",
    "*.key",
    "*.pem",
    "credentials*.json",
]


@pytest.mark.parametrize("pattern", REQUIRED_IGNORES)
def test_gitignore_keeps_data_and_secret_patterns(pattern: str) -> None:
    lines = {
        line.strip()
        for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    assert pattern in lines, f".gitignore lost {pattern!r} (audit A 3-6)"
    assert f"!{pattern}" not in lines, f".gitignore re-includes {pattern!r}"


# --- A 3-5: workflows ----------------------------------------------------------------------


def test_workflows_found() -> None:
    assert WORKFLOWS, "no workflow files found — the checks below would pass vacuously"


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda p: p.name)
def test_workflow_has_top_level_permissions(workflow: Path) -> None:
    text = workflow.read_text(encoding="utf-8")
    assert re.search(r"^permissions:", text, re.MULTILINE), (
        f"{workflow.name}: no top-level `permissions:` — the token gets the repo default (A 3-5)"
    )


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda p: p.name)
def test_workflow_actions_are_sha_pinned(workflow: Path) -> None:
    unpinned = [
        ref
        for ref in re.findall(r"^\s*-?\s*uses:\s*(\S+)", workflow.read_text(encoding="utf-8"), re.M)
        if not ref.startswith("./") and not re.search(r"@[0-9a-f]{40}$", ref)
    ]
    assert not unpinned, f"{workflow.name}: actions not pinned to a commit SHA: {unpinned}"


def test_dependabot_auto_merge_gates_on_pr_author() -> None:
    # `github.actor` is whoever triggered this run — a human re-running the job on a Dependabot
    # PR would otherwise be auto-merged under the bot's condition.
    text = (ROOT / ".github" / "workflows" / "dependabot-auto-merge.yml").read_text(
        encoding="utf-8"
    )
    code = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
    assert "github.actor" not in code
    assert "github.event.pull_request.user.login == 'dependabot[bot]'" in code


# --- 3-C: docs/factor-system/00-overview.md §9 ---------------------------------------------

_TREE_ENTRY = re.compile(r"^((?:[│ ]   )*)[├└]── (.+)$")


def _overview_tree_paths() -> set[str]:
    text = (ROOT / "docs" / "factor-system" / "00-overview.md").read_text(encoding="utf-8")
    section = text.split("## 9.", 1)[1].split("\n## ", 1)[0]
    block = section.split("```", 2)[1]
    paths: set[str] = set()
    stack: list[str] = []
    for line in block.splitlines():
        m = _TREE_ENTRY.match(line)
        if not m:
            continue
        depth = len(m.group(1)) // 4
        entry = m.group(2).split("#", 1)[0]
        names = [n.strip() for n in entry.split("·") if n.strip()]
        if not names or names[0].startswith("("):
            continue
        del stack[depth:]
        for name in names:
            paths.add("/".join([*stack, name.rstrip("/")]))
        if names[0].endswith("/"):
            stack.append(names[0].rstrip("/"))
    return paths


def test_overview_tree_matches_factor_package() -> None:
    factor = ROOT / "src" / "opt_portfolio" / "factor"
    actual = {
        "factor/" + p.relative_to(factor).as_posix()
        for p in factor.rglob("*.py")
        if p.name != "__init__.py"
    }
    listed = {p for p in _overview_tree_paths() if p.startswith("factor/") and p.endswith(".py")}
    assert listed - actual == set(), "00-overview §9 lists files that do not exist"
    assert actual - listed == set(), "00-overview §9 leaves out these files"


# --- 3-C: docs/guide.md make typecheck scope -----------------------------------------------


def _makefile_mypy_targets() -> list[str]:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    recipe = makefile.split("\ntypecheck:", 1)[1].split("\n\n", 1)[0]
    targets: list[str] = []
    for line in recipe.splitlines():
        m = re.search(r"mypy\s+(.+)$", line)
        if m:
            targets.extend(m.group(1).split())
    return targets


@pytest.mark.parametrize("guide", ["docs/guide.md", "docs/guide.ko.md"])
def test_guide_typecheck_scope_matches_makefile(guide: str) -> None:
    targets = _makefile_mypy_targets()
    assert targets, "Makefile typecheck recipe has no mypy command"
    lines = [
        line
        for line in (ROOT / guide).read_text(encoding="utf-8").splitlines()
        if line.startswith("make typecheck")
    ]
    assert lines, f"{guide} no longer documents `make typecheck`"
    missing = [t for t in targets if t not in lines[0]]
    assert not missing, f"{guide}: `make typecheck` line leaves out {missing} (Makefile has them)"
