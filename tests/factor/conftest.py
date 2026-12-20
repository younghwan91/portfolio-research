"""공용 픽스처 — 합성 벤더 데이터로 채운 PIT 스토어."""

from __future__ import annotations

import pytest

from opt_portfolio.factor.data.store import PITStore

# 합성 데이터 생성기는 `opt-factor demo` 와 공유한다 — 정의는 factor/demo.py
from opt_portfolio.factor.demo import (  # noqa: F401  (테스트 모듈이 여기서 import 한다)
    BENCH,
    END,
    NORMAL,
    QUARTERS,
    SPECIAL,
    START,
    TICKERS,
    populate,
)


@pytest.fixture(scope="module")
def synth_store() -> PITStore:
    store = PITStore(":memory:")
    populate(store)
    yield store
    store.close()


@pytest.fixture(scope="module")
def synth_ctx(synth_store: PITStore):
    return synth_store.build_context(benchmark=BENCH)
