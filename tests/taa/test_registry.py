from __future__ import annotations

from opt_portfolio.taa.registry import MA_OVERLAY, N_TRIALS, REGISTERED, TRANCHE

EXPECTED = {
    "spy",
    "static_60_40",
    "vaa_g4",
    "baa_agg",
    "baa_bal",
    "baa_agg_ma",
    "baa_bal_ma",
    "baa_bal_tranche",
    "baa_bal_ma_tranche",
}


class TestRegistry:
    def test_exactly_nine_configurations(self) -> None:
        """DSR 의 n_trials 가 9 다. 늘리면 관문이 무의미해진다."""
        assert len(REGISTERED) == 9
        assert set(REGISTERED) == EXPECTED

    def test_n_trials_stays_coupled_to_registry_count(self) -> None:
        """N_TRIALS 는 len(REGISTERED) 에서 유도된다.

        회귀 테스트: 새 구성이 추가되었으나 N_TRIALS 가 수동 갱신되지 않아
        DSR 관문이 잘못된 시행 횟수로 동작하는 경우를 잡는다.
        """
        assert N_TRIALS == len(REGISTERED), (
            f"N_TRIALS={N_TRIALS} but len(REGISTERED)={len(REGISTERED)}. "
            "DSR gate expects the actual trial count."
        )

    def test_vaa_uses_13612w_for_selection(self) -> None:
        assert REGISTERED["vaa_g4"].selection == "13612w"

    def test_baa_uses_sma13_for_selection(self) -> None:
        assert REGISTERED["baa_agg"].selection == "sma13"
        assert REGISTERED["baa_bal"].selection == "sma13"

    def test_vaa_canary_equals_its_offensive_universe(self) -> None:
        """VAA 의 병 — 경보기와 투자 대상이 같다."""
        spec = REGISTERED["vaa_g4"]
        assert set(spec.canary) == set(spec.offensive)

    def test_baa_canary_differs_from_offensive(self) -> None:
        """BAA 의 해법 — 분리한다."""
        spec = REGISTERED["baa_agg"]
        assert set(spec.canary) != set(spec.offensive)

    def test_baa_has_cash_dual_momentum_vaa_does_not(self) -> None:
        assert REGISTERED["baa_bal"].cash_ticker == "BIL"
        assert REGISTERED["vaa_g4"].cash_ticker is None

    def test_baa_balanced_holds_six_offensive_three_defensive(self) -> None:
        spec = REGISTERED["baa_bal"]
        assert spec.top_n_offensive == 6
        assert spec.top_n_defensive == 3

    def test_variant_flags_reference_registered_names(self) -> None:
        assert MA_OVERLAY <= set(REGISTERED)
        assert TRANCHE <= set(REGISTERED)

    def test_variants_live_on_the_spec(self) -> None:
        """TR-3 회귀: 오버레이·트랜치는 스펙 필드다 — 구성 9 는 둘 다 가진다.

        이름 집합 디스패치는 구성 9 가 구성 8 의 복제본이 된 결함의 구조적 원인이었다.
        `MA_OVERLAY`·`TRANCHE` 는 이제 스펙에서 유도한 요약이다.
        """
        assert MA_OVERLAY == {"baa_agg_ma", "baa_bal_ma", "baa_bal_ma_tranche"}
        assert TRANCHE == {"baa_bal_tranche", "baa_bal_ma_tranche"}
        both = REGISTERED["baa_bal_ma_tranche"]
        assert both.ma_overlay
        assert both.n_tranches == 4
        assert not REGISTERED["baa_bal"].ma_overlay
        assert REGISTERED["baa_bal"].n_tranches == 1

    def test_variants_share_the_base_selection_rules(self) -> None:
        """변형은 오버레이·트랜치 필드만 다르다 — 나머지 선언이 같아야 비교가 성립한다."""
        base = REGISTERED["baa_bal"]
        for name in ("baa_bal_ma", "baa_bal_tranche", "baa_bal_ma_tranche"):
            variant = REGISTERED[name]
            assert variant.tickers() == base.tickers()
            assert variant.offensive == base.offensive
            assert variant.top_n_offensive == base.top_n_offensive
            assert variant.top_n_defensive == base.top_n_defensive

    def test_static_baseline_has_no_signals(self) -> None:
        assert REGISTERED["static_60_40"].static_weights == {"SPY": 0.6, "IEF": 0.4}
        assert REGISTERED["spy"].static_weights == {"SPY": 1.0}
