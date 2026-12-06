# `src/opt_portfolio/factor/data/provider.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다. 벤더 사실은 `docs/factor-system/04-data-contract.md`
(이하 "데이터 계약")의 실측을 따른다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진(`factor/`)의 데이터 층. 벤더 어댑터(`sharadar.py`, 고아 모듈 `fmp.py`)와 스토어
  (`store.py`) 사이의 **계약 지점**이다. 모듈 독스트링이 밝히는 원칙은 "어댑터의 유일한 책임은 벤더 프레임 → 정규화
  프레임 변환이고, 팩터·스토어·파이프라인은 벤더를 모른다"이다.
- **세 가지를 정의한다**.
  1. `DataProvider` — 어댑터가 구현해야 할 메서드 모양을 적은 `Protocol`(런타임 검사 가능).
  2. `normalize_columns` — 벤더 컬럼명을 `schema.FIELDS` 의 표준 필드명으로 바꾸는 순수 함수.
  3. `validate_pit_frame` — 분기 프레임이 PIT 불변식(데이터 계약 §2-1, `CLAUDE.md` §3)을 어기면 `ValueError` 로
     적재를 세우는 "스토어 진입 전 마지막 방어선".
- **누가 import 하는가** (`grep -rn "validate_pit_frame\|normalize_columns\|DataProvider" src scripts tests`):
  - `src/opt_portfolio/factor/data/sharadar.py` — 둘 다 쓴다. `normalize_columns` 는
    `SharadarProvider.fundamentals`·`prices`·`daily_metrics`·`tickers`·`load_csv`(prices 리더)와
    `_csv_fundamentals`·`_csv_daily`·`_csv_tickers` 에서, `validate_pit_frame` 은 `SharadarProvider.fundamentals`·
    `SharadarProvider.institutions`·`_csv_fundamentals`·`_aggregate_insiders` 에서 부른다.
  - `tests/factor/test_production.py::TestProviderAdapters` — `validate_pit_frame` 을 직접 시험한다.
  - `DataProvider` 는 정의 외 참조가 0 이다(타입 주석에도 없다, AUDIT D-2). `fmp.py` 는 이 모듈을 import 하지 않는다.
- **무엇을 import 하는가**: `collections.abc.Iterator`, `typing.Protocol`·`runtime_checkable`, `pandas`,
  `opt_portfolio.factor.data.schema.FIELDS`.
- **import 시 부작용**: 없다. 모듈 상수 `_CALENDAR_SNAP_TOLERANCE = pd.Timedelta(days=92)` 를 만들 뿐이다.
  `schema` import 로 `FIELDS` 딕셔너리가 만들어지는 것은 schema 모듈의 부작용이다.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `DataProvider` | `Protocol` (`@runtime_checkable`) | 속성 `name: str`, `fundamentals(since: str \| None = None) -> Iterator[pd.DataFrame]`, `prices(since: str \| None = None) -> Iterator[pd.DataFrame]`, `tickers() -> pd.DataFrame` | 어댑터의 모양만 정한다. `fundamentals` 청크는 정규화 컬럼 + `ticker`·`calendardate`·`datekey`, `prices` 청크는 정규화 컬럼 + `ticker`·`date`. 단위·PIT 보장은 문서로만 요구하고 강제하지 않는다. 실사용 0 |
| `normalize_columns` | 함수 | `(df: pd.DataFrame, vendor: str) -> pd.DataFrame` | `vendor` 키(`"sharadar"`·`"fmp"`)로 `FIELDS[*].vendor[vendor]` 매핑을 찾아 **df 에 실제로 있는** 벤더 컬럼만 표준 이름으로 바꾼다. 표준 이름과 같은 이름의 원시 컬럼이 **리네임 원본이 아닐 때만** 먼저 버린다(USD·수정 변형 우선). 매핑되지 않은 컬럼은 그대로 둔다. 행 수는 바뀌지 않는다. 값·단위는 건드리지 않는다(DAILY 백만 달러 환산은 어댑터 몫) |
| `validate_pit_frame` | 함수 | `(df: pd.DataFrame, *, date_col: str = "calendardate") -> None` | `ticker`·`date_col`·`datekey` 컬럼이 없으면 `ValueError`. `reportperiod` 가 있으면 `datekey >= reportperiod` 를 행마다 엄격 검사하고, 없으면 `datekey >= date_col − 92일` 만 검사한다. 위반 행이 하나라도 있으면 위반 수와 예시 3행을 담은 `ValueError("PIT 계약 위반: ...")`. 반환값 없음, 프레임을 바꾸지 않는다 |

비공개 상수 `_CALENDAR_SNAP_TOLERANCE`(92일)는 `calendardate`(표준화 달력 분기말)와 실제 결산일의 최대 허용 어긋남이다.

## 3. 데이터 흐름

이 모듈은 상태가 없다. 어댑터 안의 두 지점에서 프레임이 지나간다.

```text
벤더 응답 (직판 JSON 페이지 / 벌크 CSV 청크)
  │  sharadar._parse_direct_payload · _DIRECT_RENAME · _restore_pit_column
  │  (직판·CSV 의 통일 'date' 를 datekey / filingdate / calendardate 로 되돌린다)
  ▼
normalize_columns(df, "sharadar")
  1) rename = {벤더명: 표준명}  — FIELDS 중 vendor["sharadar"] 가 df 에 있는 것만
       예: closeadj→close, debtusd→debt, cashnequsd→cashneq, marketcap→mcap, isdelisted→is_delisted
  2) targets = rename 의 값 집합
  3) collisions = df 컬럼 중 (targets 에 있고) AND (rename 의 키가 아닌 것)
       예: 원시 close(closeadj 가 있을 때), 원시 debt(debtusd 가 있을 때), 원시 cashneq
  4) df.drop(columns=collisions).rename(columns=rename)   행 수 불변, 컬럼 수는 collisions 만큼 감소
  ▼
(분기 테이블만) validate_pit_frame(frame)
  - reportperiod 있음 → bad = datekey < reportperiod        (SF1: 직판·CSV 모두 reportperiod 를 싣는다)
  - reportperiod 없음 → bad = datekey < calendardate − 92일 (SF3A: datekey = calendardate + 45일 로 합성,
                                                           SF2 집계: datekey = calendardate + 3일 로 합성 → 항상 통과)
  - bad.any() → ValueError (청크 전체 거부, 그 뒤의 청크도 제너레이터가 멈춘다)
  ▼
store.PITStore.upsert_* (키 결측 행 제거·로그, 최초 공시 우선 업서트)
```

- **단위**: 이 모듈은 값을 바꾸지 않는다. DAILY `marketcap`/`ev` 의 백만 달러 → 달러 환산은
  `SharadarProvider.daily_metrics`·`_csv_daily` 가 `normalize_columns` **뒤에** `mcap`·`ev` 이름으로 한다(규칙 §4).
  SF1 의 `marketcap` 도 `mcap` 으로 리네임되지만 분기 필드가 아니라서 `upsert_fundamentals` 가 버린다(AUDIT
  "확인했지만 결함이 아닌 것").
- **행이 줄어드는 곳**: 이 모듈 안에서는 없다. `validate_pit_frame` 은 행을 버리지 않고 청크 전체를 거부한다.
  행 제거는 `_csv_fundamentals`(위반 1% 이하일 때 위반 행을 경고와 함께 제외)와 스토어의 키 결측 제거에서 일어난다.
- **컬럼이 줄어드는 곳**: `normalize_columns` 의 collisions. 로그가 없다. 의도된 제거(원시 대신 USD·수정 변형을 쓴다)이므로
  규칙 §1 의 절단은 아니지만, 아래 §4.2 의 역방향 경우(변형이 없을 때 원시 값이 표준 이름으로 통과)는 기록되지 않는다.

## 4. 심층 리뷰

### 4.1 `DataProvider`

- **동작**: `Protocol` 이라 상속 없이 구조적으로 만족된다. `@runtime_checkable` 이므로 `isinstance(obj, DataProvider)` 가
  **속성·메서드 이름의 존재만** 검사한다(시그니처는 검사하지 않는다).
- **실제 어댑터와의 어긋남**: `SharadarProvider` 는 `name = "sharadar"` 를 갖고 `fundamentals`·`prices`·`tickers` 를 모두
  가지므로 `isinstance` 는 참이 된다. 그러나 실사용 메서드는 프로토콜보다 넓다 — `fundamentals(since, tickers)`·
  `prices(since, tickers)`·`tickers(tickers)` 에 `tickers` 인자가 붙고, `daily_metrics`·`institutions`·`insiders`·
  `actions`·`sp500`·`accessible_tickers`·`load_csv` 는 프로토콜에 없다. CLI(`cli.py::_ingest_sharadar`)는 이 넓은 인터페이스를
  직접 부른다. 결국 프로토콜은 "벤더 교체 시 어댑터만 바꾼다"는 독스트링의 약속을 정의하지 못한다. 미참조이므로(D-2)
  지우거나 실제 인터페이스로 갱신해야 한다.
- **엣지 케이스·실패 모드**: 없음(호출되지 않는다).
- **복잡도**: 해당 없음.

### 4.2 `normalize_columns`

- **단계별 동작**
  1. `FIELDS.values()` 를 돌며 `vendor in spec.vendor` 이고 `spec.vendor[vendor] in df.columns` 인 것만 모아
     `{벤더명: 표준명}` 딕셔너리를 만든다. 딕셔너리 컴프리헨션이므로 **같은 벤더명이 두 스펙에 매핑되면 나중 스펙이
     이긴다**(FIELDS 정의 순서).
  2. `targets` 는 리네임 결과 이름 집합이다.
  3. `collisions` 는 df 에 이미 있는 표준 이름 컬럼 중 리네임 원본이 아닌 것이다. 이것을 버려야 리네임 후 중복
     컬럼이 생기지 않는다(2026-08-05 실적재에서 발견된 버그의 수정).
  4. `drop` 후 `rename` 한다. 둘 다 새 프레임을 돌려주므로 입력 df 는 바뀌지 않는다.
- **정상 경우 확인**
  - SF1: `debt`(원시)·`debtusd` 공존 → `debtusd→debt` 리네임, 원시 `debt` 는 collisions 로 제거. `cashneq` 도 같다.
  - SEP: `close`(원시)·`closeadj` 공존 → `closeadj→close`, 원시 `close` 제거. 그래서 `sharadar.py::_drop_raw_close` 는
    이 함수와 기능이 겹친다(무해한 중복).
  - FMP 의 교차 매핑: `close` 스펙은 `adjClose`, `closeunadj` 스펙은 FMP `close` 를 원본으로 갖는다. df 에 `close`·
    `adjClose` 가 둘 다 있으면 rename = `{adjClose: close, close: closeunadj}` 이고, `close` 는 rename 의 키이므로 collisions
    에 들지 않는다. pandas `rename` 은 라벨마다 독립적으로 바꾸므로 맞바꿈이 정확히 일어난다.
  - TICKERS: `isdelisted→is_delisted` 가 여기서 이미 일어난다. `SharadarProvider.tickers`·`_csv_tickers` 의 추가 리네임은
    조건(`"isdelisted" in out.columns`)이 거짓이 되어 실행되지 않는다(무해한 중복).
- **엣지 케이스**
  - **USD·수정 변형이 없고 원시 컬럼만 있을 때**: 예를 들어 SF1 청크에 `debt` 는 있고 `debtusd` 가 없으면 rename 에
    `debtusd` 가 없으므로 `debt` 는 targets 에도 없다. 원시 `debt`(보고 통화)가 **표준 필드 `debt`(USD 표준화라고 정의된
    값)로 조용히 통과한다**. `cashneq`·`close`(SEP 에 `closeadj` 가 없는 옛 형식 파일)도 같다. 데이터 계약 §3 표는
    "USD 우선, `closeadj` 우선"을 약속하지만, 우선할 대상이 없을 때 대체가 일어난다는 사실은 로그에도 문서에도 없다.
    `fields=` 로 컬럼을 줄인 직판 요청이나 손으로 받아둔 옛 벌크(독스트링이 언급하는 `_restore_pit_column` 의 옛 형식)에서
    일어날 수 있다. 수정주가 자리에 비조정 종가가 들어가면 배당만큼 수익률이 빠지고, 보고 통화 부채가 들어가면 EV 가
    환율 배수만큼 틀린다(§5 신규 Medium).
  - **같은 벤더명의 이중 매핑**: `schema.py` 의 FMP 매핑에서 `opinc` 와 `ebit` 이 모두 `operatingIncome` 이다. 1단계
    컴프리헨션에서 `ebit` 이 이겨 FMP 데이터의 `opinc` 는 영원히 채워지지 않는다. FMP 경로가 고아라 잠복 결함이다
    (`schema.py` 리뷰 §5 참조).
  - 매핑된 벤더 컬럼이 df 에 하나도 없으면 `rename={}`, `collisions=[]` 로 df 의 사본을 그대로 돌려준다.
  - df 자체에 중복 컬럼명이 있으면 `drop(columns=[...])` 이 같은 이름을 전부 버린다. 스토어 쪽
    `frame.loc[:, ~frame.columns.duplicated()]` 가 2차 방어를 한다.
  - `vendor` 오타(`"Sharadar"`)는 아무 컬럼도 바꾸지 않고 조용히 통과한다. 스토어는 모르는 컬럼을 무시하므로 해당 청크의
    모든 필드가 NULL 로 적재된다. 호출자가 두 곳뿐이고 문자열 상수가 하드코딩돼 있어 현실 위험은 낮다.
- **실패 모드**: 예외를 던지지 않는다.
- **복잡도**: 스키마 필드 F(=68)개 × 컬럼 소속 검사 O(1) → O(F + C). 데이터 복사는 `drop`·`rename` 각 1회(O(행 × 열)).

### 4.3 `validate_pit_frame`

- **단계별 동작**
  1. `ticker`·`date_col`·`datekey` 가 없으면 `ValueError("PIT 계약 위반: 'X' 컬럼 누락")`. 벌크 CSV 의 PIT 컬럼명이
     `date` 로 통일된 2026-08-25 사건에서 이 검사가 적재를 세웠다(`sharadar.py` `_CSV_PIT_RENAME` 주석).
  2. `datekey = pd.to_datetime(df["datekey"])` — `errors` 기본값(`raise`)이라 해석 불가 문자열은 pandas 의 일반 파싱
     예외로 죽는다("PIT 계약 위반" 메시지가 아니다).
  3. `reportperiod` 가 있으면 `bad = datekey < reportperiod` 이고, 없으면 `bad = datekey < date_col − 92일` 이다.
  4. `bad.any()` 이면 위반 수와 `head(3)` 예시를 넣어 `ValueError`.
- **PIT 불변식과의 대응**: 데이터 계약 §2-1 "`datekey >= reportperiod`(calendardate 가 아니다)"를 그대로 구현한다.
  NKE(5월 결산)의 `datekey 2025-12-30 < calendardate 2025-12-31` 을 허용하는 근거가 `reportperiod` 분기다.
  `reportperiod` 가 없는 테이블(SF3A·SF2 집계)은 어댑터가 `datekey` 를 `calendardate + 45일`·`+3일` 로 **합성**하므로
  이 검사는 구조상 항상 통과한다. 즉 이 경로의 실효 방어 대상은 "datekey 를 실수로 앞당긴 어댑터 버그" 뿐이다.
- **엣지 케이스**
  - **NaT**: `datekey` 나 `reportperiod` 가 NaT 이면 비교가 `False` 라 통과한다. NaT `datekey` 행은 스토어
    `_upsert` 의 `dropna(subset=required)` 가 경고와 함께 버리므로 최종적으로는 기록된다. NaT `reportperiod` 행은 검사
    없이 적재된다(스토어는 `reportperiod` 를 저장하지 않는다).
  - **조기 공시 하한만 검사한다**: `datekey` 가 터무니없이 늦은 경우(예: 2099)는 막지 않는다. 늦은 쪽 오류는 PIT 를
    깨지 않고 데이터를 늦게 쓸 뿐이라 방향상 안전하다.
  - `date_col` 인자는 모든 호출자가 기본값(`calendardate`)을 쓴다.
  - 경계: 비교가 엄격 부등호(`<`)라 정확히 92일 앞선 행은 통과하고 93일부터 거부된다. 오류 메시지는 "92일 이상
    앞섬"이라 적어 경계 하루가 메시지와 어긋난다(표기 문제, 동작은 독스트링 "92일까지 허용"과 맞다).
  - **API 경로와 CSV 경로의 비대칭**: `_csv_fundamentals` 는 `datekey < reportperiod` 위반이 1% 이하이면 위반 행을
    경고와 함께 버린 뒤 이 함수를 부른다(통과한다). 직판 API 경로(`SharadarProvider.fundamentals`)는 사전 제외 없이
    이 함수를 부르므로 **같은 위반 행 하나가 그 티커 청크의 적재 전체를 세운다**. 데이터 계약은 풀 히스토리 벌크에
    위반 4건이 있음을 실측했다(`_csv_fundamentals` 독스트링, 2026-08-11). 같은 행이 API 에도 있다면 API 풀 히스토리
    적재는 해당 청크에서 실패한다. 어느 쪽이든 조용하지는 않지만(규칙 §1 위반 아님), 같은 데이터에 두 경로가 다른 판정을
    내린다.
- **실패 모드**: `ValueError` 2종(컬럼 누락, 위반 행). 호출자는 제너레이터 안에서 부르므로 예외가 CLI 까지 그대로
  올라가 그 테이블 적재가 중단된다. 그 전 청크는 이미 커밋돼 있다(스토어 업서트는 청크마다 자동 커밋, `store.py` 리뷰 참조).
- **복잡도**: O(행). `pd.to_datetime` 두 번(또는 한 번)과 벡터 비교. 청크(최대 20만 행)마다 호출된다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Medium | `src/opt_portfolio/factor/data/provider.py::normalize_columns` | USD·수정 변형(`debtusd`·`cashnequsd`·`closeadj`)이 없고 원시 컬럼(`debt`·`cashneq`·`close`)만 있으면 원시 값이 표준 필드로 **조용히** 통과한다. 표준 필드 정의("USD 표준화", "수정 종가")와 다른 값이 로그 없이 스토어에 들어간다(규칙 §1·§4). 변형이 없을 때 원시 컬럼을 버리고 경고하거나, 분기·가격 청크에 변형 컬럼이 반드시 있어야 한다고 단언해야 한다 | 신규 |
| Low | `src/opt_portfolio/factor/data/provider.py::validate_pit_frame` | NaT `datekey`·`reportperiod` 가 비교에서 `False` 로 통과한다. 해석 불가 문자열은 "PIT 계약 위반"이 아닌 pandas 일반 예외로 죽는다. NaT 수를 세어 메시지에 넣거나 `errors="coerce"` 후 NaT 를 명시적으로 다뤄야 한다 | 신규 |
| Low | `src/opt_portfolio/factor/data/provider.py::validate_pit_frame` · `src/opt_portfolio/factor/data/sharadar.py::SharadarProvider.fundamentals` | 같은 `datekey < reportperiod` 위반을 CSV 경로는 1% 이하면 제외·경고하고, API 경로는 청크 전체를 거부한다. 판정 규칙을 한곳(예: 이 모듈의 공용 함수)으로 모아야 두 경로가 같은 스토어를 만든다 | 신규 |
| Low | `src/opt_portfolio/factor/data/provider.py::DataProvider` | 참조 0. 실제 어댑터 인터페이스(`tickers` 인자, `daily_metrics`·`institutions`·`insiders`·`actions`·`sp500`)와도 어긋나 "벤더 중립 계약" 역할을 못 한다 | D-2 (보강) |
| Low | `src/opt_portfolio/factor/data/provider.py::normalize_columns` | FMP `operatingIncome` 이 `opinc`·`ebit` 두 스펙에 매핑돼 컴프리헨션에서 `ebit` 만 남는다. 근본 원인은 스키마이므로 `schema.py` 리뷰에서 센다 | 신규(`schema.py` 리뷰와 동일 건) |

## 6. 테스트 커버리지

- `tests/factor/test_production.py::TestProviderAdapters::test_pit_contract_rejects_impossible_dates` — `reportperiod`
  있는 위반 1건, 없는 경우 92일 초과 위반 1건이 `ValueError` 를 내는지 본다.
- `tests/factor/test_production.py::TestProviderAdapters::test_pit_contract_allows_nonstandard_fiscal_year` — NKE 케이스
  (`datekey < calendardate`, `datekey >= reportperiod`)가 통과하는지 본다.
- `tests/factor/test_production.py::TestProviderAdapters::test_sharadar_pagination_and_normalization` 과
  `tests/factor/test_bulk_csv_readers.py`(9개 테스트)가 `normalize_columns` 를 어댑터 경유로 간접 시험한다
  (`marketcap` 백만 달러 환산, `isdelisted` 보존, 옛·새 PIT 헤더).
- **공백**
  - `normalize_columns` 를 직접 겨냥한 단위 테스트가 없다. 특히 (a) 원시·USD 공존 시 원시 제거, (b) USD 변형 부재 시
    동작(현재는 원시 통과), (c) FMP `close`/`adjClose` 맞바꿈, (d) 벤더명 이중 매핑을 고정하는 테스트가 없다.
  - `validate_pit_frame` 의 컬럼 누락 분기, NaT 행, 해석 불가 문자열, 92일 경계값(정확히 92일 앞섬은 통과) 테스트가 없다.
  - API 경로와 CSV 경로가 같은 위반 행에 같은 결과를 내는지 대조하는 테스트가 없다.
  - `DataProvider` 는 테스트도 없다(실사용 0 과 일치).
