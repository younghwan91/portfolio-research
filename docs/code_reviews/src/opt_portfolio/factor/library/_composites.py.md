# `src/opt_portfolio/factor/library/_composites.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 교차 참조 ID 는 `AUDIT_MASTER.md`(2026-12-06) 의 것이다.

## 1. 역할과 위치

- **서브시스템:** 팩터 엔진 라이브러리의 비공개 헬퍼. 복합 스코어(Piotroski F-score, Altman Z-score)의
  **표현식 빌더**와, 이진 조건을 DSL 트리로 표현하는 `Predicate` 노드를 정의한다.
- **이 모듈을 import 하는 곳 (grep):**
  - `factor/library/quality.py` — `altman_z_expr`, `piotroski_f_expr` 로 `F_SCORE`·`ALTMAN_Z` 팩터를 등록.
  - `factor/universe/filters.py::build_universe` — `ALTMAN_DISTRESS`, `altman_z_expr` 로 **유니버스의
    부실 기업 제외 필터**(`UniverseConfig.exclude_distressed`)를 만든다. 즉 이 파일은 팩터 정의이면서
    동시에 유니버스 정의다. 운용 후보 E안(`configs/strategy_lean_timed.json`)을 포함해 전략 설정 30개(`configs/strategy*.json` 전부)가
    `"exclude_distressed": true` 다(`grep -rl` 로 30개, `false` 는 0개). `UniverseConfig.exclude_distressed` 기본값도 `True` 다.
- **이 모듈이 import 하는 것:** `pandas`, `factor.dsl.context.PanelContext`, `factor.dsl.expr.{Expr, F, Panel}`,
  `factor.library._quarterly_ops.avg_balance`.
- **import 시 부수효과:** 이 모듈 자체는 `factor(...)` 를 부르지 않아 등록이 없다. 그러나
  `universe/filters.py` 가 `opt_portfolio.factor.library._composites` 를 import 하면 상위 패키지
  `library/__init__.py` 가 먼저 실행되어 **라이브러리 전 모듈이 import 되고 158개 팩터가 등록된다.**
  유니버스 모듈을 쓰는 것만으로 레지스트리가 채워진다는 숨은 결합이다.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `Predicate` | `@dataclass(frozen=True)` `Expr` 노드 | `Predicate(child: Expr, test: Callable[[DataFrame], DataFrame], label: str)` | child 를 평가해 `test(data)` 가 참이면 1.0, 거짓이면 0.0, **child 가 NaN 인 셀은 NaN**. 그리드·avail 은 child 의 것을 보존. |
| `is_positive` | 함수 | `(expr: Expr) -> Expr` | `Predicate(expr, df > 0, "positive")`. |
| `increased_yoy` | 함수 | `(expr: Expr) -> Expr` | `Predicate(expr - expr.lag(4), df > 0, "increased")`. 분기 그리드에서 4행 = 전년 동기. |
| `decreased_yoy` | 함수 | `(expr: Expr) -> Expr` | `Predicate(expr - expr.lag(4), df < 0, "decreased")`. |
| `piotroski_f_expr` | 함수 | `() -> Expr` | 9개 이진 항목의 합(0~9). 전 항목이 SF1 분기 필드라 결과는 **분기 그리드** 패널, avail = SF1 `datekey`. 한 항목이라도 NaN 이면 합 전체가 NaN. |
| `altman_z_expr` | 함수 | `() -> Expr` | `1.2·X1 + 1.4·X2 + 3.3·X3 + 0.6·X4 + 1.0·X5`. X4 가 일별 `mcap` 을 쓰므로 결과는 **일별 그리드** 패널(분기 항목은 SF1 `datekey` 로 승격). 단위 없음(비율의 가중합). |
| `ALTMAN_DISTRESS` | 상수 `float` | `1.81` | `build_universe` 가 `z < 1.81` 을 제외한다. |
| `ALTMAN_SAFE` | 상수 `float` | `2.99` | 참조 0(AUDIT D-2). |

## 3. 데이터 흐름

### 3.1 입력 필드 (모두 `factor/data/schema.py` 기준)

| 표준 필드 | Sharadar 원천 | kind | 그리드 | 단위 | 사용처 |
|---|---|---|---|---|---|
| `netinc` | SF1 `netinc` | flow | 분기 | 달러(한 분기) | F: ROA, 발생액 |
| `assets` | SF1 `assets` | stock | 분기 | 달러 | F: ROA·레버리지·회전율 분모, Z: X1·X2·X3·X5 분모 |
| `ncfo` | SF1 `ncfo` | flow | 분기 | 달러(한 분기) | F: CFO>0, 발생액 |
| `debtnc` | SF1 `debtnc` | stock | 분기 | 달러 | F: 레버리지 |
| `assetsc`·`liabilitiesc` | SF1 | stock | 분기 | 달러 | F: 유동비율 |
| `gp`·`revenue` | SF1 | flow | 분기 | 달러(한 분기) | F: 매출총이익률·회전율, Z: X5 |
| `sharesbas` | SF1 `sharesbas` | stock | 분기 | 주식수(코드상 분할 조정 없음, §4.5) | F: 신주발행 |
| `workingcapital` | SF1 `workingcapital` | stock | 분기 | 달러 | Z: X1 |
| `retearn` | SF1 `retearn` | stock | 분기 | 달러 | Z: X2 |
| `ebit` | SF1 `ebit` | flow | 분기 | 달러(한 분기) | Z: X3 |
| `mcap` | DAILY `marketcap` | price | 일별 | 달러(어댑터가 백만→달러 환산, CLAUDE.md §4) | Z: X4 |
| `liabilities` | SF1 `liabilities` | stock | 분기 | 달러 | Z: X4 분모 |

`ARQ`(as-reported 분기) 차원이다(`PITStore.build_context` 의 `extra="dimension = 'ARQ'"`).

### 3.2 Piotroski F-score 흐름

```text
SF1 분기 필드 (calendardate × ticker, avail = SF1 datekey)
  ├─ roa            = netinc / avg_balance(assets)                 (분기 비율)
  ├─ leverage       = debtnc / avg_balance(assets)
  ├─ current        = assetsc / liabilitiesc
  ├─ gross_margin   = gp / revenue
  └─ asset_turnover = revenue / avg_balance(assets)
        │
        ▼ Predicate 9개 (각 0.0 / 1.0 / NaN, 분기 그리드)
        ▼ BinOp(+) 8번 (outer align, avail = element-wise max — 전부 SF1 이라 같은 값)
  F (분기 그리드, 0~9 또는 NaN)
        ▼ (팩터 경로) FactorSpec.scoring_expr: winsor=0.0 → 윈저 없음, 중립화 없음, direction +1
        ▼ PanelContext.eval_daily → to_daily(F, avail)  : datekey ≤ d 인 최신 분기값
  일별 (거래일 × ticker)
```

- `_safe_div` 가 0 분모를 NaN 으로 바꾸므로, 분모(평균자산·유동부채·매출)가 0 인 종목은 해당 비율이 NaN,
  그 Predicate 가 NaN, 그리고 **F 전체가 NaN** 이다.
- 전년 비교 항목(`increased_yoy`·`decreased_yoy`·신주발행)은 4행 전 값이 필요하고, `avg_balance` 가 1행을
  더 요구한다. 그래서 종목당 **최소 6개 분기**(당분기 + 4분기 전 + 그 직전분기)가 있어야 F 가 나온다.

### 3.3 Altman Z 흐름

```text
x1 = workingcapital / assets     (분기)
x2 = retearn / assets            (분기)
x3 = ebit / assets               (분기 — 한 분기 EBIT)
x4 = mcap / liabilities          (일별: liabilities 가 SF1 datekey 로 승격된 뒤 나눗셈)
x5 = revenue / assets            (분기 — 한 분기 매출)

1.2*x1 + 1.4*x2 + 3.3*x3        → 분기 그리드 (avail 은 SF1 datekey)
  + 0.6*x4                      → 그리드 불일치 → 앞의 분기 합을 to_daily 로 승격 → 일별
  + 1.0*x5                      → x5 를 to_daily 로 승격 → 일별
Z (거래일 × ticker)
```

- **PIT:** 분기 항목은 모두 `PanelContext.to_daily` 를 거쳐 `datekey <= d` 인 값만 일별에 나타난다.
  `liabilities` 와 `mcap` 은 같은 날짜에서 결합되므로 시가는 당일, 부채는 당일 기준 최신 공시분이다.
  look-ahead 는 없다.
- **승격 횟수:** `to_daily` 는 세 번 불린다(`liabilities`, 분기 합 `1.2x1+1.4x2+3.3x3`, `x5`). 각 결과는
  D×N float64 프레임이다. 중간 BinOp 프레임은 매번 새 객체라 승격 캐시(`_promote_cache`)가 재사용되지 않는다.
- **유니버스 경로:** `build_universe` 는 `ctx.eval_daily(altman_z_expr()).reindex_like(close)` 로 일별 Z 를 얻고
  `mask &= ~(z < ALTMAN_DISTRESS)` 를 적용한다. `z` 가 NaN 이면 `z < 1.81` 이 False 라 **통과**한다
  ("확인된 부실만 제외"). 구성 필드가 컨텍스트에 없으면 `MissingDataError` 를 잡아 경고 후 필터를 건너뛴다.
- **팩터 경로:** `quality.py::ALTMAN_Z` 가 같은 식을 `winsor=0.01`(기본) 로 등록한다. 일별 그리드에서 윈저가
  걸린다.

## 4. 심층 리뷰

### 4.1 `Predicate`

- **계산:** `panel = child.eval(ctx)` → `flags = test(panel.data).astype("float64")` →
  `flags.where(panel.data.notna())`. 비교 연산은 NaN 에 대해 False 를 주므로, `where` 로 NaN 을 되살린다.
  이 처리 덕분에 "데이터 없음"이 "조건 미충족(0점)"으로 바뀌지 않는다.
- **avail:** `with_data` 로 child 의 avail 을 보존한다. child 가 `expr - expr.lag(4)` 인 경우 avail 은
  현재 행 공시일이다(Shift 는 avail 을 보존하고 BinOp 는 같은 프레임끼리 max).
- **`test` 의 타입:** `Callable[[DataFrame], DataFrame]`. 람다가 데이터클래스 필드라 `frozen=True` 여도
  해시·비교는 람다 객체 동일성 기준이다. 표현식 캐싱을 하지 않으므로 문제는 없다.
- **`describe()`:** `<label>(<child>)`, 예: `positive((netinc / ((assets + lag(assets, 1)) / 2.0)))`.
- **복잡도:** O(T·N) 비교 1회 + `where` 1회.

### 4.2 `is_positive`, `increased_yoy`, `decreased_yoy`

- `is_positive(x)`: `x > 0`. 0 은 미충족(0점).
- `increased_yoy(x)`: `x_t - x_{t-4} > 0`. 변화 없음(0)은 0점. 분기 그리드에서 4행 전이 전년 동기다.
  분기 그리드가 아닌 child(일별)에 걸면 `lag(4)` 가 4거래일 전이 되지만, 그리드 검사는 없다. 현재 호출은
  전부 분기 필드 조합이다.
- `decreased_yoy(x)`: `x_t - x_{t-4} < 0`.
- **원 논문과의 차이:** Piotroski(2000) 는 **연간** 재무(전년 대비)를 쓴다. 이 구현은 분기 값을 전년 동기
  분기와 비교한다. 계절성은 4분기 차분으로 상쇄되지만, 수준 항목(ROA>0, CFO>0)은 **한 분기** 기준이다
  (§4.3, §5 CM-3).

### 4.3 `piotroski_f_expr`

| # | 범주 | 코드 | Piotroski(2000) 원정의 | 차이 |
|---|---|---|---|---|
| 1 | 수익성 | `is_positive(netinc / avg_balance(assets))` | ROA(연간 순이익/기초 총자산) > 0 | 분기 순이익, 분모는 분기 2점 평균 |
| 2 | 수익성 | `is_positive(ncfo)` | CFO > 0 (연간) | 분기 CFO |
| 3 | 수익성 | `increased_yoy(roa)` | ΔROA > 0 | 분기 ROA 의 전년 동기 대비 |
| 4 | 수익성 | `is_positive(ncfo - netinc)` | CFO/자산 > ROA (발생액) | 자산>0 이면 부호 동치 |
| 5 | 레버리지 | `decreased_yoy(debtnc / avg_balance(assets))` | 장기부채/평균자산 감소 | 같음(분기) |
| 6 | 유동성 | `increased_yoy(assetsc / liabilitiesc)` | 유동비율 증가 | 같음 |
| 7 | 자금조달 | `Predicate(sharesbas - sharesbas.lag(4), df <= 0)` | 전년에 보통주 발행 없음 | 코드상 분할 조정 없는 주식수(§4.5) |
| 8 | 운영효율 | `increased_yoy(gp / revenue)` | 매출총이익률 증가 | 같음(분기) |
| 9 | 운영효율 | `increased_yoy(revenue / avg_balance(assets))` | 자산회전율 증가 | 분기 매출/분기 평균자산 |

- **합산:** `BinOp(operator.add)` 8번. `Predicate` 결과가 NaN 이면 합이 NaN 이다. docstring 이 이를
  "의도된 동작"으로 명시한다 — 일부만 계산된 F 는 비교 불가능하다는 논리다.
- **엣지 케이스:**
  - `debtnc` 가 NaN(벤더가 장기차입금을 안 준 종목)이면 5번이 NaN → F 전체 NaN. 장기부채가 0 으로 보고된
    종목은 0−0 = 0 이라 `< 0` 이 거짓 → 0점(원 논문과 같은 결과).
  - `liabilitiesc = 0` 이면 `_safe_div` 로 유동비율 NaN → F NaN.
  - `revenue = 0`(바이오 등)이면 8번이 NaN → F NaN. 매출 없는 종목은 F 가 항상 없다.
  - 7번 `df <= 0`: 주식수 감소(자사주 소각)와 불변 모두 1점.
- **그리드:** 전 항목이 SF1 분기 필드 → 분기 그리드. 승격은 `eval_daily` 에서 한 번.
- **복잡도:** `avg_balance(F.assets)` 가 세 번 따로 평가된다(공통 부분식 제거 없음). 분기 그리드라 비용은
  작다.

### 4.4 `altman_z_expr`

- **식:** `Z = 1.2·WC/TA + 1.4·RE/TA + 3.3·EBIT/TA + 0.6·MVE/TL + 1.0·Sales/TA`. Altman(1968) 제조업 원식의
  계수와 같다.
- **기간 불일치(§5 CM-1):** Altman 원식의 EBIT·매출은 **연간**(회계연도) 값이고 판정 구간 1.81/2.99 도
  연간 값으로 보정된 것이다. 이 코드는 `F.ebit`·`F.revenue` 를 `.ttm()` 없이 쓰므로 X3·X5 가
  **한 분기** 값이다. 계절성이 없다면 X3·X5 는 연간 값의 약 1/4 이 되어 Z 가
  `0.75·(3.3·X3_연 + X5_연)` 만큼 작아진다. 산술 예시: 연간 매출/자산 1.0, 연간 EBIT/자산 0.08 인
  제조업체라면 Z 가 `0.75·(0.264 + 1.0) ≈ 0.95` 낮게 나온다. 연간 기준 Z 가 2.7(회색지대 상단)인
  건전한 기업이 분기 기준 1.75 가 되어 `ALTMAN_DISTRESS`(1.81) 아래로 떨어진다.
  - 영향 경로: `build_universe` 의 부실 제외 필터. E안을 포함한 전략 설정 30개 전부와 `UniverseConfig` 기본값이 켜 둔다. 자산회전율이
    높은 기업(유통·서비스)일수록 X5 손실이 커서 **부당하게 제외되는 쪽이 자산회전율 높은 업종에 몰린다.**
  - 실데이터로 제외 비율이 얼마나 달라지는지는 재지 않았다(코드 실행 금지). 확인 방법: 같은 컨텍스트에서
    `ebit.ttm()`·`revenue.ttm()` 버전과 현 버전의 `z < 1.81` 비율을 비교한다.
  - `docs/factor-system/01-factor-spec.md` §3.6 의 식은 기간을 명시하지 않는다.
- **X4:** 시가총액(일별, 달러)/총부채(분기, 달러). Altman 원식의 "자기자본 시장가치/총부채 장부가치"와 같다.
- **업종:** 원식은 제조업용이다. docstring·스펙은 "금융주 제외 유니버스를 전제"라고 적지만, 비제조업
  (서비스·소프트웨어·유통)에는 Z''(Altman 1995) 가 맞다는 점은 스펙(§3.6 각주)만 언급하고 코드는 모든 업종에
  원식을 쓴다(§5 CM-4).
- **NaN 처리:** 다섯 항목 중 하나라도 NaN 이면 Z 가 NaN → 유니버스 필터를 통과한다.
  `workingcapital` 을 보고하지 않는 종목(유동/비유동 구분이 없는 재무제표)은 필터를 항상 통과한다.
- **분모 0/음수:** `assets`·`liabilities` 가 0 이면 `_safe_div` 로 NaN → 통과. 음수 총자산은 회계상 없다.
  `retearn` 이 큰 음수(누적 결손)면 X2 가 크게 음수 → 제외 쪽. 이는 원식의 의도와 같다.
- **복잡도:** 일별 승격 3회가 각각 D×N float64 를 만든다(풀 히스토리 9,000일 × 6,895종목 ≈ 0.5 GB/장).
  유니버스 구성 시 한 번, 팩터로 쓰면 또 한 번 평가된다.

### 4.5 `sharesbas` 의 분할 조정 (F-score 7번 항목)

- 코드베이스 어디에서도 `sharefactor` 를 적재하거나 주식수를 분할 조정하지 않는다
  (`grep -rn sharefactor src/` 결과 없음). ARQ 의 `sharesbas` 가 공시 당시 주식수 그대로라면, 4분기 사이의
  주식분할(예: 2:1)이 주식수 증가로 읽혀 7번 항목이 0점이 된다. 벤더 정의 확인은 CLAUDE.md §4 에 따라
  실계정 실측이 필요하다. 상세와 다른 영향 팩터는 `experimental.py` 리뷰의 EX-1 에 정리했다.

### 4.6 `ALTMAN_DISTRESS`, `ALTMAN_SAFE`

- 연간 값 기준의 Altman 판정 경계. `ALTMAN_SAFE` 는 참조 0(AUDIT D-2).
- `ALTMAN_DISTRESS` 를 분기 기준 Z 에 적용하는 것이 CM-1 의 핵심이다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT ID |
|---|---|---|---|
| High | `factor/library/_composites.py::altman_z_expr` | X3(EBIT/TA)·X5(매출/TA)가 `.ttm()` 없이 **한 분기** 플로우를 쓴다. 연간 값으로 보정된 판정 경계 `ALTMAN_DISTRESS=1.81` 과 기간이 맞지 않아 Z 가 체계적으로 낮게 나온다(예: 매출/자산 1.0, EBIT/자산 0.08 이면 ≈0.95 낮음). `universe/filters.py::build_universe` 의 부실 제외가 이 값을 쓰고 E안(`strategy_lean_timed.json`) 등 전략 설정 30개 전부와 `UniverseConfig` 기본값이 켜 두었으므로, **운용 후보의 유니버스가 의도보다 좁고 자산회전율이 높은 업종을 더 많이 뺀다.** 수정: `F.ebit.ttm()`·`F.revenue.ttm()` 로 바꾸고 제외 비율을 전후 비교한다. 게시 성과 수치가 바뀔 수 있다. (CM-1) | 신규 — 수정됨(PR fix/pit-tail-altman-ttm, `tests/factor/test_altman_ttm.py`). 제외 비율 전후 비교는 실데이터로 아직 안 쟀다 |
| Medium | `factor/library/_composites.py::piotroski_f_expr` | 7번 항목(신주발행 없음)이 코드상 분할 조정을 거치지 않는 `sharesbas` 의 4분기 차분을 쓴다. 벤더 값이 공시 당시 주식수라면 분할이 발행으로 읽힌다. 벤더 실측 필요. (CM-2, 원인은 `experimental.py` EX-1 과 같다) | 신규(EX-1 과 동일 원인, 중복 집계 안 함) |
| Low | `factor/library/_composites.py::piotroski_f_expr` | 1·2번(ROA>0, CFO>0)과 9번(회전율)이 연간이 아닌 **한 분기** 값이다. 한 분기 적자·현금유출만으로 점수가 깎여 원 논문 F 보다 잡음이 크다. 스펙(`01-factor-spec.md` §3.6)은 기간을 정하지 않는다. (CM-3) | 신규 |
| Low | `factor/library/_composites.py::altman_z_expr` | 제조업 원식을 비제조업(서비스·소프트웨어)에도 그대로 쓴다. 스펙 각주는 비제조업에 Z'' 가 필요하다고 적지만 유니버스는 금융주만 뺀다. (CM-4) | 신규 |
| Low | `factor/library/_composites.py::ALTMAN_SAFE` | 참조 0. | D-2 |

## 6. 테스트 커버리지

- `grep -rn "altman\|ALTMAN\|piotroski\|Predicate\|F_SCORE\|is_positive\|increased_yoy" tests` →
  `tests/test_risk.py` 의 무관한 `test_var_is_positive` 외에는 **없다.**
- `tests/factor/test_production.py` 의 합성 컨텍스트 통합 테스트는 `UniverseConfig(exclude_distressed=False)` 로
  부실 필터를 **끈 채** 돈다. 운용 설정이 켜 두는 필터가 테스트에서는 한 번도 실행되지 않는다.
- **공백(우선순위 순):**
  1. Altman Z 의 수치 테스트 — 알려진 연간 재무로 만든 합성 분기 데이터에서 Z 가 연간 원식과 같은지.
     지금 이 테스트가 있었다면 CM-1 이 잡혔다.
  2. `build_universe` 에서 `exclude_distressed=True` 경로(제외·NaN 통과·`MissingDataError` 경고 생략).
  3. `Predicate` 의 NaN 보존(비교 결과 False 가 0점으로 바뀌지 않음)과 F 의 "한 항목 NaN → 전체 NaN".
  4. F-score 의 경계값: 9개 항목을 하나씩 켜는 합성 데이터.
