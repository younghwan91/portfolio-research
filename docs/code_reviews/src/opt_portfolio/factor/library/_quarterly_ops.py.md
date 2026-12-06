# `src/opt_portfolio/factor/library/_quarterly_ops.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 교차 참조 ID 는 `AUDIT_MASTER.md`(2026-12-06) 의 것이다.

## 1. 역할과 위치

- **서브시스템:** 팩터 엔진(`factor/`)의 팩터 라이브러리 내부 헬퍼. 밑줄 접두사(`_quarterly_ops`)가 말하듯
  라이브러리 모듈끼리만 쓰는 비공개 모듈이다. `library/__init__.py` 의 import 목록과 `__all__` 에 없다.
- **역할:** DSL(`factor/dsl/expr.py`)에 없는 **분기 그리드 전용 롤링 연산**과 **기초·기말 평균 잔액**
  헬퍼를 제공한다. DSL 의 `Rolling` 노드는 `_require_daily` 로 일별 그리드만 받으므로, 분기 그리드에서
  표준편차·평균을 내려면 별도 노드가 필요하다.
- **이 모듈을 import 하는 곳 (grep):**
  - `factor/library/quality.py` — `avg_balance`(모듈 상단), `quarterly_rolling_std`(모듈 중간, `# noqa: E402`).
  - `factor/library/_composites.py` — `avg_balance`.
  - `tests/` 에는 직접 import 가 없다. `tests/factor/test_vendor_contract.py` 가 docstring 문자열로
    `avg_balance()` 를 언급할 뿐이다.
- **이 모듈이 import 하는 것:** `factor.dsl.context.PanelContext`, `factor.dsl.expr.{Expr, GridError, Panel}`,
  표준 `dataclasses.dataclass`. pandas 는 직접 import 하지 않는다(`Panel.data` 의 메서드만 쓴다).
- **import 시 부수효과:** 없다. `factor(...)` 를 호출하지 않으므로 `REGISTRY` 에 아무것도 등록하지 않는다.
  다만 이 모듈을 `opt_portfolio.factor.library._quarterly_ops` 경로로 import 하면 파이썬이 상위 패키지
  `factor/library/__init__.py` 를 먼저 실행하므로, **결과적으로 라이브러리 전체(158개 팩터)가 등록된다.**

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `QuarterlyRolling` | `@dataclass(frozen=True)` `Expr` 노드 | `QuarterlyRolling(child: Expr, window: int, how: str)` | 입력 child 는 분기 그리드여야 한다(아니면 `GridError`). 출력은 같은 (calendardate × ticker) 모양의 분기 패널이고 `avail` 은 child 의 것을 그대로 보존한다. 단위는 child 와 같다(std·mean 모두 원단위). |
| `quarterly_rolling_std` | 함수 | `(expr: Expr, window: int) -> Expr` | `QuarterlyRolling(expr, window, "std")`. 표본표준편차(pandas 기본 `ddof=1`). |
| `quarterly_rolling_mean` | 함수 | `(expr: Expr, window: int) -> Expr` | `QuarterlyRolling(expr, window, "mean")`. **참조 0** (AUDIT D-2). |
| `avg_balance` | 함수 | `(expr: Expr) -> Expr` | `(expr + expr.lag(1)) / 2.0`. 분기 그리드 스톡 항목의 직전 분기·당분기 평균. 일별 그리드에 걸어도 에러가 나지 않는다(아래 §4.4). |

## 3. 데이터 흐름

### 3.1 입력

- 이 모듈은 필드를 직접 읽지 않는다. 호출자가 넘긴 `Expr` 을 평가해서 얻은 `Panel` 을 변환한다.
- 실제 호출 경로의 입력(호출자 기준):
  - `avg_balance(F.equity)`·`avg_balance(F.assets)`·`avg_balance(F.invcap)` — Sharadar SF1 ARQ 의
    `equity`·`assets`·`invcap`(달러, 스톡, 분기 그리드, 공시일 = SF1 `datekey`).
  - `quarterly_rolling_std(F.netinc / F.assets, window=20)` — SF1 `netinc`(플로우)/`assets`(스톡)
    분기 비율.

### 3.2 변환 단계

```text
child.eval(ctx) ─▶ Panel(data: calendardate × ticker, grid="quarterly", avail: calendardate × ticker datekey)
   │
   ├─ QuarterlyRolling: grid 검사 → data.rolling(window, min_periods=max(4, window//2)).<how>()
   │                    → Panel(data', grid 그대로, avail 그대로)
   │
   └─ avg_balance:      BinOp(+)(child, Shift(child, 1)) → BinOp(/)(…, Const 2.0)
                        → 같은 그리드 outer align, avail 은 _merge_avail(element-wise max)
```

- **모양:** 입력·출력 모두 (calendardate × ticker). 행은 `PITStore._load_quarterly` 의 `pivot_table` 이 만든
  calendardate 인덱스(오름차순)이고 열은 티커다.
- **"한 행 = 한 분기" 전제:** `rolling(window)` 과 `lag(1)`(= `DataFrame.shift(1)`) 은 **행 개수**로 움직인다.
  달력 날짜가 아니다. `PITStore._load_quarterly` 는 필드마다 `pivot_table(..., aggfunc="first")` 를 따로
  부르고, pandas `pivot_table` 은 기본 `dropna=True` 라 **그 필드가 모든 티커에서 결측인 calendardate 행을
  버린다.** 유니버스 전체(수천 종목)에서는 사실상 모든 분기에 값이 있어 문제가 없지만, 티커를 몇 개로
  좁힌 컨텍스트에서는 행이 빠지면서 `lag(1)` 이 두 분기 전을, `rolling(20)` 이 20행 = 20분기보다 긴
  기간을 가리킬 수 있다(§5 QO-3).
- **PIT(look-ahead 차단):** 이 모듈의 노드는 `avail` 을 바꾸지 않는다. 롤링 창은 **현재 행과 과거 행**만
  쓰고, 종목 안에서 `datekey` 는 calendardate 를 따라 단조 증가한다는 것이 `Panel` docstring 의 전제다
  (`store.py` 가 최초 공시 기준으로 dedup). 따라서 현재 행의 공시일이 창 전체의 최댓값이고, 일별 승격
  (`PanelContext.to_daily`) 은 그 공시일 이후에만 값을 노출한다. `avg_balance` 의 `BinOp` 는 두 피연산자가
  같은 소스라 avail 이 같고, `_merge_avail` 의 max 는 현재 행 공시일이 된다.
- **NaN 전파:**
  - `QuarterlyRolling`: 창 안의 유효값이 `max(4, window//2)` 개 미만이면 NaN. 창 안의 NaN 은 건너뛴다
    (pandas rolling 은 NaN 을 세지 않는다). 즉 20분기 창에서 10분기만 있어도 값이 나온다.
  - `avg_balance`: 당분기·직전분기 중 하나라도 NaN 이면 NaN(`operator.add` 는 NaN 을 전파). 상장 첫 분기,
    결측 분기 직후 분기는 NaN 이다. 분모로 쓰이면 `_safe_div` 를 거쳐 비율도 NaN 이 된다.

### 3.3 출력

- 분기 그리드 `Panel`. 호출자 팩터가 일별 필드(`mcap` 등)와 섞이면 `_align` 이 `to_daily` 로 승격한다.
  이 모듈의 결과만으로는 승격이 일어나지 않는다.

## 4. 심층 리뷰

### 4.1 `QuarterlyRolling`

- **계산:**
  1. `panel = self.child.eval(ctx)`.
  2. `panel.grid != "quarterly"` 이면 `GridError` (메시지에 `quarterly_rolling_<how>` 와 child 의 `describe()`).
  3. `roll = panel.data.rolling(self.window, min_periods=max(4, self.window // 2))`.
  4. `getattr(roll, self.how)()` — `how` 문자열로 pandas `Rolling` 메서드를 동적으로 고른다.
  5. `panel.with_data(...)` — grid·avail 보존.
- **`describe()`:** `q_<how><window>(<child>)`, 예: `q_std20((netinc / assets))`.
- **min_periods 규칙:** `max(4, window // 2)`. `window=20` 이면 10. 일별 `Rolling` 의 `max(2, days // 2)` 와
  하한이 다르다(분기 표본이 적어 최소 4분기를 강제).
- **엣지 케이스:**
  - `window < 4` 이면 `min_periods`(4) 가 `window` 보다 커서 pandas 가 평가 시점에 `ValueError`
    ("min_periods must be <= window")를 낸다. 생성 시점에는 검사하지 않는다(§5 QO-1).
  - `how` 는 `str` 이라 오타(`"stdev"`)는 평가 시점의 `AttributeError` 로만 드러난다. 일별 `Rolling.how` 는
    `Literal[...]` 로 타입이 좁혀져 있는데 이쪽은 아니다(§5 QO-2).
  - `std` 는 pandas 기본 `ddof=1`. 창 안 유효값이 1개면 NaN 이지만 min_periods 가 4 이상이라 도달하지 않는다.
  - 상수 시계열의 std 는 0 이다. `EARNINGS_VOL`(direction −1) 에서 0 은 "가장 좋음"으로 랭크된다.
- **복잡도:** pandas rolling 은 열마다 O(T·window) 가 아니라 O(T) 누적 알고리즘(`std`/`mean`)이다.
  분기 그리드는 T ≈ 120행이라 비용은 무시할 만하다.
- **실패 모드:** 일별 그리드 child → `GridError`(의도된 가드). 분기 그리드에서 행이 빠진 경우 창이
  달력상 더 길어지는 것은 감지하지 못한다.

### 4.2 `quarterly_rolling_std`

- `QuarterlyRolling(expr, window=window, how="std")` 를 반환하는 얇은 팩토리.
- 사용처: `quality.py::EARNINGS_VOL` (`quarterly_rolling_std(F.netinc / F.assets, window=20)`).

### 4.3 `quarterly_rolling_mean`

- `QuarterlyRolling(expr, window=window, how="mean")` 를 반환한다.
- `src scripts tests run.py` 어디에서도 참조하지 않는다(AUDIT D-2 에 Low 로 이미 등재).

### 4.4 `avg_balance`

- **계산:** `(expr + expr.lag(1)) / 2.0`. DSL 연산자 오버로딩으로 다음 트리가 된다.

```text
BinOp(_safe_div, "/")(
    BinOp(operator.add, "+")(expr, Shift(expr, 1)),
    Const(2.0),
)
```

- 분모 `Const(2.0)` 은 `_eval_pair` 에서 좌변 모양으로 브로드캐스트되고, `_safe_div` 의
  `b.abs() > 1e-9` 가드는 2.0 에 대해 항상 참이라 영향이 없다.
- **설계 근거(docstring):** 벤더의 `equityavg`·`assetsavg`·`invcapavg` 가 ARQ 차원에서 전부 null 이라는 실측
  (2026-08-05). `tests/factor/test_vendor_contract.py` 가 이 실측을 계약으로 고정한다.
- **의미:** "기초·기말 평균"이라 부르지만 **분기 기준**이다. 당분기말과 직전분기말 잔액의 평균이다.
  - ROE·ROA 처럼 분자가 **한 분기** 플로우면 분자·분모 기간이 맞는다.
  - `ROE_TTM`·`ROA_TTM`·`ASSET_TURNOVER_TTM`(quality.py) 처럼 분자가 **4분기 합**이면 연간 평균
    (`(x_t + x_{t-4})/2` 또는 5점 평균)이 정의상 맞다. 이 헬퍼는 그 경우에도 2점 분기 평균을 준다
    (quality.py 리뷰 QL-5 에서 다룬다).
  - `oap.py::_avg_assets` 는 `(assets + assets.lag(4)) / 2` 로 연간 평균을 따로 정의한다. 두 "평균"이
    공존한다.
- **그리드:** 그리드 검사를 하지 않는다. 일별 child 에 걸면 `lag(1)` 이 1거래일 전이 되어 "전일·당일 평균"을
  조용히 만든다. 현재 라이브러리의 호출은 전부 분기 스톡 필드라 실제 피해는 없다.
- **NaN:** 직전 분기가 없으면 NaN. 상장(데이터 시작) 첫 분기 값은 항상 NaN 이다.
- **복잡도:** `Shift`·`BinOp` 두 번. O(T·N), 분기 그리드라 가볍다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT ID |
|---|---|---|---|
| Low | `factor/library/_quarterly_ops.py::QuarterlyRolling` | `window < 4` 면 `min_periods=max(4, window//2)` 가 `window` 를 넘어 평가 시점에 pandas `ValueError` 가 난다. 생성 시점(`__post_init__`)에서 `window >= 4` 를 검사하지 않는다. 현재 유일한 호출(`window=20`)은 안전하다. (QO-1) | 신규 |
| Low | `factor/library/_quarterly_ops.py::QuarterlyRolling` | `how: str` 을 `getattr(roll, self.how)` 로 쓴다. 일별 `Rolling.how` 처럼 `Literal["std", "mean", ...]` 로 좁히지 않아 오타가 mypy 를 통과하고 평가 시점 `AttributeError` 로만 드러난다. (QO-2) | 신규 |
| Low | `factor/library/_quarterly_ops.py::avg_balance`, `::QuarterlyRolling` | 분기 연산이 행 개수 기반(`shift`/`rolling`)이다. `PITStore._load_quarterly` 의 필드별 `pivot_table`(기본 `dropna=True`)은 선택한 티커 전부가 결측인 calendardate 행을 버리므로, 좁은 티커 집합의 컨텍스트에서는 `lag(1)`·`rolling(20)` 이 달력상 다른 기간을 가리킬 수 있다. 전 종목 컨텍스트에서는 실질 영향이 없다. 분기말 연속성을 검사하는 가드가 없다. (QO-3) | 신규 |
| Low | `factor/library/_quarterly_ops.py::quarterly_rolling_mean` | 참조 0. | D-2 |

## 6. 테스트 커버리지

- `QuarterlyRolling`·`quarterly_rolling_std`·`quarterly_rolling_mean`: `tests/` 에 이 이름을 참조하는 테스트가
  없다(`grep -rn "QuarterlyRolling\|quarterly_rolling" tests` 결과 없음). `EARNINGS_VOL` 도 테스트되지 않는다.
- `avg_balance`: 직접 테스트가 없다. `tests/factor/test_vendor_contract.py` 가 벤더 평균 컬럼이 null 이라는
  전제를 검사하지만, 헬퍼의 산술(직전분기 결측 시 NaN, 분기 평균)은 검증하지 않는다.
- **공백:**
  1. 분기 그리드 롤링의 min_periods 경계(9분기 → NaN, 10분기 → 값)와 일별 child 의 `GridError`.
  2. `avg_balance` 의 첫 분기 NaN.
  3. 행이 빠진 분기 인덱스에서 `lag` 가 달력 기준으로 맞는지(QO-3) — 지금은 깨져도 잡을 테스트가 없다.
