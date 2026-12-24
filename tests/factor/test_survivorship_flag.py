"""생존편향 플래그 — 스토어 메타데이터와 결과 경고 (이슈 #98 P2, 결정 D1).

무료 가격 소스는 폐지 종목을 거의 주지 않는다(`04-data-contract.md` §6: Yahoo 6.7%).
그런 스토어로 만든 숫자는 낙관 쪽으로 기울고 스스로 드러나지 않으므로(§1-b), 스토어에
`survivorship_biased=true` 를 남기고 리포트·`optimize`·`status` 가 경고를 찍어야 한다.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from opt_portfolio.factor import cli, tui
from opt_portfolio.factor.data.store import (
    META_SURVIVORSHIP_BIASED,
    SURVIVORSHIP_WARNING,
    PITStore,
    ReadOnlyStoreError,
)
from tests.factor.conftest import BENCH, populate


def _store(path: Path, *, biased: bool | None) -> Path:
    with PITStore(path) as store:
        populate(store)
        if biased is not None:
            store.set_store_meta(META_SURVIVORSHIP_BIASED, "true" if biased else "false")
    return path


@pytest.fixture(scope="module")
def biased_store(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _store(tmp_path_factory.mktemp("biased") / "s.duckdb", biased=True)


@pytest.fixture(scope="module")
def clean_store(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _store(tmp_path_factory.mktemp("clean") / "s.duckdb", biased=None)


def _config(directory: Path) -> Path:
    path = directory / "strategy.json"
    path.write_text(
        json.dumps(
            {
                "factors": ["GP_A", "MOM_12_1"],
                "universe": {
                    "index_membership": None,
                    "min_adv_usd": 0.0,
                    "exclude_distressed": False,
                },
                "backtest": {"n_stocks": 5, "rebalance": "ME"},
                "benchmark": BENCH,
            }
        ),
        encoding="utf-8",
    )
    return path


class TestStoreMeta:
    def test_roundtrip_and_overwrite(self, tmp_path: Path) -> None:
        with PITStore(tmp_path / "m.duckdb") as store:
            assert store.store_meta() == {}
            assert store.data_warnings() == []
            store.set_store_meta(META_SURVIVORSHIP_BIASED, "false")
            store.set_store_meta(META_SURVIVORSHIP_BIASED, "true")
            assert store.store_meta() == {META_SURVIVORSHIP_BIASED: "true"}
            assert store.data_warnings() == [SURVIVORSHIP_WARNING]

    def test_read_only_reads_but_refuses_writes(self, biased_store: Path) -> None:
        with PITStore(biased_store, read_only=True) as store:
            assert store.data_warnings() == [SURVIVORSHIP_WARNING]
            with pytest.raises(ReadOnlyStoreError):
                store.set_store_meta(META_SURVIVORSHIP_BIASED, "false")

    def test_old_store_without_meta_table(self, tmp_path: Path) -> None:
        """메타 테이블이 없는 옛 DB 를 읽기 전용으로 열어도 깨지지 않는다 (경고 없음)."""
        path = tmp_path / "old.duckdb"
        with PITStore(path) as store:
            store.conn.execute("DROP TABLE store_meta")
        with PITStore(path, read_only=True) as store:
            assert store.store_meta() == {}
            assert store.data_warnings() == []


class TestWarningsInOutput:
    def test_report_carries_warning(
        self, biased_store: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        out = tmp_path / "t.html"
        code = cli.main(
            ["report", "--store", str(biased_store), "--config", str(_config(tmp_path))]
            + ["--out", str(out)]
        )
        assert code == 0
        html = out.read_text(encoding="utf-8")
        assert "SURVIVORSHIP-BIASED DATA" in html
        assert "data-warning" in html
        assert "SURVIVORSHIP-BIASED DATA" in capsys.readouterr().out

    def test_report_without_flag_has_no_warning(self, clean_store: Path, tmp_path: Path) -> None:
        out = tmp_path / "t.html"
        cli.main(
            ["report", "--store", str(clean_store), "--config", str(_config(tmp_path))]
            + ["--out", str(out)]
        )
        assert "SURVIVORSHIP-BIASED" not in out.read_text(encoding="utf-8")

    def test_optimize_prints_warning(
        self,
        biased_store: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """walk-forward 본체는 바꿔치기한다 — 여기서 보는 것은 출력의 경고뿐이다."""
        from opt_portfolio.factor.optimize import walkforward

        fake = SimpleNamespace(
            folds=[1],
            n_trials_total=1,
            sharpe=lambda: 0.5,
            deflated_sharpe=lambda: 0.1,
            param_stability=lambda: pd.DataFrame({"w": [1.0]}),
            oos_returns=pd.Series(dtype=float),
        )
        monkeypatch.setattr(walkforward, "run_walk_forward", lambda *a, **k: fake)
        space = tmp_path / "space.json"
        space.write_text(json.dumps({"n_stocks": ["int", 5, 6]}), encoding="utf-8")

        code = cli.main(
            ["optimize", "--store", str(biased_store), "--config", str(_config(tmp_path))]
            + ["--space", str(space), "--trials", "1"]
        )

        assert code == 0
        out = capsys.readouterr().out
        assert out.count("SURVIVORSHIP-BIASED DATA") == 2  # 시작과 결과 아래
        assert out.rindex("SURVIVORSHIP-BIASED DATA") > out.index("Deflated Sharpe")

    def test_tui_store_screen_shows_the_warning(
        self, biased_store: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        tui.show_store(tui.Session(store=str(biased_store), config="unused.json"))
        assert "SURVIVORSHIP-BIASED DATA" in capsys.readouterr().out

    def test_status_shows_meta_and_warning(
        self, biased_store: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cli.main(["status", "--store", str(biased_store)]) == 0
        out = capsys.readouterr().out
        assert "survivorship_biased=true" in out
        assert "SURVIVORSHIP-BIASED DATA" in out
