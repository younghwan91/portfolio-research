"""가격·성장·가속·수급 라이브러리 회귀 테스트 — 이슈 #96 (G-lib-b).

각 테스트가 고정하는 리뷰 ID 를 docstring 에 적었다. 전부 예전 코드에서 실패한다.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import pytest

import opt_portfolio.factor.library  # noqa: F401  (레지스트리 등록)
from opt_portfolio.constants import TRADING_DAYS_PER_YEAR
from opt_portfolio.factor.dsl import expr as expr_mod
from opt_portfolio.factor.dsl.context import MissingDataError, PanelContext
from opt_portfolio.factor.dsl.expr import F, GridError
from opt_portfolio.factor.dsl.registry import REGISTRY
from opt_portfolio.factor.library._quarterly_ops import (
    FillZeroAfterFirst,
    QuarterlyRolling,
    avg_balance,
)
from opt_portfolio.factor.library.acceleration import ma_momentum_accel
from opt_portfolio.factor.library.price import RSI, Beta, DownsideStd, sharpe_expr, sortino_expr

DAYS = pd.bdate_range("2020-01-01", periods=300)


def _daily_ctx(close: pd.DataFrame, meta: dict[str, pd.Series] | None = None) -> PanelContext:
    """`close` 하나만 든 일별 컨텍스트.

    Args:
        close: (date × ticker) 프레임 — 가격이든 수익률이든 `F.close` 로 읽힌다.
        meta: 컨텍스트 meta (예: `benchmark_return`).

    Returns:
        일별 그리드 `PanelContext`.
    """
    return PanelContext(daily={"close": close}, meta=meta or {})


# ------------------------------------------------------------------ RSI (PR-2)


class TestRSI:
    def test_window_without_losses_is_100(self) -> None:
        """PR-2: 하락 없는 창은 NaN 이 아니라 100 — 가장 과매수인 종목이 빠지지 않는다."""
        idx = DAYS[:40]
        close = pd.DataFrame(
            {
                "UP": np.linspace(10.0, 50.0, len(idx)),
                "MIX": 10.0 + np.sin(np.arange(len(idx))),
                "FLAT": np.full(len(idx), 10.0),
            },
            index=idx,
        )
        rsi = RSI(F.close, 14).eval(_daily_ctx(close)).data

        up = rsi["UP"].dropna()
        assert len(up) >= 20
        assert (up == 100.0).all()
        mix = rsi["MIX"].dropna()
        assert ((mix > 0.0) & (mix < 100.0)).all()
        # 상승·하락이 모두 0 이면 RS 가 정의되지 않는다 — 100 으로 만들지 않는다.
        assert rsi["FLAT"].isna().all()


# --------------------------------------------------------- 하방편차·Sortino (PR-3)


class TestDownsideDeviation:
    def test_semi_deviation_uses_all_observations(self) -> None:
        """PR-3: 하방편차 = sqrt(mean(min(r, 0)²)), 분모는 창의 전체 관측 수."""
        idx = DAYS[:60]
        returns = pd.DataFrame(
            {"LOSER": np.full(len(idx), -0.01), "MIXED": np.tile([0.02, -0.01], len(idx) // 2)},
            index=idx,
        )
        dd = DownsideStd(F.close, 20).eval(_daily_ctx(returns)).data

        # 예전 구현(음수끼리의 표본표준편차)은 둘 다 0 이었다.
        assert dd["LOSER"].iloc[-1] == pytest.approx(0.01)
        assert dd["MIXED"].iloc[-1] == pytest.approx(np.sqrt(0.5 * 0.01**2))

    def test_steady_loser_has_finite_sortino(self) -> None:
        """PR-3: 매일 같은 폭으로 잃는 종목의 Sortino 는 NaN 이 아니라 −√252."""
        close = pd.DataFrame({"LOSER": 100.0 * 0.99 ** np.arange(60.0)}, index=DAYS[:60])
        sortino = sortino_expr(20).eval(_daily_ctx(close)).data

        assert sortino["LOSER"].iloc[-1] == pytest.approx(-(TRADING_DAYS_PER_YEAR**0.5))


# ------------------------------------------------------------------ 베타 (PR-5)


class TestBeta:
    @staticmethod
    def _ctx() -> PanelContext:
        """시장 변동성이 창 앞쪽(종목 상장 전)에서 3배 큰 컨텍스트.

        Returns:
            `FULL`(전 기간)·`LATE`(후반만) 종목 수익률이 정확히 1.5 × 시장인 컨텍스트.
        """
        rng = np.random.default_rng(5)
        half = len(DAYS) // 2
        mkt = np.concatenate([rng.normal(0.0, 0.03, half), rng.normal(0.0, 0.01, half)])
        late = np.where(np.arange(len(DAYS)) < half, np.nan, 1.5 * mkt)
        returns = pd.DataFrame({"FULL": 1.5 * mkt, "LATE": late}, index=DAYS)
        return _daily_ctx(returns, {"benchmark_return": pd.Series(mkt, index=DAYS)})

    def test_beta_uses_common_sample(self) -> None:
        """PR-5: 분산도 공통 관측일로 — 상장 직후 종목의 베타가 틀어지지 않는다."""
        beta = Beta(F.close, 200).eval(self._ctx()).data

        assert beta["FULL"].iloc[-1] == pytest.approx(1.5, rel=1e-6)
        # 예전 구현: cov(공통 150일) / var(시장 200일, 고변동 50일 포함) ≈ 0.6
        assert beta["LATE"].iloc[-1] == pytest.approx(1.5, rel=1e-6)

    def test_missing_benchmark_is_missing_data_error(self) -> None:
        """PR-5: 벤치마크 결측은 다른 필드 결측과 같은 `MissingDataError` 다."""
        ctx = _daily_ctx(pd.DataFrame({"A": np.zeros(len(DAYS))}, index=DAYS))
        with pytest.raises(MissingDataError, match="benchmark_return"):
            Beta(F.close, 60).eval(ctx)

    def test_ticker_indexed_benchmark_is_rejected(self) -> None:
        """PR-5: (ticker → 값) meta 를 벤치마크로 가리키면 조용히 NaN 이 아니라 에러."""
        ctx = _daily_ctx(
            pd.DataFrame({"A": np.zeros(len(DAYS))}, index=DAYS),
            {"benchmark_return": pd.Series({"A": 0.01})},
        )
        with pytest.raises(TypeError, match="날짜 인덱스"):
            Beta(F.close, 60).eval(ctx)


# ------------------------------------------------------- 공통 부분식 공유 (PR-7)


class TestSharedSubexpression:
    @staticmethod
    def _ctx() -> PanelContext:
        """종목 3개의 무작위 가격 경로.

        Returns:
            일별 그리드 `PanelContext`.
        """
        rng = np.random.default_rng(7)
        close = 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.02, (len(DAYS), 3)), axis=0))
        return _daily_ctx(pd.DataFrame(close, index=DAYS, columns=["A", "B", "C"]))

    def test_sharpe_momentum_value_is_unchanged(self) -> None:
        """PR-7: `Diff` 로 바꿔도 값은 `x - x.lag(d)` 와 같다."""
        ctx = self._ctx()
        new = REGISTRY.get("SHARPE_MOM_20D").expr.eval(ctx).data
        old = (sharpe_expr(20) - sharpe_expr(20).lag(20)).eval(ctx).data
        pd.testing.assert_frame_equal(new, old, check_freq=False)

    def test_sharpe_momentum_evaluates_rolling_once(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """PR-7: 샤프 식(롤링 평균 + 롤링 표준편차)을 한 번만 평가한다 — 예전에는 4회."""
        calls: list[str] = []
        original = expr_mod.Rolling.eval

        def counting(self: expr_mod.Rolling, ctx: PanelContext) -> expr_mod.Panel:
            calls.append(self.how)
            return original(self, ctx)

        monkeypatch.setattr(expr_mod.Rolling, "eval", counting)
        REGISTRY.get("SHARPE_MOM_20D").expr.eval(self._ctx())
        assert sorted(calls) == ["mean", "std"]


# ------------------------------------------------- 이동평균 가속 (AC-1·AC-2)


class TestMovingAverageAcceleration:
    def test_equal_windows_are_rejected(self) -> None:
        """AC-1: short == long 이면 MA 비율이 항상 1 이라 팩터가 상수 0 이다."""
        with pytest.raises(ValueError, match="short == long"):
            ma_momentum_accel(3, 3, 10)
        assert "MA_ACCEL_3_3_10" not in REGISTRY

    def test_non_positive_period_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="1 이상"):
            ma_momentum_accel(0, 12, 5)

    def test_inverse_ratio_factor_documents_its_sign(self) -> None:
        """AC-2: 분자가 더 긴 비율은 추세 강도의 역수라는 점이 팩터 노트에 남아 있다."""
        assert "역수" in REGISTRY.get("MA_ACCEL_10_1_5").notes


# --------------------------------------------------------- 분기 연산 (QO-1·2·3)


def _quarterly_ctx(fields: dict[str, pd.DataFrame]) -> PanelContext:
    """분기 필드들과 SF1 공시일(분기말 + 45일)을 든 컨텍스트.

    Args:
        fields: {필드명: (calendardate × ticker) 프레임}. 첫 프레임의 모양으로 공시일을 만든다.

    Returns:
        분기 그리드 `PanelContext`.
    """
    like = next(iter(fields.values()))
    avail = pd.DataFrame(
        {t: like.index + pd.Timedelta(days=45) for t in like.columns}, index=like.index
    )
    return PanelContext(quarterly=fields, availability=avail)


class TestQuarterlyOps:
    def test_rolling_rejects_window_below_min_periods(self) -> None:
        """QO-1: window < 4 면 평가 시점이 아니라 생성 시점에 막는다."""
        with pytest.raises(ValueError, match="4분기 이상"):
            QuarterlyRolling(F.netinc, window=3, how="std")

    def test_rolling_rejects_unknown_aggregation(self) -> None:
        """QO-2: 집계 이름 오타는 생성 시점에 막는다."""
        with pytest.raises(ValueError, match="stdev"):
            QuarterlyRolling(F.netinc, window=8, how="stdev")  # type: ignore[arg-type]

    def test_avg_balance_skips_missing_quarter(self, caplog: pytest.LogCaptureFixture) -> None:
        """QO-3: 분기 행이 빠지면 '직전 행' 이 아니라 '직전 분기' 를 쓴다(없으면 NaN)."""
        idx = pd.DatetimeIndex(["2020-03-31", "2020-06-30", "2020-12-31", "2021-03-31"])
        assets = pd.DataFrame({"A": [1.0, 2.0, 4.0, 8.0]}, index=idx)
        with caplog.at_level(logging.WARNING):
            out = avg_balance(F.assets).eval(_quarterly_ctx({"assets": assets})).data

        # 2020-12-31 의 직전 분기(2020-09-30)는 없다 — 예전에는 2020-06-30 과 평균해 3.0.
        expected = pd.Series([np.nan, 1.5, np.nan, 6.0], index=idx, name="A")
        pd.testing.assert_series_equal(out["A"], expected, check_freq=False)
        assert any("빠진 분기말 1개" in r.getMessage() for r in caplog.records)

    def test_contiguous_quarters_are_unchanged(self, caplog: pytest.LogCaptureFixture) -> None:
        idx = pd.date_range("2020-03-31", periods=4, freq="QE")
        assets = pd.DataFrame({"A": [1.0, 2.0, 4.0, 8.0]}, index=idx)
        with caplog.at_level(logging.WARNING):
            out = avg_balance(F.assets).eval(_quarterly_ctx({"assets": assets})).data

        assert out["A"].tolist()[1:] == [1.5, 3.0, 6.0]
        assert not caplog.records

    def test_rolling_counts_calendar_quarters(self) -> None:
        """QO-3: 분기 롤링 창도 달력 분기 기준 — 빠진 분기는 관측 수에서 빠진다."""
        full = pd.date_range("2019-03-31", "2020-12-31", freq="QE")
        idx = full.drop(pd.Timestamp("2020-06-30"))
        netinc = pd.DataFrame({"A": np.arange(1.0, len(idx) + 1.0)}, index=idx)
        out = QuarterlyRolling(F.netinc, window=4, how="sum")
        data = out.eval(_quarterly_ctx({"netinc": netinc})).data

        # 2020-12-31 의 4분기 창(2020Q1~Q4)에는 3개뿐 → min_periods 4 미달. 예전에는 행 4개 합.
        assert np.isnan(data["A"].iloc[-1])
        assert data["A"].loc["2019-12-31"] == pytest.approx(1.0 + 2.0 + 3.0 + 4.0)

    def test_avg_balance_on_daily_grid_raises(self) -> None:
        """QO-3: 일별 표현식에 걸면 '전일·당일 평균' 을 조용히 만들지 않는다."""
        close = pd.DataFrame({"A": np.ones(10)}, index=DAYS[:10])
        with pytest.raises(GridError):
            avg_balance(F.close).eval(_daily_ctx(close))


# ------------------------------------------------------------ 내부자 순매수 (FP-1)


class TestInsiderNetBuy:
    @staticmethod
    def _ctx() -> tuple[PanelContext, pd.DatetimeIndex]:
        """거래 없는 분기·미수록 종목·늦게 잡힌 종목이 섞인 SF2 컨텍스트.

        Returns:
            (SF1·SF2 공시일을 든 분기 컨텍스트, 분기 인덱스).
        """
        idx = pd.date_range("2020-03-31", periods=6, freq="QE")
        insider = pd.DataFrame(
            {
                "A": [100.0, np.nan, 50.0, np.nan, 20.0, 30.0],  # 거래 없는 분기가 끼어 있다
                "B": [np.nan] * 6,  # SF2 에 한 번도 안 잡힌 종목
                "C": [np.nan, np.nan, 10.0, 20.0, 30.0, 40.0],  # 2020Q3 에 처음 잡힘
            },
            index=idx,
        )
        shares = pd.DataFrame(1000.0, index=idx, columns=insider.columns)
        sf1 = pd.DataFrame({t: idx + pd.Timedelta(days=45) for t in insider.columns}, index=idx)
        sf2 = pd.DataFrame({t: idx + pd.Timedelta(days=3) for t in insider.columns}, index=idx)
        ctx = PanelContext(
            quarterly={"insider_net_shares": insider, "sharesbas": shares},
            availability=sf1,
            availability_by_source={"SF1": sf1, "SF2": sf2.where(insider.notna())},
        )
        return ctx, idx

    def test_quarter_without_trades_counts_as_zero(self) -> None:
        """FP-1: 4분기 중 거래 없는 분기가 있어도 TTM 이 NaN 이 되지 않는다."""
        ctx, idx = self._ctx()
        out = REGISTRY.get("INSIDER_NET_BUY").expr.eval(ctx)

        assert out.data.loc[idx[3], "A"] == pytest.approx((100.0 + 50.0) / 1000.0)
        assert out.data.loc[idx[5], "A"] == pytest.approx((50.0 + 20.0 + 30.0) / 1000.0)
        assert out.data.loc[idx[5], "C"] == pytest.approx(100.0 / 1000.0)
        # 첫 관측 전 분기는 '거래 없음' 인지 알 수 없다 — 0 으로 채우지 않는다.
        assert np.isnan(out.data.loc[idx[4], "C"])
        assert out.data["B"].isna().all()

    def test_filled_quarter_becomes_known_after_quarter_end(self) -> None:
        """FP-1: 채운 분기의 공시일은 분기말 + 3일, SF1 과 섞이면 늦은 쪽."""
        ctx, idx = self._ctx()
        filled = FillZeroAfterFirst(F.insider_net_shares).eval(ctx)
        assert filled.avail is not None
        assert filled.avail.loc[idx[1], "A"] == idx[1] + pd.Timedelta(days=3)
        assert pd.isna(filled.avail.loc[idx[1], "C"])  # 첫 관측 전

        out = REGISTRY.get("INSIDER_NET_BUY").expr.eval(ctx)
        assert out.avail is not None
        assert out.avail.loc[idx[3], "A"] == idx[3] + pd.Timedelta(days=45)
