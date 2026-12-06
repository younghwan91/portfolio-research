# `src/opt_portfolio/factor/library/flow_proxy.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 교차 참조 ID 는 `AUDIT_MASTER.md`(2026-12-06) 의 것이다.

## 1. 역할과 위치

- **서브시스템:** 팩터 엔진 라이브러리. 카테고리 `flow_proxy` 의 5개 팩터 — KRX 투자자별 수급(개인·기관·외인
  순매수강도)의 **미국식 대체 신호**(13F 기관 보유, Form 4 내부자 거래, 공매도 잔고)를 등록한다.
  모듈 docstring 이 대체 관계와 공시 지연(13F 45일, Form 4 2영업일, 공매도 약 8일)을 표로 정리한다.
- **이 모듈을 import 하는 곳:** `factor/library/__init__.py` 만. `KRX_PROXY_MAP` 은 참조 0(AUDIT D-2).
- **이 모듈이 import 하는 것:** `factor.dsl.expr.F`, `factor.dsl.registry.factor`.
- **import 시 부수효과:** `factor(...)` 5번 → `REGISTRY` 등록.
- **도달 가능성:** 출하 전략 설정은 전부 `subscribed` 가 SF1·SEP 뿐이다(`grep -rln '"SF3"\|"SF2"' configs/` → 없음).
  그래서 이 파일의 5개는 `StrategyConfig.resolved_factors` 에서 모두 걸러진다. FMP 의존 2개는 데이터 경로
  자체가 없다(AUDIT D-1). `results/analysis/ic_all.csv` 에도 5개 모두 없다.

## 2. 공개 API

| 모듈 이름 | 등록명 | 식 | 그리드 | direction | requires |
|---|---|---|---|---|---|
| `INST_HOLD_CHG` | `INST_HOLD_CHG` | `qoq(inst_shares / sharesbas)` | 분기 | +1 | SF3, SF1 |
| `INST_HOLDER_CHG` | `INST_HOLDER_CHG` | `qoq(inst_holders)` | 분기 | +1 | SF3 |
| `INSIDER_NET_BUY` | `INSIDER_NET_BUY` | `ttm(insider_net_shares) / sharesbas` | 분기 | +1 | SF2, SF1 |
| `SHORT_INT_CHG` | `SHORT_INT_CHG` | `neg(pct21(short_interest / sharesbas))` | 일별 | +1 | FMP, SF1 |
| `INST_SHORT_COMBO` | `INST_SHORT_COMBO` | `zscore(qoq(inst_shares / sharesbas)) − zscore(pct21(short_interest / sharesbas))` | 일별 | +1 | SF3, FMP, SF1 |
| `KRX_PROXY_MAP` | — | `dict[str, str]` 한글 원 팩터명 → 프록시 팩터명(5쌍, `TURNOVER` 는 `price.py`) | — | — | — |

모두 기본 윈저 1%, 중립화 없음.

## 3. 데이터 흐름

### 3.1 입력

| 표준 필드 | 원천 | kind / 그리드 | 공시일(avail) |
|---|---|---|---|
| `inst_shares` | SF3A `shrunits` (어댑터 리네임 `_SF3A_RENAME`) | stock / 분기 | `calendardate + 45일` (어댑터가 부여, `FILING_LAG_13F_DAYS`) — 같은 분기의 모든 종목이 **같은 날** |
| `inst_holders` | SF3A `shrholders` | stock / 분기 | 같음 |
| `insider_net_shares` | SF2 거래 단위를 `_aggregate_insiders` 가 (티커, 공시일의 분기말) 로 합산 | flow / 분기 | `calendardate + 3일` |
| `sharesbas` | SF1 `sharesbas` | stock / 분기 | SF1 `datekey`(종목마다 다름) |
| `short_interest` | FMP | stock / 일별 | 없음(일별) — 수집 경로 없음 |

`PITStore.build_context` 가 `availability_by_source` 에 `"SF3"`·`"SF2"` 프레임을 넣고, `Field.eval` →
`PanelContext._avail_for(spec.source)` 가 소스별 공시일을 붙인다.

### 3.2 변환

```text
INST_HOLD_CHG:
  inst_shares (avail=SF3) / sharesbas (avail=SF1)
    → BinOp: 같은 분기 그리드 outer align, avail = element-wise max(SF3, SF1)
    → Growth(1): (r_t − r_{t−1}) / abs(r_{t−1})
    → scoring: winsor(0.01) on calendardate 행  → eval_daily: to_daily(avail = max)
INST_HOLDER_CHG:
  inst_holders → Growth(1) → winsor(행) → to_daily(avail = SF3, 분기말+45일)
INSIDER_NET_BUY:
  insider_net_shares → TTM(rolling 4 sum, flow) → / sharesbas → avail = max(SF2, SF1)
SHORT_INT_CHG:
  short_interest(일별) / sharesbas(분기 → to_daily(SF1 avail)) → pct_change(21) → neg
INST_SHORT_COMBO:
  zscore_분기(qoq(inst/shares))  − zscore_일별(pct21(short/shares))
    → _align: 분기 z 를 to_daily(max avail) 로 승격 → 일별 차
```

- **혼합 소스 PIT:** `Panel` docstring 과 `_merge_avail` 이 "가장 늦게 공시된 피연산자가 가용 시점을 정한다"를
  구현한다. `tests/factor/test_production.py::TestStore::test_mixed_source_expression_uses_latest_availability` 가
  고정한다.
- **13F 공시일 가정:** SF3 에는 공시일이 없어 어댑터가 분기말 + 45일을 붙인다(법정 기한, 보수적).
- **내부자 공시일:** `_aggregate_insiders` 는 공시일(`filingdate`)이 속한 분기말을 calendardate 로, 그 +3일을
  datekey 로 둔다. 분기 중 공시분이 분기말 이후에야 보이므로 신호가 최대 한 분기 늦지만 look-ahead 는 없다.
  청크 단위 합산이 부분합만 남기는 문제는 AUDIT 1-4(High)다.
- **분기 그리드 꼬리:** `INST_HOLDER_CHG` 는 SF3 단독이라 한 calendardate 행의 모든 종목이 같은 날 공시된 것으로
  처리된다 — 분기 그리드 윈저가 미래를 보지 않는다. 반면 `INST_HOLD_CHG`·`INSIDER_NET_BUY` 는 SF1 `sharesbas`
  와 섞여 avail 이 종목마다 다르므로 `quality.py` 리뷰 QL-1 의 윈저 경로가 해당한다. `INST_SHORT_COMBO` 의
  분기 `zscore()` 는 윈저보다 강하게(행 평균·표준편차 전체) 나중 공시분을 쓴다.

## 4. 심층 리뷰

### 4.1 `INST_HOLD_CHG`

- 기관 보유비중 `inst_shares / sharesbas` 의 전분기 대비 **변화율**(퍼센트포인트 변화가 아님). 보유비중이
  1% → 2% 면 +100%, 50% → 51% 면 +2% 다. 저보유 종목의 작은 변화가 크게 잡힌다.
- 스펙(`01-factor-spec.md` §4.5 #90)은 "13F 보유주식수 QoQ 변화율" 이라 적는데 코드는 **보유비중**의
  변화율이다(FP-2).
- `sharesbas` 의 분할 미조정 가능성(`experimental.py` 리뷰 EX-1): 분할 분기에 13F 집계(분할 후 주식수)와
  SF1 주식수의 기준 시점이 어긋나면 비율이 튄다.
- 분모 `sharesbas` 0·NaN → NaN. 13F 보고가 없는 종목(소형주)은 `inst_shares` NaN → NaN.

### 4.2 `INST_HOLDER_CHG`

- `inst_holders` 의 QoQ 성장률. 보고 기관 수가 0 → n 이면 분모 0 → NaN(신규 편입 순간이 빠진다).
- 노트 "소형주에서 더 유효" 는 문헌 근거 표기가 없다.

### 4.3 `INSIDER_NET_BUY`

- `ttm(insider_net_shares) / sharesbas` — 최근 4개 분기(공시일 기준) 순매수 주식수 합 / 발행주식수.
  `insider_net_shares` 는 스키마상 flow 라 `TTM` 이 4분기 합을 낸다.
- 스펙 §4.5 #89 는 "**90일** 내부자 순매수 주식수 / 유통주식수" 다. 코드는 4분기(약 1년)다(FP-2).
- `rolling(4, min_periods=4)` 라 4개 분기 **행이 모두 있어야** 한다. 내부자 거래가 없는 분기는 SF2 에 행이 없어
  (`_aggregate_insiders` 는 거래가 있는 분기만 만든다) `pivot_table` 후 NaN 이고, 그래서 **한 분기라도 거래가
  없으면 TTM 이 NaN** 이다. 거래 없음 = 0 이 아니라 결측으로 처리된다. 내부자 거래가 드문 종목은 대부분 NaN 이다.
- 부호: `transactionshares` 매수 양수/매도 음수(어댑터 주석의 Sharadar 규약). direction +1 은 순매수 = 긍정.
  노트가 "부호 방향을 IC 로 반드시 확인할 것" 이라고 적는다.
- AUDIT 1-4 의 청크 부분합 문제가 이 팩터의 값을 직접 틀리게 한다.

### 4.4 `SHORT_INT_CHG`

- `-(short_interest / sharesbas).pct_change(21)` — 공매도 잔고 비율의 21거래일 변화율, 부호 반전.
- `short_interest` 는 FMP 일별 필드이고 FMP 수집 경로가 없다(AUDIT D-1). `requires` 에 FMP 가 있어 항상
  비활성. `tests/factor/test_dsl.py::TestRegistry::test_unsubscribed_datasets_disable_factors` 가 고정한다.
- 공매도 잔고는 격주 공시인데 일별 그리드에서 `pct_change(21)` 을 쓰므로, 공시일 사이에는 pad 된 값의 0 변화가
  섞인다. `pct_change` 기본 fill_method 문제는 `price.py` 리뷰 PR-4.
- 공매도 잔고의 공시 지연(약 8일)을 반영하는 avail 이 일별 필드에는 없다 — 일별 필드는 `Panel.avail` 을
  갖지 않는다. 데이터가 들어오면 수집 날짜가 아니라 기준일로 적재될 경우 look-ahead 가 된다. 지금은 경로가
  없어 가설이다.

### 4.5 `INST_SHORT_COMBO`

- `zscore()`(분기 그리드, calendardate 행) − `zscore()`(일별 그리드, 거래일 행). 두 z 점수의 횡단면이 다르다
  (분기 행의 모든 13F 보고 종목 vs 그날의 모든 종목).
- 분기 z 는 행 평균·표준편차에 나중 공시분(SF1 `sharesbas` 가 늦은 종목)을 담는다(QL-1 계열).
- 모듈 docstring 은 이 팩터를 "기관/외인순매수강도 슬롯의 대체" 라 부르면서 "**같은 것이라고 주장하지 않는다**"
  고 적는다 — 일관된 태도다.
- FMP 의존이라 도달 불가(AUDIT D-1).

### 4.6 `KRX_PROXY_MAP`

- 한글 원 팩터명 → 프록시 팩터명 문자열 매핑. "문서화 및 UI 라벨링용" 이지만 TUI·CLI·리포트 어디에서도
  참조하지 않는다(AUDIT D-2).
- 값 `"TURNOVER"` 는 이 모듈이 아니라 `price.py` 의 팩터다. 이름이 바뀌어도 이 매핑은 검사되지 않는다.

### 4.7 카테고리 분리 주장

- 모듈 docstring: "별도 카테고리(`flow_proxy`)로 분리해 다른 팩터와 동일 가중으로 섞이지 않게 한다."
  그러나 합성 경로 `FactorPipeline.scores` → `composite_score` 는 **팩터 단위** 균등(또는 지정) 가중이다.
  카테고리 단위 합성 `composite_by_category` 는 참조 0 이다(AUDIT D-2). 즉 카테고리 분리는 메타데이터일 뿐
  가중에 영향을 주지 않는다(FP-3).

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT ID |
|---|---|---|---|
| High | `factor/library/flow_proxy.py::INSIDER_NET_BUY` (어댑터 `factor/data/sharadar.py::_aggregate_insiders`) | 내부자 순매수 분기 합계가 청크·페이지 단위 부분합으로 저장된다. | 1-4 |
| Low | `factor/library/flow_proxy.py::INSIDER_NET_BUY` | 내부자 거래가 없는 분기가 0 이 아니라 결측이라 `ttm` 의 `min_periods=4` 때문에 4분기 중 한 분기만 비어도 NaN 이다. 거래가 드문 종목 대부분이 팩터에서 빠진다. (FP-1) | 신규 |
| Low | `factor/library/flow_proxy.py::INSIDER_NET_BUY`, `::INST_HOLD_CHG` | 스펙(`01-factor-spec.md` §4.5)과 정의가 다르다: 내부자 창이 90일이 아니라 4분기, 기관 신호가 보유주식수가 아니라 보유비중의 변화율. (FP-2) | 신규 |
| Low | `factor/library/flow_proxy.py` 모듈 docstring | "별도 카테고리로 분리해 동일 가중으로 섞이지 않게 한다" 는 주장을 코드가 구현하지 않는다(합성은 팩터 단위, `composite_by_category` 미사용). (FP-3) | 신규(D-2 관련) |
| Low | `factor/library/flow_proxy.py::SHORT_INT_CHG`, `::INST_SHORT_COMBO` | FMP 수집 경로가 없어 도달 불가. | D-1 |
| Low | `factor/library/flow_proxy.py::KRX_PROXY_MAP` | 참조 0. | D-2 |
| (참고) | `factor/library/flow_proxy.py::INST_HOLD_CHG`, `::INSIDER_NET_BUY`, `::INST_SHORT_COMBO` | SF1 과 섞인 분기 그리드 윈저·z 점수의 PIT 누수. `quality.py` 리뷰 QL-1. | 신규(QL-1 과 동일 원인, 중복 집계 안 함) |
| (참고) | `factor/library/flow_proxy.py::INST_HOLD_CHG`, `::INSIDER_NET_BUY` | 분모 `sharesbas` 의 분할 미조정 가능성. `experimental.py` 리뷰 EX-1. | 신규(EX-1 과 동일 원인, 중복 집계 안 함) |

## 6. 테스트 커버리지

- `tests/factor/test_dsl.py::TestRegistry::test_unsubscribed_datasets_disable_factors` — `SHORT_INT_CHG` 가
  FMP 미구독에서 비활성.
- `tests/factor/test_production.py::TestStore::test_source_specific_availability`,
  `::test_mixed_source_expression_uses_latest_availability` — SF3 공시일 오버라이드와 혼합 소스 max 규칙(이 파일의
  팩터 이름이 아니라 같은 필드로 검증).
- `tests/factor/test_production.py::TestProviderAdapters::test_insider_aggregation_sums_quarter` — `_aggregate_insiders`
  의 분기 합산(AUDIT 1-4 는 청크 경계 문제라 이 테스트로 잡히지 않는다).
- **이 파일의 팩터를 평가하는 테스트는 없다**(`grep -rn "INST_\|INSIDER\|KRX_PROXY" tests` → 없음).
- **공백:**
  1. `INSIDER_NET_BUY` 의 결측 분기 처리(0 vs NaN, FP-1).
  2. `INST_HOLDER_CHG` 가 분기말 + 45일 전에는 보이지 않는지.
