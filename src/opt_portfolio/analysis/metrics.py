"""
공유 지표 함수 — CAGR · Sharpe · 최대 낙폭.

정의는 `docs/factor-system/05-math-spec.md` 의 'Sharpe 규약'·'지표 규약' 절을 따른다.

- CAGR = (최종가치/초기가치)^(1/년수) − 1. 전손(최종가치 ≤ 0)은 −1.
- Sharpe = mean(r − rf/ann) / std(r, ddof=1) × √ann. 정의 불가면 NaN.
- MDD = min_t (E_t / max_{s≤t} E_s − 1). 0 이하(음수 부호), 원금 시점부터 잰다.

"중앙화" 의 범위 (MET-6): 이 모듈을 실제로 부르는 곳은 기존 자산배분(VAA)
쪽뿐이다. 팩터 엔진(`factor/backtest/engine.py`, `factor/optimize/walkforward.py`)과
TAA(`taa/evaluate.py`)는 이 모듈을 import 하지 않고 각자 구현한다. 서브시스템
사이의 숫자 일치는 코드 공유가 아니라 위 스펙 규약으로 맞춘다 — 이 모듈을 고쳐도
다른 서브시스템의 숫자는 바뀌지 않는다.
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd

# 상대 import (A 3-8): `run.py` 처럼 `src.opt_portfolio` 경로로 패키지를 올리는 쪽과
# 절대 경로 `opt_portfolio.…` 가 섞이면 같은 모듈이 두 객체로 로드된다.
from ..constants import MONTHS_PER_YEAR, RISK_FREE_RATE


def _resolve_periods_per_year(
    periods_per_year: int | None, legacy_default: int, caller: str
) -> int:
    """연율화 주기를 정한다. 넘기지 않았으면 경고와 함께 예전 기본값을 쓴다.

    저장소가 연율화 주기를 두 번 틀렸다(월별 수익률에 252). 공유 모듈 두 곳의
    기본값도 12 와 252 로 서로 반대였다(MET-2). 기본값에 기대는 호출은 이제
    `FutureWarning` 을 낸다 — 시그니처는 그대로라 기존 호출부는 깨지지 않는다.

    Args:
        periods_per_year: 호출자가 넘긴 연간 관측 수 (일별 252, 월별 12) 또는 None.
        legacy_default: None 일 때 쓰는 예전 기본값.
        caller: 경고 문구에 넣을 함수 이름.

    Returns:
        쓸 연간 관측 수 (양의 정수).

    Raises:
        ValueError: `periods_per_year` 가 0 이하이면.
    """
    if periods_per_year is None:
        warnings.warn(
            f"{caller}: periods_per_year 를 넘기지 않아 예전 기본값 {legacy_default} 를 "
            "쓴다. 수익률 주기(일별 252, 월별 12)를 명시하라 — 기본값은 없어질 예정이다.",
            FutureWarning,
            stacklevel=3,
        )
        return legacy_default
    if periods_per_year <= 0:
        raise ValueError(f"periods_per_year 는 양수여야 한다: {periods_per_year}")
    return periods_per_year


def calculate_cagr(initial_value: float, final_value: float, years: float) -> float:
    """연복리 성장률(CAGR)을 계산한다.

    계산할 수 없는 입력(`years` ≤ 0, `initial_value` ≤ 0)은 NaN 이다 (MET-4). 예전의
    0.0 은 "수익 0%" 라는 그럴듯한 값이라 표에서 실패가 드러나지 않았다.
    최종가치가 0 이하면 전손으로 보고 −1 을 돌려준다 — 음수의 분수 거듭제곱(복소수)을
    만들지 않는다 (`05-math-spec.md` '지표 규약' 의 전손 규약).

    Args:
        initial_value: 초기 가치 (양수).
        final_value: 최종 가치.
        years: 투자 기간 (년, 양수).

    Returns:
        CAGR (소수, 0.12 = 12%). 전손이면 −1.0, 입력이 잘못됐으면 NaN.
    """
    if years <= 0 or initial_value <= 0:
        return float("nan")
    if final_value <= 0:
        return -1.0
    ratio = float(final_value) / float(initial_value)
    return float(ratio ** (1.0 / years) - 1.0)


def calculate_sharpe_ratio(
    returns: pd.Series,
    risk_free_rate: float = RISK_FREE_RATE,
    periods_per_year: int | None = None,
) -> float:
    """연율 Sharpe 를 초과수익 기준으로 계산한다.

    Sharpe = mean(r − rf/ann) / std(r, ddof=1) × √ann (`05-math-spec.md` 'Sharpe 규약').
    무위험이자율 기본값은 프로젝트 단일 상수(`constants.RISK_FREE_RATE`)다.

    `periods_per_year` 는 수익률 주기에 맞춰 반드시 넘긴다(MET-2). 넘기지 않으면
    `FutureWarning` 과 함께 예전 기본값 12(월별)를 쓴다.

    정의할 수 없으면 NaN 이다 (MET-3): 빈 시리즈, 값이 하나뿐인 시리즈(관측 1개 포함,
    변동성 0), 표준편차가 0 이거나 유한하지 않은 경우. 예전의 0.0 은 "rf 만큼
    벌었다" 는 그럴듯한 값이라 실제 값과 구분되지 않았다. NaN 관측은 건너뛴다.

    Args:
        returns: 기간 수익률 시리즈 (소수).
        risk_free_rate: 연 무위험이자율 (기본 `constants.RISK_FREE_RATE`).
        periods_per_year: 연간 관측 수 (일별 252, 월별 12).

    Returns:
        연율 Sharpe. 정의할 수 없으면 NaN.
    """
    ann = _resolve_periods_per_year(periods_per_year, MONTHS_PER_YEAR, "calculate_sharpe_ratio")
    # 상수 수익률은 변동성이 0 이라 Sharpe 가 정의되지 않는다. `std() == 0` 만 보면
    # 부동소수 오차로 1e-18 이 나와 통과하고 비율이 폭주한다 — 값 개수로 먼저 거른다.
    if returns.empty or returns.nunique(dropna=True) <= 1:
        return float("nan")
    excess = returns - risk_free_rate / ann
    std = float(excess.std())
    if not np.isfinite(std) or std == 0.0:
        return float("nan")
    return float(excess.mean() / std * np.sqrt(ann))


def calculate_max_drawdown(equity_curve: pd.Series, initial_value: float | None = None) -> float:
    """자산 곡선의 최대 낙폭(MDD)을 계산한다 — 0 이하, 음수 부호.

    `05-math-spec.md` '지표 규약' 을 따른다 (MET-5):

    - 부호는 음수다 (−0.20 = −20%). 팩터 엔진·TAA 와 같다. 예전에는 양수였다.
    - 원금 시점부터 잰다. 곡선의 첫 값이 원금(첫 수익 전)이 아니면 `initial_value`
      로 원금을 넘긴다 — 맨 앞에 붙여 잰다. 붙이지 않으면 첫 기간 손실이 자기 자신의
      고점이 되어 낙폭에서 빠진다 (TAA 가 겪은 결함, `taa/evaluate.py::summarize`).
    - 자산이 0 이하로 내려가면 전손이다 — MDD 는 −1 에서 멈춘다.

    NaN 값은 건너뛴다. 빈 곡선은 0.0 이다(관측된 낙폭이 없다).

    Args:
        equity_curve: 시점별 자산 가치. 첫 유효 값은 양수여야 한다.
        initial_value: 곡선 맨 앞에 붙일 원금 (양수). None 이면 곡선 그대로 잰다.

    Returns:
        최대 낙폭 (−1.0 이상 0.0 이하의 소수).

    Raises:
        ValueError: `initial_value` 가 양수가 아니거나, 곡선의 첫 유효 값이 양수가
            아니라 낙폭의 기준점이 없으면.
    """
    curve = equity_curve
    if initial_value is not None:
        if not initial_value > 0:
            raise ValueError(f"원금 initial_value 는 양수여야 한다: {initial_value}")
        curve = pd.concat(
            [pd.Series([float(initial_value)]), equity_curve.reset_index(drop=True)],
            ignore_index=True,
        )
    valid = curve.dropna()
    if valid.empty:
        return 0.0
    if not valid.iloc[0] > 0:
        raise ValueError(f"자산 곡선의 첫 값이 양수가 아니라 낙폭을 잴 수 없다: {valid.iloc[0]}")
    peak = valid.cummax()
    drawdown = (valid / peak - 1.0).clip(lower=-1.0)
    return float(drawdown.min())
