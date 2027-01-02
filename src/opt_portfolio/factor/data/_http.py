"""
벤더 REST 어댑터(지금은 Sharadar)가 쓰는 HTTP 규칙 — GET → JSON 과 재시도 정책.

키를 숨기는 오류 메시지·영구 요청 오류 분류·urllib3 로그 상한(리뷰 SH-12)·재시도 로그(SH-15)가
어댑터마다 사본으로 있으면 한쪽만 고쳐진다 — 삭제된 FMP 어댑터의 사본이 실제로 둘 다
놓쳤다. 숫자(타임아웃·재시도 횟수)는 `limits.py`, 예외 클래스는 `provider.py`.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any, ParamSpec, TypeVar

from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from opt_portfolio.factor.data.limits import (
    HTTP_TIMEOUT_S,
    RETRY_BACKOFF_MAX_S,
    RETRY_BACKOFF_MULTIPLIER,
    RETRY_MAX_ATTEMPTS,
)
from opt_portfolio.factor.data.provider import APIHTTPError, APIRequestError, TransientAPIError

_P = ParamSpec("_P")
_R = TypeVar("_R")


def _transient_retry(
    log: logging.Logger,
) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """`TransientAPIError` 만 최대 5회 지수 백오프로 재시도하는 tenacity 데코레이터.

    Args:
        log: 재시도 직전 WARNING 을 남길 로거 (어댑터 모듈의 것).

    Returns:
        `_fetch` 에 거는 데코레이터. 함수마다 따로 `Retrying` 을 만든다.
    """
    return retry(
        retry=retry_if_exception_type(TransientAPIError),
        wait=wait_exponential(multiplier=RETRY_BACKOFF_MULTIPLIER, max=RETRY_BACKOFF_MAX_S),
        stop=stop_after_attempt(RETRY_MAX_ATTEMPTS),
        # 재시도가 일어났는지 로그로 남긴다 (리뷰 SH-15). 메시지에는 키 없는 예외 문자열만 실린다
        before_sleep=before_sleep_log(log, logging.WARNING),
        reraise=True,
    )


def _default_get_json(url: str, params: dict[str, Any]) -> dict[str, Any] | list[Any]:
    """HTTP GET → JSON. 오류 메시지에 쿼리스트링(api_key)을 절대 담지 않는다.

    requests 의 HTTPError·ConnectionError·Timeout 문자열은 키가 든 전체 URL 을
    담고, CLI 는 예외를 잡지 않아 트레이스백이 터미널·Airflow 로그에 그대로
    남는다. 그래서 `url`(쿼리 없는 기본 URL)만 남기고 `from None` 으로 원인
    체인을 끊는다. `resp.url` 도 키를 담으므로 쓰지 않는다.

    키는 여전히 쿼리스트링으로 간다 (헤더 인증을 벤더가 받는지 실측 기록이 없다, CLAUDE.md §4).
    `urllib3` 는 요청 경로(키 포함)를 DEBUG 로, 응답 헤더가 깨지면 전체 URL 을 WARNING 으로 남긴다.
    요청 전에 `urllib3` 로거를 INFO 이상으로 묶고 남는 기록의 키를 가린다 (`_cap_urllib3_logging`,
    리뷰 SH-12).

    잘못된 URL·스킴처럼 다시 보내도 같은 결과인 요청 오류는 재시도하지 않는다
    (`APIRequestError`). 예전에는 `RequestException` 전부를 일시 오류로 보고 5회 재시도했다.

    Args:
        url: 쿼리스트링 없는 기본 URL. 오류 메시지에는 이것만 담는다.
        params: 쿼리 파라미터 (api_key 포함).

    Returns:
        해석된 JSON 응답 (dict 또는 list).

    Raises:
        TransientAPIError: 연결 오류·타임아웃, HTTP 429/5xx, JSON 해석 실패 (재시도 대상).
        APIRequestError: 잘못된 URL·스킴·헤더 (재시도하지 않는다).
        APIHTTPError: 429 를 뺀 HTTP 4xx.
    """
    import requests

    _cap_urllib3_logging()
    permanent = (
        requests.exceptions.InvalidURL,
        requests.exceptions.InvalidSchema,
        requests.exceptions.MissingSchema,
        requests.exceptions.InvalidHeader,
        requests.exceptions.URLRequired,
    )
    try:
        resp = requests.get(url, params=params, timeout=HTTP_TIMEOUT_S)
    except permanent as exc:
        raise APIRequestError(f"{type(exc).__name__}: {url}") from None
    except requests.RequestException as exc:
        raise TransientAPIError(f"{type(exc).__name__}: {url}") from None
    if resp.status_code == 429 or resp.status_code >= 500:
        raise TransientAPIError(f"HTTP {resp.status_code}: {url}")
    if resp.status_code >= 400:
        raise APIHTTPError(f"HTTP {resp.status_code} {resp.reason}: {url}")
    try:
        payload: dict[str, Any] | list[Any] = resp.json()
    except ValueError:  # JSONDecodeError 포함 — 잘린 본문은 다시 받으면 된다
        raise TransientAPIError(f"응답 JSON 해석 실패 (잘린 본문?): {url}") from None
    return payload


def _cap_urllib3_logging() -> None:
    """`urllib3` 로거의 실효 레벨을 INFO 이상으로 올리고, 남는 기록에서 키를 가린다.

    `urllib3.connectionpool` 은 요청마다 쿼리스트링이 붙은 경로를 DEBUG 로 남긴다. 키가
    쿼리스트링에 있으므로, 사용자가 루트 로깅을 DEBUG 로 내리면 키가 로그 파일·Airflow
    로그로 샌다. INFO 이상(경고·오류)은 남기되 `api_key=` 값을 가린다 — `urllib3.connection` 은
    응답 헤더를 못 읽으면 전체 URL 을 WARNING 으로 남긴다. 필터는 하위 로거로 이어지지 않으므로
    URL 을 남기는 두 로거에 직접 건다.
    """
    urllib3_logger = logging.getLogger("urllib3")
    if urllib3_logger.getEffectiveLevel() < logging.INFO:
        urllib3_logger.setLevel(logging.INFO)
    for name in ("urllib3.connection", "urllib3.connectionpool"):
        logging.getLogger(name).addFilter(_redact_api_key)  # 같은 필터는 한 번만 걸린다


def _redact_api_key(record: logging.LogRecord) -> bool:
    """로그 레코드의 `api_key=` 값을 `***` 로 바꾼다. 레코드는 항상 남긴다."""
    message = record.getMessage()
    if "api_key=" in message:
        record.msg = re.sub(r"api_key=[^&\s)'\"]*", "api_key=***", message)
        record.args = ()
    return True
