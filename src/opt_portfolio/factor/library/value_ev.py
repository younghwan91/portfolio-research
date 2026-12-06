"""
가치 팩터 — EV 관련 (9개)

EV = 시가총액 + 총차입금 − 현금성자산

퀀트 관점:
- EV 배수는 자본구조 중립이라 차입 수준이 제각각인 유니버스에서
  PER/PBR 보다 비교 가능성이 높다.
- 순현금 기업(현금 > 차입금 + 시총)은 EV 가 음수가 되어 배수 부호가
  뒤집힌다. `EV <= 0` 은 NaN 으로 떨어뜨린다 — 모든 팩터가 `EV_EXPR` 이 아니라
  `positive(EV_EXPR)` 를 쓴다(리뷰 EV-1). 가드가 없던 동안 흑자 순현금 기업은 수익률형
  스코어(`x / EV`)가 음수라 최하위, 적자 순현금 기업은 상위였고, `EV`(direction −1)에서는
  음수 EV 가 최상위였다.
- 소수주주지분은 스키마에 없어 빠진다(`01-factor-spec.md` §2, 리뷰 EV-3).
"""

from __future__ import annotations

from opt_portfolio.factor.dsl.expr import F
from opt_portfolio.factor.dsl.registry import factor
from opt_portfolio.factor.library.quality import positive

#: 벤더 제공 `ev` 대신 자체 계산 — 벤더 간 정의 차이를 흡수한다. 가드 없는 원식이다.
EV_EXPR = F.mcap + F.debt - F.cashneq

#: 팩터가 쓰는 EV — 0 이하인 칸은 NaN.
_EV = positive(EV_EXPR)

EV = factor(
    "EV",
    _EV,
    category="value_ev",
    label="EV",
    direction=-1,
    requires=("SF1", "SEP"),
    notes="EV ≤ 0(순현금 > 시총) 이면 NaN",
)

_ACCRUAL_NOTE = (
    "발생액 부호 불안정 — 해석 주의. 방향(+1 = 발생액 클수록 좋음)이 Sloan 발생액 "
    "팩터와 반대 — 근거 없는 규약 상속, IC 를 본 뒤라 뒤집지 않음 (VP-2·EV-2)"
)

#: (팩터명, 분모 표현식, 한글 라벨, 비고)
_EV_MULTIPLES = [
    ("EV_NET", F.netinc, "EV/Net", ""),
    ("EV_SALES", F.revenue, "EV/Sales", ""),
    ("EV_EBITDA", F.ebitda, "EV/EBITDA", "가장 널리 쓰이는 EV 배수"),
    ("EV_EBIT", F.ebit, "EV/EBIT", ""),
    ("EV_GP", F.gp, "EV/GP", "매출총이익 기준 — 회계 재량이 가장 적음"),
    ("EV_RD", F.rnd, "EV/R&D", "R&D 미지출 기업 다수 → NaN"),
    ("EV_CF", F.ncfo, "EV/CF", ""),
    ("EV_AC", F.netinc - F.ncfo, "EV/AC", _ACCRUAL_NOTE),
]

EV_FACTORS = {
    name: factor(
        name,
        _EV / denom,
        category="value_ev",
        label=label,
        invert=True,
        neutralize=("sector",) if name == "EV_RD" else (),
        requires=("SF1", "SEP"),
        notes=f"{notes}. EV ≤ 0 이면 NaN" if notes else "EV ≤ 0 이면 NaN",
    )
    for name, denom, label, notes in _EV_MULTIPLES
}

__all__ = ["EV", "EV_EXPR", "EV_FACTORS"]
