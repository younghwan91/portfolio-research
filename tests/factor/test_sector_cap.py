"""
섹터 비중 상한 — 팩터는 섹터 중립화하는데 포트폴리오는 그렇지 않았다.

`neutralize=("sector",)` 는 **스코어**에서 섹터 효과를 뺀다. 그런데 상위 N을
고르고 나면 그 결과가 한 섹터에 몰릴 수 있고, 아무도 그걸 보지 않았다.
실측: 채택 전략의 현재 보유 19종목 중 6종목(32%)이 Technology 였다.

섹터 쏠림은 팩터 베팅이 아니라 **의도하지 않은 매크로 베팅**이다.
금리가 움직이면 그 하나로 포트폴리오가 결정된다.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import pytest

from opt_portfolio.factor.portfolio.weights import cap_sector_weights

WEIGHTS_LOGGER = "opt_portfolio.factor.portfolio.weights"


@pytest.fixture
def concentrated():
    weights = pd.Series({"A": 0.2, "B": 0.2, "C": 0.2, "D": 0.2, "E": 0.2})
    sectors = pd.Series({"A": "Tech", "B": "Tech", "C": "Tech", "D": "Energy", "E": "Health"})
    return weights, sectors


class TestCapSectorWeights:
    def test_caps_the_dominant_sector(self, concentrated) -> None:
        weights, sectors = concentrated

        capped = cap_sector_weights(weights, sectors, max_sector_weight=0.4)

        tech = capped[sectors == "Tech"].sum()
        assert tech == pytest.approx(0.4)

    def test_still_sums_to_one(self, concentrated) -> None:
        weights, sectors = concentrated

        capped = cap_sector_weights(weights, sectors, max_sector_weight=0.4)

        assert capped.sum() == pytest.approx(1.0)

    def test_excess_goes_to_other_sectors(self, concentrated) -> None:
        weights, sectors = concentrated

        capped = cap_sector_weights(weights, sectors, max_sector_weight=0.4)

        assert capped["D"] > weights["D"], "잘린 비중이 다른 섹터로 가지 않았다"

    def test_within_sector_proportions_preserved(self) -> None:
        """섹터를 자르되 그 안의 상대 비중은 유지한다 — 스코어 순서를 뒤집지 않는다."""
        weights = pd.Series({"A": 0.4, "B": 0.2, "C": 0.4})
        sectors = pd.Series({"A": "Tech", "B": "Tech", "C": "Energy"})

        capped = cap_sector_weights(weights, sectors, max_sector_weight=0.3)

        assert capped["A"] / capped["B"] == pytest.approx(weights["A"] / weights["B"])

    def test_no_change_when_already_within_cap(self, concentrated) -> None:
        weights, sectors = concentrated

        capped = cap_sector_weights(weights, sectors, max_sector_weight=0.9)

        pd.testing.assert_series_equal(capped, weights, check_names=False)

    def test_missing_sector_is_its_own_bucket(self) -> None:
        """섹터를 모르는 종목을 한 덩어리로 묶어 잘라내면 안 된다."""
        weights = pd.Series({"A": 0.5, "B": 0.5})
        sectors = pd.Series({"A": None, "B": None})

        capped = cap_sector_weights(weights, sectors, max_sector_weight=0.4)

        assert capped.sum() == pytest.approx(1.0)
        assert capped["A"] == pytest.approx(0.5)

    def test_infeasible_cap_falls_back(self) -> None:
        """섹터 수 × 상한 < 1 이면 만족 불가 — 조용히 이상한 값을 내지 않는다."""
        weights = pd.Series({"A": 0.5, "B": 0.5})
        sectors = pd.Series({"A": "Tech", "B": "Tech"})

        capped = cap_sector_weights(weights, sectors, max_sector_weight=0.3)

        assert capped.sum() == pytest.approx(1.0)

    def test_infeasible_cap_warns(self, caplog: pytest.LogCaptureFixture) -> None:
        """리뷰 WT-8 — 만족 불가능한 상한을 끄면서 로그가 없었다 (CLAUDE.md §1-b)."""
        weights = pd.Series({"A": 0.5, "B": 0.5})
        sectors = pd.Series({"A": "Tech", "B": "Tech"})

        with caplog.at_level(logging.WARNING, logger=WEIGHTS_LOGGER):
            capped = cap_sector_weights(weights, sectors, max_sector_weight=0.3)

        assert capped is weights
        assert "섹터 상한을 적용하지 않는다" in caplog.text


class TestSectorAndNameCapTogether:
    """리뷰 WT-1 — 섹터에서 잘린 몫을 받은 종목이 종목 상한을 넘던 결함."""

    def test_receivers_respect_name_cap(self) -> None:
        # 옛 구현: Tech 0.6 → 0.4 로 자르고 남는 0.2 를 다른 섹터에 비례로 더해
        # E 가 0.10 → 0.15 가 됐다 (종목 상한 0.12 위반). 이제 E 는 0.12 에 멈추고
        # 나머지가 F~J 로 간다.
        tech = dict.fromkeys("ABCD", 0.15)
        weights = pd.Series(tech | {"E": 0.10} | dict.fromkeys("FGHIJ", 0.06))
        sectors = pd.Series(dict.fromkeys("ABCD", "Tech") | {t: f"S{t}" for t in "EFGHIJ"})

        capped = cap_sector_weights(weights, sectors, max_sector_weight=0.4, max_weight=0.12)

        assert capped.sum() == pytest.approx(1.0)
        assert capped.max() <= 0.12 + 1e-9
        assert capped[list("ABCD")].tolist() == pytest.approx([0.1] * 4)
        assert capped["E"] == pytest.approx(0.12)
        assert capped[list("FGHIJ")].tolist() == pytest.approx([0.096] * 5)

    def test_jointly_infeasible_keeps_sector_cap_and_warns(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        # configs/strategy_quantus_sectorcap.json 꼴: 20종목 균등, Tech 8종목, 상한 6%·25%.
        # 12 × 6% + 25% = 97% < 100% 라 두 상한을 동시에 지킬 수 없다 — 섹터 상한을 지키고
        # 종목 상한(6.25% > 6%)을 넘긴다는 사실을 경고로 남긴다.
        names = [f"T{i}" for i in range(20)]
        weights = pd.Series(0.05, index=names)
        sectors = pd.Series(["Tech"] * 8 + [f"S{i // 3}" for i in range(12)], index=names)

        with caplog.at_level(logging.WARNING, logger=WEIGHTS_LOGGER):
            capped = cap_sector_weights(weights, sectors, max_sector_weight=0.25, max_weight=0.06)

        assert capped[sectors == "Tech"].sum() == pytest.approx(0.25)
        assert capped[sectors != "Tech"].tolist() == pytest.approx([0.0625] * 12)
        assert "동시에 만족할 수 없다" in caplog.text

    def test_default_has_no_name_cap(self, concentrated) -> None:
        weights, sectors = concentrated

        capped = cap_sector_weights(weights, sectors, max_sector_weight=0.4)

        assert capped[["D", "E"]].tolist() == pytest.approx([0.3, 0.3])


class TestZeroWeightReceivers:
    """리뷰 WT-2 — 받을 종목이 전부 비중 0 이면 축소 전 비중으로 되돌아가던 결함."""

    def test_sector_cap_holds_when_only_zero_weights_remain(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        # 옛 구현은 {0.9, 0.1, 0.0} 을 그대로 돌려줘 Tech 가 100% 였다
        weights = pd.Series({"A": 0.9, "B": 0.1, "C": 0.0})
        sectors = pd.Series({"A": "Tech", "B": "Tech", "C": "Energy"})

        with caplog.at_level(logging.WARNING, logger=WEIGHTS_LOGGER):
            capped = cap_sector_weights(weights, sectors, max_sector_weight=0.5)

        assert capped.tolist() == pytest.approx([0.45, 0.05, 0.5])
        assert "비중 0 종목" in caplog.text

    def test_non_finite_weight_rejected(self) -> None:
        weights = pd.Series({"A": np.nan, "B": 0.5, "C": 0.5})
        sectors = pd.Series({"A": "Tech", "B": "Tech", "C": "Energy"})

        with pytest.raises(ValueError, match="유한하지 않은"):
            cap_sector_weights(weights, sectors, max_sector_weight=0.6)
