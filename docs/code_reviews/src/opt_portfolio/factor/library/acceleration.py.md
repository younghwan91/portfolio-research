# `src/opt_portfolio/factor/library/acceleration.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 교차 참조 ID 는 `AUDIT_MASTER.md`(2026-12-06) 의 것이다.

## 1. 역할과 위치

- **서브시스템:** 팩터 엔진 라이브러리. 카테고리 `acceleration` 의 15개 팩터를 등록한다 — 재무 성장 가속 12개
  (`derive_acceleration` 자동 생성)와 이동평균 모멘텀 가속 3개(`ma_momentum_accel` 헬퍼).
- **이 모듈을 import 하는 곳:** `factor/library/__init__.py` 만. `ma_momentum_accel` 을 포함해 모듈 이름을 다른
  코드가 직접 쓰지 않는다(`grep -rn "ma_momentum_accel\|ACCEL_FACTORS" src scripts tests` → 이 파일뿐).
- **이 모듈이 import 하는 것:** `factor.dsl.expr.{Expr, F}`, `factor.dsl.registry.{derive_acceleration, factor}`.
- **import 시 부수효과:** `derive_acceleration` 6회(→ `factor` 12회) + `factor` 3회 → `REGISTRY` 에 15개 등록.
  모듈 `__all__ = ["ACCEL_FACTORS", "MA_ACCEL_FACTORS", "ma_momentum_accel"]`.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 / 값 | 계약 |
|---|---|---|---|
| `ACCEL_FACTORS` | `dict[str, dict[str, FactorSpec]]` | `{stem: {"qoq", "yoy"}}`, stem 6개 | 재무 가속 12개. 분기 그리드. |
| `ma_momentum_accel` | 함수 | `(short: int, long: int, lookback: int) -> Expr` | `ratio - lag(ratio, lookback)`, `ratio = ma(close, short*21) / ma(close, long*21)`. 일별 그리드, 무차원. |
| `MA_ACCEL_FACTORS` | `dict[tuple[int,int,int], FactorSpec]` | 키 `(3,3,10)`, `(3,12,5)`, `(10,1,5)` | 일별 가속 3개, `requires=("SEP",)`, 윈저 2%. |

`derive_acceleration(base_expr, stem, label_ko, *, requires=("SF1",))`(`factor/dsl/registry.py`) 가 만드는 것:

| 등록명 | 식 | 의미 |
|---|---|---|
| `{stem}_ACCEL_QOQ` | `Diff(Growth(base, 1), 1)` = `qoq_t − qoq_{t−1}` | 전분기 대비 성장률의 1분기 차분 |
| `{stem}_ACCEL_YOY` | `Diff(Growth(base, 4), 4)` = `yoy_t − yoy_{t−4}` | 전년 동기 성장률의 1년 차분 |

둘 다 category `acceleration`, direction +1, `winsor=0.02`, **중립화 없음**(`derive_acceleration` 에 `neutralize`
인자가 없다), 노트 "2차 차분 — 노이즈 증폭에 주의".

| stem | 기반 | 비고 |
|---|---|---|
| `NETINC` | `netinc` | |
| `REVENUE` | `revenue` | |
| `GP` | `gp` | |
| `OPINC` | `opinc` | |
| `NCFO` | `ncfo` | |
| `ACCRUAL` | `netinc - ncfo` | 발생액 |

## 3. 데이터 흐름

### 3.1 재무 가속

```text
SF1 분기 플로우 (calendardate × ticker, avail = SF1 datekey)
  └─ Growth(periods=n): (x_t − x_{t−n}) / abs(x_{t−n})        (_safe_div, abs ≤ 1e-9 → NaN)
       └─ Diff(periods=m): g_t − g_{t−m}                       (그리드 검사 없음, avail 보존)
scoring_expr: winsor(0.02) — calendardate 행마다 2%/98% clip (분기 그리드)
eval_daily: to_daily(…, avail) → 신호일 reindex → rank_normalize
```

- **필요 이력:** YoY 가속은 `x_{t−8}` 까지 필요해 종목당 9개 분기, QoQ 가속은 3개 분기가 있어야 값이 나온다.
- **PIT:** `Growth`·`Diff` 는 과거 행만 쓴다. 윈저가 분기 그리드에서 돌아 `quality.py` 리뷰 QL-1 의 윈저
  경로(분위수에 나중 공시분이 섞임)가 해당한다. 중립화가 없어 영향은 꼬리 2% 의 clip 경계뿐이다.
- **NaN:** 성장률이 NaN(분모 0, 결측)이면 그 행과 그로부터 m 행 뒤의 가속이 NaN.

### 3.2 이동평균 모멘텀 가속

```text
ctx.daily["close"] (closeadj, 거래일 × ticker)
  ├─ Rolling mean(short*21, min_periods = max(2, short*21 // 2))
  ├─ Rolling mean(long*21,  min_periods = max(2, long*21 // 2))
  └─ BinOp(_safe_div) → ratio (일별)
ratio − Shift(ratio, lookback)  → BinOp(sub) (일별)
scoring_expr: winsor(0.02) 일별 행마다 → direction +1
```

- `ratio` Expr 객체를 두 번 쓰지만 DSL 에 공통 부분식 제거가 없어 **rolling mean 4번, 나눗셈 2번**을 계산한다.
- PIT: 후행 rolling·shift 뿐이라 안전.

## 4. 심층 리뷰

### 4.1 `_ACCEL_BASES`, `ACCEL_FACTORS`

- `{stem: derive_acceleration(expr, stem, label)}` — 6 × 2 = 12개. `requires` 기본 `("SF1",)`.
- 성장률을 한 번 더 차분하므로 노이즈가 두 번 증폭된다는 docstring 의 경고가 맞다. `growth.py` 리뷰 GR-2
  (분모 가드가 절대값 1e-9)의 폭발값이 차분을 거치며 그대로 전달되고, 직전 행의 폭발값은 다음 행에서
  반대 부호의 큰 값을 만든다(`g_t − g_{t−1}` 에서 `g_{t−1}` 이 폭발했으면).
- **`ACCRUAL` 가속의 방향:** 발생액 수준은 `quality.py::AC_A` 등에서 direction −1(낮을수록 좋음)인데, 발생액
  성장의 가속은 direction +1 이다. "발생액 증가가 가속하는 기업"을 좋게 본다. 방향은 IC 로 확정하라는 설계
  (docstring "IC 검증에서 대부분 탈락할 것을 전제")라 결함으로 보지는 않지만, 같은 엔진 안에서 발생액의
  부호 관례가 섞인다(AC-3). `results/analysis/ic_all.csv`: `ACCRUAL_ACCEL_YOY` IC −0.0034.
- `ACCRUAL` 기반 `netinc − ncfo` 는 0 을 자주 지나므로 abs 분모 성장률이 특히 폭발하기 쉽다.

### 4.2 `ma_momentum_accel`

- `ratio = MA(short·21) / MA(long·21)`, 반환 `ratio − ratio.lag(lookback)`.
- docstring 이 파라미터 해석을 "(단기 개월/장기 개월/관측 일) 로 **추정**" 이라고 밝힌다. 스펙
  (`01-factor-spec.md` §6.1) 도 `[?]` 표시다.
- `short`·`long` 은 개월 단위이고 21 영업일을 곱한다. `lookback` 은 영업일 그대로다.

### 4.3 `MA_ACCEL_FACTORS`

| 키 | 등록명 | ratio | 실제 의미 |
|---|---|---|---|
| `(3, 3, 10)` | `MA_ACCEL_3_3_10` | `MA63 / MA63` | **항상 1** → 가속 항상 0 (§4.3.1) |
| `(3, 12, 5)` | `MA_ACCEL_3_12_5` | `MA63 / MA252` | 정상적인 추세 강도의 5일 변화 |
| `(10, 1, 5)` | `MA_ACCEL_10_1_5` | `MA210 / MA21` | "단기"가 장기보다 길어 **추세 강도의 역수**의 5일 변화 |

#### 4.3.1 `MA_ACCEL_3_3_10` — 상수 팩터

- `short == long` 이라 `F.close.ma(63) / F.close.ma(63)` 이다. 두 `Rolling` 노드는 같은 데이터에서 같은 연산을
  하므로 값이 비트 단위로 같고, 유한한 0 이 아닌 x 에 대해 IEEE `x / x = 1.0` 이다. 따라서 `ratio ≡ 1`,
  팩터 ≡ 0(값이 있는 셀). 윈저 후에도 0, `rank_normalize` 에서는 모든 종목이 동률이다.
- **실증:** `results/analysis/ic_all.csv` 의 `MA_ACCEL_3_3_10` 행은 IC·IC_IR·t 가 비어 있고 turnover 0.0 이다
  (횡단면 분산이 0 이라 순위 상관을 정의할 수 없다).
- 스펙 §6.1 은 이 팩터를 `Δ₁₀[ MA₃(close)/MA₃(close)₍₋ₙ₎ ]`(현재 MA₃ 대 n 일 전 MA₃) 로 적어, 코드와 정의가
  다르다. 카탈로그 158개에 들어가고 탐색 공간에 들어가면 시도 수(DSR)만 늘린다(AC-1).

#### 4.3.2 `MA_ACCEL_10_1_5` — 뒤집힌 비율

- `short=10`(개월) > `long=1`(개월) 이라 ratio 는 `MA210 / MA21` 이다. 상승 추세에서 MA21 이 MA210 보다 크므로
  ratio < 1, 추세가 강해질수록 ratio 가 **작아진다.** direction +1 은 "추세가 약해지는 중"을 좋게 본다.
- `MA_ACCEL_3_12_5`(`MA63/MA252`, 추세가 강해지면 커짐)와 부호 의미가 반대다. `ic_all.csv` 에서 두 팩터의
  IC 가 +0.0114 와 −0.0108 로 부호만 다르고 크기가 비슷한 것과 맞는다.
- 스펙 §6.1 이 이 정의(`MA₁₀(close)/MA₁(close)`)를 그대로 적어 두었으므로 코드는 스펙을 따른 것이다.
  docstring 의 "단기/장기" 해석과 맞지 않는다는 점이 문제다(AC-2).

### 4.4 복잡도

- 재무 가속: 분기 그리드 O(T·N) 몇 번 — 가볍다.
- MA 가속: 일별 D×N rolling mean 4회 + 나눗셈 2회 + shift·뺄셈 + 일별 윈저(행마다 분위수 2회). 팩터당
  일별 프레임 수 장이 동시에 살아 있다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT ID |
|---|---|---|---|
| Medium | `factor/library/acceleration.py::MA_ACCEL_FACTORS[(3, 3, 10)]` | `short == long` 이라 `MA63/MA63 ≡ 1`, 팩터가 상수 0 이다. `ic_all.csv` 에서 IC 가 비고 turnover 0.0 으로 확인된다. 스펙 §6.1 의 식(`MA₃/MA₃₍₋ₙ₎`)과도 다르다. 카탈로그·탐색 공간에 들어가 시도 수만 늘린다. 삭제하거나 스펙 식으로 다시 정의한다. (AC-1) | 신규 |
| Low | `factor/library/acceleration.py::MA_ACCEL_FACTORS[(10, 1, 5)]` | `short > long` 이라 ratio 가 `MA210/MA21`(추세 강도의 역수)이고 direction +1 이 약해지는 추세를 좋게 본다. docstring 의 "단기/장기" 해석과 반대이며 `MA_ACCEL_3_12_5` 와 부호 의미가 엇갈린다. (AC-2) | 신규 |
| Low | `factor/library/acceleration.py::ACCEL_FACTORS["ACCRUAL"]` | 발생액 수준 팩터는 direction −1 인데 발생액 성장 가속은 +1 이다. 방향은 IC 로 확정한다는 설계지만 엔진 안의 부호 관례가 섞여 있고 근거가 적혀 있지 않다. (AC-3) | 신규 |
| (참고) | `factor/library/acceleration.py::ACCEL_FACTORS` (12개, 분기 그리드 윈저 2%) | 분기 그리드 꼬리의 PIT 누수 — 중립화가 없어 clip 경계만 해당. `quality.py` 리뷰 QL-1. | 신규(QL-1 과 동일 원인, 중복 집계 안 함) |
| (참고) | `factor/library/acceleration.py::ACCEL_FACTORS` | 성장률 분모 가드가 절대값 1e-9 라 폭발값이 차분으로 전달된다. `growth.py` 리뷰 GR-2. | 신규(GR-2 와 동일 원인, 중복 집계 안 함) |

## 6. 테스트 커버리지

- `tests/factor/test_dsl.py::TestRegistry::test_growth_and_acceleration_are_auto_derived` — `acceleration`
  카테고리에서 `_QOQ`/`_YOY` 이름 쌍이 맞는지. MA 가속 3개는 접미사가 없어 이 검사에서 빠진다.
- `tests/factor/test_dsl.py::TestTransforms::test_accel_is_second_difference` — `F.revenue.yoy().accel(periods=1)` 이
  `yoy` 의 1차 차분이고 워밍업이 NaN 인지. `derive_acceleration` 이 실제로 쓰는 `accel(periods=4)` 는 직접
  검증하지 않는다.
- `ma_momentum_accel`, `MA_ACCEL_*`: 테스트 없음(`grep -rn "MA_ACCEL\|ma_momentum_accel" tests` → 없음).
- **공백:**
  1. 각 팩터의 횡단면 분산이 0 이 아닌지 보는 스모크 테스트(AC-1 을 잡는다).
  2. `ma_momentum_accel(short, long, ...)` 에서 `short >= long` 을 거부하는 검증(AC-1·AC-2 재발 방지).
