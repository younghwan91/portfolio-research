# `src/opt_portfolio/factor/portfolio/score.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진의 포트폴리오 층. 팩터별 신호일 패널(날짜 × 종목)을 하나의 합성 스코어로 묶는다.
  백테스트 엔진·holdings 가 상위 N 을 고르는 입력이 이 함수의 출력이다.
- **누가 import 하는가** (`grep -rn "portfolio.score" src scripts tests`):
  - `src/opt_portfolio/factor/pipeline.py` — `composite_score`(`FactorPipeline.scores`·`FactorPipeline.selected_scores`)와
    `rank_normalize`(`FactorPipeline.regime_scores`).
  - `src/opt_portfolio/factor/research/selection.py::select_factors_residual` — `rank_normalize`(함수 안 지연 import).
  - `tests/factor/test_quant_math.py::TestScore` — `composite_score`, `rank_normalize`.
  - `composite_by_category`·`trailing_ic_weights` 는 정의 외 참조 0 이다(감사 D-2).
- **무엇을 import 하는가**: `pandas`, `scipy.stats`(정규분포 역함수), `opt_portfolio.factor.dsl.registry.FactorSpec`
  (`composite_by_category` 의 타입·`category` 속성용).

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `rank_normalize` | 함수 | `(panel: pd.DataFrame) -> pd.DataFrame` | 입력 (날짜 × 종목) 임의 단위 스코어. 행(날짜)마다 평균순위 백분위 → `(r − 0.5)/n` → `[1e-6, 1−1e-6]` 클립 → Φ⁻¹. 출력은 같은 모양, 입력 NaN 위치는 NaN 유지. 행 내 값은 대략 N(0,1) 분위수(평균 ≈ 0), 범위는 ±4.75 이내 |
| `composite_score` | 함수 | `(panels: dict[str, pd.DataFrame], weights: dict[str, float] \| None = None, *, min_coverage: float = 0.5) -> pd.DataFrame` | 각 패널을 `rank_normalize` 한 뒤 가중 평균. 출력 인덱스·컬럼은 모든 패널의 합집합. 셀 값은 `Σ_f w_f z_f / Σ_f \|w_f\|·1[관측]`(관측된 팩터만 분모에 넣는 가중 평균). 관측 가중치 합이 `min_coverage × Σ\|w\|` 미만이면 NaN. `panels` 가 비면 `ValueError`. `weights` 가 `None` 이거나 빈 dict 면 균등 |
| `composite_by_category` | 함수 | `(panels, specs: dict[str, FactorSpec], category_weights: dict[str, float]) -> pd.DataFrame` | 카테고리 안 균등 `composite_score` → 카테고리 간 `category_weights` 가중 `composite_score`. `category_weights` 에 없는 카테고리 팩터는 버린다. 미참조 |
| `trailing_ic_weights` | 함수 | `(ic_series: dict[str, pd.Series], as_of: pd.Timestamp, window: int = 756) -> dict[str, float]` | 팩터별 IC 시계열의 `as_of` 까지 마지막 `window` 행 평균을 0 에서 클립하고 합 1 로 정규화. 행이 60 미만이면 그 팩터 0. 전부 0 이면 균등. 출력 합 = 1(입력이 비지 않으면). 미참조 |

## 3. 데이터 흐름

```text
FactorPipeline.factor_panel(spec, signal_dates)      (D_sig × N, 방향·역수·윈저·중립화 완료, 신호일 그리드)
   └─ FactorPipeline.scores / selected_scores
        └─ composite_score(panels, weights)
             for 각 팩터 f:
               z_f   = rank_normalize(panel_f)                     D_sig × N_f   (NaN 유지)
               num  += (z_f · w_f).fillna(0)                       합집합 정렬 (fill_value=0)
               cov  += panel_f.notna() · |w_f|                     합집합 정렬
             score = num / cov.where(cov > 0)                      관측 가중 평균
             score = score.where(cov ≥ min_coverage · Σ|w|)        커버리지 미달 → NaN
   └─ backtest.engine.run_backtest(scores=...) → _select: scores.loc[신호일].dropna().nlargest(n)
```

- **모양**: 입력 패널들의 행·열 합집합(D_sig × N). 패널마다 열(종목)이 달라도 `add(fill_value=0)` 가 합친다.
- **NaN**: `rank_normalize` 는 NaN 을 유지하고, 합성 단계에서 `fillna(0)` 로 분자에서 빠지며 분모(`cov`)에서도
  빠진다. 즉 NaN 팩터는 "0점"이 아니라 "결측"으로 다뤄진다. 관측 팩터 가중치 합이 문턱 미만이면 셀 전체가 NaN 이
  되고, 엔진 `_select` 의 `dropna()` 에서 후보에서 빠진다.
- **look-ahead**: 이 모듈은 행(날짜) 단위 횡단면 연산만 하므로 날짜를 넘나드는 정보 이동이 없다. 패널 자체의 PIT 는
  `PanelContext.eval_daily`(공시일 승격)와 `factor_panel` 의 `reindex(method="ffill")` 이 책임진다.
  예외는 `trailing_ic_weights` — §4.4 참조.
- **행·셀이 줄어드는 지점**: `min_coverage` 마스크. 몇 셀이 NaN 으로 바뀌었는지 로그가 없다. 가중치 키 오타나
  해석 불가 팩터가 `total_w` 에 들어가면 문턱이 올라가 셀이 대량으로 사라질 수 있다(A 1-9).

## 4. 심층 리뷰

### 4.1 `rank_normalize`

**알고리즘**

```text
r_ij   = 행 i 안의 평균순위 (pandas rank 기본 method="average", NaN 제외)
n_i    = 행 i 의 관측 수
pct_ij = r_ij / n_i                         (rank(pct=True))
adj_ij = clip(pct_ij − 0.5/n_i, 1e-6, 1 − 1e-6) = clip((r_ij − 0.5)/n_i, ...)
z_ij   = Φ⁻¹(adj_ij)  (관측 셀만)
```

`(r − 0.5)/n` 은 Hazen 플로팅 포지션이라 순위 1 과 n 이 0·1 경계(±∞)를 피한다. 대칭이라 행 평균이 정확히 0 에
가깝다(테스트 `test_rank_normalize_is_centered`).

**엣지 케이스**
- **행 전체 NaN**: `n = 0` → `0.5/0 = inf`(pandas 는 0 나눗셈에서 예외 대신 inf) → `NaN − inf = NaN` → 클립·ppf 모두 NaN →
  `where(notna)` 로 NaN. 안전하다.
- **관측 1개**: r = 1, n = 1 → 0.5 → Φ⁻¹(0.5) = 0. 한 종목만 있는 날 그 종목 점수는 0 이다.
- **동점**: 평균순위라 같은 z 를 받는다. 전부 동점이면 모두 0 이다.
- **클립**: `(r − 0.5)/n ≥ 0.5/n` 이므로 n < 500,000 이면 하한 클립은 걸리지 않는다. 실질적으로 무해한 방어 코드다.
- **극단값**: 순위만 쓰므로 값의 크기가 결과에 영향을 주지 않는다. 의도대로다.

**복잡도**: 행마다 정렬 O(N log N) → 전체 O(D_sig · N log N). `stats.norm.ppf` 는 ndarray 전체에 벡터화된다.
감사 B-3 이 지적하듯 패널마다 60 MB 규모 임시 프레임이 여럿 생기고, 합성을 캐시하지 않아 시도마다 반복된다.

### 4.2 `composite_score`

**알고리즘**: 셀 (t, i) 마다

```text
score_ti = Σ_f w_f · z_f,ti · 1[관측]  /  Σ_f |w_f| · 1[관측]
유효 조건: Σ_f |w_f| · 1[관측]  ≥  min_coverage · Σ_{f ∈ weights} |w_f|
```

- 분모가 `|w|` 라 음수 가중치(팩터 반전)는 분자에서 부호를 바꾸고 분모에서는 크기만 센다. 관측 팩터가 모두
  음수 가중치면 점수가 반전된다. 의도된 동작이다.
- `total_w` 는 `weights` 의 **모든 값**으로 계산한다. `panels` 에 없는 키(오타, 구독 미달로 `resolved_factors()` 에서
  빠진 팩터)도 문턱을 올린다(A 1-9). 예: 팩터 5개 균등 가중인데 하나가 해석 불가면 최대 커버리지 4 ≥ 2.5 라 통과하지만,
  가중이 해석 불가 팩터에 몰려 있으면 모든 셀이 문턱 아래로 떨어져 **스코어 전체가 NaN** 이 될 수 있다. 그러면 엔진은
  `pool.empty → continue` 로 모든 리밸런싱을 건너뛰고 수익 0 을 낸다(A 1-14 의 경로). 예외도 경고도 없다.
- `panels` 에 있는데 `weights` 에 없는 팩터는 `w.get(name, 0.0)` 으로 가중 0 — 계산은 하되 기여도 0 이다(A 1-9).
- `weights` 가 `{}` 이면 falsy 라 균등 가중으로 바뀐다. `None` 과 같은 의미다.

**설계상 성질(결함 아님, 기록)**
- 관측 팩터 수가 적은 종목은 가중 평균의 분산이 커서(평균하는 z 가 적음) 상위 N 의 극단에 더 잘 오른다.
  `min_coverage` 가 이 편향을 줄이지만 없애지는 않는다. 0.5 기본값이면 팩터 5개 중 3개만 있는 종목이 5개 전부 있는
  종목과 같은 척도로 경쟁한다.
- 합성 점수는 다시 정규화하지 않는다. 엔진은 순위(`nlargest`)만 쓰고, MVO/BL 은 `_scores_to_mu` 에서 다시 z 화하므로
  척도 차이가 결과에 들어가지 않는다.

**엣지 케이스**
- `panels` 가 비면 `ValueError`. 패널 하나면 그 패널의 rank-normal 값(커버리지 문턱은 그 팩터 가중치 기준).
- 모든 가중치가 0 이면 `total_w = 0`, `cov = 0` → `cov.where(cov > 0)` 가 NaN → 전 셀 NaN. 예외는 없다.
- 패널끼리 날짜 인덱스가 다르면(서로 다른 `signal_freq`) 합집합 인덱스가 되고, 한 패널만 있는 날짜는 커버리지가
  부족해 NaN 이 되기 쉽다. 파이프라인은 같은 `signal_dates` 로 만든 패널만 넘기므로 실제로는 같다.

**복잡도**: 팩터 F 개에 대해 O(F · D_sig · N log N). 정렬 `add` 가 매번 합집합 정렬을 한다(같은 라벨이면 빠른 경로).

### 4.3 `composite_by_category`

- 1단계: `specs[name].category` 로 묶는다. `specs` 에 없는 팩터명이면 `KeyError`.
- 2단계: 카테고리마다 `composite_score(members)`(균등, `min_coverage=0.5`) → 카테고리 점수를
  `composite_score(cat_scores, category_weights)` 로 합친다.
- **마스크가 두 번 걸린다**: 카테고리 안 커버리지 50% 와 카테고리 간 커버리지 50% 가 겹쳐, 같은 종목이 단일 단계
  합성보다 더 자주 NaN 이 된다.
- **비어 있는 카테고리**: `category_weights` 에 있지만 패널이 없는 카테고리는 `by_cat` 에 없어도 `total_w` 에 들어가
  문턱을 올린다(4.2 와 같은 구조).
- `by_cat` 이 비면(어느 카테고리도 일치하지 않음) 2단계 `composite_score({})` 가 `ValueError` 를 던진다.
- **미참조**(감사 D-2). 모듈 독스트링과 `docs/factor-system/05-math-spec.md` §3("합성: 2단계 — 카테고리 내 균등 평균 →
  카테고리 간 가중")은 이 2단계 합성이 시스템의 합성 방식이라고 적지만, 파이프라인은 1단계 `composite_score` 만
  쓴다. 문서와 구현이 어긋난다(CLAUDE.md "구현이 문서와 어긋나면 고친다").

### 4.4 `trailing_ic_weights`

- `past = ic.loc[:as_of].tail(window)` — `as_of` **당일까지** 포함한다.
- **look-ahead(잠복)**: IC 시계열의 t 행은 `forward_returns` 의 정의상 t+1 → t+1+h 수익을 쓴다. 따라서 `as_of` 직전
  h 거래일(월간 그리드면 마지막 1~2행)의 IC 는 `as_of` 시점에 아직 알 수 없다. 독스트링은 "as_of 이전 데이터만
  사용한다"고 하지만 IC 확정 지연을 잘라내지 않는다. 같은 문제를 `research/selection.py` 는 `DEFAULT_LAG = 2`,
  `pipeline.regime_scores` 는 `lag = max(1, horizon // 21) + 1` 로 막는다. 이 함수만 지연이 없다.
  현재 미참조라 게시 수치에는 영향이 없다. 누군가 05-math-spec §3 의 설명대로 연결하면 즉시 미래를 본다.
- `len(past) >= 60` 은 NaN 행도 센다. NaN 이 많은 IC 시계열은 실질 관측 60 미만이어도 통과한다.
- 음수 IC 를 0 으로 클립(부호 반전 베팅 금지 — 모듈 독스트링 근거). 전부 0 이면 균등 1/n 으로 후퇴.
- `ic_series` 가 비면 빈 dict 를 돌려준다(0 나눗셈 없음 — 컴프리헨션이 비어 있어 `1.0 / len(weights)` 가 평가되지 않는다).

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Medium | `src/opt_portfolio/factor/portfolio/score.py::composite_score` | `total_w` 를 `weights` 전체 값으로 잡아, `panels` 에 없는 키(오타·구독 미달 팩터)가 커버리지 문턱을 올린다. 극단에서는 전 셀이 NaN 이 되어 엔진이 모든 리밸런싱을 건너뛰고 수익 0 을 내지만 경고가 없다. `weights` 에 빠진 팩터는 조용히 가중 0 | A 1-9 |
| Medium | `src/opt_portfolio/factor/portfolio/score.py::trailing_ic_weights` | `ic.loc[:as_of]` 가 IC 확정 지연(h 거래일)을 잘라내지 않아, 백테스트 안에서 쓰면 `as_of` 이후 수익으로 계산된 IC 를 가중치에 쓴다. 독스트링의 "as_of 이전 데이터만" 약속과 다르다. 현재 미참조라 잠복 | 신규 (미참조 사실은 D-2) |
| Low | `src/opt_portfolio/factor/portfolio/score.py::composite_by_category` | 2단계 합성은 미참조인데 모듈 독스트링과 `05-math-spec.md` §3 이 시스템의 합성 방식이라 서술한다. 또한 커버리지 마스크가 두 번 걸리고, 빈 카테고리 가중치가 문턱을 올리며, 일치 카테고리가 없으면 `ValueError` | D-2 (문서 불일치는 확장) |
| Low | `src/opt_portfolio/factor/portfolio/score.py::trailing_ic_weights` | `len(past) >= 60` 이 NaN 행까지 세어 실질 관측 부족을 통과시킨다 | 신규 |
| Low | `src/opt_portfolio/factor/portfolio/score.py::composite_score` | `min_coverage` 로 NaN 처리된 셀 수를 기록하지 않는다(규칙 §1 의 "필터 후 줄면 로그") | 신규 |

## 6. 테스트 커버리지

- `tests/factor/test_quant_math.py::TestScore::test_rank_normalize_is_centered` — 30종목 5행, 행 평균 |·| < 0.05, NaN 없음.
- `tests/factor/test_quant_math.py::TestScore::test_composite_masks_low_coverage` — 팩터 2개 중 1개만 관측된 종목이
  `min_coverage=0.75` 에서 NaN.
- 간접: `tests/factor/test_production.py::TestPipelineE2E`, `tests/factor/test_residual_selection.py`(`rank_normalize`),
  `tests/factor/test_regime.py::TestRegimeScoresNoLookAhead`(`regime_scores` 안의 `rank_normalize`).

**공백**
- 가중치 키 오타·부분 지정(A 1-9) — `weights` 에 `panels` 밖 키가 있을 때 문턱이 어떻게 변하는지 시험하지 않는다.
- 음수 가중치, 전부 0 가중치, 동점, 관측 1개 행, 전부 NaN 행이 시험되지 않는다.
- `composite_by_category`·`trailing_ic_weights` 는 테스트가 전혀 없다. 특히 `trailing_ic_weights` 를 연결하기 전에
  "as_of 이후 h 일 안의 IC 를 바꿔도 가중치가 같다"는 look-ahead 테스트가 필요하다.
