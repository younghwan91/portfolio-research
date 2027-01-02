"""
멀티팩터 스코어 합성

퀀트 관점:
- 팩터별 원점수는 스케일이 제각각이라 (PER 역수 vs 모멘텀 %) 합성 전
  반드시 횡단면 정규화가 필요하다. 기본은 rank → 정규분포 역변환
  (rank-normal): z-score 보다 극단값에 강건하고, 팩터 간 기여가
  분포 모양이 아니라 순위로만 결정된다.
- 합성은 한 단계다: 팩터마다 정규화한 뒤 팩터 가중치로 가중 평균한다.
  카테고리 단위 묶음은 하지 않으므로, 같은 카테고리의 팩터를 여러 개 넣으면
  그 카테고리가 그만큼 표를 더 갖는다 — 가중치로 조정한다.
- 가중치에 IC 를 쓰려면 look-ahead 위험이 있다 — 반드시 **트레일링** IC 만 쓰고,
  음수 IC 는 0 으로 클립한다 (부호 반전 베팅은 별도 결정이어야 한다).
- 커버리지 규칙은 하나다: (날짜, 종목) 마다 관측된 팩터의 |가중치| 합이 전체 |가중치| 합의
  `min_coverage` 미만이면 NaN. 고정 가중(`composite_score`)과 날짜별 가중
  (`time_varying_composite`, 레짐 경로)이 같은 규칙을 쓴다(리뷰 PL-9).
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping

import numpy as np
import pandas as pd
from scipy import stats

logger = logging.getLogger(__name__)

#: 합성 점수를 주기 위한 최소 커버리지 — 관측된 팩터 |가중치| 합 / 전체 |가중치| 합.
DEFAULT_MIN_COVERAGE = 0.5


def rank_normalize(panel: pd.DataFrame) -> pd.DataFrame:
    """횡단면 rank → 표준정규 역변환. 극단값에 강건한 정규화.

    날짜(행)마다 백분위 순위를 매기고 (r − 0.5)/n 꼴로 0/1 경계를 피한 뒤
    표준정규 분위수로 바꾼다.

    Args:
        panel: (date × ticker) 원점수 패널. NaN 은 순위에서 빠진다.

    Returns:
        같은 모양의 (date × ticker) 표준정규 점수. 입력이 NaN 인 칸은 NaN.
    """
    pct = panel.rank(axis=1, pct=True)
    n = panel.notna().sum(axis=1)
    # (r − 0.5)/n 꼴로 0/1 경계를 피한다
    adj = pct.sub(0.5 / n, axis=0).clip(1e-6, 1 - 1e-6)
    return pd.DataFrame(stats.norm.ppf(adj), index=panel.index, columns=panel.columns).where(
        panel.notna()
    )


def _check_weight_keys(names: Iterable[str], weight_names: Iterable[str]) -> None:
    """가중치 키가 팩터 패널 이름과 정확히 같은지 확인한다(감사 A 1-9).

    Args:
        names: 팩터 패널 이름들.
        weight_names: 가중치가 주어진 팩터 이름들.

    Raises:
        ValueError: 패널에 없는 가중치 키(오타)가 있거나, 가중치가 빠진 패널이 있을 때.
            옛 구현은 오타 키를 커버리지 분모에 더하고, 빠진 팩터를 조용히 가중 0 으로 뒀다.
    """
    panel_names = list(names)
    given = set(weight_names)
    unknown = sorted(given - set(panel_names))
    missing = [n for n in panel_names if n not in given]
    if unknown or missing:
        raise ValueError(
            f"팩터 가중치 키가 패널과 다릅니다 — 패널에 없는 키 {unknown}, "
            f"가중치가 빠진 팩터 {missing}. 빠진 팩터를 0 으로 두려면 명시하세요"
        )


def _log_coverage_drop(n_dropped: int, n_observed: int, min_coverage: float, where: str) -> None:
    """커버리지 문턱으로 NaN 이 된 (날짜, 종목) 칸 수를 남긴다(리뷰 SCO-5, CLAUDE.md §1).

    Args:
        n_dropped: 관측된 팩터가 있지만 문턱에 못 미쳐 NaN 이 된 칸 수.
        n_observed: 관측된 팩터가 하나라도 있는 칸 수.
        min_coverage: 적용한 커버리지 문턱.
        where: 로그에 적을 호출 위치.
    """
    if n_dropped:
        logger.info(
            "%s: 커버리지 < %.0f%% 로 %d칸을 NaN 처리 (관측 칸 %d개 중)",
            where,
            100.0 * min_coverage,
            n_dropped,
            n_observed,
        )


def composite_score(
    panels: dict[str, pd.DataFrame],
    weights: Mapping[str, float] | None = None,
    *,
    min_coverage: float = DEFAULT_MIN_COVERAGE,
) -> pd.DataFrame:
    """팩터 패널들을 정규화 후 가중 평균한다.

    각 패널을 `rank_normalize` 한 뒤, (날짜, 종목) 마다 관측된 팩터의
    |가중치| 합으로 나눠 가중 평균한다. 커버리지 문턱으로 NaN 이 된 칸 수는
    INFO 로그로 남긴다.

    Args:
        panels: {팩터명: (date × ticker) 스코어 패널}. FactorSpec.evaluate(
            scoring=True) 결과를 넣으면 방향·역수 처리가 이미 끝나 있다.
        weights: {팩터명: 가중치}. None 이나 빈 dict 면 균등. 주면 키가 `panels`
            와 정확히 같아야 한다 — 오타 키와 부분 지정은 거부한다(감사 A 1-9).
        min_coverage: 종목별로 관측된 팩터 가중치 합이 이 비율 미만이면
            그 (날짜, 종목) 은 NaN — 팩터 1개만 있는 종목이 팩터 15개인
            종목과 같은 신뢰도로 랭킹되는 것을 막는다.

    Returns:
        (date × ticker) 합성 점수. 커버리지가 모자라는 칸은 NaN.

    Raises:
        ValueError: panels 가 비어 있을 때, 가중치 키가 panels 와 다를 때,
            |가중치| 합이 0 일 때.
    """
    if not panels:
        raise ValueError("합성할 팩터 패널이 없습니다")
    if weights:
        _check_weight_keys(panels, weights)
        w: Mapping[str, float] = weights
    else:
        w = dict.fromkeys(panels, 1.0)
    # 문턱의 분모는 패널 키만 센다 — 옛 구현은 weights 전체 값을 더해 오타 키가 문턱을 올렸다
    total_w = sum(abs(w[name]) for name in panels)
    if total_w == 0:
        raise ValueError("팩터 가중치의 |합| 이 0 입니다 — 모든 칸이 NaN 이 됩니다")

    num: pd.DataFrame | None = None
    cov: pd.DataFrame | None = None
    for name, panel in panels.items():
        z = rank_normalize(panel) * w[name]
        mask = panel.notna() * abs(w[name])
        num = z.fillna(0.0) if num is None else num.add(z.fillna(0.0), fill_value=0.0)
        cov = mask if cov is None else cov.add(mask, fill_value=0.0)

    assert num is not None  # panels 비어있음은 위에서 차단
    assert cov is not None
    score = num / cov.where(cov > 0)
    kept = cov >= min_coverage * total_w
    observed = cov > 0
    _log_coverage_drop(
        int((observed & ~kept).to_numpy().sum()),
        int(observed.to_numpy().sum()),
        min_coverage,
        "composite_score",
    )
    return score.where(kept)


def time_varying_composite(
    panels: dict[str, pd.DataFrame],
    weights: pd.DataFrame,
    *,
    min_coverage: float = DEFAULT_MIN_COVERAGE,
) -> pd.DataFrame:
    """날짜마다 다른 팩터 가중치로 `composite_score` 와 같은 규칙의 가중 평균을 낸다.

    행 d 의 점수는 `composite_score(panels, weights.loc[d])` 의 행 d 와 같은 정의다 —
    rank-normal 점수의 관측 가중 평균, 커버리지 문턱은 그 행의 |가중치| 합 기준.
    레짐 조건부 가중(`pipeline.FactorPipeline.regime_scores`)이 쓴다. 옛 레짐 경로는
    `Σ z·w` 를 그대로 더해 가중 팩터 하나라도 NaN 인 종목을 통째로 버렸다(리뷰 PL-9).
    날짜 루프 없이 팩터 수만큼의 배열 연산으로 계산한다(리뷰 PL-14).

    Args:
        panels: {팩터명: (date × ticker) 스코어 패널}.
        weights: (date × 팩터명) 가중치. 열이 `panels` 키와 정확히 같아야 하고 NaN·무한이
            없어야 한다. 인덱스가 출력의 날짜 축이다.
        min_coverage: `composite_score` 와 같은 커버리지 문턱.

    Returns:
        (weights.index × 패널 종목 합집합) 합성 점수. 커버리지가 모자라는 칸은 NaN.

    Raises:
        ValueError: panels 가 비어 있을 때, 가중치 열이 panels 와 다를 때,
            가중치에 NaN·무한이 있을 때.
    """
    if not panels:
        raise ValueError("합성할 팩터 패널이 없습니다")
    _check_weight_keys(panels, (str(c) for c in weights.columns))
    w = weights.reindex(columns=list(panels)).to_numpy(dtype=float)
    if not bool(np.isfinite(w).all()):
        raise ValueError("날짜별 팩터 가중치에 NaN 또는 무한이 있습니다")

    index = weights.index
    columns = pd.Index([])
    for panel in panels.values():
        columns = columns.append(panel.columns[~panel.columns.isin(columns)])

    num = np.zeros((len(index), len(columns)))
    cov = np.zeros((len(index), len(columns)))
    for j, panel in enumerate(panels.values()):
        z = rank_normalize(panel).reindex(index=index, columns=columns).to_numpy(dtype=float)
        observed = ~np.isnan(z)
        wj = w[:, j : j + 1]
        num += np.where(observed, z * wj, 0.0)
        cov += observed * np.abs(wj)

    total = np.abs(w).sum(axis=1, keepdims=True)
    has_obs = cov > 0
    kept = has_obs & (cov >= min_coverage * total)
    score = np.where(kept, num / np.where(has_obs, cov, 1.0), np.nan)
    _log_coverage_drop(
        int((has_obs & ~kept).sum()),
        int(has_obs.sum()),
        min_coverage,
        "time_varying_composite",
    )
    return pd.DataFrame(score, index=index, columns=columns)
