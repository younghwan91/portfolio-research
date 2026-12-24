"""`scripts/strategy_search_cost.py` 가 관문 문턱을 단일 출처에서 읽는지 (#100 재측정 때 발견).

스크립트는 PBO 를 "한도 0.5" 로 판정해 출력했다 — 팩터 엔진 관문은 `PBO_GATE_THRESHOLD`(0.3)
이고(#92 통일), 재측정한 E안의 0.313 이 스크립트 기준으로는 '통과'로 찍혔다.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from types import ModuleType

from opt_portfolio.factor.research import overfitting

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "strategy_search_cost.py"


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("strategy_search_cost", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_uses_the_shared_gate_constants() -> None:
    module = _script()
    assert module.PBO_GATE_THRESHOLD == overfitting.PBO_GATE_THRESHOLD
    assert module.DSR_GATE_THRESHOLD == overfitting.DSR_GATE_THRESHOLD


def test_no_literal_thresholds_in_comparisons() -> None:
    code = "\n".join(
        line
        for line in SCRIPT.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("#")
    )
    assert not re.search(r"(pbo|dsr)\w*\s*[<>]=?\s*0\.\d", code), "문턱 숫자를 직접 쓰지 않는다"
