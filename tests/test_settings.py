"""
공용 설정·상수 모듈 — `opt_portfolio.settings` · `opt_portfolio.constants`.

비밀값은 어떤 문자열 표현(repr·str·f-string·예외 메시지)으로도 새면 안 된다
(감사 3-1). 환경변수 우선순위는 어댑터가 따로 읽던 시절과 같아야 한다.
"""

from __future__ import annotations

import pytest

from opt_portfolio import config, constants
from opt_portfolio.settings import (
    FMP_API_KEY_ENV,
    MASK,
    NDL_API_KEY_ENV,
    SHARADAR_API_KEY_ENV,
    Secret,
    Settings,
    redact,
)

_KEY = "sk-live-SECRET-9f8e7d"


class TestFromEnv:
    def test_reads_all_keys(self) -> None:
        env = {SHARADAR_API_KEY_ENV: "direct", FMP_API_KEY_ENV: "fmp"}

        settings = Settings.from_env(env)

        assert settings.sharadar_api_key.reveal() == "direct"
        assert settings.sharadar_api_key_source == SHARADAR_API_KEY_ENV
        assert settings.fmp_api_key.reveal() == "fmp"

    def test_ndl_is_fallback_only(self) -> None:
        only_ndl = Settings.from_env({NDL_API_KEY_ENV: "ndl"})
        both = Settings.from_env({SHARADAR_API_KEY_ENV: "direct", NDL_API_KEY_ENV: "ndl"})

        assert only_ndl.sharadar_api_key.reveal() == "ndl"
        assert only_ndl.sharadar_api_key_source == NDL_API_KEY_ENV
        assert both.sharadar_api_key.reveal() == "direct"

    def test_empty_direct_key_falls_back_like_before(self) -> None:
        """예전 `os.environ.get(A) or os.environ.get(B)` 와 같다 — 빈 값은 없는 것."""
        settings = Settings.from_env({SHARADAR_API_KEY_ENV: "", NDL_API_KEY_ENV: "ndl"})

        assert settings.sharadar_api_key.reveal() == "ndl"

    def test_missing_keys_are_empty_not_errors(self) -> None:
        settings = Settings.from_env({})

        assert not settings.sharadar_api_key
        assert settings.sharadar_api_key_source is None
        assert settings.fmp_api_key.reveal() == ""

    def test_default_reads_process_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(SHARADAR_API_KEY_ENV, raising=False)
        monkeypatch.setenv(NDL_API_KEY_ENV, "from-env")
        monkeypatch.setenv(FMP_API_KEY_ENV, "fmp-env")

        settings = Settings.from_env()

        assert settings.sharadar_api_key.reveal() == "from-env"
        assert settings.fmp_api_key.reveal() == "fmp-env"


class TestMasking:
    @pytest.fixture
    def settings(self) -> Settings:
        return Settings.from_env({SHARADAR_API_KEY_ENV: _KEY, FMP_API_KEY_ENV: _KEY})

    def test_repr_and_str_hide_keys(self, settings: Settings) -> None:
        for text in (repr(settings), str(settings), f"{settings}", f"{settings!r}"):
            assert _KEY not in text
            assert MASK in text

    def test_secret_formats_masked(self) -> None:
        secret = Secret(_KEY)

        assert _KEY not in repr(secret)
        assert str(secret) == MASK
        assert f"{secret}" == MASK
        assert f"{secret!s:>12}".strip() == MASK

    def test_exception_message_hides_key(self, settings: Settings) -> None:
        with pytest.raises(RuntimeError) as excinfo:
            raise RuntimeError(f"요청 실패: {settings} / {settings.sharadar_api_key}")

        assert _KEY not in str(excinfo.value)
        assert _KEY not in repr(excinfo.value)

    def test_unset_secret_is_distinguishable(self) -> None:
        assert repr(Secret()) == "Secret('')"
        assert repr(Secret("x")) == f"Secret({MASK!r})"

    def test_redact_scrubs_foreign_strings(self) -> None:
        message = f"ConnectionError: https://api.example/v1?api_key={_KEY}&format=json"

        cleaned = redact(message, Secret(_KEY), "", Secret())

        assert _KEY not in cleaned
        assert cleaned.endswith(f"api_key={MASK}&format=json")

    def test_secret_equality_by_value(self) -> None:
        assert Secret("a") == Secret("a")
        assert Secret("a") != Secret("b")
        assert Secret("a") != "a"
        assert hash(Secret("a")) == hash(Secret("a"))


class TestConstants:
    def test_market_conventions(self) -> None:
        assert constants.TRADING_DAYS_PER_YEAR == 252
        assert constants.TRADING_DAYS_PER_MONTH == 21
        assert constants.MONTHS_PER_YEAR == 12
        assert constants.BPS_PER_UNIT == 10_000.0

    def test_legacy_config_reexports_single_definition(self) -> None:
        """기존 import 경로(`config.RISK_FREE_RATE`)가 같은 값을 본다."""
        assert config.RISK_FREE_RATE == constants.RISK_FREE_RATE == 0.05
        assert config.MOMENTUM.TRADING_DAYS_PER_YEAR == constants.TRADING_DAYS_PER_YEAR
        assert config.MOMENTUM.TRADING_DAYS_PER_MONTH == constants.TRADING_DAYS_PER_MONTH
