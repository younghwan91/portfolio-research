# `src/opt_portfolio/factor/research/overfitting.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `fix/audit-critical-high`(커밋 `11fb6e1`, 감사 수정 1커밋). 이 파일과 관련 테스트는 지금 main `0f474bd` 와 내용이 같다
(`git diff 11fb6e1 0f474bd` 결과 없음). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다. 수정 브랜치가 해소한 항목은 "수정됨(PR fix/audit-critical-high)"으로
표시한다. 수식은 `docs/factor-system/05-math-spec.md` §6 과 대조했다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진(`factor/`)의 연구 층. 다중검정 정산 도구 두 가지 — Deflated Sharpe Ratio(Bailey & López de Prado 2014)와
  CSCV 방식 PBO(Bailey et al. 2015). `05-math-spec.md` §5 승인 관문 ②(DSR > 0.95)·④(PBO < 0.3)의 계산부다.
  격리 규칙의 유일한 예외로 `taa/` 가 이 모듈을 import 한다(`CLAUDE.md`).
- **누가 import 하는가** (`grep -rn "research.overfitting" src scripts`):
  - `src/opt_portfolio/factor/optimize/walkforward.py` — `deflated_sharpe_ratio`(`WalkForwardResult.deflated_sharpe`, 수정 1-1 로 rf 전달).
  - `src/opt_portfolio/factor/cli.py::cmd_pbo` — `probability_of_backtest_overfitting`(격자 후보 전 구간 수익률 행렬).
  - `src/opt_portfolio/taa/evaluate.py` — `deflated_sharpe_ratio(returns, n_trials=N_TRIALS)`(월별 원시 수익률; TAA 의 Sharpe 도
    rf 를 빼지 않으므로 그 서브시스템 안에서는 규약이 일관된다).
  - `scripts/run_taa.py` — `probability_of_backtest_overfitting`.
  - `scripts/strategy_search_cost.py`, `scripts/update_readme_performance.py` — `deflated_sharpe_ratio`(수정 브랜치가 rf 를 넘기도록 고침).
  - 테스트: `tests/factor/test_static_overfitting.py`, `test_quant_math.py`, `test_audit_fix_research.py`.
- **무엇을 import 하는가**: `dataclasses`, `itertools.combinations`, `numpy`, `pandas`, `scipy.stats`.
- **import 시 부작용**: 없다.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `expected_max_sharpe` | 함수 | `(n_trials: int, sr_var: float) -> float` | N 번 독립 시도의 노이즈 최대 SR 기댓값(**기간 단위**). `N ≤ 1` 또는 `sr_var ≤ 0` 이면 0 |
| `deflated_sharpe_ratio` | 함수 | `(returns, n_trials, sr_var_across_trials=None, *, risk_free_rate_per_period=0.0) -> float` | 입력: 기간 수익률(일별이면 일별 그대로, 연율화 금지), 총 시도 수, 시도 간 SR 분산(기간 단위). rf: 기간당 무위험수익률을 수익률에서 뺀다(수정 1-1, 기본 0 = 원시). 출력: Φ(z) ∈ [0,1], 관측 10 미만·표준편차 0 이면 NaN |
| `PBOResult` | `@dataclass(frozen=True)` | `pbo, logits, n_splits, oos_sharpe_of_is_best` | `pbo` 는 로짓 < 0 의 빈도, `logits` 는 조합별 λ, `oos_sharpe_of_is_best` 는 기간 단위 SR(연율화 아님) |
| `PBOResult.is_overfit` | 프로퍼티 | `-> bool` | `pbo > 0.5`. 운용 관문(0.3, `cmd_pbo`)과 다른 문턱이며 테스트 외 사용처가 없다(D-3) |
| `probability_of_backtest_overfitting` | 함수 | `(trial_returns: DataFrame, n_blocks=10, max_splits=252, seed=0) -> PBOResult` | 입력: 기간 × 시도 수익률. 전략 2개 미만 또는 관측 `2·n_blocks` 미만이면 `ValueError`. rf 를 빼지 않은 원시 SR 로 순위를 매긴다 |

## 3. 데이터 흐름

**DSR.**

```text
returns ─dropna()─► − rf_per_period ─► r (길이 T)
   T < 10 또는 std(r)=0 → NaN
   SR  = mean(r) / std(r, ddof=1)                          (기간 단위, 초과수익)
   γ₃  = skew(r)         (편향 추정량, scipy 기본 bias=True)
   γ₄  = kurtosis(r, fisher=False)   (비초과 첨도, 정규분포 = 3)
   V   = sr_var_across_trials,  없으면 (1 + SR²/2) / T
   SR₀ = expected_max_sharpe(N, V)
   z   = (SR − SR₀) · √(T − 1) / √max(1 − γ₃·SR + (γ₄ − 1)/4 · SR², 1e-12)
   DSR = Φ(z)
```

`05-math-spec.md` §6 의 식과 같다. 평행이동(rf 차감)은 σ·γ₃·γ₄ 를 바꾸지 않고 평균만 낮춘다 — 수정 브랜치 독스트링이 이 사실을 적고
`test_rf_is_a_shift_of_returns` 가 고정한다.

**PBO(CSCV).**

```text
trial_returns ─dropna(how="all")─► fillna(0) ─► M (T × N)
blocks  = array_split(0..T−1, S)                  (S = n_blocks, 연속 블록)
combos  = C(S, S//2) 전부, max_splits 초과면 seed 로 무작위 표본
각 combo:
   IS = combo 블록 행,  OOS = 나머지 블록 행
   best  = argmax_j SR_IS[j]                       (SR = mean/std(ddof=1), std=0 이면 0)
   ω     = rank(SR_OOS)[best] / (N + 1)            (평균 순위, 1등 = N)
   λ     = ln(ω / (1 − ω))
PBO = mean(λ < 0)
```

행이 줄어드는 지점: DSR 의 `dropna()`(무로그 — 엔진 산출에는 NaN 이 없다), PBO 의 전부-NaN 행 제거(무로그)와 부분 NaN 의 0 대체(무로그).

## 4. 심층 리뷰

### 4.1 모듈 독스트링

DSR·PBO 의 의미와 "이 모듈을 통과한 결과만 신뢰한다"를 적는다. "optimize/ 레이어는 모든 시도를 기록해 n_trials 를 여기로 넘긴다"는
DSR 에 대해서는 맞지만, PBO 의 시도별 수익률 행렬은 optimize 가 쌓지 않는다(`cmd_pbo` 독스트링이 2026-08-15 에 이 불일치를 적었다).
`probability_of_backtest_overfitting` 독스트링의 "optimize/ 레이어가 자동으로 쌓아준다"도 같은 이유로 사실과 다르다.

### 4.2 `_EULER_GAMMA`

γ = 0.5772156649015329. 극값 분포(Gumbel) 근사의 상수.

### 4.3 `expected_max_sharpe`

```text
SR₀ = √V · [(1 − γ)·Φ⁻¹(1 − 1/N) + γ·Φ⁻¹(1 − 1/(N·e))]
```

- N = 1 이면 `Φ⁻¹(0) = −∞` 라 0 으로 막는다. N = 2 면 `Φ⁻¹(0.5) = 0`, `Φ⁻¹(1 − 1/(2e)) ≈ 0.90` → SR₀ ≈ 0.52·√V.
- `n_trials` 를 `float` 로 바꿔 계산하므로 정수가 아니어도 동작한다. 음수 N 은 `≤ 1` 로 0.
- `sr_var` 가 NaN 이면 `NaN <= 0` 이 거짓이라 √NaN → NaN 을 돌려준다. 호출자(`deflated_sharpe_ratio`)는 NaN 을 걸러 주지 않으므로 DSR 도 NaN
  이 된다(시끄러운 실패라 문제는 아니다).
- 복잡도 O(1).

### 4.4 `deflated_sharpe_ratio`

1. `r = returns.dropna() − risk_free_rate_per_period`(수정 1-1). `returns` 가 Series 가 아니면 `.dropna` 에서 `AttributeError`
   (`test_non_series_input_rejected`).
2. `T < 10` 또는 `std == 0` → NaN.
3. SR·왜도·첨도 계산. 왜도·첨도는 편향 추정량이다. T 가 수천이라 차이는 무시할 만하다.
4. 시도 간 분산 기본값 `(1 + SR²/2)/T` — 이것은 **선택 전략 SR 추정량 자체의 표본 분산**(정규 근사)이다. 모든 시도가 참 SR 이 같은
   노이즈라는 귀무가설 아래에서 시도 간 분산의 최솟값과 같다. 실제 탐색에서 시도마다 참 SR 이 다르면 시도 간 분산은 이보다 크므로,
   독스트링의 "보수적으로"라는 표현과 달리 이 기본값은 SR₀ 를 **가장 작게** 잡는 쪽이다(디플레이션이 약하다). walk-forward 의 Calmar
   목적·TAA 경로가 이 기본값을 쓴다.
5. `SR₀`, 분모(최소 1e-12 로 클립), `z`, `Φ(z)`.

**rf 규약(수정 1-1).** 키워드 전용 인자로 추가하고 기본 0 을 유지해 TAA·외부 호출자의 동작을 바꾸지 않았다. 팩터 엔진 호출자
(walk-forward·스크립트 2개)는 모두 기간에 맞는 `RISK_FREE_RATE/252`(일별)·`/12`(월별)를 넘긴다. AUDIT 추정으로는 E안 DSR 0.996 이 초과수익 기준에서 약 0.89 까지 내려갈 수
있다 — 재측정 전에는 실제 값을 모른다(README 에 "Re-measurement pending (2026-12-06)" 안내가 붙었다).

**관문 경계.** 독스트링은 "0.95 이상이면 유의", `cli.py::cmd_optimize` 는 `dsr >= 0.95`, `05-math-spec.md` §5 표는 "> 0.95" 다. 경계값 하나의
차이지만 세 곳의 표현이 다르다.

**`05-math-spec.md` §6 갱신 누락.** 수식 절은 SR 이 초과수익 기준이라는 것을 적지 않는다(§5 의 Sharpe 규약 절은 적는다). 수정 후 코드와
수식 문서가 한 줄 어긋난다.

복잡도 O(T). 메모리는 T 길이 Series 복사 1개.

### 4.5 `PBOResult` / `PBOResult.is_overfit`

동결 데이터클래스. `is_overfit` 은 `pbo > 0.5`(Bailey 의 "중앙값 미만이 과반" 기준). 승인 관문은 0.3 이고 `cmd_pbo` 는 `result.pbo < 0.3` 을
직접 비교하므로 이 프로퍼티는 테스트 외 사용처가 없다(D-3). 두 문턱이 공존하는 이유를 적은 곳이 없다.

### 4.6 `probability_of_backtest_overfitting`

1. `m = trial_returns.dropna(how="all").fillna(0.0).to_numpy()`.
   - **부분 결측을 0 수익으로 메운다.** 시작일이 다른 시도(예: 공분산 창이 길어 늦게 시작)는 앞쪽이 0 수익·0 변동으로 채워져 블록 SR 이
     왜곡된다. `cmd_pbo` 는 모든 후보를 같은 구간·같은 엔진으로 돌리므로 보통은 0 이 아니라 실제 0 수익(현금 대기)이다.
2. 전략 2개 미만 또는 관측 `2·n_blocks` 미만이면 `ValueError`(경계값은 허용 — `test_exact_minimum_observations_accepted`).
3. `blocks = np.array_split(arange(T), n_blocks)` — 연속 블록, 길이는 최대 1 차이.
4. `combinations(range(S), S//2)`. **S 가 홀수면** IS 가 S//2 블록, OOS 가 나머지(하나 더 많음)라 대칭이 깨진다. 독스트링은 "짝수"라고
   적지만 검사하지 않는다.
5. 조합 수가 `max_splits` 를 넘으면 `rng.choice(..., replace=False)` 로 표본(S=10 이면 252 = 전수).
6. 블록 SR: `mean/std(ddof=1)`, `std=0` 이면 0(`np.divide(..., where=sd>0)`). **rf 를 빼지 않은 원시 SR** 이다.
7. 각 조합: IS 최고 전략 `best`, OOS SR 의 평균 순위 `rankdata(...)[best]`, `ω = rank/(N+1)`, `λ = ln(ω/(1−ω))`.
   - ω ∈ [1/(N+1), N/(N+1)] 이라 로짓이 유한하다.
   - **N 이 홀수면** 중앙 순위 (N+1)/2 에서 ω = 0.5, λ = 0 이고, `λ < 0` 만 세므로 과적합으로 세지 않는다. Bailey 는 연속 분포에서
     P(λ ≤ 0) 를 정의하므로 이산 동률을 어느 쪽에 둘지는 선택의 문제이지만, 지금 선택은 PBO 를 낮추는(낙관) 쪽이다. 후보가 3개(N=3)인
     운용 공간이면 중앙(2위)이 나오는 조합이 전부 "과적합 아님"이 된다.
   - `argmax` 동률은 첫 열을 고른다(열 순서 = `cmd_pbo` 의 격자 순서).
8. `PBO = mean(λ < 0)`.

**선택 규칙의 불일치(규약).** walk-forward 탐색은 초과수익 Sharpe(`annualized_sharpe`, rf 5% 차감) 또는 Calmar 로 IS 최적을 고른다.
PBO 는 원시 SR 로 IS 최적을 고른다. `(μ − c)/σ` 와 `μ/σ` 의 순위는 σ 가 다른 전략 사이에서 뒤바뀔 수 있다 — `n_stocks` 가 다르면 변동성이
다르므로 실제로 흔하다. 그래서 PBO 가 재는 "선택 과정"은 실제 선택 과정과 다르다. Calmar 목적으로 돌린 실험이면 차이가 더 크다.
수정 1-1 은 DSR 만 초과수익으로 맞췄다.

**복잡도·메모리.** 조합마다 IS·OOS 행을 팬시 인덱싱으로 복사(`m[is_rows]`, `m[oos_rows]`)한다. 시간 O(S_c · T · N), 메모리 O(T · N)
(조합당 임시 복사 1벌). T≈7,000, N≈수십, S_c=252 면 가볍다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Critical | `src/opt_portfolio/factor/research/overfitting.py::deflated_sharpe_ratio` | SR 을 rf 미차감 원시 수익률로 계산했다. 키워드 인자 `risk_free_rate_per_period` 를 추가하고 팩터 엔진 호출자 전부가 기간당 rf(`RISK_FREE_RATE/252`·`/12`)를 넘기도록 고쳤다 | A 1-1 — 수정됨(PR fix/audit-critical-high) |
| Medium | `src/opt_portfolio/factor/research/overfitting.py::probability_of_backtest_overfitting` | IS 최적을 원시 SR(rf 미차감)로 고른다. 탐색은 초과수익 Sharpe 또는 Calmar 로 고르므로 σ 가 다른 후보 사이에서 순위가 뒤바뀌어, PBO 가 실제 선택 규칙과 다른 규칙의 과적합을 잰다(관문 ④). 1-1 과 같은 계열의 규약 불일치 | 신규 |
| Low | `src/opt_portfolio/factor/research/overfitting.py::probability_of_backtest_overfitting` | N(후보 수)이 홀수면 중앙 순위가 ω = 0.5, λ = 0 이 되어 `λ < 0` 에 들지 않는다 — PBO 를 낮추는 쪽의 동률 처리. 후보 3개 공간에서 영향이 크다 | 신규 |
| Low | `src/opt_portfolio/factor/research/overfitting.py::probability_of_backtest_overfitting` | 부분 결측을 0 수익으로 메운다(무로그). `n_blocks` 홀수를 검사하지 않아 IS/OOS 블록 수가 비대칭이 된다(독스트링은 "짝수") | 신규 |
| Low | `src/opt_portfolio/factor/research/overfitting.py::deflated_sharpe_ratio` (독스트링) | `sr_var_across_trials` 기본값 `(1 + SR²/2)/T` 를 "보수적"이라 하지만, 귀무가설의 최소 분산이라 SR₀ 를 가장 작게 잡는다(디플레이션이 약한 쪽). Calmar 목적·TAA 경로가 이 값을 쓴다 | 신규 |
| Low | `docs/factor-system/05-math-spec.md` §5·§6 · `src/opt_portfolio/factor/research/overfitting.py::deflated_sharpe_ratio` · `cli.py::cmd_optimize` | DSR 관문이 독스트링 "0.95 이상", CLI `>=`, 스펙 표 "> 0.95" 로 다르고, 스펙 §6 수식 절은 SR 이 초과수익이라는 수정 후 규약을 적지 않는다 | 신규 |
| Low | `src/opt_portfolio/factor/research/overfitting.py::PBOResult.is_overfit` · 모듈 독스트링 | `is_overfit`(0.5)은 테스트 전용이고 운용 관문은 0.3. 모듈·함수 독스트링의 "optimize 레이어가 시도 수익률을 쌓아준다"는 사실과 다르다(`cmd_pbo` 가 따로 만든다) | D-3 (테스트 전용) · 독스트링 부분은 신규에 포함하지 않음 |

## 6. 테스트 커버리지

- `tests/factor/test_static_overfitting.py`
  - `TestExpectedMaxSharpe` — N ≤ 1·분산 ≤ 0 이면 0, N=2 공식값, N 증가 단조, √V 비례.
  - `TestDeflatedSharpeRatio` — 관측 10 미만 NaN, NaN 제거 후 길이 판정, 변동성 0 NaN, 대칭 2점 시계열의 정확값, 음수 평균 대칭,
    N=0 이 N=1 처럼 동작, 단일 시도면 분산 무관, N 증가에 엄격 감소, 분산이 클수록 더 디플레이트, 결과가 확률, Series 아닌 입력 거부.
  - `TestPBOGuards` — 빈 프레임·관측 부족 거부, 최소 관측 허용, 전부-NaN 행은 관측으로 세지 않음, DataFrame 아닌 입력 거부.
  - `TestPBOOutputs` — 형상·범위, `max_splits` 상한, 같은 시드 결정성, 지속 승자 PBO 0, 국면 반전 PBO 1.
  - `TestPBOResult` — `is_overfit` 문턱 엄격(> 0.5), 동결.
- `tests/factor/test_quant_math.py::TestOverfitting` — DSR 이 시도 수에 감소, 순수 노이즈 PBO 높음, 지배 전략 PBO 낮음, 데이터 부족 거부.
  `TestDeflatedSharpeUnits` — walk-forward 의 연율화 → 일별 분산 변환.
- `tests/factor/test_audit_fix_research.py::TestDeflatedSharpeExcessReturns` — rf=0 이면 이전 호출과 같음, rf 는 수익률 평행이동과 같음,
  양의 rf 가 DSR 을 엄격히 낮춤, walk-forward 두 분기가 초과수익을 씀(1-1 고정).
- **공백**
  - PBO 의 rf 규약(원시 SR 순위 vs 초과수익 순위가 갈리는 사례) 테스트 없음.
  - 홀수 N 의 ω = 0.5 동률, 홀수 `n_blocks`, 부분 결측 0 대체의 영향 테스트 없음.
  - `sr_var` 가 NaN 일 때의 전파 테스트 없음.
  - TAA 경로가 rf=0 기본값을 쓴다는 사실을 고정하는 테스트 없음(규약 변경 시 조용히 바뀔 수 있다).
