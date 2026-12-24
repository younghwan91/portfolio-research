"""Packaging metadata and release workflow checks for the PyPI release (#99, decision D2).

The distribution is published as `portfolio-research`; the import path `opt_portfolio` and the
console scripts stay as they are. Trusted publishing ties PyPI to this repo, the workflow file
name and the environment names, so a rename of any of them silently breaks the next release —
these tests make the rename visible in CI first.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - 3.10 only
    tomllib = pytest.importorskip("tomli")

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parent.parent
REPO_URL = "https://github.com/younghwan91/portfolio-research"


def _project() -> dict[str, Any]:
    with (ROOT / "pyproject.toml").open("rb") as f:
        project: dict[str, Any] = tomllib.load(f)["project"]
    return project


def _release() -> dict[str, Any]:
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    workflow: dict[str, Any] = yaml.safe_load(text)
    return workflow


def test_distribution_name_is_portfolio_research() -> None:
    assert _project()["name"] == "portfolio-research"


def test_console_scripts_keep_their_names() -> None:
    assert set(_project()["scripts"]) == {"opt-factor", "opt-factor-tui", "opt-portfolio"}


def test_project_urls_are_real() -> None:
    urls = _project()["urls"]
    assert {"Homepage", "Documentation", "Repository", "Issues"} <= set(urls)
    for key, url in urls.items():
        assert url.startswith(REPO_URL), f"{key} points outside the repo: {url}"


def test_author_is_not_a_placeholder() -> None:
    names = [a.get("name", "") for a in _project()["authors"]]
    assert names
    assert "Portfolio Management Team" not in names


def test_release_grants_id_token_only_to_publish_jobs() -> None:
    workflow = _release()
    assert workflow["permissions"] == {"contents": "read"}
    with_token = {
        name
        for name, job in workflow["jobs"].items()
        if job.get("permissions", {}).get("id-token") == "write"
    }
    assert with_token == {"publish-testpypi", "publish-pypi"}


def test_release_environments_match_trusted_publishers() -> None:
    # pypi.org / test.pypi.org trusted publishers are registered with these environment names.
    jobs = _release()["jobs"]
    assert jobs["publish-testpypi"]["environment"]["name"] == "testpypi"
    assert jobs["publish-pypi"]["environment"]["name"] == "pypi"


def test_release_runs_testpypi_before_pypi() -> None:
    jobs = _release()["jobs"]

    def needs(job: str) -> set[str]:
        raw = jobs[job].get("needs", [])
        direct = {raw} if isinstance(raw, str) else set(raw)
        return direct | {n for d in direct for n in needs(d)}

    assert {"build", "publish-testpypi", "verify-testpypi"} <= needs("publish-pypi")
    assert "publish-pypi" in needs("verify-pypi")
    assert "verify-pypi" in needs("github-release")


@pytest.mark.parametrize("readme", ["README.md", "README.ko.md"])
def test_readme_install_line_uses_distribution_name(readme: str) -> None:
    text = (ROOT / readme).read_text(encoding="utf-8")
    assert "uv tool install portfolio-research" in text
    assert "uvx --from portfolio-research opt-factor" in text
