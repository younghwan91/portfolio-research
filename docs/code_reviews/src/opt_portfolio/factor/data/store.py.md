# `src/opt_portfolio/factor/data/store.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다. 스키마·PIT 규약·벤더 사실은
`docs/factor-system/04-data-contract.md`(이하 "데이터 계약")를 따른다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진(`factor/`)의 데이터 층. DuckDB 파일 하나에 벤더 중립 테이블 8개를 두고, (1) 어댑터가 낸
  정규화 프레임을 **최초 공시 우선**으로 업서트하고, (2) 적재된 데이터를 `PanelContext` 로 조립해 팩터 DSL 에 넘긴다.
  PIT 의 두 축 중 "무엇이 언제 알려졌나(`datekey`)"를 보존하는 곳이다. 다른 축 "그 시점에만 보여 준다"는
  `dsl/context.py::PanelContext.to_daily` 가 맡는다.
- **누가 import 하는가** (`grep -rn "PITStore\|factor.data.store" src scripts tests`):
  - `src/opt_portfolio/factor/cli.py` — `cmd_status`·`cmd_ingest`(`_ingest_csv`·`_ingest_sharadar`)·`_pipeline`(`backtest`·
    `optimize`·`validate`·`report`·`holdings`·`pbo` 가 공유)·`cmd_report` 의 `coverage()`·`_resolve_universe` 의
    `known_tickers()`.
  - `src/opt_portfolio/factor/tui.py` — `coverage()` 출력.
  - `scripts/factor_lab.py`, `scripts/regime_ic.py`(`build_context`), `scripts/update_readme_performance.py`(`store.conn` 으로
    직접 SQL).
  - 테스트: `tests/factor/conftest.py`(합성 스토어), `test_production.py`, `test_store.py`, `test_split_reconciliation.py`,
    `test_holdings.py`, `test_quant_math.py`.
- **무엇을 import 하는가**: `logging`, `pathlib.Path`, `duckdb`, `pandas`, `opt_portfolio.factor.data.schema`,
  `opt_portfolio.factor.dsl.context.PanelContext`.
- **import 시 부작용**: `schema.FIELDS` 에서 컬럼 목록 6개를 계산해 모듈 상수로 고정한다.
  `FUND_FIELDS`(44)·`INSTITUTION_FIELDS`(2)·`INSIDER_FIELDS`(1)·`ESTIMATE_FIELDS`(2)·`PRICE_FIELDS`(10, `short_interest`
  포함)·`META_FIELDS`(9 + `"name"` = 10). 파일·DB 접근은 없다. **DB 부작용은 생성자에서** 일어난다(§4.2).

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `FUND_FIELDS` 외 5개 | 모듈 상수 | `list[str]` | 테이블별 수치·메타 컬럼 목록. 정렬됨. 스키마에서 파생 |
| `PITStore` | 클래스 | `(path: str \| Path = ":memory:")` | DuckDB 파일을 **항상 읽기·쓰기로** 연다. 없으면 새 파일을 만든다. 열 때마다 DDL(`CREATE TABLE IF NOT EXISTS` 8개)과 `tickers` 컬럼 보정을 실행한다. 컨텍스트 관리자(`__enter__`/`__exit__` → `close`) |
| `PITStore.upsert_fundamentals` | 메서드 | `(df: pd.DataFrame) -> int` | 필수 `ticker`·`calendardate`·`datekey`(`dimension` 없으면 `"ARQ"`). 키 `(ticker, calendardate, dimension)`. 배치 안에서는 가장 이른 `datekey` 행, 배치 사이에서는 **먼저 적재된 행**이 이긴다. 반환 = 삽입 행 수 |
| `PITStore.upsert_institutions` | 메서드 | `(df) -> int` | 키 `(ticker, calendardate)`, 필수 `datekey`. 위와 같은 규칙 |
| `PITStore.upsert_insiders` | 메서드 | `(df) -> int` | 위와 같다. 분기 합계 행의 부분합 고정 문제는 A 1-4 |
| `PITStore.upsert_estimates` | 메서드 | `(df) -> int` | 위와 같다. 호출자 0(D-1) |
| `PITStore.upsert_prices` | 메서드 | `(df) -> int` | 키 `(ticker, date)`, `datekey` 없음, `merge_fields=True`: 없는 행은 삽입, 있는 행은 들어온 비 NULL 값으로 **덮어쓴다**(`COALESCE(i, t)`). 반환 = 삽입 행 수(갱신 행은 세지 않는다). `mcap`·`ev` 는 **달러**여야 한다(어댑터가 DAILY 백만 달러를 환산) |
| `PITStore.upsert_actions` | 메서드 | `(df) -> int` | 키 `(ticker, date, action)`. 같은 키 기존 행을 지우고 새로 넣는다 → **나중 값이 이긴다**(독스트링 "최초 1건만"과 반대, A 1-19). 반환 = 배치의 중복 제거 후 행 수 |
| `PITStore.upsert_sp500` | 메서드 | `(df) -> int` | 키 `(date, action, ticker)`. 위와 같다 |
| `PITStore.upsert_tickers` | 메서드 | `(df) -> int` | 키 `ticker`, 값은 문자열 그대로. 기존 티커 행은 **절대 갱신하지 않는다** |
| `PITStore.detect_adjustment_factors` | 메서드 | `(incoming: pd.DataFrame, tol: float = 1e-4) -> dict[str, float]` | 들어온 `close` 와 저장된 `close` 가 겹치는 날짜의 비율이 티커 안에서 일정(`std ≤ tol`)하고 1 에서 `tol` 넘게 벗어나면 `{ticker: 비율}`. 겹침이 1행이어도 성립한다 |
| `PITStore.rescale_prices` | 메서드 | `(factors: dict[str, float]) -> int` | 티커마다 저장된 `close` 전체에 계수를 곱한다. 티커마다 WARNING 로그. 반환 = 갱신 행 수 |
| `PITStore.build_context` | 메서드 | `(start=None, end=None, tickers: list[str] \| None = None, benchmark: str \| None = None, price_fields: tuple[str, ...] \| None = None) -> PanelContext` | 분기 4테이블 → `quarterly`(`calendardate × ticker`, 필드별) + 소스별 공시일 프레임(`SF1`·`SF3`·`SF2`·`FMP`), `prices` → `daily`(`date × ticker`, 필드별), `tickers` → `meta`. `start`/`end` 는 가격에만 적용한다. `benchmark` 가 `close` 에 있으면 `meta["benchmark_return"]` = 일별 단순수익률 |
| `PITStore.known_tickers` | 메서드 | `() -> list[str]` | `prices ∪ fundamentals` 의 티커(정렬). **`tickers` 테이블은 포함하지 않는다** |
| `PITStore.coverage` | 메서드 | `() -> pd.DataFrame` | 분기 4테이블·`prices` 의 행 수·티커 수·최소/최대 날짜, `tickers` 행 수. `actions`·`sp500` 은 빠진다 |
| `PITStore.close` | 메서드 | `() -> None` | 연결을 닫는다 |

## 3. 데이터 흐름

### 3.1 스키마 (DDL, `PITStore._init_schema`)

| 테이블 | 컬럼 | 키(코드 규칙) | DB 제약 |
|---|---|---|---|
| `fundamentals` | `ticker VARCHAR NOT NULL`, `calendardate DATE NOT NULL`, `datekey DATE NOT NULL`, `dimension VARCHAR NOT NULL DEFAULT 'ARQ'`, SF1 44개 `DOUBLE` | `(ticker, calendardate, dimension)` | NOT NULL 만, PK·UNIQUE 없음 |
| `institutions` | 같은 키 3개 + `inst_holders`, `inst_shares` | `(ticker, calendardate)` | 〃 |
| `insiders` | 같은 키 3개 + `insider_net_shares` | `(ticker, calendardate)` | 〃 |
| `estimates` | 같은 키 3개 + `eps_est_fwd`, `eps_growth_fwd` | `(ticker, calendardate)` | 〃 (항상 0행) |
| `prices` | `ticker`, `date DATE`, `close` `closeunadj` `dividends` `ev` `high` `low` `mcap` `open` `short_interest` `volume` (`DOUBLE`) | `(ticker, date)` | 〃 |
| `tickers` | `ticker VARCHAR NOT NULL` + 메타 10개 `VARCHAR` | `ticker` | 〃 |
| `actions` | `ticker VARCHAR`(NULL 허용), `date DATE NOT NULL`, `action VARCHAR NOT NULL`, `value DOUBLE`, `name`, `contraticker` | `(ticker, date, action)` | 〃 |
| `sp500` | `date`, `action`, `ticker` (NOT NULL), `name`, `contraticker` | `(date, action, ticker)` | 〃 |

키 유일성은 **업서트 코드의 `NOT EXISTS`/`DELETE` 로만** 지켜진다. DB 는 중복을 거부하지 않는다.

### 3.2 적재 경로 (어댑터 → 테이블)

```text
SharadarProvider (직판 API / 벌크 CSV)
  ├─ fundamentals (SF1 ARQ, 달러·보고통화, datekey 복원·PIT 검증) ─▶ upsert_fundamentals ─▶ fundamentals
  ├─ prices (SEP: closeadj→close, 원시 close 제거)
  │     └─ (API 경로만) detect_adjustment_factors → rescale_prices   ※ CSV 경로(cli._ingest_csv)는 호출 안 함
  │                                                    ─▶ upsert_prices(merge) ─▶ prices(close…volume)
  ├─ daily_metrics (DAILY: marketcap→mcap, ×1e6 → 달러)  ─▶ upsert_prices(merge) ─▶ prices(mcap, ev)
  ├─ institutions (SF3A, datekey = calendardate + 45일)  ─▶ upsert_institutions ─▶ institutions
  ├─ insiders (SF2 → 청크별 (ticker, 분기) 합, datekey = 분기말 + 3일) ─▶ upsert_insiders ─▶ insiders  (A 1-4)
  ├─ actions / sp500                                      ─▶ _upsert_events (DELETE + INSERT) ─▶ actions / sp500
  └─ tickers (isdelisted→is_delisted)                     ─▶ upsert_tickers ─▶ tickers
```

`_upsert` 한 번의 단계와 **행이 줄어드는 지점**(규칙 §1):

| 단계 | 연산 | 행 감소 | 로그 |
|---|---|---|---|
| 1 | `df.copy()` 후 기본값(`dimension="ARQ"`) 채움 | 없음 | — |
| 2 | 필수 컬럼 확인 | 없음(없으면 `ValueError`) | 예외 |
| 3 | 중복 컬럼명 제거 `loc[:, ~duplicated()]` | 열만 | 없음 |
| 4 | `dropna(subset=keys + [datekey])` | **있음** | WARNING("키 결측으로 N행 제외") |
| 5 | `frame[keys + 존재하는 필드]` — 스키마 밖 컬럼(예: `reportperiod`, `lastupdated`, DAILY 의 `pe`·`pb`) 버림 | 열만 | 없음 |
| 6 | 수치 필드 `pd.to_numeric(errors="coerce")` (문자열 숫자 대응, 규칙 §4) | 값만 NaN 화 | **없음** |
| 7 | `sort_values(keys + [datekey])` → `drop_duplicates(keys, keep="first")` | **있음**(배치 내 재공시·중복) | **없음** |
| 8 | `INSERT ... WHERE NOT EXISTS` | **있음**(이미 있는 키) | INFO("N행 삽입 (M행 수신)") — 이유별 분해 없음 |
| 9 | (`merge_fields`) `UPDATE ... SET f = COALESCE(i.f, t.f)` | 없음(갱신) | **없음**, 반환값에도 안 잡힘 |

### 3.3 조립 경로 (`build_context`)

```text
fundamentals WHERE [ticker IN (...)] AND dimension = 'ARQ'   SELECT *  (B-9)
  └─ _load_quarterly → 필드별 pivot_table(index=calendardate, columns=ticker, aggfunc="first")  44장 중 비어 있지 않은 것
                    → avail = pivot_table(values=datekey, aggfunc="min")                   availability_by_source["SF1"]
institutions → 2장 + avail["SF3"];  insiders → 1장 + avail["SF2"];  estimates → 0장(빈 테이블) + 없음
prices WHERE [ticker IN] [date >= start] [date <= end]  SELECT ticker,date,<요청 필드> ORDER BY date  (B-5)
  └─ _load_prices → 필드별 pivot_table(index=date, columns=ticker, aggfunc="first")
       - 전부 NULL 인 필드는 키 자체가 빠진다 (예: DAILY 미적재 → "mcap" 없음, short_interest 항상 없음)
       - pivot_table(dropna=True) 이 필드별로 전부 NaN 인 날짜 행·티커 열을 버린다 → 필드마다 인덱스·컬럼이 다를 수 있다
tickers SELECT * (티커 필터 없음) → meta {필드: Series(index=ticker)}
calendar = daily 딕셔너리 첫 프레임(정렬 순서상 "close")의 인덱스
benchmark ∈ close.columns → meta["benchmark_return"] = close[benchmark].pct_change(fill_method=None)
PanelContext(quarterly, availability=avail["SF1"], availability_by_source, daily, meta, calendar)
```

- **모양**: 분기 프레임 ≈ 118분기 × 최대 1.7만 종목, 일별 프레임 ≈ 7,450거래일 × 최대 2.1만 종목(float64 1개 ≈ 1.25 GB, AUDIT
  §2 규모 가정). `cli._pipeline` 은 가격 필드를 `close`·`closeunadj`·`volume`·`mcap` 넷으로 줄인다.
- **단위**: `close`(수정 종가, 달러), `closeunadj`(원시 종가, 달러), `volume`(주), `mcap`·`ev`(달러 — DAILY 의 백만 달러를 어댑터가
  환산), 분기 SF1 은 보고 통화(`debt`·`cashneq` 만 USD, `schema.py` 리뷰 참조).
- **PIT**: 분기 값과 `datekey` 는 한 벤더 행에서 함께 온다(배치 내 dedup 이 행 단위). 그래서 스토어가 "값은 정정치,
  공시일은 최초치" 같은 혼합을 만들지 않는다. `start`/`end` 는 분기 테이블에 적용하지 않는다 — TTM·YoY 가 과거 분기를 필요로
  하고, `end` 이후 공시 값은 `to_daily` 가 캘린더(가격 `end` 까지)에서 잘라 노출되지 않는다. 메타는 시점 정보가 없는 현재
  스냅샷이다(`schema.py` 리뷰 §4.3).

## 4. 심층 리뷰

### 4.1 `_quarterly_fields` 와 모듈 상수

- 스키마에서 `grid == "quarterly"` 이고 `source` 가 주어진 튜플에 속하는 이름을 정렬해 돌려준다.
- `PRICE_FIELDS` 의 필터 `kind in ("price", "stock")` 때문에 FMP `short_interest` 가 섞인다(`schema.py` 리뷰). `META_FIELDS` 에는
  스키마에 없는 `"name"` 이 수동으로 붙는다 — `normalize_columns` 는 `name` 을 건드리지 않으므로 벤더 `name` 컬럼이 그대로
  들어온다.
- 복잡도: import 시 O(F).

### 4.2 `PITStore.__init__` / `close` / `__enter__` / `__exit__`

- **동작**: `duckdb.connect(self.path)` — 읽기 전용 옵션이 없다. 파일이 없으면 새로 만든다. 곧바로 `_init_schema()` 가 DDL 과
  `ALTER TABLE` 을 실행한다.
- **결과**
  1. **읽기 명령도 쓰기 잠금을 잡는다**. `opt-factor status`·`backtest`·`optimize` 가 모두 이 생성자를 거친다. DuckDB 파일은
     한 프로세스만 쓰기로 열 수 있으므로 적재 중에는 상태 확인조차 못 하고, 반대로 긴 `optimize` 가 도는 동안 적재가 막힌다.
  2. **쓸 수 없는 파일은 읽지도 못한다**. `CLAUDE.md` 데이터 환경 절이 기록한 대로 `~/data/us_micro.duckdb`(uid 50000, 644)는
     `opt-factor status` 조차 `Permission denied` 로 실패한다. 그래서 복사본 `us_micro.local.duckdb` 를 쓰는 운영 우회가 생겼다.
  3. **읽기만 해도 스키마가 바뀐다**. 옛 DB 를 `status` 로 열면 `_add_missing_columns` 가 `tickers` 에 컬럼을 추가한다.
  4. 오타 경로로 `ingest` 하면 빈 DB 가 조용히 생긴다(읽기 명령은 `cli.py::_open_existing` 이 존재 확인을 먼저 한다).
- **수정 방향**: `PITStore(path, read_only=False)` 인자를 두고 읽기 명령은 `duckdb.connect(path, read_only=True)` 로 열며, 그때는
  DDL 대신 스키마 대조만 하고 어긋나면 경고한다. §5 신규 Medium.
- **자원**: 연결 단위 `memory_limit`·`threads` 를 정하지 않는다(AUDIT IO-3).
- `__exit__` 는 예외 여부와 관계없이 `close()` 한다. 미커밋 트랜잭션이 없으므로(전부 자동 커밋) 닫을 때 잃는 것은 없다.

### 4.3 `PITStore._add_missing_columns`

- **동작**: `information_schema.columns` 에서 테이블 컬럼명을 읽고, `want` 중 없는 것만 `ALTER TABLE ... ADD COLUMN` 한다. 하나라도
  붙이면 WARNING 으로 "값은 비어 있고 재적재로도 안 채워진다"고 알린다. 붙인 이름 목록을 돌려준다.
- **엣지 케이스**: `information_schema.columns` 조회에 `table_schema` 조건이 없어, 같은 이름의 테이블이 다른 스키마(예: attach 한
  DB)에 있으면 그 컬럼까지 "있다"로 센다. 현재 코드에는 attach 가 없다. 호출은 `tickers` 한 곳뿐이라 분기·가격 테이블에 스키마
  필드가 추가되면 옛 DB 의 `fundamentals`·`prices` 에는 컬럼이 생기지 않는다. 그 경우 `_upsert` 의 `INSERT INTO fundamentals ("새필드")`
  가 Binder 오류로 **시끄럽게** 실패한다(조용한 실패는 아니다).
- **복잡도**: 메타데이터 쿼리 1회 + 누락 컬럼 수만큼 `ALTER`.

### 4.4 `PITStore._init_schema`

- **동작**: §3.1 의 8개 테이블을 `CREATE TABLE IF NOT EXISTS` 로 만들고, `tickers` 만 컬럼 보정을 한다.
- **판단**: PK·UNIQUE 제약이 없다. 키 유일성은 업서트 코드가 유일한 보증이다. 키 비교가 형변환에 의존하는 경우(예: tz 가 붙은
  `Timestamp` 를 `date` 로 넣으면 `t.date = i.date` 가 `DATE` vs `TIMESTAMP WITH TIME ZONE` 비교가 되어 오프셋만큼 어긋날 수 있다)
  `NOT EXISTS` 가 참이 되어 **중복 행이 삽입**되고, 조립 단계의 `pivot_table(aggfunc="first")` 가 그 중복을 조용히 하나로 접는다
  (AUDIT B-5 도 "업서트가 키 중복을 막으므로"를 전제로 한다). `PRIMARY KEY` 를 두면 DuckDB 가 중복을 오류로 거부한다(대신 ART
  인덱스 메모리가 든다). §5 신규 Low.
- `actions.ticker` 는 NULL 을 허용한다 — 아래 4.8 의 NULL 키 문제로 이어진다.

### 4.5 `upsert_fundamentals` / `upsert_institutions` / `upsert_insiders` / `upsert_estimates` / `upsert_prices` / `upsert_tickers`

- 모두 `_upsert` 의 얇은 래퍼다. 차이는 키·필드 목록·플래그뿐이다(표 §2).
- `upsert_estimates` 는 호출자가 없고(`fmp.py` 고아), 그런데도 `build_context` 가 매번 빈 `estimates` 테이블을 쿼리한다(D-1).
- `upsert_tickers` 는 `merge_fields=False` 라 **기존 티커 행을 영원히 갱신하지 않는다**. `_add_missing_columns` 독스트링은 "새
  컬럼이 재적재로 안 채워진다"만 경고하지만, 더 넓게는 `sector`·`is_delisted`·`relatedtickers` 의 **값 변경**도 반영되지 않는다.
  매일 통째로 새로 짓는 스토어(Airflow, 지금은 정지)에서는 무해하지만, `CLAUDE.md` 가 쓰라고 한 오래 사는 복사본
  `us_micro.local.duckdb` 에 메타를 다시 적재해도 섹터 재분류·폐지 플래그가 갱신되지 않는다. §5 신규 Low.
- `upsert_tickers` 의 dedup 은 `sort_values(["ticker"])` 단일 키 정렬이다. pandas 의 단일 컬럼 정렬 기본값(quicksort)은 안정
  정렬이 아니어서 같은 티커가 배치에 여러 번 오면 어느 행이 `keep="first"` 로 남을지 입력 순서로 정해지지 않는다. 벌크
  TICKERS 가 같은 티커를 벤더 `table`(SF1·SEP·SFP 등)별로 여러 행 싣는지는 데이터 계약에 실측이 없다(확인 필요). 여러 행이면
  `category`·`is_delisted` 가 어느 행의 값인지 보장되지 않는다. 다중 키 정렬(분기 테이블)은 pandas 가 안정적인 lexsort 를
  쓰므로 해당하지 않는다. §5 신규 Low.

### 4.6 `PITStore._upsert`

- **단계별 동작**은 §3.2 표와 같다. 추가 판단:
- **"최초 공시 우선"의 실제 의미**. 배치 안에서는 `(keys, datekey)` 정렬 후 첫 행 = 가장 이른 `datekey` 행이 이긴다. 배치
  사이에서는 `WHERE NOT EXISTS` 라 **먼저 적재된 행이 이긴다**. 나중 배치가 더 이른 `datekey` 를 가져와도 무시된다. 모듈
  독스트링("최초 datekey 의 값을 유지")과 데이터 계약 §2-2 는 앞의 의미로 읽힌다. 값과 `datekey` 는 같은 벤더 행에서 함께
  오므로 look-ahead 를 만들지는 않는다(늦은 공시일로 늦게 쓰일 뿐이라 보수적 방향). 다만 적재 순서에 따라 결과가 달라진다는 점이
  문서에 없다. §5 신규 Low(문서).
- **SF2 분기 합계**에서는 이 규칙이 결함이 된다 — 청크별 부분합 중 첫 것만 남는다(A 1-4, 재확인 ✓).
- **`merge_fields=True`(prices)**: 주석은 "기존 행의 빈 컬럼을 추가로 채운다"지만 `COALESCE(i."f", t."f")` 는 **들어온 값이
  NULL 이 아니면 기존 값을 덮어쓴다**. 가격은 PIT 버전 관리 대상이 아니라 덮어쓰기 자체는 의도에 맞을 수 있다(벤더 정정 반영,
  `rescale_prices` 와 짝을 이룬다). 그러나 (a) 주석·데이터 계약 §1("나중에 적재되는 쪽이 통째로 스킵된다"를 막는다)이 실제 동작을
  다르게 설명하고, (b) **반환값이 삽입 행만 센다**. SEP 뒤에 DAILY 를 적재하면 거의 모든 행이 갱신인데 `cli.py::_ingest_sharadar`
  는 `daily: 0행 적재`(또는 DAILY 에만 있는 날짜 행 수)를 찍는다. 갱신이 실제로 일어났는지(키가 맞았는지)를 출력으로 구분할 수
  없어 규칙 §2 의 사후 확인이 SQL 로만 가능하다. `UPDATE` 결과(`fetchone()`)를 세어 함께 로그해야 한다. §5 신규 Low.
- **값 손실 경로(로그 없음)**: `to_numeric(errors="coerce")` 가 해석 불가 문자열을 NaN 으로 바꾼다. 배치 내 `drop_duplicates` 가
  버린 행 수도 로그에 없다. 최종 INFO 로그 "N행 삽입 (M행 수신)" 의 차이가 키 결측·배치 중복·기존 키 중 무엇 때문인지 알 수 없다.
  규칙 §1("필터·조인·병합 후 행 수가 줄면 로그") 기준으로 부족하다. §5 신규 Low.
- **트랜잭션**: `INSERT` 와 `UPDATE` 는 각각 자동 커밋이다. `UPDATE` 가 실패하면 삽입분만 남는다. 재실행하면 `INSERT` 는 건너뛰고
  `UPDATE` 가 다시 적용되므로 결과는 수렴한다(멱등). `register("_incoming")`/`unregister` 가 `try/finally` 밖이라 예외 시 뷰가 연결에
  남지만, 다음 호출의 `register` 가 같은 이름을 덮으므로 무해하다.
- **동시성**: 한 연결을 한 스레드가 쓰는 전제다. DuckDB 연결 객체는 스레드 간 공유가 안전하지 않다. 현재 스레드 사용은 없다.
- **복잡도**: pandas 정렬 O(n log n), DuckDB 의 `NOT EXISTS` 는 해시 안티 조인 O(n + m)(m = 테이블 행). `merge_fields` 의 `UPDATE`
  는 들어온 행 전부를 조인해 갱신한다 — 벌크 SEP(약 4,570만 행)를 기존 스토어에 다시 넣으면 4,570만 행 갱신이 한 문장으로 돈다.

### 4.7 `PITStore._upsert_events`

- **동작**: 허용 컬럼 6개 중 있는 것만 고르고, 키 누락이면 `ValueError`. `date` 를 `date` 객체로, `value` 를 수치로(`coerce`)
  바꾼 뒤 배치 내 키 중복을 `keep="first"` 로 제거한다. 그다음 `DELETE FROM t USING _events s WHERE 키 일치` → `INSERT`.
- **문제**
  1. DELETE·INSERT 가 트랜잭션 밖이고, 의미가 "최신 우선"이다(A 1-19, 독스트링과 반대).
  2. **NULL 키를 버리지 않는다**(`_upsert` 와 달리). `actions.ticker` 는 NULL 을 허용하는데, SQL 에서 `NULL = NULL` 은 거짓이라
     `DELETE` 가 그 행을 지우지 못한다. 같은 벌크를 다시 적재할 때마다 ticker 가 NULL 인 액션 행이 **중복으로 쌓인다**. `date` 가
     NaT 이거나 `action` 이 NULL 이면 `INSERT` 가 NOT NULL 제약으로 실패하는데, 그 직전 `DELETE` 는 이미 커밋돼 같은 키의 기존 행이
     사라진다(A 1-19 의 데이터 손실 시나리오가 실제로 열리는 입력이다). `pd.to_datetime` 은 해석 불가 문자열에서 예외를 던지지만
     빈 값은 NaT 로 통과시킨다. §5 신규 Low.
  3. 배치 내 중복 제거 수와 `value` 강제 변환 손실을 로그하지 않는다.
- **반환값**: 배치 행 수(삽입 수가 아니다). `_upsert` 와 의미가 다르다.
- **복잡도**: 해시 조인 DELETE + INSERT, O(n + m).

### 4.8 `PITStore.detect_adjustment_factors`

- **동작**
  1. `incoming` 이 비었거나 `close` 가 없으면 `{}`.
  2. `ticker`·`date`·`close` 만 남기고 NaN 행을 버린다.
  3. 들어온 티커 목록과 날짜 최소·최대로 저장된 `close` 를 조회한다(플레이스홀더 바인딩, SQL 주입 경로 없음).
  4. `(ticker, date)` 로 내부 조인하고 `close_old > 0` 만 남긴다. `ratio = close_new / close_old`.
  5. 티커별로 `ratio.std(ddof=0) > tol` 이면 **건너뛴다**. 아니면 평균을 계수로, `|계수 − 1| > tol` 이면 보고한다.
- **호출자**: `cli.py::_ingest_sharadar` 의 `sep` 경로만, 청크마다 `rescale_prices(detect(...))` 후 `upsert_prices`. 순서가 맞다
  (먼저 저장 이력을 새 기준으로 맞추고, 겹치는 행은 업서트가 새 값으로 덮는다). 같은 티커의 다음 페이지는 이미 맞춘 이력과
  비교하므로 비율 1 이 되어 이중 조정이 없다.
- **실패 모드 1 — 겹침 1행이면 무조건 성립**: 겹침이 한 날짜뿐이면 `std = 0` 이라 일관성 검사가 무력하다. 데이터 계약 §5 의 일간
  증분 절차(`--since $(date -d '-3 day' +%F)`)는 벤더 `lastupdated.gte` 필터를 쓰므로, 벤더가 **과거 가격 하나를 정정**하면 그
  정정 행 하나만 들어온다. 그 행의 `새 값 / 옛 값`(예: 1.05)이 분할 계수로 오인되어 **해당 티커의 전체 이력이 1.05배로 재조정**되고,
  정정 행은 업서트로 새 값이 된다. 결과는 정정일 경계의 가짜 수익률(약 −4.8%)과, 정정일 뒤에 이미 저장된 행이 있다면 그 경계의
  두 번째 가짜 수익률이다. WARNING("수정주가 소급 재조정")이 남으므로 완전히 조용하지는 않지만, 메시지가 "벤더가 과거를 다시
  계산했습니다"라 정상 동작처럼 읽힌다. 최소 겹침 일수(예: 5)와 계수의 타당 범위(분할·배당 비율로 설명 가능한 값, 그리고 양수)를
  요구해야 한다. `close_new ≤ 0` 이 들어오면 계수가 0 이하가 되어 이력 전체를 0·음수로 만든다. §5 신규 Medium.
- **실패 모드 2 — 일관되지 않으면 아무 말 없이 건너뛴다**: `std > tol` 이면 `continue` 뿐이고 로그가 없다. 해당 티커는 재조정 없이
  업서트되어 경계에 가짜 수익률이 그대로 남는다 — 이 메서드가 막으려던 바로 그 결과가 **조용히** 일어난다(규칙 §1). 현실적인
  유발 조건은 둘이다. (a) 저가주의 반올림 잡음: 벤더 `closeadj` 가 소수 셋째 자리 정도로 반올림되면 주가 $1 근처에서 비율 잡음이
  1e-4 를 쉽게 넘는다(벤더 소수 자릿수는 확인 필요). (b) 겹침 구간 안에 새 배당락일·분할일이 있어 그 날 앞뒤로 비율이 다를 때.
  독스트링은 "판단 근거가 없으므로 보고하지 않는다"고 하지만, 고치지 않는 것과 **알리지 않는 것**은 다르다. 건너뛴 티커와 비율
  범위를 WARNING 으로 남겨야 한다. §5 신규 Medium.
- **복잡도**: 조회는 티커 IN 목록 + 날짜 범위(인덱스 없음 → 존 맵 스캔). pandas 조인 O(n), 티커별 groupby.

### 4.9 `PITStore.rescale_prices`

- **동작**: 티커마다 `UPDATE prices SET close = close * ? WHERE ticker = ? AND close IS NOT NULL` 을 실행하고, DuckDB 가 돌려주는
  갱신 행 수를 합산하고, 티커마다 WARNING 을 남긴다.
- **판단**
  - `close` 만 조정한다. 독스트링은 "`closeunadj`·`open`/`high`/`low` 는 원시값이라 재조정되지 않는다"고 단정하지만 SEP 의
  `open`/`high`/`low`/`volume` 이 분할 조정값인지는 데이터 계약에 실측이 없다(`schema.py` 리뷰, 확인 필요). `dividends` 도 손대지
  않는다(주당 금액이라 분할 시 기준이 바뀔 수 있다 — 같은 확인 대상).
  - 계수 검증이 없다(0·음수·NaN 허용, 위 4.8).
  - 티커마다 별도 `UPDATE` 이고 `prices` 에 인덱스가 없어 매번 테이블을 훑는다. 풀 히스토리 재적재처럼 수천 티커가 동시에
    재조정되면 O(티커 × 테이블 행)이다.
  - 업서트와 같은 트랜잭션이 아니다. 재조정 후 업서트가 실패해도, 재실행 시 `detect` 가 이미 맞춘 이력과 비교해 계수 1 을 내므로
    이중 조정은 일어나지 않는다(수렴).
- **실패 모드**: 예외는 DuckDB 오류뿐이다.

### 4.10 `PITStore.build_context`

- **단계별 동작**은 §3.3 과 같다. 추가 판단:
  - **벤치마크가 없으면 말하지 않는다**. `benchmark` 를 넘겼는데 `close` 에 그 티커가 없으면(유니버스 파일·`tickers` 인자에서
    빠졌거나 스토어 복사본에 SPY 가 없을 때 — `CLAUDE.md` 가 `ensure_benchmark.py` 를 따로 두는 이유) `meta["benchmark_return"]`
    없이 조용히 넘어간다. 하류에서 `library/price.py::_benchmark_series` 는 `KeyError`, `pipeline.FactorPipeline.exposure` 는 `close`
    폴백 후 `ValueError` 로 결국 실패하므로 결과가 틀리지는 않지만, 원인 지점의 경고가 없다.
  - **요청한 가격 필드가 없거나 전부 NULL 이면 키가 빠진다**. 오타 필드(`"없는필드"`)는 테스트가 "무시"를 고정한다
    (`tests/factor/test_holdings.py::...::test_unknown_field_is_ignored_not_fabricated`). `mcap` 이 비면(DAILY 미적재) `ctx.daily` 에
    `mcap` 이 없고, `pipeline.py` 의 `self.ctx.daily.get("mcap")` 은 `None` 을 받는다. `PanelContext.field("mcap")` 경로는
    `MissingDataError` 로 막히지만 `.get` 경로는 조용하다. 요청 필드 중 빠진 것을 WARNING 으로 남겨야 한다.
  - **`tickers=[]`(빈 목록)는 `tickers=None` 과 같이 전 종목을 싣는다**(`if tickers:`). 빈 유니버스를 넘긴 호출자는 의도와 정반대인
    최대 메모리 경로를 탄다. `cli.py::_read_ticker_file` 이 빈 파일을 거부하므로 CLI 에서는 막혀 있다.
  - 분기 4테이블을 `SELECT *` 로 읽고 44필드를 전부 피벗한다(B-9). 가격은 `ORDER BY date` 로 4,570만 행을 정렬한 뒤 object 티커
    열로 피벗한다(B-5).
  - `fundamentals` 필터가 `"dimension = 'ARQ'"` 리터럴이다. `schema.DEFAULT_DIMENSION` 과 두 곳에서 따로 관리된다. §5 신규 Low.
  - `availability=fund_avail` 은 SF1 공시일 프레임이다. `availability_by_source` 에 없는 소스의 분기 필드는 이 기본값으로 승격된다
    (`PanelContext._avail_for`). 현재 모든 분기 소스가 자기 프레임을 가지므로 오승격은 없다. 단 `estimates` 가 비어 있으면 `FMP`
    키가 없고, FMP 필드는 애초에 `quarterly` 딕셔너리에 없어 `MissingDataError` 가 먼저 난다.
- **실패 모드**: DuckDB 오류, 메모리 부족(피크 6~8 GB 추정, B-5).
- **복잡도**: SQL 스캔 O(행), 피벗은 필드마다 해시 groupby O(행) — 분기 최대 44회, 가격 최대 10회.

### 4.11 `PITStore._load_quarterly`

- **동작**: `_where` 로 WHERE 절을 만들고 `SELECT * ... ORDER BY ticker, calendardate` 를 `.df()` 로 받는다. 비면 `({}, None)`.
  날짜 두 열을 `to_datetime` 하고, `fields` 중 열이 있고 비 NULL 이 하나라도 있는 필드만 `pivot_table(aggfunc="first")`, 공시일은
  `aggfunc="min"`.
- **판단**: 키가 유일하므로(업서트 보증) `first`·`min` 은 실제로 값 하나를 고른다. 키가 중복된 DB 라면 필드는 "행 순서상 첫 비 NULL
  값", 공시일은 "가장 이른 datekey" 를 독립적으로 골라 **다른 행의 값과 공시일이 섞일 수 있다** — 4.4 의 PK 부재와 연결된다.
  `ORDER BY` 는 피벗 결과에 영향이 없다(정렬 비용만 든다).
- `table` 은 내부 상수만 들어오므로 f-string 보간이 안전하다.

### 4.12 `PITStore._load_prices`

- **동작**: 티커·시작·끝 조건과 바인딩 파라미터를 만들고, 요청 필드를 스키마 순서로 정해 `SELECT ticker, date, <필드>` 를
  `ORDER BY date` 로 읽는다. 필드별 `pivot_table(aggfunc="first")`, 전부 NULL 인 필드는 뺀다.
- **판단**: 필드 선택을 SQL 단계에서 하는 것은 2026-08-15 OOM 의 수정이다(주석). 날짜 파라미터는 `YYYY-MM-DD` 문자열이고 DuckDB 가
  `DATE` 로 암묵 변환한다. 피벗마다 전부 NaN 인 행·열이 빠지므로 `close` 와 `mcap` 의 인덱스·컬럼이 다를 수 있다(AUDIT B-2 의
  가드가 이 사실에 기대고 있다).

### 4.13 `PITStore._load_meta`

- **동작**: `SELECT * FROM tickers`(티커 필터 없음) → `ticker` 인덱스 → `META_FIELDS` 열마다 `Series`. 모든 값이 문자열이다
  (`is_delisted` 는 벤더 `Y`/`N`, `siccode`·`permaticker` 도 문자열).
- 4만 행대라 비용은 작다.

### 4.14 `PITStore._where`

- 정적 메서드. 티커 IN 플레이스홀더와 `extra` 문자열을 AND 로 잇는다. `extra` 는 내부 리터럴만 받는다.

### 4.15 `PITStore.known_tickers`

- **동작**: `SELECT ticker FROM prices UNION SELECT ticker FROM fundamentals ORDER BY ticker`.
- **결함**: `tickers` 테이블을 보지 않는다. 그런데 이 메서드를 쓰는 `cli.py::_resolve_universe` 의 `--universe store` 는 도움말이
  "store=스토어 tickers 테이블 사용"이고, 빈 결과일 때 "먼저 TICKERS 를 적재하세요"라고 안내한다. 데이터 계약 §4-1 의 구독 첫날
  절차는 ② TICKERS 벌크만 적재 → ③ `--universe store` 로 본 적재다. 이 순서에서 ③ 시점에는 `prices`·`fundamentals` 가 비어 있으므로
  `known_tickers()` 가 빈 목록을 내고 CLI 가 "TICKERS 를 적재하라"며 멈춘다(이미 적재했는데). 파일럿 적재(예: S&P500 500종목)가
  남은 스토어라면 더 나쁘다 — `--universe store` 가 **파일럿 종목만으로 조용히 좁혀져** 폐지 종목을 넣으려던 ③의 목적(생존편향
  제거)이 무산된다("스토어 유니버스: 500종목" 한 줄만 출력된다). 구독이 해지돼(2026-09-14) 지금은 휴면 경로이고 게시 수치는 벌크
  CSV 로 지은 스토어라 영향이 없다. §5 신규 Medium.
- `tickers` 테이블 적재(`_ingest_sharadar` 의 `tickers` 단계)도 `tickers or store.known_tickers()` 를 쓰는데, 이 용도("적재된 종목의
  메타만 받는다")에는 현재 정의가 맞다. 두 용도를 다른 메서드로 나눠야 한다.

### 4.16 `PITStore.coverage`

- **동작**: 분기 4테이블과 `prices` 의 `COUNT(*)`, `COUNT(DISTINCT ticker)`, 최소·최대 날짜, 그리고 `tickers` 행 수를 표로 낸다.
- **공백**: `actions`·`sp500` 이 빠진다. 데이터 계약 §1 의 적재 상태 표는 두 테이블의 행 수를 추적하고(`actions` 670,830,
  `sp500` 59,672), 폐지일(`actions`)이 시점별 유니버스의 근거라고 적는다. `opt-factor status` 로는 이 두 테이블의 적재 여부를 볼 수
  없다. 테스트 이름 `test_coverage_reports_all_tables` 도 실제와 어긋난다. §5 신규 Low.
- 테이블 이름·날짜 컬럼은 내부 리터럴이라 보간이 안전하다. 규칙 §2 가 말하듯 이 표만으로는 절단을 못 잡는다(종목당 행 수·벌크
  대조가 필요).

### 4.17 CSV 적재 경로와의 관계 (호출자 쪽, 참고)

- `cli.py::_ingest_csv` 는 `prices`(SEP) 벌크를 넣을 때 `detect_adjustment_factors`·`rescale_prices` 를 부르지 않는다. 벌크는
  티커마다 전체 이력을 담으므로 `merge_fields` 덮어쓰기로 이력 전체가 새 기준이 되어 대개 문제가 없다. 그러나 부분 벌크(기간을 자른
  파일)를 기존 스토어에 넣으면 경계에 가짜 수익률이 남는다. §5 신규 Low.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Medium | `src/opt_portfolio/factor/data/store.py::PITStore.detect_adjustment_factors` | 겹침이 1행이면 `std=0` 이라 어떤 비율이든 분할 계수로 받아들인다. 일간 증분(`lastupdated.gte`)이 정정된 가격 1행만 가져오면 그 정정 비율로 티커 전체 이력을 재조정해 경계에 가짜 수익률을 만든다. 계수 범위(양수, 분할·배당으로 설명 가능)와 최소 겹침 일수 검증이 없다 | 신규 |
| Medium | `src/opt_portfolio/factor/data/store.py::PITStore.detect_adjustment_factors` | 비율이 일관되지 않으면(`std > tol` — 저가주 반올림 잡음, 겹침 안의 배당락일) 로그 없이 건너뛴다. 그 티커는 재조정 없이 업서트돼 막으려던 경계 가짜 수익률이 조용히 남는다(규칙 §1) | 신규 |
| Medium | `src/opt_portfolio/factor/data/store.py::PITStore.known_tickers` | `tickers` 테이블을 보지 않는다. `--universe store`(도움말: "tickers 테이블 사용")가 데이터 계약 §4-1 ②→③ 절차에서 빈 결과로 멈추거나, 파일럿 데이터가 있으면 그 종목으로 조용히 좁혀져 생존편향 제거가 무산된다. 휴면 경로(구독 해지) | 신규 |
| Medium | `src/opt_portfolio/factor/data/store.py::PITStore.__init__` | 읽기 전용 모드가 없고 열 때마다 DDL·`ALTER` 를 실행한다. 읽기 명령이 쓰기 잠금을 잡아 적재와 동시 실행이 안 되고, 쓸 수 없는 정본 스토어(`~/data/us_micro.duckdb`)는 `status` 조차 실패하며, 읽기만으로 옛 DB 스키마가 바뀐다 | 신규 |
| High | `src/opt_portfolio/factor/data/store.py::PITStore._upsert` (`INSERT ... WHERE NOT EXISTS`) | SF2 분기 합계가 청크·페이지별 부분합으로 들어와 첫 부분합만 남는다 | A 1-4 |
| Medium | `src/opt_portfolio/factor/data/store.py::PITStore._load_prices` | object 티커 열 4,570만 행 + 필드별 `pivot_table`, 불필요한 `ORDER BY date`(피크 6~8 GB 추정) | B-5 |
| Medium | `src/opt_portfolio/factor/data/store.py::PITStore._load_quarterly` · `build_context` | 분기 테이블 `SELECT *` 와 44필드 전부 피벗 | B-9 |
| Medium | `src/opt_portfolio/factor/data/store.py::PITStore.upsert_estimates` · `build_context` | 호출자 없는 업서트, 항상 빈 `estimates` 를 매번 쿼리(FMP 고아 모듈의 연쇄) | D-1 |
| Low | `src/opt_portfolio/factor/data/store.py::PITStore._upsert_events` | DELETE·INSERT 가 트랜잭션 밖, 실제 의미는 "최신 우선"(독스트링과 반대) | A 1-19 |
| Low | `src/opt_portfolio/factor/data/store.py::PITStore._upsert_events` | NULL 키를 버리지 않는다. `actions.ticker` NULL 행은 `DELETE` 가 못 지워 재적재마다 중복이 쌓이고, NaT `date`·NULL `action` 은 `DELETE` 커밋 뒤 `INSERT` 가 NOT NULL 로 실패해 기존 행이 사라진다 | 신규 |
| Low | `src/opt_portfolio/factor/data/store.py::PITStore._upsert` (`merge_fields`) | `COALESCE(i, t)` 는 빈 칸 채우기가 아니라 덮어쓰기다(주석·데이터 계약 §1 과 다름). 반환값이 갱신 행을 세지 않아 DAILY 병합이 `0행 적재`로 출력되고 병합 성공 여부를 출력으로 확인할 수 없다(규칙 §2) | 신규 |
| Low | `src/opt_portfolio/factor/data/store.py::PITStore._upsert` | 배치 내 `drop_duplicates`·`to_numeric(errors="coerce")` 손실을 세지 않고, 최종 로그가 감소 원인(키 결측·배치 중복·기존 키)을 나누지 않는다(규칙 §1) | 신규 |
| Low | `src/opt_portfolio/factor/data/store.py::PITStore._upsert` · 모듈 독스트링 | "최초 공시 우선"은 배치 안에서만 최초 `datekey`, 배치 사이에서는 "먼저 적재된 행"이다. look-ahead 는 없지만 결과가 적재 순서에 의존한다는 사실이 문서에 없다 | 신규 |
| Low | `src/opt_portfolio/factor/data/store.py::PITStore._init_schema` | PK·UNIQUE 제약이 없어 키 유일성을 업서트 코드만 보증한다. 형변환 불일치로 생긴 중복은 `pivot_table(aggfunc="first"/"min")` 이 조용히 접고, 분기 테이블에서는 다른 행의 값과 공시일이 섞일 수 있다 | 신규 |
| Low | `src/opt_portfolio/factor/data/store.py::PITStore.upsert_tickers` | 기존 티커 행을 절대 갱신하지 않아 오래 사는 스토어(`us_micro.local.duckdb`)에서 섹터·폐지 플래그 변경이 반영되지 않는다. 단일 키 불안정 정렬이라 배치 내 같은 티커 여러 행 중 무엇이 남을지 정해지지 않는다(벌크의 티커 중복 여부는 확인 필요) | 신규 |
| Low | `src/opt_portfolio/factor/data/store.py::PITStore.coverage` | `actions`·`sp500` 을 보고하지 않는다(폐지일이 시점별 유니버스의 근거인데 `status` 로 적재 여부를 볼 수 없다) | 신규 |
| Low | `src/opt_portfolio/factor/data/store.py::PITStore.build_context` | 벤치마크 부재, 요청 가격 필드 부재·전부 NULL 을 경고 없이 넘긴다. `tickers=[]` 가 전 종목 적재로 바뀐다. `'ARQ'` 리터럴이 `schema.DEFAULT_DIMENSION` 과 따로 관리된다 | 신규 |
| Low | `src/opt_portfolio/factor/data/store.py::PITStore.rescale_prices` | 계수 검증 없음(0·음수 허용), 티커마다 인덱스 없는 전체 `UPDATE`. `open`/`high`/`low`/`volume`/`dividends` 를 원시값이라 단정하는 독스트링은 벤더 실측이 없다(확인 필요) | 신규 |
| Low | `src/opt_portfolio/factor/cli.py::_ingest_csv` (스토어 호출 측) | CSV 가격 적재는 재조정 탐지를 거치지 않는다. 기간을 자른 부분 벌크를 기존 스토어에 넣으면 경계 가짜 수익률이 남는다 | 신규 |
| Low | `src/opt_portfolio/factor/data/store.py::PITStore.__init__` | DuckDB `memory_limit`·`threads` 미지정 | IO-3 |

## 6. 테스트 커버리지

- `tests/factor/test_production.py::TestStore`
  - `test_first_filing_wins_over_restatement` — 배치 사이 "먼저 적재된 행 우선"(먼저 넣은 쪽이 더 이른 datekey 인 경우만).
  - `test_upsert_is_idempotent` — 같은 키 재적재가 0 행 삽입.
  - `test_coverage_reports_all_tables` — 이름과 달리 `fundamentals`·`prices`·`institutions` 만 확인한다.
  - `test_context_is_point_in_time`·`test_source_specific_availability`·`test_mixed_source_expression_uses_latest_availability` —
    `build_context` 의 소스별 공시일 프레임이 승격에 쓰이는지 본다.
- `tests/factor/test_store.py::TestSchemaGrowth`(5개) — `_add_missing_columns` 의 추가·경고·무변경, 새 필드 없는 행의 적재, 재적재가
  새 컬럼을 안 채우는 현 동작을 고정한다.
- `tests/factor/test_split_reconciliation.py`(9개) — 분할 탐지(겹침 1~2행), 티커 한정, 겹침 없음, `rescale_prices` 의 `close` 한정·티커
  한정, 증분 후 가짜 수익률 없음(E2E), NULL 티커 행 제외·경고.
- `tests/factor/test_holdings.py` — `build_context(price_fields=...)` 의 필드 선택, 기본값 전부, 모르는 필드 무시.
- `tests/factor/conftest.py::synth_store` — 다른 테스트들의 합성 스토어(가격·SF1·SF3·메타).
- **공백**
  - 단일 행 겹침에서 정정(분할 아님)을 계수로 오인하는 경우, 일관되지 않은 비율에서 경고가 나는지, 계수 0·음수 거부 — 없음.
    현 테스트(`test_two_for_one_split_detected`·`test_only_affected_tickers_reported`)는 오히려 겹침 1행 판정을 정상으로 고정한다.
  - `known_tickers` 가 `tickers` 테이블만 있는 스토어에서 무엇을 내는지 — 없음. `--universe store` 경로 테스트도 없다.
  - `upsert_prices` 의 `merge_fields` 덮어쓰기 의미, 반환값(갱신 미집계), SEP→DAILY 순서 병합 — 없음.
  - `upsert_actions`·`upsert_sp500` — 테스트 0(나중 값 우선, NULL 키 중복, NOT NULL 실패 시 손실).
  - `upsert_insiders` 를 청크 둘로 나눠 넣었을 때 합계가 맞는지 — 없음(A 1-4 를 잡을 테스트).
  - 읽기 전용으로 열기, 동시 연결 — 해당 기능이 없다.
  - `coverage` 가 `actions`·`sp500` 을 포함하는지 — 없음.
  - `build_context(benchmark=...)` 에서 벤치마크가 없을 때의 동작 — 없음.
