"""`notebooks/explore_results.ipynb` — 커밋된 results/oos/ 만으로 끝까지 돈다 (#98 P0).

노트북은 CI 에서 jupyter 없이 코드 셀을 차례로 exec 한다. 산출물 형식이나 import 경로가
바뀌어 노트북이 깨지면 여기서 잡힌다 (README 의 Colab 배지가 죽은 링크가 되지 않게).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import matplotlib
import pytest

REPO = Path(__file__).resolve().parents[1]
NOTEBOOK = REPO / "notebooks" / "explore_results.ipynb"


def _code_cells() -> list[str]:
    nb = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    return ["".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code"]


def test_notebook_has_no_committed_outputs() -> None:
    nb = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    for cell in nb["cells"]:
        if cell["cell_type"] == "code":
            assert cell["outputs"] == []
            assert cell["execution_count"] is None


def test_notebook_reads_only_results_oos() -> None:
    source = "\n".join(_code_cells())
    # 데이터 경로는 results/oos 하나뿐 — 스토어·벤더 원본·키를 읽지 않는다
    assert '"results" / "oos"' in source
    assert not re.search(r"duckdb|sharadar|API_KEY|\.env|results\" / \"(?!oos)", source)


def test_notebook_runs_end_to_end(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    matplotlib.use("Agg")
    monkeypatch.chdir(REPO)
    namespace: dict[str, object] = {"__name__": "__main__"}
    for source in _code_cells():
        exec(compile(source, str(NOTEBOOK), "exec"), namespace)  # noqa: S102
    out = capsys.readouterr().out
    assert "PBO (monthly, S=16) =" in out
    assert "DSR E-plan 15bps (n_trials=" in out
    assert namespace["REPO"] == REPO
