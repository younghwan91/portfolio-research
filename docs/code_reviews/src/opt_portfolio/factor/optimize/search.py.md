# `src/opt_portfolio/factor/optimize/search.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `fix/audit-critical-high`(커밋 `11fb6e1`, 감사 수정 1커밋). 이 파일과 관련 테스트는 지금 main `0f474bd` 와 내용이 같다
(`git diff 11fb6e1 0f474bd` 결과 없음). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다. 수정 브랜치가 해소한 항목은 "수정됨(PR fix/audit-critical-high)"으로
표시한다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진(`factor/`)의 최적화 층. 파라미터 공간 하나에서 목적함수를 최대화하는 시도를 돌리고 **모든 시도의 기록**을
  돌려준다(DSR 의 n_trials·sr_var 근거). 그리드·랜덤·GP-EI 베이지안 세 방법.
- **누가 import 하는가** (`grep -rn "optimize.search" src scripts`):
  - `src/opt_portfolio/factor/optimize/walkforward.py` — `Params`, `ParamSpace`, `SearchResult`, `search`. 폴드마다 `search` 를 부른다.
  - `src/opt_portfolio/factor/pipeline.py` — `Params` 타입.
  - `src/opt_portfolio/factor/cli.py::cmd_pbo` — `grid_params`(PBO 후보 격자, `--grid-steps`).
  - 테스트: `tests/factor/test_backtest_optimize.py::TestSearch`, `test_audit_fix_cli_search.py::TestSearchFailures`,
    `test_shipped_configs.py`(`sample_params`).
- **무엇을 import 하는가**: `logging`(수정 브랜치 추가), `itertools.product`, `numpy`, `scipy.stats`.
- **import 시 부작용**: 모듈 로거 생성뿐.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `ParamSpec` | 타입 별칭 | `tuple` | `("float", lo, hi)` · `("int", lo, hi)`(양끝 포함) · `("cat", [선택지…])` |
| `ParamSpace` | 타입 별칭 | `dict[str, ParamSpec]` | 이름 → 사양. 삽입 순서가 인코딩 차원 순서 |
| `Params` | 타입 별칭 | `dict[str, Any]` | 한 시도의 파라미터 값 |
| `Trial` | `@dataclass` | `params, objective` | 목적값은 유한값 또는 −inf(비유한 반환·예외 모두 −inf) |
| `SearchResult` | `@dataclass` | `best_params, best_objective, trials=[]` | `n_trials = len(trials)`(예외 시도 포함), `objectives()` 는 ndarray |
| `sample_params` | 함수 | `(space, rng) -> Params` | float 균등, int 양끝 포함 균등, cat 균등 |
| `grid_params` | 함수 | `(space, steps=4) -> list[Params]` | 축마다 `steps` 등분(int 는 반올림 후 중복 제거), cat 은 전부. 데카르트 곱 |
| `search` | 함수 | `(evaluate, space, *, method="bayesian", n_trials=32, grid_steps=4, seed=0) -> SearchResult` | `evaluate(params) → float`(클수록 좋음). 예외는 경고 로그 + −inf(첫 예외만 트레이스백), `MemoryError` 는 전파, **모든 시도가 예외**면 `RuntimeError`(수정 1-6). 알 수 없는 method 는 `ValueError`. grid 는 `n_trials` 를 무시 |
| `_Failures` | 비공개 데이터클래스 | `count=0, first=None` | 탐색 1회의 예외 집계(수정 브랜치 추가) |

재시도·타임아웃 의미: 없다. 한 시도는 한 번 평가한다. 평가기 안의 시간 제한도 없다.

## 3. 데이터 흐름

```text
space ─┬─ grid:     grid_params(space, grid_steps) ─────────────┐
       ├─ random:   [sample_params(space, rng)] × n_trials ─────┤
       │                                                         ▼
       │                                    _evaluate_all: 각 후보 → _safe_eval
       │                                                         │
       └─ bayesian: i < max(4, n/4) 또는 유한값 없음 → sample_params
                    그 밖                         → _propose_ei(GP-EI, 256 후보)
                    → _safe_eval                                  │
                                                                  ▼
_safe_eval(evaluate, p, failures):
    정상 반환 v       → v (비유한이면 −inf, 실패로 세지 않음)
    MemoryError       → 전파
    그 밖의 예외      → failures.count += 1, WARNING(첫 건만 exc_info), −inf
                                                                  ▼
_check_failures(n, failures):
    count == 0        → 조용히 통과
    count ≥ n         → RuntimeError("모든 시도가 예외로 실패…")
    0 < count < n     → WARNING 요약
                                                                  ▼
best = max(trials, key=objective)   (동률이면 먼저 평가된 시도)
SearchResult(best.params, best.objective, trials)
```

목적값이 줄어드는 지점: 예외 시도와 비유한 반환이 −inf 로 바뀐다. 이제 예외는 로그가 남는다. 정상 반환된 −inf/NaN 은 여전히 로그가 없다
(설계상 '나쁜 시도'로 분류).

## 4. 심층 리뷰

### 4.1 모듈 독스트링

"탐색 알고리즘보다 모든 시도의 기록이 중요하다", "베이지안은 적은 시도로 같은 품질 — SR₀ 를 낮춰 DSR 에 유리"를 적는다. 후자는 시도 수
N 이 SR₀ 에 √(2 ln N) 정도로 들어가므로 맞는 말이지만, 같은 조합을 반복 평가해도 N 이 늘어난다는 점(B-11)은 적지 않는다.

### 4.2 타입 별칭 `ParamSpec` · `ParamSpace` · `Params`

`ParamSpec = tuple` 이라 정적 검사로 사양 형식을 잡지 못한다. 형식 오류(알 수 없는 kind)는 `_encode`·`sample_params` 에서 `ValueError` 로
드러나지만, `grid_params` 는 `float`·`int` 가 아닌 모든 kind 를 cat 으로 취급해 `rest[0]` 을 선택지 목록으로 쓴다 — 오타 kind
(`"flaot"`)는 grid 에서 조용히 lo 값을 이터러블로 다루려다 `TypeError` 가 나거나(숫자), 문자열이면 글자 단위 선택지가 된다.
설정 파일 로더(`cli.py::load_space`)는 JSON 리스트를 튜플로 바꿀 뿐 kind 를 검증하지 않는다.

### 4.3 `_Failures`

탐색 1회 범위의 가변 집계. `count` 와 첫 예외의 `repr`. 독스트링이 "정상 −inf 는 세지 않는다"는 구분 이유를 적는다. 스레드 안전성은
필요 없다(순차 평가).

### 4.4 `Trial` / `SearchResult`

- `SearchResult.n_trials` 는 예외로 실패한 시도와 같은 조합의 반복 시도를 모두 센다 — DSR 시도 수로 쓰면 보수 쪽이다.
- `objectives()` 는 −inf 를 포함한 배열이다. `walkforward.deflated_sharpe` 가 `isfinite` 로 걸러 분산을 낸다.
- `best_objective` 가 −inf 일 수 있다(전부 비유한).

### 4.5 `_encode`

파라미터를 [0,1]^d 로: 수치형 `(v − lo)/(hi − lo)`(같으면 0.5), 범주형 `index/(len−1)`. 범주형 인덱스 매핑은 순서가 없는 선택지에
거리 의미를 부여한다(독스트링이 인정). `choices.index(v)` 는 `v` 가 선택지에 없으면 `ValueError` — `sample_params` 로만 만든 값이라
일어나지 않는다. 복잡도 O(d).

### 4.6 `sample_params`

- float: `rng.uniform(lo, hi)`, int: `rng.integers(lo, hi + 1)`(양끝 포함), cat: 균등 인덱스.
- 같은 시드 → 같은 수열이라 결정적이다(walk-forward 는 폴드마다 `seed + k`).
- 범주형만 있는 작은 공간(예: `space_lean.json`·`space_small.json` 의 `n_stocks` 3값)에서는 중복 표본이 흔하다(B-11).

### 4.7 `grid_params`

- float: `np.linspace(lo, hi, steps)` — 양끝 포함, 값은 `np.float64`.
- int: `np.unique(np.linspace(lo, hi, steps).round().astype(int))` — 범위가 좁으면 중복이 사라져 축 길이가 `steps` 보다 짧아진다. 값은
  `np.int64`(파이썬 `int` 아님). `BacktestConfig(n_stocks=np.int64(…))` 는 동작하지만 JSON 직렬화(`param_stability` 를 파일로 쓸 때)에서
  타입이 드러날 수 있다.
- cat: 선택지 전부.
- 결과 크기 = Π 축 길이. 연속 축 d 개면 `steps^d` 로 폭발한다. 크기 상한 검사가 없다.
- `search(method="grid")` 는 `grid_steps` 기본 4 로 부르고 **`n_trials` 를 무시**한다. `run_walk_forward` 는 `grid_steps` 를 넘기지 않으므로
  CLI `--method grid --trials 3`(운용 스크립트 `scripts/run_backtests.sh`)의 `--trials 3` 은 의미가 없다 — 실제 시도 수는 격자 크기다.
  지금 공간이 범주형 3값이라 우연히 3이 된다.

### 4.8 `search`

`np.random.default_rng(seed)` 를 만들고 방법별로 분기한다. grid·random 은 `_evaluate_all`, bayesian 은 `_bayesian`. 알 수 없는 방법은
`ValueError`. random 에서 `n_trials=0` 이면 후보가 비어 `_check_failures(0, …)` 를 통과한 뒤 `max([])` 가 `ValueError("max() arg is an
empty sequence")` 를 낸다 — 의미 있는 메시지가 아니다. bayesian 도 같다.

### 4.9 `_evaluate_all`

후보마다 `_safe_eval` → `_check_failures` → `max`. 순차 평가. 복잡도 O(후보 수 × 평가 비용).

### 4.10 `_safe_eval` (수정 1-6)

1. `v = float(evaluate(params))`.
2. `MemoryError` 는 다시 던진다 — 메모리 부족을 '나쁜 파라미터'로 기록하면 다음 시도가 또 죽는다.
3. 그 밖의 `Exception` 은 `failures.count += 1`, 첫 건이면 `repr(exc)` 를 저장하고 `exc_info=True`, 매 건 WARNING
   `"시도가 예외로 실패 → -inf 로 기록: params=…, …"`. −inf 반환.
4. 정상 반환이면 `v if isfinite(v) else −inf`.

남는 점:

- `KeyboardInterrupt`·`SystemExit` 는 `Exception` 이 아니라 그대로 전파된다(옳다).
- `float(evaluate(...))` 가 복소수를 받으면(`annualized_calmar` 의 음수 자산 거듭제곱) `TypeError` → 실패로 집계된다. 의미상 '나쁜 시도'에
  가깝지만 실패로 세어도 해는 없다.
- 예외 시도도 `n_trials` 에 들어가 DSR 시도 수를 늘린다. 실패한 조합은 실제로 '검정'되지 않았으므로 엄밀히는 N 에서 빼야 하지만,
  보수 쪽이라 문제 삼지 않는다.
- 비유한 정상 반환은 여전히 무로그다. 4.11 의 잔여 문제와 연결된다.

### 4.11 `_check_failures` (수정 1-6)

`count == 0` 통과, `count ≥ n_trials` 면 `RuntimeError`(첫 예외 문자열 포함), 그 사이면 WARNING 요약.
**판정이 예외 수만 본다.** 예외가 아닌 −inf/NaN(관측 60일 미만의 `annualized_sharpe` 등)이 섞여 있으면 "전부 실패"로 보지 않는다.
예: 23 시도 예외 + 1 시도 정상 −inf → `RuntimeError` 없음 → 모든 목적값이 −inf → `best` 는 첫 시도 → `walkforward.top_k_params` 가
`[best_params]` 를 돌려주고 그 임의 파라미터로 test 를 돈다. 예외가 하나도 없이 전부 −inf 인 경우도 같다. AUDIT 1-6 본문의 diff 는
`if not _has_finite(trials): raise` 였는데, 수정은 그보다 좁게 '전부 예외'만 막았고 `test_all_neg_inf_without_exception_keeps_old_behaviour`
가 이 동작을 고정한다. 정상 −inf 와 예외 −inf 를 구분해 센 것은 맞지만, "유한한 시도가 하나도 없으면 진행하지 않는다"는 마지막 방어가
빠졌다(규칙 §1).

### 4.12 `_bayesian`

1. `n_init = max(4, n_trials // 4)` 회는 랜덤(워밍업). 이후에도 유한값이 하나도 없으면 랜덤.
2. 그 밖은 `_propose_ei`.
3. 끝나면 `_check_failures` → `max`.

- 이미 평가한 파라미터를 다시 제안할 수 있다. 범주형 공간에서는 EI 최대 후보가 기존 관측점과 같을 수 있고, 그 점은 노이즈 1e-4 때문에
  분산이 거의 0 이라 EI 가 작지만, 256 후보가 전부 기존 점이면(조합 3개짜리 공간) 결국 기존 점이 뽑힌다(B-11: 24 시도 중 서로 다른
  조합 3개).
- `_propose_ei` 안의 예외(`np.linalg.solve`/`inv` 의 `LinAlgError`, 유한 목적값이 1개뿐일 때의 형상 문제 등)는 `_safe_eval` 밖이라 잡히지
  않고 walk-forward 전체를 멈춘다. 노이즈 항 덕분에 `k_xx` 는 양정치라 현실적으로 드물다.
- −inf 시도는 GP 학습에서 빠진다. 실패하는 영역을 벌하지 않으므로 GP 가 같은 영역을 반복 제안할 수 있다.
- 복잡도: 시도 i 마다 O(i³ + 256·i·d). 시도 수가 수십이라 무시할 만하다.

### 4.13 `_has_finite`

`any(isfinite(t.objective))`. O(n).

### 4.14 `_propose_ei`

```text
X_obs = encode(유한 시도),  y = 목적값
y_norm = (y − mean(y)) / std(y)        (std = 0 이면 0 벡터)
K      = RBF(X_obs, X_obs; ℓ=0.25) + 1e-4·I
α      = K⁻¹ y_norm,  K⁻¹ 은 inv 로 별도 계산
후보 256개 X_c,  k* = RBF(X_c, X_obs)
μ      = k* α
σ²     = clip(1 − diag(k* K⁻¹ k*ᵀ), 1e-12)        (사전 분산 1)
z      = (μ − max(y_norm)) / σ
EI     = σ · (z·Φ(z) + φ(z))
argmax EI 의 후보
```

- 최대화용 EI 의 표준식이다(탐색 여유 ξ = 0).
- `np.linalg.solve` 와 `np.linalg.inv` 를 둘 다 쓴다 — `inv` 는 수치적으로 덜 안정하지만 관측이 수십 개라 실해가 없다.
- `std(y) = 0`(목적값이 모두 같음)이면 μ = 0, `max(y_norm) = 0` 이라 EI 는 σ 가 큰 후보(기존 관측에서 먼 점)를 고른다 — 순수 탐색.
- 길이척도·노이즈 고정(하이퍼파라미터 학습 없음). 범주형 인덱스 거리 때문에 이웃 선택지끼리 상관이 생긴다.

### 4.15 `_rbf`

`exp(−½ · ‖a − b‖² / ℓ²)`. `(a[:, None] − b[None])` 브로드캐스트로 `len(a) × len(b) × d` 임시 배열을 만든다. 256 × 수십 × 몇 차원이라
메모리 문제는 없다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| High | `src/opt_portfolio/factor/optimize/search.py::_safe_eval` | 모든 예외를 로그 없이 −inf 로 삼키고, 전부 실패해도 임의 파라미터로 진행했다. 경고 로그·집계·`MemoryError` 전파·'전부 예외'면 `RuntimeError` 로 고쳤다 | A 1-6 — 수정됨(PR fix/audit-critical-high) |
| Medium | `src/opt_portfolio/factor/optimize/search.py::_check_failures` | 판정이 예외 수만 본다. 예외 + 정상 −inf 혼합, 또는 전부 정상 −inf 면 유한한 시도가 하나도 없어도 첫 시도를 best 로 돌려주고 walk-forward 가 그것으로 test 를 돈다. AUDIT diff 의 `_has_finite` 검사가 빠졌다 | 신규(A 1-6 잔여; `walkforward.py` 리뷰와 같은 건) |
| Medium | `src/opt_portfolio/factor/optimize/search.py::_bayesian` | 같은 파라미터 재제안·재평가(범주형 3값 공간에서 24 시도) — 시도 수만 부풀고 계산 낭비 | B-11 (미수정) |
| Low | `src/opt_portfolio/factor/optimize/search.py::search` · `grid_params` | grid 는 `n_trials` 를 무시하고 `grid_steps=4` 로 고정(walk-forward 가 넘기지 않음). CLI `--method grid --trials N` 의 N 은 효과가 없다. 격자 크기 상한 검사도 없다 | 신규 |
| Low | `src/opt_portfolio/factor/optimize/search.py::_bayesian` · `_propose_ei` | GP 제안 단계의 예외는 `_safe_eval` 밖이라 walk-forward 전체를 멈춘다. −inf 시도를 GP 에서 빼므로 실패 영역을 반복 제안할 수 있다 | 신규 |
| Low | `src/opt_portfolio/factor/optimize/search.py::search` | `n_trials=0`(random·bayesian)이면 `max([])` 의 의미 없는 `ValueError` | 신규 |
| Low | `src/opt_portfolio/factor/optimize/search.py::grid_params` | kind 를 검증하지 않고 float·int 외 전부를 cat 으로 취급 — 오타 kind 가 grid 에서만 엉뚱하게 해석된다. int 축 값이 `np.int64` | 신규 |

## 6. 테스트 커버리지

- `tests/factor/test_backtest_optimize.py::TestSearch` — 격자가 전 격자점을 열거, 베이지안이 최적점 근처로 모임, 실패 시도가 −inf 로 기록.
- `tests/factor/test_audit_fix_cli_search.py::TestSearchFailures` — 일부 실패는 경고 로그 + 유한 best, 전부 예외면 `RuntimeError`(첫 시도에서
  멈춤 확인), `MemoryError` 전파, 전부 정상 −inf/NaN 이면 옛 동작 유지·로그 없음(위 Medium 잔여를 고정). grid·random·bayesian 세 방법
  모두 매개변수화.
- `tests/factor/test_shipped_configs.py::TestShippedSpace` — 배포된 공간이 `sample_params` 로 샘플 가능하고 키를 파이프라인이 받는다.
- **공백**
  - `_propose_ei`·`_encode`·`_rbf` 직접 테스트 없음(EI 식 값, `std=0` 경로, 범주형 인코딩).
  - `grid_params` 의 int 축 중복 제거·`np.int64` 타입, 오타 kind 테스트 없음.
  - `n_trials=0` 테스트 없음.
  - 예외 + 정상 −inf 혼합(유한값 0개) 시나리오 테스트 없음 — 지금은 "옛 동작 유지"만 고정한다.
  - 베이지안 중복 제안 빈도(B-11) 측정 테스트 없음.
