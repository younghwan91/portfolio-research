"""
산출물 I/O 스키마 — 모듈 경계를 넘는 표·파일 형식의 단일 정의.

`results/` 에 공개한 산출물은 남이 검산하는 원자료다 (`results/README.md`).
컬럼 이름이나 키 단위가 생산자와 소비자에서 따로 적혀 있으면, 한쪽이 바뀌어도
양쪽 다 '성공'하고 숫자만 틀린다 (`CLAUDE.md` §1). 그래서 형식을 여기 한 번만
적고, 생산자(`holdings.py`·`cli.py`)와 소비자(`scripts/`)가 같은 이름을 쓴다.

여기 정의는 **현재 디스크 형식을 그대로 옮긴 것**이다 — 형식을 바꾸지 않는다.

- 보유목록 CSV (`opt-factor holdings --out`, `results/analysis/holdings_*.csv`):
  `ticker,weight,score,price,name,sector`. 비중은 소수(0.05 = 5%).
- 리밸런싱 계획 표 (`holdings.rebalance_plan`): `target,current,diff,action`.
- 현재 보유 입력 CSV (`opt-factor holdings --current`): `ticker,weight` 필수.
  비중 합이 1.5 를 넘으면 퍼센트로 준 것으로 보고 100 으로 나눈다.
- walk-forward OOS 수익률 JSON (`opt-factor optimize --out`, `results/oos/oos_*.json`):
  `{"<유닉스 초>": 일별수익률, ...}`.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

# ------------------------------------------------------------------ 보유목록

#: 종목 티커 — 보유목록의 인덱스이자 CSV 첫 컬럼.
COL_TICKER = "ticker"
#: 목표 비중 (소수).
COL_WEIGHT = "weight"
#: 합성 스코어 (클수록 좋음).
COL_SCORE = "score"
#: 신호일 종가.
COL_PRICE = "price"
#: 종목명 (티커 메타).
COL_NAME = "name"
#: 섹터 (티커 메타).
COL_SECTOR = "sector"

#: `holdings.current_holdings` 가 돌려주는 컬럼 (순서 고정).
HOLDINGS_COLUMNS: tuple[str, ...] = (COL_WEIGHT, COL_SCORE, COL_PRICE)

#: `opt-factor holdings` 가 티커 메타에서 덧붙이는 컬럼 (메타에 있을 때만).
HOLDINGS_META_COLUMNS: tuple[str, ...] = (COL_NAME, COL_SECTOR)

#: 보유목록 CSV 의 헤더 — 메타가 다 있을 때의 전체 형태.
HOLDINGS_CSV_HEADER: tuple[str, ...] = (COL_TICKER, *HOLDINGS_COLUMNS, *HOLDINGS_META_COLUMNS)

# ------------------------------------------------------------------ 리밸런싱 계획

#: 목표 비중.
COL_TARGET = "target"
#: 현재 비중.
COL_CURRENT = "current"
#: 목표 − 현재.
COL_DIFF = "diff"
#: '매수'·'매도'·'유지'.
COL_ACTION = "action"

#: `holdings.rebalance_plan` 이 돌려주는 컬럼 (순서 고정).
REBALANCE_PLAN_COLUMNS: tuple[str, ...] = (COL_TARGET, COL_CURRENT, COL_DIFF, COL_ACTION)

#: `--current` CSV 의 필수 컬럼.
CURRENT_HOLDINGS_COLUMNS: tuple[str, ...] = (COL_TICKER, COL_WEIGHT)

#: 현재 보유 비중 합이 이 값을 넘으면 퍼센트 단위로 준 것으로 본다.
PERCENT_INPUT_THRESHOLD = 1.5

# ------------------------------------------------------------------ OOS 수익률

#: OOS JSON 키의 시간 단위 — 유닉스 **초**.
OOS_KEY_UNIT = "s"


def write_holdings_csv(holdings: pd.DataFrame, path: str | Path) -> None:
    """보유목록을 CSV 로 쓴다. 인덱스 이름을 `COL_TICKER` 로 고정한다.

    Args:
        holdings: `current_holdings` 결과 (메타 컬럼이 붙어 있어도 된다).
        path: 쓸 파일 경로.
    """
    holdings.rename_axis(COL_TICKER).to_csv(path)


def read_current_weights(path: str | Path) -> pd.Series:
    """`--current` 현재 보유 CSV 를 (ticker → 비중 소수) 로 읽는다.

    Args:
        path: `ticker,weight` 컬럼이 있는 CSV 경로. 다른 컬럼은 무시한다.

    Returns:
        티커 인덱스의 float 비중. 합이 `PERCENT_INPUT_THRESHOLD` 를 넘으면
        퍼센트로 보고 100 으로 나눈 값.

    Raises:
        ValueError: 필수 컬럼이 없을 때. 메시지에 파일 경로를 담는다.
    """
    current = pd.read_csv(path)
    if not set(CURRENT_HOLDINGS_COLUMNS) <= set(current.columns):
        raise ValueError(f"{path} 에 {','.join(CURRENT_HOLDINGS_COLUMNS)} 컬럼이 필요합니다")
    weights = current.set_index(COL_TICKER)[COL_WEIGHT].astype(float)
    if weights.sum() > PERCENT_INPUT_THRESHOLD:  # 퍼센트로 준 경우
        weights = weights / 100.0
    return weights


def write_oos_returns(returns: pd.Series, path: str | Path) -> None:
    """walk-forward OOS 일별 수익률을 `{"<유닉스 초>": 수익률}` JSON 으로 쓴다.

    인덱스를 나노초 단위로 맞춘 뒤 `date_unit="s"` 로 쓴다. pandas 의 `to_json`
    은 기본이 밀리초이고, 비나노초 인덱스(DuckDB 가 주는 마이크로초 등)에서는
    단위 환산이 어긋날 수 있다 — 단위를 명시해야 공개 형식이 pandas 판에 따라
    흔들리지 않는다. 값의 표기(유효숫자 10자리)는 `to_json` 기본 그대로다.

    Args:
        returns: DatetimeIndex 의 일별 수익률.
        path: 쓸 파일 경로.
    """
    index = pd.DatetimeIndex(returns.index).as_unit("ns")
    returns.set_axis(index).to_json(path, date_unit=OOS_KEY_UNIT)


def read_oos_returns(path: str | Path) -> pd.Series:
    """`write_oos_returns` 형식의 JSON 을 날짜순 float Series 로 읽는다.

    Args:
        path: `{"<유닉스 초>": 수익률}` JSON 파일 경로.

    Returns:
        날짜순으로 정렬한 float 일별 수익률. 인덱스는 시간대 없는 DatetimeIndex.
    """
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    index = pd.DatetimeIndex([pd.Timestamp(int(key), unit=OOS_KEY_UNIT) for key in raw])
    return pd.Series(list(raw.values()), index=index, dtype=float).sort_index()
