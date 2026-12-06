"""
운영 설정 — 환경변수와 비밀값(API 키)의 단일 진입점.

환경변수를 읽는 곳이 흩어져 있으면 두 가지가 어긋난다. 우선순위(직판 키가
없으면 NDL 키)가 호출처마다 달라질 수 있고, 키가 문자열로 돌아다니다가
예외 메시지·로그·repr 에 그대로 찍힌다 (감사 3-1 이 바로 그 사고였다).
그래서 `src/`·`scripts/` 의 환경변수 읽기는 전부 `Settings.from_env()` 를
거치고, 키는 `Secret` 에 싸서 `repr`·`str`·f-string 어디서도 값이 나오지 않게 한다.

호출처의 명시적 `api_key=` 인자는 그대로 우선한다 — 이 모듈은 인자가 비었을 때의
기본값만 정한다.

표준 라이브러리만 쓰므로 어느 서브시스템이 import 해도 격리 규칙을 깨지 않는다.
"""

from __future__ import annotations

import hmac
import os
from collections.abc import Mapping
from dataclasses import dataclass, field

#: Sharadar 직판 API 키 환경변수 (1순위).
SHARADAR_API_KEY_ENV = "SHARADAR_API_KEY"

#: Nasdaq Data Link API 키 환경변수 — 직판 키가 비었을 때의 폴백.
NDL_API_KEY_ENV = "NASDAQ_DATA_LINK_API_KEY"

#: FMP API 키 환경변수.
FMP_API_KEY_ENV = "FMP_API_KEY"

#: Sharadar 키를 찾는 순서. 먼저 나온 비어 있지 않은 값을 쓴다.
SHARADAR_KEY_ORDER: tuple[str, ...] = (SHARADAR_API_KEY_ENV, NDL_API_KEY_ENV)

#: 가려진 비밀값의 표시 문자열. 길이·앞뒤 글자도 드러내지 않는다.
MASK = "**********"


class Secret:
    """repr·str 에서 값을 가리는 비밀 문자열 래퍼.

    값은 `reveal()` 로만 꺼낸다. `str()`·f-string·`repr()` 은 값이 있으면
    `MASK`, 없으면 빈 문자열을 보인다 — 설정됐는지는 알 수 있지만 값은 새지 않는다.
    """

    __slots__ = ("_value",)

    def __init__(self, value: str = "") -> None:
        """비밀값을 감싼다.

        Args:
            value: 원래 값. 빈 문자열이면 '설정 안 됨'.
        """
        self._value = value

    def reveal(self) -> str:
        """원래 값을 돌려준다. HTTP 요청 파라미터를 만들 때만 쓴다.

        Returns:
            감싼 문자열 그대로.
        """
        return self._value

    def __bool__(self) -> bool:
        """값이 비어 있지 않은가.

        Returns:
            값이 있으면 True.
        """
        return bool(self._value)

    def __str__(self) -> str:
        """가린 표시.

        Returns:
            값이 있으면 `MASK`, 없으면 빈 문자열.
        """
        return MASK if self._value else ""

    def __repr__(self) -> str:
        """가린 repr — dataclass 의 자동 repr 이 이것을 쓴다.

        Returns:
            `Secret('**********')` 또는 `Secret('')`.
        """
        return f"Secret({str(self)!r})"

    def __eq__(self, other: object) -> bool:
        """값이 같은 `Secret` 끼리만 같다 (상수 시간 비교).

        Args:
            other: 비교 대상.

        Returns:
            둘 다 `Secret` 이고 값이 같으면 True.
        """
        if not isinstance(other, Secret):
            return NotImplemented
        return hmac.compare_digest(self._value.encode(), other._value.encode())

    def __hash__(self) -> int:
        """값 기반 해시 — frozen dataclass 필드로 쓸 수 있게.

        Returns:
            값의 해시.
        """
        return hash(self._value)


def redact(text: str, *secrets: Secret | str) -> str:
    """문자열에서 비밀값이 나온 자리를 전부 `MASK` 로 바꾼다.

    예외 메시지처럼 남이 만든 문자열을 출력하기 직전에 쓴다. requests 의 예외
    문자열은 쿼리스트링(api_key 포함)을 담은 전체 URL 을 싣는다.

    Args:
        text: 검사할 문자열.
        *secrets: 가릴 값. 빈 값은 건너뛴다.

    Returns:
        비밀값을 가린 문자열.
    """
    for secret in secrets:
        value = secret.reveal() if isinstance(secret, Secret) else secret
        if value:
            text = text.replace(value, MASK)
    return text


@dataclass(frozen=True)
class Settings:
    """환경에서 읽은 운영 설정. 자동 repr 이 `Secret` 의 가린 repr 을 쓴다.

    Attributes:
        sharadar_api_key: Sharadar 키 (`SHARADAR_KEY_ORDER` 순서로 찾은 값).
        sharadar_api_key_source: 그 키를 읽은 환경변수 이름. 없으면 None.
        fmp_api_key: FMP 키.
    """

    sharadar_api_key: Secret = field(default_factory=Secret)
    sharadar_api_key_source: str | None = None
    fmp_api_key: Secret = field(default_factory=Secret)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Settings:
        """환경변수에서 설정을 읽는다. 호출할 때마다 새로 읽는다 (캐시 없음).

        Args:
            environ: 읽을 매핑. None 이면 `os.environ` — 테스트는 dict 를 넘긴다.

        Returns:
            읽은 설정. 없는 키는 빈 `Secret` 이다 (예외를 던지지 않는다 —
            CSV 적재·읽기 명령은 키 없이 돈다).
        """
        env = os.environ if environ is None else environ
        source = next((name for name in SHARADAR_KEY_ORDER if env.get(name)), None)
        return cls(
            sharadar_api_key=Secret(env[source] if source else ""),
            sharadar_api_key_source=source,
            fmp_api_key=Secret(env.get(FMP_API_KEY_ENV, "")),
        )
