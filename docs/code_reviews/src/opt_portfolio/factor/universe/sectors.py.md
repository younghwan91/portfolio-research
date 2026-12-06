# `src/opt_portfolio/factor/universe/sectors.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다. 설계 문서는 `docs/factor-system/02-universe-spec.md` §3.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진의 유니버스 층. Sharadar TICKERS 의 Morningstar 계열 11개 섹터와, 한국 WICS 26개 산업을
  (섹터, 산업 키워드) 쌍으로 잇는 정적 매핑표를 담는다. 상태도 I/O 도 없는 순수 데이터 + 함수 1개 모듈이다.
- **누가 import 하는가** (`grep -rn "universe.sectors" src scripts tests`):
  - `src/opt_portfolio/factor/universe/filters.py` — `FINANCIAL_SECTORS`(금융주 제외), `wics_mask`(WICS 필터).
  - 테스트 직접 import 는 없다. `tests/factor/test_production.py::TestUniverse::test_wics_industry_filter` 가 `build_universe`
    를 통해 간접 시험한다.
  - `SECTORS` 와 `WICS_TO_SECTOR` 는 모듈 밖에서 참조되지 않는다(`SECTORS` 는 감사 D-2 의 미참조 심볼).
- **무엇을 import 하는가**: `pandas` 뿐이다.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `SECTORS` | `tuple[str, ...]` | 11개 섹터명 | Sharadar/Morningstar 섹터 전체(문서용). 코드에서 쓰이지 않는다 |
| `FINANCIAL_SECTORS` | `frozenset[str]` | `{"Financial Services", "Real Estate"}` | '금융주 제외' 대상. REIT 를 포함한다 |
| `WICS_TO_SECTOR` | `dict[str, tuple[str, tuple[str, ...]]]` | 26개 항목 | WICS 산업명 → (Sharadar 섹터, industry 부분일치 키워드). 키워드 `()` 는 섹터 전체 |
| `wics_mask` | 함수 | `(sector: pd.Series, industry: pd.Series, selected: list[str]) -> pd.Series` | 입력은 (티커 → 라벨) 시리즈 두 개(같은 인덱스 전제). 선택한 WICS 중 하나라도 일치하면 True 인 불리언 시리즈(인덱스 = `sector.index`). 매핑에 없는 WICS 이름이 있으면 `KeyError`. 섹터는 완전 일치, 산업은 키워드 정규식 OR 의 대소문자 무시 부분일치 |

## 3. 데이터 흐름

```text
PITStore.build_context → ctx.meta (TICKERS 현재 스냅샷: sector, industry, name, location …)
   build_universe
      sector   = _meta(ctx, "sector",   close.columns)          (N, object, 결측 NA)
      industry = _meta(ctx, "industry", close.columns)          (N)
      exclude_financials → ~sector.isin(FINANCIAL_SECTORS)
      wics_industries    → wics_mask(sector, industry, list(config.wics_industries))
         for w in selected:
            (S, K) = WICS_TO_SECTOR[w]
            in_sector = sector == S
            K 가 비면 mask |= in_sector
            아니면    mask |= in_sector ∧ industry.fillna("").str.contains("K1|K2|…", case=False)
      → static (N, bool) → D 행으로 복제 → 일별 마스크와 AND
```

- **모양**: 티커 단위(N) 시리즈. 날짜 축이 없다 — 현재 스냅샷 분류를 전 기간에 적용한다(PIT 아님, filters 리뷰 §4.2).
- **NaN**: 섹터 결측 종목은 `eq` 가 거짓이라 WICS 필터에서 빠지고, `isin(FINANCIAL_SECTORS)` 도 거짓이라 금융 제외에서는
  통과한다. 같은 결측이 두 필터에서 반대 방향으로 처리된다(제외 필터는 통과, 포함 필터는 탈락) — 각 필터 의미로는 일관된다
  ("확인된 것만 제외", "확인된 것만 포함").
- **줄어드는 지점**: `wics_mask` 결과가 전부 거짓이어도(매핑 불일치·데이터 표기 차이) 경고가 없다.

## 4. 심층 리뷰

### 4.1 `SECTORS`

11개 Morningstar 섹터를 나열한 튜플. 미참조(감사 D-2). 가장 자연스러운 용도는 `UniverseConfig.sectors` 와
`WICS_TO_SECTOR` 의 섹터값 검증인데 둘 다 하지 않는다. 그래서 `sectors=("Technolgy",)` 같은 오타가 0종목 유니버스를
조용히 만든다(filters 리뷰 §5).

### 4.2 `FINANCIAL_SECTORS`

`Financial Services` + `Real Estate`. REIT 를 금융으로 묶는 것은 퀀트 관행(재무구조·밸류에이션 지표가 일반 기업과 다름)과
맞고 02 스펙 §2 와 일치한다. 섹터 문자열이 벤더 표기와 정확히 같아야 한다 — 표기 변경(예: "Financial") 시 필터가 조용히
무력화된다. 실데이터 섹터값 분포와의 대조 기록이 `04-data-contract.md` 에 없다.

### 4.3 `WICS_TO_SECTOR`

26개 항목은 02 스펙 §3 표와 글자 단위로 일치한다(대조함). 매핑의 정확도는 **Sharadar `industry` 실제 값**에 달려 있는데,
그 값 목록은 저장소에 실측으로 남아 있지 않다. 아래는 Morningstar 산업 체계에 대한 일반 지식에 기댄 **추정**이며, 규칙 §4
("추측해서 코드를 쓰지 않는다 — 실계정으로 확인")에 따라 실데이터로 확인해야 한다.

| WICS | 매핑 | 정적 판독상 의심점(확인 필요) |
|---|---|---|
| 화장품,의류,완구 | Consumer Cyclical + Apparel/Personal/Leisure | Morningstar 에서 화장품("Household & Personal Products")은 Consumer Defensive 로 분류되는 것으로 알려져 있어, 섹터를 Consumer Cyclical 로 고정하면 화장품 기업이 빠질 수 있다 |
| 미디어,교육 | Communication Services + Media/Entertainment/Education | 교육("Education & Training Services")은 Consumer Defensive 로 알려져 있어 빠질 수 있다. "Broadcasting"·"Publishing" 은 `Media` 키워드와 일치하지 않는다 |
| 디스플레이 | Technology + Display/Optical | Morningstar 산업명에 "Display"·"Optical" 이 들어간 항목이 있는지 불확실하다. 0종목일 수 있다 |
| 상사,자본재 | Industrials + Conglomerates/Capital/Distribution | `Capital` 과 일치하는 Industrials 산업이 있는지 불확실하다 |
| IT하드웨어 / IT가전 | Technology + Electronic… / Consumer Electronics | `Electronic` 이 "Consumer Electronics" 에도 일치해 두 WICS 가 겹친다 |
| 운송 / 조선 | Industrials + Marine… / Marine Shipping, Aerospace | `Marine` 이 "Marine Shipping" 에 일치해 운송과 조선이 겹친다. 조선 = 해운 + 항공우주는 문서가 밝힌 근사 |

- 키워드는 정규식으로 이어 붙이므로(`"|".join`) 특수문자가 있으면 의미가 바뀐다. 현재 키워드에는 정규식 특수문자가 없다.
  "소매(유통)" 같은 괄호는 WICS **이름**(딕셔너리 키)에만 있고 패턴에 들어가지 않는다.
- 부분일치는 단어 경계가 없다. `Auto` 는 "Auto Parts"·"Auto Manufacturers"·"Auto & Truck Dealerships" 를 모두 잡는다
  (의도). 짧은 키워드(`Tools`, `Paper`, `Steel`)는 섹터가 고정되어 있어 오일치 범위가 섹터 안으로 제한된다.

### 4.4 `wics_mask`

```text
unknown = [w ∉ WICS_TO_SECTOR] → 있으면 KeyError
mask = False (N)
for w in selected:
   S, K = 매핑[w]
   in_sector = sector.eq(S)
   K 없음 → mask |= in_sector
   K 있음 → mask |= in_sector ∧ industry.fillna("").str.contains("|".join(K), case=False, regex=True)
return mask
```

- 미지 WICS 이름을 먼저 모아 한 번에 `KeyError` 로 알린다 — 규칙 §1 에 맞는 "즉시 실패"다.
- `sector` 와 `industry` 는 같은 인덱스를 전제한다. `build_universe` 는 둘 다 `close.columns` 로 `reindex` 해서 넘기므로
  맞다. 인덱스가 다르면 `&`·`|=` 이 라벨 정렬로 합집합 인덱스를 만들 수 있다.
- `selected` 가 비면 전부 거짓(빈 유니버스)이다. 독스트링이 "전체 선택이면 이 함수를 부르지 말 것"이라 하고,
  `build_universe` 는 `if config.wics_industries:` 로 빈 튜플을 걸러 부르지 않는다.
- 같은 WICS 를 두 번 넣어도 OR 라 결과가 같다.
- 결과가 전부 거짓이어도 경고가 없다(매핑 불일치를 드러낼 기회가 없다).
- 복잡도: 선택 WICS 수 × O(N) 문자열 정규식. N ≈ 2만이면 수십 ms, 유니버스 캐시로 1회.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Low | `src/opt_portfolio/factor/universe/sectors.py::WICS_TO_SECTOR` | 매핑 정확도가 실데이터로 검증된 기록이 없다. 정적 판독상 화장품·교육(Consumer Defensive 로 알려짐)이 섹터 고정 때문에 빠질 수 있고, 디스플레이·상사 키워드는 0종목일 수 있으며, IT하드웨어/IT가전·운송/조선은 키워드가 겹친다. 규칙 §4 에 따라 industry 실측 분포로 확인이 필요하다 | 신규 |
| Low | `src/opt_portfolio/factor/universe/sectors.py::wics_mask` | 선택 결과가 0종목이어도 경고하지 않는다. 매핑이 데이터 표기와 어긋날 때 빈 유니버스가 조용히 만들어진다(규칙 §1) | 신규 |
| Low | `src/opt_portfolio/factor/universe/sectors.py::SECTORS` | 미참조. `UniverseConfig.sectors`·`WICS_TO_SECTOR` 섹터값·`FINANCIAL_SECTORS` 검증에 쓸 수 있는데 쓰지 않아 섹터명 오타가 걸러지지 않는다 | D-2 (활용 제안은 확장) |

## 6. 테스트 커버리지

- 간접: `tests/factor/test_production.py::TestUniverse::test_wics_industry_filter` — 합성 메타에서 `소프트웨어` 선택 시
  "Software - Application" 종목 편입, 금융주 제외.
- 간접: `tests/factor/test_production.py::TestUniverse::test_special_tickers_are_excluded` — `FINANCIAL_SECTORS` 경로.

**공백**
- `wics_mask` 직접 테스트가 없다: 미지 WICS → `KeyError`, 키워드 없는 섹터 전체 매핑, 여러 WICS OR, 섹터 결측·산업 결측 처리.
- 매핑표와 `02-universe-spec.md` §3 표의 일치를 고정하는 테스트가 없다(문서·코드가 따로 바뀔 수 있다).
- `WICS_TO_SECTOR` 의 섹터값이 전부 `SECTORS` 안에 있는지 확인하는 테스트가 없다 — 한 줄짜리 정합성 검사로 섹터 오타를 막을 수 있다.
