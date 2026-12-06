# `src/opt_portfolio/factor/data/sharadar.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `fix/audit-critical-high`(커밋 `11fb6e1`, 감사 수정 1커밋). 이 파일과 관련 테스트는 지금 main `0f474bd` 와 내용이 같다
(`git diff 11fb6e1 0f474bd` 결과 없음). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다. 수정 브랜치가 해소한 항목은 "수정됨(PR fix/audit-critical-high)"으로
표시한다. 벤더 실측·PIT 규약은 `docs/factor-system/04-data-contract.md`, 절단·벤더 함정 규칙은 `CLAUDE.md` §1·§3·§4 를 따른다.
**운영 상태**: Sharadar 구독은 2026-09-14 해지되었고 스토어는 2026-09-10 에서 멈췄다(`CLAUDE.md` 데이터 환경). API 경로는 휴면이고,
벌크 CSV 경로(`~/data/sharadar/raw/*.zip`)만 재적재에 쓸 수 있다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진(`factor/`)의 데이터 수집 층. 세 수급 경로 — 직판 REST(`api.sharadar.com`, 기본), Nasdaq Data Link
  datatables(폴백, 커서 페이지네이션), 벌크 CSV — 를 같은 표준 프레임으로 바꿔 `PITStore` 의 업서트에 넘긴다.
- **누가 import 하는가** (`grep -rn "data.sharadar" src scripts`):
  - `src/opt_portfolio/factor/cli.py::_ingest_sharadar` — `SharadarProvider(api=…, chunk_size=…)`. 유니버스가 없고 직판이면 먼저
    `accessible_tickers()` 로 유니버스를 정한다(무필터 대량 조회 차단). 테이블별로 `fundamentals`·`prices`·`daily_metrics`·
    `institutions`·`insiders`·`actions`·`sp500`·`tickers` 를 부르고 `--since` 를 그대로 넘긴다. 키 존재 검사가 `accessible_tickers()`
    호출 **뒤에** 있어 키가 없으면 빈 키로 요청부터 나간다(cli 쪽 순서 문제).
  - `src/opt_portfolio/factor/cli.py::_ingest_csv` — `SharadarProvider(api_key="unused").load_csv(path, kind)`. 유니버스로 거르는 것은
    어댑터 출력 뒤에서 한다.
  - `scripts/record_sharadar_fixtures.py` — `_DIRECT_TABLES`, `_DIRECT_URL`, `_default_get_json`(실응답 픽스처 녹화).
  - 테스트: `tests/factor/test_static_sharadar_io.py`, `test_audit_fix_vendor_io.py`, `test_vendor_contract.py`, `test_bulk_csv_readers.py`,
    `test_production.py::TestProviderAdapters`·`TestDirectAPI`, `test_ingest_universe.py`.
- **무엇을 import 하는가**: `logging`, `os`, `pathlib.Path`, `pandas`, `tenacity`(재시도), `factor.data.provider.{normalize_columns,
  validate_pit_frame}`, `factor.data.schema.{DEFAULT_DIMENSION, FILING_LAG_13F_DAYS}`. `requests` 는 `_default_get_json` 안에서 지연 import.
- **import 시 부작용**: 로거 생성뿐. 네트워크·파일 접근 없음.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `MAX_TICKERS_PER_REQUEST` | 상수 | `= 30` | 직판 요청당 티커 상한(벤더 하드 리밋, 2026-08-11 실측: 초과 시 400) |
| `TransientAPIError` | 예외 | `RuntimeError` 하위 | 재시도 대상: 429·5xx·연결 오류·타임아웃·JSON 해석 실패. 메시지에 쿼리스트링 없는 기본 URL 만(수정 3-1·3-2) |
| `APIHTTPError` | 예외 | `RuntimeError` 하위 | 재시도하지 않는 4xx(429 제외). 메시지에 키 없음(수정 3-1) |
| `TruncatedDataError` | 예외 | `RuntimeError` 하위 | 페이지네이션이 전 구간을 못 받았다는 확신이 있을 때 — 진행하지 않는다(규칙 §1) |
| `SharadarProvider` | 클래스 | `(api_key=None, get_json=None, page_size=10_000, api="direct", chunk_size=None)` | 키 우선순위: 인자 → `SHARADAR_API_KEY` → `NASDAQ_DATA_LINK_API_KEY` → `""`. `page_size` 는 벤더 `limit`(최대 10,000 — 검증 없음). `chunk_size` 는 전 테이블 티커 청크 덮어쓰기(상한 30) |
| `.fundamentals` | 제너레이터 | `(since=None, tickers=None) -> Iterator[DataFrame]` | SF1 `dimension=ARQ`, `lastupdated.gte=since`. 표준 컬럼명, PIT 검증 후 yield. 숫자는 문자열 그대로(스토어 업서트가 `to_numeric`) |
| `.prices` | 제너레이터 | `(since=None, tickers=None)` | SEP. 원시 `close` 를 버리고 `closeadj → close`. 검증 없음 |
| `.daily_metrics` | 제너레이터 | `(since=None, tickers=None)` | DAILY. `mcap`·`ev` 를 **백만 달러 → 달러**(×1e6, `to_numeric(errors="coerce")`) |
| `.institutions` | 제너레이터 | `(since=None, tickers=None)` | SF3A, `calendardate.gte=since`. `datekey = calendardate + 45일`(13F 법정 기한), PIT 검증 |
| `.insiders` | 제너레이터 | `(since=None, tickers=None)` | SF2, `filingdate.gte=since`. 티커 그룹 단위로 원시 페이지를 모아 중복 제거 후 (ticker, 분기) 순매수 주식수 집계, `datekey = 분기말 + 3일`, 진행 중 분기 제외(수정 1-4) |
| `.actions` | 제너레이터 | `(since=None)` | ACTIONS 전량, `from = since or "1990-01-01"`(무필터 '최신 N행' 함정 회피) |
| `.sp500` | 제너레이터 | `(since=None)` | SP500 구성 이력, `from` 동일 |
| `.tickers` | 메서드 | `(tickers=None) -> DataFrame` | TICKERS 메타. 커서 없는 단일 요청 — 한도를 채우면 `TruncatedDataError`. `isdelisted → is_delisted` |
| `.accessible_tickers` | 메서드 | `() -> list[str]` | 최근 분기 SF1 이 조회되는 티커(생존편향 있음 — 유니버스 확정용 금지, 독스트링 경고) |
| `.load_csv` | 제너레이터 | `(path, kind) -> Iterator[DataFrame]` | 벌크 CSV(zip/gz 가능) 20만 행 청크. kind: fundamentals·prices·institutions·insiders·actions·sp500·tickers·daily. insiders 는 전 파일을 본 뒤 한 번 yield(수정 1-4) |

재시도·타임아웃: `_fetch` 가 `TransientAPIError` 만 최대 5회 시도, 대기 `wait_exponential(multiplier=2, max=60)`, 마지막 예외를 그대로 다시 던진다
(`reraise=True`). 요청 타임아웃 `(connect 10s, read 60s)`. 세션 재사용 없음(IO-2).

## 3. 데이터 흐름

**직판 API.**

```text
CLI 유니버스(tickers) ─► _ticker_groups(table): 청크 크기 min(chunk_size or _DIRECT_CHUNK[table], 30)
   SEP·DAILY 5, SF1·SF3A·SF2·TICKERS 30          (04-data-contract §3 표는 100·40·200 — 3-C 불일치)
   tickers 가 없으면 [None] (무필터 한 묶음)
       │
       ▼  그룹마다 _march_forward(url, {params, ticker=…}, date_col="date")
  반복(최대 500 페이지):
     query = params + api_key + format=json + limit=page_size + sort=date.asc (+ from)
     frame = _parse_direct_payload(_fetch(url, query))
     빈 프레임            → 종료
     yield frame
     date_col 없음(TICKERS) → len ≥ page_size 면 TruncatedDataError, 아니면 종료
     len < page_size       → 종료 (짧은 페이지 = 끝)
     newest = max(date)
     newest == from        → TruncatedDataError (하루 행수 > 한도, 전진 불가)
     from = newest         (경계 날짜를 다시 받는다 — 중복은 스토어/SF2 dedupe 가 처리)
  500 페이지 소진          → TruncatedDataError
       │
       ▼  _DIRECT_RENAME: SF1 date→datekey, SF2 date→filingdate, SF3A date→calendardate
테이블별 변환
   SF1   : normalize_columns → validate_pit_frame → yield
   SEP   : _drop_raw_close → normalize_columns → yield
   DAILY : normalize_columns → mcap·ev to_numeric ×1e6 → yield
   SF3A  : shrunits→inst_shares, shrholders→inst_holders, datekey=calendardate+45d → validate → yield
   SF2   : 그룹의 페이지 전부 concat → drop_duplicates(로그) → _aggregate_insiders → yield
       │
       ▼
PITStore.upsert_*  (키 결측 행 제외 + WARNING, 필드 to_numeric(coerce), 키별 최초 우선 INSERT … WHERE NOT EXISTS)
```

**NDL 폴백.** `_paginate_ndl`: 모든 티커를 쉼표로 이어 한 파라미터로 보내고(청크 없음), `qopts.per_page=page_size`,
`meta.next_cursor_id` 가 없을 때까지 반복(상한 없음, 3-3). 빈 페이지라도 커서가 있으면 계속한다.

**벌크 CSV.**

```text
pd.read_csv(path, chunksize=200_000)       (기본 na_values — "NA"·"NULL"·"nan" 등 문자열이 NaN 이 된다)
   └─ _restore_pit_column: fundamentals date→datekey, insiders date→filingdate (목적지 컬럼이 이미 있으면 그대로)
   fundamentals : dimension==ARQ 필터 → normalize → datekey<reportperiod 행 제외(WARNING; 청크의 1% 초과면 ValueError) → validate
   prices       : _drop_raw_close → normalize
   daily        : normalize → mcap·ev ×1e6
   institutions : 리네임 + date→calendardate + datekey=+45d (검증 없음)
   tickers      : normalize + isdelisted→is_delisted
   actions/sp500: 그대로
   insiders     : _load_insiders_csv — 청크별 부분합 → 끝에서 _finalize_insiders 로 한 번 합산
```

**단위·형 변환이 일어나는 곳.**

- DAILY `marketcap`/`ev`: 백만 달러 → 달러(API·CSV 양쪽). SF1 `marketcap` 은 달러라 변환하지 않는다(`CLAUDE.md` §4, AUDIT 오탐 메모).
- 직판 JSON 의 숫자 문자열: SF2 `transactionshares` 와 DAILY `mcap`·`ev` 는 어댑터에서, 나머지는 스토어 `_upsert` 의 `to_numeric(errors="coerce")`.
- `filingdate`·`calendardate`·`datekey` 는 `pd.to_datetime`(SF2·SF3A). SF1 `datekey` 는 문자열인 채 스토어로 간다.

**행이 줄어드는 지점(규칙 §1).**

| 지점 | 로그 |
|---|---|
| SF1 CSV `dimension != ARQ` 행 제외 | 없음(의도된 필터, 행 수 로그 없음) |
| SF1 CSV `datekey < reportperiod` 행 제외 | WARNING(건수·예시 3행) |
| SF2 API 페이지 경계 중복 제거 | INFO(제거 행 수) |
| SF2 `filingdate`·`ticker` 결측 행 | WARNING(건수, 수정 1-4) |
| SF2 진행 중 분기(datekey > 오늘) | WARNING(건수, 수정 1-4) |
| SF2 `transactionshares` 해석 불가 → NaN → 합에서 빠짐 | 없음 |
| DAILY `mcap`·`ev` 해석 불가 → NaN | 없음 |
| CSV 기본 `na_values` 로 NaN 이 된 티커 → 스토어가 키 결측으로 제외 | 스토어 WARNING(원인은 드러나지 않음) |
| 스토어 키별 최초 우선(경계 중복·재공시) | 없음(업서트 반환 행 수로만) |

## 4. 심층 리뷰

### 4.1 모듈 독스트링·상수

- 세 경로와 직판의 "티커 필터 유무에 따라 어느 끝을 주는지가 뒤집힌다"(필터 있음: 가장 오래된 N행, 없음: 가장 최근 N행)를 적는다.
  `CLAUDE.md` §4 와 같다.
- `_DIRECT_TABLES`: NDL 코드 → 직판 슬러그(2026-08-05 전수 200 확인).
- `_EVENT_EPOCH = "1990-01-01"`: 이벤트 테이블 무필터 요청의 필수 `from`(2026-08-11 실측).
- `_DIRECT_PAGE_COL`: TICKERS 만 None(단일 요청), 나머지 `date`.
- `_DIRECT_RENAME`·`_CSV_PIT_RENAME`: 벤더가 기준 날짜 컬럼을 `date` 로 통일한 것을 되돌린다(직판 2026-08-05, 벌크 2026-08-25 실측).
- `_DIRECT_CHUNK`: SEP·DAILY 5, 그 밖 30. `04-data-contract.md` §3 은 "SF1·SF3A 100개, SF2 40개, TICKERS 200개"라고 적어 코드와 다르다
  (3-C, 미수정). 코드 쪽이 벤더 리밋(30)을 지키므로 문서가 틀렸다.
- `_CSV_CHUNK_ROWS = 200_000`: 테스트가 청크 경계를 만들려고 바꿀 수 있게 모듈 상수로 뺐다(수정 1-4).

### 4.2 `_restore_pit_column`

`mapping` 의 원본 컬럼이 있고 목적지 컬럼이 없을 때만 리네임한다. 옛 헤더(datekey 보유)와 새 헤더(date) 모두 읽힌다. 둘 다 있으면(가상의
혼합 헤더) 원본 `date` 는 그대로 남는다. O(열 수).

### 4.3 예외 클래스 `TransientAPIError` · `APIHTTPError` · `TruncatedDataError`

- `APIHTTPError` 는 수정 브랜치에서 추가되었다. 이전에는 `resp.raise_for_status()` 의 `HTTPError` 가 `api_key=` 가 든 전체 URL 을 메시지에
  담았다(3-1).
- 세 클래스 모두 `RuntimeError` 하위다. `fmp.py` 에 같은 이름의 **다른** `TransientAPIError`·`APIHTTPError` 클래스가 있어, 호출자가 한 모듈의
  클래스로 두 어댑터의 예외를 함께 잡을 수 없다(`test_static_fmp_io.py::test_sharadar_transient_class_is_not_retried` 가 이 분리를 고정).

### 4.4 `_ticker_param`

NDL 전용. 티커 목록 전체를 쉼표로 이은 한 값. 수천 종목이면 URL 길이가 수십 KB 가 되어 서버·프록시의 URL 상한(흔히 8KB)에 걸릴 수 있다.
직판 경로처럼 청크로 나누지 않는다.

### 4.5 `SharadarProvider.__init__`

`api` 를 검증하고 키를 해석한다. 키가 없으면 빈 문자열 — 생성 시점에는 실패하지 않고 첫 요청이 401/403 으로 `APIHTTPError` 가 된다.
`page_size` 를 검증하지 않는다: 벤더 상한(10,000)보다 크게 주면 벤더가 10,000 행만 돌려주고, `len(frame) < page_size` 가 항상 참이라
`_march_forward` 가 **첫 페이지에서 정상 종료**한다. TICKERS 의 절단 검사(`len ≥ page_size`)도 같은 이유로 꺼진다. 규칙 §1 의 전형적 실패
("한도에 닿은 응답을 절단 의심으로 다루지 않음")가 설정 하나로 재현된다. 0·음수도 막지 않는다.

### 4.6 `fundamentals`

1. `params = {"dimension": "ARQ"}`, `since` 가 있으면 `lastupdated.gte`.
2. `_paginate("SF1", …)` → 페이지마다 `normalize_columns` → `validate_pit_frame` → yield.

- API 경로는 PIT 위반이 **한 행이라도** 있으면 `ValueError` 로 적재 전체가 멈춘다(`test_fundamentals_pit_violation_fails_on_api_path`).
  CSV 경로(`_csv_fundamentals`)는 1% 이하 위반을 경고와 함께 버리고 진행한다. 같은 벤더 데이터에 대해 두 경로의 정책이 다르다 — 벌크에서
  실측된 4건 같은 위반이 API 증분에 오면 증분 적재가 멈춘다(시끄러운 실패라 안전 쪽이다).
- 숫자 변환은 하지 않는다(스토어가 함).
- `lastupdated.gte` 는 재공시도 다시 받는다. 스토어가 최초 우선이라 정정은 무시된다(`CLAUDE.md` §3 의도대로).

### 4.7 `prices`

`_drop_raw_close` → `normalize_columns`. 분할·배당 재조정 탐지는 CLI 가 `store.detect_adjustment_factors` 로 한다(이 모듈 밖).
검증 없음(PIT 키가 없는 시세).

### 4.8 `daily_metrics`

`mcap`·`ev` 를 `to_numeric(errors="coerce") × 1e6`. 해석 불가 값은 NaN 이 되고 수를 세지 않는다. 나머지 DAILY 컬럼(pe, pb 등)은
문자열인 채 스토어로 간다.

### 4.9 `institutions`

`calendardate.gte` 필터, 컬럼 리네임, `datekey = to_datetime(calendardate) + 45일`, 검증. 독스트링대로 실제 13F 공시일보다 늦거나 같은
보수적 가정이다. **필터 이름 미검증**: 직판은 기준 날짜 컬럼을 `date` 로 통일했으므로(`_DIRECT_RENAME`) `calendardate.gte` 가 직판에서
동작하는지 문서(`04-data-contract.md`)에 실측이 없다. 무시되면 증분이 전량을 다시 받고(무해), 400 이면 시끄럽게 실패한다. `filingdate.gte`
(insiders)도 같다. 규칙 §4("추측해서 코드를 쓰지 않는다")에 비추어 실측 기록이 필요하다.

### 4.10 `insiders` (수정 1-4)

1. 직판이면 `_ticker_groups("SF2", tickers)`(겹치지 않는 그룹), NDL 이면 `[tickers]` 한 묶음.
2. 그룹마다 `pages = list(self._paginate("SF2", params, group))` — 그 그룹의 원시 페이지를 전부 메모리에 모은다.
3. `concat` → `drop_duplicates()`(전 열 기준). 줄었으면 INFO 로그.
4. `_aggregate_insiders(deduped)` → yield.

- 그룹이 서로 겹치지 않으므로 (ticker, 분기)는 한 그룹에만 속하고, 그룹 안에서는 전 페이지를 본 뒤 합한다 — 페이지 경계 부분합 문제가
  사라졌다(`TestInsiderApiPageBoundary`).
- **`since` 증분이 분기 중간에서 시작하면 여전히 부분합이 고정된다.** `filingdate.gte=since` 로 받은 행만 집계하므로, `since` 가 분기 중간이고
  그 분기가 이미 끝났다면(datekey ≤ 오늘) 그 분기의 합은 `since` 이후 신고만의 부분합이다. 진행 중 분기 제외(`_finalize_insiders`)는 "지금
  적재하면 나중에 확정값이 들어온다"는 전제인데, 다음 증분이 다시 `since=어제` 로 돌면 그 분기는 끝난 뒤 며칠치 신고만으로 처음 적재되고
  스토어의 최초 우선 규칙 때문에 영구히 고정된다. 예: 분기 중 매일 `--since 전일` 증분 → 분기 중에는 '진행 중'으로 제외 → 분기말 + 3일
  이후 첫 증분이 그 분기의 마지막 며칠 신고만 합해 넣는다. 구독 해지로 지금은 휴면이지만 재개하면 `insider_net_shares` 팩터(`flow_proxy.py`)가
  조용히 틀린다. 방어: `since` 가 있으면 그 분기의 시작으로 내려 받거나, 집계 대상 분기의 시작이 `since` 보다 이르면 제외·경고한다.
- `drop_duplicates()` 는 전 열이 같은 행을 지운다. 한 Form 4 안에 수량·가격·전후 보유량까지 같은 거래 줄이 둘 있으면(드물다) 진짜 거래가
  지워진다. 페이지 경계 중복만 지우려면 경계 날짜 행으로 범위를 좁히는 편이 정확하다.
- NDL 경로는 전 유니버스 SF2 를 한 번에 메모리에 모은다(수백만 행 가능).

### 4.11 `actions` · `sp500`

`{"from": since or _EVENT_EPOCH}` 를 `_paginate` 에 넘긴다. 직판에서는 `_paginate_direct` 가 그룹마다 `dict(params)` 로 복사한 뒤
`_march_forward` 가 그 복사본에서 `from` 을 `pop` 한다(호출자 dict 는 바뀌지 않는다). 티커 필터 없이 `from` + `sort=date.asc` 로 과거→최신
마칭(2026-08-11 실측으로 무필터에서도 정상). `normalize_columns` 를 거치지 않는다(벤더 컬럼명이 표준).

### 4.12 `tickers`

NDL 이면 `table=SF1` 필터(직판은 빈 결과라 넣지 않음). `_paginate("TICKERS", …)` — 직판은 날짜 커서가 없어 단일 요청이고 한도를 채우면
`TruncatedDataError`. CLI 는 200 종목씩 나눠 부르지만 어댑터는 다시 30 씩 청크한다. `isdelisted → is_delisted`. 빈 결과면 빈 프레임.

### 4.13 `accessible_tickers`

최근 4개 분기를 거꾸로 훑어(오늘 − 3q개월을 끝으로, 그 4개월 전부터) SF1 `fields=ticker,calendardate` 를 무필터 + `from` 으로 받는다. 한
분기라도 찾으면 멈춘다.

- `api="ndl"` 이어도 항상 직판 URL 을 쓴다.
- 무필터지만 `from` 이 있으므로 오래된 쪽부터 마칭한다(AUDIT 오탐 메모: 규칙에 맞음).
- 독스트링이 생존편향(폐지 종목 누락)을 경고하고, CLI 도 같은 경고를 출력한다.

### 4.14 `load_csv`

1. `readers` dict 로 kind 를 검증 — 제너레이터라 **잘못된 kind 의 `ValueError` 는 첫 반복 때** 난다(`test_unknown_csv_kind_fails_on_iteration`).
2. insiders 는 `_load_insiders_csv` 로 위임(수정 1-4). `readers["insiders"]` 람다는 kind 검증에만 쓰이는 죽은 항목이다.
3. 나머지는 청크마다 `_restore_pit_column` → reader.

- `pd.read_csv` 를 `dtype`·`keep_default_na` 없이 부른다. 기본 `na_values` 는 `"NA"`·`"N/A"`·`"NULL"`·`"NaN"`·`"nan"`·`"None"` 등을 결측으로
  읽는다. 이런 문자열이 실제 티커라면(나스닥에 `NA` 티커가 존재한 적이 있다 — 벌크 실데이터 확인 필요) 그 종목 행의 `ticker` 가 NaN 이 되어
  스토어가 "키 결측"으로 버린다. 경고는 남지만 원인이 티커 파싱이라는 사실은 드러나지 않는다.
- 청크마다 dtype 추론이 달라질 수 있다(`DtypeWarning` 류). 숫자 컬럼은 스토어가 다시 `to_numeric` 하므로 값에는 영향이 없다.

### 4.15 `_paginate`

`api` 로 분기. NDL 은 `{**params, **_ticker_param(tickers)}`.

### 4.16 `_ticker_groups`

`tickers` 가 없으면 `[None]`(무필터). 있으면 `min(chunk_size or _DIRECT_CHUNK.get(table, 30), 30)` 씩. 상한 30 은 벤더 400 을 미리 막는다
(`test_chunk_never_exceeds_vendor_limit`, `test_explicit_chunk_override_is_capped`). `chunk_size=0` 이면 `range(…, 0)` 이 `ValueError`(시끄러움).

### 4.17 `_paginate_direct`

슬러그·URL·날짜 컬럼·리네임을 정하고, 그룹마다 `query = dict(params)` + `ticker` 를 넣어 `_march_forward`, 프레임마다 리네임해 yield.
**`tickers=None` 이면 무필터 요청이 된다.** 이 경우 `from` 이 없는 테이블(SF1·SEP·DAILY·SF2·SF3A)은 벤더가 가장 최근 N 행을 주고, 첫 페이지가
가득 차도 `newest` 이후로만 전진하므로 그 이전 히스토리 전체가 오류 없이 빠진다. CLI 는 직판에서 유니버스를 강제하므로(§1) 지금 경로로는
일어나지 않지만, 라이브러리 수준의 함정이다 — 무필터 + `from` 없음이면 어댑터가 거부하는 편이 규칙 §1 에 맞다.

### 4.18 `_march_forward`

**종료 조건 분석(규칙 §1: "빈 응답"이 아니라 "기대 범위 도달"로 검사).**

| 조건 | 결과 | 판단 |
|---|---|---|
| 빈 프레임 | 정상 종료 | 첫 페이지면 "데이터 없음", 이후면 앞 페이지가 정확히 한도였고 뒤가 없음 — 둘 다 정상 |
| 날짜 컬럼 없음(TICKERS) | 한도를 채우면 `TruncatedDataError`, 아니면 종료 | 커서가 없어 확인 불가 → 절단 의심으로 처리(규칙대로) |
| `len < page_size` | 정상 종료 | 필터 있는 요청은 오래된 쪽부터 N 행이므로 짧은 페이지 = 끝. `page_size` 가 벤더 상한과 같을 때만 성립(4.5) |
| `newest == from` | `TruncatedDataError` | 하루치가 한도를 넘음 — 전진 불가를 정확히 잡는다 |
| 500 페이지 | `TruncatedDataError` | 무한루프 방지 + 절단 신호 |

- 경계 날짜를 다시 받으므로 각 페이지의 마지막 날짜 행이 다음 페이지에 다시 나온다. 시세·재무는 스토어 최초 우선으로, SF2 는
  `drop_duplicates` 로 처리한다.
- `params.pop("from")` 은 인자 dict 를 바꾼다. 호출자들이 모두 복사본을 넘기므로 지금은 안전하다.
- `TruncatedDataError` 메시지의 `params` 는 키가 없는 원래 파라미터라 키가 새지 않는다(키는 `query` 에만 넣는다).
- 복잡도: 페이지 수 P 에 대해 O(P) 요청, 페이지마다 `pd.to_datetime(frame[date_col]).max()` O(page_size).

### 4.19 `_paginate_ndl`

`while True` — 상한이 없고 커서 반복을 검사하지 않는다(3-3, 미수정). 벤더가 같은 커서를 되돌려주면 무한루프다. 응답이 dict 가 아니면
`ValueError`. 빈 페이지라도 커서가 있으면 계속(`test_empty_page_with_cursor_keeps_paging`).

### 4.20 `_fetch`

tenacity: `TransientAPIError` 만 재시도, 최대 5회, 지수 대기(2배수, 상한 60초), `reraise=True`. 첫 시도 포함 5회라 최악 대기 약 30초.
`APIHTTPError`·`ValueError`·`TruncatedDataError` 는 즉시 전파. 재시도 로그(`before_sleep`)가 없어 재시도가 일어났는지 로그로 알 수 없다.

### 4.21 `_parse_direct_payload`

리스트면 레코드 배열, dict 에 `data` 가 있으면 `columns`(dict 의 `name` 또는 문자열)와 함께 프레임. 그 밖의 dict(예: 200 으로 온 오류 본문)는
`ValueError`(타입 이름만 — 본문은 담지 않는다). `data` 가 빈 리스트면 빈 프레임 → 마칭 종료.

### 4.22 `_default_get_json` (수정 3-1·3-2)

```text
try: resp = requests.get(url, params, timeout=(10, 60))
except RequestException as exc: raise TransientAPIError(f"{type(exc).__name__}: {url}") from None
429 또는 ≥ 500 → TransientAPIError(f"HTTP {code}: {url}")
≥ 400          → APIHTTPError(f"HTTP {code} {reason}: {url}")
resp.json() 실패(ValueError) → TransientAPIError(… from None)
```

- `url` 은 쿼리스트링 없는 기본 URL, `resp.url`·예외 문자열을 쓰지 않고 `from None` 으로 원인 체인을 끊는다 — 트레이스백에 키가 남지 않는다
  (`TestDefaultGetJsonHidesKey` 6개 테스트).
- 남는 누출 경로: 키가 여전히 **쿼리스트링**으로 전송된다. `urllib3` 는 DEBUG 레벨에서 `GET /v1.0/data/sep?api_key=…` 를 로그로 남긴다. CLI 는
  INFO 로 설정하므로(`logging.basicConfig(level=INFO)`) 지금은 안 보이지만, 디버깅하려고 루트를 DEBUG 로 내리면 키가 로그에 찍힌다. 벤더가
  헤더 인증을 지원한다면 헤더로 옮기는 것이 근본 수정이다(AUDIT 3-1 본문도 같은 제안).
- `RequestException` 에는 `InvalidURL`·`MissingSchema` 같은 영구 오류도 들어 있어 5회 재시도한 뒤 실패한다(무해, 약간의 지연).
- 세션을 재사용하지 않는다(IO-2, 미수정).

### 4.23 `_drop_raw_close`

`closeadj` 와 `close` 가 함께 있으면 원시 `close` 를 버린다. 정규화가 `closeadj → close` 로 바꿀 때의 컬럼명 충돌을 미리 막는다. 수정주가를
쓰는 것이 의도이고, 원시 주가는 `closeunadj` 로 따로 온다.

### 4.24 `_csv_fundamentals`

1. `df[df.get("dimension", DEFAULT_DIMENSION) == DEFAULT_DIMENSION]` — `dimension` 컬럼이 없으면 `df.get` 이 스칼라 `"ARQ"` 를 돌려주고 비교가
   `True` 가 되어 `df[True]` → `KeyError: True`(A 1-18, 미수정). 필터 전후 행 수 로그도 없다.
2. `normalize_columns`.
3. `datekey < reportperiod` 행: 비율이 1% 초과면 `ValueError`, 아니면 WARNING(건수·예시) 후 제외. **비율은 20만 행 청크 단위**다 — 위반이
   특정 청크에 몰리면 전체로는 소수여도 멈추고, 고르게 퍼지면 전체 1% 를 넘어도 통과할 수 있다. `errors="coerce"` 로 NaT 가 된 날짜는 비교가
   False 라 위반으로 세지 않고 남는다(이후 `validate_pit_frame` 도 NaT 를 위반으로 잡지 않는다; 스토어가 키 결측으로 제외).
4. `validate_pit_frame`.

### 4.25 `_csv_daily`

`normalize_columns` 후 `mcap`·`ev` ×1e6(API 경로와 같은 환산 — `test_daily_csv_converts_marketcap_from_millions`).

### 4.26 `_csv_tickers`

`normalize_columns` + `isdelisted → is_delisted`. 이게 없으면 벌크 적재 후 폐지 여부가 전부 NULL 이 된다(독스트링).

### 4.27 `_csv_institutions`

벌크의 분기 컬럼 `date` 를 `calendardate` 로 바꾸고 `datekey = +45일`. API 경로(`institutions`)와 달리 `validate_pit_frame` 을 부르지 않는다.
`datekey` 를 계산으로 만들기 때문에 위반이 생길 수 없어 실해는 없지만, "스토어 진입 전 마지막 방어선"이라는 검증 정책이 경로마다 다르다.

### 4.28 `_aggregate_insiders` / `_insider_partial_sums` / `_finalize_insiders` / `_load_insiders_csv` (수정 1-4)

**`_insider_partial_sums(chunk)`**:

```text
filingdate = to_datetime(filingdate)                  (해석 불가 문자열은 예외 — coerce 아님)
dropped    = count(filingdate NaT 또는 ticker NaN)
calendardate = filingdate + QuarterEnd(0)             (분기말 당일은 그 분기)
transactionshares = to_numeric(coerce)                (매수 +, 매도 −; Sharadar 규약)
groupby(ticker, calendardate).sum(transactionshares)  (NaN 키 행은 groupby 가 버림, NaN 값은 합에서 빠짐)
```

- 분기 귀속이 **신고일(filingdate)** 기준이다. 거래일(transactiondate)이 분기말 직전이고 신고가 다음 분기 초면 다음 분기에 들어간다. PIT
  관점에서는 안전한 선택이다(신고 전에는 알 수 없다).
- 한 (ticker, 분기)의 `transactionshares` 가 전부 NaN 이면 pandas `sum` 의 기본(`min_count=0`) 때문에 결측이 아니라 **0** 으로 저장된다 — "순매수
  0"과 "알 수 없음"이 구분되지 않는다.

**`_finalize_insiders(parts, dropped, today)`**: 결측 행 경고 → 부분합을 다시 `groupby.sum` → `datekey = calendardate + 3일` →
`datekey > today` 인 분기 제외(경고) → `validate_pit_frame`.

- `+3일` 근거는 "Form 4 마감이 거래 후 2영업일"이지만, 분기 귀속이 이미 신고일 기준이라 분기 안의 모든 신고는 분기말 이전에 있다.
  3일은 벤더 수집 지연에 대한 여유로 읽어야 한다. 벤더가 신고를 하루 이상 늦게 싣는 경우 분기말 + 3일 직후의 적재는 마지막 신고 일부를
  놓칠 수 있다(실측 없음).
- 진행 중 분기 제외는 4.10 의 `since` 문제를 막지 못한다.

**`_aggregate_insiders(chunk, today)`**: 한 조각이 그 (ticker, 분기)의 거래를 전부 담는다는 전제로 위 둘을 잇는다. API 경로가 그룹 단위로 쓴다.

**`_load_insiders_csv(path)`**: 청크마다 부분합만 남기고 원시 행은 버린다 → 끝에서 한 번 합친다. 메모리는 부분합 크기(수십만 행)뿐이다.
벌크에는 페이지 중복이 없으므로 중복 제거를 하지 않는다. `parts` 가 비면(빈 파일) 아무것도 yield 하지 않는다(로그 없음).

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Critical | `src/opt_portfolio/factor/data/sharadar.py::_default_get_json` | HTTP·연결 오류 메시지에 `api_key` 쿼리스트링이 남았다. 기본 URL 만 담고 `from None` 으로 체인을 끊도록 고쳤다 | A 3-1 — 수정됨(PR fix/audit-critical-high) |
| Medium | `src/opt_portfolio/factor/data/sharadar.py::_default_get_json` | 연결 오류·타임아웃·잘린 JSON 이 재시도되지 않았다. `TransientAPIError` 로 바꿔 재시도 대상이 됐다 | A 3-2 — 수정됨(PR fix/audit-critical-high) |
| High | `src/opt_portfolio/factor/data/sharadar.py::insiders` · `load_csv` · `_load_insiders_csv` | SF2 분기 합계를 청크·페이지 단위로 내 스토어가 첫 부분합만 남겼다. 그룹 단위 원시 페이지 수집 + 중복 제거, CSV 는 전 파일 부분합 합산, 진행 중 분기 제외로 고쳤다 | A 1-4 — 수정됨(PR fix/audit-critical-high) |
| Medium | `src/opt_portfolio/factor/data/sharadar.py::insiders` · `_finalize_insiders` | `--since` 증분이 분기 중간에서 시작하면 이미 끝난 분기를 `since` 이후 신고만으로 집계해 넣고, 스토어 최초 우선 때문에 영구 고정된다. 진행 중 분기 제외로는 막히지 않는다(매일 증분이면 분기마다 재현). API 휴면 중이라 잠복 | 신규(A 1-4 잔여) |
| Medium | `src/opt_portfolio/factor/data/sharadar.py::SharadarProvider.__init__` · `_march_forward` | `page_size` 를 벤더 상한(10,000)으로 검증하지 않는다. 더 크게 주면 모든 페이지가 '짧은 페이지'로 보여 첫 페이지에서 조용히 종료되고, TICKERS 절단 검사도 꺼진다(규칙 §1) | 신규 |
| Low | `src/opt_portfolio/factor/data/sharadar.py::_paginate_direct` | `tickers=None` 이고 `from` 이 없는 테이블은 벤더가 최신 N행만 주는데 어댑터가 거부하지 않는다 — 이전 히스토리가 오류 없이 빠진다. CLI 만 막는다 | 신규 |
| Low | `src/opt_portfolio/factor/data/sharadar.py::load_csv` · `_load_insiders_csv` | `pd.read_csv` 기본 `na_values` 로 `"NA"`·`"NULL"` 같은 티커 문자열이 NaN 이 되어 스토어가 키 결측으로 버린다(원인이 로그에 드러나지 않음). 실데이터 해당 티커 존재 여부 확인 필요 | 신규 |
| Low | `src/opt_portfolio/factor/data/sharadar.py::_insider_partial_sums` | 해석 불가 `transactionshares` 가 NaN 으로 합에서 빠지는데 수를 세지 않고, 전부 NaN 인 그룹은 0 으로 저장된다(`min_count=0`) | 신규 |
| Low | `src/opt_portfolio/factor/data/sharadar.py::insiders` | `drop_duplicates()` 전 열 기준 — 한 신고 안의 동일한 거래 줄 둘이면 진짜 거래가 지워진다(드묾). NDL 경로는 전 유니버스 SF2 를 한 번에 메모리에 모은다 | 신규 |
| Low | `src/opt_portfolio/factor/data/sharadar.py::institutions` · `insiders` | 직판은 날짜 컬럼을 `date` 로 통일했는데 `calendardate.gte`·`filingdate.gte` 필터가 직판에서 동작하는지 실측 기록이 없다(규칙 §4) | 신규 |
| Low | `src/opt_portfolio/factor/data/sharadar.py::fundamentals` · `_csv_fundamentals` | PIT 위반 정책이 경로마다 다르다(API: 1행이면 중단, CSV: 1% 이하 제외). CSV 의 1% 판정이 20만 행 청크 단위라 전체 비율과 다르다 | 신규 |
| Low | `src/opt_portfolio/factor/data/sharadar.py::_default_get_json` | 키를 여전히 쿼리스트링으로 보낸다 — 루트 로깅을 DEBUG 로 내리면 `urllib3` 가 키가 든 경로를 남긴다. `RequestException` 의 영구 오류(`InvalidURL`)도 5회 재시도한다 | 신규 |
| Low | `src/opt_portfolio/factor/data/sharadar.py::_csv_institutions` | API 경로와 달리 `validate_pit_frame` 을 부르지 않는다(계산된 datekey 라 실해 없음, 정책 불일치) | 신규 |
| Low | `src/opt_portfolio/factor/data/sharadar.py::_ticker_param` · `accessible_tickers` | NDL 은 티커 전체를 한 쿼리 값으로 보낸다(URL 길이 상한). `accessible_tickers` 는 `api="ndl"` 이어도 직판 URL 을 쓴다 | 신규 |
| Low | `src/opt_portfolio/factor/data/sharadar.py::_fetch` | 재시도에 `before_sleep` 로그가 없어 재시도 발생 여부를 알 수 없다 | 신규 |
| Low | `src/opt_portfolio/factor/data/sharadar.py::_csv_fundamentals` | `dimension` 열 없으면 `KeyError: True` | A 1-18 (미수정) |
| Low | `src/opt_portfolio/factor/data/sharadar.py::_paginate_ndl` | 커서 페이지네이션 상한·반복 검사 없음 | A 3-3 (미수정) |
| Low | `src/opt_portfolio/factor/data/sharadar.py::_default_get_json` | 세션 미사용, 청크 순차 | B IO-2 (미수정) |
| Low | `src/opt_portfolio/factor/data/sharadar.py::_DIRECT_CHUNK` · `04-data-contract.md` §3 | 문서의 청크 크기(SF1/SF3A 100, SF2 40, TICKERS 200)와 코드(30 상한)가 다르다 | 3-C (미수정) |
| Low | `src/opt_portfolio/factor/data/sharadar.py` · `fmp.py` | 같은 이름의 예외 클래스를 모듈마다 따로 정의 — 한 클래스로 두 어댑터를 잡을 수 없다 | 신규(`fmp.py` 리뷰와 같은 건, 여기서 집계) |

## 6. 테스트 커버리지

- `tests/factor/test_audit_fix_vendor_io.py`
  - `TestDefaultGetJsonHidesKey`(sharadar·fmp 매개변수화) — 연결 오류·타임아웃이 키 없는 `TransientAPIError`, HTTP 오류 메시지에 키 없음,
    4xx 비재시도, 잘린 JSON 은 `TransientAPIError`, 성공 시 페이로드(3-1·3-2 고정).
  - `TestInsiderCsvChunkBoundary` — 청크 경계에 걸친 분기를 한 번만 합산(`_CSV_CHUNK_ROWS` 를 줄여 경계 생성).
  - `TestInsiderApiPageBoundary` — 다음 페이지에서 다시 받은 경계 행을 한 번만 셈.
  - `TestInsiderOpenQuarter` — 진행 중 분기 제외와 경고, datekey 당일부터 유지, 기본 `today` 로 현재 분기 제외.
- `tests/factor/test_static_sharadar_io.py`
  - `TestRetry` — 일시 오류 재시도 후 성공, 5회 후 포기·재발생, 비일시 오류 비재시도, 스트림 중간 일시 오류 회복.
  - `TestDefaultGetJson` — 429·5xx 일시 오류, 4xx 비재시도, 성공 시 타임아웃 인자 전달.
  - `TestParseDirectPayload` — 레코드 배열, dict 컬럼, 문자열 컬럼, 빈 data, 오류 페이로드 예외·마칭 중단.
  - `TestMarchForward` — 빈 첫 페이지, 가득 찬 페이지에서 마지막 날짜로 전진, 하루 초과 시 `TruncatedDataError`, 500 페이지 상한,
    이벤트 테이블은 항상 `from`, `since` 가 epoch 를 덮음, 청크 덮어쓰기·상한, 키 전송.
  - `TestNdlFallback` — 비 dict 거부, 빈 페이지 + 커서면 계속, meta 없으면 종료, 티커 파라미터.
  - `TestConstruction` — 알 수 없는 api 거부, 키 우선순위.
  - `TestTransforms` — DAILY 비숫자 → NaN, SF3A datekey = +45일, API SF1 PIT 위반 중단, 내부자 분기 귀속(매개변수화), 쓰레기 수량 제외,
    `_drop_raw_close`, `_restore_pit_column`, 잘못된 CSV kind 는 반복 시 실패.
- `tests/factor/test_vendor_contract.py` — DAILY 백만 → 달러, 문자열 숫자 강제 변환 후 합산, 테이블별 날짜 컬럼 복원, 요청이 항상 티커 필터,
  SEP 수정주가 우선, 티커 배치 상한, 커서 없는 테이블 절단(가득 차면 예외·짧으면 완료), 녹화 픽스처 드리프트(날짜 통일·DAILY 백만 단위·
  ARQ 평균 잔액 null), 벌크 PIT 위반(소수 제외·체계적 위반 중단).
- `tests/factor/test_bulk_csv_readers.py` — SF3A 벌크 `date` 컬럼, +45일, API 컬럼명 호환, DAILY CSV 환산, TICKERS 폐지 플래그, fundamentals·
  insiders 리네임 헤더, 옛 헤더, 리네임 없는 테이블 불변.
- `tests/factor/test_production.py::TestProviderAdapters`·`TestDirectAPI` — PIT 계약, 비표준 결산월 허용, 페이지네이션·정규화, 내부자 분기 합,
  `from` 마칭, 하루 초과·페이지 상한 예외, 티커 청크, `columns/data` 형식.
- **공백**
  - `page_size` > 벤더 상한일 때의 조용한 종료(위 Medium) 테스트 없음.
  - `since` 가 분기 중간인 SF2 증분(위 Medium) 테스트 없음.
  - 무필터 + `from` 없음 요청의 거동 테스트 없음.
  - `"NA"` 같은 티커 문자열의 CSV 파싱 테스트 없음.
  - `accessible_tickers` 를 가짜 응답으로 도는 테스트 없음(`test_ingest_universe.py` 는 티커 파일만 다룬다).
  - NDL 커서 반복(3-3) 테스트 없음.
  - `_csv_fundamentals` 의 `dimension` 열 부재(A 1-18) 테스트 없음.
  - 전부 NaN 인 `transactionshares` 그룹이 0 이 되는 거동 테스트 없음.
