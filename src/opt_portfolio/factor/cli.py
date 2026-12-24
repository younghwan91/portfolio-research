"""
opt-factor CLI — 운영 진입점

    opt-factor demo                                # API 키 없이 합성 데이터로 전 과정 체험
    opt-factor factors [--category quality]        # 팩터 카탈로그
    opt-factor status --store data.duckdb          # 스토어 커버리지
    opt-factor ingest --store data.duckdb --provider sharadar --tables sf1,sep,tickers,sp500
    opt-factor ingest --store data.duckdb --provider csv --csv PATH --kind fundamentals
    opt-factor validate --store data.duckdb --config strategy.json   # IC 리포트
    opt-factor backtest --store data.duckdb --config strategy.json
    opt-factor optimize --store data.duckdb --config strategy.json --space space.json

`ingest` 밖의 명령은 스토어를 읽기 전용으로 연다 — 쓰기 권한이 없는 정본 스토어도
읽을 수 있고, 읽기만으로 옛 DB 의 스키마가 바뀌지 않는다.

strategy.json 예시:
    {
      "factors": ["PER_TTM", "GP_A", "MOM_12_1"],
      "universe": {"exclude_financials": true, "min_price_usd": 5.0},
      "backtest": {"n_stocks": 20, "rebalance": "ME", "weighting": "equal"},
      "timing_ma_days": 200,
      "subscribed": ["SF1", "SEP"]
    }

space.json 예시 (walk-forward PO 탐색 공간):
    {
      "n_stocks": ["int", 10, 50],
      "weighting": ["cat", ["equal", "hrp", "black_litterman"]],
      "view_confidence": ["float", 0.05, 2.0]
    }
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

import duckdb
import pandas as pd

from opt_portfolio.constants import TRADING_DAYS_PER_MONTH
from opt_portfolio.factor.backtest.costs import CostModel
from opt_portfolio.factor.config_schema import ConfigError, load_space_file, load_strategy_file
from opt_portfolio.factor.data.store import PITStore
from opt_portfolio.factor.dsl.context import MissingDataError
from opt_portfolio.factor.dsl.expr import Expr, F
from opt_portfolio.factor.dsl.registry import REGISTRY, context_fields
from opt_portfolio.factor.io_schema import (
    COL_DIFF,
    COL_WEIGHT,
    HOLDINGS_META_COLUMNS,
    read_current_weights,
    write_holdings_csv,
    write_oos_returns,
    write_text_atomic,
)
from opt_portfolio.factor.library._composites import altman_z_expr
from opt_portfolio.factor.optimize.walkforward import InsufficientHistoryError
from opt_portfolio.factor.pipeline import FactorPipeline, StrategyConfig
from opt_portfolio.factor.universe.membership import (
    LOOKAHEAD_MEMBERSHIPS,
    POINT_IN_TIME_MEMBERSHIPS,
    membership_index,
)

if TYPE_CHECKING:
    from opt_portfolio.factor.optimize.search import ParamSpace

logger = logging.getLogger(__name__)

#: TUI 처럼 같은 전략으로 명령을 되풀이하는 호출자가 패널을 다시 만들지 않게 들고 있는
#: 캐시 — 키는 `_pipeline_key`, 값은 `(파이프라인, 전략 설정)`. 한 벌만 둔다.
PipelineCache = dict[tuple[object, ...], tuple[FactorPipeline, StrategyConfig]]

#: Sharadar `--tables` 이름 → 적재 대상 스토어 테이블. 이름 사전 검증과 적재 뒤 키
#: 유일성 검사(ST-14)에 쓴다.
_SHARADAR_TABLES: dict[str, str] = {
    "sf1": "fundamentals",
    "sep": "prices",
    "daily": "prices",
    "sf3": "institutions",
    "sf2": "insiders",
    "actions": "actions",
    "sp500": "sp500",
    "tickers": "tickers",
}

#: `--tables` 를 주지 않았을 때의 적재 순서.
_DEFAULT_SHARADAR_TABLES: tuple[str, ...] = ("sf1", "sep", "daily", "tickers")

#: CSV `--kind` → 적재 대상 스토어 테이블.
_CSV_KIND_TABLES: dict[str, str] = {
    "fundamentals": "fundamentals",
    "prices": "prices",
    "institutions": "institutions",
    "insiders": "insiders",
    "tickers": "tickers",
    "actions": "actions",
    "sp500": "sp500",
    "daily": "prices",
}


# ------------------------------------------------------------------ 설정 로딩


def _warn_disabled_guards(config: StrategyConfig, path: str | Path) -> None:
    """방어 장치를 끈 설정을 경고한다 (CLAUDE.md §1-b, 리뷰 CLI-16).

    슬리피지·최소 거래대금·최소 주가를 0 으로 끄거나 수수료를 정가 아래로 두면
    결과가 낙관 쪽으로 기울고, 그 어긋남은 스스로 드러나지 않는다. 막지는 않는다 —
    재현 실험에는 필요하다 — 다만 이유를 남기라고 알린다.

    Args:
        config: 읽은 전략 설정.
        path: 경고 메시지에 넣을 설정 파일 경로.
    """
    cost = config.backtest.cost
    universe = config.universe
    list_price = CostModel().commission_bps
    off: list[str] = []
    if not cost.slippage_bps:
        off.append("backtest.cost.slippage_bps=0")
    if cost.commission_bps < list_price:
        off.append(f"backtest.cost.commission_bps={cost.commission_bps:g} (정가 {list_price:g})")
    if not universe.min_adv_usd:
        off.append("universe.min_adv_usd=0")
    if not universe.min_price_usd:
        off.append("universe.min_price_usd=0")
    if universe.index_membership in LOOKAHEAD_MEMBERSHIPS:
        off.append(f"universe.index_membership={universe.index_membership} (미래 정보, #145)")
    if off:
        logger.warning(
            "%s: 방어 장치를 끈 설정 — %s. 이유를 설정의 `_note` 나 커밋에 남겨라 "
            "(CLAUDE.md §1-b).",
            path,
            ", ".join(off),
        )


def _warn_fixed_ticker_file(path: str, index_membership: str | None) -> None:
    """고정 티커 목록으로 후보를 좁힐 때 경고한다 (#145).

    고정 목록은 시점 기준이 아니다. "한 번이라도 S&P 500 에 든 종목" 목록은 나중에 편입될
    만큼 컸다는 미래 정보를 처음부터 후보 자격에 넣었다(E안 Sharpe 0.881 → 0.327). 지수
    편입이 켜져 있으면 그 마스크가 다시 걸리므로 목록은 패널을 줄이는 역할만 한다 — 다만
    목록 밖의 실제 구성종목은 빠진다. 지수 편입이 꺼져 있으면 목록이 곧 유니버스다.

    Args:
        path: 티커 목록 파일 경로.
        index_membership: 설정의 `universe.index_membership`.
    """
    if index_membership in POINT_IN_TIME_MEMBERSHIPS:
        print(
            f"⚠️  고정 티커 목록 {path} — 시점 기준 지수 편입({index_membership})이 다시 걸리지만 "
            "목록 밖의 구성종목은 빠진다. 파일 없이 돌리면 스토어에서 후보를 유도한다."
        )
    else:
        print(
            f"⚠️  고정 티커 목록 {path} 가 곧 후보 유니버스다 — 시점 기준이 아니다. 목록을 "
            "미래 정보(나중의 지수 편입·생존·시총)로 만들었다면 결과가 낙관 쪽으로 기운다 "
            "(#145). 옛 결과 재현 외에는 --tickers-file 없이 돌려라."
        )


def load_strategy(path: str | Path) -> StrategyConfig:
    """strategy.json 을 읽어 `StrategyConfig` 를 만든다.

    검사는 `config_schema.load_strategy_file` 이 한다 — 모르는 키·틀린 타입·
    `__post_init__` 검증 실패를 파일 경로와 키 경로를 담은 메시지로 알린다.
    CLI 경계라서 그 오류를 `SystemExit` 로 바꿔 트레이스백 없이 끝낸다.
    방어 장치를 끈 설정은 경고한다 (`_warn_disabled_guards`).

    Args:
        path: strategy.json 경로 (형식은 모듈 docstring 의 예시).

    Returns:
        조립된 전략 설정.

    Raises:
        SystemExit: 파일을 읽을 수 없거나 설정이 스키마에 맞지 않을 때.
    """
    try:
        config = load_strategy_file(path)
    except ConfigError as exc:
        raise SystemExit(str(exc)) from exc
    except OSError as exc:
        raise SystemExit(f"설정 파일을 읽을 수 없습니다: {path} ({exc.strerror})") from exc
    _check_factor_names(config, path)
    _warn_disabled_guards(config, path)
    return config


def _check_factor_names(config: StrategyConfig, path: str | Path) -> None:
    """팩터 이름을 스토어를 읽기 전에 확인한다 — 오타가 다른 오류 뒤에 가려지지 않게.

    Args:
        config: 읽은 전략 설정.
        path: 메시지에 넣을 설정 파일 경로.

    Raises:
        SystemExit: 팩터가 하나도 없거나 등록되지 않은 이름이 있을 때.
    """
    import opt_portfolio.factor.library  # noqa: F401  (레지스트리 등록)

    if not config.factors:
        raise SystemExit(f"{path}: factors 가 비었습니다 — 팩터를 하나 이상 적으세요")
    unknown = [name for name in config.factors if name not in REGISTRY]
    if unknown:
        raise SystemExit(
            f"{path}: 등록되지 않은 팩터 {unknown} — `opt-factor factors` 로 이름을 확인하세요"
        )


def load_space(path: str | Path) -> ParamSpace:
    """space.json 을 읽어 walk-forward PO 탐색 공간을 만든다.

    Args:
        path: space.json 경로 (형식은 모듈 docstring 의 예시).

    Returns:
        파라미터 이름 → 축 정의. JSON 배열은 tuple 로 바꾼다
        (예: `("int", 10, 50)`).

    Raises:
        SystemExit: 파일을 읽을 수 없거나 탐색 공간이 스키마에 맞지 않을 때
            (`config_schema.parse_space`).
    """
    try:
        return load_space_file(path)
    except ConfigError as exc:
        raise SystemExit(str(exc)) from exc
    except OSError as exc:
        raise SystemExit(f"탐색 공간 파일을 읽을 수 없습니다: {path} ({exc.strerror})") from exc


# ------------------------------------------------------------------ 서브커맨드


def cmd_factors(args: argparse.Namespace) -> int:
    """`factors` — 등록된 팩터 카탈로그를 표로 출력한다.

    Args:
        args: 파싱된 인자. `category` 가 있으면 그 카테고리만 보인다.

    Returns:
        종료 코드 0.
    """
    import opt_portfolio.factor.library  # noqa: F401  (레지스트리 등록)

    specs = REGISTRY.by_category(args.category) if args.category else REGISTRY.all()
    rows = [
        {
            "name": s.name,
            "category": s.category,
            "label": s.label,
            "requires": "+".join(sorted(s.requires)),
            "auto": "✓" if s.derived_from else "",
        }
        for s in specs
    ]
    frame = pd.DataFrame(rows)
    print(frame.to_string(index=False))
    print(f"\n총 {len(frame)}개 팩터")
    return 0


def _open_existing(path: str) -> PITStore:
    """읽기 커맨드용 — 스토어를 읽기 전용으로 연다. 없는 스토어는 안내 메시지.

    읽기 전용(`PITStore(read_only=True)`)이라 쓰기 권한이 없는 정본 스토어(airflow 소유)
    에서도 `status`·`backtest` 등이 돌고, 스키마 DDL 을 치지 않는다 (리뷰 ST-4·CLI-12).

    Args:
        path: DuckDB 스토어 경로. `":memory:"` 는 존재 검사 없이 빈 스토어를 연다
            (인메모리는 읽기 전용으로 열 수 없다).

    Returns:
        열린 `PITStore`.

    Raises:
        SystemExit: 스토어 파일이 없을 때.
    """
    if path == ":memory:":
        return PITStore(path)
    if not Path(path).exists():
        raise SystemExit(
            f"스토어가 없습니다: {path}\n먼저 `opt-factor ingest` 로 데이터를 적재하세요.\n"
            "키 없이 파이프라인을 먼저 보려면 `opt-factor demo` (합성 데이터) 를 실행하세요."
        )
    return PITStore(path, read_only=True)


def _print_data_warnings(warnings: list[str]) -> None:
    """스토어 데이터 경고(생존편향 등)를 결과 옆에 찍는다 (CLAUDE.md §1-b, 이슈 #98).

    stdout 에 찍는다 — 로그 수준 설정과 무관하게 결과를 읽는 사람이 본다.

    Args:
        warnings: `PITStore.data_warnings()` 의 경고 문장.
    """
    for w in warnings:
        print(f"⚠️  {w}")


def cmd_status(args: argparse.Namespace) -> int:
    """`status` — 스토어 테이블별 커버리지를 표로 출력한다.

    Args:
        args: 파싱된 인자. `store` 를 읽는다.

    Returns:
        종료 코드 0.
    """
    with _open_existing(args.store) as store:
        print(store.coverage().to_string(index=False))
        meta = store.store_meta()
        data_warnings = store.data_warnings()
    if meta:
        print("\n스토어 메타: " + ", ".join(f"{k}={v}" for k, v in meta.items()))
    _print_data_warnings(data_warnings)
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    """`ingest` — 프로바이더에 따라 CSV 또는 Sharadar API 적재로 넘긴다.

    Args:
        args: 파싱된 인자. `store`·`provider` 와 프로바이더별 옵션을 읽는다.

    Returns:
        하위 적재 함수의 종료 코드.

    Raises:
        SystemExit: `provider` 가 csv·sharadar·sec 가 아닐 때, sec 전용 옵션
            (`--fsds-dir`·`--download`)을 다른 프로바이더에 줬을 때.
    """
    if args.provider != "sec" and (args.fsds_dir or args.download):
        raise SystemExit(
            f"--fsds-dir·--download 는 sec 프로바이더 전용입니다 (지금: {args.provider})"
        )
    # 스토어를 쓰기 모드로 열면 파일이 생긴다. 오타 난 경로로 빈 스토어를 만들지 않게 먼저 본다
    for flag, given in (("--csv", args.csv), ("--tickers-file", args.tickers_file)):
        if given and not Path(given).exists():
            raise SystemExit(f"{flag} 파일이 없습니다: {given}")
    if args.tickers is not None and not args.tickers.strip(", "):
        raise SystemExit("--tickers 가 비었습니다 — 전 종목을 적재하려면 옵션을 빼세요")
    with PITStore(args.store) as store:
        if args.provider == "csv":
            return _ingest_csv(store, args)
        if args.provider == "sharadar":
            return _ingest_sharadar(store, args)
        if args.provider == "sec":
            return _ingest_sec(store, args)
        raise SystemExit(f"알 수 없는 프로바이더: {args.provider}")


class _TickerTally:
    """요청한 티커 중 행이 하나도 오지 않은 것을 센다 (CLAUDE.md §1).

    적재 행 수만 보면 오타나 벤더 커버리지 밖 종목이 "성공" 로그에 묻힌다.
    """

    def __init__(self, requested: Iterable[str] | None) -> None:
        """요청 목록으로 만든다. None 이면(전 종목) 아무것도 세지 않는다."""
        self.requested = None if requested is None else set(requested)
        self.seen: set[str] = set()

    def add(self, chunk: pd.DataFrame) -> pd.DataFrame:
        """청크에 나온 티커를 기록하고 청크를 그대로 돌려준다."""
        if self.requested is not None and "ticker" in chunk.columns:
            self.seen.update(chunk["ticker"].dropna().astype(str).str.upper().unique())
        return chunk

    def report(self, table: str, since: str | None = None) -> None:
        """행이 없는 티커가 있으면 수와 예시를 찍는다."""
        if self.requested is None:
            return
        missing = sorted(self.requested - self.seen)
        if missing:
            window = f" ({since} 이후)" if since else ""
            print(
                f"  ⚠️ {table}: 요청한 {len(self.requested)}종목 중 {len(missing)}종목은 받은 행이 "
                f"없습니다{window} — 예: {', '.join(missing[:5])}"
            )


def _assert_unique_keys(store: PITStore, tables: Iterable[str]) -> None:
    """적재한 테이블의 키 유일성을 확인한다 (리뷰 ST-14).

    Args:
        store: 적재를 마친 스토어.
        tables: 확인할 스토어 테이블 이름.

    Raises:
        SystemExit: 같은 키의 행이 둘 이상인 테이블이 있을 때.
    """
    try:
        store.assert_unique_keys(sorted(set(tables)))
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc


def _ingest_csv(store: PITStore, args: argparse.Namespace) -> int:
    """벌크 CSV 하나를 `--kind` 에 맞는 테이블로 청크 적재한다.

    유니버스가 지정되면 그 밖의 티커 행은 적재 전에 버리고, 버린 행 수를
    출력한다. 가격(`prices`)은 API 경로와 같이 벤더의 소급 수정주가 재조정을
    감지해 저장된 히스토리를 먼저 맞춘다 (리뷰 ST-19). 끝나면 키 유일성을 확인한다.

    Args:
        store: 쓰기 모드로 열린 스토어.
        args: 파싱된 인자. `csv`·`kind` 와 유니버스 옵션
            (`tickers`·`tickers_file`·`universe`)을 읽는다.

    Returns:
        종료 코드 0.

    Raises:
        SystemExit: `--csv` 나 `--kind` 가 빠졌을 때, 요청한 종목이 파일에 하나도 없을 때,
            API 전용 옵션 (`--since`·`--tables`·`--api`·`--chunk`)을 줬을 때 — 조용히 무시하면
            사용자는 그 조건으로 적재됐다고 믿는다 (리뷰 CLI-15).
    """
    from opt_portfolio.factor.data.sharadar import SharadarProvider

    api_only = [
        flag
        for flag, given in (
            ("--since", args.since is not None),
            ("--tables", args.tables is not None),
            ("--api", args.api is not None),
            ("--chunk", args.chunk is not None),
        )
        if given
    ]
    if api_only:
        raise SystemExit(
            f"csv 프로바이더는 {', '.join(api_only)} 를 쓰지 않습니다 — 빼고 다시 실행하세요"
        )
    if not args.csv or not args.kind:
        raise SystemExit("csv 프로바이더에는 --csv PATH 와 --kind 가 필요합니다")
    provider = SharadarProvider(api_key="unused")
    upsert = {
        "fundamentals": store.upsert_fundamentals,
        "prices": store.upsert_prices,
        "institutions": store.upsert_institutions,
        "insiders": store.upsert_insiders,
        "tickers": store.upsert_tickers,
        "actions": store.upsert_actions,
        "sp500": store.upsert_sp500,
        "daily": store.upsert_prices,
    }[args.kind]
    # 벌크 CSV 는 전체 유니버스(~18,000종목)다. 유니버스를 지정하면 적재
    # 단계에서 걸러 스토어와 적재 시간을 필요한 만큼만 쓴다.
    wanted = _resolve_universe(store, args)
    keep = set(wanted) if wanted else None
    tally = _TickerTally(keep)
    total = skipped = rescaled = 0
    for chunk in provider.load_csv(args.csv, args.kind):
        if keep is not None and "ticker" in chunk.columns:
            before = len(chunk)
            chunk = chunk[chunk["ticker"].astype(str).str.upper().isin(keep)]
            skipped += before - len(chunk)
            tally.add(chunk)
        if args.kind == "prices":
            # 벌크 SEP 를 다시 받으면 벤더가 분할·배당으로 과거 수정주가를 다시
            # 계산했을 수 있다 — 겹침 구간에서 확인하고 저장된 히스토리를 먼저 맞춘다.
            chunk, n_rescaled = store.reconcile_adjustments(chunk)
            rescaled += n_rescaled
        total += upsert(chunk)
    if skipped:
        print(f"  ↳ 유니버스 밖 {skipped}행 제외")
    print(f"{args.kind}: {total}행 적재")
    if args.kind != "sp500":
        if keep and not tally.seen:
            raise SystemExit(f"요청한 {len(keep)}종목이 {args.csv} 에 하나도 없습니다")
        tally.report(args.kind)
    if rescaled:
        print(f"  ↳ 수정주가 소급 재조정으로 기존 {rescaled}행을 함께 맞췄습니다")
    _assert_unique_keys(store, [_CSV_KIND_TABLES[args.kind]])
    return 0


def _read_ticker_file(path: Path) -> list[str]:
    """유니버스 파일 → 티커 목록.

    TICKERS 벌크 CSV(`ticker` 컬럼) 또는 줄/쉼표 구분 텍스트를 받는다.
    18,000종목을 명령줄 인자로 넘기는 것은 현실적이지 않으므로 이 경로가
    풀 유니버스 적재의 정규 입력이다. CSV 는 문자열 그대로 읽는다 — pandas 기본
    `na_values` 는 "NA"·"NAN"·"NULL" 같은 실재 티커를 결측으로 바꿔 조용히
    버린다 (리뷰 CLI-11).

    Args:
        path: 유니버스 파일. 확장자가 `.csv` 면 CSV 로, 아니면 텍스트로 읽는다.

    Returns:
        대문자로 바꾸고 중복을 없앤 뒤 정렬한 티커 목록 (비어 있지 않다).

    Raises:
        SystemExit: 파일이 없을 때, CSV 에 `ticker` 컬럼이 없을 때,
            읽은 티커가 하나도 없을 때.
    """
    if not path.exists():
        raise SystemExit(f"유니버스 파일이 없습니다: {path}")
    if path.suffix.lower() == ".csv":
        frame = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")
        if "ticker" not in frame.columns:
            raise SystemExit(f"{path} 에 'ticker' 컬럼이 없습니다: {list(frame.columns)[:8]}")
        names = frame["ticker"]
    else:
        names = pd.Series(re.split(r"[,\s]+", path.read_text(encoding="utf-8")))
    out = sorted({t.strip().upper() for t in names if t and t.strip()})
    if not out:
        raise SystemExit(f"유니버스 파일이 비었습니다: {path}")
    return out


def _resolve_universe(store: PITStore, args: argparse.Namespace) -> list[str] | None:
    """명시 유니버스를 우선 쓰고, 없으면 None (= 자동 탐색으로 폴백).

    우선순위는 `--tickers` → `--tickers-file` → `--universe store` 다.

    Args:
        store: 스토어. `--universe store` 일 때 `tickers` 테이블(`listed_tickers()`)을
            읽는다 — 가격·재무가 적재된 종목(`known_tickers()`)이 아니다. 첫 적재
            절차는 TICKERS 만 먼저 넣으므로 그 시점에는 가격·재무가 비어 있다 (리뷰 ST-3).
        args: 파싱된 인자. `tickers`·`tickers_file`·`universe` 를 읽는다.

    Returns:
        대문자 티커 목록. 어느 옵션도 없으면(`--universe auto`) None.

    Raises:
        SystemExit: `--universe store` 인데 스토어에 티커가 없을 때.
    """
    if args.tickers:
        return [t.strip().upper() for t in args.tickers.split(",") if t.strip()]
    if args.tickers_file:
        tickers = _read_ticker_file(Path(args.tickers_file))
        print(f"유니버스 파일: {len(tickers)}종목 ({args.tickers_file})")
        return tickers
    if args.universe == "store":
        listed = store.listed_tickers()
        if not listed:
            raise SystemExit(
                "스토어에 티커가 없습니다. 먼저 TICKERS 를 적재하세요:\n"
                "  opt-factor ingest --store ... --provider csv --kind tickers --csv tickers.csv"
            )
        print(f"스토어 유니버스: {len(listed)}종목")
        return listed
    return None


def _parse_tables(
    raw: str | None,
    supported: Iterable[str] = _SHARADAR_TABLES,
    default: Iterable[str] = _DEFAULT_SHARADAR_TABLES,
) -> list[str]:
    """`--tables` 를 정규화하고 적재 전에 모두 검증한다 (리뷰 CLI-10).

    공백을 떼고 소문자로 바꾸고 중복을 뺀다. 모르는 이름이 하나라도 있으면 아무것도
    적재하기 전에 멈춘다 — 옛 구현은 `"sf1, sep"` 에서 sf1 을 적재한 뒤 `" sep"` 에서
    죽어 부분 적재를 남겼다.

    Args:
        raw: 쉼표 구분 테이블 목록. None 이면 `default`.
        supported: 프로바이더가 아는 테이블 이름.
        default: 옵션을 주지 않았을 때 적재할 테이블과 순서.

    Returns:
        적재할 테이블 이름 목록 (입력 순서).

    Raises:
        SystemExit: 모르는 테이블 이름이 있거나 목록이 비었을 때.
    """
    if raw is None:
        return list(default)
    tables = list(dict.fromkeys(t.strip().lower() for t in raw.split(",") if t.strip()))
    unknown = [t for t in tables if t not in supported]
    if unknown:
        raise SystemExit(
            f"알 수 없는 테이블: {unknown} (지원: {', '.join(supported)}) — "
            "아무것도 적재하지 않았습니다"
        )
    if not tables:
        raise SystemExit("--tables 가 비었습니다")
    return tables


def _ingest_sharadar(store: PITStore, args: argparse.Namespace) -> int:
    """Sharadar API 에서 테이블을 차례로 받아 스토어에 적재한다.

    기본 테이블은 sf1 → sep → daily → tickers 순서다. 직판(`--api direct`)에서
    유니버스가 지정되지 않으면 접근 가능 유니버스를 먼저 확정해 티커 청크로
    받는다. sep 적재 때는 벤더의 소급 수정주가 재조정을 감지해 저장된
    히스토리를 먼저 맞춘다. 테이블 이름과 API 키는 네트워크 호출 전에 검사하고
    (리뷰 CLI-9·CLI-10), 끝나면 적재한 테이블의 키 유일성을 확인한다.

    Args:
        store: 쓰기 모드로 열린 스토어.
        args: 파싱된 인자. `api`·`chunk`·`tables`·`since` 와 유니버스 옵션을 읽는다.

    Returns:
        종료 코드 0.

    Raises:
        SystemExit: CSV 전용 옵션을 줬을 때, API 키가 없을 때, 알 수 없는 테이블
            이름이 있을 때.
    """
    from opt_portfolio.factor.data.sharadar import SharadarProvider

    if args.csv or args.kind:
        raise SystemExit(
            "sharadar 프로바이더는 --csv·--kind 를 쓰지 않습니다 — 빼고 다시 실행하세요"
        )
    tables = _parse_tables(args.tables)
    api = args.api or "direct"
    provider = SharadarProvider(api=api, chunk_size=args.chunk)
    if not provider.api_key:
        raise SystemExit(
            "API 키가 없습니다. SHARADAR_API_KEY 환경변수를 설정하세요 "
            "(없으면 NASDAQ_DATA_LINK_API_KEY 를 읽습니다)."
        )
    tickers = _resolve_universe(store, args)
    if tickers is None and api == "direct":
        # 직판은 무필터 대량조회 시 '최신 N행'만 돌려주므로 유니버스를 먼저
        # 확정하고 티커 청크로 받는다 — 조용한 절단을 구조적으로 차단.
        tickers = provider.accessible_tickers()
        print(f"접근 가능 유니버스: {len(tickers)}종목")
        print(
            "⚠️  이 유니버스는 최근 분기 재무가 있는 종목만이다 — "
            "상장폐지 종목은 원리적으로 빠진다.\n"
            "    유료 플랜의 폐지 종목까지 적재하려면 TICKERS 벌크 CSV 로 "
            "유니버스를 먼저 확정하고\n"
            "    `--tickers` 로 명시하라 (`ingest --provider csv --kind tickers`)."
        )
    # daily 가 빠지면 prices.mcap 이 통째로 비고, 시총 유니버스 필터·EV 팩터·
    # Black-Litterman 시장가중이 조용히 죽는다 (mcap/ev 의 출처가 DAILY 다).
    # tickers 는 마지막 — 적재된 종목 기준으로 메타를 청크 조회한다.
    for table in tables:
        total = 0
        rescaled = 0
        tally = _TickerTally(tickers)
        if table == "sf1":
            for chunk in provider.fundamentals(since=args.since, tickers=tickers):
                total += store.upsert_fundamentals(tally.add(chunk))
        elif table == "sep":
            for chunk in provider.prices(since=args.since, tickers=tickers):
                # 벤더가 분할·배당으로 과거 수정주가를 다시 계산했는지 겹침
                # 구간에서 확인하고, 그랬다면 저장된 히스토리를 먼저 맞춘다.
                # 이걸 건너뛰면 경계에 분할 배수만큼 가짜 수익률이 남는다.
                chunk, n_rescaled = store.reconcile_adjustments(tally.add(chunk))
                rescaled += n_rescaled
                total += store.upsert_prices(chunk)
        elif table == "daily":
            for chunk in provider.daily_metrics(since=args.since, tickers=tickers):
                total += store.upsert_prices(tally.add(chunk))
        elif table == "sf3":
            for chunk in provider.institutions(since=args.since, tickers=tickers):
                total += store.upsert_institutions(tally.add(chunk))
        elif table == "sf2":
            for chunk in provider.insiders(since=args.since, tickers=tickers):
                total += store.upsert_insiders(tally.add(chunk))
        elif table == "actions":
            for chunk in provider.actions(since=args.since):
                total += store.upsert_actions(chunk)
        elif table == "sp500":
            for chunk in provider.sp500(since=args.since):
                total += store.upsert_sp500(chunk)
        else:  # tickers — `_parse_tables` 가 나머지 이름을 이미 걸렀다
            # 메타는 티커 목록을 명시해 청크로 받는다 — 무필터 조회는
            # limit(10,000)에서 잘려 정작 필요한 종목이 빠질 수 있다.
            wanted = tickers or store.known_tickers()
            if wanted:
                for i in range(0, len(wanted), 200):
                    meta = tally.add(provider.tickers(tickers=wanted[i : i + 200]))
                    total += store.upsert_tickers(meta)
            else:
                total += store.upsert_tickers(provider.tickers())
        print(f"{table}: {total}행 적재")
        if table not in ("actions", "sp500"):  # 이 둘은 티커로 거르지 않고 받는다
            tally.report(table, args.since)
        if rescaled:
            print(f"  ↳ 수정주가 소급 재조정으로 기존 {rescaled}행을 함께 맞췄습니다")
    _assert_unique_keys(store, [_SHARADAR_TABLES[t] for t in tables])
    return 0


#: `--provider sec` 의 기본 적재 순서 — 가격의 시총이 재무의 발행주식수를 쓰지만, 둘 다
#: 어댑터 안의 같은 프레임에서 나오므로 순서는 표시용이다.
_SEC_TABLES: dict[str, str] = {"sf1": "fundamentals", "tickers": "tickers", "sep": "prices"}


def _ingest_sec(store: PITStore, args: argparse.Namespace) -> int:
    """키 없는 무료 경로 — SEC FSDS 재무 + Yahoo 가격 (이슈 #98 P2, `04-data-contract.md` §6).

    적재가 끝나면 스토어 메타에 출처·생존편향·히스토리 시작을 남긴다. 이 스토어로 만든
    리포트·`optimize` 결과는 생존편향 경고를 단다. Sharadar 가 적재된 스토어에는 섞지 않는다
    — 출처가 다른 행이 한 패널에 섞이면 어느 숫자가 어디서 왔는지 아무도 모른다.

    Args:
        store: 쓰기 모드로 열린 스토어.
        args: 파싱된 인자. `fsds_dir`·`download`·`tables`·`since`·`tickers`·`tickers_file`·
            `benchmark` 를 읽는다.

    Returns:
        종료 코드 0.

    Raises:
        SystemExit: `--fsds-dir` 가 없을 때, 모르는 테이블 이름, 다른 출처가 적재된 스토어,
            Sharadar 전용 옵션(`--api`·`--chunk`·`--csv`·`--kind`)을 줬을 때.
    """
    from opt_portfolio.factor.data.sec import SecProvider, download_fsds, fsds_quarters
    from opt_portfolio.factor.data.store import META_SURVIVORSHIP_BIASED

    foreign = [
        flag
        for flag, given in (
            ("--api", args.api is not None),
            ("--chunk", args.chunk is not None),
            ("--csv", args.csv is not None),
            ("--kind", args.kind is not None),
        )
        if given
    ]
    if foreign:
        raise SystemExit(
            f"sec 프로바이더는 {', '.join(foreign)} 를 쓰지 않습니다 — 빼고 다시 실행하세요"
        )
    if not args.fsds_dir:
        raise SystemExit("sec 프로바이더에는 --fsds-dir DIR 이 필요합니다 (FSDS 분기 zip 위치)")
    tables = _parse_tables(args.tables, _SEC_TABLES, _SEC_TABLES)
    meta = store.store_meta()
    has_rows = any(
        int(r.rows) for r in store.coverage().itertuples() if r.table in ("fundamentals", "prices")
    )
    if has_rows and meta.get("data_source") != "sec":
        raise SystemExit(
            f"{args.store} 에는 이미 다른 출처의 데이터가 있습니다 — sec 는 새 스토어에 적재하세요"
        )

    fsds_dir = Path(args.fsds_dir)
    if args.download:
        today = pd.Timestamp.now().strftime("%Y-%m-%d")
        got = download_fsds(fsds_dir, fsds_quarters("2009-04-01", today))
        print(f"FSDS: {len(got)}개 분기 zip ({fsds_dir})")
    provider = SecProvider(fsds_dir)
    tickers = _resolve_universe(store, args)
    # 출처·생존편향은 **첫 행보다 먼저** 남긴다. 적재가 중간에 죽으면 표시 없는 편향 스토어가
    # 남고, 다시 돌리면 위의 "다른 출처" 검사에 걸려 이어서 적재할 수도 없었다.
    # FSDS 가 없으면 여기서 멈춘다 — 빈 스토어에 표시만 남기지 않는다.
    provider.tickers(tickers=tickers)
    store.set_store_meta("data_source", "sec")
    store.set_store_meta(META_SURVIVORSHIP_BIASED, "true")
    store.set_store_meta("fundamentals_start", provider.fundamentals_start)
    for table in tables:
        total = rescaled = 0
        tally = _TickerTally(tickers)
        if table == "sf1":
            for chunk in provider.fundamentals(since=args.since, tickers=tickers):
                total += store.upsert_fundamentals(tally.add(chunk))
        elif table == "tickers":
            total += store.upsert_tickers(tally.add(provider.tickers(tickers=tickers)))
        else:
            names = tickers or sorted(provider.tickers()["ticker"])
            if args.benchmark and args.benchmark.upper() not in names:
                names = [*names, args.benchmark.upper()]
            for chunk in provider.prices(since=args.since, tickers=names):
                chunk, n_rescaled = store.reconcile_adjustments(chunk)
                rescaled += n_rescaled
                total += store.upsert_prices(chunk)
        print(f"{_SEC_TABLES[table]}: {total}행 적재")
        if table != "sep":  # 가격은 어댑터가 빠진 종목을 이미 경고한다
            tally.report(_SEC_TABLES[table], args.since)
        if rescaled:
            print(f"  ↳ 수정주가 소급 재조정으로 기존 {rescaled}행을 함께 맞췄습니다")
    _print_data_warnings(store.data_warnings())
    _assert_unique_keys(store, [_SEC_TABLES[t] for t in tables])
    return 0


def _mtime(path: str | None) -> int | None:
    """파일 수정 시각(ns) — 캐시 키용. 경로가 없거나 인메모리면 None.

    Args:
        path: 파일 경로.

    Returns:
        `st_mtime_ns` 또는 None.
    """
    if path is None or path == ":memory:":
        return None
    try:
        return Path(path).stat().st_mtime_ns
    except OSError:
        return None


def _pipeline_key(args: argparse.Namespace) -> tuple[object, ...]:
    """`_pipeline` 캐시 키 — 같은 입력 파일·같은 구간이면 같은 패널이다.

    Args:
        args: 파싱된 인자. `store`·`config`·`tickers_file`·`start`·`end` 를 읽는다.

    Returns:
        경로와 수정 시각, 구간을 담은 튜플. 파일이 바뀌면 키가 달라진다.
    """
    return (
        args.store,
        _mtime(args.store),
        args.config,
        _mtime(args.config),
        args.tickers_file,
        _mtime(args.tickers_file),
        args.start,
        args.end,
    )


def strategy_fields(config: StrategyConfig) -> frozenset[str] | None:
    """전략 하나를 돌리는 데 필요한 필드 이름 — `build_context(quarterly_fields=...)` 용.

    파이프라인이 같은 컨텍스트로 평가하는 표현식은 둘이다: 구독 안의 팩터
    (`resolved_factors()` — 선택·레짐 전략도 이 목록 안에서 고른다)와
    `universe.filters.build_universe` 의 재무 필터(적자 → `netinc`, 부실 → Altman Z).
    타이밍·익스포저·ADV·섹터 상한은 일별·메타만 읽는다. `build_universe` 에 분기 필드를
    읽는 필터를 더하면 여기에도 더해야 한다 — 빠지면 그 필터가 `MissingDataError` 로
    멈추고(Altman Z 는 경고 후 생략), `tests/factor/test_context_fields.py` 가 모든 재무
    필터를 켠 유니버스로 이를 검사한다.

    Args:
        config: 전략 설정.

    Returns:
        필드 이름 집합(분기·일별·메타가 섞여 있다 — 스토어는 분기 필드만 고른다).
        무엇을 읽는지 알 수 없는 팩터가 있으면 None (전 필드).
    """
    universe = config.universe
    extra: list[Expr] = []
    if universe.exclude_deficit_quarter or universe.exclude_deficit_ttm:
        extra.append(F.netinc)
    if universe.exclude_distressed:
        extra.append(altman_z_expr())
    return context_fields(config.resolved_factors(), extra)


def _pipeline(
    args: argparse.Namespace, cache: PipelineCache | None = None
) -> tuple[FactorPipeline, StrategyConfig]:
    """전략 설정을 읽고 스토어에서 컨텍스트를 만들어 파이프라인을 꾸린다.

    `--tickers-file` 이 있으면 후보 유니버스로 패널을 좁히고, 벤치마크는
    유니버스 밖이라도 덧붙인다. 가격 필드는 팩터·엔진이 실제로 쓰는 넷만, 분기 필드는
    팩터·유니버스 필터가 읽는 것만(`strategy_fields`) 싣는다. 스토어는 읽기 전용으로 연다.

    Args:
        args: 파싱된 인자. `config`·`store`·`start`·`end`·`tickers_file` 을 읽는다.
        cache: 주면 같은 키(`_pipeline_key`)의 파이프라인을 다시 쓴다. 새로 만들 때는
            캐시를 비우고 한 벌만 둔다 — 전략을 바꾸면 옛 패널을 놓는다 (CLAUDE.md §6).

    Returns:
        `(파이프라인, 전략 설정)`.
    """
    import opt_portfolio.factor.library  # noqa: F401

    key: tuple[object, ...] | None = None
    if cache is not None:
        key = _pipeline_key(args)
        hit = cache.get(key)
        if hit is not None:
            return hit

    config = load_strategy(args.config)
    universe = config.universe
    # 후보 유니버스를 미리 좁히지 않으면 패널이 (전 종목 × 전 거래일) 로
    # 만들어진다. 전체 미장이면 22,000종목 × 7,000일 = 1.5억 셀 × 팩터 수라
    # 15GB 머신에서는 OOM 으로 죽는다 (2026-08-12 실측). 유니버스 필터는
    # 어차피 밴드 밖 종목을 버리므로, 로딩 단계에서 거르는 게 맞다.
    #
    # 기본은 스토어에서 유도한 손실 없는 상위집합이다(#145) — 고정 목록 파일은 만든 기준이
    # 남지 않아 미래 정보가 섞였는지 알 수 없다(역대 S&P500 목록은 실제로 섞였다).
    if args.tickers_file:
        tickers = _read_ticker_file(Path(args.tickers_file))
        print(f"후보 유니버스: {len(tickers)}종목 ({args.tickers_file})")
        _warn_fixed_ticker_file(args.tickers_file, universe.index_membership)
    else:
        with _open_existing(args.store) as store:
            tickers = store.candidate_tickers(
                index=membership_index(universe.index_membership)
                if universe.index_membership
                else None,
                min_mcap_usd=universe.min_mcap_usd,
                max_mcap_usd=universe.max_mcap_usd,
                min_price_usd=universe.min_price_usd,
                start=args.start,
                end=args.end,
            )
        print(
            f"후보 유니버스: {len(tickers)}종목 (스토어에서 유도 — 조건을 하루라도 만족한 보통주, "
            f"지수 편입={universe.index_membership})"
        )
    # 벤치마크는 유니버스 밖이라도 반드시 싣는다 — 마켓타이밍·베타 팩터가
    # 이걸 쓴다. 유니버스 파일에 SPY 를 넣어야 한다는 것을 사용자가
    # 기억하게 만드는 설계는 틀렸다.
    if config.benchmark and config.benchmark not in tickers:
        tickers = [*tickers, config.benchmark]
    quarterly_fields = strategy_fields(config)
    with _open_existing(args.store) as store:
        ctx = store.build_context(
            start=args.start,
            end=args.end,
            tickers=tickers,
            benchmark=config.benchmark,
            # 팩터·엔진이 실제로 쓰는 넷만 싣는다. open/high/low/dividends/ev 는
            # 어디서도 참조되지 않는데 패널 하나가 수백 MB 라 GB 단위가 낭비된다
            # (EV 팩터도 벤더 ev 대신 mcap+debt-cashneq 로 직접 계산한다).
            price_fields=("close", "closeunadj", "volume", "mcap"),
            # 분기 필드도 팩터·유니버스 필터가 읽는 것만 (감사 B-9). None 이면 전부.
            quarterly_fields=quarterly_fields,
            index_memberships=(
                (membership_index(universe.index_membership),) if universe.index_membership else ()
            ),
        )
    built = (FactorPipeline(ctx), config)
    if cache is not None and key is not None:
        cache.clear()
        cache[key] = built
    return built


def cmd_validate(args: argparse.Namespace) -> int:
    """`validate` — 팩터별 Rank IC·5분위 분석 표를 출력한다.

    신호일마다 21거래일 선행수익률과 비교하고 t 값 내림차순으로 정렬한다.
    선행수익률은 신호일 행만 계산한다 (`forward_returns_at` — D×N 프레임 세 장을
    만들지 않는다, 리뷰 CLI-7).

    Args:
        args: 파싱된 인자. `_pipeline` 의 인자와 `out`(JSON 저장 경로)을 읽는다.

    Returns:
        종료 코드 0.

    Raises:
        SystemExit: 검증할 팩터가 없을 때.
    """
    from opt_portfolio.factor.research.ic import forward_returns_at, rank_ic, summarize_ic
    from opt_portfolio.factor.research.quantiles import analyze_quantiles

    pipeline, config = _pipeline(args)
    dates = pipeline.signal_dates(config.signal_freq)
    fwd = forward_returns_at(pipeline.close, dates, TRADING_DAYS_PER_MONTH)

    rows = []
    for spec in config.resolved_factors():
        panel = pipeline.factor_panel(spec, dates, config)
        ic = summarize_ic(rank_ic(panel, fwd), horizon=1)  # 월간 샘플 — 겹침 없음
        quant = analyze_quantiles(panel, fwd, n_quantiles=5)
        rows.append(
            {
                "factor": spec.name,
                "ic_mean": round(ic.mean, 4),
                "ic_ir": round(ic.ir, 3),
                "t": round(ic.t_stat, 2),
                "spread": round(quant.spread, 4),
                "mono": round(quant.monotonicity, 2),
                "turnover": round(quant.top_turnover, 3),
            }
        )
    # 패널을 다 만들었다 — 분기→일별 승격 프레임(풀 폭이면 장당 GB)은 더 안 읽는다 (CLI-17)
    pipeline.ctx.clear_promote_cache()
    if not rows:
        raise SystemExit("검증할 팩터가 없습니다 — 설정의 factors 가 비었거나 전부 구독 밖입니다")
    report = pd.DataFrame(rows).sort_values("t", ascending=False)
    print(report.to_string(index=False))
    if args.out:
        write_text_atomic(Path(args.out), report.to_json(orient="records", indent=2))
        print(f"\n저장: {args.out}")
    return 0


def cmd_backtest(args: argparse.Namespace, *, cache: PipelineCache | None = None) -> int:
    """`backtest` — 단일 백테스트 통계를 출력한다 (참고용, 공식 성과 아님).

    Args:
        args: 파싱된 인자. `_pipeline` 의 인자와 `out`(통계 JSON 경로)을 읽는다.
        cache: `_pipeline` 캐시 (TUI 세션). None 이면 매번 새로 만든다.

    Returns:
        종료 코드 0.
    """
    pipeline, config = _pipeline(args, cache)
    result = pipeline.run(config, start=args.start, end=args.end)
    stats = pd.Series(result.stats())
    print(stats.to_string())
    if getattr(args, "out", None):
        write_text_atomic(Path(args.out), stats.to_json(indent=2))
        print(f"\n저장: {args.out}")
    print(
        "\n⚠️  단일 백테스트는 공식 성과가 아닙니다. "
        "전략 승인은 `opt-factor optimize` (walk-forward + DSR) 로 하세요."
    )
    return 0


def _read_pbo_file(path: str, config_path: str) -> float:
    """`opt-factor pbo --out` 이 쓴 JSON 에서 PBO 값을 읽는다 (리뷰 RP-7).

    Args:
        path: PBO JSON 경로.
        config_path: 지금 리포트의 전략 설정 경로 — PBO 를 다른 설정으로 쟀으면 경고한다.

    Returns:
        PBO (0..1).

    Raises:
        SystemExit: 파일이 없거나 JSON 객체가 아니거나 숫자 `pbo` 키가 없을 때.
    """
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"PBO 결과를 읽을 수 없습니다: {path} ({exc})") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("pbo"), (int, float)):
        raise SystemExit(f"{path} 는 `opt-factor pbo --out` 결과가 아닙니다 (숫자 'pbo' 키 필요)")
    measured = raw.get("config")
    if isinstance(measured, str) and Path(measured).name != Path(config_path).name:
        print(f"⚠️  PBO 는 다른 설정({measured})으로 쟀습니다 — 리포트 설정은 {config_path}")
    return float(raw["pbo"])


def cmd_report(args: argparse.Namespace) -> int:
    """백테스트 + IC 검증을 실행해 자기완결 HTML 티어시트를 만든다.

    IC 표는 t 값(숫자) 내림차순이다 — 문자열로 정렬하면 사전식이 된다 (RP-12).
    파일은 임시 파일에 쓴 뒤 교체한다 (RP-11).

    Args:
        args: 파싱된 인자. `_pipeline` 의 인자와 `title`·`out`·`pbo` 를 읽는다.

    Returns:
        종료 코드 0.
    """
    from opt_portfolio.factor.report import render_tearsheet
    from opt_portfolio.factor.research.ic import forward_returns_at, rank_ic, summarize_ic

    pipeline, config = _pipeline(args)
    pbo = _read_pbo_file(args.pbo, args.config) if args.pbo else None
    result = pipeline.run(config, start=args.start, end=args.end)

    dates = pipeline.signal_dates(config.signal_freq)
    fwd = forward_returns_at(pipeline.close, dates, TRADING_DAYS_PER_MONTH)
    specs = config.resolved_factors()
    ic_rows = []
    for spec in specs:
        ic = summarize_ic(rank_ic(pipeline.factor_panel(spec, dates, config), fwd), horizon=1)
        ic_rows.append(
            {"팩터": spec.label or spec.name, "IC": ic.mean, "IC-IR": ic.ir, "t": ic.t_stat}
        )
    pipeline.ctx.clear_promote_cache()
    ic_table: pd.DataFrame | None = None
    if ic_rows:
        # 숫자인 채로 정렬한 뒤 서식을 입힌다 — 문자열 "10.5" < "2.1" 사전식 정렬 방지
        ic_table = pd.DataFrame(ic_rows).sort_values("t", ascending=False, na_position="last")
        for col, fmt in (("IC", "{:.3f}"), ("IC-IR", "{:.2f}"), ("t", "{:.2f}")):
            ic_table[col] = ic_table[col].map(fmt.format)

    with _open_existing(args.store) as store:
        coverage = store.coverage()
        data_warnings = store.data_warnings()
    _print_data_warnings(data_warnings)

    universe_mask = pipeline.eligible(config)
    universe_avg = float(universe_mask.sum(axis=1).mean())

    html = render_tearsheet(
        result,
        title=args.title,
        config_summary={
            "종목": str(config.backtest.n_stocks),
            "리밸런싱": config.backtest.rebalance,
            "비중": config.backtest.weighting,
            "비용": f"{config.backtest.cost.linear_rate * 1e4:.0f}bp",
            # 구독 밖 팩터는 빠진다 — 실제로 쓴 팩터 수 (CLI-14)
            "팩터": str(len(specs)),
        },
        ic_table=ic_table,
        coverage=coverage,
        universe_avg=universe_avg,
        n_target=config.backtest.n_stocks,
        n_candidates=int(pipeline.close.shape[1]),
        pbo=pbo,
        data_warnings=data_warnings,
    )
    out = Path(args.out)
    write_text_atomic(out, html)
    print(f"티어시트 저장: {out}  ({out.stat().st_size / 1024:.0f} KB)")
    return 0


def _band_incumbents(
    pipeline: FactorPipeline,
    config: StrategyConfig,
    args: argparse.Namespace,
    signal_date: pd.Timestamp,
    current: pd.Series | None,
) -> list[str] | None:
    """매매 유예구간 판정에 쓸 직전 보유 종목 (A 1-7(a)).

    밴드가 없으면(`hold_multiple <= 1`) None. `--current` 가 있으면 실제 보유를,
    없으면 엔진을 신호일까지 재생해 직전 리밸런싱의 보유를 쓴다 — 엔진의 경로
    의존 상태를 그대로 따른다.

    Args:
        pipeline: 파이프라인.
        config: 전략 설정.
        args: 파싱된 인자. `start` 를 읽는다 (재생 구간 시작).
        signal_date: 보유목록 기준 신호일.
        current: `--current` 의 (ticker → 비중). None 이면 엔진 재생.

    Returns:
        직전 보유 티커 목록, 또는 밴드가 없으면 None.
    """
    bt = config.backtest
    if bt.hold_multiple <= 1.0:
        return None
    if current is not None:
        names = sorted(str(t) for t in current.index[current > 0])
        print(f"매매 유예구간 ×{bt.hold_multiple:g}: 현재 보유 {len(names)}종목 기준\n")
        return names
    replay = pipeline.run(config, start=args.start, end=signal_date)
    if replay.holdings.empty:
        print(f"매매 유예구간 ×{bt.hold_multiple:g}: 재생한 백테스트에 직전 보유가 없다\n")
        return []
    last = replay.holdings.iloc[-1]
    names = sorted(str(t) for t in last.index[last != 0])
    print(
        f"매매 유예구간 ×{bt.hold_multiple:g}: 백테스트 재생 — 직전 리밸런싱 "
        f"{pd.Timestamp(replay.holdings.index[-1]).date()} 보유 {len(names)}종목 기준\n"
    )
    return names


def _exposure_label(config: StrategyConfig) -> str:
    """노출 출력 줄의 이름 — 켜진 장치만 적는다 (CLI-13).

    Args:
        config: 전략 설정.

    Returns:
        예: "마켓타이밍 200일", "변동성 타깃 15%", 둘 다면 " × " 로 잇는다.
    """
    parts: list[str] = []
    if config.timing_ma_days is not None:
        parts.append(f"마켓타이밍 {config.timing_ma_days}일")
    if config.target_vol is not None:
        parts.append(f"변동성 타깃 {config.target_vol:.0%}")
    return " × ".join(parts) or "노출"


def _exposure_state(level: float) -> str:
    """노출 배수를 사람이 읽는 상태로 — 연속 노출을 이진 문구로 뭉개지 않는다.

    Args:
        level: 노출 배수 (0..1).

    Returns:
        "전액 투자" | "전액 현금" | "부분 투자 (주식 x% · 현금 y%)".
    """
    if level >= 1.0 - 1e-9:
        return "전액 투자"
    if level <= 1e-9:
        return "전액 현금"
    return f"부분 투자 (주식 {level:.0%} · 현금 {1.0 - level:.0%})"


def cmd_holdings(args: argparse.Namespace, *, cache: PipelineCache | None = None) -> int:
    """오늘 무엇을 사는가 — 연구 결과를 실제 주문으로 옮기는 지점.

    엔진과 같은 규칙(`holdings.current_holdings`)으로 선정 종목·비중을 내고, 기준
    신호일의 타이밍 노출을 함께 출력한다. `--current` 가 있으면 노출을 곱한 계좌
    비중으로 현재 보유와의 매매 계획·편도 회전율을 출력한다.

    Args:
        args: 파싱된 인자. `_pipeline` 의 인자와 `as_of`·`current`·`out` 을 읽는다.
        cache: `_pipeline` 캐시 (TUI 세션). None 이면 매번 새로 만든다.

    Returns:
        종료 코드 0.

    Raises:
        SystemExit: `--as-of` 가 데이터보다 이를 때, 선정된 종목이 없을 때,
            현재 보유 CSV 가 형식에 맞지 않을 때.
    """
    from opt_portfolio.factor.holdings import (
        current_holdings,
        exposure_at,
        rebalance_plan,
        resolve_signal_date,
    )

    pipeline, config = _pipeline(args, cache)
    try:
        signal_date = resolve_signal_date(pipeline.signal_dates(config.signal_freq), args.as_of)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    asked = f"  (--as-of {args.as_of})" if args.as_of else ""
    print(f"기준 신호일: {signal_date.date()}{asked}")

    # 엔진(`FactorPipeline.evaluator`)과 같은 스코어 경로 — 팩터 선택은 신호일까지의
    # 정보로만 한다.
    if config.select_top_k > 0:
        scores = pipeline.selected_scores(config, train_end=signal_date)
    elif config.regime_conditional:
        scores = pipeline.regime_scores(config)
    else:
        scores = pipeline.scores(config)

    current = None
    if args.current:
        try:
            current = read_current_weights(args.current)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        except OSError as exc:
            raise SystemExit(f"--current 를 읽을 수 없습니다: {args.current}") from exc
        unknown = sorted(set(current.index) - set(pipeline.close.columns))
        if unknown:
            print(
                f"⚠️  현재 보유 {len(unknown)}종목은 이 전략의 후보에 없습니다 "
                f"({', '.join(unknown[:5])}) — 전량 매도로 계산합니다. 티커 오타인지 확인하세요"
            )

    meta = pipeline.ctx.meta
    held = current_holdings(
        scores,
        pipeline.close,
        config=config.backtest,
        universe=pipeline.eligible(config),
        market_caps=pipeline.ctx.daily.get("mcap"),
        sectors=meta.get("sector"),
        held=_band_incumbents(pipeline, config, args, signal_date, current),
        close_unadj=pipeline.ctx.daily.get("closeunadj"),
        as_of=signal_date,
    )
    if held.empty:
        raise SystemExit("선정된 종목이 없습니다 — 유니버스 필터가 너무 좁거나 데이터가 없습니다.")

    for col in HOLDINGS_META_COLUMNS:
        series = meta.get(col)
        if series is not None:
            held[col] = series.reindex(held.index)

    exposure = pipeline.exposure(config)
    level = exposure_at(exposure, signal_date)
    if exposure is not None:
        print(f"{_exposure_label(config)}: 노출 {level:.0%} → {_exposure_state(level)}\n")

    shown = held.copy()
    shown[COL_WEIGHT] = (shown[COL_WEIGHT] * 100).round(2)
    print(shown.to_string())
    print(f"\n총 {len(held)}종목 · 비중 합 {held[COL_WEIGHT].sum():.4f} (주식 부분 안의 비중)")
    if level < 1.0:
        print(
            f"계좌 비중 = 위 비중 × 노출 {level:.0%} — 나머지 {1.0 - level:.0%} 는 현금. "
            "`--current` 매매 계획은 이 노출을 반영한다."
        )

    if current is not None:
        try:
            plan = rebalance_plan(held[COL_WEIGHT] * level, current)
        except ValueError as exc:
            raise SystemExit(f"{args.current}: {exc}") from exc
        print("\n=== 리밸런싱 계획 ===")
        print(plan[plan[COL_DIFF].abs() > 1e-6].to_string())
        print(f"\n편도 회전율: {plan[COL_DIFF].abs().sum() / 2:.1%}")

    if args.out:
        write_holdings_csv(held, args.out)
        print(f"\n저장: {args.out}")
    return 0


def cmd_pbo(args: argparse.Namespace) -> int:
    """PBO (CSCV) — `05-math-spec.md` §5 의 승인 관문 ④.

    이 관문은 문서에 규정돼 있으면서 **한 번도 실행된 적이 없었다**
    (2026-08-15 전수 검토에서 발견). `SearchResult.trials` 는 목적함수 **값만**
    저장하고 수익률 시계열은 버리므로 optimize 가 쌓아 주지 못한다.

    PBO 는 walk-forward 가 아니라 **탐색 공간 전체**를 요구한다 — 각 파라미터
    조합을 전 구간에 돌려 (기간 × 조합) 행렬을 만들고, 블록을 IS/OOS 로 갈라
    "IS 최적이 OOS 에서도 상위인가"를 센다. 그래서 별도 커맨드다.

    - 순위는 탐색 목적함수(`--objective`, optimize 와 같은 선택지)로 매긴다 (OF-2).
    - `select_top_k > 0` 전략은 팩터 선택을 전 구간 끝 기준으로 한 번 고정해 모든
      조합에 쓴다. 옛 구현은 `train_end` 없이 평가해 선택 기준일이 데이터 첫날이
      되었고(관측 0), 전 팩터 1/N 합성이라는 다른 전략을 쟀다 (D-3, PL-11).
    - 판정은 `PBOResult.passes_gate`(`PBO_GATE_THRESHOLD`)다.

    Args:
        args: 파싱된 인자. `_pipeline` 의 인자와 `space`·`grid_steps`·`blocks`·
            `objective`·`out` 을 읽는다.

    Returns:
        종료 코드 0. PBO 관문 실패도 0 이다 — 판정은 출력으로만 알린다.

    Raises:
        SystemExit: 격자가 `MAX_GRID_POINTS` 를 넘거나 `--grid-steps` 가 1 미만일 때 —
            패널을 만들기 전에 한 줄 메시지로 멈춘다.
    """
    from opt_portfolio.factor.optimize.search import grid_params
    from opt_portfolio.factor.optimize.walkforward import OBJECTIVES
    from opt_portfolio.factor.research.overfitting import (
        PBO_GATE_THRESHOLD,
        probability_of_backtest_overfitting,
    )

    space = load_space(args.space)
    try:
        candidates = grid_params(space, args.grid_steps)
    except ValueError as exc:
        raise SystemExit(f"pbo 탐색 공간 오류: {exc}") from exc
    pipeline, config = _pipeline(args)
    evaluate = pipeline.evaluator(config)
    calendar = pd.DatetimeIndex(pipeline.close.index)
    start, end = calendar[0], calendar[-1]

    train_end: pd.Timestamp | None = None
    if config.select_top_k > 0:
        train_end = end
        print(
            f"⚠️  select_top_k={config.select_top_k}: 팩터 선택을 {end.date()} 까지의 IC 로 "
            "한 번 고정해 모든 조합에 쓴다.\n"
            "    선택 자체의 과적합은 이 PBO 에 들어가지 않는다 (파라미터 선택만 잰다)."
        )

    print(f"탐색 조합 {len(candidates)}개 — 전 구간 {start.date()} ~ {end.date()}")
    columns = {}
    for i, params in enumerate(candidates, 1):
        label = ",".join(f"{k}={v}" for k, v in sorted(params.items()))
        columns[label] = evaluate(params, start, end, train_end)
        print(f"  [{i}/{len(candidates)}] {label}")

    trial_returns = pd.DataFrame(columns)
    result = probability_of_backtest_overfitting(
        trial_returns, n_blocks=args.blocks, objective=OBJECTIVES[args.objective]
    )
    verdict = "통과" if result.passes_gate else "실패 — 탐색 공간을 줄여야 한다"
    print(
        f"\nPBO: {result.pbo:.3f}  (순위 기준 {args.objective}, "
        f"관문 < {PBO_GATE_THRESHOLD:g} → {verdict})"
    )
    if args.out:
        payload = {
            "pbo": result.pbo,
            "passes_gate": result.passes_gate,
            "threshold": PBO_GATE_THRESHOLD,
            "objective": args.objective,
            "n_splits": result.n_splits,
            "n_candidates": len(candidates),
            "blocks": args.blocks,
            "grid_steps": args.grid_steps,
            "config": str(args.config),
            "space": str(args.space),
            "start": str(start.date()),
            "end": str(end.date()),
            "select_train_end": None if train_end is None else str(train_end.date()),
        }
        write_text_atomic(Path(args.out), json.dumps(payload, ensure_ascii=False, indent=2))
        print(f"저장: {args.out}  (`opt-factor report --pbo` 로 티어시트 관문 ④ 에 넣는다)")
    return 0


def _check_optimize_args(args: argparse.Namespace, space: ParamSpace) -> None:
    """optimize 인자를 패널을 만들기 전에 검사한다 — 몇 분짜리 적재 뒤 트레이스백 대신.

    `run_walk_forward` 가 거절하는 입력을 같은 함수로 미리 확인한다 (규칙을 복제하지
    않는다): 월 단위로 나눠떨어지지 않는 연수(`--min-train-years 1.3` = 15.6개월),
    `MAX_GRID_POINTS` 를 넘는 grid 격자, 1 미만의 `--ensemble`.

    Args:
        args: 파싱된 인자. `min_train_years`·`train_window`·`method`·`ensemble` 을 읽는다.
        space: 탐색 공간.

    Raises:
        SystemExit: 위 조건 중 하나라도 어길 때 — 원인 한 줄.
    """
    from opt_portfolio.factor.optimize.search import grid_params
    from opt_portfolio.factor.optimize.walkforward import _years_to_months

    try:
        _years_to_months(args.min_train_years, "--min-train-years")
        if args.train_window is not None:
            _years_to_months(args.train_window, "--train-window")
        if args.method == "grid":
            grid_params(space)  # run_walk_forward 와 같은 기본 단계 수
        if args.ensemble < 1:
            raise ValueError(f"--ensemble 은 1 이상이어야 합니다: {args.ensemble}")
    except ValueError as exc:
        raise SystemExit(f"optimize 인자 오류: {exc}") from exc


def cmd_optimize(args: argparse.Namespace) -> int:
    """`optimize` — walk-forward PO 를 돌려 OOS 성과를 출력한다 (공식 성과 경로).

    OOS Sharpe·Deflated Sharpe(전체 시도 수 반영)·폴드별 선택 파라미터를 보인다.

    Args:
        args: 파싱된 인자. `_pipeline` 의 인자와 `space`·`objective`·`method`·
            `trials`·`min_train_years`·`embargo`·`train_window`·`ensemble`·`out` 을 읽는다.

    Returns:
        종료 코드 0.

    Raises:
        SystemExit: 인자가 walk-forward 규칙에 맞지 않을 때 (`_check_optimize_args`).
    """
    from opt_portfolio.factor.optimize.walkforward import OBJECTIVES, run_walk_forward
    from opt_portfolio.factor.research.overfitting import DSR_GATE_THRESHOLD

    space = load_space(args.space)
    _check_optimize_args(args, space)
    with _open_existing(args.store) as store:
        data_warnings = store.data_warnings()
    _print_data_warnings(data_warnings)
    pipeline, config = _pipeline(args)
    result = run_walk_forward(
        pipeline.evaluator(config),
        space,
        pd.DatetimeIndex(pipeline.close.index),
        objective=OBJECTIVES[args.objective],
        method=args.method,
        n_trials_per_fold=args.trials,
        min_train_years=args.min_train_years,
        embargo_days=args.embargo,
        train_window_years=args.train_window,
        ensemble_k=args.ensemble,
    )
    print(f"폴드 수:          {len(result.folds)}")
    print(f"총 시도:          {result.n_trials_total}")
    print(f"OOS Sharpe:       {result.sharpe():.3f}")
    dsr = result.deflated_sharpe()
    verdict = "유의" if dsr >= DSR_GATE_THRESHOLD else "우연과 구분 불가"
    print(f"Deflated Sharpe:  {dsr:.3f}  ({verdict})")
    print("\n폴드별 선택 파라미터:")
    print(result.param_stability().to_string())
    if args.out:
        write_oos_returns(result.oos_returns, args.out)
        print(f"\nOOS 수익률 저장: {args.out}")
    # 결과 바로 아래에 한 번 더 — 긴 폴드 로그 뒤에서도 숫자와 경고가 같이 보이게
    _print_data_warnings(data_warnings)
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    """`demo` — 합성 스토어로 backtest → 짧은 optimize → report 를 돌린다 (API 키 불필요).

    Args:
        args: 파싱된 인자. `out`(출력 디렉터리)·`trials` 를 읽는다.

    Returns:
        종료 코드 0.
    """
    from opt_portfolio.factor.demo import run_demo

    run_demo(args.out, trials=args.trials)
    return 0


# ------------------------------------------------------------------ 엔트리


def _build_parser() -> argparse.ArgumentParser:
    """서브커맨드 파서 — main() 과 테스트, TUI 가 같은 파서를 쓴다.

    핸들러(와 `_pipeline` 같은 공용 헬퍼)가 읽는 `args.<속성>` 은 해당 서브파서가
    전부 정의해야 한다. `report` 에 `--tickers-file` 이 빠져 `_pipeline` 이
    AttributeError 로 죽던 일이 있었다 — `tests/factor/test_audit_fix_cli_search.py`
    가 모든 서브커맨드에 대해 이를 검사한다.

    Returns:
        서브파서마다 `fn`(핸들러)을 기본값으로 단 `opt-factor` 파서.
    """
    # 모듈 docstring 의 예시 블록이 줄바꿈 그대로 보이게 — 기본 포매터는 한 문단으로 뭉갠다
    parser = argparse.ArgumentParser(
        prog="opt-factor",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    p = sub.add_parser("factors", help="팩터 카탈로그")
    p.add_argument("--category", default=None)
    p.set_defaults(fn=cmd_factors)

    p = sub.add_parser(
        "demo", help="API 키 없이 합성 데이터로 backtest → optimize → report 를 돌린다"
    )
    p.add_argument("--out", default="opt-factor-demo", help="스토어·설정·리포트를 쓸 디렉터리")
    p.add_argument("--trials", type=int, default=4, help="walk-forward 폴드당 시도 수")
    p.set_defaults(fn=cmd_demo)

    p = sub.add_parser("status", help="스토어 커버리지")
    p.add_argument("--store", required=True)
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("ingest", help="데이터 적재")
    p.add_argument("--store", required=True)
    p.add_argument("--provider", choices=["sharadar", "csv", "sec"], required=True)
    p.add_argument(
        "--tables",
        default=None,
        help="sharadar: sf1,sep,daily,sf2,sf3,tickers,actions,sp500 · sec: sf1,tickers,sep",
    )
    p.add_argument(
        "--fsds-dir",
        default=None,
        help="sec: SEC Financial Statement Data Sets 분기 zip 디렉터리",
    )
    p.add_argument(
        "--download",
        action="store_true",
        help="sec: 없는 FSDS 분기 zip 을 SEC 에서 받는다 (요청 사이 1초)",
    )
    p.add_argument(
        "--benchmark",
        default="SPY",
        help="sec: 가격과 함께 받을 벤치마크 티커 (기본 SPY)",
    )
    p.add_argument(
        "--api",
        default=None,
        choices=["direct", "ndl"],
        help="sharadar 직판(기본 direct) 또는 Nasdaq Data Link 폴백",
    )
    p.add_argument("--since", type=_date_arg, default=None)
    p.add_argument("--tickers", default=None, help="쉼표 구분 종목 제한 (파일럿용)")
    p.add_argument(
        "--tickers-file",
        default=None,
        help="유니버스 파일 (TICKERS 벌크 CSV 또는 줄/쉼표 구분 텍스트) — 풀 유니버스 적재용",
    )
    p.add_argument(
        "--universe",
        default="auto",
        choices=["auto", "store"],
        help="auto=최근 분기 재무로 탐색(폐지 종목 누락), store=스토어 tickers 테이블 사용",
    )
    p.add_argument(
        "--chunk",
        type=int,
        default=None,
        help="티커 청크 크기 덮어쓰기 — 기본값은 5년 기준이라 풀 히스토리는 줄여야 한다",
    )
    p.add_argument("--csv", default=None)
    p.add_argument(
        "--kind",
        default=None,
        choices=[
            "fundamentals",
            "prices",
            "institutions",
            "insiders",
            "tickers",
            "actions",
            "sp500",
            "daily",
        ],
    )
    p.set_defaults(fn=cmd_ingest)

    for name, fn, help_ in [
        ("validate", cmd_validate, "팩터별 Rank IC·5분위 표"),
        ("backtest", cmd_backtest, "단일 백테스트 통계 (참고용 — 공식 성과는 optimize)"),
    ]:
        p = sub.add_parser(name, help=help_)
        p.add_argument("--store", required=True)
        p.add_argument("--config", required=True)
        p.add_argument("--start", type=_date_arg, default=None)
        p.add_argument("--end", type=_date_arg, default=None)
        p.add_argument("--out", default=None)
        p.add_argument("--tickers-file", default=None, help="후보 유니버스 — 패널 크기를 줄인다")
        p.set_defaults(fn=fn)

    p = sub.add_parser("holdings", help="오늘 매수할 종목·비중")
    p.add_argument("--store", required=True)
    p.add_argument("--config", required=True)
    p.add_argument("--tickers-file", default=None, help="후보 유니버스 — 패널 크기를 줄인다")
    p.add_argument("--as-of", type=_date_arg, default=None, help="기준일 (기본: 최신 신호일)")
    p.add_argument("--current", default=None, help="현재 보유 CSV (ticker,weight) → 매매 계획")
    p.add_argument("--start", type=_date_arg, default=None)
    p.add_argument("--end", type=_date_arg, default=None)
    p.add_argument("--out", default=None)
    p.set_defaults(fn=cmd_holdings)

    p = sub.add_parser("report", help="HTML 티어시트 생성")
    p.add_argument("--store", required=True)
    p.add_argument("--config", required=True)
    # _pipeline 이 args.tickers_file 을 읽는다 — 빠지면 report 가 항상 AttributeError
    p.add_argument("--tickers-file", default=None, help="후보 유니버스 — 패널 크기를 줄인다")
    p.add_argument("--start", type=_date_arg, default=None)
    p.add_argument("--end", type=_date_arg, default=None)
    p.add_argument("--out", default="tearsheet.html")
    p.add_argument("--title", default="Factor Strategy Tearsheet")
    p.add_argument("--pbo", default=None, help="`opt-factor pbo --out` JSON → 관문 ④")
    p.set_defaults(fn=cmd_report)

    p = sub.add_parser("pbo", help="PBO (CSCV) — 승인 관문 ④")
    p.add_argument("--store", required=True)
    p.add_argument("--config", required=True)
    p.add_argument("--space", required=True)
    p.add_argument("--tickers-file", default=None, help="후보 유니버스 — 패널 크기를 줄인다")
    p.add_argument("--start", type=_date_arg, default=None)
    p.add_argument("--end", type=_date_arg, default=None)
    p.add_argument("--grid-steps", type=int, default=4, help="연속 축을 몇 단계로 이산화하는가")
    p.add_argument("--blocks", type=int, default=10, help="CSCV 블록 수 (짝수)")
    p.add_argument(
        "--objective",
        default="sharpe",
        choices=["sharpe", "calmar"],
        help="순위 기준 — optimize 탐색에 쓴 목적함수와 같게",
    )
    p.add_argument("--out", default=None, help="결과 JSON (report --pbo 입력)")
    p.set_defaults(fn=cmd_pbo)

    p = sub.add_parser("optimize", help="walk-forward PO — 공식 성과 경로")
    p.add_argument("--store", required=True)
    p.add_argument("--config", required=True)
    p.add_argument("--space", required=True)
    p.add_argument("--method", default="bayesian", choices=["bayesian", "random", "grid"])
    p.add_argument("--trials", type=int, default=24)
    p.add_argument("--min-train-years", type=float, default=5.0)
    p.add_argument("--embargo", type=int, default=TRADING_DAYS_PER_MONTH)
    p.add_argument(
        "--train-window",
        type=float,
        default=None,
        help="롤링 윈도 학습 — 직전 N년만 학습한다 (미지정 시 확장 윈도)",
    )
    p.add_argument("--tickers-file", default=None, help="후보 유니버스 — 패널 크기를 줄인다")
    p.add_argument("--objective", default="sharpe", choices=["sharpe", "calmar"])
    p.add_argument(
        "--ensemble",
        type=int,
        default=1,
        help="상위 k개 파라미터의 검증 수익률을 평균 (1 = 최적값 하나)",
    )
    p.add_argument("--start", type=_date_arg, default=None)
    p.add_argument("--end", type=_date_arg, default=None)
    p.add_argument("--out", default=None)
    p.set_defaults(fn=cmd_optimize)

    # 서브커맨드 `-h` 에도 한 줄 설명이 머리에 붙게 (help 를 description 으로 복사)
    for action in sub._choices_actions:
        sub.choices[action.dest].description = action.help
    return parser


def _date_arg(value: str) -> str:
    """날짜 인자를 파싱 단계에서 확인한다. 형식은 바꾸지 않고 그대로 돌려준다.

    Args:
        value: 사용자가 준 문자열.

    Returns:
        value 그대로.

    Raises:
        argparse.ArgumentTypeError: 날짜로 읽을 수 없을 때.
    """
    try:
        parsed = pd.Timestamp(value)
    except ValueError:
        parsed = pd.NaT
    if pd.isna(parsed):
        raise argparse.ArgumentTypeError(f"날짜가 아닙니다: {value!r} (예: 2020-01-31)")
    return value


def _check_output_dir(args: argparse.Namespace) -> None:
    """`--out` 의 디렉터리가 없으면 계산 전에 멈춘다.

    결과는 맨 끝에 쓴다 — walk-forward 몇 시간을 돈 뒤 경로 오타로 결과를 잃지 않는다.
    `demo` 의 `--out` 은 만들 디렉터리라 제외한다.

    Args:
        args: 파싱된 인자. `fn`·`out` 을 읽는다.

    Raises:
        SystemExit: 디렉터리가 없거나 `--out` 이 디렉터리일 때.
    """
    out = getattr(args, "out", None)
    if not out or args.fn is cmd_demo:
        return
    path = Path(out)
    if not path.parent.is_dir():
        raise SystemExit(f"--out 디렉터리가 없습니다: {path.parent}")
    if path.is_dir():
        raise SystemExit(f"--out 은 파일 경로여야 합니다 (디렉터리입니다): {path}")


def _utf8_stdio() -> None:
    """표준 출력·오류를 UTF-8 로 바꾼다 — 출력에 한글·기호가 섞여 있어서.

    Windows 에서 출력을 파이프·파일로 돌리면 파이썬은 로케일 인코딩(cp1252 등)을 쓰고,
    한글 한 글자에서 `UnicodeEncodeError` 로 죽는다. 첫 사용자 CI 잡(windows)이 이 경로를
    돈다. 이미 UTF-8 이면 건드리지 않는다.
    """
    for stream in (sys.stdout, sys.stderr):
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "")
        reconfigure = getattr(stream, "reconfigure", None)
        if encoding != "utf8" and reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    """`opt-factor` 진입점 — 로깅을 설정하고 서브커맨드 핸들러를 실행한다.

    Args:
        argv: 명령줄 인자. None 이면 `sys.argv[1:]` 을 쓴다.

    Returns:
        핸들러의 종료 코드.

    Raises:
        SystemExit: 데이터가 모자라거나 파일을 열 수 없을 때 — 사용자가 고칠 일이라
            트레이스백 대신 한 줄로 끝낸다. 그 밖의 예외는 버그이므로 그대로 올린다.
    """
    _utf8_stdio()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    args = _build_parser().parse_args(argv)
    _check_output_dir(args)
    try:
        return int(args.fn(args))
    except (MissingDataError, InsufficientHistoryError) as exc:
        raise SystemExit(f"오류: {exc.args[0]}") from exc
    except PermissionError as exc:
        raise SystemExit(f"오류: 쓸 권한이 없습니다: {exc.filename}") from exc
    except duckdb.IOException as exc:
        raise SystemExit(f"오류: 스토어를 열 수 없습니다 ({args.store}): {exc}") from exc


if __name__ == "__main__":
    sys.exit(main())
