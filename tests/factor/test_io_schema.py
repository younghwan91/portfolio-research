"""
산출물 I/O 스키마 — `factor/io_schema.py`.

공개 산출물(`results/`)은 남이 검산하는 원자료다. 생산자와 소비자가 같은 정의를
쓰는지, 그리고 그 정의가 **이미 커밋된 파일의 형식**과 같은지를 고정한다.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from opt_portfolio.factor.backtest.engine import BacktestConfig
from opt_portfolio.factor.data.store import TABLE_KEYS, PITStore
from opt_portfolio.factor.holdings import current_holdings, rebalance_plan
from opt_portfolio.factor.io_schema import (
    CURRENT_HOLDINGS_COLUMNS,
    HOLDINGS_COLUMNS,
    HOLDINGS_CSV_HEADER,
    REBALANCE_PLAN_COLUMNS,
    read_current_weights,
    read_oos_returns,
    write_holdings_csv,
    write_oos_returns,
)

RESULTS = Path(__file__).resolve().parents[2] / "results"


class TestOOSReturns:
    @pytest.mark.parametrize("unit", ["ns", "us", "s"])
    def test_round_trip_keys_are_unix_seconds(self, tmp_path: Path, unit: str) -> None:
        """DuckDB 는 마이크로초 인덱스를 준다 — 단위와 무관하게 키는 유닉스 초다."""
        dates = pd.DatetimeIndex(["2008-01-02", "2008-01-03", "2008-01-04"])
        returns = pd.Series([0.0, 0.0125, -0.5], index=dates.as_unit(unit))
        path = tmp_path / "oos.json"

        write_oos_returns(returns, path)

        raw = json.loads(path.read_text(encoding="utf-8"))
        assert list(raw) == ["1199232000", "1199318400", "1199404800"]
        back = read_oos_returns(path)
        assert list(back.index) == list(dates)
        np.testing.assert_allclose(back.to_numpy(), returns.to_numpy())

    def test_reader_sorts_by_date(self, tmp_path: Path) -> None:
        path = tmp_path / "oos.json"
        path.write_text(json.dumps({"1199318400": 0.02, "1199232000": 0.01}), encoding="utf-8")

        back = read_oos_returns(path)

        assert back.index.is_monotonic_increasing
        assert back.dtype == float
        assert back.tolist() == [0.01, 0.02]

    def test_committed_outputs_match_schema(self) -> None:
        paths = sorted((RESULTS / "oos").glob("oos_*.json"))
        if not paths:
            pytest.skip("results/oos 가 없다")

        for path in paths:
            series = read_oos_returns(path)
            assert len(series) > 0, path.name
            # 단위가 어긋나면(밀리초를 초로 읽으면) 연도가 수만 년대로 튄다
            assert 2000 <= series.index.min().year <= series.index.max().year <= 2030, path.name


class TestHoldingsTables:
    @pytest.fixture
    def scores_and_prices(self) -> tuple[pd.DataFrame, pd.DataFrame]:
        dates = pd.date_range("2024-01-31", periods=3, freq="ME")
        tickers = [f"T{i}" for i in range(6)]
        scores = pd.DataFrame(
            np.tile(np.arange(len(tickers), dtype=float), (len(dates), 1)),
            index=dates,
            columns=tickers,
        )
        cal = pd.date_range("2024-01-01", periods=80, freq="B")
        close = pd.DataFrame(50.0, index=cal, columns=tickers)
        return scores, close

    def test_current_holdings_columns(self, scores_and_prices: tuple) -> None:
        scores, close = scores_and_prices

        held = current_holdings(scores, close, config=BacktestConfig(n_stocks=3))

        assert tuple(held.columns) == HOLDINGS_COLUMNS

    def test_empty_holdings_keep_columns(self, scores_and_prices: tuple) -> None:
        scores, close = scores_and_prices
        nothing = pd.DataFrame(False, index=scores.index, columns=scores.columns)

        held = current_holdings(scores, close, config=BacktestConfig(n_stocks=3), universe=nothing)

        assert held.empty
        assert tuple(held.columns) == HOLDINGS_COLUMNS

    def test_rebalance_plan_columns(self) -> None:
        plan = rebalance_plan(pd.Series({"A": 0.5, "B": 0.5}), pd.Series({"A": 1.0}))

        assert tuple(plan.columns) == REBALANCE_PLAN_COLUMNS

    def test_holdings_csv_header(self, tmp_path: Path, scores_and_prices: tuple) -> None:
        scores, close = scores_and_prices
        held = current_holdings(scores, close, config=BacktestConfig(n_stocks=3))
        held["name"] = "X"
        held["sector"] = "Y"
        path = tmp_path / "holdings.csv"

        write_holdings_csv(held, path)

        assert (
            tuple(path.read_text(encoding="utf-8").splitlines()[0].split(","))
            == HOLDINGS_CSV_HEADER
        )

    def test_committed_holdings_match_header(self) -> None:
        paths = sorted((RESULTS / "analysis").glob("holdings_*.csv"))
        if not paths:
            pytest.skip("results/analysis/holdings_*.csv 가 없다")

        for path in paths:
            header = tuple(path.read_text(encoding="utf-8").splitlines()[0].split(","))
            assert header == HOLDINGS_CSV_HEADER, path.name


class TestCurrentWeights:
    def test_reads_fractions(self, tmp_path: Path) -> None:
        path = tmp_path / "cur.csv"
        path.write_text("ticker,weight,note\nA,0.6,x\nB,0.4,y\n", encoding="utf-8")

        weights = read_current_weights(path)

        assert weights.to_dict() == {"A": 0.6, "B": 0.4}

    def test_percent_input_is_scaled(self, tmp_path: Path) -> None:
        path = tmp_path / "cur.csv"
        path.write_text("ticker,weight\nA,60\nB,40\n", encoding="utf-8")

        assert read_current_weights(path).to_dict() == pytest.approx({"A": 0.6, "B": 0.4})

    def test_missing_column_names_file(self, tmp_path: Path) -> None:
        path = tmp_path / "cur.csv"
        path.write_text("symbol,weight\nA,1.0\n", encoding="utf-8")

        with pytest.raises(ValueError, match=",".join(CURRENT_HOLDINGS_COLUMNS)) as excinfo:
            read_current_weights(path)

        assert str(path) in str(excinfo.value)


class TestStoreTableKeys:
    def test_every_key_column_exists(self, tmp_path: Path) -> None:
        store = PITStore(tmp_path / "s.duckdb")

        for table, keys in TABLE_KEYS.items():
            columns = {row[0] for row in store.conn.execute(f"DESCRIBE {table}").fetchall()}
            assert set(keys) <= columns, f"{table}: {sorted(set(keys) - columns)}"
