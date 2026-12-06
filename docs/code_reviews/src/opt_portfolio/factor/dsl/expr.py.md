# `src/opt_portfolio/factor/dsl/expr.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `fix/audit-critical-high`(커밋 `11fb6e1`, main `7e11f6f` 위 감사 수정 1커밋, 이후 main `0f474bd` 로 병합 —
이 파일은 두 커밋에서 같다). 코드는 실행하지 않고 읽기만으로 검토했다. 감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적
감사)의 번호다. 수정 브랜치가 해결한 항목은 "수정됨(PR fix/audit-critical-high)"으로 적는다.

## 1. 역할과 위치

- **서브시스템**: 팩터 DSL 의 표현식 트리. 팩터를 `F.mcap / F.netinc` 처럼 선언하면 노드 트리가 되고, `eval(ctx)` 가
  `Panel`(와이드 프레임 + 그리드 + 셀별 공시일)을 돌려준다. 분기/일별 그리드를 패널이 들고 다니며, 섞일 때는
  `PanelContext.to_daily` 를 통해서만 승격된다 — look-ahead 를 구조로 막는 설계다.
- **누가 import 하는가** (`grep -rn "dsl.expr import" src scripts`):
  - `factor/dsl/context.py`(`Panel`), `factor/dsl/registry.py`(`Expr`, `Panel`), `factor/pipeline.py`(`Given` — 수정 브랜치에서 추가),
    `factor/universe/filters.py`(`F`), `factor/library/*`(`F`, `Expr`, `Panel`, `GridError`, `_require_daily` — `price.py` 가
    내부 헬퍼를 import 한다).
  - 테스트: `tests/factor/test_dsl.py`, `test_production.py`, `test_audit_fix_perf_equivalence.py`(`expr_mod._residualize` 를
    monkeypatch).
- **무엇을 import 하는가**: `operator`, `abc`, `dataclasses`, `numpy`, `pandas`. `PanelContext` 는 TYPE_CHECKING 으로만
  (순환 방지).
- **import 시점 부수효과**: 모듈 끝에서 `F = _FieldNamespace()` 싱글턴을 만든다. 그 외 없음. 팩터 등록 부수효과는
  `factor/library/*` 쪽이다.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `Grid` | 타입 | `Literal["quarterly", "daily"]` | 패널 그리드 |
| `_GROWTH_DENOM_FLOOR` | 상수 | `1e-9` | `_safe_div` 의 분모 절대값 하한(절대값이다 — 주석의 "매출 대비 비율"과 다르다, §5) |
| `Panel` | frozen dataclass | `(data, grid, avail=None)` | `data`: (날짜 × 종목). 분기면 행 = calendardate, 일별이면 행 = 거래일. `avail`: 분기 패널의 셀별 공시일(같은 모양, datetime64). `with_data(df)` 는 그리드·avail 을 유지한 새 패널 |
| `_merge_avail` | 함수 | `(a, b) -> DataFrame \| None` | 두 공시일 프레임의 outer 정렬 후 element-wise max, 한쪽 NaT 면 다른 쪽 |
| `Expr` | ABC | `eval(ctx) -> Panel`, `describe() -> str` | 산술 연산자(`+ − × ÷`, 단항 `−`, `abs`)와 트랜스폼 메서드(`ttm`, `qoq`, `yoy`, `accel`, `lag`, `mom`, `ma`, `rolling_std`, `pct_change`, `winsor`, `zscore`, `rank`, `neutralize`) |
| `Field` | 노드 | `(name)` | `ctx.field(name)`. 그리드는 스키마 메타가 정한다 |
| `Const` | 노드 | `(value)` | 단독 평가 불가(`_ConstOnly`). `BinOp` 가 상대 모양으로 브로드캐스트한다 |
| `Given` | 노드(수정 브랜치 추가) | `(panel)` | 이미 평가된 `Panel` 을 그대로 내놓는 리프. `eq=False` — 동일성 비교·해시 |
| `BinOp` | 노드 | `(left, right, fn, symbol)` | 두 피연산자를 평가하고 `_align` 후 `fn`. 같은 그리드면 outer 정렬, 다르면 분기를 승격(일별 쪽 모양 유지). 분기끼리면 avail 을 max 합성 |
| `UnaryOp` | 노드 | `(child, fn, label)` | 데이터에만 `fn`(그리드·avail 유지) |
| `TTM` | 노드 | `(child)` | 분기 전용. 스톡 필드(단일 `Field` 이고 `kind=="stock"`)면 그대로, 아니면 `rolling(4, min_periods=4).sum()` |
| `Growth` | 노드 | `(child, periods, label)` | 분기 전용. `(x_t − x_{t−p}) / \|x_{t−p}\|`(`_safe_div`) |
| `Diff` | 노드 | `(child, periods, label)` | `x − x.shift(p)`. 그리드 검사 없음 |
| `Shift` | 노드 | `(child, periods)` | `x.shift(p)`. 그리드 검사·부호 검사 없음 |
| `Momentum` | 노드 | `(child, days, skip)` | 일별 전용. `x.shift(skip) / x.shift(days) − 1` |
| `Rolling` | 노드 | `(child, days, how)` | 일별 전용. `rolling(days, min_periods=max(2, days//2)).<how>()` |
| `PctChange` | 노드 | `(child, days)` | `x.pct_change(days)`(pandas 기본 `fill_method`). 그리드 검사 없음 |
| `CrossSection` | 노드 | `(child, how, param=0.01, group=None)` | 행(날짜) 단위 winsor/zscore/rank. `group` 이면 그룹별 |
| `Neutralize` | 노드 | `(child, keys)` | 행 단위 OLS 잔차(`_residualize`). 설계는 `ctx.design_matrix(keys, panel)` |
| `GridError` | 예외 | `ValueError` 하위 | 그리드 오용 |
| `F` | 객체 | `F.name` / `F["name"]` | `Field(name)` 팩토리. `_` 로 시작하는 속성은 `AttributeError` |

## 3. 데이터 흐름

```text
FactorSpec.expr (예: F.gp / F.assets)
  └─ BinOp.eval(ctx)
       ├─ _eval_pair: Field.eval → ctx.field("gp")      Panel(q×N, "quarterly", avail_SF1)
       │              Field.eval → ctx.field("assets")  Panel(q×N, "quarterly", avail_SF1)
       ├─ _align: 같은 그리드 → outer 정렬, avail = _merge_avail(max)
       │          다른 그리드 → ctx.to_daily(분기.data, 분기.avail) 후 일별 쪽 모양으로 정렬, avail=None
       └─ Panel(fn(l, r), grid, avail)
FactorSpec.scoring_expr()                               꼬리: (1.0 / x) → winsor(p) → neutralize(keys) → −x
  └─ CrossSection.eval → _apply_cross_section(...)      행 단위 quantile·clip
  └─ Neutralize.eval → ctx.design_matrix → _residualize 날짜 루프 OLS
pipeline.factor_panel (B-2 수정 후)
  base = spec.expr.eval(ctx) → (일별이면) 신호일 행으로 축소 → Given(base) 위에 같은 꼬리 → eval_daily
```

- **PIT 경로**: 분기 데이터가 일별로 넘어가는 지점은 `_align`(혼합 BinOp)과 `PanelContext.eval_daily` 둘뿐이다. 둘 다
  `Panel.avail`(소스별 공시일의 element-wise max)로 `to_daily` 를 부른다. 분기 트랜스폼(`TTM`, `Growth`, `Shift`, `Diff`)은 avail 을
  그대로 보존한다 — "종목 안에서 datekey 가 단조증가하므로 현재 행의 공시일이 윈도의 최댓값"이라는 전제다(`Panel` 독스트링).
- **look-ahead 가 새는 유일한 문법 경로**: `lag(p)`/`Shift` 와 `mom(days, skip)` 는 정수를 그대로 `shift` 에 넘긴다. 음수를 주면
  미래 행을 현재로 당겨 온다. 라이브러리는 전부 양수만 쓴다(§5 Low).
- **행이 줄어드는 곳**: `_residualize` 의 `dropna`(통제변수 결측 종목 → 잔차 NaN), 관측이 `K+2` 미만인 날짜(행 전체 NaN),
  `_safe_div` 의 0 분모(NaN), `TTM` 의 `min_periods=4`(4분기 미만 NaN), `Rolling` 의 `min_periods`. 모두 로그가 없다. 결측을 결측으로
  두는 보수적 방향이라 CLAUDE.md §1 의 "조용한 절단"(요청보다 적게 받기)과는 다르지만, 중립화가 전 종목을 버리는 경우는
  잡아야 한다(`dsl/context.py` 리뷰의 분기 + size 지적).

## 4. 심층 리뷰

### 4.1 `Panel`

- frozen dataclass(`eq=True` 기본)라 `__eq__` 가 DataFrame 필드를 비교하고, `__hash__` 는 필드 해시를 시도해 `TypeError` 다.
  코드는 패널을 비교·해시하지 않는다. `Given(eq=False)` 가 패널을 필드로 들어도 `Given` 은 동일성 해시를 쓰므로 안전하다.
- `with_data` 는 avail 을 그대로 복사한다 — 데이터 모양이 바뀌는 트랜스폼(없음)이 생기면 avail 과 어긋날 수 있다.

### 4.2 `_merge_avail`

1. 한쪽이 None 이면 다른 쪽(일별 패널과의 혼합에서 쓰지 않는다 — 분기끼리만 호출된다).
2. `a.align(b, join="outer")` → `datetime64[ns]` 배열로 바꿔 `where(isnat(a), b, where(isnat(b), a, maximum(a, b)))`.
- 한쪽 값이 결측이고 avail 만 있는 셀: 결과 값은 어차피 NaN 이라 avail 이 이르든 늦든 무해하다.
- 한쪽 avail 이 NaT 이고 값은 있는 셀(데이터 불일치): 다른 쪽 공시일을 쓴다 — 값이 공시일 없이 존재하는 이상 상태를 그대로
  통과시킨다. 실스토어에서는 avail 이 값과 같은 행에서 오므로 일어나지 않는다.
- 비용: 분기 그리드(≈120 × N)라 가볍다.

### 4.3 `Expr`(연산자·트랜스폼 메서드)

- 산술 연산자는 `_lift` 로 스칼라를 `Const` 로 감싼다. 나눗셈은 `_safe_div`(0 분모 → NaN, ±inf → NaN).
- 비교 연산자는 정의하지 않는다. 노드가 dataclass(`eq=True`)라 `F.a == F.b` 는 Expr 가 아니라 bool 을 돌려준다(필드 비교).
  `_composites.Predicate` 는 람다로 비교를 감싸 이 함정을 피한다.
- `accel(periods=4)` 는 `Diff` 이고, `lag` 는 `Shift` 다 — 둘 다 그리드를 보지 않는다(§4.10).

### 4.4 `Field` / `Const` / `Given`

- `Field.eval` 은 `ctx.field(name)` 위임. `describe` 는 이름.
- `Const.eval` 은 `_ConstOnly` 를 던진다. 팩터 표현식이 상수 하나뿐이면(`factor("X", Const(1.0))`) 이 내부 예외가 그대로 터진다.
  `_eval_pair` 는 양쪽 다 상수면 `ValueError` 를 따로 던진다.
- `Given`(B-2 수정의 일부): `eval` 은 들고 있는 `Panel` 을 그대로 반환한다. 복사하지 않으므로 꼬리 노드가 제자리 변경을 하면
  원본이 바뀐다 — 모든 노드가 새 프레임을 만들므로 안전하다. `describe` 는 `"<given>"` 이라 레지스트리 문서화(`formula`)에는
  쓰지 않는다(파이프라인 내부 전용). `eq=False` 라 `frozen` 이어도 해시는 `object.__hash__` 다.

### 4.5 `_safe_div`

- `a / b.where(b.abs() > 1e-9)` 후 `replace([inf, −inf], NaN)`.
- 하한이 **절대값** `1e-9` 다. 달러 단위 재무 값에서는 사실상 "정확히 0" 만 걸러낸다. 상수 주석(`_GROWTH_DENOM_FLOOR`)은
  "매출 대비 비율"이라고 적어 구현과 다르다(§5 Low). 작은 분모(예: 순이익 $1)의 성장률·배수 폭발은 막지 못하고, 이는
  `winsor(0.01)` 꼬리가 사후에 자른다.
- `b` 가 NaN 이면 결과 NaN. `a` 가 inf 인 경우도 NaN 으로 바뀐다.

### 4.6 `BinOp` / `_eval_pair` / `_broadcast` / `_align`

`BinOp.eval`:
1. `_eval_pair`: 상수 쪽을 상대 패널의 (index, columns)·그리드·avail 로 브로드캐스트한다. 상수 프레임 D × N float(일별이면
   풀 폭 1.25GB)을 실제로 만든다 — `1.0 / x` 꼬리가 일별 그리드였을 때 수정 전에는 이 한 장이 추가로 있었다. B-2 수정 후
   일별 팩터의 꼬리는 신호일 행이라 작다.
2. `_align`:
   - 같은 그리드: `align(join="outer")` — 날짜·종목 합집합. 분기끼리면 avail 을 `_merge_avail` 로 max 합성.
   - 다른 그리드: 분기 쪽을 `ctx.to_daily(data, avail)` 로 승격. 분기가 왼쪽이면 `promoted.align(daily, join="right")`, 오른쪽이면
     `daily.align(promoted, join="left")` — 둘 다 **일별 쪽의 날짜·종목 모양**을 유지한다. 분기에만 있는 종목은 버려진다(정상).
3. `Panel(fn(l, r), grid, avail)`.
- 승격 결과는 컨텍스트 LRU 에 들어간다. 같은 분기 프레임 객체가 다시 오면 재사용된다(`ctx.quarterly[name]` 은 같은 객체지만,
  `BinOp` 결과 같은 파생 분기 프레임은 매번 새 객체라 재사용되지 않는다).
- 복잡도: outer `align` 은 두 프레임을 복사한다(일별 D × N 이면 두 장 추가).

### 4.7 `UnaryOp`

- `-df`, `df.abs()` 등. 그리드·avail 유지. 새 프레임 1장.

### 4.8 `TTM`

1. `_require_quarterly` — 일별이면 `GridError`(forward-fill 된 값의 합산 방지).
2. `_is_stock(child)` 이면 그대로. 단일 `Field` 일 때만 스키마 `kind` 를 본다 — `(F.assets / F.x).ttm()` 처럼 복합식이면
   스톡 여부를 모르고 4분기 합을 한다(라이브러리 규율에 맡긴다).
3. 아니면 `rolling(4, min_periods=4).sum()` — **행 기준** 4개다. 와이드 프레임의 행은 전 종목의 calendardate 합집합이므로,
   한 종목의 분기가 비어 있으면(NaN) 그 분기를 포함하는 4개 창이 전부 NaN 이 된다(보수적). 분기 인덱스가 실제 분기 간격이라는
   전제(Sharadar `calendardate` 는 분기말로 정규화) 위에서 맞다. 비표준 결산 종목도 calendardate 는 표준 분기말로 매핑된다
   (CLAUDE.md §3: `datekey < calendardate` 가 정상인 경우).
- avail 은 현재 행의 것을 유지한다. 4분기 중 가장 늦은 공시가 현재 행이라는 단조성 전제다.

### 4.9 `Growth`

- `prev = cur.shift(p)`(행 기준 p 분기 전), `_safe_div(cur − prev, |prev|)`. 분모 절대값으로 적자 축소를 성장으로 읽는다.
- `p=4`(YoY)는 계절성을 제거한다. `p=1`(QoQ)은 계절성이 남는다(설계 선택).
- `prev` 가 0 이면 NaN. 부호가 바뀌는 경우(−10 → +10)는 `(20)/10 = 2.0` 으로 큰 양수다.

### 4.10 `Diff` / `Shift`

- 그리드 검사가 없다. 같은 `lag(4)` 가 분기 그리드에서는 4분기, 일별 그리드에서는 4거래일이다. 라이브러리는 의미에 맞게 쓰지만
  (예: `_quarterly_ops.py` 의 `(expr + expr.lag(1)) / 2.0`, `price.py` 의 `sharpe_expr(d).lag(d)`) 문법이 단위를 강제하지 않는다.
- **음수 `periods` 를 막지 않는다.** `x.lag(-1)` 은 다음 분기(또는 다음 날) 값을 현재로 가져온다 — PIT 불변식(CLAUDE.md §3)을
  표현식 한 줄로 깨는 경로다. 현재 라이브러리 사용처는 전부 양수다(§5 Low).
- avail 은 현재 행 것을 유지한다. 양수 lag 에서는 과거 행의 공시일 ≤ 현재 행 공시일이라 맞다.

### 4.11 `Momentum`

- `_require_daily`. `end = x.shift(skip)`, `start = x.shift(days)`, `_safe_div(end, start) − 1`.
- 12-1 모멘텀은 `mom(252, skip=21)` = `close[t−21] / close[t−252] − 1`. t 일 종가까지의 정보만 쓴다(`skip ≥ 0` 일 때).
- `skip > days` 를 막지 않는다(음의 창). 음수 `skip` 은 look-ahead(§4.10 과 같은 지적).
- 가격 공백(NaN)이 `start` 나 `end` 위치에 있으면 그 날 모멘텀은 NaN 이다.

### 4.12 `Rolling`

- `_require_daily`. `rolling(days, min_periods=max(2, days // 2))` — 창의 절반만 관측돼도 값을 낸다. 상장 직후 종목의 252일
  변동성이 126일 관측으로 계산된다(설계 선택, 문서화돼 있지 않다).
- `how` 는 `getattr(roll, how)()` — Literal 밖 문자열은 `AttributeError`. `Expr` 메서드는 `mean`·`std` 만 노출한다.

### 4.13 `PctChange`

- 그리드 검사 없이 `panel.data.pct_change(days)` — pandas 2.3.3 의 기본 `fill_method="pad"`(폐기 예정)를 쓴다. 가격 공백이 있으면
  `FutureWarning` 과 함께 앞값을 채워, 재개일 수익이 공백 전후 누적 변화가 된다. 엔진·`evaluator` 는
  `pct_change(fill_method=None)` 을 쓰므로 **라이브러리의 수익률(`library/price.py::_RET`, `library/quality.py::_DAILY_RET`)과 엔진의
  수익률 규약이 다르다**(§5 Low, 감사 1-13 과 같은 계열의 반대 방향).
- 분기 그리드에 걸면 부호 있는 분모의 QoQ 가 된다(`Growth` 는 `|분모|`). `flow_proxy.py` 의 `(short_interest / sharesbas).pct_change(21)`
  은 FMP 의존이라 현재 도달 불가다(감사 D-1).

### 4.14 `CrossSection` / `_apply_cross_section` / `_cross_section_rows` / `_group_masks`

- `_cross_section_rows`(행 단위):
  - `rank`: `rank(axis=1, pct=True)` — 평균 순위 백분위(0, 1].
  - `winsor`: `lo = quantile(p, axis=1)`, `hi = quantile(1−p, axis=1)`(선형 보간), `clip(lower=lo, upper=hi, axis=0)`. 관측이 없는
    행은 임계가 NaN 이고, pandas `clip` 은 NA 임계를 "자르지 않음"으로 다룬다 — 값도 NaN 이라 무해하다. 관측 1~2개 행은 사실상 변화 없음.
  - `zscore`: 평균·모표준편차(`ddof=0`), 표준편차 0 이면 NaN.
  - 기타 문자열은 `ValueError`.
- 그룹 경로: `ctx.groups` 로 라벨 프레임을 (행 × N) object 로 타일링하고, 라벨마다 `data.where(mask)` → 행 단위 연산 →
  `combine_first`. O(G · 행 · N). 라이브러리 사용처가 없다(감사 B-12).
- 복잡도(일별 D 행): `quantile(axis=1)` 두 번은 행마다 정렬이라 O(D · N log N). 수정 전에는 SIZE·PFCR 의 윈저가 D 행 전체에서
  돌았고, B-2 수정 후 신호일 행에서만 돈다.

### 4.15 `Neutralize` / `_residualize`

`_residualize(data, design)`:
1. `design` 이 비면 `data` 그대로.
2. `out = NaN(data 모양)`, `controls = list(design.values())`.
3. 날짜마다:
   - `y = data.loc[date]`, `cols = [c.loc[date] ...]`(설계 프레임은 panel 과 같은 인덱스라 항상 있다).
   - `concat([y, x0, x1, ...], axis=1).dropna()` — y 또는 통제변수 하나라도 결측인 종목 제외.
   - 관측 `< K + 2` 면 그 날짜 행 전체 NaN(`continue`).
   - `X = [1, x...]`, `β̂ = lstsq(X, y, rcond=None)`, `out.loc[date, 남은 종목] = y − X β̂`.
- 수학: 절편 + 섹터 더미 K−1 개 + (선택) log mcap. 섹터만이면 잔차는 섹터 내 평균 제거와 같다. 특정 날짜에 어떤 섹터의 관측이
  0 이면 그 더미 열이 전부 0 이라 X 가 계수 부족이 되지만, `lstsq` 의 최소노름 해에서도 **잔차(투영의 여공간 성분)는 유일**하므로
  결과는 옳다.
- 실패 양식: 통제변수 결측 종목(섹터 라벨 없음, mcap ≤ 0)은 잔차 NaN 으로 빠진다. 의도된 동작이지만 로그가 없다. 분기 그리드에
  `size` 를 걸면 행 전체가 버려진다(`dsl/context.py` 리뷰 §5).
- 복잡도: Python 날짜 루프 × (K+2 개 시리즈 `concat` + 레이블 setitem) — O(행 · K · N). 수정 전 일별 그리드 중립화 팩터
  (PRR·PITR·EV_RD 등)에서 D ≈ 7,450 회 돌았다(감사 B-2). 수정 후 신호일(≈357)·분기(≈120) 행에서만 돈다. 루프 자체와 레이블
  setitem 은 그대로다. 섹터만인 경우 `groupby(..., axis=1).transform("mean")` 으로 루프를 없애는 안은 부동소수 결과가 ulp 단위로
  달라질 수 있어 감사가 별도 결정 사항으로 남겼다.

### 4.16 `_require_quarterly` / `_require_daily` / `_is_stock`

- 그리드가 다르면 `GridError` 에 표현식 문자열을 담는다. 자식을 평가한 뒤 검사하므로 실패 전에 자식 계산 비용을 낸다(정상).
- `_is_stock` 은 단일 `Field` 만 본다(§4.8).

### 4.17 `_FieldNamespace` / `F`

- `F.xxx` 는 이름 검증 없이 `Field` 를 만든다. 오타는 평가 시 `get_field` 에서 터진다(정의 시가 아니다). `_` 접두 속성은
  `AttributeError` 로 막는다 — 던더 속성 조회(`copy`·`pickle`·`hasattr`)가 `Field("__deepcopy__")` 같은 노드를 만들지 않게 하는 장치로 보인다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| High | `factor/dsl/expr.py::Given` · `_residualize` | 일별 그리드 중립화가 D 행 전체에서 날짜 루프 OLS 를 돌았다. `Given` 리프를 추가해 파이프라인이 신호일 행에서만 꼬리를 건다(값 비트 동일). `_residualize` 의 Python 루프 자체는 그대로다 | B-2 — 수정됨(PR fix/audit-critical-high) |
| Medium | `factor/dsl/expr.py::_residualize` | 섹터만 중립화하면 그룹 평균 제거로 루프를 없앨 수 있으나 결과가 ulp 단위로 달라져 연구 수치 결정이 필요하다 | B-2(남은 개선) — 미수정 |
| Low | `factor/dsl/expr.py::_apply_cross_section` · `_group_masks` | 그룹별 횡단면이 라벨을 행 × N 으로 타일링하고 라벨마다 `combine_first`(사용처 없음) | B-12 — 미수정 |
| Low | `factor/dsl/expr.py::Shift` · `Momentum` · `Expr.lag` | 음수 `periods`/`skip` 를 막지 않는다 — `x.lag(-1)` 한 줄로 미래 행을 당겨 온다(CLAUDE.md §3). 라이브러리는 전부 양수라 잠복. 생성 시 `periods ≥ 0` 검사로 막을 수 있다 | 신규 |
| Low | `factor/dsl/expr.py::Diff` · `Shift` · `PctChange` | 그리드 검사가 없어 같은 `periods` 가 분기에서는 분기, 일별에서는 거래일이다. `PctChange` 를 분기에 걸면 `Growth` 와 달리 부호 있는 분모다 | 신규 |
| Low | `factor/dsl/expr.py::PctChange` | pandas 기본 `fill_method="pad"`(2.x 폐기 예정)를 쓴다. 라이브러리 일별 수익률(`_RET`, `_DAILY_RET`)은 공백을 앞값으로 이어 붙이고, 엔진은 `fill_method=None` 이라 두 규약이 다르다(감사 1-13 의 반대 방향) | 신규 |
| Low | `factor/dsl/expr.py::_GROWTH_DENOM_FLOOR` · `_safe_div` | 주석은 "매출 대비 비율"이라 하지만 구현은 절대값 `1e-9` 라 사실상 정확한 0 만 거른다. 문서와 구현 불일치(CLAUDE.md "방치 금지") | 신규 |
| Low | `factor/dsl/expr.py::Const` | 상수 단독 팩터는 내부 예외 `_ConstOnly` 로 죽는다 — 사용자용 메시지가 아니다 | 신규 |
| Low | `factor/dsl/expr.py::_residualize` | 통제변수 결측 종목·관측 `< K+2` 날짜를 NaN 으로 버리면서 로그를 남기지 않는다. 의도된 동작이지만 분기 + size 같은 전량 탈락을 알아챌 수단이 없다 | 신규 |

## 6. 테스트 커버리지

| 테스트 | 덮는 것 |
|---|---|
| `tests/factor/test_dsl.py::TestGridSafety` | 일별에 `yoy` → `GridError`, 분기에 `mom` → `GridError`, 혼합 그리드 승격 |
| `tests/factor/test_dsl.py::TestTransforms` | TTM 의 플로/스톡 구분, YoY 절대값 분모, `accel` = 2차 차분, 0 나눗셈 NaN, 섹터 중립화 = 그룹 평균 제거 |
| `tests/factor/test_dsl.py::TestPointInTime` | 혼합 그리드에서 공시일 전 비노출 |
| `tests/factor/test_production.py::TestStore::test_mixed_source_expression_uses_latest_availability` | `_merge_avail` 의 element-wise max |
| `tests/factor/test_audit_fix_perf_equivalence.py::TestFactorPanelEquivalence` | `Given` 경로의 비트 동일성(역수·윈저·부호·섹터·섹터+사이즈), `_residualize` 가 신호일 행에서만 호출되는지(monkeypatch spy) |

공백:
- 음수 `lag`/`skip` 거부(현재 없음)를 고정하는 테스트가 없다.
- `PctChange` 의 결측 처리(pad)와 엔진 규약의 차이를 다루는 테스트가 없다.
- `CrossSection(how="zscore"/"rank", group=...)` 그룹 경로 테스트가 없다(사용처도 없다).
- `_residualize` 의 계수 부족(어떤 날 섹터 관측 0) 상황에서 잔차가 옳은지 직접 검사하는 테스트가 없다.
- `Rolling` 의 `min_periods = days // 2` 동작을 고정하는 테스트가 없다.
- `_safe_div` 하한이 절대값이라는 점(작은 분모 통과)을 고정하는 테스트가 없다.
