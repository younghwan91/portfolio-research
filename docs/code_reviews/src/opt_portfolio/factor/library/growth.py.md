# `src/opt_portfolio/factor/library/growth.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 교차 참조 ID 는 `AUDIT_MASTER.md`(2026-12-06) 의 것이다.

## 1. 역할과 위치

- **서브시스템:** 팩터 엔진 라이브러리. 카테고리 `growth` 의 26개 팩터를 **전부 자동 생성**한다. 기반 표현식
  13개를 나열하고 `factor.dsl.registry.derive_growth` 가 QoQ/YoY 쌍을 등록한다.
- **이 모듈을 import 하는 곳:** `factor/library/__init__.py` 만. `GROWTH_FACTORS` 를 직접 참조하는 코드는 없다.
- **이 모듈이 import 하는 것:** `factor.dsl.expr.F`, `factor.dsl.registry.derive_growth`.
- **import 시 부수효과:** `derive_growth` 13회 → `factor(...)` 26회 → `REGISTRY` 등록. 모듈 `__all__ = ["GROWTH_FACTORS"]`.
- **운용 관련성:** E안 5팩터 중 `REVENUE_GROWTH_YOY` 가 이 파일에서 나온다.

## 2. 공개 API

| 심볼 | 종류 | 계약 |
|---|---|---|
| `GROWTH_FACTORS` | `dict[str, dict[str, FactorSpec]]` | `{stem: {"qoq": spec, "yoy": spec}}`. 13개 stem. |
| 등록 팩터 26개 | `FactorSpec` | 이름 `{stem}_GROWTH_QOQ` / `{stem}_GROWTH_YOY`, category `growth`, direction +1, 윈저 1%, **섹터 중립화**, `requires` 는 기반별. |

`derive_growth(base_expr, stem, label_ko, *, category="growth", requires=("SF1",), neutralize=())`
(`factor/dsl/registry.py`) 가 하는 일:

```text
{stem}_GROWTH_QOQ = factor(base.qoq(), label=f"{label_ko}성장률 (QoQ)", requires, neutralize)
{stem}_GROWTH_YOY = factor(base.yoy(), label=f"{label_ko}성장률 (YoY)", requires, neutralize)
```

`base.qoq()` = `Growth(base, periods=1, label="qoq")`, `base.yoy()` = `Growth(base, periods=4, label="yoy")`.

| stem | 기반 표현식 | 기반 그리드 | requires | 평가 결과 |
|---|---|---|---|---|
| `NETINC` | `netinc` | 분기 | SF1 | 정상 |
| `OPINC` | `opinc` | 분기 | SF1 | 정상 |
| `GP` | `gp` | 분기 | SF1 | 정상 |
| `REVENUE` | `revenue` | 분기 | SF1 | 정상(E안: `REVENUE_GROWTH_YOY`) |
| `ASSETS` | `assets` | 분기 | SF1 | 정상 |
| `EQUITY` | `equity` | 분기 | SF1 | 정상 |
| `GP_A` | `gp / assets` | 분기 | SF1 | 정상 |
| `OPINC_DEBT` | `opinc / debt` | 분기 | SF1 | 정상(무차입 NaN) |
| `NCFO` | `ncfo` | 분기 | SF1 | 정상 |
| `RND` | `rnd` | 분기 | SF1 | 정상 |
| `CASH` | `cashneq` | 분기 | SF1 | 정상 |
| `DEBT` | `debt` | 분기 | SF1 | 정상 |
| `DIVYIELD` | `(-ncfdiv) / mcap` | **일별** | SF1, SEP | **항상 `GridError`** (§4.3) |

## 3. 데이터 흐름

### 3.1 입력

SF1 ARQ 분기 필드(`netinc`, `opinc`, `gp`, `revenue`, `ncfo`, `rnd` 는 한 분기 플로우, `assets`, `equity`,
`cashneq`(=`cashnequsd`), `debt`(=`debtusd`) 는 분기말 잔액, 모두 달러)와 DAILY `mcap`(달러).

### 3.2 변환

```text
base.eval → Panel(calendardate × ticker, "quarterly", avail = SF1 datekey)
Growth.eval:
  _require_quarterly(base)                       ← 일별이면 GridError
  prev  = data.shift(periods)                    ← QoQ 1행, YoY 4행 (행 = 분기)
  out   = _safe_div(data - prev, prev.abs())     ← abs(prev) ≤ 1e-9 → NaN, ±inf → NaN
  avail 보존                                       ← 현재 행 datekey (과거 행 참조라 안전)
FactorSpec.scoring_expr (분기 그리드에서):
  winsor(0.01)            calendardate 행마다 1%/99% clip
  neutralize(("sector",)) calendardate 행마다 섹터 더미 OLS 잔차   ← QL-1
eval_daily → to_daily(out, avail) → 신호일 reindex → rank_normalize
```

- **성장률 정의:** `(x_t − x_{t−n}) / abs(x_{t−n})`. 분모에 abs 를 써 적자 축소(−100 → −50)가 +50% 로 잡힌다.
  `tests/factor/test_dsl.py::TestTransforms::test_yoy_uses_absolute_denominator` 가 고정한다.
- **PIT:** `Growth` 자체는 과거 행만 쓰므로 안전하다. 그러나 **꼬리(윈저·섹터 중립화)가 분기 그리드에서
  돈다** — 26개 전부가 섹터 중립화를 갖기 때문에 `quality.py` 리뷰 QL-1(High)의 영향이 가장 큰 파일이다.
  E안의 `REVENUE_GROWTH_YOY` 가 여기에 해당한다.
- **NaN:** 직전(또는 4분기 전) 행이 NaN 이면 NaN. 분모가 정확히 0 이거나 abs ≤ 1e-9 이면 NaN. 섹터 라벨이
  없는 종목은 `_residualize` 의 `dropna()` 에서 빠져 NaN. 한 calendardate 행에서 유효 표본이
  `len(controls) + 2`(섹터 더미 수 + 2) 미만이면 그 행 전체가 NaN.

## 4. 심층 리뷰

### 4.1 `_GROWTH_BASES` 와 `GROWTH_FACTORS`

- 13개 `(Expr, stem, 한글 라벨, requires)` 튜플 → 딕셔너리 컴프리헨션이 `derive_growth(..., neutralize=("sector",))`
  를 부른다. 모듈 docstring 의 "성장 팩터는 섹터 편향이 크다(바이오는 항상 고성장). 기본 중립화를 건다" 를
  그대로 구현한다.
- 등록 순서는 리스트 순서이고, 이름 충돌 시 `DuplicateFactorError` 로 import 가 실패한다.

### 4.2 분모 가드 (`factor/dsl/expr.py::_GROWTH_DENOM_FLOOR`)

- `Growth` 는 `_safe_div` 를 쓰고, `_safe_div` 는 `b.where(b.abs() > _GROWTH_DENOM_FLOOR)` 로 분모를 거른다.
  `_GROWTH_DENOM_FLOOR = 1e-9` 는 **절대값**이다. 달러 단위 분모에서는 사실상 "정확히 0" 검사다.
- 그 상수의 주석("분모 절대값이 이 비율(매출 대비) 미만이면 NaN")과 스펙(`01-factor-spec.md` §5 "분모 절대값이
  **매출액의 0.1% 미만**이면 NaN 처리하는 가드를 둔다")은 매출 대비 상대 가드를 말한다. 구현은 그렇지 않다
  (GR-2).
- 결과: 전년 동기 순이익이 $1,000 인 기업이 올해 $1M 이면 `NETINC_GROWTH_YOY` 가 999(= 99,900%)다.
  `NETINC`, `OPINC`, `NCFO`, `CASH`, `DEBT`, `RND` 처럼 0 을 지나는 항목에서 흔하다. 윈저 1% 가 상단을
  자르고 합성은 순위 기반이라 크기 자체는 상한이 있지만, **분모가 우연히 작은 종목이 1% 상단 동률 집단을
  채운다** — 성장이 아니라 "전년 분모가 작았음"을 랭크한다.

### 4.3 `DIVYIELD` 기반 — 평가 불가

- 기반 `(-F.ncfdiv) / F.mcap` 은 분기(`ncfdiv`) ÷ 일별(`mcap`) 이라 `_align` 이 분기 쪽을 승격하고 **일별** 패널을
  만든다.
- `derive_growth` 는 이 위에 `.qoq()`/`.yoy()` 를 건다. `Growth.eval` → `_require_quarterly` 가 그리드를 검사해
  **항상 `GridError`** 를 던진다("qoq() 는 분기 그리드에서만 정의됩니다 (받은 그리드: daily)"). 등록은 성공하고
  (평가는 지연), 평가 시점에만 터진다.
- 증거: `results/analysis/ic_all.csv` 의 `_GROWTH_` 행이 24개다(26 − 2). `scripts/factor_lab.py` 는 팩터별 예외를
  `skipped` 로 삼키므로 이 실패가 연구 결과에 드러나지 않는다.
- `StrategyConfig` 에 `DIVYIELD_GROWTH_YOY` 를 넣으면 `FactorPipeline.factor_panel` 에서 `GridError` 로 실행이 죽는다.
- 스펙 §5 표는 `divyield (배당수익률)` 성장 QoQ/YoY 를 "✔" 로 적는다 — 문서상 존재하는 팩터가 실제로는
  계산 불가다.
- 고치는 방법: 분기 그리드의 배당(`ttm(-ncfdiv)`) 성장으로 바꾸거나(주가와 무관), 일별 배당수익률의 63/252
  거래일 변화로 다시 정의한다. 어느 쪽이든 정의가 바뀐다.

### 4.4 개별 기반의 엣지 케이스

- `NETINC`, `OPINC`, `NCFO`: 부호가 바뀌는 항목. abs 분모로 방향은 맞지만 분모가 작으면 폭발(§4.2).
- `GP`, `REVENUE`: 대부분 양수라 안정적. QoQ 는 계절성(4분기 → 1분기 하락)을 그대로 담는다 — 같은
  calendardate 행 안에서 업종별 계절 패턴이 다르므로 섹터 중립화가 일부 흡수한다.
- `ASSETS`, `EQUITY`, `CASH`, `DEBT`: 스톡이라 QoQ 도 의미가 있다. `EQUITY` 가 음수→양수로 바뀌면 abs 분모로
  큰 양의 성장. `DEBT` 전기 0 이면 NaN(무차입 → 차입 전환은 성장률이 정의되지 않는다).
- `GP_A`: 비율 `gp / assets` 의 성장률. 비율의 상대 변화다(퍼센트포인트 변화가 아님).
- `OPINC_DEBT`: 기반 비율이 무차입 기업에서 NaN(`quality.py` 리뷰 QL-2), 영업적자에서 음수.
- `RND`: R&D 미보고 기업 NaN.
- 라벨: `"영업이익 / 차입금 "`, `"현금흐름 "`, `"연구개발비 지출 "`, `"보유 현금성자산 "`, `"차입금 "`,
  `"배당수익률 "` 은 끝에 공백이 있고 나머지(`"순이익"` 등)는 없다. 라벨이 `"순이익성장률 (QoQ)"` 와
  `"차입금 성장률 (QoQ)"` 로 섞인다(GR-3).

### 4.5 복잡도

- `Growth` 는 shift 1회 + 뺄셈 + abs + `_safe_div`(where·나눗셈·replace) — O(T·N), T ≈ 120 분기.
- 섹터 중립화가 비용의 대부분이다: calendardate 행마다 Python 루프로 `pd.concat` + `lstsq`(`_residualize`).
  분기 그리드라 120회 정도로 일별(≈7,450회)보다 훨씬 가볍다(AUDIT B-2 도 "분기 그리드(약 120행)에서 하므로
  가볍다"고 적는다).

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT ID |
|---|---|---|---|
| High | `factor/library/growth.py::GROWTH_FACTORS` (26개 전부, `neutralize=("sector",)`) | 윈저·섹터 중립화가 분기 그리드 calendardate 행에서 돌아 먼저 공시한 종목의 점수에 나중 공시분이 섞인다. E안 `REVENUE_GROWTH_YOY` 포함. 원인·수정은 `quality.py` 리뷰 QL-1. | 신규(QL-1 과 동일 원인, 중복 집계 안 함) |
| Medium | `factor/library/growth.py::GROWTH_FACTORS["DIVYIELD"]` | 기반 `(-ncfdiv)/mcap` 이 일별 그리드라 `DIVYIELD_GROWTH_QOQ`·`DIVYIELD_GROWTH_YOY` 는 평가할 때마다 `GridError` 다. 등록·카탈로그(158개)·스펙 표에는 있지만 계산된 적이 없다(`ic_all.csv` 에 없음, `factor_lab` 이 예외를 삼킴). 전략에 넣으면 실행이 죽는다. (GR-1) | 신규 |
| Medium | `factor/dsl/expr.py::_GROWTH_DENOM_FLOOR` (→ `Growth`, 이 파일 26개) | 주석과 스펙 §5 는 "분모가 매출의 0.1% 미만이면 NaN" 인데 구현은 절대값 1e-9 라 사실상 0 검사다. 전년 분모가 작은 종목의 성장률이 폭발해 윈저 상단 동률 집단을 채운다. 매출 대비 상대 가드를 구현하거나 문서를 고친다. (GR-2) | 신규 |
| Low | `factor/library/growth.py::_GROWTH_BASES` | 한글 라벨 6개에 끝 공백이 있어 라벨 표기가 섞인다(`"순이익성장률"` vs `"차입금 성장률"`). (GR-3) | 신규 |

## 6. 테스트 커버리지

- `tests/factor/test_dsl.py::TestRegistry::test_growth_and_acceleration_are_auto_derived` — `growth` 카테고리의
  QoQ/YoY 쌍 구조와 기반 13개 이상. **이름만 보고 평가하지 않으므로 GR-1 을 못 잡는다.**
- `tests/factor/test_dsl.py::TestTransforms::test_yoy_uses_absolute_denominator` — `Growth` 의 abs 분모.
- `tests/factor/test_dsl.py::TestGridSafety::test_yoy_on_daily_grid_raises` — 일별 그리드 `yoy()` 가 `GridError`.
  역설적으로 이 가드가 GR-1 의 원인이다(가드는 옳고 정의가 틀렸다).
- `tests/factor/test_production.py::TestCLI::test_factors_catalog` — CLI 카탈로그 출력에 `REVENUE_GROWTH_YOY` 이름이 있는지.
- **공백(우선순위 순):**
  1. 등록된 전 팩터를 합성 컨텍스트에서 평가하는 스모크 테스트(GR-1 을 즉시 잡는다).
  2. 분모 가드: 전년 분모가 매출의 0.1% 미만일 때 NaN(GR-2, 스펙이 약속한 동작).
  3. 분기 그리드 섹터 중립화의 PIT 성질(QL-1).
