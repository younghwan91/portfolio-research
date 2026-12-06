# `src/opt_portfolio/factor/library/value_ev.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 교차 참조 ID 는 `AUDIT_MASTER.md`(2026-12-06) 의 것이다.

## 1. 역할과 위치

- **서브시스템:** 팩터 엔진 라이브러리. 카테고리 `value_ev` 의 9개 팩터(EV 자체 + EV 배수 8개)를 등록한다.
- **이 모듈을 import 하는 곳:** `factor/library/__init__.py` 만(등록 부수효과). `EV_EXPR` 를 다른 모듈이
  재사용하지는 않는다(`grep -rn EV_EXPR src scripts tests` → 이 파일뿐).
- **이 모듈이 import 하는 것:** `factor.dsl.expr.F`, `factor.dsl.registry.factor`.
- **import 시 부수효과:** `factor(...)` 9번 → `REGISTRY` 등록. 모듈은 `__all__ = ["EV", "EV_EXPR", "EV_FACTORS"]`.

## 2. 공개 API

| 심볼 | 종류 | 정의 | 계약 |
|---|---|---|---|
| `EV_EXPR` | `Expr` | `F.mcap + F.debt - F.cashneq` | 일별 그리드, 달러. 분기 항목은 SF1 `datekey` 로 승격. 음수 가능(§4.1). |
| `EV` | `FactorSpec` (`"EV"`) | `EV_EXPR` | direction −1, 윈저 1%, requires SF1·SEP. |
| `EV_FACTORS` | `dict[str, FactorSpec]` | 아래 8개 | 전부 `invert=True`, direction +1, 윈저 1%, requires SF1·SEP. `EV_RD` 만 섹터 중립. |

| 등록명 | `spec.expr` | 스코어(역수) | 노트 |
|---|---|---|---|
| `EV_NET` | `EV / netinc` | `netinc / EV` | |
| `EV_SALES` | `EV / revenue` | `revenue / EV` | |
| `EV_EBITDA` | `EV / ebitda` | `ebitda / EV` | "가장 널리 쓰이는 EV 배수" |
| `EV_EBIT` | `EV / ebit` | `ebit / EV` | |
| `EV_GP` | `EV / gp` | `gp / EV` | "회계 재량이 가장 적음" |
| `EV_RD` | `EV / rnd` | `rnd / EV` | 섹터 중립, "R&D 미지출 기업 다수 → NaN" |
| `EV_CF` | `EV / ncfo` | `ncfo / EV` | |
| `EV_AC` | `EV / (netinc - ncfo)` | `(netinc - ncfo) / EV` | "발생액 부호 불안정 — 해석 주의" |

비공개 `_EV_MULTIPLES`: `(이름, 분모 Expr, 라벨, 노트)` 튜플 8개.

## 3. 데이터 흐름

### 3.1 입력

| 표준 필드 | 원천 | 그리드 | 단위 |
|---|---|---|---|
| `mcap` | DAILY `marketcap` | 일별 | 달러(백만→달러 환산) |
| `debt` | SF1 `debtusd` | 분기, stock | 달러(USD 환산본) |
| `cashneq` | SF1 `cashnequsd` | 분기, stock | 달러(USD 환산본) |
| `netinc`, `revenue`, `ebitda`, `ebit`, `gp`, `rnd`, `ncfo` | SF1 ARQ | 분기, flow | 달러, 한 분기 |

벤더가 주는 DAILY `ev` 는 쓰지 않는다(모듈 주석: "벤더 간 정의 차이를 흡수").

### 3.2 변환

```text
F.mcap (일별) + F.debt (분기)  → _align: debt 를 to_daily(debt, SF1 avail) → 일별 합
  - F.cashneq (분기)           → cashneq 를 to_daily → 일별 차      = EV (거래일 × ticker)
EV / x (분기)                  → x 를 to_daily → _safe_div          = EV 배수 (일별)
scoring_expr: 1.0 / (EV / x)   → _safe_div                           = x / EV
              winsor(0.01)     → 일별 행마다 clip
              (EV_RD) neutralize(("sector",)) → 일별 행마다 섹터 더미 OLS 잔차
eval_daily → FactorPipeline.factor_panel → 신호일 reindex → composite_score(rank_normalize)
```

- **승격 횟수:** 팩터 하나에 `to_daily` 가 3회(`debt`, `cashneq`, 분모 x). `debt`·`cashneq` 는 원본 필드 프레임이라
  LRU 캐시(4개)에서 팩터 간 재사용될 수 있다.
- **PIT:** `EV` 의 부채·현금은 각자 `datekey` 이후에만 보인다(같은 SF1 행이라 같은 날 갱신). 시총은 당일 값.
  look-ahead 는 없다. 꼬리가 일별 그리드에서 돌므로 `quality.py` 리뷰 QL-1 도 해당하지 않는다.
- **NaN:** `debt` 또는 `cashneq` 가 NaN 이면 EV 가 NaN(`operator.add`/`sub`). 무차입 기업을 벤더가 0 으로 주면
  값이 있고, NaN 으로 주면 EV 가 사라진다 — 벤더 표기는 코드·문서에 기록이 없다.

## 4. 심층 리뷰

### 4.1 `EV_EXPR`, `EV`

- `EV = mcap + debt − cashneq`. 스펙(`01-factor-spec.md` §2)의 첫 식은 "mcap + 총차입금 + **소수주주지분** −
  현금성자산" 이고, 둘째 줄이 `marketcap + debtusd − cashnequsd` 다. 코드는 둘째 줄과 같고 소수주주지분·
  우선주는 빠진다(EV-3).
- **음수 EV:** 순현금(현금 > 시총 + 차입금) 기업은 EV < 0 이다. 모듈 docstring("`EV <= 0` 은 NaN 으로
  떨어뜨린다")과 스펙(§2 각주 "`EV ≤ 0` 은 NaN 처리")은 이를 NaN 으로 만든다고 적지만, **코드에는 그런
  처리가 없다**(EV-1).
- `EV` 팩터 자체는 direction −1(작을수록 좋음)이라 음수 EV 기업이 최상위가 된다. 사실상 `SIZE` 의 변형인데,
  현금이 시총보다 많은 기업을 가장 "작다"고 본다.
- `results/analysis/ic_all.csv` 첫 행이 `EV`(IC 0.0262, coverage 0.638)다.

### 4.2 `EV_FACTORS` 공통 — 역수와 음수 EV

- 스코어는 `x / EV`. EV 가 음수일 때:
  - 흑자(x > 0)·순현금 기업 → 음수 수익률 → **최하위.** 가장 싼(현금이 시총보다 많은) 기업이 가장 비싸게
    읽힌다.
  - 적자(x < 0)·순현금 기업 → **양수** 수익률 → 상위. 현금을 태우는 기업이 싼 기업으로 읽힌다.
- 순위 합성(`rank_normalize`)은 부호를 그대로 보존하므로 이 왜곡이 합성 점수까지 간다. 윈저 1% 는 양 끝을
  자르지만 부호는 못 바꾼다.
- 영향 규모는 순현금 종목 비율에 달려 있고, 소형 바이오·현금 부자 기술주에서 흔하다. 실데이터로 재지 않았다.
- 분모 x 는 한 분기 플로우다(TTM 아님). `value_price.py` 의 TTM 배수 같은 TTM 판이 EV 계열에는 없다.

### 4.3 개별 배수

- `EV_NET`: 순이익 기준. 레버리지 중립인 EV 와 레버리지 후 이익(순이익)을 섞는 비대칭 정의다(문헌의 EV 배수는
  보통 EBIT/EBITDA/매출). 스펙 §2 #24 와 같다.
- `EV_SALES`, `EV_GP`: 매출·매출총이익이 0 이면 NaN.
- `EV_EBITDA`, `EV_EBIT`: 스펙 §2 는 Sharadar 사전계산 `evebitda`·`evebit` 가 있다고 적지만 코드는 자체 계산한다
  (모듈 주석의 의도와 같다).
- `EV_RD`: 섹터 중립화가 **일별 그리드**에서 돈다 — AUDIT B-2 의 메모리·CPU 병목 대상(섹터 더미 10장 × D×N).
- `EV_CF`: 영업현금흐름.
- `EV_AC`: 스코어 `(netinc − ncfo) / EV`, direction +1 → **발생액이 클수록 좋다.** `quality.py::AC_A` 등
  (direction −1, Sloan 1996)과 반대다. 원인과 정리는 `value_price.py` 리뷰 VP-2.
  `ic_all.csv` 의 `EV_AC` IC −0.0059.

### 4.4 딕셔너리 컴프리헨션 등록

- `neutralize=("sector",) if name == "EV_RD" else ()` — 이름 문자열 비교로 중립화를 고른다. 튜플에 중립화 키를
  같이 두는 것이 더 명시적이지만 동작에는 문제가 없다.
- `label=label`, `notes=notes` — 빈 노트는 `""`.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT ID |
|---|---|---|---|
| Medium | `factor/library/value_ev.py::EV_EXPR`, `::EV_FACTORS`, `::EV` | 모듈 docstring 과 스펙(`01-factor-spec.md` §2)은 "`EV ≤ 0` 은 NaN" 이라고 적지만 구현이 없다. 순현금 기업에서 `x / EV` 의 부호가 뒤집혀 흑자 순현금 기업은 최하위, 적자 순현금 기업은 상위로 간다. `EV`(direction −1)에서는 음수 EV 가 최상위다. 구현과 문서가 어긋난 채 방치되어 있다(CLAUDE.md "구현과 문서 불일치 방치 금지"). (EV-1) | 신규 |
| Low | `factor/library/value_ev.py::EV_FACTORS["EV_AC"]` | 발생액이 클수록 좋다고 보는 방향. `value_price.py` 리뷰 VP-2 와 같은 원인. (EV-2) | 신규(VP-2 와 동일 원인, 중복 집계 안 함) |
| Low | `factor/library/value_ev.py::EV_EXPR` | 스펙 §2 첫 식의 소수주주지분이 빠졌다(둘째 줄 식과는 일치). 스펙 안에서도 두 식이 다르다. (EV-3) | 신규 |
| (참고) | `factor/library/value_ev.py::EV_FACTORS["EV_RD"]` | 일별 그리드 섹터 중립화의 비용. | B-2 |
| (참고) | `factor/library/value_ev.py::EV_FACTORS` | `EV` 자체는 USD(`mcap`·`debtusd`·`cashnequsd`)로 일관되지만 분모 `netinc`·`revenue`·`ebitda` 등은 벤더 원시 필드다. 외국 통화 보고 종목에서 배수가 환율만큼 틀린다. `value_price.py` 리뷰 VP-5. | 신규(VP-5 와 동일 원인, 중복 집계 안 함) |

## 6. 테스트 커버리지

- `grep -rn "EV_\|\"EV\"\|EV_EXPR" tests` → **없다.** 이 파일의 9개 팩터는 어떤 테스트에서도 평가되지 않는다.
- 등록 자체는 `tests/factor/test_dsl.py::TestRegistry::test_all_factors_register_without_collision`(총 개수 ≥ 120)
  이 간접적으로 확인한다.
- **공백(우선순위 순):**
  1. 음수 EV 셀이 NaN 이 되는지(문서가 약속한 동작, EV-1).
  2. `EV_EXPR` 의 PIT: `debt`·`cashneq` 공시일 전 값이 쓰이지 않는지.
  3. `EV_RD` 의 섹터 중립화가 일별 그리드에서 기대한 잔차를 내는지(현재 중립화 테스트는 `close` 모양만 본다).
