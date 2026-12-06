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
"""

from __future__ import annotations

import pandas as pd
from scipy import stats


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


def composite_score(
    panels: dict[str, pd.DataFrame],
    weights: dict[str, float] | None = None,
    *,
    min_coverage: float = 0.5,
) -> pd.DataFrame:
    """팩터 패널들을 정규화 후 가중 평균한다.

    각 패널을 `rank_normalize` 한 뒤, (날짜, 종목) 마다 관측된 팩터의
    |가중치| 합으로 나눠 가중 평균한다.

    Args:
        panels: {팩터명: (date × ticker) 스코어 패널}. FactorSpec.evaluate(
            scoring=True) 결과를 넣으면 방향·역수 처리가 이미 끝나 있다.
        weights: {팩터명: 가중치}. 미지정 시 균등. 여기에 없는 팩터는 가중치 0.
        min_coverage: 종목별로 관측된 팩터 가중치 합이 이 비율 미만이면
            그 (날짜, 종목) 은 NaN — 팩터 1개만 있는 종목이 팩터 15개인
            종목과 같은 신뢰도로 랭킹되는 것을 막는다.

    Returns:
        (date × ticker) 합성 점수. 커버리지가 모자라는 칸은 NaN.

    Raises:
        ValueError: panels 가 비어 있을 때.
    """
    if not panels:
        raise ValueError("합성할 팩터 패널이 없습니다")
    w = weights or dict.fromkeys(panels, 1.0)
    total_w = sum(abs(v) for v in w.values())

    num: pd.DataFrame | None = None
    cov: pd.DataFrame | None = None
    for name, panel in panels.items():
        z = rank_normalize(panel) * w.get(name, 0.0)
        mask = panel.notna() * abs(w.get(name, 0.0))
        num = z.fillna(0.0) if num is None else num.add(z.fillna(0.0), fill_value=0.0)
        cov = mask if cov is None else cov.add(mask, fill_value=0.0)

    assert num is not None and cov is not None  # panels 비어있음은 위에서 차단
    score = num / cov.where(cov > 0)
    return score.where(cov >= min_coverage * total_w)
