"""
G-cli(#95) 회귀 테스트 — `factor/cli.py`·`factor/report.py` 의 리뷰 결함을 고정한다.

각 테스트 docstring 에 고정하는 발견 ID 를 적는다
(`docs/superpowers/plans/2026-12-07-findings-ledger.md`). holdings 는 `test_holdings.py`,
TUI 는 `test_tui.py` 에 있다.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import stat
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from opt_portfolio.factor import cli
from opt_portfolio.factor.backtest.engine import BacktestResult
from opt_portfolio.factor.data.store import PITStore
from opt_portfolio.factor.optimize.walkforward import OBJECTIVES, WalkForwardResult
from opt_portfolio.factor.report import (
    _CSS,
    _diverging_rgb,
    _drawdowns,
    _equity_svg,
    _equity_ticks,
    _judgment_gates,
    _relative_luminance,
    _text_on,
    render_tearsheet,
)
from opt_portfolio.factor.research.overfitting import PBO_GATE_THRESHOLD
from tests.factor.conftest import BENCH, populate

# ------------------------------------------------------------------ 공용


@pytest.fixture(scope="module")
def file_store(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("store") / "synth.duckdb"
    with PITStore(path) as store:
        populate(store)
    return path


def _write_config(directory: Path, **extra) -> Path:
    config = {
        "factors": ["PER_TTM", "GP_A", "MOM_12_1"],
        "universe": {"index_membership": None, "min_adv_usd": 0.0, "exclude_distressed": False},
        "backtest": {"n_stocks": 5, "rebalance": "ME"},
        "benchmark": BENCH,
        **extra,
    }
    path = directory / "strategy.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


def _small_store(path: Path) -> Path:
    with PITStore(path) as store:
        store.upsert_prices(
            pd.DataFrame(
                {"ticker": "A", "date": pd.bdate_range("2024-01-01", periods=3), "close": 1.0}
            )
        )
    return path


# ------------------------------------------------------------------ 스토어 열기


class TestReadOnlyStore:
    def test_status_on_unwritable_store(self, tmp_path: Path, capsys) -> None:
        """ST-4·CLI-12: 쓰기 권한이 없는 정본 스토어(airflow 소유 644)에서도 status 가 돈다."""
        path = _small_store(tmp_path / "ro.duckdb")
        path.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        try:
            assert cli.main(["status", "--store", str(path)]) == 0
        finally:
            path.chmod(stat.S_IRUSR | stat.S_IWUSR)
        assert "prices" in capsys.readouterr().out

    def test_read_commands_open_read_only(self, tmp_path: Path) -> None:
        with cli._open_existing(str(_small_store(tmp_path / "s.duckdb"))) as store:
            assert store.read_only

    def test_store_universe_reads_tickers_table(self, tmp_path: Path) -> None:
        """ST-3: `--universe store` 는 TICKERS 테이블이다 — 가격·재무가 아직 없어도 된다."""
        with PITStore(tmp_path / "t.duckdb") as store:
            store.upsert_tickers(pd.DataFrame({"ticker": ["BBB", "AAA"], "name": ["b", "a"]}))
            args = argparse.Namespace(tickers=None, tickers_file=None, universe="store")

            assert cli._resolve_universe(store, args) == ["AAA", "BBB"]


# ------------------------------------------------------------------ 적재


def _touch(path: Path) -> str:
    """빈 파일을 만들고 경로를 돌려준다 — 내용은 `load_csv` 를 바꿔치기해 준다."""
    path.touch()
    return str(path)


def _ingest(store: Path, *extra: str) -> int:
    return cli.main(["ingest", "--store", str(store), *extra])


class TestIngest:
    def test_ticker_file_keeps_na_like_tickers(self, tmp_path: Path) -> None:
        """CLI-11: pandas 기본 na_values 가 "NA"·"NAN"·"NULL" 티커를 조용히 버리던 결함."""
        path = tmp_path / "tickers.csv"
        path.write_text(
            "ticker,name\nNA,Nathan's\nNAN,Nano\nNULL,Null Inc\nAAPL,Apple\n,blank\n",
            encoding="utf-8",
        )

        assert cli._read_ticker_file(path) == ["AAPL", "NA", "NAN", "NULL"]

    def test_tables_are_normalized(self) -> None:
        """CLI-10: 공백·대소문자·중복을 정리한다."""
        assert cli._parse_tables(" SF1, sep ,sf1") == ["sf1", "sep"]

    def test_empty_tables_never_means_everything(self) -> None:
        """빈 셸 변수가 `--tables ""` 로 들어왔을 때 sec 만 전부 적재했다."""
        with pytest.raises(SystemExit, match="비었습니다"):
            cli._parse_tables("", cli._SEC_TABLES, cli._SEC_TABLES)

    def test_unknown_table_fails_before_any_load(self, tmp_path: Path, monkeypatch) -> None:
        """CLI-10: 모르는 이름은 적재 전에 거부한다 — sf1 을 적재한 뒤 죽지 않는다."""
        import opt_portfolio.factor.data.sharadar as sharadar

        def no_provider(*_: object, **__: object) -> None:
            raise AssertionError("검증 전에 프로바이더를 만들면 안 된다")

        monkeypatch.setattr(sharadar, "SharadarProvider", no_provider)

        with pytest.raises(SystemExit, match="알 수 없는 테이블"):
            _ingest(tmp_path / "s.duckdb", "--provider", "sharadar", "--tables", "sf1, bogus")

    def test_missing_key_fails_before_network(self, tmp_path: Path, monkeypatch) -> None:
        """CLI-8·CLI-9: 키 검사가 accessible_tickers() 네트워크 호출 앞에 있고 주 키를 안내한다."""
        import opt_portfolio.factor.data.sharadar as sharadar

        class NoKey:
            def __init__(self, **_: object) -> None:
                self.api_key = ""

            def accessible_tickers(self) -> list[str]:
                raise AssertionError("키 없이 네트워크를 부르면 안 된다")

        monkeypatch.setattr(sharadar, "SharadarProvider", NoKey)

        with pytest.raises(SystemExit, match="SHARADAR_API_KEY"):
            _ingest(tmp_path / "s.duckdb", "--provider", "sharadar")

    @pytest.mark.parametrize(
        "flag", [["--since", "2024-01-01"], ["--tables", "sf1"], ["--api", "ndl"], ["--chunk", "9"]]
    )
    def test_csv_rejects_api_only_options(self, tmp_path: Path, flag: list[str]) -> None:
        """CLI-15: csv 적재가 API 전용 옵션을 조용히 무시하던 결함."""
        csv = _touch(tmp_path / "x.csv")
        with pytest.raises(SystemExit, match=flag[0]):
            _ingest(
                tmp_path / "s.duckdb",
                "--provider",
                "csv",
                "--csv",
                csv,
                "--kind",
                "prices",
                *flag,
            )

    def test_csv_prices_follow_vendor_readjustment(
        self, tmp_path: Path, monkeypatch, capsys
    ) -> None:
        """ST-19: 벌크 CSV 가격도 소급 수정주가 재조정을 감지해 저장 이력을 맞춘다.

        스토어에 100 으로 20일, 새 벌크가 겹침 10일을 50(2:1 분할)으로 준다. 감지하지
        않으면 앞 10일이 100 으로 남아 경계에 −50% 가짜 수익률이 생긴다.
        """
        from opt_portfolio.factor.data.sharadar import SharadarProvider

        db = tmp_path / "s.duckdb"
        days = pd.bdate_range("2024-01-01", periods=20)
        with PITStore(db) as store:
            store.upsert_prices(pd.DataFrame({"ticker": "A", "date": days, "close": 100.0}))
        chunk = pd.DataFrame(
            {"ticker": "A", "date": pd.bdate_range(days[10], periods=15), "close": 50.0}
        )
        monkeypatch.setattr(SharadarProvider, "load_csv", lambda self, path, kind: iter([chunk]))

        csv = _touch(tmp_path / "x.csv")
        assert _ingest(db, "--provider", "csv", "--csv", csv, "--kind", "prices") == 0

        with PITStore(db, read_only=True) as store:
            lo, hi = store.conn.execute("SELECT MIN(close), MAX(close) FROM prices").fetchone()
        assert lo == pytest.approx(50.0)
        assert hi == pytest.approx(50.0)
        assert "재조정" in capsys.readouterr().out

    def test_ingest_checks_key_uniqueness(self, tmp_path: Path, monkeypatch) -> None:
        """ST-14: 적재 뒤 적재한 테이블의 키 유일성을 확인한다."""
        from opt_portfolio.factor.data.sharadar import SharadarProvider

        chunk = pd.DataFrame(
            {"ticker": "A", "date": pd.bdate_range("2024-01-01", periods=3), "close": 1.0}
        )
        monkeypatch.setattr(SharadarProvider, "load_csv", lambda self, path, kind: iter([chunk]))
        seen: list = []
        monkeypatch.setattr(
            PITStore, "assert_unique_keys", lambda self, tables=None: seen.append(list(tables))
        )

        csv = _touch(tmp_path / "x.csv")
        _ingest(tmp_path / "s.duckdb", "--provider", "csv", "--csv", csv, "--kind", "daily")

        assert seen == [["prices"]]


# ------------------------------------------------------------------ 설정·파이프라인


class TestConfigAndPipeline:
    def test_disabled_guards_warn(self, tmp_path: Path, caplog) -> None:
        """CLI-16: 방어 장치를 0 으로 끈 설정은 경고한다 (CLAUDE.md §1-b)."""
        path = _write_config(tmp_path, backtest={"cost": {"slippage_bps": 0.0}})

        with caplog.at_level(logging.WARNING, logger="opt_portfolio.factor.cli"):
            cli.load_strategy(path)

        assert "slippage_bps=0" in caplog.text
        assert "min_adv_usd=0" in caplog.text
        assert "§1-b" in caplog.text

    def test_pipeline_cache_reuses_and_keeps_one(self, file_store: Path, tmp_path: Path) -> None:
        """TUI-4: 같은 입력이면 패널을 다시 만들지 않고, 다른 전략이면 옛 패널을 놓는다."""
        parser = cli._build_parser()
        first_cfg = _write_config(tmp_path)
        other_dir = tmp_path / "other"
        other_dir.mkdir()
        other_cfg = _write_config(other_dir, timing_ma_days=200)
        cache: dict = {}

        first = cli._pipeline(
            parser.parse_args(["backtest", "--store", str(file_store), "--config", str(first_cfg)]),
            cache,
        )
        again = cli._pipeline(
            parser.parse_args(["backtest", "--store", str(file_store), "--config", str(first_cfg)]),
            cache,
        )
        cli._pipeline(
            parser.parse_args(["backtest", "--store", str(file_store), "--config", str(other_cfg)]),
            cache,
        )

        assert again[0] is first[0]
        assert len(cache) == 1
        assert all(pipeline is not first[0] for pipeline, _ in cache.values())

    def test_validate_end_to_end(self, file_store: Path, tmp_path: Path, capsys) -> None:
        """CLI-7·CLI-17: forward_returns_at 경로로 IC 표가 끝까지 나온다."""
        config = _write_config(tmp_path)

        assert cli.main(["validate", "--store", str(file_store), "--config", str(config)]) == 0
        assert "MOM_12_1" in capsys.readouterr().out


# ------------------------------------------------------------------ holdings


class TestCommandWiring:
    """CLI 가 받은 옵션을 계산에 실제로 넘기는지 — 2026-12-24 변이 검사에서 살아남은 자리."""

    @pytest.mark.parametrize("command", ["validate", "report"])
    def test_factor_ic_uses_the_strategy_universe(
        self, file_store: Path, tmp_path: Path, monkeypatch, command: str
    ) -> None:
        from opt_portfolio.factor.pipeline import FactorPipeline

        scopes: list = []
        original = FactorPipeline.factor_panel

        def spy(self, spec, dates, config=None):
            scopes.append(config)
            return original(self, spec, dates, config)

        monkeypatch.setattr(FactorPipeline, "factor_panel", spy)
        argv = [command, "--store", str(file_store), "--config", str(_write_config(tmp_path))]
        assert cli.main([*argv, "--out", str(tmp_path / "out")]) == 0
        assert scopes
        assert all(c is not None for c in scopes)

    def test_holdings_selects_factors_as_of_the_signal_date(
        self, file_store: Path, tmp_path: Path, monkeypatch
    ) -> None:
        from opt_portfolio.factor.pipeline import FactorPipeline

        ends: list = []
        original = FactorPipeline.selected_scores

        def spy(self, config, train_end, **kw):
            ends.append(pd.Timestamp(train_end))
            return original(self, config, train_end, **kw)

        monkeypatch.setattr(FactorPipeline, "selected_scores", spy)
        config = _write_config(tmp_path, select_top_k=1)
        argv = ["holdings", "--store", str(file_store), "--config", str(config)]
        assert cli.main([*argv, "--as-of", "2021-06-30"]) == 0
        assert ends
        assert all(e <= pd.Timestamp("2021-06-30") for e in ends)

    def test_optimize_passes_its_options(
        self, file_store: Path, tmp_path: Path, monkeypatch
    ) -> None:
        import opt_portfolio.factor.optimize.walkforward as walkforward

        seen: dict = {}

        def fake(evaluate, space, calendar, **kwargs):
            seen.update(kwargs)
            raise SystemExit(0)

        monkeypatch.setattr(walkforward, "run_walk_forward", fake)
        argv = ["optimize", "--store", str(file_store), "--config", str(_write_config(tmp_path))]
        argv += ["--space", _space(tmp_path, 1), "--embargo", "37", "--trials", "7"]
        argv += ["--train-window", "4", "--ensemble", "2", "--min-train-years", "3"]
        with pytest.raises(SystemExit):
            cli.main([*argv, "--method", "random", "--objective", "calmar"])
        assert seen == {
            "objective": OBJECTIVES["calmar"],
            "method": "random",
            "n_trials_per_fold": 7,
            "min_train_years": 3.0,
            "embargo_days": 37,
            "train_window_years": 4.0,
            "ensemble_k": 2,
        }


class TestHoldingsCommand:
    def test_end_to_end_with_timing_and_current(
        self, file_store: Path, tmp_path: Path, capsys
    ) -> None:
        """A 1-7(f)·CLI-13: 기준 신호일의 노출을 보이고, 매매 계획은 노출을 곱한 비중이다."""
        config = _write_config(tmp_path, timing_ma_days=200)
        current = tmp_path / "current.csv"
        current.write_text("ticker,weight\nT00,0.5\nT01,0.5\n", encoding="utf-8")
        out = tmp_path / "holdings.csv"

        code = cli.main(
            [
                "holdings",
                "--store",
                str(file_store),
                "--config",
                str(config),
                "--as-of",
                "2021-06-15",
                "--current",
                str(current),
                "--out",
                str(out),
            ]
        )

        text = capsys.readouterr().out
        assert code == 0
        assert "기준 신호일: 2021-05-31" in text
        assert "마켓타이밍 200일: 노출" in text
        assert "None일" not in text
        assert "리밸런싱 계획" in text
        assert out.exists()

    def test_as_of_before_data_is_an_error(self, file_store: Path, tmp_path: Path) -> None:
        """A 1-8: 데이터 이전 --as-of 가 오늘 목록으로 감기지 않는다."""
        config = _write_config(tmp_path)

        with pytest.raises(SystemExit, match="이르다"):
            cli.main(
                [
                    "holdings",
                    "--store",
                    str(file_store),
                    "--config",
                    str(config),
                    "--as-of",
                    "1990-01-01",
                ]
            )

    def test_exposure_wording(self) -> None:
        """CLI-13: 변동성 타깃만 켜면 "None일" 이 찍히고, 연속 노출이 이진 문구가 되던 결함."""
        only_vol = SimpleNamespace(timing_ma_days=None, target_vol=0.15)

        assert cli._exposure_label(only_vol) == "변동성 타깃 15%"
        assert cli._exposure_state(1.0) == "전액 투자"
        assert cli._exposure_state(0.0) == "전액 현금"
        assert "현금 60%" in cli._exposure_state(0.4)


# ------------------------------------------------------------------ 입력 오류는 패널 전에


def _no_pipeline(*_: object, **__: object) -> None:
    raise AssertionError("인자 오류는 패널을 만들기 전에 드러나야 한다")


def _space(tmp_path: Path, n_axes: int) -> str:
    path = tmp_path / "space.json"
    axes = {f"w_F{i}": ["float", 0.0, 1.0] for i in range(n_axes)}
    path.write_text(json.dumps(axes), encoding="utf-8")
    return str(path)


class TestFailFast:
    """G-optimize 가 거절하는 입력은 트레이스백이 아니라 한 줄 SystemExit 이다."""

    def _optimize(self, tmp_path: Path, *extra: str) -> int:
        argv = ["optimize", "--store", "s", "--config", "c.json", "--space", _space(tmp_path, 1)]
        return cli.main([*argv, *extra])

    @pytest.mark.parametrize(
        ("flag", "value", "months"),
        [("--min-train-years", "1.3", "15.6"), ("--train-window", "0.7", "8.4")],
    )
    def test_fractional_years_exit_cleanly(
        self, tmp_path: Path, monkeypatch, flag: str, value: str, months: str
    ) -> None:
        """A 1-20: 월 단위로 나눠떨어지지 않는 연수는 몇 분짜리 적재 전에 멈춘다."""
        monkeypatch.setattr(cli, "_pipeline", _no_pipeline)

        with pytest.raises(SystemExit, match=f"{flag}={value} 는 {months}개월"):
            self._optimize(tmp_path, flag, value)

    def test_oversized_grid_exits_cleanly(self, tmp_path: Path, monkeypatch) -> None:
        """격자가 MAX_GRID_POINTS 를 넘으면 (4^7 = 16384) 한 줄로 멈춘다 (G-optimize #116)."""
        monkeypatch.setattr(cli, "_pipeline", _no_pipeline)
        argv = ["optimize", "--store", "s", "--config", "c.json", "--method", "grid"]

        with pytest.raises(SystemExit, match="상한"):
            cli.main([*argv, "--space", _space(tmp_path, 7)])

    def test_oversized_pbo_grid_exits_cleanly(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.setattr(cli, "_pipeline", _no_pipeline)
        argv = ["pbo", "--store", "s", "--config", "c.json", "--space", _space(tmp_path, 7)]

        with pytest.raises(SystemExit, match="pbo 탐색 공간 오류"):
            cli.main(argv)

    def test_zero_grid_steps_exits_cleanly(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.setattr(cli, "_pipeline", _no_pipeline)
        argv = ["pbo", "--store", "s", "--config", "c.json", "--space", _space(tmp_path, 1)]

        with pytest.raises(SystemExit, match="grid_steps"):
            cli.main([*argv, "--grid-steps", "0"])


# ------------------------------------------------------------------ pbo


class TestPbo:
    def _run(self, tmp_path: Path, monkeypatch, select_top_k: int, *extra: str) -> tuple:
        calendar = pd.bdate_range("2020-01-01", periods=400)
        rng = np.random.default_rng(0)
        train_ends: list = []

        def evaluate(params, start, end, train_end=None) -> pd.Series:
            train_ends.append(train_end)
            return pd.Series(rng.normal(0.0004, 0.01, len(calendar)), index=calendar)

        fake = SimpleNamespace(close=pd.DataFrame(index=calendar), evaluator=lambda cfg: evaluate)
        config = SimpleNamespace(select_top_k=select_top_k)
        monkeypatch.setattr(cli, "_pipeline", lambda args, cache=None: (fake, config))
        space = tmp_path / "space.json"
        space.write_text(json.dumps({"n_stocks": ["int", 3, 6]}), encoding="utf-8")
        out = tmp_path / "pbo.json"

        code = cli.main(
            ["pbo", "--store", "s", "--config", "c.json", "--space", str(space)]
            + ["--out", str(out), *extra]
        )
        return code, train_ends, json.loads(out.read_text(encoding="utf-8")), calendar

    def test_select_top_k_fixes_selection_at_end(self, tmp_path: Path, monkeypatch) -> None:
        """D-3·PL-11: train_end 없이 평가하면 선택 기준일이 첫날(관측 0)이 되던 결함."""
        code, train_ends, payload, calendar = self._run(tmp_path, monkeypatch, 2)

        assert code == 0
        assert train_ends
        assert all(t == calendar[-1] for t in train_ends)
        assert payload["select_train_end"] == str(calendar[-1].date())

    def test_plain_strategy_passes_no_train_end(self, tmp_path: Path, monkeypatch) -> None:
        _, train_ends, payload, _ = self._run(tmp_path, monkeypatch, 0)

        assert all(t is None for t in train_ends)
        assert payload["select_train_end"] is None

    def test_ranks_by_search_objective_and_gate_constant(self, tmp_path: Path, monkeypatch) -> None:
        """OF-2·OF-7: 순위는 탐색 목적함수로, 판정은 PBO_GATE_THRESHOLD 로."""
        from opt_portfolio.factor.research import overfitting

        real = overfitting.probability_of_backtest_overfitting
        seen: dict = {}

        def spy(*args, **kwargs):
            seen.update(kwargs)
            return real(*args, **kwargs)

        monkeypatch.setattr(overfitting, "probability_of_backtest_overfitting", spy)

        _, _, payload, _ = self._run(tmp_path, monkeypatch, 0, "--objective", "calmar")

        assert seen["objective"] is OBJECTIVES["calmar"]
        assert payload["threshold"] == PBO_GATE_THRESHOLD
        assert payload["passes_gate"] == (payload["pbo"] < PBO_GATE_THRESHOLD)


# ------------------------------------------------------------------ report


def _result(n: int = 300, tickers: tuple[str, ...] = ("AAA", "<b>X</b>")) -> BacktestResult:
    idx = pd.bdate_range("2020-01-01", periods=n)
    returns = pd.Series(np.random.default_rng(1).normal(0.0004, 0.01, n), index=idx)
    holdings = pd.DataFrame(dict.fromkeys(tickers, 0.5), index=idx[::21])
    return BacktestResult(
        returns=returns,
        equity=(1.0 + returns).cumprod(),
        holdings=holdings,
        turnover=pd.Series(0.1, index=holdings.index),
        exposure=pd.Series(1.0, index=idx),
    )


def _wf(params: list[dict], oos: pd.Series | None = None) -> WalkForwardResult:
    if oos is None:
        idx = pd.bdate_range("2021-03-01", periods=300)
        oos = pd.Series(np.random.default_rng(2).normal(0.0005, 0.01, 300), index=idx)
    return WalkForwardResult(
        oos_returns=oos,
        folds=[None] * len(params),
        params_per_fold=params,
        objective_is_sharpe=False,
    )


class TestTearsheetHtml:
    def test_user_strings_are_escaped(self) -> None:
        """A 3-7·RP-4: 제목·설정·IC 셀·커버리지·티커(innerHTML 툴팁)가 마크업이 되지 않는다."""
        html = render_tearsheet(
            _result(),
            title="<script>alert(1)</script>",
            config_summary={"비중": "R&D"},
            ic_table=pd.DataFrame({"팩터": ["R&D / 시가총액"], "t": ["2.00"]}),
            coverage=pd.DataFrame({"table": ["<i>prices</i>"], "rows": [10]}),
        )

        assert "<script>alert(1)" not in html
        assert "&lt;script&gt;" in html
        assert "R&amp;D / 시가총액" in html
        assert "<b>X</b>" not in html
        assert "<i>prices</i>" not in html

    def test_is_a_standard_document(self) -> None:
        """RP-8: 쿼크 모드가 아니라 표준 문서, 언어 선언."""
        html = render_tearsheet(_result(), title="t", config_summary={})

        assert html.startswith("<!DOCTYPE html>")
        assert '<html lang="ko">' in html

    def test_empty_holdings_do_not_crash(self) -> None:
        """RP-5: 보유 기록이 비면 int(NaN) ValueError 로 죽던 결함."""
        result = replace(_result(), holdings=pd.DataFrame())

        html = render_tearsheet(result, title="t", config_summary={})

        assert "포트폴리오 구성" not in html

    def test_funnel_candidates_are_real_candidates(self) -> None:
        """RP-6: '후보' 가 보유 패널 열 수(= 전 기간 등장 수)와 같은 값이던 결함."""
        with_count = render_tearsheet(_result(), title="t", config_summary={}, n_candidates=123)
        without = render_tearsheet(_result(), title="t", config_summary={})

        assert "<b>123</b> 후보" in with_count
        assert "후보" not in without

    def test_official_badge_uses_oos_returns(self) -> None:
        """RP-2: 공식 배지인데 지표·차트가 단일 백테스트에서 나오던 결함."""
        html = render_tearsheet(
            _result(), title="t", config_summary={}, walk_forward=_wf([{"n": 1}, {"n": 1}])
        )

        assert "공식 — walk-forward OOS" in html
        assert "2021-03-01 ~" in html
        assert "2020-01-01 ~" not in html


class TestGates:
    SPACE = {"n_stocks": ("int", 10, 50), "weighting": ("cat", ["equal", "hrp"])}

    def test_small_wobble_relative_to_space_passes(self) -> None:
        """RP-1: 분모가 관측 범위면 20↔22 흔들림도 IQR/범위 = 1 로 실패했다."""
        wf = _wf([{"n_stocks": v} for v in (20, 22, 20, 22)])

        gate = _judgment_gates(wf, space=self.SPACE)[2]

        assert gate.verdict == "통과"

    def test_large_wobble_fails(self) -> None:
        wf = _wf([{"n_stocks": v} for v in (10, 50, 10, 50)])

        assert _judgment_gates(wf, space=self.SPACE)[2].verdict == "실패"

    def test_categorical_axis_is_checked(self) -> None:
        """RP-1: 범주 파라미터가 폴드마다 바뀌어도 통과하던 결함."""
        wf = _wf([{"weighting": v} for v in ("equal", "hrp", "equal", "hrp")])

        assert _judgment_gates(wf, space=self.SPACE)[2].verdict == "실패"

    def test_single_fold_is_not_a_pass(self) -> None:
        """RP-1: 폴드 1개를 '수치 파라미터 없음' 통과로 적던 결함."""
        gate = _judgment_gates(_wf([{"n_stocks": 20}]), space=self.SPACE)[2]

        assert gate.verdict == "미실행"

    @pytest.mark.parametrize(("pbo", "verdict"), [(0.1, "통과"), (0.3, "실패"), (None, "미실행")])
    def test_pbo_gate_takes_pbo_result(self, pbo: float | None, verdict: str) -> None:
        """RP-7·OF-7: ④ 가 언제나 '미실행' 이던 결함 — 문턱은 PBO_GATE_THRESHOLD."""
        gate = _judgment_gates(None, pbo=pbo)[3]

        assert gate.verdict == verdict
        assert f"PBO < {PBO_GATE_THRESHOLD:g}" in gate.name

    def test_cost_stress_gate_takes_sharpe(self) -> None:
        assert _judgment_gates(None, cost_stress_sharpe=0.4)[4].verdict == "통과"
        assert _judgment_gates(None, cost_stress_sharpe=0.2)[4].verdict == "실패"


class TestCharts:
    def test_heatmap_text_meets_contrast(self) -> None:
        """RP-9: 히트맵 글자색 #0b0b0b 고정이 진한 빨강 셀에서 4.1:1 이던 결함."""
        for v in np.linspace(-1.0, 1.0, 401):
            rgb = _diverging_rgb(float(v), 1.0)
            text = (0, 0, 0) if _text_on(rgb) == "#000" else (255, 255, 255)
            hi, lo = sorted([_relative_luminance(rgb), _relative_luminance(text)], reverse=True)
            assert (hi + 0.05) / (lo + 0.05) >= 4.5, v

    def test_muted_text_meets_contrast(self) -> None:
        """RP-9: 라이트 --muted 글자가 3.5:1 이던 결함."""
        assert "--muted: #6b6a65" in _CSS
        surface = _relative_luminance((0xFC, 0xFC, 0xFB))
        muted = _relative_luminance((0x6B, 0x6A, 0x65))
        assert (surface + 0.05) / (muted + 0.05) >= 4.5

    def test_annual_cell_classes_have_styles(self) -> None:
        """RP-10: 연간 셀의 pos/negv 클래스 선택자가 `.tile .value` 아래로 묶여 있던 결함."""
        assert ".pos { color" in _CSS
        assert ".tile .value.pos" not in _CSS

    def test_equity_ticks_follow_range(self) -> None:
        """RP-13: 1~5배 고정 눈금 — 손실 구간·5배 초과에 눈금이 없던 결함."""
        assert _equity_ticks(0.5, 1.5) == pytest.approx([0.5, 0.75, 1.0, 1.25, 1.5])
        wide = _equity_ticks(1.0, 40.0)
        assert len(wide) <= 7
        assert max(wide) > 5

    def test_total_loss_does_not_emit_nan(self) -> None:
        """RP-13: 0 이하 자산의 log 가 nan 좌표를 내 선 전체가 사라지던 결함."""
        idx = pd.bdate_range("2024-01-01", periods=4)
        svg = _equity_svg(pd.Series([1.1, 0.5, -0.2, 0.3], index=idx))

        assert "nan" not in svg
        assert "전손" in svg

    def test_drawdown_starts_from_principal(self) -> None:
        """RP-14: 원금 1.0 시점을 붙이지 않아 첫날 손실이 낙폭에서 빠지던 결함."""
        assert _drawdowns(pd.Series([0.9, 0.95, 1.0])).min() == pytest.approx(-0.1)

    def test_drawdown_floor_is_total_loss(self) -> None:
        """05-math-spec 규약: 자산이 0 이하가 되면 낙폭은 −1 (−100% 아래로 가지 않는다)."""
        dd = _drawdowns(pd.Series([0.5, -0.2, 0.3]))

        assert dd.min() == pytest.approx(-1.0)
        assert dd[-1] == pytest.approx(-1.0)


class TestReportCommand:
    def test_atomic_write_keeps_old_file_on_failure(self, tmp_path: Path, monkeypatch) -> None:
        """RP-11: 쓰다 죽어도 옛 파일이 남고 임시 파일이 쌓이지 않는다."""
        target = tmp_path / "t.html"
        target.write_text("old", encoding="utf-8")

        def fail(*_: object) -> None:
            raise OSError("disk full")

        monkeypatch.setattr(os, "replace", fail)

        with pytest.raises(OSError, match="disk full"):
            cli.write_text_atomic(target, "new")
        assert target.read_text(encoding="utf-8") == "old"
        assert list(tmp_path.iterdir()) == [target]

    def test_report_end_to_end(self, file_store: Path, tmp_path: Path, monkeypatch) -> None:
        """RP-12·CLI-14·RP-7: IC 표는 t 숫자 순, 팩터 수는 실제 쓴 수, PBO 는 관문 ④ 로."""
        from opt_portfolio.factor import report

        real = report.render_tearsheet
        seen: dict = {}

        def spy(*args, **kwargs) -> str:
            seen.update(kwargs)
            return real(*args, **kwargs)

        monkeypatch.setattr(report, "render_tearsheet", spy)
        # INST_HOLD_CHG 는 SF3 가 필요해 기본 구독(SF1·SEP)에서 빠진다
        config = _write_config(tmp_path, factors=["PER_TTM", "GP_A", "MOM_12_1", "INST_HOLD_CHG"])
        pbo = tmp_path / "pbo.json"
        pbo.write_text(json.dumps({"pbo": 0.1, "config": str(config)}), encoding="utf-8")
        out = tmp_path / "tearsheet.html"

        code = cli.main(
            ["report", "--store", str(file_store), "--config", str(config)]
            + ["--out", str(out), "--pbo", str(pbo)]
        )

        assert code == 0
        t_values = [float(t) for t in seen["ic_table"]["t"] if t != "nan"]
        assert t_values == sorted(t_values, reverse=True)
        assert seen["config_summary"]["팩터"] == "3"
        text = out.read_text(encoding="utf-8")
        assert text.startswith("<!DOCTYPE html>")
        assert "PBO 0.100" in text
