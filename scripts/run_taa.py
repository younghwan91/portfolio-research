"""사전 등록 9개 구성을 돌리고 PBO/DSR 로 판정한다.

    uv run python scripts/run_taa.py

결과가 나쁘면 목록을 늘리고 싶어진다. **늘리지 않는다** — 그 순간 DSR 이
의미를 잃는다.
"""

from __future__ import annotations

import logging

import pandas as pd

from opt_portfolio.factor.research.overfitting import probability_of_backtest_overfitting
from opt_portfolio.taa.data import load_prices
from opt_portfolio.taa.evaluate import evaluate_all, verdict
from opt_portfolio.taa.registry import REGISTERED

START, END = pd.Timestamp("2007-06-30"), pd.Timestamp("2026-08-31")
#: 편도 거래비용 (bp) — 전량 교체는 왕복 20bp (`taa/backtest.py` 비용 규약).
COST_BPS = 10.0
_MIN_MONTHS = 200


def clip_to_window(daily: pd.DataFrame, end: pd.Timestamp) -> pd.DataFrame:
    """검증 구간 끝(`end`) 뒤의 가격을 버리고, 버린 거래일 수를 출력한다.

    `evaluate_all(end=...)` 의 `end` 는 **결정 월말**의 상한이라, `end` 월말에 내린 결정의
    다음 달 수익률이 그대로 들어온다. 데이터가 `end` 뒤로 반달만 더 있으면(벌크 끝
    2026-09-10) 그 반달이 "9월 한 달"로 공통 구간 끝에 조용히 붙는다(CLAUDE.md §1).
    잘라 두면 마지막 실현 달이 `end` 의 달이고, 구간이 데이터 갱신에 따라 움직이지 않는다.

    Args:
        daily: 일별 가격 패널(인덱스 = 거래일).
        end: 검증 구간 끝(월말).

    Returns:
        `end` 이하 거래일만 남긴 패널.
    """
    after = int((daily.index > end).sum())
    if after:
        print(
            f"검증 구간 끝 {end.date()} 뒤의 {after}거래일을 잘랐다 "
            f"(데이터 끝 {daily.index.max().date()})"
        )
    return daily.loc[daily.index <= end]


def main() -> int:
    """등록된 구성을 공통 구간에서 평가하고 지표·PBO·판정을 출력한다.

    마지막 관측일이 월말이 아니면 경고만 하고 계속한다. 적재·절단 로그(티커별 행 수,
    공통 구간으로 잘린 행 수, 결측 경고)는 INFO 로 화면에 낸다. Sharpe·DSR 은
    초과수익(연 `constants.RISK_FREE_RATE`) 기준, PBO 는 원수익률 행렬로 잰다.

    Returns:
        종료 코드(정상이면 0).

    Raises:
        SystemExit: 어느 구성이든 관측 개월수가 ``_MIN_MONTHS`` 미만일 때.
    """
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    tickers = sorted({t for spec in REGISTERED.values() for t in spec.tickers()})
    daily = clip_to_window(load_prices(tickers), END)
    last_date = daily.index.max()
    print(f"가격 패널: {daily.shape[1]}종목 {daily.index.min().date()} ~ {last_date.date()}")
    # 마지막 관측일이 월말 근처가 아니면 to_monthly 가 그 반달치 데이터를
    # "그 달 전체"로 라벨링한다 — 조용히 반달을 한 달로 세는 절단이다.
    if last_date.date() != (last_date + pd.offsets.MonthEnd(0)).date():
        print(
            f"⚠ 마지막 데이터 {last_date.date()} 가 월말이 아니다 — "
            "마지막 달은 반달치 데이터를 한 달로 라벨링한 것일 수 있다"
        )

    metrics, matrix = evaluate_all(daily, start=START, end=END, cost_bps=COST_BPS)

    # 아홉 구성이 전부 같은 구간에서 비교됐는지를 보여준다 — 개별 months 가
    # 200 미만이면 데이터 구간이 의심스러운 상태이므로 여기서 멈춘다.
    start_d, end_d = matrix.index.min().date(), matrix.index.max().date()
    print(f"\n공통 구간: {start_d} ~ {end_d} ({len(matrix)}개월)")
    too_short = metrics.index[metrics["months"] < _MIN_MONTHS]
    if len(too_short) > 0:
        raise SystemExit(
            f"다음 구성이 {_MIN_MONTHS}개월 미만이다 — 데이터 구간을 확인하라: {list(too_short)}"
        )

    pbo = probability_of_backtest_overfitting(matrix).pbo

    print("\n=== 지표 ===")
    print(metrics.to_string(float_format=lambda v: f"{v:.4f}"))
    print(f"\nPBO = {pbo:.3f}  (관측 {len(matrix)}개월 × 구성 {matrix.shape[1]}개)")
    print("\n=== 판정 ===")
    baseline_calmar = float(metrics.loc["static_60_40", "calmar"])
    print(verdict(metrics, pbo, baseline_calmar, baseline_name="static_60_40").to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
