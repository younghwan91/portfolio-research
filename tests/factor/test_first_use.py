"""처음 쓰는 사람이 치는 명령과 흔한 실수 (2026-12-25 리뷰)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from opt_portfolio.factor import cli
from opt_portfolio.factor.data.store import PITStore
from tests.factor.conftest import populate

HEADER = "table,permaticker,siccode,ticker,name,exchange,isdelisted,category,sector"


@pytest.mark.parametrize(
    "second", ["SF1,199060,,BBB,B INC,NYSE,Y,Domestic Common Stock,Energy", ""]
)
def test_tickers_bulk_loads_vendor_numeric_ids(tmp_path: Path, second: str) -> None:
    """벤더 파일의 `permaticker`·`siccode` 는 숫자다. 두 번 적재해도 같은 문자열로 남는다."""
    csv = tmp_path / "tickers.csv"
    first = "SF1,199059,3571,AAA,A INC,NASDAQ,N,Domestic Common Stock,Technology"
    csv.write_text("\n".join([HEADER, first, second]) + "\n", encoding="utf-8")
    store = str(tmp_path / "s.duckdb")
    args = ["ingest", "--store", store, "--provider", "csv", "--kind", "tickers", "--csv", str(csv)]

    assert cli.main(args) == 0
    assert cli.main(args) == 0

    with PITStore(store, read_only=True) as opened:
        rows = opened.conn.execute("SELECT permaticker, siccode FROM tickers ORDER BY 1").fetchall()
    assert rows[0] == ("199059", "3571")
    assert rows[1:] == ([("199060", None)] if second else [])


@pytest.fixture(scope="module")
def no_sp500(tmp_path_factory: pytest.TempPathFactory) -> str:
    path = tmp_path_factory.mktemp("first") / "s.duckdb"
    with PITStore(path) as store:
        populate(store)
    return str(path)


def _backtest(store: str, directory: Path, config: dict[str, object]) -> str:
    path = directory / "c.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(SystemExit) as stopped:
        cli.main(["backtest", "--store", store, "--config", str(path)])
    return str(stopped.value)


def test_missing_membership_says_what_to_do(no_sp500: str, tmp_path: Path) -> None:
    message = _backtest(no_sp500, tmp_path, {"factors": ["GP_A"]})
    assert "--tables sp500" in message
    assert "index_membership" in message


def test_misspelt_factor_is_named_first(no_sp500: str, tmp_path: Path) -> None:
    assert "GP_AA" in _backtest(no_sp500, tmp_path, {"factors": ["GP_AA"]})
    assert "비었습니다" in _backtest(no_sp500, tmp_path, {"factors": []})


@pytest.mark.parametrize("bad", [{"weighting": "equall"}, {"rebalance": "monthly"}])
def test_bad_backtest_choice_is_named(no_sp500: str, tmp_path: Path, bad: dict[str, str]) -> None:
    message = _backtest(no_sp500, tmp_path, {"factors": ["GP_A"], "backtest": bad})
    assert next(iter(bad.values())) in message


def test_file_that_is_not_a_store(tmp_path: Path) -> None:
    fake = tmp_path / "x.duckdb"
    fake.write_text("{}" * 5000, encoding="utf-8")
    with pytest.raises(SystemExit, match="스토어를 열 수 없습니다"):
        cli.main(["status", "--store", str(fake)])
