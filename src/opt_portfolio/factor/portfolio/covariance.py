"""
공분산 추정 — Ledoit-Wolf 상수상관 수축

퀀트 관점:
- 종목 20~100개 × 관측 252일이면 표본 공분산은 조건수가 나빠
  MVO 가 추정오차를 '최적화'해버린다 (error maximization).
- Ledoit-Wolf (2004) 는 표본 공분산을 상수상관 타깃으로 수축하는
  최적 강도 δ* 를 닫힌형으로 준다. 하이퍼파라미터가 없어 PO 대상이
  아니라는 점이 중요하다 — 추정기까지 튜닝하면 과적합 표면적만 넓어진다.

연율화는 호출 측(`weights.mvo`·`weights.black_litterman`)이
`constants.TRADING_DAYS_PER_YEAR` 를 곱해서 한다 — 연율 상수는 그 한 곳에만 둔다.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


class DegenerateCovarianceError(ValueError):
    """창 안에서 수익률이 한 번도 변하지 않은 자산이 있어 공분산을 정의할 수 없다.

    분산 0 자산 하나가 있으면 상관 행렬이 0/0 이 되어 수축 공분산 전체가 NaN 이 된다
    (AUDIT A 1-10). 그 상태로 진행하면 하류 `nearest_psd` 의 고유분해가 원인을 말하지 않는
    `LinAlgError` 로 터지므로, 여기서 원인 종목을 담아 먼저 던진다. 호출 측(백테스트 엔진)은
    이 예외를 잡아 동일가중으로 폴백하고 경고를 남긴다. `ValueError` 의 하위 클래스라
    기존의 `except ValueError` 경로도 그대로 잡는다.

    Attributes:
        tickers: 분산이 0 인 자산의 컬럼 라벨(문자열).
    """

    def __init__(self, tickers: list[str]) -> None:
        """원인 자산 목록으로 예외를 만든다.

        Args:
            tickers: 분산이 0 인 자산의 컬럼 라벨.
        """
        self.tickers: tuple[str, ...] = tuple(tickers)
        super().__init__(
            f"무변동 자산 {list(self.tickers)} — 수익률이 창 안에서 한 번도 변하지 않아 "
            "공분산을 정의할 수 없다. 공분산 스킴에서 제외하거나 equal 로 폴백할 것"
        )

    def __reduce__(self) -> tuple[type[DegenerateCovarianceError], tuple[list[str]]]:
        """피클 복원 인자를 tickers 로 준다 — 병렬 워커 사이를 오가도 tickers 가 보존된다.

        Returns:
            (클래스, 생성자 인자).
        """
        return (type(self), (list(self.tickers),))


def ledoit_wolf_cc(returns: pd.DataFrame) -> tuple[pd.DataFrame, float]:
    """상수상관 타깃 Ledoit-Wolf 수축 공분산.

    Args:
        returns: (기간 × 자산) 수익률. NaN 포함 행은 제거되고, 줄어든 행 수는 경고로
            남긴다 — 상장 기간이 다른 종목이 섞이면 호출 측에서 공통 구간을 잘라줄 것.

    Returns:
        (수축 공분산, 수축 강도 δ ∈ [0,1]).
        δ=0 이면 표본 그대로, δ=1 이면 타깃 그대로.

    Raises:
        ValueError: NaN 행을 뺀 관측이 2기간 미만이거나 자산이 2개 미만일 때, 또는
            ±inf 수익률(가격 0 에서 나온 `pct_change` 등)이 있을 때.
        DegenerateCovarianceError: 창 안에서 수익률이 상수인(분산 0) 자산이 있을 때.
    """
    clean = returns.dropna(how="any")
    t_obs, n = clean.shape
    if t_obs < len(returns):
        # CLAUDE.md §1 — 필터 뒤 행 수가 줄면 남긴다. 신규 상장 종목 하나가 창 전체를
        # 줄여도 흔적이 없던 문제(리뷰 CV-2).
        logger.warning(
            "공분산 추정: NaN 포함 행 %d개를 버렸다 (%d → %d기간, 자산 %d개)",
            len(returns) - t_obs,
            len(returns),
            t_obs,
            n,
        )
    if t_obs < 2 or n < 2:
        raise ValueError(f"공분산 추정에 관측 부족: {t_obs}기간 × {n}자산")

    raw = clean.to_numpy(dtype=float)
    finite = np.isfinite(raw).all(axis=0)
    if not finite.all():
        bad = [str(c) for c in clean.columns[~finite]]
        raise ValueError(f"공분산 추정: 유한하지 않은(±inf) 수익률이 있는 자산 {bad}")

    # 상수 열은 중심화 뒤 분산이 반올림 오차(~1e-36)로 남을 수 있어 `var <= 0` 만으로는
    # 못 잡는다 — 원자료의 최대 = 최소 로 판정한다 (AUDIT A 1-10).
    flat = np.ptp(raw, axis=0) == 0.0
    if flat.any():
        raise DegenerateCovarianceError([str(c) for c in clean.columns[flat]])

    x = raw - raw.mean(axis=0)

    sample = x.T @ x / t_obs
    var = np.diag(sample).copy()
    sd = np.sqrt(var)

    corr = sample / np.outer(sd, sd)
    rbar = (corr.sum() - n) / (n * (n - 1))
    target = rbar * np.outer(sd, sd)
    np.fill_diagonal(target, var)

    # π: 표본 공분산 원소들의 점근 분산 합
    y = x**2
    pi_mat = y.T @ y / t_obs - sample**2
    pi_hat = pi_mat.sum()

    # ρ: 타깃과 표본의 점근 공분산 (대각 + 비대각 상관 항)
    theta_mat = (x**3).T @ x / t_obs - var[:, None] * sample
    np.fill_diagonal(theta_mat, 0.0)
    rho_hat = np.diag(pi_mat).sum() + rbar * (np.outer(1.0 / sd, sd) * theta_mat).sum()

    # γ: 타깃과 표본의 거리
    gamma_hat = np.linalg.norm(sample - target, "fro") ** 2

    if gamma_hat <= 0:
        delta = 0.0
    else:
        kappa = (pi_hat - rho_hat) / gamma_hat
        delta = float(np.clip(kappa / t_obs, 0.0, 1.0))

    shrunk = delta * target + (1.0 - delta) * sample
    cov = pd.DataFrame(shrunk, index=clean.columns, columns=clean.columns)
    return cov, delta


def nearest_psd(cov: pd.DataFrame, eps: float = 1e-10) -> pd.DataFrame:
    """음의 고유값을 잘라 PSD 를 보장한다 — 수치 오차 방어용.

    Args:
        cov: 대칭 공분산 행렬 (자산 × 자산).
        eps: 고유값 하한. 이보다 작은 고유값은 eps 로 올린다.

    Returns:
        같은 인덱스·컬럼의 양의 (준)정부호 공분산.

    Raises:
        ValueError: cov 에 NaN·inf 가 있을 때. 고유분해가 원인을 말하지 않는
            `LinAlgError` 로 터지기 전에 해당 자산을 짚어 준다.
    """
    arr = cov.to_numpy(dtype=float)
    finite = np.isfinite(arr)
    if not finite.all():
        bad = [str(c) for c in cov.columns[~finite.all(axis=0)]]
        raise ValueError(f"공분산에 NaN·inf 가 있다 — 자산 {bad}")
    vals, vecs = np.linalg.eigh(arr)
    vals = np.clip(vals, eps, None)
    fixed = vecs @ np.diag(vals) @ vecs.T
    return pd.DataFrame(fixed, index=cov.index, columns=cov.columns)
