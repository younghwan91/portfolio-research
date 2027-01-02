"""
합성 데이터 데모 — API 키 없이 파이프라인 전체를 한 번 돌린다 (`opt-factor demo`).

`populate()` 는 합성 벤더 데이터로 PIT 스토어를 채운다. 테스트 픽스처
(`tests/factor/conftest.py`)도 같은 함수를 쓴다 — 데모와 테스트가 같은 데이터를 본다.

`run_demo()` 는 출력 디렉터리에 합성 스토어·전략·탐색 공간을 쓰고, 실제 CLI 핸들러
(`backtest` → 짧은 `optimize` → `report`)를 그대로 부른다. 데모용 지름길 코드가 없어서
데모가 돌면 그 경로가 돈다는 뜻이다.

**합성 데이터의 수치는 아무 의미가 없다.** 종목 드리프트를 품질 순위와 일부러 묶어
팩터가 '먹히게' 만들었다. 좋아 보이는 숫자가 실제 성과로 오인되지 않도록 모든 출력과
리포트 제목에 `SYNTHETIC_BANNER` 를 박는다 (`CLAUDE.md` §1-b).
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from opt_portfolio.constants import TRADING_DAYS_PER_MONTH
from opt_portfolio.factor.data.store import PITStore

#: 데모 출력·리포트 첫머리에 박는 경고 문구.
SYNTHETIC_BANNER = "SYNTHETIC DATA: numbers are meaningless"

START, END = "2018-01-02", "2021-12-31"
QUARTERS = pd.date_range("2017-03-31", "2021-12-31", freq="QE")

#: 일반 종목 20개 + 특수 케이스
NORMAL = [f"T{i:02d}" for i in range(20)]
SPECIAL: dict[str, dict[str, str]] = {
    "FINCO": {"sector": "Financial Services", "industry": "Banks - Regional"},
    "CHINACO": {"location": "Beijing, China"},
    "OILLP": {"name": "Oil Energy Partners L.P."},
    "PENNY": {},  # 주가 $2
    "LOSSCO": {},  # 만년 적자
}
TICKERS = NORMAL + list(SPECIAL)
BENCH = "SPY"

#: 데모 전략 — 합성 스토어에 있는 필드(gp·assets·netinc·equity·가격)로 계산되는 팩터만.
#: 방어 장치(최소 주가·거래대금·비용)는 기본값 그대로 켠다.
DEMO_STRATEGY: dict[str, Any] = {
    "_note": f"{SYNTHETIC_BANNER}. opt-factor demo 가 만든 설정이다.",
    "factors": ["GP_A", "ROE", "MOM_12_1"],
    "universe": {
        "_note": (
            "exclude_distressed=false: 합성 스토어에 Altman Z 필드(workingcapital 등)가 없다. "
            "index_membership=null: 합성 시장에는 지수 편입 이력이 없다"
        ),
        "min_price_usd": 5.0,
        "min_adv_usd": 1_000_000.0,
        "exclude_financials": True,
        "exclude_distressed": False,
        "index_membership": None,
    },
    "backtest": {"n_stocks": 8, "rebalance": "ME", "weighting": "equal", "max_weight": 0.25},
    "benchmark": BENCH,
    "subscribed": ["SF1", "SEP"],
}

#: 데모 탐색 공간 — 축 하나, 시도 몇 번이면 끝나도록 작게.
DEMO_SPACE: dict[str, Any] = {"n_stocks": ["int", 4, 12]}


def populate(store: PITStore, seed: int = 21) -> None:
    """합성 가격·분기 재무·13F·메타로 스토어를 채운다.

    종목 드리프트를 품질 순위와 연동해 팩터에 진짜 신호를 준다. 재무 공시일은
    기간말 + 45일, 13F 는 + 75일이다 (PIT 분리 검증용).

    Args:
        store: 쓰기 모드로 연 스토어.
        seed: 난수 시드.
    """
    rng = np.random.default_rng(seed)
    days = pd.date_range(START, END, freq="B")
    all_tickers = TICKERS + [BENCH]

    # ---- 가격: 종목별 드리프트 = 품질 순위와 연동 (팩터에 진짜 신호 부여)
    quality = np.linspace(0.0006, -0.0002, len(TICKERS))
    drift = np.append(quality, 0.0003)  # SPY
    rets = rng.normal(drift, 0.018, (len(days), len(all_tickers)))
    close = pd.DataFrame(100.0 * np.exp(np.cumsum(rets, axis=0)), index=days, columns=all_tickers)
    close["PENNY"] = 2.0
    volume = pd.DataFrame(1_000_000.0, index=days, columns=all_tickers)
    mcap = close * 10_000_000.0

    prices = pd.concat(
        [
            close.stack().rename("close"),
            close.stack().rename("closeunadj"),
            volume.stack().rename("volume"),
            mcap.stack().rename("mcap"),
        ],
        axis=1,
    ).reset_index()
    prices.columns = ["date", "ticker", "close", "closeunadj", "volume", "mcap"]
    store.upsert_prices(prices)

    # ---- 분기 재무 (SPY 제외): datekey = 기간말 + 45일
    rows = []
    for i, ticker in enumerate(TICKERS):
        base_income = 50.0 + 20.0 * quality[min(i, len(quality) - 1)] * 1e4
        for q_idx, q in enumerate(QUARTERS):
            netinc = base_income * (1.02**q_idx)
            if ticker == "LOSSCO":
                netinc = -10.0
            rows.append(
                {
                    "ticker": ticker,
                    "calendardate": q,
                    "datekey": q + pd.Timedelta(days=45),
                    "dimension": "ARQ",
                    "revenue": abs(netinc) * 5.0,
                    "netinc": netinc,
                    "gp": abs(netinc) * 2.5,
                    "assets": 1000.0 + 10.0 * q_idx,
                    "equity": 500.0,
                    "ncfo": netinc * 1.1,
                    "sharesbas": 1_000_000.0,
                }
            )
    store.upsert_fundamentals(pd.DataFrame(rows))

    # ---- 13F 집계: datekey = 기간말 + 75일 (SF1 보다 늦게 — avail 분리 검증용)
    own_rows = [
        {
            "ticker": t,
            "calendardate": q,
            "datekey": q + pd.Timedelta(days=75),
            "inst_shares": 400_000.0 + 1_000.0 * i,
            "inst_holders": 50.0 + i,
        }
        for i, q in enumerate(QUARTERS)
        for t in NORMAL[:5]
    ]
    store.upsert_institutions(pd.DataFrame(own_rows))

    # ---- 메타
    meta_rows = []
    for t in all_tickers:
        info = SPECIAL.get(t, {})
        meta_rows.append(
            {
                "ticker": t,
                "sector": info.get("sector", "Technology"),
                "industry": info.get("industry", "Software - Application"),
                "location": info.get("location", "California; U.S.A"),
                "category": "Domestic Common Stock" if t != BENCH else "ETF",
                "name": info.get("name", f"{t} Inc"),
                "siccode": "7372",
                "is_delisted": "N",
            }
        )
    store.upsert_tickers(pd.DataFrame(meta_rows))


def _banner() -> None:
    line = "=" * (len(SYNTHETIC_BANNER) + 8)
    print(f"\n{line}\n    {SYNTHETIC_BANNER}\n{line}")


def run_demo(out_dir: str | Path, *, trials: int = 4) -> Path:
    """합성 스토어를 만들고 backtest → 짧은 optimize → report 를 실행한다.

    Args:
        out_dir: 스토어·설정·리포트를 쓸 디렉터리. 없으면 만든다. 스토어는 매번 새로 만든다.
        trials: walk-forward 폴드당 시도 수.

    Returns:
        생성된 HTML 리포트 경로.
    """
    from opt_portfolio.factor import cli

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    store_path = out / "demo.duckdb"
    strategy_path = out / "strategy.json"
    space_path = out / "space.json"
    report_path = out / "tearsheet.html"
    oos_path = out / "oos_returns.json"

    started = time.perf_counter()
    _banner()
    print(f"[1/4] 합성 스토어 생성: {store_path}")
    store_path.unlink(missing_ok=True)
    with PITStore(str(store_path)) as store:
        populate(store)
        print(store.coverage().to_string(index=False))
    strategy_path.write_text(json.dumps(DEMO_STRATEGY, indent=2), encoding="utf-8")
    space_path.write_text(json.dumps(DEMO_SPACE, indent=2), encoding="utf-8")

    common = {
        "store": str(store_path),
        "config": str(strategy_path),
        "tickers_file": None,
        "start": None,
        "end": None,
    }
    print("\n[2/4] backtest (참고용 단일 백테스트)")
    cli.cmd_backtest(argparse.Namespace(**common, out=None))

    print("\n[3/4] optimize (짧은 walk-forward — 실데이터 기본값보다 훨씬 작다)")
    cli.cmd_optimize(
        argparse.Namespace(
            **common,
            space=str(space_path),
            method="random",
            trials=trials,
            min_train_years=2.0,
            embargo=TRADING_DAYS_PER_MONTH,
            train_window=None,
            objective="sharpe",
            ensemble=1,
            out=str(oos_path),
        )
    )

    print("\n[4/4] report (HTML 티어시트)")
    cli.cmd_report(
        argparse.Namespace(
            **common,
            out=str(report_path),
            title=f"{SYNTHETIC_BANNER} | opt-factor demo",
            pbo=None,
        )
    )
    _banner()
    print(f"완료 ({time.perf_counter() - started:.0f}초). 리포트: {report_path}")
    print("실데이터로 돌리려면 `opt-factor ingest` 로 스토어를 채우세요 (README 참고).")
    return report_path
