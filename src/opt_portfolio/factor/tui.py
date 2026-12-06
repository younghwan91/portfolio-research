"""
팩터 엔진 터미널 UI — 운용을 위한 화면.

`opt-factor` 서브커맨드는 재현 가능한 파이프라인용이고, 이 화면은 **매달
같은 일을 반복하는 사람**을 위한 것이다. 무엇을 살지 보고, 지금 보유와
비교하고, 성과를 확인하는 세 가지만 한다.

설계 원칙:
- 계산은 전부 기존 함수를 호출한다. 화면이 자체 로직을 갖는 순간
  백테스트와 실전이 갈라진다. 명령 인자도 `opt-factor` 의 파서로 만든다.
- 되돌릴 수 없는 동작은 없다. 주문을 내지 않고 **목록만 보여준다.** 스토어는
  읽기 전용으로 연다.
- 세션이 패널을 한 벌 들고 있다 — 메뉴를 고를 때마다 다시 만들지 않는다.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from opt_portfolio.factor.cli import PipelineCache

logger = logging.getLogger(__name__)

#: 전략 목록 디렉터리를 정하는 환경변수 (리뷰 TUI-7). 없으면 `--config` 파일의 디렉터리.
CONFIG_DIR_ENV = "OPT_FACTOR_CONFIG_DIR"


@dataclass(frozen=True)
class Session:
    """한 화면 세션이 붙들고 있는 것 — 스토어·전략·유니버스와 패널 캐시.

    Attributes:
        store: PIT 스토어(DuckDB) 경로.
        config: 전략 설정 JSON 경로.
        tickers_file: 유니버스를 제한하는 티커 목록 파일 경로. None 이면 전체 유니버스.
        config_dir: 전략 목록 디렉터리. None 이면 `resolve_config_dir` 의 기본값.
        cache: `cli._pipeline` 캐시. 전략을 바꾸면 새 세션이 되어 옛 패널을 놓는다.
    """

    store: str
    config: str
    tickers_file: str | None = None
    config_dir: str | None = None
    cache: PipelineCache = field(default_factory=dict, compare=False, repr=False)


def resolve_config_dir(config: str, override: str | None = None) -> Path:
    """전략 목록을 찾을 디렉터리를 정한다.

    옛 구현은 `Path(__file__).parents[3] / "configs"` 로 소스 트리 배치를 가정해
    휠 설치에서 목록이 비었다 (리뷰 TUI-7).

    Args:
        config: 지금 전략 설정 경로.
        override: `--config-dir` 값. 주면 그대로 쓴다.

    Returns:
        우선순위 `override` → 환경변수 `OPT_FACTOR_CONFIG_DIR` → `config` 의 디렉터리.
    """
    if override:
        return Path(override)
    env = os.environ.get(CONFIG_DIR_ENV)
    if env:
        return Path(env)
    return Path(config).resolve().parent


def _rule(char: str = "─", width: int = 72) -> str:
    """화면 구분선 문자열을 만든다.

    Args:
        char: 반복할 문자.
        width: 선 길이 (문자 수).

    Returns:
        `char` 를 `width` 번 반복한 문자열.
    """
    return char * width


def _header() -> None:
    """화면 제목 머리글을 출력한다."""
    print(f"\n{_rule('━')}")
    print("  팩터 엔진 — 운용 화면")
    print(_rule("━"))


def _list_configs(config_dir: Path) -> list[Path]:
    """전략 설정 파일 목록을 찾는다.

    Args:
        config_dir: 찾을 디렉터리.

    Returns:
        `strategy*.json` 경로를 이름순으로 정렬한 목록. 디렉터리가 없으면 빈 목록.
    """
    return sorted(config_dir.glob("strategy*.json")) if config_dir.is_dir() else []


def _describe(path: Path) -> str:
    """전략 파일 한 줄 요약 — 팩터 수·종목 수·리밸런싱·타이밍.

    한 파일의 문제(인코딩·문법·최상위가 객체가 아님)가 목록 전체를 막지 않도록
    파일마다 "(읽을 수 없음)" 으로 바꾼다 (리뷰 TUI-5).

    Args:
        path: 전략 설정 JSON 경로.

    Returns:
        "팩터 N개 · M종목 · 리밸런싱 · 가중[ · 타이밍 D일]" 꼴의 요약.
        파일을 읽거나 파싱할 수 없으면 "(읽을 수 없음)".
    """
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # JSONDecodeError·UnicodeDecodeError 는 ValueError
        return "(읽을 수 없음)"
    if not isinstance(raw, dict):
        return "(읽을 수 없음)"
    bt = raw.get("backtest")
    bt = bt if isinstance(bt, dict) else {}
    factors = raw.get("factors")
    n_factors = len(factors) if isinstance(factors, list) else "?"
    timing = raw.get("timing_ma_days")
    return (
        f"팩터 {n_factors}개 · "
        f"{bt.get('n_stocks', '?')}종목 · "
        f"{bt.get('rebalance', '?')} · "
        f"{bt.get('weighting', '?')}" + (f" · 타이밍 {timing}일" if timing else "")
    )


def choose_strategy(current: str | None, config_dir: Path) -> str | None:
    """전략 목록을 보여주고 번호로 하나를 고르게 한다.

    Args:
        current: 지금 쓰는 전략 설정 경로. 목록에서 → 로 표시한다.
        config_dir: 전략 목록 디렉터리 (`resolve_config_dir`).

    Returns:
        고른 전략 설정 경로. 엔터·잘못된 번호·설정 파일 없음이면 `current` 그대로.
    """
    configs = _list_configs(config_dir)
    if not configs:
        print(f"\n{config_dir} 에 strategy*.json 이 없습니다 ({CONFIG_DIR_ENV} 로 지정 가능).")
        return current
    print(f"\n{_rule()}")
    for i, path in enumerate(configs, 1):
        mark = "→" if current and Path(current).name == path.name else " "
        print(f" {mark} {i:2d}. {path.stem:<28} {_describe(path)}")
    print(_rule())
    raw = input("번호 (엔터=유지): ").strip()
    if not raw:
        return current
    if raw.isdigit() and 1 <= int(raw) <= len(configs):
        return str(configs[int(raw) - 1])
    print("잘못된 번호입니다.")
    return current


def _cli_args(command: str, session: Session, *extra: str) -> argparse.Namespace:
    """`opt-factor` 파서로 서브커맨드 인자를 만든다 (리뷰 TUI-8).

    손으로 만든 `Namespace` 는 핸들러가 새 속성을 읽기 시작하면 조용히 어긋난다.
    파서를 거치면 기본값까지 CLI 와 같다. 경로가 `-` 로 시작해도 옵션으로 읽히지
    않게 `--opt=값` 꼴로 넘긴다.

    Args:
        command: 서브커맨드 이름 (예: "holdings").
        session: 스토어·전략·유니버스를 담은 세션.
        *extra: 덧붙일 인자 (`--opt=값` 꼴).

    Returns:
        파싱된 인자.
    """
    from opt_portfolio.factor.cli import _build_parser

    argv = [command, f"--store={session.store}", f"--config={session.config}"]
    if session.tickers_file:
        argv.append(f"--tickers-file={session.tickers_file}")
    return _build_parser().parse_args([*argv, *extra])


def show_holdings(session: Session, current_csv: str | None = None) -> None:
    """오늘 매수 목록 — cmd_holdings 와 같은 경로를 탄다.

    Args:
        session: 스토어·전략·유니버스를 담은 세션.
        current_csv: 현재 보유 CSV(ticker,weight) 경로. 주면 리밸런싱 계획까지 출력한다.
    """
    from opt_portfolio.factor import cli

    extra = [f"--current={current_csv}"] if current_csv else []
    args = _cli_args("holdings", session, *extra)
    print("\n계산 중… (처음 한 번은 패널 구성에 시간이 걸립니다)\n")
    cli.cmd_holdings(args, cache=session.cache)


def show_backtest(session: Session) -> None:
    """세션의 전략으로 백테스트(참고용)를 돌려 결과를 출력한다 — cmd_backtest 와 같은 경로.

    Args:
        session: 스토어·전략·유니버스를 담은 세션.
    """
    from opt_portfolio.factor import cli

    args = _cli_args("backtest", session)
    print("\n백테스트 실행 중…\n")
    cli.cmd_backtest(args, cache=session.cache)


def show_store(session: Session) -> None:
    """스토어의 데이터 적재 현황(coverage) 표를 출력한다.

    Args:
        session: 스토어 경로를 담은 세션. 스토어가 없으면 `_open_existing` 이 종료를 요청한다.
    """
    # CLI 와 같은 가드(_open_existing)를 쓴다 — 없는 경로에 빈 스토어를 만들어
    # "데이터가 없다"를 "데이터가 비었다"로 보여주지 않고, 읽기 전용으로 열어
    # 쓰기 권한이 없는 정본 스토어도 읽는다 (리뷰 TUI-2).
    from opt_portfolio.factor.cli import _open_existing

    with _open_existing(session.store) as store:
        print()
        print(store.coverage().to_string(index=False))


MENU = """
  1. 오늘 매수 목록
  2. 리밸런싱 계획 (현재 보유 CSV 필요)
  3. 백테스트 (참고용)
  4. 데이터 상태
  5. 전략 바꾸기
  0. 종료
"""


def run(session: Session) -> int:
    """메뉴 루프를 돌린다. 한 번의 실패로 화면이 죽지 않도록 예외를 메시지로 바꾼다.

    `MemoryError` 는 삼키지 않는다 — 메모리가 바닥난 프로세스로 루프를 계속하면
    공유 머신 전체가 위험하다 (CLAUDE.md §6, 리뷰 TUI-3). 그 밖의 예외는
    트레이스백을 로그로 남기고 메뉴로 돌아온다.

    Args:
        session: 시작 세션. 메뉴 5 로 전략을 바꾸면 새 세션으로 교체된다.

    Returns:
        종료 코드 — 메뉴 0/q 로 끝내면 0, Ctrl-C·EOF 로 중단하면 130.

    Raises:
        MemoryError: 메뉴 동작이 메모리를 다 썼을 때.
    """
    _header()
    print(f"  스토어  {session.store}")
    print(f"  전략    {Path(session.config).stem}")
    if session.tickers_file:
        print(f"  유니버스 {session.tickers_file}")

    while True:
        print(MENU)
        try:
            choice = input("선택: ").strip()
            if choice == "1":
                show_holdings(session)
            elif choice == "2":
                path = input("현재 보유 CSV 경로 (ticker,weight): ").strip()
                if path:
                    show_holdings(session, current_csv=path)
            elif choice == "3":
                show_backtest(session)
            elif choice == "4":
                show_store(session)
            elif choice == "5":
                config_dir = resolve_config_dir(session.config, session.config_dir)
                picked = choose_strategy(session.config, config_dir)
                if picked and picked != session.config:
                    session = Session(
                        session.store, picked, session.tickers_file, session.config_dir
                    )
                    print(f"전략 변경: {Path(picked).stem}")
            elif choice in ("0", "q"):
                print("\n종료합니다.\n")
                return 0
            else:
                print("메뉴에 없는 번호입니다.")
        except (KeyboardInterrupt, EOFError):
            print("\n\n중단되었습니다.\n")
            return 130
        except SystemExit as exc:  # cmd_* 가 안내 메시지와 함께 종료를 요청
            print(f"\n{exc}\n")
        except MemoryError:
            raise
        except Exception as exc:  # noqa: BLE001 — 화면이 한 번의 실패로 죽지 않는다
            logger.exception("메뉴 동작 실패")
            print(f"\n오류: {type(exc).__name__}: {exc}\n")


def main(argv: list[str] | None = None) -> int:
    """`opt-factor-tui` 진입점 — 인자를 파싱하고 운용 화면을 연다.

    Args:
        argv: 명령행 인자. None 이면 `sys.argv[1:]`.

    Returns:
        `run()` 의 종료 코드.

    Raises:
        SystemExit: `--store` 나 `--config` 경로가 없을 때 — 첫 메뉴 동작에서야
            드러나지 않게 시작할 때 검사한다 (리뷰 TUI-6).
    """
    parser = argparse.ArgumentParser(prog="opt-factor-tui", description=__doc__)
    parser.add_argument("--store", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--tickers-file", default=None)
    parser.add_argument(
        "--config-dir",
        default=None,
        help=f"전략 목록 디렉터리 (기본: ${CONFIG_DIR_ENV} 또는 --config 의 디렉터리)",
    )
    args = parser.parse_args(argv)

    if not Path(args.store).exists():
        raise SystemExit(f"스토어가 없습니다: {args.store}")
    if not Path(args.config).is_file():
        raise SystemExit(f"전략 설정이 없습니다: {args.config}")
    return run(Session(args.store, args.config, args.tickers_file, args.config_dir))


if __name__ == "__main__":
    raise SystemExit(main())
