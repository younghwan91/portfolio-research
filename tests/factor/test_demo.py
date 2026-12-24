"""`opt-factor demo` — 키 없이 합성 데이터로 끝까지 돌고 리포트를 쓴다 (#98 P0)."""

from __future__ import annotations

from pathlib import Path

import pytest

from opt_portfolio.factor import cli
from opt_portfolio.factor.demo import SYNTHETIC_BANNER


def test_demo_runs_end_to_end_and_writes_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["demo", "--out", str(tmp_path), "--trials", "2"]) == 0
    out = capsys.readouterr().out

    report = tmp_path / "tearsheet.html"
    assert report.exists()
    assert report.stat().st_size > 0
    # 합성 수치가 실제 성과로 오인되지 않게 — 출력과 리포트 첫머리 모두 (CLAUDE.md §1-b)
    assert out.count(SYNTHETIC_BANNER) >= 2
    html = report.read_text(encoding="utf-8")
    assert f"<title>{SYNTHETIC_BANNER}" in html
    assert (tmp_path / "oos_returns.json").exists()
    assert "Deflated Sharpe" in out


def test_demo_is_rerunnable_in_same_dir(tmp_path: Path) -> None:
    """두 번째 실행이 옛 스토어에 중복 적재하지 않는다 — 매번 새로 만든다."""
    assert cli.main(["demo", "--out", str(tmp_path), "--trials", "1"]) == 0
    assert cli.main(["demo", "--out", str(tmp_path), "--trials", "1"]) == 0


def test_missing_store_points_to_demo(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="opt-factor demo"):
        cli.main(["status", "--store", str(tmp_path / "nope.duckdb")])


def test_cli_switches_non_utf8_stdout_to_utf8(monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows 파이프(cp1252)에서 한글 출력이 UnicodeEncodeError 로 죽지 않게."""
    import io
    import sys

    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", stream)
    cli._utf8_stdio()
    print("합성 데이터 ⚠️")
    stream.flush()
    assert "합성 데이터".encode() in raw.getvalue()
