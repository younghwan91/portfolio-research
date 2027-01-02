"""
`configs/` 의 즉시 실행용 설정이 실제로 열리는지 검증한다.

이 설정들의 존재 이유는 "구독한 날 바로 optimize 를 돌린다"이다.
설정이 코드와 어긋나 그날 실패하면 존재 의미가 없으므로, 팩터 이름 오타나
스키마 변경이 여기서 먼저 깨지게 한다.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from opt_portfolio.factor.cli import load_space, load_strategy
from opt_portfolio.factor.optimize.search import sample_params

CONFIG_DIR = Path(__file__).resolve().parents[2] / "configs"


@pytest.fixture(scope="module")
def strategy():
    import opt_portfolio.factor.library  # noqa: F401  (레지스트리 등록)

    return load_strategy(CONFIG_DIR / "strategy.json")


class TestShippedStrategy:
    def test_loads(self, strategy) -> None:
        assert strategy.factors, "팩터 목록이 비었다"

    def test_every_factor_name_exists(self, strategy) -> None:
        """오타 난 팩터 이름은 resolved_factors() 에서 조용히 빠진다."""
        assert len(strategy.resolved_factors()) == len(strategy.factors), (
            "레지스트리에 없거나 구독 데이터셋으로 계산 불가한 팩터가 있다"
        )

    def test_covers_multiple_categories(self, strategy) -> None:
        """한 카테고리에 몰린 조합은 멀티팩터가 아니다."""
        categories = {s.category for s in strategy.resolved_factors()}
        assert len(categories) >= 4, f"카테고리가 {categories} 뿐이다"


class TestEveryShippedConfig:
    """
    `strategy.json` 하나만 검증하면 나머지 17개는 **실행할 때** 깨진다.
    풀 히스토리 walk-forward 는 한 번에 몇 시간이라, 로딩 오류를 그때 알면
    그 시간을 통째로 버린다.
    """

    @pytest.mark.parametrize(
        "path", sorted(CONFIG_DIR.glob("strategy*.json")), ids=lambda p: p.name
    )
    def test_strategy_loads_and_resolves_every_factor(self, path: Path) -> None:
        import opt_portfolio.factor.library  # noqa: F401

        config = load_strategy(path)
        unresolved = len(config.factors) - len(config.resolved_factors())

        assert not unresolved, f"{path.name}: 팩터 {unresolved}개가 레지스트리에 없다"

    @pytest.mark.parametrize(
        "path", sorted(CONFIG_DIR.glob("strategy*.json")), ids=lambda p: p.name
    )
    def test_universe_is_point_in_time(self, path: Path) -> None:
        """#145: 미래 정보가 섞이는 편입('sp500_ever')을 쓰지 않고, 밴드 설정은 지수 조건을 명시한다.

        `index_membership` 의 기본값은 시점 기준 S&P 500 이다. 시총 밴드 설정이 이 키를 빠뜨리면
        초소형 밴드에 S&P 500 조건이 겹쳐 후보가 거의 사라진다 — 의도를 키로 적게 한다.
        """
        from opt_portfolio.factor.universe.membership import LOOKAHEAD_MEMBERSHIPS

        config = load_strategy(path)
        raw = json.loads(path.read_text(encoding="utf-8"))["universe"]
        band = raw.get("min_mcap_usd") is not None or raw.get("max_mcap_usd") is not None

        assert config.universe.index_membership not in LOOKAHEAD_MEMBERSHIPS
        if band:
            assert "index_membership" in raw, f"{path.name}: 밴드 설정인데 index_membership 이 없다"

    @pytest.mark.parametrize("path", sorted(CONFIG_DIR.glob("space*.json")), ids=lambda p: p.name)
    def test_space_loads_and_is_known_to_pipeline(self, path: Path) -> None:
        from opt_portfolio.factor.pipeline import BACKTEST_PARAM_KEYS

        space = load_space(path)
        unknown = {k for k in space if k not in BACKTEST_PARAM_KEYS and not k.startswith("w_")}

        assert not unknown, f"{path.name}: 파이프라인이 모르는 탐색 키 {sorted(unknown)}"


class TestShippedSpace:
    def test_space_is_samplable(self) -> None:
        space = load_space(CONFIG_DIR / "space.json")
        params = sample_params(space, np.random.default_rng(0))

        assert set(params) == set(space), "탐색 공간 키와 샘플 키가 다르다"

    def test_space_keys_are_accepted_by_pipeline(self) -> None:
        """
        pipeline.evaluator 는 모르는 키에 KeyError 를 낸다 (조용한 오타 방지).
        여기 키가 그 화이트리스트 안에 있어야 optimize 가 첫 폴드에서 죽지 않는다.
        """
        from opt_portfolio.factor.pipeline import BACKTEST_PARAM_KEYS

        space = load_space(CONFIG_DIR / "space.json")
        unknown = {k for k in space if k not in BACKTEST_PARAM_KEYS and not k.startswith("w_")}

        assert not unknown, f"파이프라인이 모르는 탐색 키: {sorted(unknown)}"
