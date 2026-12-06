# `src/opt_portfolio/factor/library/value_price.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 교차 참조 ID 는 `AUDIT_MASTER.md`(2026-12-06) 의 것이다.

## 1. 역할과 위치

- **서브시스템:** 팩터 엔진 라이브러리. 카테고리 `value_price` 의 22개 팩터(사이즈, 가격 배수 12개,
  TTM 배수 5개, NCAV, 배당·주주수익률, PEG 2개)를 등록한다. 같은 카테고리로 `experimental.py::RND_MCAP`,
  `oap.py::ASSETS_TO_MARKET` 가 더해져 `value_price` 는 24개다.
- **이 모듈을 import 하는 곳:** `factor/library/__init__.py` 만. 모듈 수준 이름은 직접 참조되지 않지만
  등록 부수효과 때문에 데드 코드가 아니다(AUDIT D-2 가 `TTM_MULTIPLE_FACTORS` 를 명시).
- **이 모듈이 import 하는 것:** `factor.dsl.expr.F`, `factor.dsl.registry.factor` 둘뿐이다.
- **import 시 부수효과:** `factor(...)` 22번 → `REGISTRY` 등록.
- **운용 관련성:** E안(`configs/strategy_lean_timed.json`) 5팩터 중 `PFCR`, `SIZE` 가 이 파일에 있다.

## 2. 공개 API

전부 `FactorSpec`. 기본 윈저 1%. `requires` 가 `("SF1", "SEP")` 인 것은 일별 `mcap` 과 분기 SF1 필드를 섞는다.

| 모듈 이름 | 등록명 | 식 (`spec.expr`) | 그리드 | invert | direction | 기타 |
|---|---|---|---|---|---|---|
| `SIZE` | `SIZE` | `mcap` | 일별 | — | −1 | requires SEP |
| `PER` | `PER` | `mcap / netinc` | 일별 | ✓ | +1 | |
| `PBR` | `PBR` | `mcap / equity` | 일별 | ✓ | +1 | |
| `PSR` | `PSR` | `mcap / revenue` | 일별 | ✓ | +1 | |
| `POR` | `POR` | `mcap / opinc` | 일별 | ✓ | +1 | |
| `PCR` | `PCR` | `mcap / ncfo` | 일별 | ✓ | +1 | |
| `PFCR` | `PFCR` | `mcap / fcf` | 일별 | ✓ | +1 | E안 |
| `PGPR` | `PGPR` | `mcap / gp` | 일별 | ✓ | +1 | |
| `PRR` | `PRR` | `mcap / rnd` | 일별 | ✓ | +1 | 섹터 중립 |
| `PAR` | `PAR` | `mcap / assets` | 일별 | ✓ | +1 | `[정의 추정]` |
| `PACR` | `PACR` | `mcap / (netinc - ncfo)` | 일별 | ✓ | +1 | `[정의 추정]` |
| `PITR` | `PITR` | `mcap / intangibles` | 일별 | ✓ | +1 | 섹터 중립, `[정의 추정]` |
| `TTM_MULTIPLE_FACTORS[...]` | `PER_TTM`, `PSR_TTM`, `POR_TTM`, `PCR_TTM`, `PGPR_TTM` | `mcap / ttm(x)` | 일별 | ✓ | +1 | `derived_from` 기본 배수 |
| `NCAV` | `NCAV` | `(assetsc - liabilities) / mcap` | 일별 | — | +1 | |
| `DIV_YIELD` | `DIV_YIELD` | `ttm(-ncfdiv) / mcap` | 일별 | — | +1 | |
| `SHAREHOLDER_YIELD` | `SHAREHOLDER_YIELD` | `ttm(-ncfdiv + -ncfcommon) / mcap` | 일별 | — | +1 | |
| `PEG_TTM` | `PEG_TTM` | `(mcap / ttm(netinc)) / (yoy(ttm(epsdil)) * 100)` | 일별 | — | −1 | |
| `PEG_FWD` | `PEG_FWD` | `(mcap / ttm(netinc)) / (eps_growth_fwd * 100)` | 일별 | — | −1 | requires FMP |

비공개 `_TTM_MULTIPLES`: `(이름, 분모 Expr, 라벨, 기반 팩터)` 튜플 5개.

## 3. 데이터 흐름

### 3.1 입력

| 표준 필드 | 원천 | 그리드 | 단위 |
|---|---|---|---|
| `mcap` | DAILY `marketcap` | 일별 | 달러(백만→달러 환산, CLAUDE.md §4) |
| `netinc`, `revenue`, `opinc`, `ncfo`, `fcf`, `gp`, `rnd`, `ncfdiv`, `ncfcommon` | SF1 ARQ | 분기 | 달러, 한 분기 플로우. `ncfdiv`·`ncfcommon` 은 유출이 음수 |
| `epsdil` | SF1 `epsdil` | 분기 | 주당 달러, 한 분기(스키마 kind = flow) |
| `equity`, `assets`, `intangibles`, `assetsc`, `liabilities` | SF1 ARQ | 분기 | 달러, 분기말 잔액 |
| `eps_growth_fwd` | FMP `estimatedEpsGrowth` | 분기 | 비율(단위 미확인, 데이터 경로 없음 — AUDIT D-1) |

### 3.2 변환 (배수형의 예: `PFCR`)

```text
F.mcap (거래일 × ticker)          F.fcf (calendardate × ticker, avail = SF1 datekey)
        │                                   │
        └──── BinOp(_safe_div) ── _align: 그리드 다름 → to_daily(fcf, avail)
                                   (거래일 d 에 datekey ≤ d 인 최신 분기 fcf)
                                 → mcap / fcf_daily  (|fcf| ≤ 1e-9 → NaN, ±inf → NaN)
scoring_expr:
  invert: BinOp(_safe_div)(Const 1.0, 위 식) = fcf_daily / mcap   (|PFCR| ≤ 1e-9 → NaN)
  winsor(0.01): 일별 행마다 1%/99% clip
  (중립화 없음, direction +1)
eval_daily: 이미 일별 → FactorPipeline.factor_panel 이 신호일로 reindex(ffill)
composite_score: rank_normalize(행마다 순위 → 정규 역변환)
```

- **PIT:** 분기 항목은 항상 `to_daily` 로 SF1 `datekey` 이후에만 보인다. `mcap` 은 당일 값이다. TTM 은
  분기 그리드에서 먼저 합산된 뒤 승격되므로 4분기 창 전체가 현재 행 공시일 이후에만 노출된다.
- **승격 캐시:** `to_daily` 캐시 키는 `(id(frame), id(avail))` 다. `F.netinc` 같은 원본 필드 프레임은 컨텍스트가
  같은 객체를 돌려주므로 여러 배수 팩터가 같은 필드를 승격하면 LRU(4개)에서 재사용될 수 있다.
  `ttm(x)` 결과는 매번 새 프레임이라 재사용되지 않는다.
- **꼬리의 그리드:** 이 파일의 팩터는 전부 일별 그리드라 윈저·중립화가 날짜 행 단위로 돈다. 따라서
  `quality.py` 리뷰 QL-1(분기 그리드 꼬리의 PIT 누수)은 **해당하지 않는다.** 대신 D 행 전체에서
  윈저·중립화를 계산하는 비용 문제(AUDIT B-2, `PRR`·`PITR` 중립화, `SIZE`·`PFCR` 윈저)가 있다.
- **NaN:** 분모 0 → NaN. 분기 필드 결측 → 다음 공시까지 NaN. `mcap` 결측(보통주 약 6%, CLAUDE.md §2) → NaN.

## 4. 심층 리뷰

### 4.1 `SIZE`

- `F.mcap`, direction −1(소형주 프리미엄, Fama-French SMB). 일별 그리드에서 윈저 1% 후 부호 반전.
- 합성은 순위 기반(`composite_score` → `rank_normalize`)이라 원시 시총의 왜도는 문제가 되지 않는다.
- `mcap` 은 DAILY 의 `marketcap` 이고, 2종 주식에는 벤더가 시총을 주지 않는다(`schema.py` 의
  `relatedtickers` 주석). 그런 종목은 SIZE 가 NaN 이다.

### 4.2 가격 배수 12개 (`PER`…`PITR`)

- 공통: `mcap / x`(일별 ÷ 분기 → 일별), `invert=True` 로 스코어는 `x / mcap`(수익률형). 모듈 docstring 의
  논리대로 적자(음수 x)는 음수 수익률이 되어 하위로 간다 — 배수를 그대로 정렬할 때의 "음수 PER 이 최상위"
  문제를 피한다. `tests/factor/test_dsl.py::TestRegistry::test_multiples_are_inverted_for_scoring` 이
  `PER.invert is True` 와 `"1.0 /"` 문자열을 확인한다.
- **분기 플로우:** `netinc`·`revenue` 등은 한 분기 값이다. 스펙(`01-factor-spec.md` §1 #2)은 PER 을
  "분기 연율화" 라고 적지만 코드는 ×4 를 하지 않는다. 순위 기반 합성에서는 상수배가 순위를 바꾸지 않으므로
  표시값 차이일 뿐이다(VP-3). 다만 한 분기 플로우는 계절성이 있어 TTM 판(§4.3)과 랭킹이 다르다.
- **역수의 이중 나눗셈:** `1 / (mcap / x)` 는 `x == 0` 일 때 첫 나눗셈에서 NaN 이 되어 수익률 0 이 아니라
  NaN 이 된다. 순이익이 정확히 0 인 종목은 드물어 영향이 작다(VP-4). 수학적으로 같은 `x / mcap` 을 직접
  정의하면 사라진다.
- `PRR`(R&D), `PITR`(무형자산): 분모 0 이 흔해 NaN 이 많다. 둘 다 섹터 중립화가 **일별 그리드**에서
  돈다(AUDIT B-2 가 지적한 메모리·CPU 병목의 대상).
- `PACR = mcap / (netinc - ncfo)`: 역수 스코어는 `발생액 / 시총` 이고 direction +1 이다. 즉 **발생액이 클수록
  좋다**고 본다. 같은 엔진의 `AC_A`·`AC_E`·`ACCRUAL_CF`(direction −1, Sloan 1996)와 방향이 반대다(VP-2).
  노트("발생액 부호가 불안정해 해석 주의")는 부호 불안정만 말하고 방향 모순은 다루지 않는다.
- `PAR`, `PACR`, `PITR` 는 노트에 `[정의 추정]` 이 있다(스펙 §1 의 `[?]`).

### 4.3 `TTM_MULTIPLE_FACTORS`

- `mcap / ttm(x)` — 주석대로 분모에만 TTM 을 건다. `ttm(mcap/x)` 는 일별 그리드에 TTM 을 거는 것이라
  `GridError` 로 막힌다(`TTM.eval` → `_require_quarterly`).
- `ttm(x)` 는 플로우라 4분기 합(`rolling(4, min_periods=4).sum()`). 4분기가 다 있어야 값이 나온다.
- `derived_from` 이 기반 배수 이름을 가리킨다(메타데이터용).
- `tests/factor/test_production.py` 가 `PER_TTM` 을 합성 데이터 통합 테스트에 쓴다.

### 4.4 `NCAV`

- `(assetsc - liabilities) / mcap` — Graham 순유동자산 / 시총, direction +1. 1 을 넘으면 청산가치 미만.
- `assetsc - liabilities` 는 분기 BinOp 로 먼저 계산되고 승격된 뒤 `mcap` 으로 나뉜다. 대부분의 기업에서
  음수이고, 음수끼리의 순위(덜 음수일수록 좋음)도 의미가 있어 부호 문제는 없다.

### 4.5 `DIV_YIELD`, `SHAREHOLDER_YIELD`

- `DIV_YIELD = ttm(-ncfdiv) / mcap`. `-F.ncfdiv` 는 `UnaryOp` 라 `TTM._is_stock` 이 거짓 → 4분기 합(플로우로
  처리, 올바름). 무배당 종목은 `ncfdiv = 0` 이면 수익률 0, 벤더가 NaN 으로 주면 NaN.
- `SHAREHOLDER_YIELD = ttm((-ncfdiv) + (-ncfcommon)) / mcap`. 자사주매입(유출, 음수)을 양의 환원으로,
  증자(유입, 양수)를 음의 기여로 잡는다. 노트가 이를 의도된 동작으로 명시하고 스펙 §1 "주주수익률" 과 같다.
- 두 항목 중 하나라도 NaN 이면 합이 NaN 이다(`operator.add`). `ncfcommon` 을 보고하지 않는 종목은
  배당을 줘도 주주수익률이 없다.
- 분자 TTM 은 4분기 합, 분모는 당일 시총. 기간 정합은 맞다.

### 4.6 `PEG_TTM`

- 평가 순서:
  1. `mcap / ttm(netinc)` → 일별 PER(TTM).
  2. `ttm(epsdil)` → 분기, `.yoy()` → `(ttm_t - ttm_{t-4}) / abs(ttm_{t-4})`(분기 그리드 `Growth`, 분모 abs).
  3. `× 100` → 분기. 4. 일별 PER ÷ 분기 성장률 → 승격 후 `_safe_div`.
  5. `scoring_expr`: invert 없음 → 윈저 1% → 부호 반전(direction −1).
- **노트·스펙과 다른 점(VP-1):**
  - 노트와 스펙(`01-factor-spec.md` §1 "PEG 두 정의")은 "성장률 ≤ 0 이면 NaN" 이라고 적지만 **코드에 그런
    처리가 없다.** 성장률이 음수면 PEG 가 음수, 부호 반전 후 큰 양수가 되어 **최상위**로 랭크된다.
    적자(PER < 0)이면서 EPS 가 개선된 종목도 PEG 음수 → 최상위다. 모듈 docstring 이 배수형에 대해 경고한
    "음수 배수가 가장 싼 주식으로 올라온다" 문제가 PEG 에서 그대로 재현된다.
  - 스펙의 PEG_TTM 은 "3년 EPS CAGR" 인데 코드는 **1년**(TTM EPS 의 전년 대비) 성장률이다.
- 성장률이 0 근처면 PEG 가 ±폭발하고 윈저가 양 끝을 자른다. 순위 합성에서는 양 끝이 동률이 될 뿐이다.
- `results/analysis/ic_all.csv` 의 `PEG_TTM` IC −0.0048(순위 하위권). 출하 설정 중 이 팩터를 쓰는 것은 없다.

### 4.7 `PEG_FWD`

- `requires` 에 `"FMP"` 가 있어 `StrategyConfig.resolved_factors`·`FactorRegistry.available` 이 항상 걸러낸다.
  FMP 수집 경로가 연결되어 있지 않다(AUDIT D-1: `FMPProvider` 미참조, `estimates` 테이블 항상 빔).
- 평가된다면 `eps_growth_fwd` 는 `availability_by_source["FMP"]` 로 승격되고, 그 프레임이 없으면
  SF1 기본 availability 로 폴백한다(`PanelContext._avail_for`). FMP 의 성장률이 이미 백분율인지 비율인지
  코드·문서에 기록이 없어 `× 100` 의 정합을 확인할 수 없다. 음수 성장 처리는 PEG_TTM 과 같은 문제를 갖는다.
- `tests/factor/test_dsl.py::TestRegistry::test_unsubscribed_datasets_disable_factors` 가 FMP 미구독 시
  비활성화를 고정한다.

### 4.8 통화 혼합 — 시총(USD) ÷ 보고통화 재무

- 이 파일의 배수·수익률은 전부 `mcap`(DAILY `marketcap`, USD)과 SF1 필드를 섞는다. 스키마에서 USD 환산본을 쓰는
  SF1 필드는 `debt`(=`debtusd`)·`cashneq`(=`cashnequsd`) 둘뿐이고, `netinc`·`revenue`·`fcf`·`equity`·`assets` 등은
  벤더 원시 필드다(`factor/data/schema.py`). 원시/USD 두 변형이 공존한다는 사실은 코드가 직접 기록한다
  (`factor/data/provider.py::normalize_columns` docstring: "벤더가 같은 항목의 원시/USD 변형을 함께 줄 때
  (debt & debtusd, cashneq & cashnequsd …) USD 표준화 컬럼이 항상 우선").
- 원시 필드가 **보고통화**라면(벤더 문서상 `fxusd`·`revenueusd`·`equityusd` 등 USD 변형이 따로 있는 이유), 외국 통화로
  보고하는 종목(20-F/40-F 발행인)의 `PER = mcap(USD) / netinc(엔·유로 …)` 는 환율만큼 틀린다. 엔화(약 150엔/달러) 보고 종목이면
  E/P 가 약 150배로 부풀어 가치 팩터 최상위를 차지한다(유로·캐나다달러처럼 환율이 1 근처면 오차가 작다). 유니버스는 중국 소재지만 빼고(`exclude_china`)
  ADR·외국 발행인을 빼지 않는다(`02-universe-spec.md` "ADR / 이중상장 중복 제거 — 미구현").
- 같은 혼합이 `quality.py`(`DEBT_RATIO = debtusd / equity(원시)`, `OPINC_DEBT`), `value_ev.py`(`EV(USD) / x(원시)`),
  `oap.py`(`ASSETS_TO_MARKET`, `COMPOSITE_DEBT_ISSUANCE`), `experimental.py`(`RND_MCAP`, `NOA` 의 `cashneq`·`debt`
  대 원시 `assets`)에 있다.
- 원시 필드의 통화는 레포에 실측 기록이 없다. CLAUDE.md §4 에 따라 비USD 보고 종목 하나로 SF1 원시값과 USD 변형을
  대조해 `04-data-contract.md` 에 남기고, 그 결과에 따라 USD 변형 사용 또는 비USD 보고 종목 제외를 정한다(VP-5).

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT ID |
|---|---|---|---|
| Medium | `factor/library/value_price.py::PEG_TTM` | 노트·스펙의 "성장률 ≤ 0 이면 NaN" 이 구현되어 있지 않다. 음수 PEG(EPS 감소 흑자 기업, EPS 개선 적자 기업)가 direction −1 을 거쳐 **최상위**로 랭크된다. 또 스펙은 3년 EPS CAGR 인데 코드는 1년 성장률이다. 분모·PER 이 0 이하인 셀을 NaN 으로 두는 가드가 필요하다. (VP-1) | 신규 |
| Medium | `factor/library/value_price.py` 전 배수·수익률 (→ `factor/data/schema.py` 의 필드 매핑) | `mcap`·`debt`·`cashneq` 는 USD 환산본, `netinc`·`revenue`·`equity`·`assets` 등은 벤더 원시 필드다. 원시 필드가 보고통화라면 외국 통화 보고 종목의 배수가 환율만큼 틀리고(엔화 보고 종목이면 E/P 가 약 150배) 가치 팩터 상위를 차지한다. 유니버스는 이런 종목을 빼지 않는다. 원시 필드 통화의 실측이 레포에 없다 — §4 에 따라 먼저 확인한다. 같은 혼합이 `quality.py`·`value_ev.py`·`oap.py`·`experimental.py` 에도 있다. (VP-5) | 신규 |
| Low | `factor/library/value_price.py::PACR` | 역수 스코어 `발생액/시총` 이 direction +1 이라 발생액이 클수록 좋다고 본다. `AC_A`·`ACCRUAL_CF` 등 같은 엔진의 발생액 팩터(direction −1)와 정반대다. `value_ev.py::EV_AC` 도 같다. (VP-2) | 신규 |
| Low | `factor/library/value_price.py::PER` 등 분기 배수 | 스펙은 PER 을 "분기 연율화" 라 적지만 코드는 한 분기 순이익을 그대로 쓴다. 순위 합성에는 영향이 없고 표시값만 다르다. 문서나 코드 중 하나를 맞춘다. (VP-3) | 신규 |
| Low | `factor/library/value_price.py` 배수형 전체(`FactorSpec.scoring_expr` 의 `1.0 / expr`) | 역수를 `1 / (mcap / x)` 로 구해 `x == 0` 이면 수익률 0 이 아니라 NaN 이 된다. (VP-4) | 신규 |
| Low | `factor/library/value_price.py::PEG_FWD` | FMP 데이터 경로가 없어 도달 불가. | D-1 |
| (참고) | `factor/library/value_price.py::PRR`, `::PITR`, `::SIZE`, `::PFCR` | 일별 그리드 중립화·윈저의 D 행 전체 계산 비용. | B-2 |

## 6. 테스트 커버리지

- `tests/factor/test_dsl.py::TestRegistry::test_multiples_are_inverted_for_scoring` — `PER.invert` 와 역수 표현식.
- `tests/factor/test_dsl.py::TestRegistry::test_unsubscribed_datasets_disable_factors` — `PER` 활성, `PEG_FWD`
  비활성.
- `tests/factor/test_production.py` — `PER_TTM` 을 백테스트·walk-forward·CLI 에서 실행(값 검증 아님).
- `tests/factor/test_promote_cache.py` — `SIZE` 이름을 승격 캐시 테스트에 쓴다.
- `tests/factor/test_dsl.py` 에 `PEG` 문자열이 있지만 `PEG_FWD` 비활성 확인뿐이다. `PEG_TTM` 의 부호 처리는
  테스트되지 않는다.
- **값 검증이 없는 것:** `PBR`, `PSR`, `POR`, `PCR`, `PFCR`(E안), `PGPR`, `PRR`, `PAR`, `PACR`, `PITR`, `NCAV`,
  `DIV_YIELD`, `SHAREHOLDER_YIELD`, `PEG_TTM`.
- **공백(우선순위 순):**
  1. `PEG_TTM`: 음수 성장·음수 PER 셀이 NaN 이 되는지(지금은 최상위, VP-1).
  2. `PFCR` 의 승격 시점: `fcf` 공시일 전에는 이전 분기 값이 쓰이는지(기존 PIT 테스트 —
     `test_dsl.py::TestPointInTime`, `test_production.py` 의 PIT 테스트 — 는 단일 필드·필터만 본다).
  3. `SHAREHOLDER_YIELD` 의 부호(자사주매입 → 양, 증자 → 음)와 한쪽 NaN 시 동작.
