# `src/opt_portfolio/factor/library/experimental.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 교차 참조 ID 는 `AUDIT_MASTER.md`(2026-12-06) 의 것이다.

## 1. 역할과 위치

- **서브시스템:** 팩터 엔진 라이브러리. 문헌 근거로 직접 조립한 **미검증 실험 팩터** 10개를 등록한다.
  모듈 docstring 의 원칙: 왜 작동해야 하는지 먼저 적는다, 회계 항목 차분은 `x - x.lag(n)` 로 쓴다(`.qoq()` 는
  분모 0·음수에서 폭발), 섹터 편향이 심한 항목은 중립화한다. 팩터 연구소(`scripts/factor_lab.py`)가 10분할·IC 로
  거른다.
- **카테고리:** 별도 카테고리가 없고 `quality`(9개)·`value_price`(1개, `RND_MCAP`)로 들어간다. 그래서
  `REGISTRY.by_category("quality")` 결과에서 정식 팩터와 구분되지 않는다.
- **이 모듈을 import 하는 곳:** `factor/library/__init__.py` 만.
- **이 모듈이 import 하는 것:** `factor.dsl.expr.{Expr, F}`, `factor.dsl.registry.factor`.
- **import 시 부수효과:** `factor(...)` 10번 → `REGISTRY` 등록.

## 2. 공개 API

| 모듈 이름 | 등록명 | 식 | 그리드 | direction | 꼬리 | requires | 인용 |
|---|---|---|---|---|---|---|---|
| `CBOP` | `CBOP` | `(gp − Δ₄receivables − Δ₄inventory + Δ₄liabilitiesc) / assets` | 분기 | +1 | winsor | SF1 | Ball·Gerakos·Linnainmaa·Nikolaev 2016 |
| `ACCRUAL_CF` | `ACCRUAL_CF` | `(netinc − ncfo) / assets` | 분기 | −1 | winsor | SF1 | Sloan 1996 |
| `NOA` | `NOA` | `((assets − cashneq) − (liabilities − debt)) / lag4(assets)` | 분기 | −1 | winsor | SF1 | Hirshleifer·Hou·Teoh·Zhang 2004 |
| `NET_ISSUANCE` | `NET_ISSUANCE` | `Δ₄sharesbas / lag4(sharesbas)` | 분기 | −1 | winsor | SF1 | Daniel·Titman 2006 |
| `EXT_FINANCE` | `EXT_FINANCE` | `(ncfcommon + ncfdebt) / assets` | 분기 | −1 | winsor | SF1 | Bradshaw·Richardson·Sloan 2006 |
| `CAPEX_INTENSITY` | `CAPEX_INTENSITY` | `−capex / assets` | 분기 | −1 | winsor + 섹터 중립 | SF1 | Titman·Wei·Xie 2004 |
| `RND_MCAP` | `RND_MCAP` | `ttm(rnd) / mcap` | 일별 | +1 | winsor + 섹터 중립 | SF1, SEP | Chan·Lakonishok·Sougiannis 2001 |
| `SBC_REVENUE` | `SBC_REVENUE` | `ttm(sbcomp) / ttm(revenue)` | 분기 | −1 | winsor + 섹터 중립 | SF1 | (실무 관찰) |
| `SGNA_GP` | `SGNA_GP` | `ttm(sgna) / ttm(gp)` | 분기 | −1 | winsor | SF1 | (가설) |
| `TAX_EBIT` | `TAX_EBIT` | `ttm(taxexp) / ttm(ebit)` | 분기 | +1 | winsor | SF1 | Lev·Nissim 2004 |

`Δ₄x = x − lag4(x)`. 비공개: `_SEP = ("SF1", "SEP")`(이름과 달리 SF1 을 포함), `_delta(expr, periods=4)`.

| 헬퍼 | 시그니처 | 계약 |
|---|---|---|
| `_delta` | `(expr: Expr, periods: int = 4) -> Expr` | `expr − expr.lag(periods)`. 분기 그리드에서 4행 = 전년 동기. 그리드 검사 없음. `oap.py::_delta` 와 같은 이름·같은 본문의 별도 정의다. |

## 3. 데이터 흐름

### 3.1 입력

SF1 ARQ 분기 필드: 플로우 `gp`, `netinc`, `ncfo`, `ncfcommon`, `ncfdebt`, `capex`, `rnd`, `sbcomp`, `revenue`,
`sgna`, `taxexp`, `ebit`(한 분기, 달러; `capex`·`ncfcommon` 은 유출이 음수 — 모듈 주석). 스톡 `receivables`,
`inventory`, `liabilitiesc`, `assets`, `cashneq`(=`cashnequsd`), `liabilities`, `debt`(=`debtusd`),
`sharesbas`(주식수). 일별 `mcap`(DAILY, 달러).

### 3.2 변환

```text
분기 팩터 (9개):
  SF1 필드 → (TTM | Shift | BinOp) → 분기 Panel(avail = SF1 datekey)
  scoring_expr: winsor(0.01) [+ neutralize(sector)] [→ 부호 반전] — calendardate 행 단위
  eval_daily → to_daily(avail)
RND_MCAP:
  ttm(rnd) (분기) / mcap (일별) → ttm(rnd) 를 to_daily → 일별 비율
  scoring_expr: winsor, neutralize(sector) — 일별 행 단위 (AUDIT B-2 의 비용 대상)
```

- **PIT:** 모든 `lag`·`ttm` 은 과거 행 참조다. 분기 팩터 9개는 꼬리가 분기 그리드에서 돌아 `quality.py` 리뷰
  QL-1 이 해당한다(`CAPEX_INTENSITY`·`SBC_REVENUE` 는 섹터 중립화까지 분기 그리드에서). `RND_MCAP` 는 일별이라
  해당하지 않는다.
- **NaN:** `_delta` 는 4분기 전 값이 필요. TTM 은 4분기 연속 필요. `CBOP` 는 다섯 항목 중 하나라도 NaN 이면 NaN
  — 재고가 없는 서비스 기업이 `inventory` 를 NaN 으로 보고하면 CBOP 가 사라진다(벤더가 0 을 주는지 NaN 을
  주는지는 코드·문서에 기록이 없다).

## 4. 심층 리뷰

### 4.1 `CBOP` — 현금기반 영업수익성

- 코드: `(gp − Δ₄receivables − Δ₄inventory + Δ₄liabilitiesc) / assets`.
- Ball·Gerakos·Linnainmaa·Nikolaev(2016, JFE)의 cash-based operating profitability 는 **영업수익성**(매출 − 매출원가
  − 판관비(R&D 제외)) 에서 운전자본 발생액(Δ매출채권, Δ재고, Δ선급비용 증가분을 빼고 Δ이연수익, Δ매입채무,
  Δ미지급비용 증가분을 더함)을 조정하고 총자산으로 나눈다. 코드와의 차이(EX-2):
  1. 출발점이 **매출총이익**(`gp`)이다. 판관비를 빼지 않는다 — Novy-Marx GP 의 현금판이지 Ball et al. 의
     OP 현금판이 아니다. docstring 은 "GP_A 의 발생액 제거판" 이라 적어 의도는 GP 기반임을 밝히지만,
     인용한 논문의 정의와는 다르다.
  2. 부채 쪽 조정에 **유동부채 전체**(`liabilitiesc`)를 쓴다. 유동부채에는 단기차입금·유동성장기부채(재무활동)가
     들어 있어, 단기 차입이 늘면 "현금 이익"이 늘어난다.
  3. **기간 불일치:** `gp` 는 한 분기 플로우인데 Δ 항목은 4분기(1년) 잔액 변화다. 연간 GP 대비 연간 발생액이 아니라
     분기 GP 대비 연간 발생액이라 발생액 비중이 약 4배로 커진다. TTM(`gp.ttm()`)을 쓰거나 Δ 를 1분기로 맞춰야 한다.
- 분모 `assets` 는 기말 잔액(논문은 총자산, 일부 구현은 기초).
- `docs/factor-library.md` 의 예제 코드는 `CBOP` 를 `direction=1, neutralize=("sector",)` 로 보여 주지만 실제 정의에는
  중립화가 없다(EX-6).

### 4.2 `ACCRUAL_CF`

- `(netinc − ncfo) / assets`, direction −1. `quality.py::AC_A`(분모 `avg_balance(assets)`)와 분모만 기말/평균으로
  다르다. 두 팩터의 순위 상관은 매우 높을 수밖에 없고, 둘 다 탐색 풀에 있으면 같은 신호가 두 번 시도된다(EX-4).
- docstring 의 근거(Sloan 1996)는 맞다.

### 4.3 `NOA`

- `((assets − cashneq) − (liabilities − debt)) / lag4(assets)`. 영업자산 = 총자산 − 현금, 영업부채 = 총부채 − 차입금.
  Hirshleifer et al.(2004) 의 영업부채는 총자산 − 단기·장기 차입금 − 소수주주지분 − 우선주 − 보통주자본이다.
  코드의 `liabilities − debt` 는 소수주주지분·우선주를 영업부채로 보지 않는 점만 다르고 근사로 타당하다.
- 분모는 **전년 동기** 총자산(`lag(4)`) — 논문의 "lagged total assets" 와 같다.
- direction −1(NOA 가 클수록 이후 수익률 낮음).

### 4.4 `NET_ISSUANCE`

- `(sharesbas_t − sharesbas_{t−4}) / sharesbas_{t−4}`, direction −1.
- **분할 조정이 없다(EX-1).** 코드베이스 어디에도 `sharefactor` 적재나 주식수 분할 조정이 없다
  (`grep -rn sharefactor src/` → 없음). ARQ `sharesbas` 가 공시 당시 주식수라면, 4분기 사이 2:1 분할이 +100%
  "발행"으로 읽혀 분할 기업이 최하위로 간다. 주식분할은 보통 주가 상승 후에 하므로 모멘텀과 음의 상관을 만드는
  체계적 오류가 된다.
  - 벤더가 ARQ `sharesbas` 를 소급 분할 조정해서 주는지는 레포에 실측 기록이 없다. CLAUDE.md §4("추측해서 코드를
    쓰지 않는다 … 실계정으로 확인하고 `04-data-contract.md` 에 실측을 남긴다")에 따라 확인이 먼저다.
  - 같은 필드를 쓰는 곳: `_composites.py::piotroski_f_expr`(신주발행 항목), `flow_proxy.py::INST_HOLD_CHG`·
    `::INSIDER_NET_BUY`(분모).
- Daniel·Titman(2006) 의 composite issuance 는 시가총액 변화에서 수익률 기여를 뺀 5년 지표이고, 이 코드는 1년
  주식수 변화(Pontiff·Woodgate 2008 형태)에 가깝다. docstring 의 인용과 식이 다르다.

### 4.5 `EXT_FINANCE`

- `(ncfcommon + ncfdebt) / assets`, direction −1. Bradshaw·Richardson·Sloan(2006) 의 ΔXFIN(순주식조달 + 순부채조달,
  평균 총자산 대비, 연간)의 분기판. 분자는 한 분기 플로우, 분모는 기말 총자산.
- `ncfcommon` 은 자사주매입이 음수라 매입 기업은 값이 작아져(좋음) 의도대로다.
- 둘 중 하나가 NaN 이면 NaN.

### 4.6 `CAPEX_INTENSITY`

- `−capex / assets`. 모듈 주석: Sharadar `capex` 는 음수라 부호를 뒤집어 투자 강도(양수)로 만든다.
  분기 플로우, 섹터 중립화(분기 그리드), direction −1.
- `oap.py::GR_CAPX` docstring 이 "우리 10분할에서 수준 버전은 실패했다" 고 이 팩터를 언급한다.

### 4.7 `RND_MCAP`

- `ttm(rnd) / mcap`, direction +1, 섹터 중립화(일별 그리드). Chan et al.(2001) 의 R&D/시가총액.
- R&D 미보고 기업은 NaN. 이 파일에서 유일한 일별 팩터라 중립화 비용이 크다(AUDIT B-2).

### 4.8 `SBC_REVENUE`, `SGNA_GP`, `TAX_EBIT`

- 셋 다 TTM/TTM 비율이라 기간 정합은 맞다.
- `SBC_REVENUE`: direction −1, 섹터 중립. 매출 TTM 이 0 이면 NaN.
- `SGNA_GP`: direction −1. **매출총이익 TTM 이 음수면 비율이 음수 → 부호 반전 후 최상위**다. 원가가 매출보다 큰
  기업이 "판관비 효율이 가장 좋은" 기업으로 랭크된다(EX-3).
- `TAX_EBIT`: direction +1. Lev·Nissim(2004) 은 **과세소득(세무상 이익) 대 장부이익** 비율을 쓰며, 법인세비용
  (이연법인세 포함)은 그 대용이다. EBIT 와 세금이 둘 다 음수(적자 + 환급)면 양수가 되어 흑자 기업과 섞인다(EX-3).

### 4.9 `_delta`, `_SEP`

- `_delta` 는 그리드 검사를 하지 않는다. 일별 child 에 쓰면 4거래일 차분이 된다. 현재 호출은 전부 분기 스톡 필드다.
- `_SEP` 라는 이름이 SEP 만 뜻하는 것처럼 보이지만 `("SF1", "SEP")` 다. `RND_MCAP` 에만 쓰인다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT ID |
|---|---|---|---|
| Medium | `factor/library/experimental.py::NET_ISSUANCE` (같은 필드: `_composites.py::piotroski_f_expr`, `flow_proxy.py::INST_HOLD_CHG`, `::INSIDER_NET_BUY`) | 주식수 `sharesbas` 를 분할 조정 없이 4분기 차분한다. 코드에 `sharefactor` 처리가 전혀 없다. ARQ 값이 공시 당시 주식수라면 주식분할이 순발행으로 읽혀 분할 기업이 체계적으로 감점된다. CLAUDE.md §4 에 따라 벤더 정의를 실측하고 `04-data-contract.md` 에 남긴 뒤 조정 경로를 정해야 한다. (EX-1) | 신규 |
| Medium | `factor/library/experimental.py::CBOP` | 인용한 Ball et al.(2016) 정의와 다르다: GP 기반(판관비 미차감), 유동부채 전체(단기차입 포함)로 조정, **한 분기 GP 에 1년 잔액 변화**를 더해 발생액 비중이 약 4배. GP_A 의 개선판인지 묻는 실험(docstring)의 답이 정의 차이로 오염된다. (EX-2) | 신규 |
| Low | `factor/library/experimental.py::SGNA_GP`, `::TAX_EBIT` | 음수 분모(매출총이익 TTM < 0, EBIT TTM < 0)에서 부호가 뒤집혀 `SGNA_GP` 는 원가 > 매출 기업이 최상위가 되고 `TAX_EBIT` 는 적자·환급 기업이 흑자 기업과 섞인다. `quality.py` 리뷰 QL-2 와 같은 계열. (EX-3) | 신규 |
| Low | `factor/library/experimental.py::ACCRUAL_CF` | `quality.py::AC_A` 와 분모(기말/평균)만 다른 같은 신호다. 탐색 풀에 둘 다 있으면 시도 수만 늘린다. (EX-4) | 신규 |
| Low | `factor/library/experimental.py::NET_ISSUANCE` | docstring 이 Daniel·Titman(2006) 을 인용하지만 식은 1년 주식수 변화율(Pontiff·Woodgate 형태)이다. (EX-5) | 신규 |
| Low | `docs/factor-library.md` (CBOP 예제) | 예제가 `neutralize=("sector",)` 를 보여 주지만 실제 `CBOP` 에는 중립화가 없다. (EX-6) | 신규 |
| (참고) | `factor/library/experimental.py` 분기 팩터 9개 | 분기 그리드 꼬리(윈저·`CAPEX_INTENSITY`/`SBC_REVENUE` 섹터 중립화)의 PIT 누수. `quality.py` 리뷰 QL-1. | 신규(QL-1 과 동일 원인, 중복 집계 안 함) |
| (참고) | `factor/library/experimental.py::RND_MCAP` | 일별 그리드 섹터 중립화 비용. | B-2 |
| (참고) | `factor/library/experimental.py::RND_MCAP`, `::NOA` | USD(`mcap`, `cashnequsd`, `debtusd`)와 벤더 원시 필드(`rnd`, `assets`, `liabilities`)의 혼합. `value_price.py` 리뷰 VP-5. | 신규(VP-5 와 동일 원인, 중복 집계 안 함) |

## 6. 테스트 커버리지

- `grep -rn "CBOP\|ACCRUAL_CF\|NOA\|NET_ISSUANCE\|EXT_FINANCE\|CAPEX_INTENSITY\|RND_MCAP\|SBC_REVENUE\|SGNA_GP\|TAX_EBIT" tests`
  → **없다.** 10개 모두 테스트되지 않는다.
- 테스트는 아니지만 팩터 연구소의 산출물이 `results/analysis/lab_new.csv`·`lab_mid.csv` 에 있다(10분할 spread·t·
  단조성·통과 표시). 예: `NOA`·`ACCRUAL_CF` 는 `lab_mid.csv` 에서 통과(✓), `CBOP` 는 두 파일 모두 미통과
  (spread_t 1.6·0.18), `NET_ISSUANCE` 는 spread_t −0.66·0.03 이다. 이 수치는 EX-1·EX-2 의 정의 문제를 안은 채
  잰 것이다. `ic_all.csv` 에는 이 파일의 팩터가 없다(그 스캔 이후 추가된 것으로 보인다).
- **공백:**
  1. `NET_ISSUANCE` 의 분할 시나리오(EX-1) — 실측 후 기대 동작을 고정.
  2. `CBOP` 를 Ball et al. 정의로 계산한 기대값과 비교.
  3. `SGNA_GP` 음수 분모가 상위로 오지 않는지.
