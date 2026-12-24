"""
유니버스 필터 — 방어 필터가 조용히 꺼지거나 조용히 줄이지 않는가 (리뷰 UF·SEC, 감사 A 1-21).

CLAUDE.md §1-b: 낙관적인 방향의 어긋남은 스스로 드러나지 않는다. 켠 필터의 입력이 없을 때
필터를 건너뛰면 백테스트는 페니스톡·비유동 종목·금융주가 섞인 채 "성공" 한다. 그래서
입력 부재는 예외, 필터별 제외 수는 로그로 남긴다.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import pytest

from opt_portfolio.factor.dsl.context import MissingDataError, PanelContext
from opt_portfolio.factor.universe.filters import (
    ADV_MIN_PERIODS,
    ADV_WINDOW_DAYS,
    UniverseConfig,
    build_universe,
)
from opt_portfolio.factor.universe.sectors import wics_mask

DATES = pd.bdate_range("2024-01-01", periods=10)
TICKERS = ["AAA", "BANK", "CHN", "PTPLP", "HOLD", "TINY"]
#: TINY 만 페니스톡($2)
PRICES = {"AAA": 10.0, "BANK": 10.0, "CHN": 10.0, "PTPLP": 10.0, "HOLD": 10.0, "TINY": 2.0}
#: BANK 가 가장 작다 — 백분위 기준(필터 전/후)을 가르는 데 쓴다
MCAPS = {"AAA": 2e8, "BANK": 1e8, "CHN": 3e8, "PTPLP": 4e8, "HOLD": 5e8, "TINY": 6e8}
META = {
    "sector": {
        "AAA": "Technology",
        "BANK": "Financial Services",
        "CHN": "Technology",
        "PTPLP": "Energy",
        "HOLD": "Industrials",
        "TINY": "Technology",
    },
    "industry": {
        "AAA": "Software - Application",
        "BANK": "Banks - Regional",
        "CHN": "Software - Infrastructure",
        "PTPLP": "Oil & Gas Midstream",
        "HOLD": "Conglomerates",
        "TINY": "Software - Application",
    },
    "name": {
        "AAA": "Alpha Inc",
        "BANK": "Bank Corp",
        "CHN": "China Soft Ltd",
        "PTPLP": "Pipe Partners L.P.",
        "HOLD": "Big Holdings Inc",
        "TINY": "Tiny Inc",
    },
    "location": {
        "AAA": "California; U.S.A",
        "BANK": "New York; U.S.A",
        "CHN": "Beijing, China",
        "PTPLP": "Texas; U.S.A",
        "HOLD": "Ohio; U.S.A",
        "TINY": "Nevada; U.S.A",
    },
}

#: 일별·메타 필터를 전부 끈 설정 — 테스트마다 하나씩 켠다
_ALL_OFF = {
    "exclude_financials": False,
    "exclude_china": False,
    "exclude_ptp": False,
    "exclude_distressed": False,
    "min_price_usd": 0.0,
    "min_adv_usd": 0.0,
}


def _config(**overrides: object) -> UniverseConfig:
    """모든 필터를 끈 설정에 overrides 만 켠다.

    Args:
        **overrides: 바꿀 UniverseConfig 필드.

    Returns:
        설정.
    """
    return UniverseConfig(index_membership=None, **{**_ALL_OFF, **overrides})


def _mcap() -> pd.DataFrame:
    """종목마다 매일 같은 시총 프레임.

    Returns:
        (date × ticker) 시총.
    """
    return pd.DataFrame({t: MCAPS[t] for t in TICKERS}, index=DATES)


def _ctx(
    drop_daily: tuple[str, ...] = (),
    drop_meta: tuple[str, ...] = (),
    mcap: pd.DataFrame | None = None,
    meta: dict[str, pd.Series] | None = None,
) -> PanelContext:
    """6종목 × 10거래일 컨텍스트. 일부 일별 패널·메타 키를 뺄 수 있다.

    Args:
        drop_daily: 뺄 일별 필드.
        drop_meta: 뺄 메타 키.
        mcap: 시총 프레임을 바꿀 때.
        meta: 메타를 통째로 바꿀 때.

    Returns:
        컨텍스트 (분기 재무 없음).
    """
    close = pd.DataFrame({t: PRICES[t] for t in TICKERS}, index=DATES)
    daily = {
        "close": close,
        "closeunadj": close.copy(),
        "volume": pd.DataFrame(1e6, index=DATES, columns=TICKERS),
        "mcap": mcap if mcap is not None else _mcap(),
    }
    if meta is None:
        meta = {key: pd.Series(values) for key, values in META.items()}
    return PanelContext(
        daily={k: v for k, v in daily.items() if k not in drop_daily},
        quarterly={},
        meta={k: v for k, v in meta.items() if k not in drop_meta},
    )


def _last(mask: pd.DataFrame) -> set[str]:
    return set(mask.columns[mask.iloc[-1].to_numpy(dtype=bool)])


class TestDefaultsOnFullContext:
    def test_default_filters_remove_the_special_tickers(self) -> None:
        mask = build_universe(
            _ctx(), UniverseConfig(index_membership=None, exclude_distressed=False)
        )

        # BANK 금융, CHN 중국, PTPLP 사명 L.P., TINY $2 — 지주사 필터는 기본 off
        assert _last(mask) == {"AAA", "HOLD"}

    def test_output_has_close_shape_and_static_exclusion_holds_every_day(self) -> None:
        """감사 B-12: 정적 마스크를 브로드캐스트해도 결과 모양·값이 같다."""
        ctx = _ctx()
        mask = build_universe(ctx, _config(exclude_financials=True))

        assert mask.index.equals(ctx.daily["close"].index)
        assert mask.columns.equals(ctx.daily["close"].columns)
        assert mask.dtypes.eq(bool).all()
        assert not mask["BANK"].any()
        assert mask.drop(columns="BANK").all().all()


class TestMissingInputsRaise:
    """리뷰 UF-1 · 감사 A 1-21: 켠 필터의 입력이 없으면 필터를 끄지 않고 멈춘다."""

    def test_min_price_without_closeunadj_raises(self) -> None:
        """A 1-21: 예전에는 수정 종가로 조용히 대체했다 — 과거 종목을 대량으로 떨어뜨린다."""
        with pytest.raises(MissingDataError, match="closeunadj"):
            build_universe(_ctx(drop_daily=("closeunadj",)), _config(min_price_usd=5.0))

    def test_min_price_off_does_not_need_closeunadj(self) -> None:
        mask = build_universe(_ctx(drop_daily=("closeunadj",)), _config())
        assert mask.all().all()

    def test_adv_without_volume_raises(self) -> None:
        with pytest.raises(MissingDataError, match="volume"):
            build_universe(_ctx(drop_daily=("volume",)), _config(min_adv_usd=1e6))

    @pytest.mark.parametrize(
        "overrides",
        [{"min_mcap_usd": 1e8}, {"max_mcap_usd": 1e9}, {"smallcap_bottom_pct": 0.2}],
    )
    def test_mcap_filters_without_mcap_raise(self, overrides: dict[str, float]) -> None:
        with pytest.raises(MissingDataError, match="mcap"):
            build_universe(_ctx(drop_daily=("mcap",)), _config(**overrides))

    @pytest.mark.parametrize(
        ("key", "overrides"),
        [
            ("sector", {"exclude_financials": True}),
            ("location", {"exclude_china": True}),
            ("name", {"exclude_ptp": True}),
            ("name", {"exclude_holdings": True}),
            ("sector", {"sectors": ("Technology",)}),
            ("industry", {"wics_industries": ("소프트웨어",)}),
        ],
    )
    def test_meta_filter_without_meta_key_raises(
        self, key: str, overrides: dict[str, object]
    ) -> None:
        with pytest.raises(MissingDataError, match=key):
            build_universe(_ctx(drop_meta=(key,)), _config(**overrides))

    def test_all_missing_meta_counts_as_missing(self) -> None:
        """키는 있어도 값이 전부 결측이면 필터는 모든 종목을 통과시킨다 — 부재와 같다."""
        meta = {key: pd.Series(values) for key, values in META.items()}
        meta["location"] = pd.Series(None, index=TICKERS, dtype=object)
        with pytest.raises(MissingDataError, match="location"):
            build_universe(_ctx(meta=meta), _config(exclude_china=True))

    def test_default_config_on_bare_context_raises(self) -> None:
        """테스트용 빈 메타 컨텍스트에서 기본 설정이 조용히 통과하던 경로."""
        bare = PanelContext(daily={"close": pd.DataFrame(10.0, index=DATES, columns=TICKERS)})
        with pytest.raises(MissingDataError):
            build_universe(bare, UniverseConfig(index_membership=None))

    def test_everything_off_needs_only_close(self) -> None:
        bare = PanelContext(daily={"close": pd.DataFrame(10.0, index=DATES, columns=TICKERS)})
        assert build_universe(bare, _config()).all().all()


class TestExclusionLogging:
    """리뷰 UF-2: 필터마다 몇 셀·몇 종목을 뺐는지 로그로 남긴다(CLAUDE.md §1)."""

    def test_each_filter_logs_its_exclusions(self, caplog: pytest.LogCaptureFixture) -> None:
        caplog.set_level(logging.INFO, logger="opt_portfolio.factor.universe.filters")

        build_universe(_ctx(), _config(min_price_usd=5.0))

        messages = [r.getMessage() for r in caplog.records]
        assert any(
            "[min_price_usd]" in m and "−10" in m and "전 기간 제외 1종목" in m for m in messages
        ), messages

    def test_missing_mcap_is_excluded_from_band_and_logged(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """시총 결측은 밴드에서 제외된다(확인된 시총만 판정) — 그 규모를 로그로 드러낸다."""
        caplog.set_level(logging.INFO, logger="opt_portfolio.factor.universe.filters")
        mcap = _mcap()
        mcap["AAA"] = np.nan

        mask = build_universe(_ctx(mcap=mcap), _config(min_mcap_usd=1.0))

        assert "AAA" not in _last(mask)
        assert _last(mask) == set(TICKERS) - {"AAA"}
        assert any("시총 결측 10셀(1종목)" in r.getMessage() for r in caplog.records)


class TestConfigValidation:
    """리뷰 UF-7: 오타·범위 밖 값이 0종목 유니버스를 조용히 만들지 않는다."""

    def test_sector_typo_raises(self) -> None:
        with pytest.raises(ValueError, match="Technolgy"):
            build_universe(_ctx(), _config(sectors=("Technolgy",)))

    def test_known_sector_selects_it(self) -> None:
        mask = build_universe(_ctx(), _config(sectors=("Technology",)))
        assert _last(mask) == {"AAA", "CHN", "TINY"}

    @pytest.mark.parametrize(
        "overrides",
        [
            {"smallcap_bottom_pct": 0.0},
            {"smallcap_bottom_pct": 1.5},
            {"smallcap_bottom_pct": float("nan")},
            {"min_price_usd": -1.0},
            {"min_adv_usd": -1.0},
            {"min_mcap_usd": -1.0},
            {"max_mcap_usd": float("nan")},
        ],
    )
    def test_out_of_range_values_are_rejected(self, overrides: dict[str, float]) -> None:
        with pytest.raises(ValueError, match=next(iter(overrides))):
            _config(**overrides)

    def test_full_range_smallcap_is_accepted(self) -> None:
        assert _config(smallcap_bottom_pct=1.0).smallcap_bottom_pct == 1.0


class TestSmallcapPercentile:
    def test_percentile_is_over_all_tickers_before_other_filters(self) -> None:
        """
        리뷰 UF-8: 백분위는 금융주 제외 전 6종목 기준이다. 하위 40% = BANK·AAA →
        금융 제외 뒤 AAA 만 남는다. 필터 뒤 5종목 기준이었다면 CHN(2/5)도 남았을 것이다.
        """
        mask = build_universe(_ctx(), _config(smallcap_bottom_pct=0.4, exclude_financials=True))
        assert _last(mask) == {"AAA"}


class TestAdvWindow:
    def test_window_constants(self) -> None:
        """이름 붙인 창 — 바꾸면 유니버스와 E안 수치가 달라진다."""
        assert (ADV_WINDOW_DAYS, ADV_MIN_PERIODS) == (20, 5)

    def test_first_days_before_min_periods_are_excluded(self) -> None:
        mask = build_universe(_ctx(), _config(min_adv_usd=1e6))

        assert not mask.iloc[: ADV_MIN_PERIODS - 1].any().any()
        assert mask.iloc[ADV_MIN_PERIODS - 1 :].all().all()


class TestWicsMask:
    """리뷰 SEC-2: 매핑이 데이터 표기와 어긋나 0종목이 되면 경고한다."""

    SECTOR = pd.Series(META["sector"])
    INDUSTRY = pd.Series(META["industry"])

    def test_unmatched_wics_warns(self, caplog: pytest.LogCaptureFixture) -> None:
        caplog.set_level(logging.WARNING, logger="opt_portfolio.factor.universe.sectors")

        mask = wics_mask(self.SECTOR, self.INDUSTRY, ["디스플레이"])

        assert not mask.any()
        messages = [r.getMessage() for r in caplog.records]
        assert any("디스플레이" in m for m in messages), messages
        assert any("0종목" in m for m in messages), messages

    def test_matched_wics_does_not_warn(self, caplog: pytest.LogCaptureFixture) -> None:
        caplog.set_level(logging.WARNING, logger="opt_portfolio.factor.universe.sectors")

        mask = wics_mask(self.SECTOR, self.INDUSTRY, ["소프트웨어", "에너지"])

        assert set(mask[mask].index) == {"AAA", "CHN", "TINY", "PTPLP"}
        assert not caplog.records

    def test_unknown_wics_raises(self) -> None:
        with pytest.raises(KeyError, match="없는산업"):
            wics_mask(self.SECTOR, self.INDUSTRY, ["없는산업"])
