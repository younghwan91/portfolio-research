"""
퀄리티 팩터 (36개)

퀀트 관점:
- GP/A (Novy-Marx 2013) 가 미장에서 가장 강건하게 검증된 퀄리티 팩터다.
  순이익은 회계 재량 여지가 크지만 매출총이익은 조작이 어렵다.
- 발생액(AC) 계열은 **낮을수록 좋다** (Sloan 1996). direction=-1 로 명시.
- R&D 집약도는 섹터 편향이 극심해 중립화 없이는 '기술주 베팅'과 같다.
- 0 이하가 될 수 있는 분모(자기자본·투하자본·이익)는 `positive()` 로 감싸 그 칸을 NaN 으로
  둔다. 음수 분모는 비율의 부호를 뒤집는다 — 자본잠식 기업이 `DEBT_RATIO`(direction −1)
  최상위로, 적자·자본잠식 기업이 `ROE` 양수로 올라왔다. 윈저로는 부호를 못 고친다(리뷰 QL-2).
  총자산·무형자산·차입금·매출처럼 음수가 될 수 없는 분모에는 걸지 않는다.
"""

from __future__ import annotations

import pandas as pd

from opt_portfolio.constants import TRADING_DAYS_PER_YEAR
from opt_portfolio.factor.dsl.expr import Expr, F, UnaryOp
from opt_portfolio.factor.dsl.registry import factor
from opt_portfolio.factor.library._quarterly_ops import (
    QuarterlyLag,
    avg_balance,
    quarterly_rolling_std,
)

_SF1 = ("SF1",)
_SF1_SEP = ("SF1", "SEP")


def _positive_only(frame: pd.DataFrame) -> pd.DataFrame:
    """0 이하인 칸을 NaN 으로 바꾼다.

    Args:
        frame: (date × ticker) 값 프레임.

    Returns:
        양수 칸만 남기고 나머지(0·음수·결측)는 NaN 인 프레임.
    """
    return frame.where(frame > 0)


def positive(expr: Expr) -> Expr:
    """비율 분모의 부호 가드 — 0 이하인 칸을 NaN 으로 둔다 (리뷰 QL-2·EX-3·OA-4·EV-1).

    음수 분모는 비율의 부호를 뒤집어 순위를 거꾸로 만든다(자본잠식 기업의 차입금비율이
    음수가 되어 direction −1 에서 최상위). 0 분모는 이미 `_safe_div` 가 NaN 으로 두므로
    여기서는 음수를 막는 것이 핵심이다. 그리드·공시일은 자식 그대로다.

    Args:
        expr: 분모로 쓸 표현식 (분기·일별 어느 그리드든).

    Returns:
        `positive(expr)` 로 표기되는 `UnaryOp`.
    """
    return UnaryOp(expr, _positive_only, "positive")


def _annual_avg(expr: Expr) -> Expr:
    """연초·연말 평균 잔액 `(x_t + x_{t-4}) / 2` — TTM 플로우 비율의 분모.

    4분기 합(TTM) 분자를 직전 분기와의 2점 평균(`avg_balance`)으로 나누면 분자와 분모의
    기간이 어긋난다. TTM 기간의 기초·기말 잔액 평균이 정의상 맞다(리뷰 QL-5). 4분기 전 값은
    `QuarterlyLag` 로 읽어 분기 행이 빠져도 달력상 4분기 전을 가리킨다.

    Args:
        expr: 분기 그리드의 스톡(잔액) 표현식.

    Returns:
        `(expr + q_lag(expr, 4)) / 2` 표현식.
    """
    return (expr + QuarterlyLag(expr, 4)) / 2.0


# ------------------------------------------------------------------ 수익성

ROE = factor(
    "ROE",
    F.netinc / positive(avg_balance(F.equity)),
    category="quality",
    label="ROE",
    requires=_SF1,
    notes="평균 자기자본 ≤ 0 이면 NaN (QL-2)",
)
ROA = factor(
    "ROA", F.netinc / avg_balance(F.assets), category="quality", label="ROA", requires=_SF1
)
# TTM 비율 = ttm(분자)/분모 — ttm(비율)은 '분기 비율의 합'이라 의미가 다르다.
# 분모는 TTM 기간의 기초·기말 평균이다(`_annual_avg`, QL-5).
ROE_TTM = factor(
    "ROE_TTM",
    F.netinc.ttm() / positive(_annual_avg(F.equity)),
    category="quality",
    label="ROE (TTM)",
    requires=_SF1,
    derived_from="ROE",
    notes="분모 = (자기자본_t + 자기자본_{t-4}) / 2, 0 이하이면 NaN",
)
ROA_TTM = factor(
    "ROA_TTM",
    F.netinc.ttm() / _annual_avg(F.assets),
    category="quality",
    label="ROA (TTM)",
    requires=_SF1,
    derived_from="ROA",
    notes="분모 = (총자산_t + 총자산_{t-4}) / 2",
)

ROIC = factor(
    "ROIC",
    (F.ebit - F.taxexp) / positive(avg_balance(F.invcap)),
    category="quality",
    label="ROIC",
    requires=_SF1,
    notes=(
        "NOPAT / 평균 투하자본. NOPAT 은 `ebit − taxexp` 근사다 — 법인세비용 전체를 빼므로 "
        "영업외 손익·이연법인세 몫이 섞이고, 세금 환급 분기에는 NOPAT > EBIT 이 된다. "
        "정석(EBIT × (1 − 실효세율))은 세전이익 필드가 스키마에 없어 쓰지 않는다(리뷰 QL-6). "
        "평균 투하자본 ≤ 0 이면 NaN"
    ),
)
GPIC = factor(
    "GPIC",
    F.gp / positive(avg_balance(F.invcap)),
    category="quality",
    label="GPIC",
    requires=_SF1,
    notes="[정의 추정] 매출총이익 / 투하자본. 평균 투하자본 ≤ 0 이면 NaN",
)
RIC = factor(
    "RIC",
    F.rnd / positive(avg_balance(F.invcap)),
    category="quality",
    label="RIC",
    neutralize=("sector",),
    requires=_SF1,
    notes="[정의 추정] 연구개발비 / 투하자본. 평균 투하자본 ≤ 0 이면 NaN",
)

GP_E = factor(
    "GP_E",
    F.gp / positive(F.equity),
    category="quality",
    label="GP/E",
    requires=_SF1,
    notes="자기자본 ≤ 0 이면 NaN",
)
GP_A = factor(
    "GP_A",
    F.gp / F.assets,
    category="quality",
    label="GP/A",
    requires=_SF1,
    notes=(
        "Novy-Marx 총이익성 — 미장 최강 퀄리티 팩터. 한 분기 GP 라 계절성(4분기에 오르는 "
        "소매업 등)이 횡단면에 섞인다 — 계절성 없는 판은 GP_A_TTM (리뷰 QL-7)"
    ),
)
GP_A_TTM = factor(
    "GP_A_TTM",
    F.gp.ttm() / F.assets,
    category="quality",
    label="GP/A (TTM)",
    requires=_SF1,
    derived_from="GP_A",
)

GP_IT = factor(
    "GP_IT",
    F.gp / F.intangibles,
    category="quality",
    label="GP/IT",
    neutralize=("sector",),
    requires=_SF1,
    notes="[정의 추정] / 무형자산",
)
OP_IT = factor(
    "OP_IT",
    F.opinc / F.intangibles,
    category="quality",
    label="OP/IT",
    neutralize=("sector",),
    requires=_SF1,
    notes="[정의 추정] / 무형자산",
)
ROIT = factor(
    "ROIT",
    F.netinc / F.intangibles,
    category="quality",
    label="ROIT",
    neutralize=("sector",),
    requires=_SF1,
    notes="[정의 추정] / 무형자산",
)

ROCE = factor(
    "ROCE",
    F.ebit / positive(F.assets - F.liabilitiesc),
    category="quality",
    label="ROCE",
    requires=_SF1,
    notes="EBIT / (총자산 − 유동부채). 사용자본 ≤ 0 이면 NaN",
)

# ------------------------------------------------------------- 회전율 · 마진

IT_TURNOVER = factor(
    "IT_TURNOVER",
    F.revenue / F.intangibles,
    category="quality",
    label="무형자산 Turnover",
    neutralize=("sector",),
    requires=_SF1,
)
ASSET_TURNOVER = factor(
    "ASSET_TURNOVER",
    F.revenue / avg_balance(F.assets),
    category="quality",
    label="Asset Turnover",
    requires=_SF1,
)
ASSET_TURNOVER_TTM = factor(
    "ASSET_TURNOVER_TTM",
    F.revenue.ttm() / _annual_avg(F.assets),
    category="quality",
    label="Asset Turnover (TTM)",
    requires=_SF1,
    derived_from="ASSET_TURNOVER",
    notes="분모 = (총자산_t + 총자산_{t-4}) / 2",
)

GPM = factor("GPM", F.gp / F.revenue, category="quality", label="GPM", requires=_SF1)
OPM = factor("OPM", F.opinc / F.revenue, category="quality", label="OPM", requires=_SF1)
NPM = factor("NPM", F.netinc / F.revenue, category="quality", label="NPM", requires=_SF1)

# ------------------------------------------------------------------ R&D 집약도

#: 이익 분모는 적자 분기에 음수다 — 음수 분모가 순위를 지배하지 않게 0 이하를 NaN 으로 (QL-2)
_RND_RATIOS = [
    ("RND_REVENUE", F.revenue, "R&D / 매출액"),
    ("RND_GP", positive(F.gp), "R&D / 매출총이익"),
    ("RND_OPINC", positive(F.opinc), "R&D / 영업이익"),
    ("RND_NETINC", positive(F.netinc), "R&D / 순이익"),
]

RND_FACTORS = {
    name: factor(
        name,
        F.rnd / denom,
        category="quality",
        label=label,
        neutralize=("sector",),
        requires=_SF1,
        notes="섹터 중립화 없이는 기술주 섹터 베팅과 구분 불가",
    )
    for name, denom, label in _RND_RATIOS
}

# ------------------------------------------------------------- 발생액 (낮을수록 좋음)

_ACCRUAL = F.netinc - F.ncfo

AC_A = factor(
    "AC_A",
    _ACCRUAL / avg_balance(F.assets),
    category="quality",
    label="AC/A",
    direction=-1,
    requires=_SF1,
    notes="Sloan(1996) 발생액 이상현상",
)
AC_E = factor(
    "AC_E",
    _ACCRUAL / positive(avg_balance(F.equity)),
    category="quality",
    label="AC/E",
    direction=-1,
    requires=_SF1,
    notes="평균 자기자본 ≤ 0 이면 NaN",
)

# ------------------------------------------------------------- 안정성 · 재무구조

_DAILY_RET = F.close.pct_change(1)

VOL_52W = factor(
    "VOL_52W",
    _DAILY_RET.rolling_std(252) * (TRADING_DAYS_PER_YEAR**0.5),
    category="quality",
    label="변동성 (52주)",
    direction=-1,
    requires=("SEP",),
    notes="저변동성 이상현상 — 낮을수록 좋음",
)
VOL_60D = factor(
    "VOL_60D",
    _DAILY_RET.rolling_std(60) * (TRADING_DAYS_PER_YEAR**0.5),
    category="quality",
    label="변동성 (60일)",
    direction=-1,
    requires=("SEP",),
)

OPINC_DEBT = factor(
    "OPINC_DEBT",
    F.opinc / F.debt,
    category="quality",
    label="영업이익 / 차입금",
    requires=_SF1,
    notes=(
        "이자보상배율 근사. 차입금은 음수가 될 수 없어 가드가 없고, 무차입 기업(차입금 0)은 "
        "비율이 정의되지 않아 NaN 으로 빠진다 — 가장 안전한 기업이 점수에서 빠지는 셈이다"
    ),
)
DEBT_RATIO = factor(
    "DEBT_RATIO",
    F.debt / positive(F.equity),
    category="quality",
    label="차입금비율",
    direction=-1,
    requires=_SF1,
    notes="자기자본 ≤ 0(자본잠식)이면 NaN — 예전에는 음수 비율로 최상위였다 (QL-2)",
)
RETENTION = factor(
    "RETENTION",
    F.retearn / positive(F.equity),
    category="quality",
    label="유보율",
    requires=_SF1,
    notes="자기자본 ≤ 0 이면 NaN",
)
CURRENT_RATIO = factor(
    "CURRENT_RATIO", F.assetsc / F.liabilitiesc, category="quality", label="유동비율", requires=_SF1
)

# 이익변동성: 자산대비 이익률의 20분기 표준편차. 분기 그리드에서 계산하므로
# rolling_std(일별 전용) 대신 분기 롤링 노드(`quarterly_rolling_std`)를 쓴다.
EARNINGS_VOL = factor(
    "EARNINGS_VOL",
    quarterly_rolling_std(F.netinc / F.assets, window=20),
    category="quality",
    label="이익변동성",
    direction=-1,
    requires=_SF1,
    notes=(
        "ROA 의 20분기 표준편차 — 낮을수록 이익의 예측가능성이 높음. 한 분기 ROA 라 "
        "계절 업종의 변동성이 과대하게 잡힌다 — 계절성 없는 판은 EARNINGS_VOL_TTM"
    ),
)
#: 계절성 제거판 (리뷰 QL-7). TTM ROA 는 4분기 창이 겹쳐 분기 ROA 보다 매끄럽다 — 값의
#: 크기는 EARNINGS_VOL 과 비교할 수 없고, 횡단면 순위만 의미가 있다.
EARNINGS_VOL_TTM = factor(
    "EARNINGS_VOL_TTM",
    quarterly_rolling_std(F.netinc.ttm() / F.assets, window=20),
    category="quality",
    label="이익변동성 (TTM)",
    direction=-1,
    requires=_SF1,
    derived_from="EARNINGS_VOL",
    notes="TTM ROA 의 20분기 표준편차 (최소 10개 관측 — TTM 3분기를 더해 13분기 이력부터)",
)

# ------------------------------------------------------------------ 복합 스코어

from opt_portfolio.factor.library._composites import (  # noqa: E402
    altman_z_expr,
    piotroski_f_expr,
)

F_SCORE = factor(
    "F_SCORE",
    piotroski_f_expr(),
    category="quality",
    label="F-score",
    winsor=0.0,
    requires=_SF1,
    notes="Piotroski 9개 이진 항목 합 (0~9). 이산값이라 윈저라이즈 미적용",
)

ALTMAN_Z = factor(
    "ALTMAN_Z",
    altman_z_expr(),
    category="quality",
    label="Altman Z-score",
    requires=_SF1_SEP,
    notes="Z < 1.81 부실 위험. '관리종목 제외' 필터의 미장 대체재. "
    "금융업에는 부적용 → 금융주 제외 유니버스 전제",
)
