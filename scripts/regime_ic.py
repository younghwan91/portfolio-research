"""레짐별 팩터 IC — 팩터가 시장 상태에 따라 다르게 작동하는가.

연구 전용 표다 — `factor_ic_by_regime` 은 전체 표본 평균이라 look-ahead 다.
"""

import argparse
import pathlib
import warnings

import pandas as pd
from pandas.errors import PerformanceWarning

# 전역 "ignore" 는 pandas 의 silent-downcasting·pct_change pad 경고까지 숨겼다 — 이 레포의
# 조용한 절단 신호다(A 3-10). 결측 많은 횡단면에서 매번 나는 numpy 수치 경고만 끈다.
for _numeric_noise in (
    "Mean of empty slice",
    "All-NaN slice encountered",
    "invalid value encountered",
    "divide by zero encountered",
    "Degrees of freedom <= 0",
):
    warnings.filterwarnings("ignore", message=_numeric_noise, category=RuntimeWarning)
warnings.filterwarnings("ignore", category=PerformanceWarning)

import opt_portfolio.factor.library  # noqa: F401,E402
from opt_portfolio.constants import TRADING_DAYS_PER_MONTH  # noqa: E402
from opt_portfolio.factor.data.store import PITStore  # noqa: E402
from opt_portfolio.factor.dsl.registry import REGISTRY, context_fields  # noqa: E402
from opt_portfolio.factor.research.ic import forward_returns  # noqa: E402
from opt_portfolio.factor.research.regime import classify, factor_ic_by_regime  # noqa: E402

FACTORS = [
    "GP_A",
    "IT_TURNOVER",
    "REVENUE_GROWTH_YOY",
    "PFCR",
    "SIZE",
    "PER",
    "PSR",
    "POR",
    "PGPR",
    "NETINC_GROWTH_YOY",
    "OPINC_GROWTH_YOY",
    "GP_GROWTH_YOY",
    "MOM_12_1",
    "VOL_52W",
    "ACCRUAL_CF",
    "NOA",
]

ap = argparse.ArgumentParser(description=__doc__)
ap.add_argument("--store", required=True)
ap.add_argument("--out", required=True, help="IC 표를 쓸 CSV 경로")
args = ap.parse_args()

store = PITStore(args.store, read_only=True)
# 표의 팩터가 읽는 분기 필드만 싣는다 (감사 B-9). 모르는 이름은 아래 루프가 알린다.
ctx = store.build_context(
    quarterly_fields=context_fields(REGISTRY.get(n) for n in FACTORS if n in REGISTRY)
)
close = ctx.daily["close"]
grid = pd.Series(close.index, index=close.index).resample("ME").last().dropna()
dates = pd.DatetimeIndex(grid.to_numpy())
fwd = forward_returns(close, horizon=TRADING_DAYS_PER_MONTH).reindex(dates)

spy = close["SPY"].dropna()
regimes = classify(spy)
counts = regimes.reindex(dates, method="ffill").value_counts()
print("레짐별 관측 개월수:")
for k, v in counts.items():
    print(f"  {k:<18}{v:>4}개월")
print()

panels = {}
for name in FACTORS:
    try:
        panels[name] = REGISTRY.get(name).score_panel(ctx, dates)
    except Exception as exc:  # noqa: BLE001
        print(f"  (건너뜀: {name} — {type(exc).__name__})")

table = factor_ic_by_regime(panels, fwd, regimes)
cols = [c for c in ["bull_calm", "bull_turbulent", "bear_calm", "bear_turbulent"] if c in table]
table = table[cols]
pathlib.Path(args.out).write_text(table.to_csv(), encoding="utf-8")
print((table * 100).round(2).to_string())
