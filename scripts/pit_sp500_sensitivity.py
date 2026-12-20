"""E안 walk-forward 를 시점 기준(point-in-time) S&P 500 편입으로 다시 잰다 (#100 리뷰 C1).

    systemd-run --user --scope -p MemoryMax=24G -p MemorySwapMax=0 -- \
      uv run python scripts/pit_sp500_sensitivity.py ~/data/us_micro.remeasure.duckdb \
        --config configs/strategy_lean_timed.json --space configs/space_small.json \
        --tickers-file ~/data/universe_sp500_ever.txt --method grid --trials 3 \
        --min-train-years 5 --objective calmar --end 2026-08-14 --out oos_pit_15.json

왜 필요한가: E안의 유니버스 파일 ``universe_sp500_ever.txt`` 는 **한 번이라도** S&P 500 에
들었던 종목 전부를 고정 목록으로 쓴다. 그래서 종목이 지수에 편입되기 몇 년 전부터 후보가
된다 — 나중에 편입될 만큼 컸다는 미래 정보다. 2026-12 재측정 보유의 32% 만 그날 실제
구성종목이었고, SIZE 팩터가 목록 안의 작은 종목(= 아직 편입 전)을 고른다.

여기서는 엔진을 바꾸지 않고 ``pipeline.build_universe`` 만 감싸, 기존 유니버스 마스크에
"그날 이전 가장 최근 분기 ``sp500`` 'historical' 스냅샷의 구성종목" 을 AND 한다(스냅샷
1998-03-31 ~ 2026-06-30, 각 500종목). 첫 스냅샷 이전 날짜는 첫 스냅샷을 쓴다 — 학습
구간에만 해당하고 검증 폴드는 모두 2002-12-31 이후에 시작한다. 나머지 인자는
``opt-factor optimize`` 에 그대로 넘긴다. 실측: 셀 3,473,598 → 2,347,901.

이것은 민감도 측정이지 새 전략이 아니다 — 설정·탐색 공간은 그대로다.
"""

from __future__ import annotations

import sys
from typing import Any

import duckdb
import pandas as pd

import opt_portfolio.factor.cli as cli
import opt_portfolio.factor.pipeline as plmod
from opt_portfolio.factor.universe.filters import build_universe as filters_build_universe


def membership_mask(store: str) -> pd.DataFrame:
    """분기 스냅샷의 (date × ticker) 구성종목 여부를 읽는다.

    Args:
        store: PIT 스토어(DuckDB) 경로. 읽기 전용으로 연다.

    Returns:
        스냅샷 날짜 × 티커의 bool 프레임.

    Raises:
        RuntimeError: ``sp500`` 표에 'historical' 행이 없을 때(조용히 빈 마스크로
            모든 종목을 지우지 않는다 — CLAUDE.md §1).
    """
    con = duckdb.connect(store, read_only=True)
    try:
        snap = con.execute("select date, ticker from sp500 where action = 'historical'").df()
    finally:
        con.close()
    if snap.empty:
        raise RuntimeError(f"sp500 'historical' 스냅샷이 없다: {store}")
    snap["date"] = pd.to_datetime(snap["date"])
    return pd.crosstab(snap["date"], snap["ticker"]).astype(bool)


def main(argv: list[str]) -> int:
    """유니버스 빌더를 감싼 뒤 ``opt-factor optimize`` 를 실행한다.

    Args:
        argv: ``STORE`` 다음에 ``optimize`` 인자들.

    Returns:
        ``optimize`` 의 종료 코드.
    """
    if not argv:
        print(__doc__)
        return 2
    store, rest = argv[0], argv[1:]
    members = membership_mask(store)
    # pipeline 이 filters 에서 import 한 그 함수다. 정의 모듈에서 가져온다(no_implicit_reexport).
    # 바꿔 끼우는 대상은 pipeline 의 이름이라 아래 setattr 는 plmod 에 한다.
    original = filters_build_universe

    def build_universe(ctx: Any, config: Any) -> pd.DataFrame:
        mask = original(ctx, config)
        m = members.reindex(columns=mask.columns, fill_value=False)
        m = m.reindex(m.index.union(mask.index)).ffill().bfill().reindex(mask.index)
        m = m.fillna(False).astype(bool)
        out = mask & m
        print(
            f"PIT S&P500: cells {int(mask.values.sum())} -> {int(out.values.sum())}; "
            f"tickers ever eligible {int(mask.any().sum())} -> {int(out.any().sum())}",
            flush=True,
        )
        return out

    setattr(plmod, "build_universe", build_universe)  # noqa: B010 — 시그니처 차이를 mypy 가 버전마다 달리 본다
    return int(cli.main(["optimize", "--store", store, *rest]) or 0)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
