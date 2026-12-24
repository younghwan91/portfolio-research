"""
팩터 연구소 — 후보 팩터를 10분할 테스트와 IC 로 한 번에 걸러낸다.

    uv run python scripts/factor_lab.py --store ~/data/us.duckdb
    uv run python scripts/factor_lab.py --store ~/data/us_micro.duckdb \
        --tickers-file ~/data/universe_mid.txt --factors CBOP,NOA,GP_A

승격 기준 (셋 다 만족해야 정식 채택 후보):
  ① 10분할 스프레드 t > 2      — 상·하위 분위 수익차가 우연이 아니다
  ② 단조성 ≥ 0.6               — 분위가 오를수록 수익도 오른다
  ③ 회전율 < 0.15              — 비용이 알파를 먹지 않는다

단조성이 낮은데 IC 만 높은 팩터는 극단값 몇 개가 만든 신호일 가능성이 크다.
10분할이 5분할보다 이 구분에 민감해서 기본값으로 쓴다.
"""

from __future__ import annotations

import argparse
import math
import warnings
from pathlib import Path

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

import opt_portfolio.factor.library  # noqa: F401,E402  (레지스트리 등록)
from opt_portfolio.constants import TRADING_DAYS_PER_MONTH  # noqa: E402
from opt_portfolio.factor.cli import _read_ticker_file  # noqa: E402
from opt_portfolio.factor.data.store import PITStore  # noqa: E402
from opt_portfolio.factor.dsl.context import PanelContext  # noqa: E402
from opt_portfolio.factor.dsl.registry import REGISTRY, FactorSpec, context_fields  # noqa: E402
from opt_portfolio.factor.research.ic import (  # noqa: E402
    forward_returns,
    rank_ic,
    summarize_ic,
)
from opt_portfolio.factor.research.quantiles import analyze_quantiles  # noqa: E402

PROMOTION = {"spread_t": 2.0, "monotonicity": 0.6, "rank_change": 0.15}


def evaluate(
    ctx: PanelContext,
    spec: FactorSpec,
    dates: pd.DatetimeIndex,
    fwd: pd.DataFrame,
    n_quantiles: int,
    horizon: int = TRADING_DAYS_PER_MONTH,
) -> dict[str, str | float]:
    """한 팩터의 IC · 10분할 · 회전율.

    팩터 점수를 월말 그리드로 ffill 한 뒤 rank IC, 분위 분석, 횡단면 순위 변화로 잰
    회전율을 계산하고 ``PROMOTION`` 기준 통과 여부를 표시한다. IC·스프레드 t 의 겹침
    배수는 보유기간 ÷ 월간 그리드 간격이다 — 21일 보유면 1(예전에는 IC 요약에 21 을
    넘겨 t 가 √21 배 작았다, IC-5).

    Args:
        ctx: 일별 패널을 평가할 컨텍스트.
        spec: 평가할 팩터 정의.
        dates: 평가 날짜(월말 그리드).
        fwd: ``dates`` × ticker 선행 수익률.
        n_quantiles: 분위 수(기본 사용값 10).
        horizon: ``fwd`` 의 보유기간(거래일).

    Returns:
        결과 한 행. ``factor``·``category``·``ic``·``ic_ir``·``spread``(%)·``spread_t``·
        ``mono``·``rank_change``(순위 백분위의 월평균 변화)·``coverage``(0~1)와
        승격 기준을 모두 넘으면 ``"✓"`` 인 ``pass``.
    """
    panel = spec.score_panel(ctx, dates)
    overlap = max(1, math.ceil(horizon / TRADING_DAYS_PER_MONTH))
    ic = summarize_ic(rank_ic(panel, fwd), horizon=overlap)
    q = analyze_quantiles(panel, fwd, n_quantiles=n_quantiles, horizon=horizon)
    rank_change = float(panel.rank(axis=1, pct=True).diff().abs().mean().mean())
    passed = (
        abs(q.spread_t) >= PROMOTION["spread_t"]
        and q.monotonicity >= PROMOTION["monotonicity"]
        and rank_change <= PROMOTION["rank_change"]
    )
    return {
        "factor": spec.name,
        "category": spec.category,
        "ic": round(float(ic.mean), 4),
        "ic_ir": round(float(ic.ir), 3),
        "spread": round(float(q.spread) * 100, 3),
        "spread_t": round(float(q.spread_t), 2),
        "mono": round(float(q.monotonicity), 2),
        "rank_change": round(rank_change, 3),
        "coverage": round(float(panel.notna().mean().mean()), 3),
        "pass": "✓" if passed else "",
    }


def main(argv: list[str] | None = None) -> int:
    """후보 팩터를 평가해 스프레드 t 순으로 출력하고 승격 후보를 보고한다.

    평가 중 예외가 난 팩터는 건너뛰고 개수만 보고한다.

    Args:
        argv: 명령행 인자. ``None`` 이면 ``sys.argv`` 를 쓴다.

    Returns:
        종료 코드(항상 0).
    """
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--store", required=True)
    ap.add_argument("--tickers-file", default=None)
    ap.add_argument("--factors", default=None, help="쉼표 구분. 미지정 시 계산 가능한 전체")
    ap.add_argument("--quantiles", type=int, default=10)
    ap.add_argument("--horizon", type=int, default=TRADING_DAYS_PER_MONTH)
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)

    tickers = None
    if args.tickers_file:
        tickers = _read_ticker_file(Path(args.tickers_file))
        print(f"후보 유니버스: {len(tickers)}종목")

    if args.factors:
        specs = [REGISTRY.get(n.strip()) for n in args.factors.split(",") if n.strip()]
    else:
        have = {"SF1", "SEP"}
        specs = [s for s in REGISTRY.all() if set(s.requires) <= have]

    if not Path(args.store).exists():
        raise SystemExit(f"스토어가 없습니다: {args.store}")
    store = PITStore(args.store, read_only=True)
    # 평가할 팩터가 읽는 분기 필드만 싣는다 (감사 B-9). 알 수 없으면 None — 전부.
    ctx = store.build_context(tickers=tickers, quarterly_fields=context_fields(specs))
    close = ctx.daily["close"]
    grid = pd.Series(close.index, index=close.index).resample("ME").last().dropna()
    dates = pd.DatetimeIndex(grid.to_numpy())
    fwd = forward_returns(close, horizon=args.horizon).reindex(dates)
    print(f"{len(specs)}개 팩터 × {args.quantiles}분할 · 보유 {args.horizon}일\n")

    rows, skipped = [], []
    for i, spec in enumerate(specs, 1):
        try:
            rows.append(evaluate(ctx, spec, dates, fwd, args.quantiles, args.horizon))
        except Exception as exc:  # noqa: BLE001 — 한 팩터 실패로 연구소가 멈추지 않는다
            skipped.append((spec.name, type(exc).__name__))
        if i % 25 == 0:
            print(f"  {i}/{len(specs)} …", flush=True)

    df = pd.DataFrame(rows)
    df = df.reindex(df["spread_t"].abs().sort_values(ascending=False).index)
    if args.out:
        df.to_csv(args.out, index=False)
    print(f"\n평가 {len(df)} / 건너뜀 {len(skipped)}")
    for name, reason in skipped:
        print(f"  건너뜀: {name} — {reason}")
    print("승격 기준: |spread_t| ≥ 2 · 단조성 ≥ 0.6 · 순위 변화 ≤ 0.15\n")
    print(df.head(30).to_string(index=False))
    promoted = df[df["pass"] == "✓"]
    print(f"\n승격 후보 {len(promoted)}개: {', '.join(promoted['factor']) or '없음'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
