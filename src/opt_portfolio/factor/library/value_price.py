"""
가치 팩터 — Price 관련 (22개)

퀀트 관점:
- 배수형 팩터(PER/PBR/PSR…)는 `invert=True` 로 등록한다. 배수를 그대로
  오름차순 정렬하면 적자기업의 음수 PER 이 '가장 싼 주식'으로 올라온다.
  역수(수익률 형태)로 스코어링하면 적자기업은 자연스럽게 하위로 간다.
- TTM 배수는 분자(mcap)가 아니라 분모에만 ttm 을 건다 — mcap / ttm(x).
"""

from __future__ import annotations

from opt_portfolio.factor.dsl.expr import F
from opt_portfolio.factor.dsl.registry import factor
from opt_portfolio.factor.library.quality import positive

# ------------------------------------------------------------------ 사이즈

SIZE = factor(
    "SIZE",
    F.mcap,
    category="value_price",
    label="시가총액",
    direction=-1,  # 소형주 프리미엄: 작을수록 좋음
    requires=("SEP",),
    notes="Fama-French SMB. 유동성 필터와 함께 써야 실현 가능",
)

# --------------------------------------------------- 이익 · 자산 기반 배수 (12개)

PER = factor(
    "PER",
    F.mcap / F.netinc,
    category="value_price",
    label="PER",
    invert=True,
    requires=("SF1", "SEP"),
)
PBR = factor(
    "PBR",
    F.mcap / F.equity,
    category="value_price",
    label="PBR",
    invert=True,
    requires=("SF1", "SEP"),
)
PSR = factor(
    "PSR",
    F.mcap / F.revenue,
    category="value_price",
    label="PSR",
    invert=True,
    requires=("SF1", "SEP"),
)
POR = factor(
    "POR",
    F.mcap / F.opinc,
    category="value_price",
    label="POR",
    invert=True,
    requires=("SF1", "SEP"),
)
PCR = factor(
    "PCR",
    F.mcap / F.ncfo,
    category="value_price",
    label="PCR",
    invert=True,
    requires=("SF1", "SEP"),
    notes="영업활동현금흐름 기준 — 이익 조정에 덜 취약",
)
PFCR = factor(
    "PFCR",
    F.mcap / F.fcf,
    category="value_price",
    label="PFCR",
    invert=True,
    requires=("SF1", "SEP"),
)
PGPR = factor(
    "PGPR",
    F.mcap / F.gp,
    category="value_price",
    label="PGPR",
    invert=True,
    requires=("SF1", "SEP"),
)

PRR = factor(
    "PRR",
    F.mcap / F.rnd,
    category="value_price",
    label="PRR",
    invert=True,
    neutralize=("sector",),
    requires=("SF1", "SEP"),
    notes="R&D 미지출 기업이 다수 → NaN. 섹터 중립 필수",
)
PAR = factor(
    "PAR",
    F.mcap / F.assets,
    category="value_price",
    label="PAR",
    invert=True,
    requires=("SF1", "SEP"),
    notes="[정의 추정] 시가총액/총자산",
)
#: 방향 주의(리뷰 VP-2): 역수 스코어 `발생액 / 시총` 을 direction +1 로 보므로 발생액이 클수록
#: 좋다고 본다 — `AC_A`·`ACCRUAL_CF`·`NOA`(Sloan 1996, direction −1)와 정반대 가설이다.
#: +1 은 근거가 있어서가 아니라 배수형 팩터의 기본 규약(invert)을 물려받은 것이다. 뒤집지
#: 않는 이유: 2026-08 IC 스캔(`results/analysis/ic_all.csv`, IC −0.0031·t −0.14)을 이미 봤고,
#: 본 뒤에 부호를 바꾸면 사후 선택이다(가속 팩터 AC-3 와 같은 원칙). 이 팩터를 쓰려면 방향을
#: 미리 정하고 새 시도로 센다.
PACR = factor(
    "PACR",
    F.mcap / (F.netinc - F.ncfo),
    category="value_price",
    label="PACR",
    invert=True,
    requires=("SF1", "SEP"),
    notes=(
        "[정의 추정] 시가총액/발생액. 발생액 부호가 불안정해 해석 주의. 방향(+1 = 발생액 "
        "클수록 좋음)이 Sloan 발생액 팩터와 반대 — 근거 없는 규약 상속 (VP-2)"
    ),
)
PITR = factor(
    "PITR",
    F.mcap / F.intangibles,
    category="value_price",
    label="PITR",
    invert=True,
    neutralize=("sector",),
    requires=("SF1", "SEP"),
    notes="[정의 추정] 시가총액/무형자산. 무형자산 0 기업 다수",
)

# ------------------------------------------------------------------ TTM 변형
# 주의: TTM 배수는 ttm(mcap/x) 이 아니라 mcap / ttm(x) 다.
# 전자는 일별 그리드에 ttm 을 거는 오류이고 (GridError 로 차단됨),
# 의미상으로도 '비율의 4분기 합'은 배수가 아니다.

_TTM_MULTIPLES = [
    ("PER_TTM", F.netinc, "PER (TTM)", "PER"),
    ("PSR_TTM", F.revenue, "PSR (TTM)", "PSR"),
    ("POR_TTM", F.opinc, "POR (TTM)", "POR"),
    ("PCR_TTM", F.ncfo, "PCR (TTM)", "PCR"),
    ("PGPR_TTM", F.gp, "PGPR (TTM)", "PGPR"),
]

TTM_MULTIPLE_FACTORS = {
    name: factor(
        name,
        F.mcap / denom.ttm(),
        category="value_price",
        label=label,
        invert=True,
        requires=("SF1", "SEP"),
        derived_from=base,
    )
    for name, denom, label, base in _TTM_MULTIPLES
}

# ------------------------------------------------------------------ 그레이엄 NCAV

NCAV = factor(
    "NCAV",
    (F.assetsc - F.liabilities) / F.mcap,
    category="value_price",
    label="NCAV",
    requires=("SF1", "SEP"),
    notes="순유동자산 / 시가총액. >1 이면 청산가치 미만 거래",
)

# ------------------------------------------------------------------ 주주환원

DIV_YIELD = factor(
    "DIV_YIELD",
    (-F.ncfdiv).ttm() / F.mcap,
    category="value_price",
    label="배당수익률",
    requires=("SF1", "SEP"),
    notes="ncfdiv 는 현금유출이라 음수로 기록됨 → 부호 반전",
)

SHAREHOLDER_YIELD = factor(
    "SHAREHOLDER_YIELD",
    ((-F.ncfdiv) + (-F.ncfcommon)).ttm() / F.mcap,
    category="value_price",
    label="주주수익률",
    requires=("SF1", "SEP"),
    notes=(
        "배당 + 자사주매입 순액. 미국 대형주는 배당보다 자사주매입 규모가 커서 "
        "배당수익률만 보면 주주환원을 절반도 못 본다. 증자 시 ncfcommon 이 "
        "양수가 되어 희석이 음의 기여로 잡히는 것도 의도된 동작."
    ),
)

# ------------------------------------------------------------------ PEG (두 정의)

#: PER·성장률 어느 쪽이든 0 이하면 PEG 가 음수가 되어 direction −1 에서 **최상위**로 간다
#: (EPS 가 줄어든 흑자 기업, EPS 가 개선된 적자 기업). 노트가 약속한 "≤ 0 이면 NaN" 을
#: 두 항 모두에 건다(리뷰 VP-1). 성장률은 1년(TTM EPS 의 YoY)이다 — 스펙의 3년 CAGR 은
#: 12분기 EPS 이력을 요구해 표본이 줄고, 스펙을 코드에 맞췄다.
PEG_TTM = factor(
    "PEG_TTM",
    positive(F.mcap / F.netinc.ttm()) / positive(F.epsdil.ttm().yoy() * 100.0),
    category="value_price",
    label="PEG (trailing)",
    invert=False,
    direction=-1,  # 낮을수록 좋음
    requires=("SF1", "SEP"),
    notes="Sharadar 단독 계산 가능. PER(TTM) ≤ 0 이거나 1년 EPS(TTM) 성장률 ≤ 0 이면 NaN",
)

PEG_FWD = factor(
    "PEG_FWD",
    positive(F.mcap / F.netinc.ttm()) / positive(F.eps_growth_fwd * 100.0),
    category="value_price",
    label="PEG (forward)",
    direction=-1,
    requires=("SF1", "SEP", "FMP"),
    notes=(
        "정통 정의. FMP 애널리스트 추정치 필요 — 미구독 시 자동 비활성화. "
        "PER(TTM) ≤ 0 이거나 선행 성장률 ≤ 0 이면 NaN"
    ),
)
