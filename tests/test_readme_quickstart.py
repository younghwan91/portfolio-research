"""README Quick start 블록 추출 — 첫 사용자 CI 잡의 입력이 깨지지 않게 (#98 P0)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[1]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "readme_quickstart", REPO / "scripts" / "readme_quickstart.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


qs = _load()


@pytest.mark.parametrize("name", ["README.md", "README.ko.md"])
def test_readme_quickstart_runs_demo_without_clone(name: str) -> None:
    block = qs.extract((REPO / name).read_text(encoding="utf-8"))
    assert f"uvx --from {qs.REPO_URL} opt-factor demo" in block
    assert "git clone" not in block  # 클론 없는 경로 — 개발자용은 블록 밖
    assert "make " not in block


def test_both_readmes_share_the_same_block() -> None:
    """CI 는 README.md 만 돌린다 — 한국어판 블록이 갈라지면 시험되지 않은 명령이 된다."""
    en = qs.extract((REPO / "README.md").read_text(encoding="utf-8"))
    ko = qs.extract((REPO / "README.ko.md").read_text(encoding="utf-8"))
    assert en == ko


def test_localize_points_at_checkout(tmp_path: Path) -> None:
    block = qs.localize(f"uvx --from {qs.REPO_URL} opt-factor demo\n", tmp_path)
    assert block == f"uvx --from {tmp_path.resolve().as_posix()} opt-factor demo\n"
    assert "\\" not in block


@pytest.mark.parametrize(
    "readme",
    [
        "no markers",
        f"{qs.START}\ntext only\n{qs.END}",
        f"{qs.START}\n```bash\n```\n{qs.END}",
        f"{qs.START}\n{qs.START}\n```bash\nx\n```\n{qs.END}",
    ],
)
def test_extract_rejects_missing_or_empty_block(readme: str) -> None:
    with pytest.raises(ValueError, match="표식이|bash 블록이"):
        qs.extract(readme)


def test_localize_requires_repo_url(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="로컬 체크아웃"):
        qs.localize("opt-factor demo\n", tmp_path)


def test_main_writes_strict_shell(capsys: pytest.CaptureFixture[str]) -> None:
    assert qs.main([str(REPO / "README.md"), "--local", str(REPO)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("set -eux\n")
    assert f"uvx --from {REPO.resolve().as_posix()} opt-factor demo" in out
