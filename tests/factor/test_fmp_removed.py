"""FMP 어댑터 삭제(원장 D-1, 2026-12-20 결정)가 반쯤 남지 않았는지.

FMP 어댑터는 어떤 `ingest` 경로에도 연결되지 않은 고아 모듈이었다. 그 데이터에 기대던 스키마
필드·`estimates` 테이블·팩터 3개는 적재 경로가 없어 한 번도 값을 받은 적이 없다. 무료 SEC
제공자(`factor/data/sec.py`)가 그 자리를 대신한다. 조각이 다시 생기면 "구독하면 켜진다"는
착각을 남기므로 여기서 막는다.
"""

from __future__ import annotations

import importlib
import typing

import pytest

import opt_portfolio.factor.library  # noqa: F401 — 팩터 등록
from opt_portfolio.factor.data import schema, store
from opt_portfolio.factor.dsl.registry import REGISTRY


def test_module_is_gone() -> None:
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("opt_portfolio.factor.data.fmp")


def test_no_fmp_source_or_vendor_mapping() -> None:
    assert "FMP" not in typing.get_args(schema.SourceTable)
    assert not [s.name for s in schema.FIELDS.values() if "fmp" in s.vendor]


def test_no_estimates_table() -> None:
    assert "estimates" not in store.TABLE_KEYS
    assert not hasattr(store.PITStore, "upsert_estimates")


def test_no_factor_requires_fmp() -> None:
    assert not [s.name for s in REGISTRY.all() if "FMP" in s.requires]
