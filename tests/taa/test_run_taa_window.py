"""`scripts/run_taa.py` 가 검증 구간 끝 뒤의 가격을 버리는지 (#97 재생성 때 발견).

벌크가 2026-09-10 까지 늘자 `END = 2026-08-31` 인데도 9월 반달이 "9월 한 달"로 공통
구간 끝에 붙었다 — `evaluate_all(end=...)` 의 `end` 는 결정 월말의 상한이기 때문이다.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import numpy as np
import pandas as pd
import pytest

from opt_portfolio.taa.evaluate import evaluate_all
from opt_portfolio.taa.registry import REGISTERED

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "run_taa.py"


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("run_taa", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _daily(end: str) -> pd.DataFrame:
    days = pd.bdate_range("2004-01-01", end)
    rng = np.random.default_rng(3)
    tickers = sorted({t for spec in REGISTERED.values() for t in spec.tickers()})
    steps = rng.normal(0.0003, 0.01, (len(days), len(tickers)))
    return pd.DataFrame(100 * np.exp(np.cumsum(steps, axis=0)), index=days, columns=tickers)


def test_clip_drops_days_after_end(capsys: pytest.CaptureFixture[str]) -> None:
    run_taa = _script()
    daily = _daily("2026-09-10")
    end = pd.Timestamp("2026-08-31")

    clipped = run_taa.clip_to_window(daily, end)

    assert clipped.index.max() <= end
    assert len(clipped) == int((daily.index <= end).sum())
    assert "뒤의 8거래일을 잘랐다" in capsys.readouterr().out


def test_clip_is_silent_when_data_ends_before_end(capsys: pytest.CaptureFixture[str]) -> None:
    run_taa = _script()
    daily = _daily("2026-08-14")

    clipped = run_taa.clip_to_window(daily, pd.Timestamp("2026-08-31"))

    pd.testing.assert_frame_equal(clipped, daily)
    assert capsys.readouterr().out == ""


def test_unclipped_panel_leaks_the_month_after_end() -> None:
    """자르지 않으면 실현 월이 END 다음 달까지 간다 — 위 함수가 막는 바로 그 경로."""
    daily = _daily("2026-09-10")
    end = pd.Timestamp("2026-08-31")
    run_taa = _script()

    _, leaked = evaluate_all(daily, start=pd.Timestamp("2010-12-31"), end=end, cost_bps=10.0)
    _, clipped = evaluate_all(
        run_taa.clip_to_window(daily, end), start=pd.Timestamp("2010-12-31"), end=end, cost_bps=10.0
    )

    assert leaked.index.max() == pd.Timestamp("2026-09-30")
    assert clipped.index.max() == end
