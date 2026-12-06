# `src/opt_portfolio/factor/data/fmp.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `fix/audit-critical-high`(커밋 `11fb6e1`, 감사 수정 1커밋). 이 파일과 관련 테스트는 지금 main `0f474bd` 와 내용이 같다
(`git diff 11fb6e1 0f474bd` 결과 없음). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다. 수정 브랜치가 해소한 항목은 "수정됨(PR fix/audit-critical-high)"으로
표시한다. PIT 규약은 `docs/factor-system/04-data-contract.md` §2, 벤더 함정 규칙은 `CLAUDE.md` §3·§4 를 따른다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진(`factor/`)의 데이터 수집 층. Financial Modeling Prep 에서 Sharadar 에 없는 두 가지 — 공매도 잔고(SHORT_INT_CHG
  팩터용)와 분기 EPS 컨센서스(PEG_FWD 팩터용) — 를 받는 보조 어댑터다.
- **누가 import 하는가** (`grep -rn "data.fmp\|import fmp" src scripts`): **없다.** 어떤 CLI·스크립트도 이 모듈을 쓰지 않는다(B D-1).
  CLI `ingest --provider` 선택지는 `sharadar`·`csv` 뿐이다. 연쇄로 `PITStore.upsert_estimates` 도 미참조이고, `requires=("FMP", …)` 팩터
  3개(`flow_proxy.py`·`value_price.py`)는 데이터 경로가 없어 `resolved_factors()` 에서 항상 걸러진다.
  - 테스트만 import 한다: `tests/factor/test_static_fmp_io.py`(`FMPProvider`, `TransientAPIError`), `test_audit_fix_vendor_io.py`(모듈째).
- **무엇을 import 하는가**: `logging`, `os`, `pandas`, `tenacity`. `requests` 는 `_default_get_json` 안에서 지연 import. 다른 팩터 모듈을
  import 하지 않는다(`ARCHITECTURE.md`: `data/fmp.py → (none)`).
- **import 시 부작용**: 로거 생성뿐(로거는 정의만 하고 쓰지 않는다).

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `TransientAPIError` | 예외 | `RuntimeError` 하위 | 재시도 대상: 429·5xx·연결 오류·타임아웃·JSON 해석 실패. 메시지에 쿼리스트링 없는 기본 URL 만(수정 3-1·3-2). `sharadar.TransientAPIError` 와 **다른 클래스** |
| `APIHTTPError` | 예외 | `RuntimeError` 하위 | 재시도하지 않는 4xx(429 제외), 메시지에 키 없음(수정 브랜치 추가) |
| `FMPProvider` | 클래스 | `(api_key=None, get_json=None)` | 키: 인자 → `FMP_API_KEY` → `""`. `get_json(url, params) → list \| dict` 주입 가능 |
| `FMPProvider.short_interest` | 제너레이터 | `(tickers: list[str]) -> Iterator[DataFrame]` | 티커마다 1요청, `(ticker, date, short_interest)` 프레임. `date` 는 벤더 `date` 그대로(의미 미검증 — §4.4), `short_interest` 는 주식 수(`to_numeric(coerce)`). 빈 응답·`date` 없는 응답은 건너뜀 |
| `FMPProvider.analyst_estimates` | 제너레이터 | `(tickers: list[str]) -> Iterator[DataFrame]` | 티커마다 1요청(`period=quarter`). `(ticker, calendardate, datekey, eps_growth_fwd, eps_est_fwd)`. `datekey` 는 조회일(정규화된 오늘) — 증분 수집 시작일부터만 PIT. 성장률은 연속 분기 **추정치끼리의** 변화율 |
| `FMPProvider._fetch` | 메서드 | `(url, params) -> list \| dict` | tenacity: `TransientAPIError` 만 최대 5회, 지수 대기(2배수, 상한 60초), `reraise=True` |

타임아웃 `(connect 10s, read 60s)`. 페이지네이션 없음(엔드포인트당 단일 요청). 세션 재사용 없음. 요청 간 속도 제한 없음.

## 3. 데이터 흐름

```text
tickers ─► 티커마다 순차 요청
   short_interest:    GET {_BASE}/api/v4/short-interest?symbol=T&apikey=K
   analyst_estimates: GET {_BASE}/api/v3/analyst-estimates/T?period=quarter&apikey=K
        │
        ▼ _fetch (재시도) → _default_get_json
   예외 → TransientAPIError / APIHTTPError (키 없는 메시지)
        │
        ▼ payload
   falsy([] · {} · None)         → continue (로그 없음)
   pd.DataFrame(payload)          dict 오류 본문({"Error Message": "…"})은 pandas ValueError 로 크게 실패
   빈 프레임 또는 "date" 열 없음  → continue (로그 없음)
        │
        ├─ short_interest:    {ticker, date=to_datetime, short_interest=to_numeric(coerce)} → yield
        └─ analyst_estimates: date 정렬 → eps=to_numeric(estimatedEpsAvg, coerce)
                              growth = eps.pct_change(fill_method=None)
                              eps_growth_fwd = growth.shift(−1),  eps_est_fwd = eps.shift(−1)
                              datekey = 오늘(normalize)
                              dropna(subset=eps_growth_fwd) → yield     (마지막 분기는 항상 빠짐, 로그 없음)
```

행이 줄어드는 지점: 빈 응답 티커 통째(무로그), `date` 없는 응답(무로그), 마지막 분기와 성장률 NaN 행(무로그). 규칙 §1("요청한 것보다
적게 받으면 최소한 경고") 관점에서 티커 단위 누락이 조용하다.

PIT: 공매도는 `date` 컬럼을 그대로 공개 시점으로 쓰고, 추정치는 `datekey = 조회일` 로 소급을 막는다. 어느 쪽도 `validate_pit_frame` 을 거치지
않는다.

## 4. 심층 리뷰

### 4.1 모듈 독스트링·상수

"가격·재무의 1차 소스는 Sharadar, FMP 는 공매도와 선행 EPS 성장률만"을 적는다. 어떤 경로도 이 모듈을 부르지 않는다는 사실(D-1)은 적지
않는다. `_BASE = "https://financialmodelingprep.com"`. 엔드포인트는 `/api/v4/short-interest`, `/api/v3/analyst-estimates/{ticker}` — 이 버전 경로가
지금도 유효한지는 실계정 기록이 없다(구독·실측 없음; `04-data-contract.md` 에 FMP 실측 절이 없다).

### 4.2 예외 클래스

`TransientAPIError` 의 독스트링이 수정 브랜치에서 확장됐고 `APIHTTPError` 가 추가됐다. 두 클래스 모두 `sharadar.py` 에 같은 이름·같은 의미로
따로 정의되어 있다. 공통 모듈(예: `data/provider.py`)에 한 번 두면 호출자가 한 `except` 로 두 어댑터를 다룰 수 있다. 지금은
`test_sharadar_transient_class_is_not_retried` 가 "sharadar 의 클래스는 FMP 재시도 대상이 아니다"를 고정한다.

### 4.3 `FMPProvider.__init__`

키가 없으면 빈 문자열 — 생성은 성공하고 첫 요청이 4xx(`APIHTTPError`)로 실패한다. FMP 는 잘못된 키에 200 + `{"Error Message": …}` 를 주는
엔드포인트가 있다고 알려져 있는데, 그 경우는 4.4·4.5 의 dict 처리로 크게 실패한다.

### 4.4 `short_interest`

1. 티커마다 `_fetch(url, {"symbol": t, "apikey": key})`.
2. falsy 면 건너뜀. `pd.DataFrame(payload)` — 리스트면 레코드 프레임, 스칼라 값만 든 dict 면 pandas 가 `ValueError("If using all scalar values,
   you must pass an index")` 를 낸다(`test_vendor_error_dict_fails_loudly` 가 고정). 메시지가 벤더 오류 내용을 담지 않아 원인 파악이 어렵다.
3. 빈 프레임·`date` 없음이면 건너뜀.
4. `short_interest = to_numeric(df.get("shortInterest"), errors="coerce")`. 열이 없으면 `df.get` 이 None 을 주고, 결과 열은 전부 결측이 되거나
   예외가 난다(실행으로 확인하지 않음) — 어느 쪽이든 경고가 없다.

**PIT 의미(미검증).** 독스트링은 "FINRA 결제일 기준 격주 발표 + 약 8일 공표 지연이 있으나, 스토어는 발표일(date 컬럼) 기준으로만 노출하므로
지연이 자연 반영된다"고 적는다. 즉 `date` 가 **공표일**이라는 가정이다. 그런데 공매도 잔고 데이터는 보통 **결제일(settlement date)**
로 라벨이 붙는다. FMP 의 `date` 가 결제일이면 약 8 거래일의 look-ahead 가 생긴다(공표 전 값을 결제일부터 쓴다). 벤더 실측 없이 코드가
가정을 세웠다 — 규칙 §4("추측해서 코드를 쓰지 않는다. 불확실하면 실계정으로 확인하고 04-data-contract 에 실측을 남긴다")에 걸린다. 모듈이
고아라 지금은 잠복이지만, 연결하는 순간 SHORT_INT_CHG 팩터가 미래 정보를 쓴다.

또 이 함수가 내는 프레임은 "prices 테이블 병합용"이라고 적혀 있으나 스토어에 그런 업서트 경로가 없다(`upsert_prices` 가 `short_interest`
필드를 받는지는 `store.py` 리뷰 범위; 호출자가 없으므로 계약이 검증된 적이 없다).

복잡도: 티커 수 T 만큼 순차 HTTP. 재시도 없이도 T 초 단위. 속도 제한(FMP 요금제별 분당 호출 수)을 고려하지 않아 대량 티커에서 429 →
지수 대기에 의존한다.

### 4.5 `analyst_estimates`

1. `snapshot = Timestamp.now().normalize()` — 로컬 시간대 기준 오늘 0시(시간대 없음). 호출 1회에 하나.
2. 티커마다 요청 → falsy·빈 프레임·`date` 없음 건너뜀.
3. `date` 정렬 → `eps = to_numeric(estimatedEpsAvg, coerce)` → `growth = eps.pct_change(fill_method=None)`.
4. `eps_growth_fwd = growth.shift(−1)`: 행 t 의 값 = `eps[t+1]/eps[t] − 1`. `eps_est_fwd = eps.shift(−1)`.
5. `dropna(subset=["eps_growth_fwd"])` → yield.

**정의와 구현의 불일치.** 독스트링은 "선행 성장률 = (차기 분기 추정 EPS / 최근 **실적** EPS) − 1"이라 적지만, 구현은 `estimatedEpsAvg` 한 열의
연속 분기 비율, 곧 **추정치/추정치**다. 과거 분기 행에서도 실적(actual) 대신 그 분기의 추정 평균을 쓴다. PEG_FWD 의 분모 의미가 문서와 다르다.

**수치 문제.**

- `eps[t] = 0` 이면 `pct_change` 가 ±inf 를 내고 `dropna` 는 inf 를 지우지 않는다 — 무한 성장률이 팩터까지 간다
  (`test_zero_eps_does_not_leak_infinite_growth` 가 `xfail` 로 기록).
- 분모가 음수면 부호가 뒤집힌다(적자 축소가 "음의 성장"으로). 분모가 0 근처면 값이 폭발한다. 윈저화는 팩터 층의 몫이지만 어댑터가 경고하지 않는다.

**PIT.** `datekey = 조회일` 은 FMP 가 추정치 이력의 시점 스냅샷을 주지 않기 때문의 올바른 보수 선택이다(독스트링: 소급 백필 금지). 다만
응답에 미래 분기(`date > 오늘`)가 들어 있으면 `calendardate > datekey` 인 행이 생긴다. `validate_pit_frame` 을 부르지 않으므로 92일 허용 규칙
(`provider.validate_pit_frame`)과의 관계가 검증되지 않는다. 스토어 `estimates` 테이블이 이 행을 어떻게 다루는지는 `upsert_estimates` 가 미참조라
실제로 확인된 적이 없다.

### 4.6 `_fetch`

`sharadar._fetch` 와 같은 tenacity 설정. 첫 시도 포함 5회, 대기 2·4·8·16초(합 약 30초). `before_sleep` 로그가 없다.

### 4.7 `_default_get_json` (수정 3-1·3-2)

```text
try: resp = requests.get(url, params, timeout=(10, 60))
except RequestException: raise TransientAPIError(f"{type(exc).__name__}: {url}") from None
429·≥500 → TransientAPIError,  ≥400 → APIHTTPError(f"HTTP {code} {reason}: {url}")
resp.json() 실패 → TransientAPIError(from None)
```

`sharadar._default_get_json` 과 같은 구조다. 메시지와 트레이스백에서 `apikey` 가 사라졌다(`TestDefaultGetJsonHidesKey` 가 두 모듈을 함께
매개변수화). 남는 점도 같다: 키가 쿼리스트링으로 가므로 DEBUG 로깅에서 `urllib3` 가 키를 남길 수 있고, `InvalidURL` 같은 영구 오류도 재시도한다.
`analyst_estimates` 의 URL 은 경로에 티커가 들어가므로 예외 메시지에 티커가 남는다(비밀 아님).

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Critical | `src/opt_portfolio/factor/data/fmp.py::_default_get_json` | `raise_for_status()`·연결 오류 메시지에 `apikey` 가 남았다. 기본 URL 만 담고 `from None` 으로 체인을 끊도록 고쳤다 | A 3-1 — 수정됨(PR fix/audit-critical-high) |
| Medium | `src/opt_portfolio/factor/data/fmp.py::_default_get_json` | 연결 오류·잘린 JSON 이 재시도되지 않았다. `TransientAPIError` 로 바꿨다 | A 3-2 — 수정됨(PR fix/audit-critical-high) |
| Medium | `src/opt_portfolio/factor/data/fmp.py` (모듈 전체) | 고아 모듈 — 어떤 CLI·스크립트도 import 하지 않는다. `upsert_estimates`·FMP 의존 팩터 3개가 연쇄로 도달 불가 | B D-1 (미수정) |
| Medium | `src/opt_portfolio/factor/data/fmp.py::FMPProvider.short_interest` | `date` 를 공표일로 가정하지만 실측이 없다. 공매도 잔고의 통상 라벨인 결제일이면 약 8 거래일 look-ahead(규칙 §3·§4). 모듈이 고아라 잠복 | 신규 |
| Low | `src/opt_portfolio/factor/data/fmp.py::FMPProvider.analyst_estimates` | 독스트링은 "차기 추정 / 최근 실적"인데 구현은 추정치끼리의 연속 분기 비율. EPS 0 이면 inf 가 `dropna` 를 통과(테스트 `xfail` 로만 기록), 음수 분모는 부호 반전 | 신규 |
| Low | `src/opt_portfolio/factor/data/fmp.py::FMPProvider.analyst_estimates` · `short_interest` | `validate_pit_frame` 을 부르지 않는다 — 미래 분기 행(`calendardate > datekey`)과 공매도 `date` 의 PIT 성질이 검증되지 않는다 | 신규 |
| Low | `src/opt_portfolio/factor/data/fmp.py::FMPProvider.short_interest` · `analyst_estimates` | 빈 응답·`date` 없는 응답의 티커를 로그 없이 건너뛰고, 벤더 오류 dict 는 내용 없는 pandas `ValueError` 로 실패한다(규칙 §1) | 신규 |
| Low | `src/opt_portfolio/factor/data/fmp.py` | 엔드포인트 버전(`/api/v3`·`/api/v4`)과 응답 스키마의 실계정 기록이 `04-data-contract.md` 에 없다. 순차 요청에 속도 제한·세션이 없다 | 신규 |
| Low | `src/opt_portfolio/factor/data/fmp.py` · `sharadar.py` | 같은 이름의 예외 클래스를 모듈마다 따로 정의 | 신규(`sharadar.py` 리뷰에서 집계) |

## 6. 테스트 커버리지

- `tests/factor/test_static_fmp_io.py`
  - `TestShortInterest` — 정상 페이로드 형 변환, 빈 페이로드(`[]`·`{}`·None) 건너뜀, `date` 없음 건너뜀, 티커당 1요청·빈 응답 제외, 비숫자
    → NaN, 벤더 오류 dict 는 `ValueError`, 빈 티커 목록은 요청 0.
  - `TestAnalystEstimates` — 정렬 안 된 분기에서 선행 성장률·추정 EPS, 요청 URL·파라미터, `datekey` 정규화·단일값, 단일 분기면 빈 프레임,
    빈 페이로드 건너뜀, EPS 0 의 inf 누출(`xfail(strict=False)` — 현재 결함을 기록).
  - `TestRetryAndConstruction` — 일시 오류 재시도, 5회 후 포기, sharadar 의 예외 클래스는 비재시도, 환경변수 키, `_default_get_json` 의 일시 오류 분류.
- `tests/factor/test_audit_fix_vendor_io.py::TestDefaultGetJsonHidesKey` — sharadar 와 함께 매개변수화: 연결 오류·타임아웃·HTTP 오류
  메시지에 키 없음, 4xx 비재시도, 잘린 JSON 일시 오류, 성공 페이로드(3-1·3-2 고정).
- **공백**
  - `shortInterest` 열이 없는 응답의 거동 테스트 없음(`df.get` 이 None).
  - 공매도 `date` 의 PIT 의미를 고정하는 테스트·픽스처 없음(실응답 녹화 없음).
  - 음수 EPS 분모, 미래 분기 행의 `calendardate > datekey` 테스트 없음.
  - 스토어 적재(`upsert_estimates`)까지 잇는 통합 테스트 없음 — 호출 경로 자체가 없다.
