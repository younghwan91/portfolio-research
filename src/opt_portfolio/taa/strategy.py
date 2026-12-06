"""전략을 데이터로 선언한다.

VAA·BAA·정적 배분이 **같은 엔진을 타야** 비교가 성립한다. 그래서 전략을
코드가 아니라 `StrategySpec` 으로 표현한다 — 팩터 엔진이 전략을 JSON 하나로
선언하는 것과 같은 이유다.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

import numpy as np
import pandas as pd

#: `StrategySpec.selection` 이 받는 값. 그 밖의 값(오타 포함)은 생성 시점에 거부한다.
SELECTIONS: frozenset[str] = frozenset({"13612w", "sma13"})

#: 정적 비중 합이 1 에서 벗어나도 되는 허용 오차 (부동소수 반올림용).
_WEIGHT_SUM_TOL = 1e-9


@dataclass(frozen=True)
class StrategySpec:
    """전략 하나의 완전한 선언.

    생성 시점에 값을 검증한다(`__post_init__`). 잘못된 선언이 조용히 다른 전략으로
    돌지 않게 하기 위해서다 — 예전에는 `selection` 오타가 조용히 SMA13 이 됐다.

    Attributes:
        name: 구성 이름 (수익률 시리즈 이름·지표표의 행 이름이 된다).
        canary: 위험 경보용 자산. **투자 대상과 분리한다** — VAA 는 이 둘을
            겸해서, 살 생각도 없는 EEM·EFA 약세가 포트폴리오를 방어로 밀어냈다.
        offensive: 위험 국면이 아닐 때 고를 후보
        defensive: 위험 국면에 고를 후보
        top_n_offensive: 공격 국면에 고를 자산 수 (동일가중).
        top_n_defensive: 방어 국면에 고를 자산 수 (동일가중).
        selection: 선택 지표. `"13612w"`(VAA) 또는 `"sma13"`(BAA). 다른 값은 거부한다.
        cash_ticker: 지정하면 방어 자산이 이것보다 못할 때 현금으로 대체한다
            (dual momentum). `None` 이면 비활성.
        static_weights: 지정하면 시그널을 무시하고 이 비중을 유지한다 (기준선용).
            합이 1 이어야 하고 음수는 안 된다. 생성 뒤에는 읽기 전용
            (`MappingProxyType`)이라 등록된 스펙의 비중을 제자리에서 못 바꾼다.
            해시에서는 빠진다(매핑은 해시할 수 없다) — 동등 비교에는 들어간다.
        ma_overlay: True 면 벤치마크 200일 이평 오버레이를 얹는다
            (`backtest.run_spec` 이 읽는다).
        n_tranches: 리밸런싱 트랜치 슬리브 수. 1 이면 트랜치 없음.
    """

    name: str
    canary: tuple[str, ...]
    offensive: tuple[str, ...]
    defensive: tuple[str, ...]
    top_n_offensive: int
    top_n_defensive: int
    selection: str = "sma13"
    cash_ticker: str | None = None
    static_weights: Mapping[str, float] | None = field(default=None, hash=False)
    ma_overlay: bool = False
    n_tranches: int = 1

    def __post_init__(self) -> None:
        """선언을 검증하고 정적 비중을 읽기 전용으로 고정한다.

        Raises:
            ValueError: `selection` 이 `SELECTIONS` 밖이거나, `top_n` 이 음수거나,
                `n_tranches` 가 1 미만이거나, 정적 비중에 음수·비유한값이 있거나
                합이 1 이 아니면.
        """
        if self.selection not in SELECTIONS:
            allowed = sorted(SELECTIONS)
            raise ValueError(f"[{self.name}] selection={self.selection!r} — {allowed} 중 하나")
        if self.top_n_offensive < 0 or self.top_n_defensive < 0:
            raise ValueError(f"[{self.name}] top_n 은 음수일 수 없다")
        if self.n_tranches < 1:
            raise ValueError(f"[{self.name}] n_tranches={self.n_tranches} — 1 이상이어야 한다")
        if self.static_weights is not None:
            weights = dict(self.static_weights)
            bad = {t: w for t, w in weights.items() if not math.isfinite(w) or w < 0}
            if bad:
                raise ValueError(f"[{self.name}] 정적 비중에 음수·비유한값: {bad}")
            total = math.fsum(weights.values())
            if abs(total - 1.0) > _WEIGHT_SUM_TOL:
                raise ValueError(f"[{self.name}] 정적 비중 합이 1 이 아니다: {total}")
            # frozen 이라 일반 대입이 막혀 있다 — 생성 시 한 번만 읽기 전용 사본으로 바꾼다.
            object.__setattr__(self, "static_weights", MappingProxyType(weights))

    def tickers(self) -> list[str]:
        """이 전략이 필요로 하는 전체 티커.

        Returns:
            카나리아·공격·방어·현금·정적 비중 티커의 합집합 (정렬, 중복 없음).
        """
        names = set(self.canary) | set(self.offensive) | set(self.defensive)
        if self.cash_ticker:
            names.add(self.cash_ticker)
        if self.static_weights:
            names |= set(self.static_weights)
        return sorted(names)


def is_defensive(spec: StrategySpec, mom: pd.DataFrame, date: pd.Timestamp) -> bool:
    """카나리아 중 **하나라도** 모멘텀이 음수거나 결측이면 방어 (breadth 규칙).

    결측(NaN)을 방어로 읽는 것은 보수적 기본값이다. 예전에는 NaN 을 "음수 아님",
    곧 공격으로 읽었다 — 경보기가 고장 난 달에 위험 자산을 사는 쪽이었다.

    Args:
        spec: 전략 선언. 카나리아가 비었으면 항상 공격이다.
        mom: 13612W 모멘텀 패널 (월말 × 티커).
        date: 판정할 월말 시점.

    Returns:
        방어 국면이면 True.
    """
    if not spec.canary:
        return False
    scores = mom.loc[date, list(spec.canary)]
    return bool(((scores < 0) | scores.isna()).any())


def select_weights(
    spec: StrategySpec,
    mom: pd.DataFrame,
    sel: pd.DataFrame,
    date: pd.Timestamp,
) -> dict[str, float]:
    """해당 시점의 목표 비중. 합은 1.0 (전액 현금 대체 시에도).

    정적 비중이 있으면 그대로 돌려준다. 아니면 국면에 맞는 후보군에서 선택
    지표 상위 `top_n` 개를 동일가중으로 고르고, 방어 국면이면 현금 티커보다
    못한 자산을 현금으로 바꾼다 (같은 티커로 바뀐 몫은 합산).

    선택 지표가 결측(NaN)인 후보는 순위에서 뺀다. 예전에는 NaN 이 정렬 맨 뒤로
    갔다가 `top_n` 이 유효 후보 수보다 크면 그대로 선택됐다.

    Args:
        spec: 전략 선언.
        mom: 13612W 모멘텀 패널 (월말 × 티커). 국면 판정과 `"13612w"` 선택에 쓴다.
        sel: SMA 비율 패널 (월말 × 티커). `"sma13"` 선택에 쓴다.
        date: 비중을 정할 월말 시점.

    Returns:
        티커 → 비중 (합 1.0).

    Raises:
        ValueError: 고를 후보가 하나도 없거나(`top_n=0`, 빈 후보군, 지표 전부 결측),
            방어 국면에서 현금 티커의 지표가 결측이면.
    """
    if spec.static_weights is not None:
        return dict(spec.static_weights)

    metric = mom if spec.selection == "13612w" else sel
    defensive = is_defensive(spec, mom, date)
    pool = list(spec.defensive) if defensive else list(spec.offensive)
    top_n = spec.top_n_defensive if defensive else spec.top_n_offensive

    ranked = metric.loc[date, pool].dropna().sort_values(ascending=False)
    picks = list(ranked.index[:top_n])
    if not picks:
        regime = "방어" if defensive else "공격"
        raise ValueError(
            f"[{spec.name}] {date} {regime} 국면에 고를 자산이 없다 — "
            f"후보 {pool}, top_n={top_n} (선택 지표가 전부 결측이거나 top_n=0)"
        )

    # dual momentum — 현금을 못 이기는 방어 자산은 현금으로 바꾼다.
    # SHY 를 연 0.05% 로 24% 기간 들고 있던 문제의 해법이다.
    if defensive and spec.cash_ticker:
        cash_score = float(metric.loc[date, spec.cash_ticker])
        if not np.isfinite(cash_score):
            # NaN 과의 비교는 늘 False 라 모든 방어 자산이 조용히 현금이 된다.
            raise ValueError(
                f"[{spec.name}] {date} 현금 티커 {spec.cash_ticker} 의 선택 지표가 결측이다"
            )
        picks = [t if metric.loc[date, t] > cash_score else spec.cash_ticker for t in picks]

    weight = 1.0 / len(picks)
    out: dict[str, float] = {}
    for t in picks:
        out[t] = out.get(t, 0.0) + weight
    return out
