# `src/opt_portfolio/factor/tui.py` — 심층 코드 리뷰·데이터 흐름 명세

기준 커밋 `5825a3d`(브랜치 `docs/deep-file-reviews`). 코드는 실행하지 않고 읽기만으로 검토했다. 감사 ID 는
`AUDIT_MASTER.md`(2026-12-06)의 절 번호다.

## 1. 역할과 위치

- **서브시스템:** 팩터 엔진(`factor/`). 매달 같은 운용 작업(매수 목록·리밸런싱 계획·참고 백테스트·데이터 상태·전략
  교체)을 메뉴로 묶은 터미널 UI 다. 자체 계산 로직이 없고 `factor/cli.py` 의 `cmd_*` 를 그대로 부른다.
- **이 모듈을 쓰는 곳:**
  - `pyproject.toml` `[project.scripts]` 의 `opt-factor-tui = "opt_portfolio.factor.tui:main"` — 유일한 운영 진입점
  - `tests/factor/test_tui.py` — `Session`·`_describe`·`run`
  - 다른 소스 모듈은 import 하지 않는다(감사 D-2 가 "데드 아님 — 엔트리포인트"로 확인).
- **이 모듈이 import 하는 것:** 모듈 수준 `json`·`dataclasses.dataclass`·`pathlib.Path`. 함수 안 지연 import 로
  `argparse`, `opt_portfolio.factor.cli` 의 `cmd_holdings`·`cmd_backtest`·`_open_existing`(비공개 이름의 모듈 간 사용).
- **격리 규칙:** 팩터 엔진 내부만 쓴다. `cli` 를 거쳐 `engine`·`walkforward` 가 끌고 오는 `opt_portfolio.config`
  의존(3-C)과 패키지 루트의 레거시 일괄 import(B-10)는 그대로 받는다.
- **표시 계층:** `print` 는 의도된 출력이다. 감사 3-10 도 `factor/tui.py` 를 logger 이전 대상에서 제외했다.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `CONFIG_DIR` | 모듈 상수 | `Path(__file__).resolve().parents[3] / "configs"` | 소스 트리 레이아웃(`src/opt_portfolio/factor/tui.py`)을 가정한 레포 루트의 `configs/` |
| `Session` | frozen dataclass | `store: str, config: str, tickers_file: str or None = None` | 한 화면 세션의 스토어·전략·후보 유니버스 경로 |
| `choose_strategy` | 함수 | `(current: str or None) -> str or None` | `configs/strategy*.json` 목록을 보여 주고 번호 입력으로 경로를 고른다. 엔터·잘못된 번호는 `current` 유지 |
| `show_holdings` | 함수 | `(session, current_csv=None) -> None` | `cmd_holdings` 를 `as_of=None`(최신 신호일), `out=None` 으로 호출 |
| `show_backtest` | 함수 | `(session) -> None` | `cmd_backtest`(전 구간, 참고용) 호출 |
| `show_store` | 함수 | `(session) -> None` | `_open_existing` 으로 스토어를 열어 `coverage()` 표 출력 |
| `MENU` | 상수 | 문자열 | 메뉴 6항목 |
| `run` | 함수 | `(session) -> int` | 메뉴 루프. 0/q → 0, Ctrl-C·EOF → 130, `SystemExit`·`Exception` 은 출력 후 루프 계속 |
| `main` | 함수 | `(argv=None) -> int` | `--store`(필수, 존재 검사)·`--config`(필수, 존재 검사 없음)·`--tickers-file` |
| `_rule`·`_header`·`_list_configs`·`_describe` | 내부 | — | 구분선, 머리말, 설정 목록, 설정 한 줄 요약 |

주기·연율화·rf 는 이 모듈에 없다. 화면의 수치는 `cmd_holdings`(목표 비중, 합 1)와 `cmd_backtest`(`BacktestResult.stats()`:
연 252, rf 5% 차감)의 것이다.

## 3. 데이터 흐름

```text
main(argv) ─ argparse ─ store 존재 검사 ─▶ run(Session)
run: input() 루프
  "1" ─▶ show_holdings ─▶ argparse.Namespace(store, config, tickers_file, as_of=None, current=None, start=None, end=None, out=None)
                          ─▶ cli.cmd_holdings ─▶ _pipeline(store.build_context 전 구간) ─▶ scores ─▶ current_holdings ─▶ print
  "2" ─▶ input(CSV 경로) ─▶ show_holdings(current_csv) ─▶ … rebalance_plan ─▶ print
  "3" ─▶ show_backtest ─▶ cli.cmd_backtest ─▶ _pipeline ─▶ pipeline.run ─▶ stats() ─▶ print
  "4" ─▶ show_store ─▶ _open_existing(PITStore 읽기·쓰기 모드로 연결) ─▶ coverage() ─▶ print
  "5" ─▶ choose_strategy ─▶ CONFIG_DIR glob ─▶ _describe(json) ─▶ input(번호) ─▶ 새 Session
```

- 메뉴를 고를 때마다 `_pipeline` 이 스토어를 열고 **전 구간 패널을 처음부터 다시 만든다.** 세션 안 캐시가 없다.
- 행 탈락·정렬은 이 모듈에서 일어나지 않는다. 모든 데이터 변환은 `cli`·`holdings`·`pipeline` 쪽이다.

## 4. 심층 리뷰

### 4.1 `CONFIG_DIR`

- `parents[3]` 는 `factor` → `opt_portfolio` → `src` → 레포 루트다. editable 설치(`uv sync`)에서만 맞다. 휠로 설치하면
  `site-packages/opt_portfolio/factor/tui.py` 의 `parents[3]` 은 `lib/` 이고 `configs/` 가 없다. 그때 `choose_strategy` 는
  "strategy*.json 이 없습니다"를 출력하고 현재 값을 유지한다 — 조용히 틀린 동작은 아니다.

### 4.2 `Session`

- frozen dataclass. `run` 에서 전략을 바꿀 때 새 인스턴스를 만든다(불변성 유지). 경로 문자열만 들고 있다 — 열린 스토어·
  패널을 들고 있지 않아 메뉴마다 재적재한다(§4.8).

### 4.3 `_rule`·`_header`

- 고정 폭 72 칸. 터미널 폭을 보지 않는다. 동아시아 문자는 2칸이라 정렬이 어긋날 수 있다(표시 문제).

### 4.4 `_list_configs`

- `strategy*.json` 만 고른다 — `space*.json` 을 의도적으로 빼는 패턴이다. 정렬은 파일 이름 사전식.
- `configs/` 에는 `strategy*.json` 이 30개 있다(`ls | wc -l`). 운용 후보 E안(`strategy_lean_timed.json`)을 강조하거나 공개
  설정 방침(`configs/README.md`)을 반영하는 표시는 없다.

### 4.5 `_describe`

- `json.loads(path.read_text())` — `read_text` 에 `encoding` 이 없다(로케일 기본). 잡는 예외는 `OSError`·
  `JSONDecodeError` 둘이다. `UnicodeDecodeError`(로케일이 UTF-8 이 아니고 파일에 한글 주석이 있을 때)는 잡지 않는다.
  JSON 최상위가 dict 가 아니면(`raw.get`) `AttributeError` 가 난다. 두 경우 모두 `choose_strategy` 밖으로 나가 `run` 의
  `except Exception` 이 받아 "오류: …" 를 출력한다 — 목록 전체가 안 보이게 된다.
- `timing_ma_days` 를 최상위 키로 읽는다. `cli.py` 모듈 docstring 의 설정 예시와 같다.
- `bt.get(...)` 은 `backtest` 가 dict 가 아닐 때 `AttributeError`.

### 4.6 `choose_strategy`

- 현재 설정 표시: `Path(current).name == path.name` — 이름만 비교한다. 다른 디렉터리의 같은 이름 파일도 "현재"로 표시된다.
- `raw.isdigit()` 은 유니코드 숫자(`"²"`)도 True 를 준다. 그 경우 `int("²")` 가 `ValueError` 를 낸다 — `run` 의
  `except Exception` 이 받는다.
- 고른 경로는 절대 경로 문자열이다.

### 4.7 `show_holdings`

- `argparse.Namespace` 를 직접 만든다. `cmd_holdings` 와 `_pipeline` 이 읽는 속성(`store`·`config`·`tickers_file`·
  `as_of`·`current`·`start`·`end`·`out`)이 모두 있다(서브파서 `holdings` 와 대조 확인). `cmd_report` 가 겪는 A 1-5 같은
  속성 누락은 없다. 다만 Namespace 를 손으로 만들기 때문에 `cli` 가 속성을 추가하면 이 함수도 함께 고쳐야 하고, 그 결합을
  지키는 것은 `test_tui.py::TestDelegation` 의 monkeypatch 뿐이다(실제 `cmd_holdings` 서명과는 대조하지 않는다).
- 화면의 매수 목록은 `holdings.current_holdings` 의 규칙을 따르며 백테스트 엔진과 다를 수 있다(A 1-7: 밴드·섹터 상한·
  공분산 관측 규칙 차이, 타이밍 익스포저가 비중에 반영되지 않음). 모듈 docstring 의 "화면이 자체 로직을 갖는 순간
  백테스트와 실전이 갈라진다"는 원칙은 이 파일 안에서는 지켜지지만, 하류 `holdings` 에서 이미 갈라져 있다.
- `as_of=None` 이므로 A 1-8(과거 날짜 감김)은 이 화면에서 발현되지 않는다.

### 4.8 `show_backtest`

- `cmd_backtest` 를 전 구간으로 부른다. 결과는 단일 백테스트(참고용)이고 메뉴 문구도 "(참고용)"이라 적는다. 경고 문구는
  `cmd_backtest` 가 출력한다.
- 메모리: `_pipeline` 은 `close`·`closeunadj`·`volume`·`mcap` 일별 패널을 싣고 팩터를 계산한다. CLAUDE.md §6 은
  `optimize` 에만 메모리 상한을 요구하지만, TUI 는 같은 프로세스 안에서 메뉴를 고를 때마다 이 적재를 반복한다. 이전 패널이
  해제되어도 pandas/numpy 아레나가 OS 로 돌아가지 않으면 RSS 가 계단식으로 오른다(파이프라인 주석이 같은 현상을 적어 둠).
  `--tickers-file` 없이 띄우면 전 종목 패널이라 더 크다.

### 4.9 `show_store`

- `_open_existing` 은 경로가 없으면 `SystemExit` 를 낸다(빈 스토어를 새로 만들지 않는다 — 주석 그대로, 양호).
- 그러나 `PITStore.__init__` 은 `duckdb.connect(path)`(읽기·쓰기)와 `_init_schema()` 를 호출한다. `_init_schema` 는 옛
  스토어에 없는 열을 `_add_missing_columns` 로 **추가**한다. 그래서
  - 모듈 docstring·테스트 이름(`test_every_action_is_read_only`)의 "되돌릴 수 없는 동작은 없다/읽기 전용"은 스키마
    수준에서는 참이 아니다.
  - 원본 스토어 `~/data/us_micro.duckdb` 는 uid 50000 소유 644 라 이 계정이 쓰기 모드로 열 수 없다(CLAUDE.md 데이터 환경).
    TUI 의 모든 메뉴(1·2·3·4)가 `Permission denied` 로 실패하고, `run` 의 예외 처리가 한 줄 오류만 출력한다. 복사본
    `us_micro.local.duckdb` 를 `--store` 로 줘야 한다는 안내가 없다.
  - 쓰기 연결은 DuckDB 파일 잠금을 잡는다. 같은 스토어로 다른 프로세스가 적재 중이면 잠금 오류가 난다.

### 4.10 `run`

1. 머리말과 세션 정보 출력.
2. 루프: `input("선택: ").strip()`.
3. 분기마다 위 함수 호출. "2" 는 경로가 비면 아무것도 하지 않는다.
4. "5" 는 `picked` 가 truthy 면 새 `Session`.
5. 예외 처리:
   - `KeyboardInterrupt`·`EOFError` → "중단되었습니다" 출력 후 130 반환. 계산 중 Ctrl-C 도 TUI 전체를 끝낸다(계산만
     취소하고 메뉴로 돌아가는 동작이 아니다).
   - `SystemExit` → 메시지 출력 후 계속. `cmd_*` 가 안내 문구와 함께 종료를 요청하는 관례를 존중한다. 정수 코드로
     `SystemExit(2)` 가 오면 "2" 만 찍힌다.
   - `Exception` → `오류: {type}: {msg}` 출력 후 계속. **트레이스백이 사라진다.** `MemoryError` 도 `Exception` 의 하위라
     잡히고, 메모리가 부족한 상태로 다음 메뉴를 받는다. 디버깅에 필요한 정보(어느 단계에서 무엇이 실패했나)가 남지 않는다
     — `logging.exception` 이나 `traceback.print_exc()` 를 함께 남기는 편이 맞다.
6. 반환 코드: 정상 0, 중단 130.

### 4.11 `main`

- `--store` 는 존재 검사(없으면 `SystemExit`), `--config` 는 검사하지 않는다. 잘못된 설정 경로는 첫 메뉴 동작에서야
  `FileNotFoundError` → "오류: …" 로 드러난다.
- `description=__doc__` — 모듈 docstring 전체가 `--help` 에 나온다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Medium | `factor/tui.py::show_holdings` | 화면의 매수 목록이 `holdings.current_holdings` 규칙을 따라 백테스트 엔진과 다를 수 있고(밴드·섹터 상한·공분산 관측 규칙), 타이밍 익스포저가 비중에 반영되지 않는다. TUI 는 이것을 "오늘 매수 목록"으로 보여 준다 | A 1-7 |
| Low | `factor/tui.py::show_store` | "읽기 전용/되돌릴 수 없는 동작 없음" 주장과 달리 `PITStore` 를 쓰기 모드로 열고 `_init_schema` 가 옛 스토어에 열을 추가할 수 있다. 원본 스토어(uid 50000, 644)에서는 모든 메뉴가 `Permission denied` 로 실패하고 복사본 안내가 없다 | 신규-1 |
| Low | `factor/tui.py::run` | `except Exception` 이 트레이스백을 버리고 `MemoryError` 까지 삼킨 뒤 루프를 계속한다 | 신규-2 |
| Low | `factor/tui.py::show_backtest` | 메뉴마다 `_pipeline` 으로 전 구간 패널을 다시 만든다. 세션 캐시가 없어 대기 시간이 길고 RSS 가 계단식으로 오를 수 있다(규칙 §6 맥락) | 신규-3 |
| Low | `factor/tui.py::_describe` | `read_text` 에 인코딩이 없고 `UnicodeDecodeError`·비 dict JSON(`AttributeError`)을 잡지 않는다. 한 파일의 문제로 전략 목록 전체가 안 보인다 | 신규-4 |
| Low | `factor/tui.py::main` | `--config` 존재를 검사하지 않아 잘못된 경로가 첫 메뉴 동작에서야 드러난다 | 신규-5 |
| Low | `factor/tui.py::CONFIG_DIR` | `parents[3]` 이 소스 트리 레이아웃을 가정한다. 휠 설치에서는 설정 목록이 비어 보인다(실패는 시끄럽다) | 신규-6 |
| Low | `factor/tui.py::show_holdings` | `argparse.Namespace` 를 손으로 만들어 `cli` 서브파서와의 속성 일치를 코드가 보장하지 않는다. 테스트도 monkeypatch 로 대체해 실제 서명과 대조하지 않는다(현재는 일치함을 확인) | 신규-7 |

Critical·High 신규는 없다.

## 6. 테스트 커버리지

- `tests/factor/test_tui.py`
  - `TestStrategySummary` — 핵심 설정 요약, 읽을 수 없는 파일이 예외를 내지 않음.
  - `TestMenuLoop` — 종료, 모르는 선택, 동작 실패 후 메뉴 유지, 인터럽트 130.
  - `TestDelegation` — 메뉴 1 이 `cmd_holdings` 호출, 메뉴 2 가 CSV 경로 전달(monkeypatch).
  - `test_every_action_is_read_only` — 없는 스토어·설정으로 1·3·4 를 골라도 0 으로 끝나는지만 본다. 실제로 쓰기가
    없는지는 검사하지 않는다(없는 스토어라 `_open_existing` 이 먼저 멈춘다).
- 빈틈: `choose_strategy`(번호 선택·잘못된 입력·현재 표시), `show_store` 의 실제 스토어 열기(스키마 변경 여부),
  `_describe` 의 인코딩·비 dict JSON, `main` 의 인자 처리, 실제 `cmd_holdings`·`cmd_backtest` 와의 Namespace 속성 일치 —
  테스트가 없다.
