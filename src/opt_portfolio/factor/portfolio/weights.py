"""
비중 결정 스킴 6종 — equal / inverse_vol / risk_parity / hrp / mvo / black_litterman

퀀트 관점 (스킴 선택의 수학적 근거):
- **equal**: 기대수익·공분산 추정을 전혀 신뢰하지 않을 때의 미니맥스 선택.
  DeMiguel et al. (2009) 이후 '1/N 을 이기기'가 최적화의 실질 기준선이다.
- **inverse_vol**: 상관을 무시한 리스크 패리티 근사. 추정 대상이 분산뿐이라
  강건하지만, 상관 구조가 뚜렷하면 (예: 같은 섹터 몰림) 위험이 집중된다.
- **risk_parity**: 각 종목의 위험기여도(RC)를 균등화. Spinu (2013) 의
  볼록 정식화 min ½wᵀΣw − Σbᵢln wᵢ 를 풀면 유일해가 보장된다.
- **hrp** (López de Prado 2016): 공분산 역행렬을 아예 쓰지 않는다.
  상관 → 거리 → 계층 클러스터링 → 재귀 이분할. 추정오차에 가장 강건.
- **mvo**: 평균-분산. 기대수익 μ 가 필요한데, 팩터 스코어는 기대수익이
  아니다 — 그래서 μ = z-score × ir_scale 로 명시적으로 변환하고,
  수축 공분산 + 비중 상한으로 극단해를 막는다.
- **black_litterman**: 시장균형 π = δΣw_mkt 를 사전분포로, 팩터 스코어를
  view 로 주입. 멀티팩터 스코어는 '상대적 견해'이지 수익률 예측치가
  아니므로, BL 이 이론적으로 가장 정합한 접합점이다.
"""

from __future__ import annotations

import functools
import logging
from collections.abc import Callable

import numpy as np
import pandas as pd
from scipy import optimize as sp_opt

from opt_portfolio.constants import TRADING_DAYS_PER_YEAR
from opt_portfolio.factor.portfolio.covariance import ledoit_wolf_cc, nearest_psd

logger = logging.getLogger(__name__)

#: z-score 1 단위당 연간 기대 초과수익 — MVO/BL 의 μ 변환 계수.
#: PO 대상 파라미터 (실증 문헌의 팩터 프리미엄 스케일 2~5% 에서 출발).
#: 이 값의 단일 정의다 — 백테스트 엔진의 `BacktestConfig.ir_scale` 기본값도 여기를 참조한다.
DEFAULT_IR_SCALE = 0.03

#: BL 사전분포 불확실성 τ — 관례적 0.01~0.05 구간
DEFAULT_TAU = 0.05

#: 시장 위험회피계수 δ — (E[r_m]−rf)/σ²_m ≈ 2.5 (미장 장기 평균)
DEFAULT_RISK_AVERSION = 2.5


# ------------------------------------------------------------------ 공통 유틸


def _water_fill(x: np.ndarray, cap: float) -> np.ndarray:
    """합계 1 인 비음수 비중을 종목 상한 cap 안으로 비례 재배분한다 (water-filling).

    해는 wᵢ = min(cap, k·xᵢ) 꼴이고 Σw = 1 이 되도록 k 를 정한다. 한 번 상한에 고정된
    종목은 이후 배분에서 영구히 뺀다 — 고정 종목까지 잉여를 다시 받던 옛 구현은 수렴이
    기하급수적이라 실행 가능 경계(n·cap ≈ 1) 근처에서 64회 뒤에도 상한을 미세하게 넘었다
    (리뷰 WT-6). 고정 집합이 매 반복 커지므로 n 회 안에 끝난다.

    Args:
        x: 비음수, 합계 1 인 비중 벡터.
        cap: 종목 상한. 호출 측이 len(x)·cap ≥ 1 을 보장한다.

    Returns:
        같은 길이의 비중 벡터. 합계 1, 각 원소 ≤ cap (반올림 오차 범위).
    """
    n = len(x)
    fixed = np.zeros(n, dtype=bool)
    out = np.zeros(n)
    for _ in range(n + 1):
        free = ~fixed
        remaining = 1.0 - cap * fixed.sum()
        mass = float(x[free].sum())
        if mass <= 0.0:
            # 양의 비중이 전부 상한에 걸렸다 — 남은 몫은 비례 배분할 곳이 없으므로
            # 비중 0 종목에 균등 분배한다 (상한 위반으로 남기지 않는다).
            out[fixed] = cap
            if free.any() and remaining > 1e-12:
                logger.warning(
                    "상한 재배분: 양의 비중이 모두 상한 %.4f 에 걸려 남은 %.4f 를 "
                    "비중 0 종목 %d개에 균등 분배한다",
                    cap,
                    remaining,
                    int(free.sum()),
                )
                out[free] = remaining / free.sum()
            break
        scaled = x[free] * (remaining / mass)
        over = scaled > cap + 1e-12
        if not over.any():
            out[free] = scaled
            out[fixed] = cap
            break
        fixed[np.flatnonzero(free)[over]] = True
    # ndarray.sum() is typed Any in numpy stubs; dividing in place keeps `out` an ndarray
    # for mypy (no-any-return) with the same values as `out / out.sum()`.
    out /= float(out.sum())
    return out


def cap_and_normalize(w: pd.Series, max_weight: float) -> pd.Series:
    """비중 상한을 지키며 합계 1 로 정규화 (water-filling).

    상한을 넘는 종목을 상한에 고정하고, 나머지를 원래 비율대로 키워 합계 1 을 맞춘다
    (`_water_fill`). 전 종목이 상한에 걸리면 (n × max_weight < 1) 상한을 지킬 수 없어
    균등 분배로 폴백하고 경고를 남긴다 — 1/n 이 상한을 넘는다.

    Args:
        w: (ticker → 원 비중). 음수는 0 으로 자른다. 합이 0 이면 균등에서 출발.
        max_weight: 종목당 비중 상한.

    Returns:
        같은 인덱스의 합계 1 비중 (입력은 바꾸지 않는다).

    Raises:
        ValueError: w 가 비었거나 NaN·inf 를 담았을 때. NaN 이 정규화를 통과해 엔진의
            `fillna(0)` 에서 조용히 현금이 되던 경로를 막는다.
    """
    if w.empty:
        raise ValueError("비중 상한 정규화: 비중이 비어 있다")
    values = w.to_numpy(dtype=float)
    finite = np.isfinite(values)
    if not finite.all():
        raise ValueError(f"비중 상한 정규화: 유한하지 않은 비중 {list(w.index[~finite])}")

    n = len(values)
    if n * max_weight < 1.0 - 1e-9:
        # 리뷰 WT-5 — E안(max_weight 0.06)은 후보가 16종목 이하로 줄면 1/16 = 6.25% 가
        # 상한을 넘는다. 상한을 끄는 셈이므로 조용히 넘어가지 않는다(CLAUDE.md §1-b).
        logger.warning(
            "종목 상한 %.4f × %d종목 < 1 — 상한을 지킬 수 없어 균등 %.4f 로 폴백한다",
            max_weight,
            n,
            1.0 / n,
        )
        return pd.Series(1.0 / n, index=w.index)

    x = np.clip(values, 0.0, None)
    total = float(x.sum())
    x = x / total if total > 0 else np.full(n, 1.0 / n)
    return pd.Series(_water_fill(x, max_weight), index=w.index)


def _prep_cov(returns: pd.DataFrame) -> pd.DataFrame:
    """Ledoit-Wolf 수축 공분산을 구하고 PSD 로 보정한다.

    Args:
        returns: (기간 × 자산) 일별 수익률.

    Returns:
        (자산 × 자산) 일별 공분산.

    Raises:
        ValueError: 관측이 2기간·2자산 미만이거나 ±inf 수익률이 있을 때.
        DegenerateCovarianceError: 분산 0 자산이 있을 때 (`covariance` 모듈 참조).
            공분산 스킴 4종(risk_parity·hrp·mvo·black_litterman)이 이 예외를 그대로 올린다.
    """
    cov, _ = ledoit_wolf_cc(returns)
    return nearest_psd(cov)


# ------------------------------------------------------------------ 스킴 구현


def equal_weight(names: pd.Index) -> pd.Series:
    """동일가중 (1/N).

    Args:
        names: 종목 티커.

    Returns:
        names 인덱스의 1/N 비중.
    """
    return pd.Series(1.0 / len(names), index=names)


def value_weight(names: pd.Index, market_caps: pd.Series | None) -> pd.Series:
    """시총가중 — Hou·Xue·Zhang(2020)이 아노말리 검증의 표준으로 요구하는 방식.

    균등가중은 소형주에 사실상 레버리지를 거는 것과 같아 호가 스프레드 반동으로
    수익이 부풀려진다. HXZ 는 이 하나를 바꾸는 것만으로 452개 아노말리의 65%가
    유의성을 잃는다고 보고한다. '균등가중에서만 사는 결과'를 걸러내는 장치다.

    시총이 없으면(초기 히스토리) 균등가중으로 후퇴한다 — 조용히 0 을 주면
    그 종목이 포트폴리오에서 사라진다.

    Args:
        names: 종목 티커.
        market_caps: (ticker → 시총). 결측·0 이하 종목은 관측된 시총의 중앙값으로 채운다.

    Returns:
        names 인덱스의 합계 1 비중.
    """
    if market_caps is None:
        return equal_weight(names)
    caps = pd.to_numeric(market_caps.reindex(names), errors="coerce")
    caps = caps.where(caps > 0)
    if caps.notna().sum() == 0:
        return equal_weight(names)
    # 시총 결측 종목은 관측된 것들의 중앙값으로 채운다 (탈락시키지 않는다)
    caps = caps.fillna(caps.median())
    return caps / caps.sum()


def inverse_vol(returns: pd.DataFrame) -> pd.Series:
    """역변동성 가중 — 상관을 무시한 리스크 패리티 근사.

    변동성이 0 이거나 없는 종목은 나머지 역변동성의 평균을 받는다.

    Args:
        returns: (기간 × 자산) 일별 수익률.

    Returns:
        자산 컬럼 인덱스의 합계 1 비중.
    """
    vol = returns.std(ddof=1)
    inv = 1.0 / vol.where(vol > 0)
    inv = inv.fillna(inv.mean())
    return inv / inv.sum()


def risk_parity(returns: pd.DataFrame) -> pd.Series:
    """위험기여도 균등 비중 (risk parity).

    Spinu (2013): min ½wᵀΣw − Σ bᵢ ln wᵢ  (bᵢ = 1/n)

    볼록이라 유일해. ∇=Σw − b/w 가 0 이 되는 점에서
    wᵢ(Σw)ᵢ = bᵢ·상수, 즉 위험기여도 균등이 성립한다.

    최적화기가 수렴하지 못하면(L-BFGS-B `success=False`) 중간 해를 쓰지 않고 경고와 함께
    동일가중으로 폴백한다 (AUDIT A 1-11).

    Args:
        returns: (기간 × 자산) 일별 수익률.

    Returns:
        자산 컬럼 인덱스의 합계 1 비중.
    """
    cov = _prep_cov(returns).to_numpy()
    n = cov.shape[0]
    b = np.full(n, 1.0 / n)

    def objective(w: np.ndarray) -> float:
        """Spinu 목적함수 ½wᵀΣw − bᵀln w.

        Args:
            w: 비중 벡터 (양수).

        Returns:
            목적함수 값.
        """
        return float(0.5 * w @ cov @ w - b @ np.log(w))

    def grad(w: np.ndarray) -> np.ndarray:
        """목적함수의 기울기 Σw − b/w.

        Args:
            w: 비중 벡터 (양수).

        Returns:
            기울기 벡터.
        """
        return np.asarray(cov @ w - b / w)

    res = sp_opt.minimize(
        objective,
        x0=np.full(n, 1.0 / n),
        jac=grad,
        method="L-BFGS-B",
        bounds=[(1e-9, None)] * n,
    )
    if not _converged(res, "risk_parity"):
        return equal_weight(returns.columns)
    w = res.x / res.x.sum()
    return pd.Series(w, index=returns.columns)


def hrp(returns: pd.DataFrame) -> pd.Series:
    """Hierarchical Risk Parity (López de Prado 2016).

    ① 상관 → 거리 d = √((1−ρ)/2) → 단일연결 클러스터링
    ② 덴드로그램 잎 순서로 공분산을 준대각화
    ③ 재귀 이분할: 클러스터 분산(역분산 가중)이 작은 쪽에 더 배분

    원 논문과의 차이: 원 코드는 정사각 거리행렬 d 를 `linkage` 에 그대로 넘겨 scipy 가 각 행을
    관측 벡터로 보고 "거리의 거리" d̃ᵢⱼ = ‖d·ᵢ − d·ⱼ‖ 로 연결한다. 여기서는 `squareform(d)` 로
    d 자체로 연결한다 (PyPortfolioOpt 와 같은 방식). 결함은 아니지만 원 논문 수치와 클러스터
    순서가 다를 수 있다 (리뷰 WT-12). 상관 ρ 는 LW 수축 공분산에서 다시 계산하므로 표본
    상관보다 평균 상관 쪽으로 수축되어 있다.

    Args:
        returns: (기간 × 자산) 일별 수익률.

    Returns:
        자산 컬럼 인덱스(원래 순서)의 합계 1 비중.
    """
    from scipy.cluster import hierarchy as sch
    from scipy.spatial.distance import squareform

    cov = _prep_cov(returns)
    corr = cov / np.outer(np.sqrt(np.diag(cov)), np.sqrt(np.diag(cov)))
    dist = np.sqrt(np.clip((1.0 - corr.to_numpy()) / 2.0, 0.0, 1.0))
    np.fill_diagonal(dist, 0.0)

    link = sch.linkage(squareform(dist, checks=False), method="single")
    order = sch.leaves_list(link)
    names = returns.columns[order]

    cov_np = cov.loc[names, names].to_numpy()
    w = np.ones(len(names))
    clusters: list[np.ndarray] = [np.arange(len(names))]

    def _cluster_var(idx: np.ndarray) -> float:
        """클러스터의 역분산 가중 포트폴리오 분산.

        Args:
            idx: 준대각화된 공분산에서의 클러스터 위치 인덱스.

        Returns:
            역분산 가중 비중 w 에 대한 wᵀΣw.
        """
        sub = cov_np[np.ix_(idx, idx)]
        ivp = 1.0 / np.diag(sub)
        ivp /= ivp.sum()
        return float(ivp @ sub @ ivp)

    while clusters:
        cluster = clusters.pop(0)
        if len(cluster) <= 1:
            continue
        half = len(cluster) // 2
        left, right = cluster[:half], cluster[half:]
        var_l, var_r = _cluster_var(left), _cluster_var(right)
        alpha = 1.0 - var_l / (var_l + var_r)
        w[left] *= alpha
        w[right] *= 1.0 - alpha
        clusters += [left, right]

    return pd.Series(w / w.sum(), index=names).reindex(returns.columns)


def mvo(
    returns: pd.DataFrame,
    scores: pd.Series,
    *,
    max_weight: float = 0.10,
    risk_aversion: float = DEFAULT_RISK_AVERSION,
    ir_scale: float = DEFAULT_IR_SCALE,
) -> pd.Series:
    """평균-분산 최적화:  max μᵀw − (δ/2)·wᵀΣw,  Σw=1, 0 ≤ w ≤ cap

    μ 는 팩터 z-score 를 ir_scale 로 연수익률 단위 변환한 것.

    Args:
        returns: (기간 × 자산) 일별 수익률. 공분산은 ×252 로 연율화한다.
        scores: (ticker → 팩터 스코어).
        max_weight: 종목당 비중 상한. 1/n 미만이면 1/n 으로 올린다.
        risk_aversion: 위험회피계수 δ.
        ir_scale: z-score 1 단위당 연간 기대 초과수익.

    Returns:
        자산 컬럼 인덱스의 합계 1 비중.
    """
    mu = _scores_to_mu(scores, returns.columns, ir_scale)
    cov = _prep_cov(returns).to_numpy() * TRADING_DAYS_PER_YEAR
    return _solve_mvo(mu, cov, returns.columns, max_weight, risk_aversion)


def black_litterman(
    returns: pd.DataFrame,
    scores: pd.Series,
    *,
    market_caps: pd.Series | None = None,
    max_weight: float = 0.10,
    risk_aversion: float = DEFAULT_RISK_AVERSION,
    tau: float = DEFAULT_TAU,
    ir_scale: float = DEFAULT_IR_SCALE,
    view_confidence: float = 0.5,
) -> pd.Series:
    """Black-Litterman: 시장균형 사전분포 + 팩터 view 의 베이지안 결합.

        π = δ·Σ·w_mkt                       (균형 기대수익)
        Q = π + ir_scale·z                  (팩터 견해, P = I)
        Ω = diag(τΣ)/confidence             (견해 불확실성)
        μ_post = π + τΣ·(τΣ+Ω)⁻¹·(Q−π)

    confidence → 0 이면 μ_post → π (사전분포 w_mkt 로 수렴),
    confidence → ∞ 면 μ_post → Q (순수 팩터 베팅). 이 하나의 파라미터가
    '팩터를 얼마나 믿는가'를 연속적으로 조절한다 — PO 의 핵심 축.

    여기서 '시장' w_mkt 는 진짜 시장 포트폴리오가 아니라 **선정 종목의 시총가중**이다.
    시총 처리는 `value_weight` 와 같다 (숫자 강제 변환, 결측·0 이하는 관측 시총의 중앙값,
    관측이 없으면 균등) — 같은 시총 입력을 스킴마다 다르게 다루지 않는다 (리뷰 WT-9).

    Args:
        returns: (기간 × 자산) 일별 수익률. 공분산은 ×252 로 연율화한다.
        scores: (ticker → 팩터 스코어).
        market_caps: (ticker → 시총). w_mkt 계산용 (`value_weight` 와 같은 처리).
        max_weight: 종목당 비중 상한. 1/n 미만이면 1/n 으로 올린다.
        risk_aversion: 위험회피계수 δ.
        tau: 사전분포 불확실성 τ.
        ir_scale: z-score 1 단위당 연간 기대 초과수익.
        view_confidence: 견해 신뢰도. 1e-6 아래는 1e-6 으로 올린다.

    Returns:
        자산 컬럼 인덱스의 합계 1 비중.
    """
    names = returns.columns
    cov = _prep_cov(returns).to_numpy() * TRADING_DAYS_PER_YEAR

    w_mkt = value_weight(names, market_caps).to_numpy(dtype=float)

    pi = risk_aversion * cov @ w_mkt
    z = _scores_to_mu(scores, names, 1.0)  # 정규화된 z
    q = pi + ir_scale * z

    tau_cov = tau * cov
    omega = np.diag(np.diag(tau_cov)) / max(view_confidence, 1e-6)
    mu_post = pi + tau_cov @ np.linalg.solve(tau_cov + omega, q - pi)

    return _solve_mvo(mu_post, cov, names, max_weight, risk_aversion)


# ------------------------------------------------------------------ 내부


def _scores_to_mu(scores: pd.Series, names: pd.Index, scale: float) -> np.ndarray:
    """스코어를 횡단면 z 로 표준화 후 수익률 단위로 스케일.

    Args:
        scores: (ticker → 팩터 스코어).
        names: 결과 순서를 정할 종목 인덱스. 스코어가 없는 종목은 0.
        scale: z 1 단위당 곱할 값.

    Returns:
        names 순서의 1차원 배열 z × scale. 스코어 분산이 0 이면 전부 0.
    """
    s = scores.reindex(names).astype(float)
    z = (s - s.mean()) / s.std(ddof=0) if s.std(ddof=0) > 0 else s * 0.0
    return np.asarray((z.fillna(0.0) * scale).to_numpy())


def _converged(res: sp_opt.OptimizeResult, scheme: str) -> bool:
    """최적화 결과가 쓸 만한지 판정하고, 아니면 경고를 남긴다 (AUDIT A 1-11).

    `success=False`(반복 한도·선탐색 실패 등)이거나 해에 NaN·inf 가 있으면 중간 해를
    정규화해 쓰지 않는다 — 실패가 그럴듯한 비중으로 둔갑하는 조용한 실패를 막는다.

    Args:
        res: `scipy.optimize.minimize` 의 결과.
        scheme: 경고 메시지에 쓸 스킴 이름.

    Returns:
        수렴했고 해가 유한하면 True. False 면 호출 측이 동일가중으로 폴백한다.
    """
    if bool(res.success) and bool(np.isfinite(res.x).all()):
        return True
    logger.warning(
        "%s: 최적화 미수렴 (%s, 반복 %s회) — 중간 해를 버리고 동일가중으로 폴백한다",
        scheme,
        res.message,
        res.get("nit", "?"),
    )
    return False


def _solve_mvo(
    mu: np.ndarray,
    cov: np.ndarray,
    names: pd.Index,
    max_weight: float,
    risk_aversion: float,
) -> pd.Series:
    """롱온리 평균-분산 문제를 SLSQP 로 푼다.

    max μᵀw − (δ/2)·wᵀΣw,  Σw=1, 0 ≤ w ≤ cap. cap 이 1/n 미만이면 1/n 으로 올린다.
    SLSQP 가 수렴하지 못하면 경고와 함께 동일가중으로 폴백한다 (AUDIT A 1-11).

    Args:
        mu: 연 기대수익 벡터 (names 순서).
        cov: 연율화 공분산 행렬 (names 순서).
        names: 종목 인덱스.
        max_weight: 종목당 비중 상한.
        risk_aversion: 위험회피계수 δ.

    Returns:
        names 인덱스의 합계 1 비중 (상한 적용 후).
    """
    n = len(names)
    cap = max(max_weight, 1.0 / n)  # cap 이 1/n 미만이면 실행 불가능

    def objective(w: np.ndarray) -> float:
        """부호를 뒤집은 평균-분산 효용 −μᵀw + (δ/2)·wᵀΣw.

        Args:
            w: 비중 벡터.

        Returns:
            최소화할 목적함수 값.
        """
        return float(-(mu @ w) + 0.5 * risk_aversion * w @ cov @ w)

    def grad(w: np.ndarray) -> np.ndarray:
        """목적함수의 기울기 −μ + δ·Σw.

        Args:
            w: 비중 벡터.

        Returns:
            기울기 벡터.
        """
        return np.asarray(-mu + risk_aversion * cov @ w)

    res = sp_opt.minimize(
        objective,
        x0=np.full(n, 1.0 / n),
        jac=grad,
        method="SLSQP",
        bounds=[(0.0, cap)] * n,
        constraints=[{"type": "eq", "fun": lambda w: w.sum() - 1.0}],
        options={"maxiter": 500, "ftol": 1e-10},
    )
    if not _converged(res, "mvo"):
        return pd.Series(1.0 / n, index=names)
    w = pd.Series(np.clip(res.x, 0.0, None), index=names)
    return cap_and_normalize(w, cap)


# ------------------------------------------------------------------ 디스패치

SCHEMES = frozenset(
    {"equal", "value", "inverse_vol", "risk_parity", "hrp", "mvo", "black_litterman"}
)

#: 스킴별로 `compute_weights(**kwargs)` 가 받는 추가 키워드. 여기 없는 키는 TypeError —
#: hrp 에 view_confidence 를 넘겨도 조용히 버려지던 비대칭을 막는다 (리뷰 WT-10).
SCHEME_KWARGS: dict[str, frozenset[str]] = {
    "mvo": frozenset({"risk_aversion", "ir_scale"}),
    "black_litterman": frozenset({"risk_aversion", "tau", "ir_scale", "view_confidence"}),
}

#: 사후검사의 합계·상한 허용 오차.
_WEIGHT_TOL = 1e-9


def _check_weights(w: pd.Series, max_weight: float, scheme: str) -> None:
    """compute_weights 의 출력 사후조건을 검사한다 (리뷰 WT-7).

    유한성·비음수·합계 1·종목 상한(실행 불가면 1/n)을 확인한다. 어긋나면 엔진의
    `fillna(0)` 에서 조용히 현금이 되거나 상한이 깨진 채 운용되므로 예외로 멈춘다.

    Args:
        w: 스킴 결과 비중.
        max_weight: 종목당 비중 상한.
        scheme: 오류 메시지에 쓸 스킴 이름.

    Raises:
        RuntimeError: 사후조건이 깨졌을 때 (구현 결함 신호).
    """
    values = w.to_numpy(dtype=float)
    cap = max(max_weight, 1.0 / len(values))
    problems: list[str] = []
    if not np.isfinite(values).all():
        problems.append("NaN·inf 비중")
    elif abs(values.sum() - 1.0) > _WEIGHT_TOL:
        problems.append(f"합계 {values.sum():.12f} ≠ 1")
    if (values < -_WEIGHT_TOL).any():
        problems.append("음수 비중")
    if values.max() > cap + _WEIGHT_TOL:
        problems.append(f"최대 비중 {values.max():.6f} > 상한 {cap:.6f}")
    if problems:
        raise RuntimeError(f"비중 스킴 '{scheme}' 사후조건 위반: {'; '.join(problems)}")


def compute_weights(
    scheme: str,
    returns: pd.DataFrame,
    scores: pd.Series,
    *,
    max_weight: float = 0.10,
    market_caps: pd.Series | None = None,
    **kwargs: float,
) -> pd.Series:
    """스킴 이름 → 비중. 백테스트 엔진과 PO 레이어가 쓰는 단일 진입점.

    scheme 자체가 범주형 PO 파라미터다 — walk-forward 안에서
    'equal 을 이기는 스킴이 실제로 있는가'를 데이터가 답하게 한다.

    Args:
        scheme: 비중 스킴 이름 (SCHEMES 중 하나).
        returns: (기간 × 자산) 일별 수익률. 컬럼이 곧 대상 종목이다.
        scores: (ticker → 팩터 스코어). mvo·black_litterman 만 쓴다.
        max_weight: 종목당 비중 상한. 모든 스킴의 결과에 마지막으로 적용한다.
        market_caps: (ticker → 시총). value·black_litterman 만 쓴다.
        **kwargs: 스킴별 추가 키워드. 허용 키는 `SCHEME_KWARGS` — mvo 는 ir_scale·
            risk_aversion, black_litterman 은 여기에 tau·view_confidence. 그 밖의 스킴은 없다.

    Returns:
        자산 컬럼 인덱스의 합계 1 비중. 유한·비음수·합계 1·종목 상한(실행 불가면 1/n)을
        사후검사한다.

    Raises:
        ValueError: scheme 이 SCHEMES 에 없을 때, 또는 공분산 추정이 불가능할 때.
        DegenerateCovarianceError: 공분산 스킴에서 분산 0 자산이 있을 때
            (`ValueError` 하위 클래스 — 엔진이 잡아 동일가중으로 폴백한다).
        TypeError: 스킴이 받지 않는 키워드를 넘겼을 때.
        RuntimeError: 출력 사후조건이 깨졌을 때.
    """
    if scheme not in SCHEMES:
        raise ValueError(f"알 수 없는 비중 스킴 '{scheme}'. 지원: {sorted(SCHEMES)}")
    allowed = SCHEME_KWARGS.get(scheme, frozenset())
    unknown = sorted(set(kwargs) - allowed)
    if unknown:
        raise TypeError(
            f"비중 스킴 '{scheme}' 이 받지 않는 키워드 {unknown} (허용: {sorted(allowed)})"
        )

    if scheme == "equal":
        w = equal_weight(returns.columns)
    elif scheme == "value":
        w = value_weight(returns.columns, market_caps)
    elif scheme == "inverse_vol":
        w = inverse_vol(returns)
    elif scheme == "risk_parity":
        w = risk_parity(returns)
    elif scheme == "hrp":
        w = hrp(returns)
    elif scheme == "mvo":
        w = mvo(returns, scores, max_weight=max_weight, **kwargs)
    else:
        w = black_litterman(
            returns, scores, market_caps=market_caps, max_weight=max_weight, **kwargs
        )
    w = cap_and_normalize(w, max_weight)
    _check_weights(w, max_weight, scheme)
    return w


# ------------------------------------------------------------------ 섹터 상한


def _solve_monotone(f: Callable[[float], float], target: float, hi: float) -> float:
    """단조 비감소 f 에서 f(k) ≥ target 인 가장 작은 k 를 이분법으로 찾는다.

    Args:
        f: [0, hi] 에서 단조 비감소이고 f(0) ≤ target ≤ f(hi) 인 함수.
        target: 맞출 값.
        hi: 탐색 상한.

    Returns:
        f(k) ≥ target 을 만족하는 k (부동소수 해상도까지 좁힌 상단 끝).
    """
    lo = 0.0
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if not lo < mid < hi:
            break
        if f(mid) < target:
            lo = mid
        else:
            hi = mid
    return hi


def _capped_sum(k: float, base: np.ndarray, name_cap: float) -> float:
    """Σ min(name_cap, k·baseᵢ).

    Args:
        k: 공통 배율.
        base: 비음수 기준 비중.
        name_cap: 종목 상한.

    Returns:
        상한을 적용한 배율 비중의 합.
    """
    return float(np.minimum(name_cap, k * base).sum())


def _proportional_fill(
    base: np.ndarray,
    codes: np.ndarray,
    name_cap: float,
    room: np.ndarray,
    target: float,
) -> np.ndarray:
    """종목 상한·섹터 여유 안에서 기준 비중에 비례해 target 만큼 채운다.

    해는 xᵢ = min(name_cap, min(k, κ_g)·baseᵢ) 꼴이다. κ_g 는 섹터 g 가 여유 room_g 에
    닿는 배율이고(닿지 않으면 ∞), 공통 배율 k 는 Σx = target 이 되도록 정한다. 그래서
    상한에 걸리지 않은 종목끼리, 그리고 한 섹터 안의 종목끼리는 기준 비중의 비율이
    유지된다 — 스코어 순서를 뒤집지 않는다. 기준 비중이 0 인 종목은 받지 않는다.

    Args:
        base: 비음수 기준 비중.
        codes: 종목별 섹터 번호 (0 ~ len(room)−1).
        name_cap: 종목 상한.
        room: 섹터별로 더 채울 수 있는 양.
        target: 채울 총량.

    Returns:
        종목별 배분량. 상한 때문에 target 을 다 채우지 못하면 합이 target 보다 작다.
    """
    n_groups = len(room)
    pos = base > 0
    if target <= 0 or not pos.any():
        return np.zeros(len(base))

    def sector_sums(k: float) -> np.ndarray:
        """배율 k 에서 섹터별 Σ min(name_cap, k·baseᵢ).

        Args:
            k: 공통 배율.

        Returns:
            섹터 번호 순 합계.
        """
        filled = np.minimum(name_cap, k * base)
        return np.asarray(np.bincount(codes, weights=filled, minlength=n_groups))

    def total(k: float) -> float:
        """배율 k 에서 섹터 여유를 적용한 총 배분량.

        Args:
            k: 공통 배율.

        Returns:
            Σ_g min(room_g, 섹터 합).
        """
        return float(np.minimum(room, sector_sums(k)).sum())

    # k_sat 에서는 양의 기준 비중 종목이 전부 종목 상한에 닿는다 — 더 키워도 늘지 않는다
    k_sat = name_cap / float(base[pos].min())
    k = k_sat if total(k_sat) <= target else _solve_monotone(total, target, k_sat)

    scale = np.full(n_groups, k)
    for g in np.flatnonzero(sector_sums(k) > room):
        members = base[codes == g]
        room_g = float(room[g])
        if room_g <= 0.0:
            scale[g] = 0.0
        else:
            # partial 로 이번 반복의 members 를 묶는다 — 루프 변수를 잡는 lambda 는 나중에 불리면
            # 마지막 섹터의 members 를 본다(B023). 지금은 즉시 불려 결과는 같다.
            scale[g] = _solve_monotone(
                functools.partial(_capped_sum, base=members, name_cap=name_cap), room_g, k
            )
    return np.asarray(np.minimum(name_cap, scale[codes] * base))


def cap_sector_weights(
    weights: pd.Series,
    sectors: pd.Series,
    max_sector_weight: float,
    max_weight: float = 1.0,
) -> pd.Series:
    """섹터 비중 상한 — 종목 상한과 함께 water-filling 으로 적용한다.

    `neutralize=("sector",)` 는 **스코어**에서 섹터 효과를 뺀다. 그러나 상위 N을
    고르고 나면 결과가 한 섹터에 몰릴 수 있고, 그건 팩터 베팅이 아니라
    **의도하지 않은 매크로 베팅**이다 — 금리가 움직이면 그 하나로 성과가
    결정된다. 실측: 채택 전략 보유 19종목 중 6종목(32%)이 Technology 였다.

    섹터를 자르되 **그 안의 상대 비중은 유지한다** — 스코어 순서를 뒤집지
    않기 위해서다. 잘린 몫은 다른 섹터 종목에 비례로 가되, 받는 종목도 종목 상한
    max_weight 를 넘지 않는다 (리뷰 WT-1: 옛 구현은 재배분 뒤 종목 상한을 다시 보지 않아
    sectorcap 설정에서 6.25% > 6% 가 났다). 양의 비중 종목만으로 채울 수 없으면 비중 0
    종목에 균등 기준으로 나눈다 (리뷰 WT-2: 옛 구현은 받을 종목이 없으면 축소 전으로
    되돌려 섹터 상한이 조용히 풀렸다). 섹터 미상 종목은 각각을 독립 버킷으로 본다 —
    한 덩어리로 묶어 잘라내면 근거 없는 제약이 된다.

    만족 불가능한 상한은 경고를 남긴다 (리뷰 WT-8, CLAUDE.md §1-b):
    - 섹터 수 × 섹터 상한 < 1 → 섹터 상한을 적용하지 않고 원본을 돌려준다.
    - 두 상한을 동시에 만족할 수 없음 (Σ_g min(섹터 상한, 종목 상한 × 섹터 종목 수) < 1)
      → 섹터 상한만 적용한다. 이때 종목 상한은 넘을 수 있다.

    Args:
        weights: (ticker → 비중).
        sectors: (ticker → 섹터 라벨). 없는 종목은 섹터 미상.
        max_sector_weight: 섹터당 비중 상한. 1.0 이상이면 원본 그대로.
        max_weight: 종목당 비중 상한. 기본 1.0 (종목 상한 없음). 엔진은
            `BacktestConfig.max_weight` 를 넘겨야 섹터 재배분이 종목 상한을 지킨다.

    Returns:
        같은 인덱스의 합계 1 비중. 섹터 상한이 만족 불가능하거나 weights 가 비거나
        max_sector_weight ≥ 1 이면 원본 객체 그대로.

    Raises:
        ValueError: weights 에 NaN·inf 가 있을 때.
        RuntimeError: 실행 가능 판정 뒤에도 합계 1 을 채우지 못했을 때 (구현 결함 신호).
    """
    if max_sector_weight >= 1.0 or weights.empty:
        return weights

    values = weights.to_numpy(dtype=float)
    finite = np.isfinite(values)
    if not finite.all():
        raise ValueError(f"섹터 상한: 유한하지 않은 비중 {list(weights.index[~finite])}")

    labels = sectors.reindex(weights.index)
    unknown = labels.isna()
    # 섹터 미상은 각자 고유 라벨을 주어 서로 묶이지 않게 한다
    labels = labels.astype(object).where(~unknown, pd.Series(weights.index, index=weights.index))
    codes, uniques = pd.factorize(labels)
    n_groups = len(uniques)

    if n_groups * max_sector_weight < 1.0 - 1e-9:
        logger.warning(
            "섹터 상한 %.4f × 섹터 %d개 < 1 — 만족할 수 없어 섹터 상한을 적용하지 않는다",
            max_sector_weight,
            n_groups,
        )
        return weights

    name_cap = min(max_weight, 1.0)
    group_size = np.bincount(codes, minlength=n_groups)
    if np.minimum(max_sector_weight, name_cap * group_size).sum() < 1.0 - 1e-9:
        logger.warning(
            "섹터 상한 %.4f 와 종목 상한 %.4f 를 동시에 만족할 수 없다 (섹터 %d개, %d종목) — "
            "섹터 상한만 적용하고 종목 상한은 넘을 수 있다",
            max_sector_weight,
            name_cap,
            n_groups,
            len(values),
        )
        name_cap = 1.0

    x = np.clip(values, 0.0, None)
    mass = float(x.sum())
    x = x / mass if mass > 0 else np.full(len(x), 1.0 / len(x))

    sector_total = np.bincount(codes, weights=x, minlength=n_groups)
    if sector_total.max() <= max_sector_weight + 1e-12 and x.max() <= name_cap + 1e-12:
        return pd.Series(x, index=weights.index)

    room = np.full(n_groups, max_sector_weight)
    out = _proportional_fill(x, codes, name_cap, room, 1.0)
    short = 1.0 - float(out.sum())
    if short > 1e-12:
        left = np.maximum(room - np.bincount(codes, weights=out, minlength=n_groups), 0.0)
        zero_base = (x <= 0).astype(float)
        add = _proportional_fill(zero_base, codes, name_cap, left, short)
        logger.warning(
            "섹터 상한: 양의 비중 종목만으로는 상한 안에서 합계 1 을 채울 수 없어 "
            "비중 0 종목 %d개에 %.4f 를 나눴다",
            int((add > 0).sum()),
            float(add.sum()),
        )
        out = out + add
    if abs(1.0 - float(out.sum())) > 1e-6:
        raise RuntimeError(f"섹터 상한 재배분 실패: 합계 {float(out.sum()):.8f}")
    return pd.Series(out / out.sum(), index=weights.index)
