"""
과최적화 정산 — Deflated Sharpe Ratio, PBO (CSCV)

이 모듈이 이 레포의 '양심'이다. 136개 팩터 × 파라미터 공간을 탐색하면
순수한 노이즈에서도 Sharpe 2 가 나온다. 여기의 두 도구가 그걸 정산한다.

- **DSR** (Bailey & López de Prado 2014): N 번 시도했을 때 노이즈만으로
  기대되는 최대 Sharpe(SR₀)를 빼고, 수익률의 왜도·첨도까지 반영해
  "진짜 알파일 확률"을 돌려준다.
- **PBO** (Bailey et al. 2015, CSCV): 표본을 블록으로 쪼개 조합적으로
  IS/OOS 를 뒤집으며, IS 최고 전략이 OOS 에서 중앙값 미만으로 떨어지는
  빈도를 잰다. PBO > 0.5 면 선택 과정 자체가 노이즈 피팅이라는 뜻이다.

퀀트 관점:
- 파라미터 최적화(PO)는 반드시 이 모듈을 통과한 결과만 신뢰한다.
  optimize/ 레이어는 모든 시도를 기록해 n_trials 를 여기로 넘긴다(DSR).
  PBO 의 (기간 × 조합) 수익률 행렬은 `opt-factor pbo`(`cli.cmd_pbo`)가 탐색 공간
  전체를 전 구간에 돌려 따로 만든다 — 탐색 로그는 목적값만 남긴다.
- 승인 관문 문턱(`05-math-spec.md` §5)은 아래 두 상수가 단일 출처다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from itertools import combinations

import numpy as np
import pandas as pd
from scipy import stats

logger = logging.getLogger(__name__)

#: Euler–Mascheroni 상수 — 최대값 기댓값 근사에 사용
_EULER_GAMMA = 0.5772156649015329

#: 관문 ② — DSR 이 이 값 **이상**이면 "우연과 구분된다"(`dsr >= DSR_GATE_THRESHOLD`).
DSR_GATE_THRESHOLD = 0.95

#: 관문 ④ — PBO 가 이 값 **미만**이면 통과(`pbo < PBO_GATE_THRESHOLD`). 운용 관문이다.
#: `PBOResult.is_overfit` 의 0.5 는 "선택이 동전 던지기보다 나쁘다"는 이론 경계일 뿐이다.
PBO_GATE_THRESHOLD = 0.3

#: PBO 목적함수 — 한 구간의 수익률 시계열 → 클수록 좋은 값.
PBOObjective = Callable[[pd.Series], float]


def expected_max_sharpe(n_trials: int, sr_var: float) -> float:
    """N 번의 독립 시도에서 노이즈만으로 기대되는 최대 Sharpe (기간 단위).

        SR₀ = √V[SR] · [(1−γ)·Φ⁻¹(1−1/N) + γ·Φ⁻¹(1−1/(N·e))]

    Args:
        n_trials: 시도 횟수 (탐색한 파라미터 조합 수)
        sr_var: 시도들 간 Sharpe 의 분산 (기간 단위)

    Returns:
        기대 최대 Sharpe SR₀(기간 단위). 시도가 1회 이하이거나 분산이 0 이하면 0.0.
    """
    if n_trials <= 1 or sr_var <= 0:
        return 0.0
    n = float(n_trials)
    z1 = stats.norm.ppf(1.0 - 1.0 / n)
    z2 = stats.norm.ppf(1.0 - 1.0 / (n * np.e))
    return float(np.sqrt(sr_var) * ((1.0 - _EULER_GAMMA) * z1 + _EULER_GAMMA * z2))


def deflated_sharpe_ratio(
    returns: pd.Series,
    n_trials: int,
    sr_var_across_trials: float | None = None,
    *,
    risk_free_rate_per_period: float = 0.0,
) -> float:
    """선택된 전략이 '진짜'일 확률 (0..1).

    Args:
        returns: 선택된 전략의 기간 수익률 (일별이면 일별 그대로 — 연율화 금지.
            공식의 왜도/첨도 보정이 기간 단위 SR 을 전제한다)
        n_trials: 이 전략을 고르기까지 탐색한 총 조합 수
        sr_var_across_trials: 시도들 간 SR 분산(기간 단위). 미지정 시 선택 전략 SR
            추정량의 분산 (1 + SR²/2)/T 를 쓴다. 이 값은 **보수적이지 않다** — 시도
            간 분산이 추정 오차뿐이라는 귀무 하의 최소값이라 SR₀ 를 가장 작게,
            즉 디플레이션을 가장 약하게 잡는다(OF-5). 실측 분산이 있으면 넘긴다.
        risk_free_rate_per_period: 수익률에서 뺄 기간당 무위험수익률
            (일별이면 연 rf / 252). SR 을 초과수익 기준으로 잰다 — 팩터 엔진의
            다른 Sharpe 는 모두 ``RISK_FREE_RATE`` 를 빼므로 그 규약과 맞추려면
            넘겨야 한다. 왜도·첨도·표준편차는 평행이동에 불변이라 평균만 바뀐다.
            기본 0 은 원시 수익률 SR(이전 동작)이다.

    Returns:
        DSR ∈ [0,1]. `DSR_GATE_THRESHOLD`(0.95) 이상이면 다중검정을 감안해도 유의.
        관측이 10개 미만이거나 표준편차가 0 이면 NaN.
    """
    r = returns.dropna() - risk_free_rate_per_period
    t_obs = len(r)
    if t_obs < 10 or r.std(ddof=1) == 0:
        return np.nan

    sr = float(r.mean() / r.std(ddof=1))
    skew = float(stats.skew(r))
    kurt = float(stats.kurtosis(r, fisher=False))

    if sr_var_across_trials is None:
        sr_var_across_trials = (1.0 + 0.5 * sr**2) / t_obs

    sr0 = expected_max_sharpe(n_trials, sr_var_across_trials)
    denom = np.sqrt(max(1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr**2, 1e-12))
    z = (sr - sr0) * np.sqrt(t_obs - 1) / denom
    return float(stats.norm.cdf(z))


# ------------------------------------------------------------------ PBO (CSCV)


@dataclass(frozen=True)
class PBOResult:
    """CSCV 로 추정한 백테스트 과적합 확률(PBO) 결과.

    Attributes:
        pbo: IS 최적 전략의 OOS 순위가 중앙값 이하(λ ≤ 0)인 조합의 비율(0..1).
        logits: 조합별 λ = ln(ω/(1−ω)). ω 는 OOS 상대순위.
        n_splits: 평가한 IS/OOS 조합 수.
        oos_sharpe_of_is_best: 조합별 IS 최적 전략의 OOS 목적값 분포. 기본 목적은
            기간 단위 (초과수익) Sharpe, `objective` 를 넘겼으면 그 값이다.
    """

    pbo: float  # OOS 순위가 중앙값 이하인 빈도
    logits: np.ndarray  # 조합별 λ = ln(ω/(1−ω))
    n_splits: int
    oos_sharpe_of_is_best: np.ndarray  # IS 최적 전략의 OOS 목적값 분포

    @property
    def is_overfit(self) -> bool:
        """PBO 가 0.5 를 넘는지 — 이론 경계(선택이 동전 던지기보다 나쁘다).

        운용 관문이 아니다. 승인 관문 ④ 는 `passes_gate`(`PBO_GATE_THRESHOLD`)다.

        Returns:
            pbo > 0.5 이면 True.
        """
        return self.pbo > 0.5

    @property
    def passes_gate(self) -> bool:
        """승인 관문 ④ 통과 여부 — `pbo < PBO_GATE_THRESHOLD`(0.3).

        Returns:
            pbo 가 관문 문턱 미만이면 True. pbo 가 NaN 이면 False.
        """
        return self.pbo < PBO_GATE_THRESHOLD


def probability_of_backtest_overfitting(
    trial_returns: pd.DataFrame,
    n_blocks: int = 10,
    max_splits: int = 252,
    seed: int = 0,
    *,
    objective: PBOObjective | None = None,
    risk_free_rate_per_period: float = 0.0,
) -> PBOResult:
    """CSCV 로 백테스트 과적합 확률을 추정한다.

    구현 노트: 각 조합에서 IS 목적값 최댓값 전략을 뽑고, 그 전략의 OOS 상대순위 ω 를
    구한다. ω ≤ 0.5 (중앙값 이하, λ ≤ 0) 빈도가 PBO.

    - **순위 기준 = 탐색 목적함수(OF-2).** PBO 는 "실제 선택 규칙"의 과적합을 재야
      한다. 탐색은 초과수익 Sharpe 나 Calmar 로 고르므로, 원시 Sharpe 로 순위를 매기면
      σ 가 다른 후보 사이에서 IS 최적이 바뀌어 다른 규칙을 재게 된다. 호출자는
      탐색에 쓴 목적함수(`walkforward.OBJECTIVES[...]`)를 `objective` 로 넘기거나,
      Sharpe 탐색이면 `risk_free_rate_per_period` 를 넘긴다.
    - **동률 규약(OF-3).** 후보 수가 홀수면 IS 최적이 OOS 에서 정확히 중앙이 될 수
      있다(ω = 0.5, λ = 0). 이 경우를 과적합 쪽으로 센다 — 중앙 성적은 "IS 최적이
      OOS 에서도 위"라는 증거가 아니고, 반대로 세면 PBO 가 낮아지는 낙관 쪽이다.

    Args:
        trial_returns: (기간 × 전략구성) — 탐색한 각 파라미터 조합의 수익률 시계열.
            `opt-factor pbo`(`cli.cmd_pbo`)가 탐색 공간을 전 구간에 돌려 만든다.
            전부 NaN 인 행은 버리고 나머지 NaN 은 0 으로 채운다(채운 칸 수를 경고로 남긴다).
        n_blocks: 시계열을 자를 블록 수 (2 이상 짝수). 블록 단위로 자르는 이유는
            일별 셔플이 자기상관을 파괴해 PBO 를 과소평가하기 때문.
        max_splits: 평가할 IS/OOS 조합 수 상한 (C(10,5)=252 는 전수)
        seed: 조합 수가 상한을 넘을 때 표본 조합을 고르는 난수 시드.
        objective: 순위에 쓸 목적함수 — 한 구간 수익률 Series → 값(클수록 좋음).
            NaN 은 −inf 로 본다. None 이면 기간 단위 초과수익 Sharpe
            mean(r − rf)/std(r) (표준편차 0 이면 0).
        risk_free_rate_per_period: 기본 Sharpe 순위에서 뺄 기간당 무위험수익률.
            기본 0 은 원시 Sharpe(이전 동작). `objective` 와 함께 쓰지 않는다.

    Returns:
        PBO·조합별 logit·조합 수·IS 최적 전략의 OOS 목적값 분포를 담은 `PBOResult`.

    Raises:
        ValueError: 전략이 2개 미만이거나 관측치가 n_blocks × 2 개 미만일 때,
            `n_blocks` 가 2 미만이거나 홀수일 때, `objective` 와 0 아닌
            `risk_free_rate_per_period` 를 함께 넘겼을 때.
    """
    if objective is not None and risk_free_rate_per_period != 0.0:
        raise ValueError(
            "objective 와 risk_free_rate_per_period 는 함께 쓰지 않습니다 — "
            "rf 차감은 목적함수가 맡습니다"
        )
    if n_blocks < 2 or n_blocks % 2:
        raise ValueError(
            f"n_blocks 는 2 이상 짝수여야 합니다 (현재 {n_blocks}) — "
            "홀수면 IS/OOS 블록 수가 비대칭이 됩니다"
        )
    frame = trial_returns.dropna(how="all")
    n_filled = int(frame.isna().to_numpy().sum())
    if n_filled:
        logger.warning(
            "PBO: 부분 결측 %d칸(전체 %d칸)을 수익 0 으로 채웁니다 — 그 기간 현금 보유 가정",
            n_filled,
            frame.size,
        )
    m = frame.fillna(0.0).to_numpy()
    t_obs, n_cfg = m.shape
    if n_cfg < 2 or t_obs < n_blocks * 2:
        raise ValueError(
            f"PBO 에는 전략 2개 이상, 관측치 {n_blocks * 2}개 이상이 필요합니다 "
            f"(현재 {n_cfg}개 전략 × {t_obs}개 관측)"
        )

    blocks = np.array_split(np.arange(t_obs), n_blocks)
    all_combos = list(combinations(range(n_blocks), n_blocks // 2))
    if len(all_combos) > max_splits:
        rng = np.random.default_rng(seed)
        idx = rng.choice(len(all_combos), size=max_splits, replace=False)
        all_combos = [all_combos[i] for i in idx]

    def _score(block: np.ndarray) -> np.ndarray:
        """열(전략)별 목적값.

        Args:
            block: (기간 × 전략) 수익률 배열.

        Returns:
            `objective` 가 없으면 전략별 mean(r − rf) / std(r, ddof=1)(표준편차 0 이면 0),
            있으면 열마다 `objective` 값(NaN 은 −inf).
        """
        if objective is None:
            mu = block.mean(axis=0) - risk_free_rate_per_period
            sd = block.std(axis=0, ddof=1)
            return np.asarray(np.divide(mu, sd, out=np.zeros_like(mu), where=sd > 0))
        vals = np.array(
            [objective(pd.Series(block[:, j])) for j in range(block.shape[1])], dtype=float
        )
        vals[np.isnan(vals)] = -np.inf
        return vals

    logits, oos_sr_best = [], []
    for combo in all_combos:
        is_rows = np.concatenate([blocks[b] for b in combo])
        oos_rows = np.concatenate([blocks[b] for b in range(n_blocks) if b not in combo])
        best = int(np.argmax(_score(m[is_rows])))
        oos_sr = _score(m[oos_rows])
        # OOS 상대순위 ω ∈ (0,1): 1 이면 OOS 에서도 1등
        omega = (stats.rankdata(oos_sr)[best]) / (n_cfg + 1.0)
        logits.append(np.log(omega / (1.0 - omega)))
        oos_sr_best.append(oos_sr[best])

    logits_arr = np.asarray(logits)
    return PBOResult(
        pbo=float((logits_arr <= 0).mean()),  # OF-3: 중앙(λ = 0)은 과적합 쪽
        logits=logits_arr,
        n_splits=len(all_combos),
        oos_sharpe_of_is_best=np.asarray(oos_sr_best),
    )
