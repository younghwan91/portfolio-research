# `src/opt_portfolio/factor/cli.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `fix/audit-critical-high`(커밋 `11fb6e1`, main `7e11f6f` 위 감사 수정 1커밋, 이후 main `0f474bd` 로 병합 —
이 파일은 두 커밋에서 같다). 코드는 실행하지 않고 읽기만으로 검토했다. 감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적
감사)의 번호다. 수정 브랜치가 해결한 항목은 "수정됨(PR fix/audit-critical-high)"으로 적는다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진의 운영 진입점 `opt-factor`(`pyproject.toml` 의 `opt-factor = "opt_portfolio.factor.cli:main"`).
  서브커맨드 9개(`factors`, `status`, `ingest`, `validate`, `backtest`, `holdings`, `report`, `pbo`, `optimize`)가 설정 JSON 을
  읽어 스토어 → 컨텍스트 → 파이프라인 → 엔진·연구 함수로 잇고 결과를 표준출력·파일로 낸다. 표시 계층이라 `print` 를 쓴다
  (감사 3-10 은 이 파일을 제외했다).
- **누가 import 하는가** (`grep -rn "factor.cli" src scripts tests pyproject.toml`):
  - `pyproject.toml` 엔트리포인트(`main`).
  - `src/opt_portfolio/factor/tui.py` — `cmd_holdings`, `cmd_backtest`, `_open_existing`. TUI 는 `argparse.Namespace` 를 손으로
    만들어 넘긴다(파서를 거치지 않는다).
  - 테스트: `tests/factor/test_audit_fix_cli_search.py`(파서 계약), `test_production.py::TestCLI`, `test_ingest_universe.py`
    (`_read_ticker_file`), `test_shipped_configs.py`(`load_strategy`, `load_space`), `test_tui.py`(monkeypatch).
- **무엇을 import 하는가**:
  - 모듈 수준: `argparse`, `json`, `logging`, `re`, `sys`, `dataclasses.fields`, `pathlib.Path`, `pandas`,
    `factor.backtest.costs.CostModel`, `factor.backtest.engine.BacktestConfig`, `factor.data.store.PITStore`,
    `factor.dsl.registry.REGISTRY`, `factor.pipeline`(`FactorPipeline`, `StrategyConfig`), `factor.universe.filters.UniverseConfig`.
  - 함수 안 지연 import: `factor.library`(팩터 등록 부수효과), `factor.data.sharadar.SharadarProvider`, `factor.research.ic`,
    `factor.research.quantiles`, `factor.report.render_tearsheet`, `factor.holdings`, `factor.optimize.search.grid_params`,
    `factor.research.overfitting.probability_of_backtest_overfitting`, `factor.optimize.walkforward`(`OBJECTIVES`, `run_walk_forward`).
- **import 시점 부수효과**: 로거 생성뿐이다. 다만 `factor.pipeline` 을 거쳐 `opt_portfolio/__init__.py` 가 레거시 VAA 전체
  (yfinance·matplotlib)를 싣는다(감사 B-10) — `opt-factor factors` 같은 가벼운 명령도 그 비용을 낸다.
  `logging.basicConfig(INFO)` 는 `main()` 안에서만 한다.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `_build_dataclass` | 함수 | `(cls, payload: dict) -> object` | dict → dataclass. 모르는 키면 `SystemExit`. 리스트 값은 튜플로 바꾼다(해시 가능하게). 타입 검증은 없다 |
| `load_strategy` | 함수 | `(path) -> StrategyConfig` | JSON → `UniverseConfig`·`CostModel`·`BacktestConfig`·`StrategyConfig` 중첩 생성. `factors` 누락이면 빈 튜플(이후 `resolved_factors` 가 `ValueError`) |
| `load_space` | 함수 | `(path) -> dict` | JSON → {축: 튜플}. 검증 없음(축 형식은 `optimize/search.py` 가, 키는 `pipeline.evaluator` 가 첫 평가에서 검사) |
| `cmd_factors` | 핸들러 | `(args) -> int` | 레지스트리 카탈로그 표 출력. `--category` 필터 |
| `_open_existing` | 함수 | `(path: str) -> PITStore` | 경로가 없으면 안내 `SystemExit`. 있으면 `PITStore(path)` — **쓰기 모드** 연결 |
| `cmd_status` | 핸들러 | `(args) -> int` | `store.coverage()` 표 |
| `cmd_ingest` | 핸들러 | `(args) -> int` | `--provider csv`/`sharadar` 로 분기. 스토어는 없으면 만든다 |
| `_ingest_csv` | 함수 | `(store, args) -> int` | 벌크 CSV 를 `--kind` 별 upsert. 유니버스 지정 시 청크마다 티커로 거르고 제외 행 수를 출력 |
| `_read_ticker_file` | 함수 | `(path: Path) -> list[str]` | `.csv` 면 `ticker` 열, 아니면 쉼표·공백 구분 텍스트. 대문자·중복 제거·정렬. 파일 없음·빈 결과·열 없음은 `SystemExit` |
| `_resolve_universe` | 함수 | `(store, args) -> list[str] \| None` | `--tickers` > `--tickers-file` > `--universe store`(스토어 tickers 테이블) > None(자동 탐색) |
| `_ingest_sharadar` | 함수 | `(store, args) -> int` | 테이블 목록(기본 sf1, sep, daily, tickers)을 순서대로 받아 upsert. SEP 는 수정주가 소급 재조정 검사 후 적재 |
| `_pipeline` | 함수 | `(args) -> (FactorPipeline, StrategyConfig)` | 설정 로드, `--tickers-file` 로 후보 유니버스(벤치마크 강제 포함), `build_context(start, end, tickers, benchmark, price_fields=(close, closeunadj, volume, mcap))`. 스토어 연결은 컨텍스트를 만든 뒤 닫는다 |
| `cmd_validate` | 핸들러 | `(args) -> int` | 팩터별 월간 Rank IC 요약(horizon=1)·5분위 스프레드·단조성·회전율 표. `--out` JSON |
| `cmd_backtest` | 핸들러 | `(args) -> int` | `pipeline.run` 성과 통계 출력 + "공식 성과 아님" 경고 |
| `cmd_report` | 핸들러 | `(args) -> int` | 백테스트 + IC 표 + 커버리지 + 평균 유니버스 크기로 HTML 티어시트 |
| `cmd_holdings` | 핸들러 | `(args) -> int` | 기준일의 매수 종목·비중, 타이밍 노출 출력, `--current` 로 매매 계획, `--out` CSV |
| `cmd_pbo` | 핸들러 | `(args) -> int` | 탐색 공간 전체(`grid_params`)를 전 구간 평가해 CSCV PBO. 관문 `< 0.3` |
| `cmd_optimize` | 핸들러 | `(args) -> int` | walk-forward PO(공식 성과): 폴드 수, 총 시도, OOS Sharpe, DSR(관문 0.95), 폴드별 파라미터. `--out` OOS 수익 JSON |
| `_build_parser` | 함수(수정 브랜치 추가) | `() -> ArgumentParser` | 서브파서 9개. `main` 과 테스트가 같은 파서를 쓴다 |
| `main` | 함수 | `(argv=None) -> int` | `logging.basicConfig(INFO)` → 파싱 → `args.fn(args)` |

## 3. 데이터 흐름(서브커맨드별)

### 3.1 공통 경로 `_pipeline`

```text
argv ─ _build_parser().parse_args ─ args(store, config, tickers_file, start, end, ...)
  └─ _pipeline(args)
       import opt_portfolio.factor.library            (REGISTRY 채우기 — 부수효과)
       config  = load_strategy(args.config)            JSON → StrategyConfig (모르는 키 SystemExit)
       tickers = _read_ticker_file(args.tickers_file)  있으면 + config.benchmark 강제 추가
       with _open_existing(args.store) as store:       PITStore(path) — 쓰기 모드
           ctx = store.build_context(start, end, tickers, benchmark, price_fields=(close, closeunadj, volume, mcap))
       return FactorPipeline(ctx), config              스토어 연결은 여기서 닫힌다
```

- `--start` 는 컨텍스트의 가격·재무 시작을 자른다. 모멘텀(252일)·이평(200일)·유니버스 ADV 창의 워밍업도 함께 잘린다 —
  `--start` 를 주면 첫 1년 남짓의 스코어·타이밍이 정의되지 않거나 워밍업 기본값(타이밍 1.0)으로 돈다. 의도된 동작인지 문서에 없다.
- `price_fields` 에서 `closeunadj`·`volume` 은 유니버스 필터와 일부 팩터만 쓰는데 탐색 내내 남는다(감사 B-8, 미수정).

### 3.2 서브커맨드별

| 서브커맨드 | argv → 입력 | 처리 | 출력 |
|---|---|---|---|
| `factors` | `--category` | `import library` → `REGISTRY.by_category` / `all()` | 표(name, category, label, requires, auto) + 총 개수 |
| `status` | `--store` | `_open_existing` → `coverage()` | 테이블별 커버리지 표 |
| `ingest --provider csv` | `--csv --kind [--tickers/--tickers-file/--universe store]` | `SharadarProvider(api_key="unused").load_csv(path, kind)` 청크 → 티커 필터(대문자 비교) → `upsert_*` | `"{kind}: N행 적재"`, 제외 행 수 |
| `ingest --provider sharadar` | `--tables --api --since --chunk` + 유니버스 인자 | 유니버스 확정(없고 direct 면 `accessible_tickers()` + 생존편향 경고) → 키 검사 → 테이블마다 프로바이더 제너레이터 → `upsert_*`(SEP 는 `detect_adjustment_factors`→`rescale_prices` 먼저) | 테이블별 행 수, 소급 재조정 행 수 |
| `validate` | 공통 + `--out` | `_pipeline` → 신호일 → `forward_returns(close, 21).reindex(dates)`(D × N 세 장) → 팩터마다 `factor_panel`, `summarize_ic(rank_ic, horizon=1)`, `analyze_quantiles(n=5)` | t 내림차순 표, `--out` JSON(records) |
| `backtest` | 공통 | `pipeline.run(config, start, end)` → `result.stats()` | 통계 시리즈 + 경고 문구 |
| `report` | 공통 + `--out --title` | `run` → 위와 같은 IC 표(`spec.label`) → 스토어를 다시 열어 `coverage()` → `universe(...).sum(axis=1).mean()` → `render_tearsheet` | HTML 파일 |
| `holdings` | 공통 + `--as-of --current --out` | `scores` 또는 `regime_scores` → `current_holdings(scores, close, n_stocks, weighting, max_weight, universe, market_caps=mcap.iloc[-1], cov_window, as_of)` → meta(name, sector) 붙이기 → `exposure.iloc[-1]` 출력 → `rebalance_plan` | 보유 표, 비중 합, 매매 계획, CSV |
| `pbo` | 공통 + `--space --grid-steps --blocks` | `evaluator(config)` → `grid_params(space, steps)` 조합마다 `evaluate(params, 전 구간 첫날, 마지막 날)` → (일 × 조합) 수익 행렬 → `probability_of_backtest_overfitting(n_blocks)` | 진행 로그, PBO 와 판정 |
| `optimize` | 공통 + `--space --method --trials --min-train-years --embargo --train-window --objective --ensemble` | `run_walk_forward(evaluator(config), space, calendar, ...)` | 폴드 수, 총 시도, OOS Sharpe, DSR, 폴드별 파라미터, `--out` OOS JSON |

### 3.3 look-ahead·행 감소·로그

- **look-ahead 위험 지점**: `cmd_holdings` 의 `market_caps=mcap.iloc[-1]` 은 `--as-of` 와 무관하게 마지막 날 시총이다 — 과거 날짜로
  재현하면 미래 시총으로 BL 시장가중을 만든다(감사 1-7(e), 미수정). 같은 함수의 타이밍 출력 `exposure.iloc[-1]` 도 `--as-of` 를
  무시한다(§5 신규, 출력만).
- **행 감소 로그**: CSV 적재의 유니버스 밖 행은 개수를 출력한다(규칙 §1 충족). `_read_ticker_file` 의 CSV 경로는 pandas 기본
  NA 문자열(`"NA"`, `"NAN"`, `"NULL"`, `"N/A"` 등)을 결측으로 읽고 `dropna` 로 버린다 — 실재 티커 `NA`·`NAN` 같은 이름이 조용히
  빠진다(§5 신규). `resolved_factors` 의 팩터 제외는 로그가 없다(`pipeline.py` 리뷰).
- **절단 방지**: 직판 무필터 조회는 '최신 N행'만 주므로, 유니버스가 없으면 `accessible_tickers()` 로 먼저 확정하고 티커 청크로 받는다
  (CLAUDE.md §1·§4). TICKERS 메타는 200개씩 청크로 받는다.

## 4. 심층 리뷰

### 4.1 `_build_dataclass`

- `dc_fields(cls)` 이름 집합과 비교해 모르는 키를 `SystemExit` 으로 막는다 — 오타 방지(테스트
  `test_production.py::TestCLI::test_strategy_config_rejects_typos`).
- 값의 리스트를 튜플로 바꾼다(얕게). `UniverseConfig` 가 파이프라인 캐시 키로 쓰이므로 해시 가능해야 한다. dict 안의 리스트는
  바꾸지 않는다.
- **타입 검증이 없다.** `"n_stocks": "20"`(문자열)이나 `"timing_ma_days": 200.5` 가 그대로 들어가 엔진 깊은 곳에서 터지거나
  조용히 다른 의미가 된다. dataclass 에 `__post_init__` 검증이 있는지에 따라 다르다(Low).

### 4.2 `load_strategy`

1. `raw = json.loads(...)`.
2. `universe = _build_dataclass(UniverseConfig, raw.pop("universe", {}))`.
3. `bt_raw = raw.pop("backtest", {})`, `cost = _build_dataclass(CostModel, bt_raw.pop("cost", {}))`,
   `backtest = _build_dataclass(BacktestConfig, {**bt_raw, "cost": cost})`.
4. `raw.setdefault("factors", [])` → `StrategyConfig`.
- `CostModel` 기본값은 정가 기준(수수료 5bp, 슬리피지 10bp)이다. 설정이 0 으로 끄면 그 이유를 남겨야 한다는 규칙(CLAUDE.md §1-b)은
  이 함수가 강제하지 않는다 — 방어 장치를 0 으로 끈 설정도 경고 없이 로드된다(Low, 규칙은 사람 규율로 남아 있다).
- JSON 의 `factor_weights` 키가 팩터 목록에 없는 이름이어도 검사하지 않는다(감사 1-9 와 같은 계열).

### 4.3 `load_space`

- 리스트 → 튜플만 한다. 축 문법(`["int", lo, hi]`, `["cat", [...]]`)은 `optimize/search.py` 가 해석한다. 공간의 키가 `_BT_KEYS`·`w_`
  밖이면 `evaluate` 가 `KeyError` 를 내고, 탐색기가 경고와 함께 −inf 로 기록하며, 전 시도가 실패하면 멈춘다(감사 1-6,
  수정됨(PR fix/audit-critical-high)). `tests/factor/test_shipped_configs.py` 가 배포 공간 키를 미리 검사한다.

### 4.4 `cmd_factors`

- `import opt_portfolio.factor.library` 로 등록한다. `--category` 가 오타면 빈 표와 "총 0개 팩터"를 출력한다(에러 아님, Low).

### 4.5 `_open_existing`

- `":memory:"` 가 아니고 경로가 없으면 안내 `SystemExit`. 있으면 `PITStore(path)` — DuckDB 를 **쓰기 모드**로 연다.
  `status`·`validate`·`backtest`·`report`·`holdings`·`pbo`·`optimize` 는 읽기만 하는데도 쓰기 잠금을 잡는다. 결과로 airflow(uid 50000)
  소유 644 인 `~/data/us_micro.duckdb` 에서는 `status` 도 Permission denied 이고, 같은 스토어로 두 명령을 동시에 돌릴 수 없다
  (CLAUDE.md "데이터 환경"이 복사본 우회를 적는다). 읽기 명령은 `read_only=True` 로 열 수 있다(§5 신규, Low).

### 4.6 `cmd_status`

- `with` 로 열고 `coverage()` 를 출력한다. CLAUDE.md §2: `status` 만으로는 절단을 잡지 못한다 — 벌크 원본 대조가 필요하다.

### 4.7 `cmd_ingest`

- `with PITStore(args.store)` — 없는 경로면 새 스토어를 만든다(적재 명령이라 맞다). 프로바이더 분기. `choices` 가 막으므로
  마지막 `SystemExit` 은 도달하지 않는다.

### 4.8 `_ingest_csv`

1. `--csv`·`--kind` 둘 다 필요(`SystemExit`).
2. `SharadarProvider(api_key="unused")` — CSV 파서만 쓴다.
3. `--kind` → upsert 함수 매핑(`daily` 는 `upsert_prices` — DAILY 의 mcap/ev 단위 환산은 `load_csv` 가 한다, CLAUDE.md §4).
4. `_resolve_universe` 로 유니버스(있으면) → `keep` 집합.
5. 청크마다 `ticker` 열이 있으면 대문자 비교로 거르고 제외 행 수를 누적, `upsert` 반환 행 수를 누적.
- `--since`·`--tables`·`--api`·`--chunk` 는 CSV 경로에서 **조용히 무시**된다(Low).
- `sp500`·`actions` 처럼 다른 티커 열(`contraticker` 등)을 가진 벌크도 `ticker` 열만으로 거른다.
- 행 수 대조(CLAUDE.md §2: 벌크 원본 대조)는 이 함수가 하지 않는다 — 출력된 적재 행 수를 사람이 원본과 맞춰야 한다.

### 4.9 `_read_ticker_file`

- 파일 없음 → `SystemExit`.
- `.csv`: `pd.read_csv(path)` → `ticker` 열 없으면 `SystemExit` → `dropna().astype(str)`.
  - **pandas 기본 `na_values`** 가 `"NA"`, `"NAN"`, `"NULL"`, `"N/A"`, `"NaN"`, `"None"` 등을 결측으로 읽는다. 실재 티커(`NA` 같은
    이름)가 유니버스에서 조용히 빠진다. `keep_default_na=False` 또는 `dtype=str, na_filter=False` 가 필요하다(§5 신규).
- 그 외: `re.split(r"[,\s]+", text)` — 줄·쉼표·공백 모두 구분자. 텍스트 경로는 NA 변환이 없다.
- `strip().upper()` 후 집합·정렬. 비면 `SystemExit`. 테스트: `tests/factor/test_ingest_universe.py::TestTickerFile`.

### 4.10 `_resolve_universe`

- 우선순위 `--tickers` > `--tickers-file` > `--universe store` > None. `--tickers` 의 빈 항목은 걸러진다. 파이프라인 명령(`validate` 등)은
  이 함수를 쓰지 않는다(`_pipeline` 이 `--tickers-file` 만 읽는다).
- `--universe store` 인데 스토어에 티커가 없으면 적재 순서를 안내하는 `SystemExit`.

### 4.11 `_ingest_sharadar`

1. `SharadarProvider(api=args.api, chunk_size=args.chunk)` — 키는 `SHARADAR_API_KEY` → `NASDAQ_DATA_LINK_API_KEY` 순서로 환경변수에서 읽는다.
2. `tickers = _resolve_universe(store, args)`. None 이고 `api == "direct"` 면 `provider.accessible_tickers()`(최근 4분기 SF1 조회 —
   **네트워크 호출**)와 생존편향 경고.
3. **그 다음에** `if not provider.api_key: SystemExit(...)` — 키 검사가 첫 네트워크 호출 **뒤**에 있다. 키가 없으면 친절한 메시지 대신
   벤더 오류(4xx)가 먼저 난다(§5 신규). 오류 메시지는 `NASDAQ_DATA_LINK_API_KEY` 만 언급한다 — 주 키는 `SHARADAR_API_KEY` 다
   (감사 3-C, 미수정). 예외 메시지의 API 키 노출은 `sharadar.py` 쪽에서 고쳤다(감사 3-1, 수정됨(PR fix/audit-critical-high)).
4. `tables = args.tables.split(",")` — 공백·대소문자를 정규화하지 않는다. `"sf1, sep"` 은 `" sep"` 이 되어 sf1 을 다 적재한 **뒤**
   "알 수 없는 테이블"로 죽는다(부분 적재 후 실패, §5 신규 Low). 기본은 `sf1, sep, daily, tickers`(daily 가 빠지면 mcap 이 통째로
   빈다는 주석).
5. 테이블별 루프:
   - `sf1`: `fundamentals(since, tickers)` → `upsert_fundamentals`(최초 공시 우선).
   - `sep`: 청크마다 `detect_adjustment_factors(chunk)` → `rescale_prices(...)` → `upsert_prices`. 벤더의 분할·배당 소급 재조정을
     겹침 구간에서 맞춘다.
   - `daily`: `daily_metrics` → `upsert_prices`(mcap/ev 백만 달러 → 달러 환산은 프로바이더 몫).
   - `sf3`·`sf2`: 기관·내부자. 내부자 분기합은 전량을 본 뒤 한 번 집계하도록 프로바이더에서 고쳤다(감사 1-4, 수정됨(PR
     fix/audit-critical-high)). 이미 저장된 부분합은 테이블을 비우고 재적재해야 한다(CHANGELOG).
   - `actions`·`sp500`: 티커 필터 없이 `since` 만.
   - `tickers`: `tickers or store.known_tickers()` 를 200개씩. 둘 다 없으면 무필터 조회(10,000행 limit 절단 위험 — 주석이 인정한다).
6. 테이블마다 적재 행 수와 소급 재조정 행 수를 출력한다.
- 구독 해지(2026-09-14)로 이 경로는 휴면이다(CLAUDE.md "데이터 환경").

### 4.12 `_pipeline`

- §3.1 참조. `config.benchmark` 가 후보 파일에 없으면 붙인다 — 타이밍·베타 팩터가 벤치마크를 쓰기 때문이다. 벤치마크가 스토어에
  아예 없으면(복사본 스토어에 SPY 미적재) `build_context` 가 어떻게 하는지는 `store.py` 몫이다(`scripts/ensure_benchmark.py` 로 적재).
- 수정 전에는 `report` 서브파서에 `--tickers-file` 이 없어 이 함수가 `AttributeError` 로 죽었다(감사 1-5, 수정됨(PR
  fix/audit-critical-high)). TUI 는 Namespace 를 손으로 만들며 `tickers_file` 을 넣는다.

### 4.13 `cmd_validate`

1. `_pipeline`, `dates = signal_dates(signal_freq)`.
2. `fwd = forward_returns(close, horizon=21).reindex(dates)` — **D × N 세 장**을 만든다. 파이프라인은 `_forward_returns` 캐시로
   바꿨지만 CLI 는 그대로다(감사 B-4 의 `cmd_validate` 언급, 부분 수정). 1회성 명령이라 영향은 피크 RSS 뿐이다.
3. 팩터마다 `factor_panel` → `summarize_ic(rank_ic(panel, fwd), horizon=1)` — 월간 표본이라 겹침 없음(맞다).
   `analyze_quantiles(panel, fwd, 5)` → spread·mono·turnover.
4. `t` 내림차순 정렬, 출력, `--out` JSON.
- `factor_panel` 을 돌기만 하고 `ctx.clear_promote_cache()` 를 부르지 않아 분기 팩터의 승격 프레임 최대 4장이 루프 동안 남는다(Low).
- `--start/--end` 가 컨텍스트를 자르므로 IC 기간도 함께 잘린다.
- 판정 기준(`05-math-spec.md` §2: t ≥ 2, IR ≥ 0.3, 스프레드 t ≥ 3 등)은 출력하지 않고 숫자만 보여 준다.

### 4.14 `cmd_backtest`

- `pipeline.run(config, start, end)` — `select_top_k` 를 무시한다(`pipeline.py` 리뷰 §4.13). 통계와 "공식 성과 아님" 경고를 출력한다.

### 4.15 `cmd_report`

1. `_pipeline` → `run`.
2. `fwd = forward_returns(close, 21).reindex(dates)`(D × N, 감사 B-4 부분 수정) → 팩터마다 IC 요약(horizon=1) 표. 행 이름이
   `spec.label` 이라 라벨이 빈 팩터는 빈 칸이다(Low).
3. `_open_existing(args.store)` 로 **다시** 열어 `coverage()`.
4. `universe_avg = universe(config.universe).sum(axis=1).mean()` — 전 기간 평균 유니버스 크기.
5. `render_tearsheet(result, title=args.title, config_summary={종목, 리밸런싱, 비중, 비용(linear_rate × 1e4 bp), 팩터 수}, ...)`.
   - "팩터" 칸은 `len(config.factors)` — 구독 밖이라 빠진 팩터까지 센다(`resolved_factors` 와 불일치, Low).
   - `title` 은 HTML 이스케이프 없이 들어간다(감사 3-7, `report.py`, 미수정).
6. 파일 쓰기와 크기 출력.

### 4.16 `cmd_holdings`

1. `_pipeline` → `regime_scores` 또는 `scores`(공유 캐시 프레임, 읽기 전용).
2. `current_holdings(..., market_caps=mcap.iloc[-1], as_of=args.as_of)` — 마지막 날 시총(감사 1-7(e)). 밴드(`hold_multiple`)·섹터 상한·
   `ir_scale`·`view_confidence` 를 넘기지 않는다(감사 1-7(a)(b)(c), 미수정). `--as-of` 가 데이터 시작보다 이르면 최신 날짜로 감긴다
   (감사 1-8, `holdings.py`, 미수정).
3. 비면 `SystemExit`. meta 의 `name`·`sector` 를 붙인다(`hasattr(meta, "get")` 방어는 dict 라 불필요).
4. 타이밍: `level = exposure.iloc[-1]` — `--as-of` 를 무시하고 데이터 마지막 날 노출을 출력한다. 라벨이 `마켓타이밍({timing_ma_days}일)`
   이라 변동성 타깃만 켠 설정에서는 "None일"로 찍힌다. 상태 문구는 0.5 기준 이진 분류라 연속 노출(예: 0.7)을 "투자"로 보인다.
   노출은 CSV 비중에 반영하지 않는다(감사 1-7(f)). (§5 신규 Low)
5. `--current`: `ticker,weight` 열 필수, 합 > 1.5 면 퍼센트로 보고 100 으로 나눈다(휴리스틱 — 합 1.2 의 레버리지 계좌나 퍼센트 합
   1.4 같은 경계는 오판한다, Low). `rebalance_plan` → 변경분과 편도 회전율.
6. `--out` CSV. 매수 목록 CSV 를 공개 레포에 올릴지는 미결정이다(CLAUDE.md "데이터 환경").

### 4.17 `cmd_pbo`

1. `_pipeline`, `space = load_space`, `evaluate = pipeline.evaluator(config)`(패널 미리 계산, 승격 캐시 비움).
2. `calendar = close.index`, `start, end = calendar[0], calendar[-1]`.
3. `candidates = grid_params(space, grid_steps)` — 연속 축을 `grid_steps` 로 이산화. 조합마다 `evaluate(params, start, end)` 를 부른다.
   - **`train_end` 를 넘기지 않는다.** `evaluate` 는 `select_top_k>0` 이면 `train_end or start` = 데이터 첫날로 팩터를 고른다. 관측이
     없어 선택기가 전체 팩터(1/N 후퇴)를 돌려주므로, `strategy_select*.json` 의 PBO 는 "선택 전략"이 아니라 "전체 팩터 균등 합성"의
     PBO 다. 경고 없음(§5 신규, Medium).
   - 레짐 전략은 전 구간 레짐 가중(내부적으로 지연 처리)이라 의미가 맞다.
4. `trial_returns = DataFrame(columns)` → `probability_of_backtest_overfitting(trial_returns, n_blocks)`.
5. 판정 `pbo < 0.3`(직접 비교 — `PBOResult.is_overfit` 미사용, 감사 D-3). PBO 가 NaN 이면 "실패"로 찍힌다(보수적).
- 비용: 조합 수 × 전 구간 백테스트. 순차 실행이라 CLAUDE.md §6(병렬 금지)에 맞다.

### 4.18 `cmd_optimize`

- `run_walk_forward(evaluator(config), space, calendar, objective, method, n_trials_per_fold, min_train_years, embargo_days,
  train_window_years, ensemble_k)`.
- 기본 `--method bayesian --trials 24` — 범주형 공간(`space_lean.json` 3값)에서는 같은 조합을 반복 평가한다(감사 B-11, 미수정).
  운용 스크립트는 grid 3 을 쓴다.
- `--min-train-years`·`--train-window` 는 `type=float` 인데 `walkforward.py` 가 `int()` 로 자른다(감사 1-20, 미수정).
- DSR 은 이제 초과수익 기준이다(감사 1-1, 수정됨(PR fix/audit-critical-high)). 폴드 첫 리밸런싱 전 현금 문제(감사 1-3)와 노출 전환
  비용(감사 1-2)도 엔진에서 고쳤다(수정됨(PR fix/audit-critical-high)). 게시 수치는 이 수정 전에 잰 것이다(CHANGELOG).
- 메모리 상한 안에서 돌려야 한다(CLAUDE.md §6: `systemd-run --user --scope -p MemoryMax=24G ...`). CLI 자체는 상한을 걸지 않는다.

### 4.19 `_build_parser` / `main`(감사 1-5 수정)

- 수정 브랜치가 파서 구성을 `_build_parser()` 로 분리했다. `report` 에 `--tickers-file` 을 추가했다.
- 공통 인자(`--store`, `--config`, `--start`, `--end`, `--tickers-file`)를 서브파서마다 반복 정의한다 — `argparse` 의 `parents=` 로
  묶으면 누락이 구조적으로 사라진다. 지금은 AST 기반 계약 테스트(`TestCliArgsContract`)가 누락을 잡는다.
- `holdings` 의 `--as-of` 형식 검증이 없다(`pd.Timestamp` 변환 실패는 `holdings.py` 에서 난다).
- `main` 은 예외를 잡지 않는다 — 실패는 트레이스백으로 끝난다. 키 노출 경로는 프로바이더 쪽에서 막았다(감사 3-1).
- `logging.basicConfig` 는 루트 로거에 핸들러가 이미 있으면 아무 일도 하지 않는다(테스트에서 `main` 을 여러 번 불러도 무해).

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Critical | `factor/cli.py::_ingest_sharadar`(호출부) | CLI 가 잡지 않는 프로바이더 예외 메시지에 API 키가 실려 터미널·Airflow 로그에 남았다. 수정은 `sharadar.py`·`fmp.py` 쪽 | A 3-1 — 수정됨(PR fix/audit-critical-high) |
| High | `factor/cli.py::_build_parser` | `report` 서브파서에 `--tickers-file` 이 없어 `_pipeline` 이 항상 `AttributeError`. 인자 추가 + 파서 분리 + 전 서브커맨드 AST 계약 테스트 | A 1-5 — 수정됨(PR fix/audit-critical-high) |
| Medium | `factor/cli.py::cmd_holdings` | BL 시총이 `--as-of` 와 무관한 마지막 행(look-ahead), 밴드·섹터 상한·BL/MVO 파라미터 미전달, 노출 미반영 — 엔진과 다른 규칙 | A 1-7 — 미수정 |
| Medium | `factor/cli.py::cmd_pbo` | `evaluate(params, start, end)` 에 `train_end` 가 없어 `select_top_k>0` 전략은 데이터 첫날 기준으로 선택 → 관측 0 → 전체 팩터 1/N 후퇴. PBO 관문이 다른 전략을 잰다. 경고 없음. 전략이 `select_top_k>0` 이면 거부하거나 선택을 고정해야 한다 | 신규 |
| Medium | `factor/cli.py::_pipeline` | `closeunadj`·`volume` 을 싣고 탐색 내내 보유(≈2.5GB) | B-8 — 미수정 |
| Medium | `factor/cli.py::cmd_optimize`(기본값) | 기본 `bayesian 24` 가 범주형 공간에서 같은 조합을 재평가 | B-11 — 미수정 |
| Low | `factor/cli.py::cmd_validate` · `cmd_report` | 순방향 수익을 `forward_returns(...).reindex(dates)` 로 D × N 세 장 만든다. 파이프라인의 캐시(`_forward_returns`)를 쓰면 같은 값 | B-4 — 부분 수정(파이프라인만) |
| Low | `factor/cli.py::_ingest_sharadar` | 키 없음 메시지가 `NASDAQ_DATA_LINK_API_KEY` 만 말한다(주 키는 `SHARADAR_API_KEY`) | C 3-C — 미수정 |
| Low | `factor/cli.py::_ingest_sharadar` | API 키 검사가 `accessible_tickers()` 네트워크 호출 **뒤**에 있다. 키가 없으면 안내 대신 벤더 오류가 먼저 난다 | 신규 |
| Low | `factor/cli.py::_ingest_sharadar` | `--tables` 를 `split(",")` 만 하고 정규화·사전 검증을 하지 않는다. `"sf1, sep"` 은 sf1 적재 후 `" sep"` 에서 죽는다(부분 적재 후 실패) | 신규 |
| Low | `factor/cli.py::_read_ticker_file` | CSV 경로가 pandas 기본 `na_values` 로 `NA`·`NAN`·`NULL` 같은 실재 티커를 결측으로 읽고 `dropna` 로 조용히 버린다(CLAUDE.md §1). `keep_default_na=False` 필요 | 신규 |
| Low | `factor/cli.py::_open_existing` | 읽기 전용 명령도 `PITStore` 를 쓰기 모드로 연다 — airflow 소유 원본 스토어에서 `status` 도 Permission denied, 동시 실행 불가(CLAUDE.md 가 우회를 적는다) | 신규 |
| Low | `factor/cli.py::cmd_holdings` | 타이밍 출력이 `--as-of` 를 무시하고 마지막 날 노출을 보이며, 변동성 타깃만 켜면 "None일" 라벨, 0.5 기준 이진 문구가 연속 노출을 오해하게 한다 | 신규(A 1-7(f) 관련) |
| Low | `factor/cli.py::cmd_report` | "팩터" 칸이 `len(config.factors)`(구독 밖 팩터 포함), IC 표 행 이름이 `spec.label`(빈 라벨 가능). 제목 HTML 미이스케이프는 `report.py` | 신규 / A 3-7 — 미수정 |
| Low | `factor/cli.py::_ingest_csv` | `--since`·`--tables`·`--api`·`--chunk` 를 조용히 무시한다 | 신규 |
| Low | `factor/cli.py::_build_dataclass` | 타입 검증 없음(문자열 숫자·실수 일수 통과). 방어 장치를 0 으로 끈 설정도 경고 없이 로드된다(CLAUDE.md §1-b 는 사람 규율) | 신규 |
| Low | `factor/cli.py::cmd_validate` | 패널 루프 후 승격 캐시를 비우지 않아 분기 팩터 승격 프레임 최대 4장이 남는다(1회성) | 신규 |
| Low | `factor/cli.py::cmd_pbo` | `pbo < 0.3` 을 직접 비교하고 `PBOResult.is_overfit` 를 쓰지 않는다 | B D-3 — 미수정 |
| Low | `factor/cli.py::cmd_optimize` | `--min-train-years`·`--train-window` 는 float 를 받지만 `int()` 로 잘린다 | A 1-20 — 미수정 |

## 6. 테스트 커버리지

| 테스트 | 덮는 것 |
|---|---|
| `tests/factor/test_audit_fix_cli_search.py::TestCliArgsContract` | 서브커맨드 9개 전부 최소 argv 파싱, 파이프라인 명령 6개의 `tickers_file` 정의, 핸들러(와 `args` 를 받는 헬퍼)가 읽는 `args.<속성>` 이 서브파서에 모두 있는지(AST 워커), 워커가 헬퍼를 따라가는지, `report --tickers-file` |
| `tests/factor/test_production.py::TestCLI` | `factors` 카탈로그, `backtest` 종단 실행(합성 스토어), 설정 오타 거부 |
| `tests/factor/test_ingest_universe.py::TestTickerFile` | 벌크 CSV `ticker` 열, 텍스트, 중복 제거, 파일 없음·빈 파일·열 없음의 명시적 실패 |
| `tests/factor/test_shipped_configs.py` | 배포 `configs/strategy*.json`·`space*.json` 이 `load_strategy`·`load_space` 로 로드되고 팩터·공간 키가 해석되는지 |
| `tests/factor/test_tui.py` | TUI 가 `cmd_holdings`·`cmd_backtest` 에 넘기는 인자(monkeypatch) |

공백:
- `cmd_validate`·`cmd_report`·`cmd_holdings`·`cmd_pbo`·`cmd_optimize` 의 종단 실행 테스트가 없다(`report` 는 `test_production.py::TestReport`
  가 `render_tearsheet` 만 본다). 감사 1-5 같은 런타임 오류는 이제 파서 계약 테스트가 막지만, 핸들러 본문의 로직 오류는 덮지 않는다.
- `cmd_pbo` + `select_top_k` 전략(신규 지적)을 다루는 테스트가 없다.
- `_read_ticker_file` 에 `NA` 같은 티커가 있는 CSV 테스트가 없다.
- `_ingest_sharadar` 의 키 검사 순서, `--tables` 정규화를 다루는 테스트가 없다.
- `cmd_holdings --as-of` 과거 날짜에서 시총·타이밍이 그 날짜 기준인지 검사하는 테스트가 없다.
- TUI 가 손으로 만드는 `Namespace` 는 파서 계약 테스트 대상이 아니다 — 핸들러가 새 `args` 속성을 읽기 시작하면 TUI 쪽 누락은
  잡히지 않는다.
