"""`scripts/factor_lab.py` 가 CLI 와 같은 유니버스 파일을 읽는다."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import factor_lab  # noqa: E402


def test_comma_separated_universe_is_read_whole(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """공백으로만 나누던 때는 `A, B, C` 줄에서 마지막 종목만 남았다."""
    universe = tmp_path / "u.txt"
    universe.write_text("AAA, BBB, CCC\nDDD,EEE\n", encoding="utf-8")

    args = ["--store", str(tmp_path / "none"), "--tickers-file", str(universe), "--factors", "PER"]
    with pytest.raises(SystemExit, match="스토어가 없습니다"):  # 유니버스를 읽은 뒤에 멈춘다
        factor_lab.main(args)

    assert "5종목" in capsys.readouterr().out
