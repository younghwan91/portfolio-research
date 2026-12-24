"""
설정 파일 스키마 — `factor/config_schema.py` 의 엄격한 로더.

두 가지를 고정한다.

1. **호환성**: `configs/` 의 모든 파일이 예전 로더(`cli._build_dataclass`, 이 파일에
   그대로 옮겨 둠)와 **같은 객체**로 읽힌다. repr 까지 같아야 한다 — float 자리의
   정수(`strategy_cost_guards.json` 의 `min_adv_usd: 1000000`)도 그대로 남는다.
2. **엄격함**: 모르는 키·틀린 타입·`__post_init__` 위반은 파일 경로와 키 경로를 담은
   오류로 멈춘다. `_` 로 시작하는 키는 주석이다.
"""

from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path
from typing import Any

import pytest

from opt_portfolio.factor.backtest.costs import CostModel
from opt_portfolio.factor.backtest.engine import BacktestConfig
from opt_portfolio.factor.cli import load_space, load_strategy
from opt_portfolio.factor.config_schema import (
    ConfigError,
    load_space_file,
    load_strategy_file,
    parse_space,
    parse_strategy,
)
from opt_portfolio.factor.pipeline import StrategyConfig
from opt_portfolio.factor.universe.filters import UniverseConfig

CONFIG_DIR = Path(__file__).resolve().parents[2] / "configs"
STRATEGY_FILES = sorted(CONFIG_DIR.glob("strategy*.json"))
SPACE_FILES = sorted(CONFIG_DIR.glob("space*.json"))


# ------------------------------------------------------------------ 예전 로더 (88c0cc6 의 cli.py)


def _legacy_build(cls: type, payload: dict[str, Any]) -> Any:
    names = {f.name for f in dataclasses.fields(cls)}
    unknown = set(payload) - names
    if unknown:
        raise SystemExit(f"{cls.__name__} 에 없는 설정 키: {sorted(unknown)}")
    coerced = {k: tuple(v) if isinstance(v, list) else v for k, v in payload.items()}
    return cls(**coerced)


def _legacy_load_strategy(path: Path) -> StrategyConfig:
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw = {k: v for k, v in raw.items() if not k.startswith("_")}  # 옛 로더에는 주석 키가 없었다
    universe = _legacy_build(UniverseConfig, raw.pop("universe", {}))
    bt_raw = raw.pop("backtest", {})
    cost = _legacy_build(CostModel, bt_raw.pop("cost", {}))
    backtest = _legacy_build(BacktestConfig, {**bt_raw, "cost": cost})
    raw.setdefault("factors", [])
    config: StrategyConfig = _legacy_build(
        StrategyConfig, {**raw, "universe": universe, "backtest": backtest}
    )
    return config


def _legacy_load_space(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {k: tuple(v) if isinstance(v, list) else v for k, v in raw.items()}


def _write(tmp_path: Path, payload: object, name: str = "strategy.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


# ------------------------------------------------------------------ 호환성


class TestShippedConfigsUnchanged:
    def test_configs_are_present(self) -> None:
        assert STRATEGY_FILES, "configs/strategy*.json 이 없다"
        assert SPACE_FILES, "configs/space*.json 이 없다"

    @pytest.mark.parametrize("path", STRATEGY_FILES, ids=lambda p: p.name)
    def test_strategy_loads_to_same_object(self, path: Path) -> None:
        new = load_strategy_file(path)
        old = _legacy_load_strategy(path)

        assert new == old
        assert repr(new) == repr(old), "값은 같아도 타입(tuple/list, int/float)이 달라졌다"

    @pytest.mark.parametrize("path", SPACE_FILES, ids=lambda p: p.name)
    def test_space_loads_to_same_object(self, path: Path) -> None:
        new = load_space_file(path)
        old = _legacy_load_space(path)

        assert new == old
        assert repr(new) == repr(old)

    def test_int_in_float_field_is_kept_as_is(self) -> None:
        config = load_strategy_file(CONFIG_DIR / "strategy_cost_guards.json")

        assert config.universe.min_adv_usd == 1_000_000
        assert type(config.universe.min_adv_usd) is int

    def test_missing_factors_defaults_to_empty(self, tmp_path: Path) -> None:
        path = _write(tmp_path, {"benchmark": "SPY"})

        assert load_strategy_file(path) == _legacy_load_strategy(path)
        assert load_strategy_file(path).factors == ()


def _every_field_set() -> StrategyConfig:
    """기본값이 아닌 값을 모든 필드에 넣은 설정 — 왕복 시험용."""
    return StrategyConfig(
        factors=("PER", "GP_A"),
        factor_weights={"PER": 2.0, "GP_A": 1.0},
        universe=UniverseConfig(
            exclude_holdings=True,
            extra_ptp_tickers=("ABC",),
            smallcap_bottom_pct=0.2,
            min_mcap_usd=1e8,
            max_mcap_usd=1e9,
            min_price_usd=3.0,
            min_adv_usd=5e5,
            sectors=("Technology",),
        ),
        backtest=BacktestConfig(
            n_stocks=25,
            rebalance="QE",
            weighting="hrp",
            max_weight=0.08,
            cov_window=126,
            cost=CostModel(
                commission_bps=5.0, slippage_bps=25.0, impact_coeff=0.1, portfolio_value=1e6
            ),
            ir_scale=0.05,
            view_confidence=0.7,
            max_sector_weight=0.3,
            hold_multiple=1.5,
        ),
        timing_ma_days=200,
        timing_reentry_days=3,
        target_vol=0.12,
        vol_window=42,
        vol_min_exposure=0.2,
        vol_max_exposure=1.0,
        benchmark="QQQ",
        signal_freq="ME",
        # select_top_k 와 함께 켤 수 없다(리뷰 PL-15) — 레짐 쪽 왕복은 기본값(False)으로 본다
        regime_conditional=False,
        select_top_k=3,
        select_method="residual",
        subscribed=("SF1", "SEP", "DAILY"),
    )


class TestRoundTrip:
    """dataclass → JSON → 로더 가 원래 객체로 돌아온다 — 모든 필드의 타입 힌트를 지난다."""

    @pytest.mark.parametrize(
        "config",
        [StrategyConfig(factors=("PER",)), _every_field_set()],
        ids=["defaults", "every-field-set"],
    )
    def test_strategy_round_trip(self, config: StrategyConfig) -> None:
        payload = json.loads(json.dumps(dataclasses.asdict(config)))

        assert parse_strategy(payload, source="<memory>") == config

    def test_space_round_trip(self) -> None:
        space = {"n_stocks": ["int", 10, 50], "weighting": ["cat", ["equal", "hrp"]]}

        parsed = parse_space(space, source="<memory>")

        assert parsed == {"n_stocks": ("int", 10, 50), "weighting": ("cat", ["equal", "hrp"])}


# ------------------------------------------------------------------ 엄격함 — strategy


class TestStrategyErrors:
    @pytest.mark.parametrize(
        ("payload", "key"),
        [
            ({"factors": ["PER"], "univrese": {}}, "univrese"),
            ({"universe": {"exclude_chinaa": True}}, "universe.exclude_chinaa"),
            ({"backtest": {"cost": {"slipage_bps": 1.0}}}, "backtest.cost.slipage_bps"),
        ],
    )
    def test_unknown_key_names_file_and_key(
        self, tmp_path: Path, payload: dict[str, Any], key: str
    ) -> None:
        path = _write(tmp_path, payload)

        with pytest.raises(ConfigError, match="없는 설정 키") as excinfo:
            load_strategy_file(path)

        assert str(path) in str(excinfo.value)
        assert key in str(excinfo.value)

    @pytest.mark.parametrize(
        ("payload", "key"),
        [
            ({"backtest": {"n_stocks": "20"}}, "backtest.n_stocks"),
            ({"backtest": {"n_stocks": 20.0}}, "backtest.n_stocks"),
            ({"backtest": {"cost": {"slippage_bps": "10"}}}, "backtest.cost.slippage_bps"),
            ({"universe": {"exclude_china": "yes"}}, "universe.exclude_china"),
            ({"universe": {"min_price_usd": True}}, "universe.min_price_usd"),
            ({"universe": []}, "universe"),
            ({"factors": "PER"}, "factors"),
            ({"factors": ["PER", 3]}, "factors[1]"),
            ({"factor_weights": {"PER": "x"}}, "factor_weights.PER"),
            ({"timing_reentry_days": None}, "timing_reentry_days"),
            ({"regime_conditional": 1}, "regime_conditional"),
            ({"benchmark": 5}, "benchmark"),
        ],
    )
    def test_wrong_type_names_file_and_key(
        self, tmp_path: Path, payload: dict[str, Any], key: str
    ) -> None:
        path = _write(tmp_path, payload)

        with pytest.raises(ConfigError) as excinfo:
            load_strategy_file(path)

        message = str(excinfo.value)
        assert message.startswith(f"{path}: "), message
        assert f"'{key}'" in message, message

    @pytest.mark.parametrize(
        "payload",
        [
            {"universe": {"min_mcap_usd": 2e9, "max_mcap_usd": 1e9}},
            {"universe": {"wics_industries": ["반도체"], "sectors": ["Technology"]}},
            {"backtest": {"hold_multiple": 0.5}},
        ],
    )
    def test_post_init_errors_carry_file_name(self, tmp_path: Path, payload: dict) -> None:
        path = _write(tmp_path, payload)

        with pytest.raises(ConfigError, match=re.escape(str(path))):
            load_strategy_file(path)

    def test_null_optional_is_accepted(self, tmp_path: Path) -> None:
        path = _write(tmp_path, {"timing_ma_days": None, "factor_weights": None})

        config = load_strategy_file(path)

        assert config.timing_ma_days is None
        assert config.factor_weights is None

    def test_invalid_json_names_file(self, tmp_path: Path) -> None:
        path = tmp_path / "broken.json"
        path.write_text('{"factors": ["PER",]}', encoding="utf-8")

        with pytest.raises(ConfigError, match=re.escape(str(path))):
            load_strategy_file(path)

    def test_top_level_must_be_object(self, tmp_path: Path) -> None:
        path = _write(tmp_path, ["PER"])

        with pytest.raises(ConfigError, match="객체"):
            load_strategy_file(path)

    def test_cli_boundary_turns_error_into_exit(self, tmp_path: Path) -> None:
        path = _write(tmp_path, {"backtest": {"n_stocks": "20"}})

        with pytest.raises(SystemExit, match=re.escape(str(path))):
            load_strategy(path)


class TestComments:
    """`_` 로 시작하는 키 — 방어 장치를 끈 이유를 설정 파일에 남기는 자리 (CLAUDE.md §1-b)."""

    def test_comment_keys_are_ignored_at_every_level(self, tmp_path: Path) -> None:
        plain = {
            "factors": ["PER"],
            "universe": {"min_price_usd": 0.0},
            "backtest": {"cost": {"slippage_bps": 0.0}},
        }
        noted = {
            "_note": "초소형 밴드 재현용",
            "factors": ["PER"],
            "universe": {"_why": "§5.5 재현 — 방어를 끈다", "min_price_usd": 0.0},
            "backtest": {"cost": {"_why": "슬리피지 0 은 실현 불가", "slippage_bps": 0.0}},
        }

        with_notes = load_strategy_file(_write(tmp_path, noted, "noted.json"))
        without = load_strategy_file(_write(tmp_path, plain, "plain.json"))

        assert with_notes == without

    def test_comment_keys_in_space_are_ignored(self) -> None:
        parsed = parse_space(
            {"_note": "격자 3점", "n_stocks": ["cat", [20, 30, 40]]}, source="<memory>"
        )

        assert parsed == {"n_stocks": ("cat", [20, 30, 40])}


# ------------------------------------------------------------------ 엄격함 — space


class TestSpaceErrors:
    def test_unknown_parameter_names_file_and_key(self, tmp_path: Path) -> None:
        path = _write(tmp_path, {"n_stock": ["int", 10, 20]}, "space.json")

        with pytest.raises(ConfigError, match="n_stock") as excinfo:
            load_space_file(path)

        assert str(path) in str(excinfo.value)

    def test_factor_weight_axes_are_allowed(self) -> None:
        parsed = parse_space({"w_PER": ["float", 0, 2]}, source="<memory>")

        assert parsed == {"w_PER": ("float", 0, 2)}

    @pytest.mark.parametrize(
        "axis",
        [
            "int",
            [],
            ["bogus", 1, 2],
            ["int", 1],
            ["int", 1.5, 3],
            ["int", True, 3],
            ["int", 5, 1],
            ["float", "a", 1.0],
            ["float", 0.1, 0.2, 0.3],
            ["cat", []],
            ["cat", "equal"],
        ],
    )
    def test_bad_axis_is_rejected(self, axis: object) -> None:
        with pytest.raises(ConfigError, match="n_stocks"):
            parse_space({"n_stocks": axis}, source="space.json")

    def test_cli_boundary_turns_error_into_exit(self, tmp_path: Path) -> None:
        path = _write(tmp_path, {"n_stocks": ["int", 50, 10]}, "space.json")

        with pytest.raises(SystemExit, match=re.escape(str(path))):
            load_space(path)
