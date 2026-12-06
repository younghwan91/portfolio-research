# `src/opt_portfolio/factor/dsl/registry.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진(`factor/`)의 DSL 층. 팩터 하나를 "표현식 + 메타(카테고리·방향·역수·중립화·윈저·필요 데이터셋)"로
  묶은 `FactorSpec` 과, 이름으로 그것을 찾는 전역 레지스트리 `REGISTRY` 를 정의한다. 라이브러리 모듈(`factor/library/*.py`)이
  import 되는 순간 `factor(...)`·`derive_growth`·`derive_acceleration` 호출로 팩터가 등록된다.
- **누가 import 하는가** (`grep -rn "dsl.registry\|REGISTRY\|FactorSpec" src scripts tests`):
  - 등록 측: `factor/library/oap.py`·`experimental.py`·`price.py`·`flow_proxy.py`·`value_price.py`·`quality.py`·`value_ev.py`·
    `acceleration.py`(`factor`, `derive_acceleration`), `growth.py`(`derive_growth`). `factor/library/__init__.py` 가 9개 모듈을
    import 해 등록을 일으키고 `REGISTRY` 를 재수출한다.
  - 조회 측: `factor/pipeline.py`(`StrategyConfig.resolved_factors` 가 `REGISTRY.get`, `FactorPipeline.factor_panel` 이
    `spec.scoring_expr()`), `factor/cli.py::cmd_factors`(`REGISTRY.all`·`by_category`), `factor/portfolio/score.py`(타입만,
    `composite_by_category` 는 미참조 D-2), `scripts/factor_lab.py`·`scripts/regime_ic.py`(`REGISTRY.get`·`scoring_expr`).
  - 테스트: `tests/factor/test_dsl.py::TestRegistry`·`TestPanelCacheMemory`.
- **무엇을 import 하는가**: `logging`, `collections.abc.Iterable`, `dataclasses`, `typing.Literal`,
  `opt_portfolio.factor.dsl.context.PanelContext`, `opt_portfolio.factor.dsl.expr.Expr`·`Panel`.
- **import 시 부작용**: 모듈 전역 `REGISTRY = FactorRegistry()` 를 만든다(빈 상태). 팩터 등록은 이 모듈이 아니라 라이브러리
  모듈 import 의 부작용이다. 그래서 `REGISTRY` 를 쓰는 코드는 반드시 `import opt_portfolio.factor.library` 를 먼저 해야 한다
  (`cli.py::cmd_factors`·`_pipeline` 이 그렇게 한다).

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `Category` | 타입 별칭 | `Literal["value_price", "value_ev", "quality", "price", "growth", "acceleration", "flow_proxy"]` | 카테고리 7종 |
| `FactorSpec` | `@dataclass(frozen=True)` | `name, category, expr, label="", direction=1, invert=False, neutralize=(), winsor=0.01, requires=frozenset({"SF1"}), derived_from=None, notes=""` | 팩터 정의. `expr` 은 원시 값(표시용), `scoring_expr()` 은 랭킹 투입값. `requires` 는 `schema.SourceTable` 어휘의 데이터셋 집합 |
| `FactorSpec.scoring_expr` | 메서드 | `() -> Expr` | 고정 순서 `invert(1/x) → winsor(p) → neutralize(keys) → direction<0 이면 부호 반전`. 호출마다 새 표현식 트리. 결과는 "클수록 좋음" |
| `FactorSpec.evaluate` | 메서드 | `(ctx: PanelContext, *, scoring: bool = False) -> Panel` | `expr` 또는 `scoring_expr()` 을 평가. 운용 코드 참조 0 |
| `FactorSpec.formula` | 메서드 | `() -> str` | `expr.describe()`. 운용 코드 참조 0 |
| `FactorRegistry` | 클래스 | `()` | 이름 → 스펙. 중복 등록은 `DuplicateFactorError` |
| `FactorRegistry.register` | 메서드 | `(spec) -> FactorSpec` | 등록 후 같은 스펙 반환 |
| `FactorRegistry.get` | 메서드 | `(name) -> FactorSpec` | 없으면 `UnknownFactorError`(`KeyError` 하위) |
| `FactorRegistry.all` | 메서드 | `() -> list[FactorSpec]` | 등록 순서 |
| `FactorRegistry.by_category` | 메서드 | `(category) -> list[FactorSpec]` | 카테고리 필터 |
| `FactorRegistry.available` | 메서드 | `(subscribed: Iterable[str]) -> list[FactorSpec]` | `requires ⊆ subscribed` 인 스펙. 빠진 것이 있으면 WARNING(개수 + 앞 10개 이름) |
| `FactorRegistry.__len__` / `__contains__` | 메서드 | | 개수 / 이름 소속 |
| `REGISTRY` | 모듈 전역 | `FactorRegistry` | 프로세스 단일 레지스트리 |
| `factor` | 함수 | `(name, expr, *, category, label="", direction=1, invert=False, neutralize=(), winsor=0.01, requires=("SF1",), derived_from=None, notes="") -> FactorSpec` | `REGISTRY` 에 등록. `label` 이 비면 `name`. `neutralize`→튜플, `requires`→frozenset 변환 |
| `derive_growth` | 함수 | `(base_expr, stem, label_ko, *, category="growth", requires=("SF1",), neutralize=()) -> dict[str, FactorSpec]` | `{stem}_GROWTH_QOQ` = `base.qoq()`, `{stem}_GROWTH_YOY` = `base.yoy()` 를 등록 |
| `derive_acceleration` | 함수 | `(base_expr, stem, label_ko, *, requires=("SF1",)) -> dict[str, FactorSpec]` | `{stem}_ACCEL_QOQ` = `base.qoq().accel(1)`, `{stem}_ACCEL_YOY` = `base.yoy().accel(4)`, `winsor=0.02` |
| `DuplicateFactorError` | 예외 | `ValueError` 하위 | |
| `UnknownFactorError` | 예외 | `KeyError` 하위 | |

## 3. 데이터 흐름

```text
import opt_portfolio.factor.library
  └─ 각 모듈: factor(name, expr, ...) / derive_growth(...) / derive_acceleration(...)
        └─ REGISTRY.register(FactorSpec)          (120개 이상, test_dsl 이 하한을 고정)

설정(JSON) "factors": [이름...], "subscribed": [...]
  └─ pipeline.StrategyConfig.resolved_factors()
        for name in factors: spec = REGISTRY.get(name)          ← 오타는 UnknownFactorError (시끄럽다)
                             spec.requires ⊆ subscribed ? 포함 : **조용히 제외**   ← available() 를 쓰지 않는다
        전부 제외되면 ValueError
  └─ FactorPipeline.factor_panel(spec, signal_dates)
        expr = spec.scoring_expr()
             = [1.0 / expr]            invert=True  (배수 → 수익률 형태, 0 분모 → NaN)
             → .winsor(p)              p=0.01 기본, 가속 0.02 — 날짜별 횡단면 분위 절단
             → .neutralize(keys)       예: ("sector",) — 날짜별 OLS 잔차 (B-2 의 일별 그리드 비용)
             → -expr                   direction<0
        daily = ctx.eval_daily(expr)    (거래일 × 종목, float64)
        panel = daily.reindex(signal_dates, method="ffill")   (신호일 × 종목) → composite_score → 엔진
```

- **모양·단위**: 스펙은 데이터를 담지 않는다. `scoring_expr` 의 꼬리 연산(역수·윈저·중립화·부호)은 모두 **날짜 행 단위**라서
  일별 그리드 팩터는 신호일로 먼저 줄인 뒤 적용해도 값이 같다 — AUDIT B-2 수정안의 근거가 이 메서드의 구조다. 분기 그리드
  팩터는 꼬리를 분기 그리드에서 적용한 뒤 승격하므로 순서를 바꾸면 안 된다(윈저 횡단면이 달라진다).
- **방향**: 합성 스코어는 순위 정규화(`rank_normalize`)이므로 `direction=-1` 의 부호 반전은 순위를 뒤집는 것과 같다.
  `invert` 는 순위를 단순히 뒤집는 것이 아니다 — 음수 배수(적자 PER)가 1/x 에서 음수 수익률이 되어 **최하위로** 간다(모듈 독스트링의
  의도). 그래서 `invert` 와 `direction=-1` 은 대체 관계가 아니다.
- **행이 사라지는 곳**: 스펙 층에는 없다. 팩터 단위로 사라지는 곳은 `resolved_factors` 의 구독 필터다(§4.4).

## 4. 심층 리뷰

### 4.1 `FactorSpec`

- **동작**: 동결 데이터클래스. `expr` 이 `Expr`(자체는 `eq=False` 데이터클래스 → 동일성 해시)라 `FactorSpec` 도 해시 가능하다.
  `requires` 기본값은 `default_factory=lambda: frozenset({"SF1"})` 로 인스턴스마다 새 객체다(공유 가변 기본값 문제 없음).
- **검증이 없다**: `direction` 은 부호만 보므로 `0` 이나 `2` 도 받아 양(+) 방향으로 처리한다. `winsor` 는 `0`·`None` 이면 생략,
  `0.5` 를 넘으면 윈저 구현(`dsl/expr.py` 의 `quantile(p)`·`quantile(1−p)` 클립)의 하한이 상한보다 커져 의미 없는 결과가
  된다(경계 검증은 스펙에서 하는 편이 맞다). `category` 는 `Literal` 이라 mypy 만 잡는다. `name` 형식(대문자·밑줄)은 관례일 뿐이다. §5 신규 Low.
- **`label`**: `factor()` 를 거치면 `label or name`, 직접 생성하면 `""` 이다. CLI 카탈로그(`cmd_factors`)는 `label` 을 그대로 쓴다.

### 4.2 `FactorSpec.scoring_expr`

- **단계별 동작**: 위 §3. 각 단계가 새 `Expr` 노드를 감싼다(`1.0 / expr` 는 `Expr.__rtruediv__` → `Const` 와의 이항 노드).
- **독스트링과의 어긋남**: "중립화·윈저라이즈를 **선언된 순서대로** 적용한다"고 하지만 순서는 코드에 고정돼 있다(역수 → 윈저 →
  중립화 → 부호). 스펙에는 순서를 선언하는 필드가 없다. 표기 문제지만, B-2 수정처럼 꼬리를 재배열하려는 사람에게는 이 순서가
  계약이므로 명시해야 한다. §5 신규 Low.
- **엣지 케이스**
  - `invert` + 0 분모: DSL 나눗셈이 0 분모를 NaN 으로 만든다(`tests/factor/test_dsl.py::TestTransforms::test_division_by_zero_yields_nan_not_inf`).
    0 근처 양수 배수는 매우 큰 수익률이 되지만 바로 다음 윈저가 1% 꼬리를 자른다.
  - 윈저 후 중립화: 중립화 잔차에는 다시 윈저를 걸지 않는다. 섹터 평균 제거는 꼬리를 다시 만들 수 있으나 이후 순위 정규화가
    흡수한다.
  - 매 호출마다 새 트리라 표현식 객체의 동일성이 매번 다르다. 승격 캐시는 프레임 id 기준이라(`PanelContext.to_daily`) 영향이 없고,
    파이프라인은 스펙 이름으로 패널을 캐시한다.
- **복잡도**: O(꼬리 단계 수) 노드 생성. 평가 비용은 `dsl/expr.py`·`dsl/context.py` 몫(B-2).

### 4.3 `FactorSpec.evaluate` / `FactorSpec.formula`

- `evaluate` 는 `scoring` 플래그에 따라 원시/스코어 표현식을 평가한다. `formula` 는 원시 표현식의 문자열. 둘 다 `src/`·`scripts/`·
  `tests/` 에서 호출이 없다(검색 결과: `score.py` 독스트링 언급 1건뿐). AUDIT D-2 표에는 없다. §5 신규 Low.

### 4.4 `FactorRegistry` (`register` · `get` · `all` · `by_category` · `available` · `__len__` · `__contains__`)

- **`register`**: 같은 이름이 있으면 `DuplicateFactorError`. 이 검사 덕분에 라이브러리 모듈을 두 번 실행하면(예: `importlib.reload`,
  테스트에서 모듈 재실행) 즉시 실패한다. 반대로 같은 패키지가 **두 모듈 이름**으로 로드되면(AUDIT 3-8 의 `src.opt_portfolio.*`
  경로) 레지스트리 모듈 자체가 두 벌이 되어 서로 다른 `REGISTRY` 두 개가 생긴다. 현재 `run.py` 는 팩터 엔진을 import 하지 않아
  실제로 일어나지는 않는다.
- **`get`**: `UnknownFactorError ... from None`. 설정의 팩터 이름 오타는 여기서 시끄럽게 죽는다(규칙 §1 에 맞다).
- **`available`**: `requires <= have`(부분집합)로 나눈다. 제외된 것이 있으면 WARNING 에 총 개수와 정렬된 앞 10개 이름을 남긴다.
  **운용 경로는 이 메서드를 쓰지 않는다** — `StrategyConfig.resolved_factors` 는 같은 부분집합 검사를 직접 하고 제외를 **로그 없이**
  한다(독스트링은 "경고 후 제외"라고 적는다). 모듈 독스트링도 "에러로 죽는 대신 경고 후 skip"을 약속한다. 결과적으로 설정에 적은
  팩터 5개 중 하나가 구독 밖이면(예: `requires=("SF1", "SEP", "FMP")` 팩터, D-1 의 FMP 의존 팩터 3개) 백테스트는 4개로 돌고 아무
  기록이 없다. 합성 가중치(`factor_weights`)를 명시했고 그 안에 빠진 팩터가 있으면, `portfolio/score.py::composite_score` 가
  그 가중을 분자에서는 빼지만 `total_w`(가중 절댓값 합)에는 남겨 `min_coverage × total_w` 문턱이 남은 팩터 기준으로 더 높아진다
  (예: 균등 5개 중 1개 탈락 → 남은 4개 가중의 62.5% 가 관측돼야 랭킹된다). 가중 구조와 커버리지 규칙이 함께 조용히 바뀐다. 규칙 §1(요청보다 적게 받으면 최소한 경고)에 어긋난다. `resolved_factors` 가 `REGISTRY.available` 을 쓰거나 같은
  경고를 내야 한다. §5 신규 Medium.
- **`all`·`by_category`**: 등록 순서 리스트. O(F).
- **동시성**: 등록은 import 시점에만 일어나고 이후 읽기 전용이다. 스레드 사용이 없다.

### 4.5 `REGISTRY`

- 프로세스 전역 가변 싱글턴이다. 테스트가 임시 팩터를 등록하면 해제 수단이 없어 다른 테스트에 남는다(현재 테스트는 등록하지 않는다).

### 4.6 `factor`

- **동작**: 인자를 정규화(`label or name`, `tuple(neutralize)`, `frozenset(requires)`)해 `FactorSpec` 을 만들고 등록한다.
- **기본 `requires=("SF1",)`**: 가격만 쓰는 팩터가 `requires` 를 깜빡하면 SEP 의존이 선언되지 않는다. 라이브러리는 `_SEP`·`_SF1_SEP`
  같은 상수를 쓰는 관례로 이를 피한다(`grep "requires=" factor/library` — `("SF1", "SEP")` 17건 등). 다만 `mcap`(실제 원천 DAILY)을
  쓰는 팩터의 의존은 `schema.SourceTable` 에 `DAILY` 가 없어 표현할 수 없다(`schema.py` 리뷰).
- `derived_from` 은 수동 지정만 된다 — 아래 4.7.

### 4.7 `derive_growth` / `derive_acceleration`

- **동작**: QoQ·YoY 두 스펙을 등록해 `{"qoq": ..., "yoy": ...}` 로 돌려준다. 가속은 `accel(periods=1)`(QoQ 성장률의 1분기 차분),
  `accel(periods=4)`(YoY 성장률의 4분기 차분)이고 `winsor=0.02` 와 노이즈 경고 `notes` 를 붙인다.
- **`derived_from` 을 채우지 않는다**: 두 헬퍼 모두 `factor(...)` 에 `derived_from` 을 넘기지 않는다. `cli.py::cmd_factors` 의
  `auto` 열은 `"✓" if s.derived_from` 이므로, 독스트링이 "성장 팩터 26개가 전부 이 함수 호출 13번으로 만들어진다"고 소개하는 자동
  파생 팩터들이 카탈로그에서 **자동 파생 표시 없이** 나온다. 반대로 수동 지정한 5건(`quality.py`·`value_price.py`)만 ✓ 가 붙는다.
  문서·구현 불일치다(`CLAUDE.md` "구현이 문서와 어긋나면 고친다"). `derived_from=stem` 을 넘기면 된다. §5 신규 Low.
- **비대칭**: `derive_growth` 는 `neutralize`·`category` 를 받지만 `derive_acceleration` 은 받지 않는다. 의도된 단순화로 보이며
  결함은 아니다.
- **라벨**: `f"{label_ko}성장률 (QoQ)"` 는 `label_ko` 끝에 공백이 없으면 붙여 쓴다(예: "매출성장률"). 표시 문제.

### 4.8 `DuplicateFactorError` / `UnknownFactorError`

- 각각 `ValueError`·`KeyError` 하위. `UnknownFactorError` 가 `KeyError` 라 메시지가 따옴표로 감싸져 출력된다(표기).

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Medium | `src/opt_portfolio/factor/pipeline.py::StrategyConfig.resolved_factors` (레지스트리 계약 `FactorRegistry.available` 우회) | 구독 밖 팩터를 **로그 없이** 제외한다. 독스트링("경고 후 제외")과 이 모듈 독스트링("경고 후 skip")이 약속한 경고는 `available()` 에만 있고 운용 경로는 그것을 쓰지 않는다. 설정보다 적은 팩터로 전략이 돌고, 가중을 명시했다면 `composite_score` 의 커버리지 문턱까지 조용히 바뀐다(규칙 §1) | 신규 |
| Low | `src/opt_portfolio/factor/dsl/registry.py::derive_growth` · `derive_acceleration` | `derived_from` 을 채우지 않아 `opt-factor factors` 의 `auto` 표시가 자동 파생 팩터에 붙지 않는다(수동 5건에만 붙는다) | 신규 |
| Low | `src/opt_portfolio/factor/dsl/registry.py::FactorSpec` | `direction`(±1)·`winsor`([0, 0.5))·`category` 런타임 검증이 없다. `direction=0` 은 양 방향으로 처리된다 | 신규 |
| Low | `src/opt_portfolio/factor/dsl/registry.py::FactorSpec.scoring_expr` | 독스트링은 "선언된 순서대로"라 하지만 순서는 역수→윈저→중립화→부호로 고정이다. B-2 최적화가 기대는 계약이므로 정확히 적어야 한다 | 신규 |
| Low | `src/opt_portfolio/factor/dsl/registry.py::FactorSpec.evaluate` · `FactorSpec.formula` | 운용·스크립트·테스트 참조 0 | 신규 |

참고: AUDIT B-2(일별 그리드 중립화 비용)의 수정안은 `FactorSpec.scoring_expr` 의 꼬리 연산이 날짜 행 단위라는 사실에 기댄다.
이 파일의 결함은 아니다.

## 6. 테스트 커버리지

- `tests/factor/test_dsl.py::TestRegistry`
  - `test_all_factors_register_without_collision` — 라이브러리 import 후 `len(REGISTRY) >= 120`.
  - `test_growth_and_acceleration_are_auto_derived` — `by_category("growth")`·`("acceleration")` 에 파생 이름이 있는지.
    `derived_from` 은 확인하지 않는다.
  - `test_multiples_are_inverted_for_scoring` — `PER` 의 `scoring_expr().describe()` 에 `"1.0 /"` 포함.
  - `test_unsubscribed_datasets_disable_factors` — `available({"SF1","SEP","SF2","SF3"})` 가 FMP 의존 팩터를 뺀다.
  - `test_accruals_direction_is_negative` — `AC_A`·`MOM_1M` 은 −1, `MOM_12M` 은 +1.
- `tests/factor/test_dsl.py::TestPanelCacheMemory` — `REGISTRY.get("MOM_12_1")` 로 파이프라인 패널 캐시(신호일 그리드) 검증.
- **공백**
  - `resolved_factors` 가 구독 밖 팩터를 뺄 때 경고가 나는지 — 없음(현재는 나지 않는다).
  - `DuplicateFactorError`·`UnknownFactorError` 경로를 직접 시험하지 않는다.
  - `scoring_expr` 의 단계 순서(특히 윈저→중립화)와 `direction=-1` × `invert=True` 조합의 값 검증 — 없음.
  - `derive_*` 의 `derived_from` 채움 — 없음.
  - `available` 의 경고 로그 내용 — 없음.
