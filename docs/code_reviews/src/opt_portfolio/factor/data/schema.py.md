# `src/opt_portfolio/factor/data/schema.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다. 벤더 사실은 `docs/factor-system/04-data-contract.md`
(이하 "데이터 계약")의 실측을 따르고, 실측이 없는 벤더 주장은 "확인 필요"로 표시한다(`CLAUDE.md` §4).

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진(`factor/`)의 데이터 층. 벤더마다 다른 필드명을 **표준 필드명**으로 묶는 단일 사전이다.
  팩터 DSL·스토어 DDL·어댑터 리네임이 모두 이 사전에서 파생된다. 즉 "표준 필드가 무엇이고, 어느 그리드(분기/일별)에
  살며, 어느 테이블에서 오고, TTM 을 합으로 낼지(flow) 최신값으로 낼지(stock)"를 이 파일이 정한다.
- **누가 import 하는가** (`grep -rn "schema" src scripts tests`):
  - `src/opt_portfolio/factor/data/store.py` — `schema.FIELDS` 로 테이블별 컬럼 목록(`FUND_FIELDS`·`INSTITUTION_FIELDS`·
    `INSIDER_FIELDS`·`ESTIMATE_FIELDS`·`PRICE_FIELDS`·`META_FIELDS`)을 import 시점에 계산하고, `DEFAULT_DIMENSION` 을
    `upsert_fundamentals` 의 기본값으로 쓴다.
  - `src/opt_portfolio/factor/data/provider.py::normalize_columns` — `FIELDS[*].vendor` 로 리네임 표를 만든다.
  - `src/opt_portfolio/factor/data/sharadar.py` — `DEFAULT_DIMENSION`(SF1 요청 파라미터·CSV 필터),
    `FILING_LAG_13F_DAYS`(SF3A `datekey` 합성).
  - `src/opt_portfolio/factor/dsl/context.py` — `FieldKind`, `get_field`. `PanelContext.field` 가 필드의 `grid`·`source` 로
    분기/일별 경로와 공시일 프레임을 고르고, `field_kind` 가 `kind` 를 돌려준다(TTM 의 flow/stock 판정, `dsl/expr.py`).
  - 테스트: `tests/factor/test_store.py`(`FIELDS["relatedtickers"]`·`secfilings`·`permaticker` 메타 확인),
    `tests/factor/test_vendor_contract.py`(`DEFAULT_DIMENSION`).
- **무엇을 import 하는가**: `dataclasses.dataclass`, `typing.Literal` 뿐이다.
- **import 시 부작용**: `_INCOME`(15)·`_BALANCE`(22)·`_CASHFLOW`(7)·`_PRICE`(9)·`_FLOW_PROXY`(4)·`_ESTIMATES`(2)·`_META`(9),
  합 68개 `FieldSpec` 을 만들고 `FIELDS` 딕셔너리를 조립한다. 이 딕셔너리를 읽는 `store.py` 가 **자기 import 시점에**
  컬럼 목록을 고정하므로, 스키마를 바꾸면 스토어 DDL 이 따라 바뀐다(옛 DB 는 `PITStore._add_missing_columns` 가 `tickers`
  테이블만 보정한다 — `store.py` 리뷰 참조).

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `FieldKind` | 타입 별칭 | `Literal["stock", "flow", "price", "ratio", "meta"]` | `flow` = 기간 합(TTM 은 4분기 합), `stock` = 시점 잔액(TTM 은 최신값), `price` = 일별 시장 데이터, `ratio` = 이미 비율인 값, `meta` = 종목 속성 |
| `FieldGrid` | 타입 별칭 | `Literal["quarterly", "daily"]` | 평가 그리드. 분기 필드는 `calendardate × ticker`, 일별은 `거래일 × ticker` |
| `SourceTable` | 타입 별칭 | `Literal["SF1", "SEP", "SF2", "SF3", "TICKERS", "ACTIONS", "FMP", "MACRO"]` | 원천 테이블 이름. `FactorSpec.requires`·`StrategyConfig.subscribed` 와 같은 어휘다. `DAILY`·`SF3A`·`SP500` 은 없다 |
| `FieldSpec` | `@dataclass(frozen=True)` | `name: str, kind: FieldKind, grid: FieldGrid, source: SourceTable, vendor: dict[str, str], desc: str` | 표준 필드 1개의 메타. `vendor` 는 `{"sharadar": 벤더 컬럼명, "fmp": ...}`. 동결이지만 `vendor` 딕셔너리는 가변이고, 그 때문에 `hash()` 가 `TypeError` 를 낸다 |
| `FieldSpec.is_flow` | 프로퍼티 | `-> bool` | `kind == "flow"`. 참조 0(D-2) |
| `FIELDS` | 모듈 상수 | `dict[str, FieldSpec]` | 이름 → 스펙. 68개. 이름 중복 검사 없음 |
| `get_field` | 함수 | `(name: str) -> FieldSpec` | 없으면 `UnknownFieldError`(=`KeyError` 하위) |
| `fields_by_source` | 함수 | `(source: SourceTable) -> list[FieldSpec]` | 소스별 목록. 참조 0(D-2) |
| `UnknownFieldError` | 예외 | `KeyError` 하위 | DSL 이 스키마에 없는 필드를 참조할 때 |
| `PIT_DATE_COLUMN` | 상수 | `"datekey"` | 가용성 판단 컬럼. 참조 0(코드는 문자열 리터럴을 쓴다, D-2) |
| `PERIOD_DATE_COLUMN` | 상수 | `"calendardate"` | 정렬·성장률 순서 기준, 가용성 판단 금지. 참조 0(D-2) |
| `DEFAULT_DIMENSION` | 상수 | `"ARQ"` | as-reported 분기. 재작성(MRQ/ARY 등) 값을 쓰면 look-ahead. 데이터 계약 §3: `assetsavg`·`equityavg`·`invcapavg` 는 ARQ 에서 전부 null |
| `FILING_LAG_13F_DAYS` | 상수 | `45` | 13F 법정 기한. SF3A 에 공시일이 없어 `datekey = calendardate + 45일` 로 합성한다 |

### 2.1 필드 표 (그리드·소스별 요약)

| 그룹 | 그리드 / 소스 | kind | 필드 | 단위 |
|---|---|---|---|---|
| 손익 | quarterly / SF1 | flow | `revenue` `cor` `gp` `opex` `sgna` `rnd` `opinc` `ebit` `ebitda` `intexp` `taxexp` `netinc` `epsdil` `depamor` `sbcomp` | 보고 통화(벤더 원시 컬럼), `epsdil` 은 주당 |
| 재무상태 | quarterly / SF1 | stock | `assets` `assetsc` `assetsnc` `liabilities` `liabilitiesc` `equity` `debt`(←`debtusd`) `debtc` `debtnc` `cashneq`(←`cashnequsd`) `inventory` `receivables` `intangibles` `tangibles` `invcap` `invcapavg` `assetsavg` `equityavg` `retearn` `workingcapital` `sharesbas` `shareswadil` | `debt`·`cashneq` 만 USD, 나머지 보고 통화, 주식수는 주 |
| 현금흐름 | quarterly / SF1 | flow | `ncfo` `capex` `fcf` `ncfdiv` `ncfcommon` `ncfdebt` `dps` | 보고 통화, `dps` 주당 |
| 가격 | daily / SEP | price | `close`(←`closeadj`) `closeunadj` `open` `high` `low` `volume` `mcap`(←`marketcap`) `ev` `dividends` | 달러. `mcap`·`ev` 는 벤더가 **백만 달러**로 주고 어댑터가 달러로 환산한다(데이터 계약 §3) |
| 수급 | quarterly / SF3 | stock | `inst_shares` `inst_holders` | 주, 기관 수 |
| 수급 | quarterly / SF2 | flow | `insider_net_shares` | 주(순매수) |
| 수급 | daily / FMP | stock | `short_interest` | 주. 데이터 경로 없음 |
| 추정치 | quarterly / FMP | ratio | `eps_growth_fwd` `eps_est_fwd` | 비율·주당. 데이터 경로 없음(D-1) |
| 메타 | daily / TICKERS | meta | `sector` `industry` `siccode` `location` `category` `is_delisted`(←`isdelisted`) `permaticker` `relatedtickers` `secfilings` | 문자열 |

`sharadar=` 매핑은 62개, `fmp=` 매핑은 44개다. 수급 4개는 벤더 매핑이 없다(어댑터가 직접 계산·리네임한다:
`_SF3A_RENAME`, `_aggregate_insiders`).

## 3. 데이터 흐름

이 파일은 데이터를 담지 않고 **다른 모듈의 데이터 흐름 모양을 결정**한다.

```text
schema.FIELDS (68)
  ├─ provider.normalize_columns  : vendor["sharadar"] → name 리네임 표 (62쌍)
  ├─ store (import 시점 계산)
  │    FUND_FIELDS        = grid=quarterly ∧ source=SF1          → 44개 → fundamentals 테이블 DOUBLE 컬럼
  │    INSTITUTION_FIELDS = grid=quarterly ∧ source=SF3          → 2개  → institutions
  │    INSIDER_FIELDS     = grid=quarterly ∧ source=SF2          → 1개  → insiders
  │    ESTIMATE_FIELDS    = grid=quarterly ∧ source=FMP          → 2개  → estimates (항상 빈 테이블)
  │    PRICE_FIELDS       = grid=daily ∧ kind∈{price, stock}     → 10개 → prices (short_interest 포함!)
  │    META_FIELDS        = kind=meta + ["name"]                 → 10개 → tickers VARCHAR 컬럼
  └─ dsl.context.PanelContext.field(name)
       grid=quarterly → ctx.quarterly[name] + 공시일 프레임 availability_by_source[source] (없으면 SF1 기본값)
       grid=daily     → ctx.daily[name], 없으면 ctx.meta[name] 을 날짜축으로 브로드캐스트
       kind           → TTM: flow 는 4분기 합, stock 은 최신값 (dsl/expr.py)
```

- **`source` 가 PIT 에 직접 영향을 준다**. `PanelContext._avail_for(spec.source)` 가 `"SF1"`·`"SF3"`·`"SF2"`·`"FMP"` 키로
  공시일 프레임을 고른다(`store.py::PITStore.build_context` 가 같은 키로 채운다). 필드의 `source` 를 틀리게 적으면 그 필드는
  다른 테이블의 공시일로 승격된다. 현재 68개의 `source` 와 스토어의 테이블 배치는 일치한다(SF1 44개 → fundamentals,
  SF3 2개 → institutions, SF2 1개 → insiders, FMP 2개 → estimates).
- **`grid` 가 스토어 테이블을 정한다**. `short_interest` 는 `grid="daily"`, `kind="stock"` 이라서 `PRICE_FIELDS` 필터
  (`kind in ("price", "stock")`)에 걸려 `prices` 테이블의 컬럼이 된다. 원천은 FMP 인데 SEP/DAILY 테이블에 살고, 채우는
  어댑터가 없어 항상 NULL 이다. `_load_prices` 가 전부 NULL 인 필드를 버리므로 런타임 피해는 없다.
- **행이 줄어드는 곳**: 없음(정의 모듈).

## 4. 심층 리뷰

### 4.1 `FieldSpec`

- **동작**: 6개 필드의 동결 데이터클래스. `eq=True`·`frozen=True` 라 `__hash__` 가 모든 필드의 튜플 해시로 생성되는데,
  `vendor` 가 `dict` 라 `hash(spec)` 이 `TypeError: unhashable type: 'dict'` 를 낸다. 현재 `FieldSpec` 을 집합 원소나 딕셔너리
  키로 쓰는 곳은 없다(검색 결과 0). 동결이어도 `spec.vendor["sharadar"] = ...` 같은 변경은 막지 못한다.
- **`is_flow`**: 참조 0. TTM 경로는 `ctx.field_kind(...) == "stock"` 으로 판정한다(AUDIT D-2).
- **복잡도**: 해당 없음.

### 4.2 `_f`

- **동작**: 키워드 `sharadar`·`fmp` 가 참값일 때만 `vendor` 딕셔너리에 넣고 `FieldSpec` 을 만든다. 빈 문자열은 매핑 없음으로
  취급된다.
- **엣지 케이스**: `kind`·`grid`·`source` 는 `Literal` 타입 힌트일 뿐 런타임 검증이 없다. mypy 가 CI 에서 트리 전체를 검사하므로
  (`CLAUDE.md` 코드 규약) 오타는 정적으로 잡힌다.

### 4.3 필드 정의 목록 (`_INCOME`·`_BALANCE`·`_CASHFLOW`·`_PRICE`·`_FLOW_PROXY`·`_ESTIMATES`·`_META`)

필드마다의 판단을 적는다.

- **`debt`·`cashneq` 만 USD 변형을 쓴다**. `debt ← debtusd`, `cashneq ← cashnequsd` 이고 나머지 SF1 필드는 원시 컬럼
  (`revenue`·`netinc`·`equity`·`ebit` 등)을 쓴다. 벤더는 원시 SF1 값을 **보고 통화**로 준다(데이터 계약 §3 표가 "원시·USD
  공존"을 실측했다). 그러면 해외 보고 기업(외국 기업 ADR 등)의 `revenue`·`equity`·`netinc` 는 현지 통화이고 `debt`·`cashneq`·
  `mcap`(DAILY, USD)은 달러다. `mcap / revenue`(PSR), `mcap / netinc`(PER), `mcap / equity`(PBR), `mcap + debt − cashneq`(EV)
  같은 배수가 환율 배수만큼 틀린다. Sharadar 가 `revenueusd`·`netinccmnusd`·`equityusd`·`epsusd` 같은 USD 변형과 `fxusd` 를
  함께 주는지는 데이터 계약에 실측이 없다 — **실계정으로 확인한 뒤** 매핑을 USD 로 통일하거나, 보고 통화가 USD 가 아닌 종목을
  유니버스에서 빼야 한다(규칙 §4). 유니버스 명세(`docs/factor-system/02-universe-spec.md`)는 "ADR / 이중상장 중복 제거:
  미구현"이고 유니버스 필터(`universe/filters.py`)에 `category` 기반 ADR 제외가 없다. 영향은 그런 종목이 실제로 상위 N 에
  드는 빈도에 달렸다(확인 안 함). §5 신규 Medium.
- **`opinc`·`ebit` 의 FMP 매핑이 둘 다 `operatingIncome`**: `normalize_columns` 의 리네임 딕셔너리는 벤더명이 키라
  FIELDS 순서상 뒤에 오는 `ebit` 만 남는다. FMP 데이터를 실으면 `opinc` 는 항상 비고 `ebit` 은 영업이익이 된다. FMP 경로가
  고아라(D-1) 지금은 잠복이다. §5 신규 Low.
- **`invcapavg`·`assetsavg`·`equityavg`**: 데이터 계약 §3 실측으로 ARQ 차원에서 전부 null 이다. 스토어 `_load_quarterly` 가
  전부 null 인 필드를 컨텍스트에서 빼므로, 이 필드를 쓰는 표현식은 `MissingDataError` 로 즉시 죽는다(조용한 NaN 이 아니라서
  규칙 §1 에 맞다). 라이브러리는 대신 `avg_balance()` 를 쓴다. 다만 `desc` 에 "ARQ 에서 null — `avg_balance()` 를 쓸 것"이
  없어 새 팩터 작성자가 같은 함정을 다시 밟을 수 있다. §5 신규 Low(문서).
- **`epsdil` 이 `flow`**: TTM = 4분기 희석 EPS 합. 분기마다 주식수가 다르면 연간 EPS 와 조금 다르지만 업계 관행과 같다.
  결함 아님.
- **`dps` 가 `flow`**: 4분기 주당배당 합 = 연간 DPS. 맞다.
- **`ncfdiv`·`ncfcommon`**: 유출이 음수라고 `desc` 가 명시한다. 부호를 쓰는 팩터(주주환원율)는 `-` 를 붙여야 한다.
- **`mcap`·`ev`·`dividends` 의 `source="SEP"`**: `mcap`·`ev` 는 실제로 DAILY 테이블에서 온다(`SharadarProvider.daily_metrics`,
  `_csv_daily`). `SourceTable` 에 `"DAILY"` 가 없어서 SEP 로 적었다. 결과적으로 `FactorSpec.requires`·`subscribed` 어휘로는
  "DAILY 를 적재하지 않아 `mcap` 이 없다"는 상태를 표현할 수 없다. `cli.py::_ingest_sharadar` 의 주석("daily 가 빠지면
  prices.mcap 이 통째로 비고 ... 조용히 죽는다")이 이 공백을 사람 기억으로 메운다. 빠진 `mcap` 은 `PanelContext.field` 가
  `MissingDataError` 를 내지만, `pipeline.py` 는 `self.ctx.daily.get("mcap")` 처럼 `None` 을 허용하는 경로도 갖는다. §5 신규 Low.
- **`volume`·`open`·`high`·`low` 의 조정 기준**: `desc` 는 "시가·고가·저가·거래량"뿐이다. `store.py::PITStore.rescale_prices`
  독스트링은 "`closeunadj`·`open`/`high`/`low` 는 벤더가 주는 원시값이라 재조정되지 않는다"고 단정한다. 반면 SEP 의 원시
  `close` 는 어댑터가 "원시"로 취급해 버린다. SEP 의 `open`/`high`/`low`/`volume` 이 분할 조정값인지 원시값인지 데이터 계약에
  실측이 없다. 유니버스의 최소 거래대금 필터는 `closeunadj × volume` 이다(`universe/filters.py`). `volume` 이 분할 조정값이면
  분할 이전 구간의 거래대금이 분할 배수만큼 틀린다. **실계정으로 확인할 항목**이다(규칙 §4). §5 신규 Low(확인 필요).
- **`short_interest`**: `source="FMP"`, `grid="daily"`, `kind="stock"` → 스토어 `prices` 의 영구 NULL 컬럼이 된다(§3).
  §5 신규 Low.
- **메타 9개의 `grid="daily"`**: 메타는 시점 정보가 없는 **현재 스냅샷**이다(`tickers` 테이블에 날짜 컬럼이 없다).
  `PanelContext._broadcast_meta` 가 이 값을 전 거래일에 복제한다. `sector` 로 중립화하는 팩터(예: `value_price.py`·`quality.py`의
  `neutralize=("sector",)`)와 섹터 상한은 1998년 구간에도 오늘의 섹터를 쓴다. GICS 개편(2018년 통신서비스 신설 등)처럼 섹터가
  바뀐 종목은 과거 시점에 미래 분류를 쓰는 셈이다. 규모는 작지만 PIT 원칙의 예외라는 사실이 스키마·데이터 계약 어디에도 없다.
  §5 신규 Low.
- **`permaticker`·`relatedtickers`·`secfilings` 주석**: 2026-08-27 원본 확인 내용을 담고 있고, `tests/factor/test_store.py` 가
  설명 문구까지 고정한다. 주 클래스 판정을 "소비자 쪽 몫"으로 남긴 설계는 독스트링과 일치한다.

### 4.4 `FIELDS`

- **동작**: 7개 리스트를 이어 `{spec.name: spec}` 로 만든다. **이름 중복 검사가 없다** — 같은 이름이 두 번 나오면 나중 스펙이
  조용히 덮는다. 같은 저장소의 `FactorRegistry.register` 는 중복을 `DuplicateFactorError` 로 막는 것과 대조된다. 현재 68개
  이름은 모두 유일하다(정의 목록 대조로 확인). §5 신규 Low.
- **순서 의존**: `normalize_columns` 의 벤더명 충돌 해소(위 FMP `operatingIncome`)가 이 딕셔너리 순서에 달려 있다.

### 4.5 `get_field`

- **동작**: `FIELDS[name]`, 없으면 `UnknownFieldError(...) from None`. `UnknownFieldError` 가 `KeyError` 하위라 호출자가
  `except KeyError` 로도 잡힌다. 메시지는 `KeyError.__str__` 규칙 때문에 따옴표로 감싸져 출력된다(표기 문제).
- **실패 모드**: `PanelContext.field` 가 `benchmark_return` 같은 메타 전용 이름에 대해 호출되면 이 예외가 난다. 그래서
  벤치마크 수익률은 `ctx.meta.get(...)` 로만 접근된다(`library/price.py::_benchmark_series`).
- **복잡도**: O(1).

### 4.6 `fields_by_source`

- 참조 0(D-2). 동작은 O(F) 필터.

### 4.7 `UnknownFieldError`

- `KeyError` 하위. 위 4.5 참조.

### 4.8 모듈 상수

- `PIT_DATE_COLUMN`·`PERIOD_DATE_COLUMN`: 참조 0(D-2). 스토어·어댑터·컨텍스트는 `"datekey"`·`"calendardate"` 리터럴을 직접 쓴다.
- `DEFAULT_DIMENSION`: `store.py::PITStore.upsert_fundamentals` 기본값과 `sharadar.py` 가 쓴다. 그러나
  `store.py::PITStore.build_context` 는 `extra="dimension = 'ARQ'"` 리터럴을 따로 하드코딩한다(`store.py` 리뷰 참조).
- `FILING_LAG_13F_DAYS = 45`: 법정 기한이라 실제 공시일보다 늦거나 같다 → look-ahead 방향으로 안전하다
  (`SharadarProvider.institutions` 독스트링과 일치).

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Medium | `src/opt_portfolio/factor/data/schema.py::_INCOME` · `_BALANCE` · `_CASHFLOW` | `debt`·`cashneq` 만 USD 변형이고 손익·자본·현금흐름은 보고 통화 원시 컬럼이다. 해외 보고 기업은 USD `mcap` 과 현지 통화 재무가 섞여 배수 팩터가 환율 배수만큼 틀린다. 유니버스는 ADR 을 빼지 않는다. 벤더의 USD 변형 존재를 실측한 뒤 매핑을 통일하거나 비 USD 보고 종목을 제외해야 한다(규칙 §4, 확인 필요) | 신규 |
| Low | `src/opt_portfolio/factor/data/schema.py::_INCOME` (`opinc`, `ebit`) | FMP 매핑이 둘 다 `operatingIncome` → `normalize_columns` 에서 `ebit` 만 남고 FMP `opinc` 는 영구 결측. FMP 경로는 고아라 잠복 | 신규 |
| Low | `src/opt_portfolio/factor/data/schema.py::_FLOW_PROXY` (`short_interest`) | `daily`·`stock` 이라 `store.PRICE_FIELDS` 에 섞여 `prices` 에 영구 NULL 컬럼이 생긴다. 원천(FMP)과 테이블(SEP/DAILY)이 어긋난다 | 신규 |
| Low | `src/opt_portfolio/factor/data/schema.py::_PRICE` (`mcap`, `ev`) · `SourceTable` | 실제 원천은 DAILY 인데 `source="SEP"` 이고 어휘에 `DAILY` 가 없다. `requires`/`subscribed` 로 DAILY 미적재를 표현·검출할 수 없다 | 신규 |
| Low | `src/opt_portfolio/factor/data/schema.py::FIELDS` | 이름 중복 검사 없이 딕셔너리로 조립해 중복 정의가 조용히 덮인다(`FactorRegistry` 와 달리) | 신규 |
| Low | `src/opt_portfolio/factor/data/schema.py::FieldSpec` | `frozen=True` 인데 `vendor: dict` 라 `hash()` 가 `TypeError`, `vendor` 는 변경 가능. `MappingProxyType` 이나 튜플 쌍으로 바꿀 것 | 신규 |
| Low | `src/opt_portfolio/factor/data/schema.py::_BALANCE` (`invcapavg`, `assetsavg`, `equityavg`) | ARQ 에서 전부 null(데이터 계약 §3)인데 `desc` 에 경고가 없다. 사용 시 `MissingDataError` 로 막히지만 정의에 `avg_balance()` 안내를 남겨야 한다 | 신규 |
| Low | `src/opt_portfolio/factor/data/schema.py::_PRICE` (`open`, `high`, `low`, `volume`) | 분할 조정 여부가 정의·데이터 계약에 없다. `rescale_prices` 독스트링은 원시값이라 단정하고, 유니버스 거래대금은 `closeunadj × volume` 이다. `volume` 이 분할 조정값이면 분할 이전 거래대금이 틀린다 — 실계정 확인 필요(규칙 §4) | 신규 |
| Low | `src/opt_portfolio/factor/data/schema.py::_META` | 메타는 현재 스냅샷인데 `grid="daily"` 로 전 기간에 브로드캐스트된다. 섹터 중립화·섹터 상한이 과거 구간에 현재 분류를 쓴다(작은 look-ahead). PIT 예외로 문서에 남겨야 한다 | 신규 |
| Low | `src/opt_portfolio/factor/data/schema.py::fields_by_source` · `FieldSpec.is_flow` · `PIT_DATE_COLUMN` · `PERIOD_DATE_COLUMN` | 참조 0 | D-2 |

## 6. 테스트 커버리지

- `tests/factor/test_store.py::TestSchemaGrowth::test_the_share_class_key_is_relatedtickers_not_permaticker` — `FIELDS` 의
  `relatedtickers`·`secfilings` 벤더 매핑과 `permaticker` 설명을 고정한다.
- `tests/factor/test_store.py::TestSchemaGrowth` 의 나머지 4개 — `META_FIELDS`(스키마 파생)가 `tickers` 테이블에 붙는지 본다.
- `tests/factor/test_vendor_contract.py` — `DEFAULT_DIMENSION` 을 요청 파라미터로 쓰는 녹화 픽스처 대조(픽스처 없으면 skip).
- `tests/factor/test_dsl.py` — `get_field` 를 `PanelContext.field`·TTM(flow/stock) 경유로 간접 시험한다
  (`TestTransforms::test_ttm_sums_flow_but_not_stock`).
- **공백**
  - 스키마 자체의 불변식 테스트가 없다: 이름 유일성, 벤더명 유일성(벤더별), `source` ↔ 스토어 테이블 배치, `PRICE_FIELDS` 에
    비가격 필드가 섞이지 않음, SF1 화폐 필드의 USD 일관성.
  - `get_field` 의 `UnknownFieldError` 경로를 직접 시험하지 않는다.
  - 메타 브로드캐스트가 PIT 가 아님을 기록하는 테스트·문서가 없다.
