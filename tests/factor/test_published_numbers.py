"""README 와 그림의 수치가 공개한 수익률 파일에서 그대로 나오는지 (네트워크·스토어 없이)."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from opt_portfolio.factor.io_schema import read_oos_returns

ROOT = Path(__file__).resolve().parents[2]
FILES = {
    1: "results/remeasure-2026-12/oos_eplan_pit_15.json",
    2: "results/remeasure-2026-12/oos_eplan_pit_50.json",
    4: "results/oos/oos_lean_timed_train5.json",
}
ROWS = {
    "README.md": ("CAGR", "Max drawdown", "Volatility", "Sharpe"),
    "README.ko.md": ("연평균 수익률", "최대낙폭", "변동성", "Sharpe"),
}


def _stats(returns: pd.Series) -> tuple[float, float, float, float]:
    equity = (1 + returns).cumprod()
    years = len(returns) / 252
    vol = returns.std(ddof=1) * np.sqrt(252)
    drawdown = (equity / equity.cummax().clip(lower=1.0) - 1).min()
    sharpe = (returns.mean() * 252 - 0.05) / vol
    return 100 * (equity.iloc[-1] ** (1 / years) - 1), 100 * drawdown, 100 * vol, sharpe


@pytest.mark.parametrize("column", sorted(FILES))
@pytest.mark.parametrize("readme", sorted(ROWS))
def test_readme_table_matches_results(readme: str, column: int) -> None:
    stats = _stats(read_oos_returns(ROOT / FILES[column]))
    lines = (ROOT / readme).read_text(encoding="utf-8").splitlines()
    for label, value in zip(ROWS[readme], stats, strict=True):
        row = next(line for line in lines if line.startswith(f"| {label}"))
        cell = row.strip("|").split("|")[column].replace("\u2212", "-")
        number = re.search(r"-?\d+\.\d+", cell)
        assert number is not None, row
        digits = len(number.group().split(".")[1])
        assert float(number.group()) == pytest.approx(value, abs=0.6 * 10**-digits), row


def test_risk_return_chart_reads_the_published_files() -> None:
    pytest.importorskip("matplotlib")
    spec = importlib.util.spec_from_file_location("charts", ROOT / "scripts/make_readme_charts.py")
    assert spec is not None
    assert spec.loader is not None
    charts = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(charts)
    got = {f: charts.cagr_and_drawdown(charts.load_daily(f)) for _, f, _ in charts.FACTOR_POINTS}
    assert got["oos_cost_guards"] == pytest.approx((-12.78, -99.2), abs=0.06)
    assert got["remeasure-2026-12/oos_eplan_pit_15"] == pytest.approx((8.84, -25.8), abs=0.06)
