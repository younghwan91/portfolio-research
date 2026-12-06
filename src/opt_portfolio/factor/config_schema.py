"""
설정 파일 스키마 — `configs/strategy*.json` · `configs/space*.json` 의 엄격한 로더.

스키마의 정의는 dataclass 자체다 (`StrategyConfig` → `UniverseConfig`·
`BacktestConfig` → `CostModel`). 이 모듈은 필드 이름과 타입 힌트를 읽어 JSON 을
검사할 뿐, 필드 목록을 따로 적지 않는다 — 필드를 더하면 로더가 저절로 따라온다.

검사 규칙:

- **모르는 키는 에러.** 오타 난 키를 조용히 무시하면 그 설정은 기본값으로 돈다
  (`CLAUDE.md` §1). 메시지에 파일 경로와 키 경로(`backtest.cost.slipage_bps`)를 담는다.
- **타입이 틀리면 에러.** bool 자리에 문자열, int 자리에 실수 등. 단 float 자리의
  정수(`1000000`)는 받는다 — 값은 바꾸지 않고 그대로 넘긴다 (기존 로더와 같은 객체).
- **JSON 배열은 tuple 로.** `tuple[str, ...]` 필드의 원소 타입도 검사한다.
- **`_` 로 시작하는 키는 주석이다.** 어느 깊이에서든 건너뛴다. 방어 장치를 끈 이유
  (`CLAUDE.md` §1-b)를 설정 파일 안에 남기는 자리다 — 예: `"_note": "슬리피지 0 은
  §5.5 재현용"`.

dataclass 의 `__post_init__` 검증(시총 밴드 역전 등)이 던지는 `ValueError` 도 파일
경로를 붙인 `ConfigError` 로 바꿔 던진다.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import types
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Union, get_args, get_origin, get_type_hints

from opt_portfolio.factor.optimize.search import ParamSpace
from opt_portfolio.factor.pipeline import BACKTEST_PARAM_KEYS, StrategyConfig

logger = logging.getLogger(__name__)

#: 이 접두사로 시작하는 키는 주석 — 로더가 건너뛴다 (어느 깊이에서든).
COMMENT_PREFIX = "_"

#: space.json 축 유형 → 원소 개수 (유형 이름 포함).
SPACE_AXIS_LENGTH: dict[str, int] = {"int": 3, "float": 3, "cat": 2}

#: space.json 에서 팩터 가중치 축을 나타내는 키 접두사 (`w_<팩터명>`).
FACTOR_WEIGHT_PREFIX = "w_"


class ConfigError(ValueError):
    """설정 파일이 스키마에 맞지 않는다. 메시지는 파일 경로와 키 경로로 시작한다."""


# ------------------------------------------------------------------ 공통


def read_json_object(path: str | Path) -> dict[str, Any]:
    """JSON 파일을 읽어 최상위 객체(dict)를 돌려준다.

    Args:
        path: JSON 파일 경로.

    Returns:
        최상위 JSON 객체.

    Raises:
        FileNotFoundError: 파일이 없을 때 (그대로 전파).
        ConfigError: JSON 문법 오류이거나 최상위가 객체가 아닐 때.
    """
    text = Path(path).read_text(encoding="utf-8")
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"{path}: JSON 해석 실패 (줄 {exc.lineno}, 열 {exc.colno}): {exc.msg}"
        ) from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: 최상위는 JSON 객체여야 합니다 ({_json_type(raw)})")
    return raw


def strip_comments(payload: Mapping[str, Any], *, source: str, path: str = "") -> dict[str, Any]:
    """`COMMENT_PREFIX` 로 시작하는 키를 뺀 사본을 만든다 (이 깊이만).

    Args:
        payload: JSON 객체.
        source: 오류·로그 메시지용 파일 경로.
        path: 이 객체의 키 경로. 최상위면 빈 문자열.

    Returns:
        주석 키를 뺀 새 dict. 원본은 바꾸지 않는다.
    """
    notes = [k for k in payload if k.startswith(COMMENT_PREFIX)]
    if notes:
        logger.debug("%s: %s 의 주석 키 %s 를 건너뛴다", source, path or "<최상위>", notes)
    return {k: v for k, v in payload.items() if not k.startswith(COMMENT_PREFIX)}


def build_dataclass(cls: type[Any], payload: object, *, source: str, path: str = "") -> Any:
    """JSON 객체 → dataclass. 필드 이름·타입 힌트로 검사하고 중첩 dataclass 는 재귀한다.

    Args:
        cls: 만들 dataclass 타입.
        payload: JSON 에서 읽은 값. 객체(dict)여야 한다.
        source: 오류 메시지용 파일 경로.
        path: 이 객체의 키 경로 (예: `"backtest.cost"`). 최상위면 빈 문자열.

    Returns:
        `cls(**검사한 값)` 인스턴스. JSON 에 없는 필드는 dataclass 기본값을 쓴다.

    Raises:
        ConfigError: 객체가 아니거나, 모르는 키·틀린 타입이 있거나,
            생성자(`__post_init__` 포함)가 `TypeError`·`ValueError` 를 던질 때.
    """
    where = path or "<최상위>"
    if not isinstance(payload, dict):
        raise ConfigError(f"{source}: '{where}' 는 JSON 객체여야 합니다 ({_json_type(payload)})")
    data = strip_comments(payload, source=source, path=path)
    fields = {f.name for f in dataclasses.fields(cls) if f.init}
    unknown = sorted(set(data) - fields)
    if unknown:
        keys = [_join(path, k) for k in unknown]
        raise ConfigError(
            f"{source}: {cls.__name__} 에 없는 설정 키: {keys} (허용: {sorted(fields)})"
        )
    hints = get_type_hints(cls)
    kwargs = {
        key: _coerce(value, hints[key], source=source, path=_join(path, key))
        for key, value in data.items()
    }
    try:
        return cls(**kwargs)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{source}: '{where}' ({cls.__name__}): {exc}") from exc


def _coerce(value: object, hint: Any, *, source: str, path: str) -> object:
    """값 하나를 타입 힌트에 맞춰 검사한다. 배열 → tuple 외에는 값을 바꾸지 않는다.

    지원하는 힌트: `bool`·`int`·`float`·`str`, `X | None`,
    `tuple[X, ...]`, `dict[K, V]`, 중첩 dataclass. 그 밖의 힌트는 `ConfigError`
    — 새 필드 타입은 여기와 `tests/factor/test_config_schema.py` 가 함께 늘어야 한다.

    Args:
        value: JSON 에서 읽은 값.
        hint: 필드의 타입 힌트 (`get_type_hints` 결과).
        source: 오류 메시지용 파일 경로.
        path: 이 값의 키 경로.

    Returns:
        검사를 통과한 값 (배열은 tuple, 중첩 객체는 dataclass).

    Raises:
        ConfigError: 값이 힌트와 맞지 않거나 힌트를 지원하지 않을 때.
    """
    origin = get_origin(hint)
    args = get_args(hint)

    if origin is Union or origin is types.UnionType:
        if value is None and type(None) in args:
            return None
        rest = [a for a in args if a is not type(None)]
        if len(rest) != 1:
            raise ConfigError(f"{source}: '{path}' 의 타입 {hint} 은 로더가 지원하지 않습니다")
        return _coerce(value, rest[0], source=source, path=path)

    if isinstance(hint, type) and dataclasses.is_dataclass(hint):
        return build_dataclass(hint, value, source=source, path=path)

    if hint is bool:
        if not isinstance(value, bool):
            raise _type_error(source, path, "true/false", value)
        return value
    if hint is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise _type_error(source, path, "정수", value)
        return value
    if hint is float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise _type_error(source, path, "숫자", value)
        return value
    if hint is str:
        if not isinstance(value, str):
            raise _type_error(source, path, "문자열", value)
        return value
    if origin is tuple and len(args) == 2 and args[1] is Ellipsis:
        if not isinstance(value, (list, tuple)):
            raise _type_error(source, path, "배열", value)
        return tuple(
            _coerce(item, args[0], source=source, path=f"{path}[{i}]")
            for i, item in enumerate(value)
        )
    if origin is dict and len(args) == 2:
        if not isinstance(value, dict):
            raise _type_error(source, path, "객체", value)
        out: dict[object, object] = {}
        for k, v in value.items():
            key = _coerce(k, args[0], source=source, path=path)
            out[key] = _coerce(v, args[1], source=source, path=_join(path, str(k)))
        return out
    raise ConfigError(f"{source}: '{path}' 의 타입 {hint} 은 로더가 지원하지 않습니다")


def _type_error(source: str, path: str, expected: str, value: object) -> ConfigError:
    """타입 불일치 오류를 만든다.

    Args:
        source: 파일 경로.
        path: 키 경로.
        expected: 기대한 타입의 설명.
        value: 실제로 받은 값.

    Returns:
        "파일: '키' 는 기대타입이어야 합니다 (받은 값: ...)" 메시지의 `ConfigError`.
    """
    return ConfigError(
        f"{source}: '{path}' 는 {expected}이어야 합니다 (받은 값: {value!r}, {_json_type(value)})"
    )


def _json_type(value: object) -> str:
    """오류 메시지용 JSON 타입 이름.

    Args:
        value: JSON 에서 읽은 값.

    Returns:
        `null`·`boolean`·`number`·`string`·`array`·`object` 중 하나, 아니면 파이썬 타입 이름.
    """
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (list, tuple)):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _join(path: str, key: str) -> str:
    """키 경로에 키 하나를 잇는다.

    Args:
        path: 부모 키 경로. 최상위면 빈 문자열.
        key: 이을 키.

    Returns:
        `"부모.키"` 또는 `"키"`.
    """
    return f"{path}.{key}" if path else key


# ------------------------------------------------------------------ strategy.json


def parse_strategy(raw: Mapping[str, Any], *, source: str) -> StrategyConfig:
    """strategy.json 의 최상위 객체 → `StrategyConfig`.

    `factors` 가 없으면 빈 목록으로 둔다 (기존 로더와 같다).

    Args:
        raw: 최상위 JSON 객체.
        source: 오류 메시지용 파일 경로.

    Returns:
        검사를 통과한 전략 설정.

    Raises:
        ConfigError: 스키마 위반.
    """
    payload = dict(raw)
    payload.setdefault("factors", [])
    config: StrategyConfig = build_dataclass(StrategyConfig, payload, source=source)
    return config


def load_strategy_file(path: str | Path) -> StrategyConfig:
    """strategy.json 파일을 읽어 `StrategyConfig` 를 만든다.

    Args:
        path: strategy.json 경로.

    Returns:
        검사를 통과한 전략 설정.

    Raises:
        FileNotFoundError: 파일이 없을 때.
        ConfigError: JSON 문법 오류 또는 스키마 위반.
    """
    return parse_strategy(read_json_object(path), source=str(path))


# ------------------------------------------------------------------ space.json


def parse_space(raw: Mapping[str, Any], *, source: str) -> ParamSpace:
    """space.json 의 최상위 객체 → walk-forward 탐색 공간.

    키는 파이프라인이 탐색할 수 있는 `BacktestConfig` 필드(`pipeline.BACKTEST_PARAM_KEYS`)이거나
    `w_<팩터명>` 이어야 한다. 값은 `["int", lo, hi]`·`["float", lo, hi]`·
    `["cat", [선택지, ...]]` 중 하나다. 반환 형식은 기존 로더와 같다 — 바깥
    배열만 tuple 이고, `cat` 의 선택지 목록은 list 그대로다. `_` 로 시작하는 키는
    주석으로 건너뛴다.

    Args:
        raw: 최상위 JSON 객체.
        source: 오류 메시지용 파일 경로.

    Returns:
        파라미터 이름 → 축 정의 (예: `("int", 10, 50)`).

    Raises:
        ConfigError: 모르는 키, 축 형식·범위 오류.
    """
    data = strip_comments(raw, source=source)
    unknown = sorted(
        k for k in data if k not in BACKTEST_PARAM_KEYS and not k.startswith(FACTOR_WEIGHT_PREFIX)
    )
    if unknown:
        raise ConfigError(
            f"{source}: 탐색할 수 없는 키: {unknown} "
            f"(허용: {sorted(BACKTEST_PARAM_KEYS)} 또는 '{FACTOR_WEIGHT_PREFIX}<팩터명>')"
        )
    space: ParamSpace = {}
    for name, spec in data.items():
        _check_axis(spec, source=source, name=name)
        space[name] = tuple(spec)
    return space


def _check_axis(spec: object, *, source: str, name: str) -> None:
    """space.json 축 정의 하나를 검사한다.

    Args:
        spec: JSON 에서 읽은 축 정의.
        source: 오류 메시지용 파일 경로.
        name: 파라미터 이름.

    Raises:
        ConfigError: 배열이 아니거나, 유형·원소 개수·범위가 틀릴 때.
    """
    if not isinstance(spec, list) or not spec or spec[0] not in SPACE_AXIS_LENGTH:
        raise ConfigError(
            f"{source}: '{name}' 는 [int|float|cat, ...] 형태의 배열이어야 합니다 "
            f"(받은 값: {spec!r})"
        )
    kind = spec[0]
    if len(spec) != SPACE_AXIS_LENGTH[kind]:
        raise ConfigError(
            f"{source}: '{name}' 의 {kind} 축은 원소 {SPACE_AXIS_LENGTH[kind]}개여야 합니다 "
            f"(받은 값: {spec!r})"
        )
    if kind == "cat":
        if not isinstance(spec[1], list) or not spec[1]:
            raise _type_error(source, f"{name}[1]", "비어 있지 않은 배열", spec[1])
        return
    lo, hi = spec[1], spec[2]
    for i, bound in ((1, lo), (2, hi)):
        _coerce(bound, int if kind == "int" else float, source=source, path=f"{name}[{i}]")
    if lo > hi:
        raise ConfigError(f"{source}: '{name}' 의 하한 {lo} 이 상한 {hi} 보다 큽니다")


def load_space_file(path: str | Path) -> ParamSpace:
    """space.json 파일을 읽어 탐색 공간을 만든다.

    Args:
        path: space.json 경로.

    Returns:
        파라미터 이름 → 축 정의.

    Raises:
        FileNotFoundError: 파일이 없을 때.
        ConfigError: JSON 문법 오류 또는 스키마 위반.
    """
    return parse_space(read_json_object(path), source=str(path))
