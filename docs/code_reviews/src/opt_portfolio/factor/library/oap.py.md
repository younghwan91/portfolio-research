# `src/opt_portfolio/factor/library/oap.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 교차 참조 ID 는 `AUDIT_MASTER.md`(2026-12-06) 의 것이다.

## 1. 역할과 위치

- **서브시스템:** 팩터 엔진 라이브러리. Chen & Zimmermann 의 Open Source Asset Pricing(OAP) 라이브러리
  (`github.com/OpenSourceAP/CrossSection` 의 `SignalDoc.csv`)에서 **회계 기반·연간 리밸런싱·|t| ≥ 3** 인 신호
  12개를 Sharadar 필드로 옮겨 등록한다. 모듈 docstring 이 선택 근거(HXZ 2020 vs C&Z 반론)와 한계(C&Z 재현은
  균등가중·마이크로캡 포함, 우리 유니버스에서는 수익의 약 1/3 이 깎임, t 값은 후보 선별 근거일 뿐)를 적는다.
- **Compustat → Sharadar 대응**(docstring): `at→assets`, `act→assetsc`, `che→cashneq`, `lt→liabilities`,
  `lct→liabilitiesc`, `dlc→debtc`, `dltt→debtnc`, `ceq/seq→equity`, `invt→inventory`, `capx→capex`.
  `ivao`(비유동 투자자산)는 스키마에 없어 0 으로 둔다.
- **이 모듈을 import 하는 곳:** `factor/library/__init__.py` 만.
- **이 모듈이 import 하는 것:** `factor.dsl.expr.{Expr, F}`, `factor.dsl.registry.factor`.
- **import 시 부수효과:** `factor(...)` 12번 → `REGISTRY` 등록. 카테고리는 `quality` 11개(`ASSETS_TO_MARKET` 외 전부), `value_price` 1개. `docs/factor-library.md` 의 quality 55 = `quality.py` 35 + `experimental.py` 9 + `oap.py` 11 과 맞는다.
- **연구 결과:** `results/analysis/lab_oap.csv`(커밋 755a630 "OAP 라이브러리 팩터 … 대형주에서 전부 탈락")에
  12개 모두와 비교용 `SIZE`·`GP_A` 의 10분할 결과가 있다. 통과(✓)는 `SIZE` 뿐이다. 그 파일의 `CH_EQUITY` 는
  카테고리가 `growth` 로 적혀 있는데, 이후 커밋 91e4f6f 가 `quality` 로 옮겼다(현재 코드와 다름).

## 2. 공개 API

| 모듈 이름 | 등록명 | 식 | direction | 꼬리 | requires | 인용(docstring) |
|---|---|---|---|---|---|---|
| `DEL_COA` | `DEL_COA` | `Δ₄(assetsc − cashneq) / avgA` | −1 | winsor | SF1 | Richardson et al. 2005 JAE, t=8.71 |
| `DEL_FINL` | `DEL_FINL` | `Δ₄(debtnc + debtc) / avgA` | −1 | winsor | SF1 | Richardson et al. 2005, t=8.01 |
| `DEL_EQU` | `DEL_EQU` | `Δ₄equity / avgA` | −1 | winsor | SF1 | Richardson et al. 2005, t=6.25 |
| `CH_NNCOA` | `CH_NNCOA` | `Δ₄[((assets − assetsc) − (liabilities − debtc − debtnc)) / assets]` | −1 | winsor | SF1 | Soliman 2008 AR, t=5.26 |
| `CH_NWC` | `CH_NWC` | `Δ₄[((assetsc − cashneq) − (liabilitiesc − debtc)) / assets]` | −1 | winsor | SF1 | Soliman 2008, t=4.61 |
| `CH_ASSET_TURNOVER` | `CH_ASSET_TURNOVER` | `Δ₄[ttm(revenue) / assets]` | +1 | winsor | SF1 | Soliman 2008, t=5.12 |
| `COMPOSITE_DEBT_ISSUANCE` | `COMPOSITE_DEBT_ISSUANCE` | `debt / lag20(debt)` | −1 | winsor | SF1 | Lyandres, Sun & Zhang 2008 RFS, t=8.59 |
| `INV_GROWTH` | `INV_GROWTH` | `Δ₄inventory / avgA` | −1 | winsor | SF1 | Belo & Lin 2012 RFS, t=6.64 |
| `GR_CAPX` | `GR_CAPX` | `ttm(−capex) / lag8(ttm(−capex))` | −1 | winsor + 섹터 중립 | SF1 | Anderson & Garcia-Feijoo 2006 JF, t=5.05 |
| `CH_EQUITY` | `CH_EQUITY` | `equity / lag4(equity)` | −1 | winsor | SF1 | Lockwood & Prombutr 2010 JFR, t=5.38 |
| `ASSETS_TO_MARKET` | `ASSETS_TO_MARKET` | `assets / mcap` | +1 | winsor | SF1, SEP | Fama & French 1992 JF, t=5.69 |
| `BOOK_LEVERAGE` | `BOOK_LEVERAGE` | `assets / equity` | −1 | winsor | SF1 | Fama & French 1992, t=5.34 |

비공개 헬퍼:

| 심볼 | 정의 | 비고 |
|---|---|---|
| `_SEP` | `("SF1", "SEP")` | `ASSETS_TO_MARKET` 에만 쓰인다 |
| `_YEAR` | `4` | 분기 그리드에서 1년 = 4행 |
| `_avg_assets()` | `(assets + lag4(assets)) / 2` | **연간** 평균(전년 동기·당분기). `_quarterly_ops.avg_balance`(분기 평균)와 다르다 |
| `_delta(expr, periods=_YEAR)` | `expr − lag(expr, periods)` | `experimental.py::_delta` 와 같은 본문의 별도 정의 |

## 3. 데이터 흐름

### 3.1 입력

SF1 ARQ 분기 스톡: `assets`, `assetsc`, `cashneq`(=`cashnequsd`), `liabilities`, `liabilitiesc`, `debtc`, `debtnc`,
`debt`(=`debtusd`), `equity`, `inventory`. 분기 플로우: `revenue`, `capex`(유출 음수). 일별: `mcap`(DAILY, 달러).

### 3.2 변환

```text
SF1 스톡 (calendardate × ticker, avail = SF1 datekey)
  ├─ BinOp 조합 → 분기 Panel
  ├─ _delta: x − lag4(x)              (4행 = 전년 동기)
  ├─ _avg_assets: (A + lag4(A)) / 2
  ├─ ttm (revenue, −capex) → rolling(4, min_periods=4).sum()
  └─ _safe_div (abs ≤ 1e-9 → NaN)
scoring_expr (분기 그리드, calendardate 행): winsor(0.01) [GR_CAPX: + 섹터 중립] → direction<0 이면 부호 반전
eval_daily: to_daily(avail)  → 신호일 reindex → rank_normalize

ASSETS_TO_MARKET: assets(분기) / mcap(일별) → assets 를 to_daily → 일별 비율 → 일별 윈저
```

- **필요 이력:** `_delta`·`_avg_assets` 는 4분기 전 값이 필요하다(종목당 5개 분기). `GR_CAPX` 는 TTM(4) + lag 8 →
  12개 분기. `COMPOSITE_DEBT_ISSUANCE` 는 lag 20 → **21개 분기(5년)**. 신규 상장·데이터가 짧은 종목은 NaN 이다.
- **PIT:** lag·ttm 은 과거 행. 꼬리(윈저, `GR_CAPX` 섹터 중립화)가 분기 그리드에서 돌아 `quality.py` 리뷰 QL-1 이
  해당한다(`ASSETS_TO_MARKET` 제외).
- **NaN:** 합·차의 어느 항목이라도 NaN 이면 NaN. `debtc`·`debtnc` 를 보고하지 않는 종목은 `DEL_FINL`·`CH_NNCOA`·
  `CH_NWC` 가 NaN 이다.

## 4. 심층 리뷰

### 4.1 Richardson et al.(2005) — `DEL_COA`, `DEL_FINL`, `DEL_EQU`

- 셋 다 `Δ(1년) / 연평균 총자산`. 분모 `_avg_assets` 는 OAP 의 `(at + l12.at)/2` 와 같은 형태다.
- `DEL_COA`: 유동영업자산 = 유동자산 − 현금. 문헌과 같다.
- `DEL_FINL`: 금융부채 = 단기 + 장기 차입금. OAP 의 정의는 우선주(`pstk`)를 포함하지만 스키마에 없다.
  같은 엔진의 `debt`(=`debtusd`, USD 환산)가 아니라 `debtc + debtnc`(벤더 원시)를 쓴다 — 비USD 보고 종목에서는
  두 값의 통화가 다를 수 있다(§4.8).
- `DEL_EQU`: 자기자본 변화. 증자·이익유보 모두 포함.

### 4.2 Soliman(2008) — `CH_NNCOA`, `CH_NWC`, `CH_ASSET_TURNOVER`

- `CH_NNCOA`: `NNCOA = ((총자산 − 유동자산 − ivao(=0)) − (총부채 − 단기차입 − 장기차입)) / 총자산`, 그 1년 변화.
  자산 쪽은 **비유동** 영업자산인데 부채 쪽 `liabilities − debtc − debtnc` 는 유동 영업부채까지 포함한 **전체**
  영업부채다. 비유동 영업부채만 빼려면 `liabilitiesc` 도 빼야 한다. OAP 원 코드와의 대조는 이 리뷰에서 하지
  못했다(레포에 SignalDoc 사본이 없다) — 정의를 원문과 맞춰 확인할 항목으로 남긴다.
- `CH_NWC`: `NWC = ((유동자산 − 현금) − (유동부채 − 단기차입)) / 총자산` 의 1년 변화. Soliman 의 순운전자본 정의와 같다.
- `CH_ASSET_TURNOVER`: `Δ₄[TTM 매출 / 기말 총자산]`. Soliman(2008) 의 DuPont 분해는 Nissim·Penman 틀의
  **ATO = 매출 / 순영업자산(NOA)** 이다. 코드는 총자산을 쓴다 — 자산회전율 일반형이지 Soliman 의 ATO 가 아니다(OA-2).
  docstring 은 "DuPont 분해에서 마진보다 회전율 변화가 이익의 지속성을 더 잘 예측한다" 고 그 논문의 결론을 인용한다.
- direction: `CH_NNCOA`·`CH_NWC` −1, `CH_ASSET_TURNOVER` +1.

### 4.3 `COMPOSITE_DEBT_ISSUANCE`

- 코드: `debt / lag20(debt)` — 5년 장부부채 **비율**. docstring: "5년에 걸친 장부부채의 **로그** 증가율".
- 로그는 단조 변환이라 순위(`rank_normalize`)가 같다. 윈저 1% 는 보간 분위수라 경계에서 한두 종목의 clip 여부가 달라질 수 있지만 순위에는 거의 영향이 없다.
  즉 현재 합성 경로에서는 사실상 차이가 없다. 다른 소비자(IC 의 Pearson, 회귀)가 원값을 쓰면 다르다(OA-1).
- 5년 전 부채가 0 이면 NaN(무차입 → 차입 전환이 빠진다). 현재 부채 0 이면 0(가장 좋음 쪽).
- `debt` 는 `debtusd`(USD 환산)라 환율 변동이 5년 비율에 섞인다(비USD 보고 종목).

### 4.4 `INV_GROWTH`

- 코드: `Δ₄inventory / 연평균 총자산` — 재고 변화를 총자산으로 정규화한 형태다. 이것은 Thomas & Zhang(2002)
  "inventory changes" 의 형태다. Belo & Lin(2012) 의 inventory growth 는 **재고 자체의 증가율**
  (`Δinvt / invt_{t−1}`)로 알려져 있다. 인용과 식이 맞지 않을 가능성이 높으며 OAP SignalDoc 과 대조해야 한다(OA-3).
- 재고가 없는 기업(서비스): 벤더가 0 을 주면 0, NaN 을 주면 NaN.

### 4.5 `GR_CAPX`

- `ttm(−capex) / lag8(ttm(−capex))` — 2년 전 대비 설비투자 비율(= 1 + 2년 성장률). Anderson & Garcia-Feijoo(2006) 의
  2년 capex 성장률과 단조 동치다.
- `(-F.capex)` 는 `UnaryOp` 라 `TTM._is_stock` 이 거짓 → 4분기 합(플로우로 처리, 올바름).
- 분모(2년 전 TTM 투자)가 0 근처면 폭발, 음수(자산 매각 수입이 capex 로 잡힌 경우)면 부호 반전.
- 섹터 중립화가 분기 그리드에서 돈다(QL-1 경로). docstring: "우리 10분할에서 수준 버전(`CAPEX_INTENSITY`)은 실패했다".
- `(-F.capex).ttm()` 을 두 번 쓰지만 공통 부분식 제거가 없어 두 번 계산한다(분기 그리드라 비용은 작다).

### 4.6 `CH_EQUITY`

- `equity / lag4(equity)` — 자기자본 1년 비율, direction −1.
- **부호 문제:** 자기자본이 양수 → 음수로 바뀌면 비율이 음수 → 부호 반전 후 상위(좋음). 음수 → 음수면 비율이
  양수이고 결손이 커질수록 1 보다 커진다(나쁨 쪽, 우연히 맞음). 음수 → 양수면 음수 비율 → 상위.
  자본잠식 전환 기업이 "자본을 덜 늘린" 기업으로 상위에 간다(OA-4).
- 커밋 91e4f6f 가 카테고리를 `growth` 에서 `quality` 로 옮긴 이유("direction=-1 인 투자·자금조달 신호")가 커밋
  본문에 있다.

### 4.7 Fama & French(1992) — `ASSETS_TO_MARKET`, `BOOK_LEVERAGE`

- `ASSETS_TO_MARKET = assets / mcap`(시장 레버리지), direction +1. 일별 그리드.
- `BOOK_LEVERAGE = assets / equity`(장부 레버리지), direction −1. FF(1992) 에서 장부 레버리지는 수익률과 음의
  관계라 방향은 맞다. **자기자본 음수면 비율이 음수 → 부호 반전 후 최상위**다 — 가장 레버리지가 큰(자본잠식)
  기업이 가장 레버리지가 낮은 것으로 읽힌다(OA-4, `quality.py` 리뷰 QL-2 와 같은 계열).

### 4.8 통화 혼합 (모든 SF1 비율에 공통)

- 스키마는 `debt → debtusd`, `cashneq → cashnequsd` 로 USD 환산본을 쓰고, `assets`·`equity`·`debtc`·`debtnc` 등
  나머지는 벤더 원시 필드를 쓴다(`factor/data/schema.py`, `factor/data/provider.py::normalize_columns` docstring:
  "벤더가 같은 항목의 원시/USD 변형을 함께 줄 때 … USD 표준화 컬럼이 항상 우선").
- 원시 필드가 보고통화라면, 비USD 보고 종목(외국 발행인)에서 `DEL_FINL`(원시 `debtc+debtnc`/원시 `assets`)은
  일관되지만 `COMPOSITE_DEBT_ISSUANCE`(USD `debt`)는 환율 효과가 섞이고, `ASSETS_TO_MARKET`(원시 `assets` / USD
  `mcap`)은 통화가 다른 두 값을 나눈다. 상세와 심각도는 `value_price.py` 리뷰 VP-5 에 정리했다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT ID |
|---|---|---|---|
| Low | `factor/library/oap.py::COMPOSITE_DEBT_ISSUANCE` | docstring 은 "로그 증가율" 인데 코드는 비율이다. 현재 순위 합성에서는 결과가 사실상 같지만 원값을 쓰는 소비자에게는 다르다. 5년 전 부채 0 이면 NaN. (OA-1) | 신규 |
| Low | `factor/library/oap.py::CH_ASSET_TURNOVER` | Soliman(2008) 의 ATO 는 매출/순영업자산인데 코드는 TTM 매출/총자산이다. 인용한 논문의 신호와 다르다. (OA-2) | 신규 |
| Low | `factor/library/oap.py::INV_GROWTH` | 식(`Δ재고 / 평균총자산`)은 Thomas & Zhang(2002) 재고변화 형태이고, 인용한 Belo & Lin(2012) 의 재고 증가율(`Δinvt/invt_{t−1}`)과 다를 가능성이 높다. OAP SignalDoc 대조 필요. (OA-3) | 신규 |
| Low | `factor/library/oap.py::BOOK_LEVERAGE`, `::CH_EQUITY` | 자기자본 음수·부호 전환에서 비율 부호가 뒤집혀 자본잠식 기업이 상위로 간다. `quality.py` 리뷰 QL-2 와 같은 계열. (OA-4) | 신규 |
| Low | `factor/library/oap.py::CH_NNCOA` | 자산 쪽은 비유동 영업자산, 부채 쪽은 유동 포함 전체 영업부채로 범위가 어긋나 보인다. OAP 원 코드 대조 필요(이 리뷰에서 원문 미확인). (OA-5) | 신규 |
| (참고) | `factor/library/oap.py` 분기 팩터 11개 | 분기 그리드 꼬리(윈저, `GR_CAPX` 섹터 중립화)의 PIT 누수. `quality.py` 리뷰 QL-1. | 신규(QL-1 과 동일 원인, 중복 집계 안 함) |
| (참고) | `factor/library/oap.py::ASSETS_TO_MARKET`, `::COMPOSITE_DEBT_ISSUANCE`, `::DEL_FINL` | 원시(보고통화) 필드와 USD 필드의 혼합. `value_price.py` 리뷰 VP-5. | 신규(VP-5 와 동일 원인, 중복 집계 안 함) |

## 6. 테스트 커버리지

- `grep -rn "DEL_COA\|DEL_FINL\|DEL_EQU\|CH_NNCOA\|CH_NWC\|CH_ASSET\|COMPOSITE_DEBT\|INV_GROWTH\|GR_CAPX\|CH_EQUITY\|ASSETS_TO_MARKET\|BOOK_LEVERAGE" tests`
  → **없다.**
- 간접: `tests/factor/test_dsl.py::TestRegistry::test_all_factors_register_without_collision`(등록 충돌 없음).
- 연구 산출물 `results/analysis/lab_oap.csv` 가 10분할 결과를 남긴다(테스트는 아님).
- **공백:**
  1. `_avg_assets`(연간)와 `avg_balance`(분기)의 차이를 문서화하는 테스트 또는 하나로의 통합.
  2. 음수 자기자본에서 `BOOK_LEVERAGE` 가 상위로 오지 않는지(OA-4).
  3. 각 신호를 OAP 원 정의로 계산한 합성 기대값과 비교(OA-2·OA-3·OA-5).
