# `src/opt_portfolio/factor/optimize/walkforward.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `fix/audit-critical-high`(커밋 `11fb6e1`, 감사 수정 1커밋). 이 파일과 관련 테스트는 지금 main `0f474bd` 와 내용이 같다
(`git diff 11fb6e1 0f474bd` 결과 없음). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다. 수정 브랜치가 해소한 항목은 "수정됨(PR fix/audit-critical-high)"으로
표시한다. 프로토콜과 승인 관문은 `docs/factor-system/05-math-spec.md` §5·§6 을 따른다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진(`factor/`)의 최적화 층. `CLAUDE.md` 가 "공식 성과 측정은 `optimize`(walk-forward)"라고 못박은
  바로 그 경로다. 폴드 분할 → 폴드별 train 탐색(`search`) → test 1회 평가 → OOS 이어 붙이기 → DSR 정산을 한다.
- **누가 import 하는가** (`grep -rn "optimize.walkforward\|run_walk_forward\|annualized_sharpe" src scripts`):
  - `src/opt_portfolio/factor/cli.py::cmd_optimize` — `OBJECTIVES`, `run_walk_forward`(지연 import). 결과의 `sharpe()`·
    `deflated_sharpe()`·`param_stability()` 를 출력하고 `--out` 이면 `oos_returns.to_json`.
  - `src/opt_portfolio/factor/pipeline.py` — `Evaluator` 타입 별칭.
  - `src/opt_portfolio/factor/report.py` — `WalkForwardResult`(관문 ①~③: `sharpe()`, `deflated_sharpe()`, `param_stability()`).
  - `scripts/update_readme_performance.py` — `annualized_sharpe` 등.
  - 테스트: `tests/factor/test_backtest_optimize.py`, `test_production.py`, `test_quant_math.py`, `test_ensemble.py`,
    `test_audit_fix_research.py`.
- **무엇을 import 하는가**: `inspect`, `logging`, `numpy`, `pandas`, `opt_portfolio.config.RISK_FREE_RATE`(격리 규칙 밖, 3-C),
  `factor.optimize.search.{Params, ParamSpace, SearchResult, search}`, `factor.research.overfitting.deflated_sharpe_ratio`.
- **import 시 부작용**: 모듈 로거 생성뿐. `opt_portfolio.config` 경유로 패키지 루트가 레거시 VAA 를 싣는다(B-10).

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `Evaluator` | 타입 별칭 | `Callable[..., pd.Series]` | `(params, start, end[, train_end=])` → 그 구간 일별 순수익률 |
| `Fold` | `@dataclass(frozen=True)` | `train_start, train_end, test_start, test_end` | 네 날짜 모두 포함 경계(평가기가 `>=`·`<=` 로 자른다). 달력 날짜이며 거래일이 아닐 수 있다 |
| `walk_forward_folds` | 함수 | `(calendar, *, min_train_years=5.0, test_months=12, embargo_days=21, train_window_years=None) -> list[Fold]` | 확장(기본) 또는 롤링 분할. `embargo_days` 는 **달력일**. 학습 연수는 `int()` 로 내림(A 1-20). 폴드가 없으면 `ValueError` |
| `WalkForwardResult` | `@dataclass` | `oos_returns, folds, params_per_fold, searches=[], objective_is_sharpe=True` | `oos_returns` 가 공식 성과(일별, 중복 날짜 제거·정렬됨) |
| `WalkForwardResult.n_trials_total` | 프로퍼티 | `-> int` | 전 폴드 `SearchResult.n_trials` 합. 예외로 실패한 시도·중복 시도도 센다 |
| `WalkForwardResult.deflated_sharpe` | 메서드 | `(ann=252) -> float` | DSR ∈ [0,1] 또는 NaN. 수익률에서 `RISK_FREE_RATE/ann` 를 뺀 초과수익 SR(수정 1-1). 목적함수가 Sharpe 면 시도 간 SR 분산을 `var(목적값)/ann` 로 실측 |
| `WalkForwardResult.sharpe` | 메서드 | `(ann=252, risk_free_rate=RISK_FREE_RATE) -> float` | `mean(r − rf/ann) / std(r, ddof=1) · √ann`, std ≤ 0 이면 NaN |
| `WalkForwardResult.param_stability` | 메서드 | `() -> pd.DataFrame` | 폴드 × 파라미터 표(폴드별 **최적값 하나** — 앙상블 구성원은 아님) |
| `annualized_sharpe` | 함수 | `(returns, ann=252, risk_free_rate=RISK_FREE_RATE) -> float` | 기본 목적함수. 관측 60 미만 또는 std = 0 이면 −inf |
| `annualized_calmar` | 함수 | `(returns, ann=252) -> float` | `CAGR / max(abs(MDD), 1e-4)`. 관측 60 미만이면 −inf |
| `OBJECTIVES` | dict | `{"sharpe": annualized_sharpe, "calmar": annualized_calmar}` | CLI `--objective` |
| `top_k_params` | 함수 | `(result: SearchResult, k=1) -> list[Params]` | 유한 목적값 상위 k 개. 유한값이 없으면 `[result.best_params]` |
| `run_walk_forward` | 함수 | `(evaluate, space, calendar, *, objective=annualized_sharpe, method="bayesian", n_trials_per_fold=24, min_train_years=5.0, test_months=12, embargo_days=21, train_window_years=None, ensemble_k=1, seed=0) -> WalkForwardResult` | 폴드마다 train 탐색, test 1회(또는 상위 k 평균). rf 규약: Sharpe·DSR 모두 `config.RISK_FREE_RATE`(연 5%) 초과수익. 비용은 평가기(엔진)가 이미 반영 |

## 3. 데이터 흐름

```text
calendar(거래일) ─► walk_forward_folds
    first_test = calendar[0] + int(min_train_years)년
    반복: test = [test_start, min(test_start + test_months, end)]
          train_end = test_start − embargo_days(달력일)
          train_start = calendar[0]                       (확장)
                      = max(calendar[0], train_end − int(train_window_years)년)   (롤링)
          test 가 60 달력일 미만이면 중단(남은 꼬리는 버림, 로그 없음)
    │
    ▼ 폴드 k
search(lambda p: objective(evaluate(p, train_start, train_end[, train_end])), space,
       method, n_trials_per_fold, seed = seed + k)
    │   → SearchResult(trials 전부, best)
    ▼
picked  = top_k_params(result, ensemble_k)          (유한값 없으면 best_params 하나)
members = [evaluate(p, test_start, test_end[, train_end]) for p in picked]
oos_k   = members[0] 또는 행별 평균(mean(axis=1))
logger.info("폴드 k/K 완료 … 최적 …, RSS …GB")
    │
    ▼
oos = concat(oos_k).sort_index(), 중복 날짜는 첫 값(앞 폴드) 유지
    │
    ▼
WalkForwardResult → sharpe() · deflated_sharpe() · param_stability()
```

**행이 줄어드는 지점(규칙 §1).**

- 폴드 경계: `test_end(k) == test_start(k+1)` 이므로 그날이 거래일이면 두 폴드에 모두 들어 있다. `keep="first"` 로 앞 폴드 값을
  남긴다. 로그는 없지만 정상 동작이다(뒤 폴드의 그날 값은 1-3 수정 후 어차피 편입 신호일이라 수익 0).
- 꼬리 절단: 마지막 test 가 60 달력일 미만이면 그 구간은 평가하지 않는다. 데이터 마지막 최대 59일이 OOS 에서 빠지고 아무 로그도
  없다. 2026-09-10 에서 멈춘 스토어(`CLAUDE.md` 데이터 환경)라면 폴드 시작 월일에 따라 이 꼬리가 생긴다.
- `annualized_sharpe`·`annualized_calmar`·`sharpe()` 는 `dropna()` 한다. 엔진 산출에는 NaN 이 없다.

**DSR 정산 흐름(수정 1-1 반영).**

```text
rf_d    = RISK_FREE_RATE / ann                         (0.05/252 ≈ 1.98e-4)
목적함수 Sharpe 면:
  objectives = 전 폴드 전 시도의 유한 목적값(연율화 초과수익 Sharpe)
  sr_var     = var(objectives, ddof=0) / ann           (일별 단위로 환산; 2개 미만이면 None)
DSR = deflated_sharpe_ratio(oos_returns, max(n_trials_total, 1), sr_var,
                            risk_free_rate_per_period = rf_d)
목적함수가 Sharpe 가 아니면: sr_var 없이(기본 (1 + SR²/2)/T) 같은 rf_d 로 계산
```

이제 SR(일별 초과수익)과 sr_var(초과수익 목적값에서 추정)가 같은 규약이다.

## 4. 심층 리뷰

### 4.1 모듈 독스트링

프로토콜 그림(train → embargo → test)과 "전체 표본 최적화 함수는 없다", "n_trials = 전 폴드 시도 합계"를 적는다. 코드와 일치한다.
"embargo ≥ 보유기간이어야 한다"는 문장은 4.3 의 단위 문제와 함께 읽어야 한다.

### 4.2 `_rss_gb`

`/proc/self/statm` 의 두 번째 필드(상주 페이지 수) × 4096 / 1024³. 리눅스가 아니면 NaN. **페이지 크기를 4096 으로 하드코딩**해
16K·64K 페이지 커널(ARM)에서 RSS 로그가 4~16배 작게 찍힌다(B-12, 미수정; `os.sysconf("SC_PAGE_SIZE")` 로 고칠 수 있다).
실행에는 영향이 없다. 비용 O(1).

### 4.3 `Fold` / `walk_forward_folds`

**단계.**

1. `start, end = calendar[0], calendar[-1]`(정렬 가정, 검사 없음).
2. `first_test = start + DateOffset(years=int(min_train_years))` — 소수 연수 절단(A 1-20, 미수정). CLI 는 `type=float` 로 받는다.
3. 루프: `test_end = min(test_start + test_months개월, end)`, `train_end = test_start − embargo_days일`.
   `train_end ≤ start` 이거나 test 가 60일 미만이면 `break`.
4. 롤링이면 `train_start = max(start, train_end − int(train_window_years)년)`(같은 절단).
5. 폴드가 없으면 `ValueError`.

**embargo 의 단위와 의미.** `embargo_days` 는 달력일이다(독스트링도 "거래일 아님"이라고 적는다). 그런데 같은 독스트링이 "월간이면
21일 이상"이라고 적고, `05-math-spec.md` §5 예시도 `embargo_days=21  # ≥ 보유기간` 이다. 월간 보유기간은 약 21 **거래일** ≈ 30 달력일,
E안의 분기 리밸런싱은 약 63 거래일이다. 21 달력일은 두 경우 모두 보유기간보다 짧다. 실제로는 train 평가가 `train_end` 까지 실현된
수익만 쓰는 백테스트라 순방향 수익 겹침이 목적함수로 새지 않고, 팩터 선택(`select_top_k`)의 IC 는 선택기 쪽에서 2개월 지연을 둔다
(AUDIT '오탐 방지 메모'). 그래서 지금 누수는 없지만, embargo 가 "보유기간 이상"이라는 문서의 계약은 코드가 지키지 않는다.

**경계 처리.** `test_start(k+1) = test_end(k)` 라 경계일이 겹친다(§3). 꼬리 60일 미만 절단은 무로그다(§5).

**복잡도.** O(폴드 수). 폴드 수 ≈ (데이터 연수 − 학습 연수) × 12 / test_months.

### 4.4 `WalkForwardResult`

- `n_trials_total`: 전 폴드 시도 수의 합. 베이지안이 같은 범주형 조합을 반복 평가해도(B-11) 각각 센다 — DSR 쪽으로는 보수적이다.
- `deflated_sharpe(ann)`:
  - `rf_per_period = RISK_FREE_RATE / ann` 를 `deflated_sharpe_ratio` 에 넘긴다(수정 1-1). `test_audit_fix_research.py::
    TestDeflatedSharpeExcessReturns` 가 두 분기(Sharpe 목적·비 Sharpe 목적)를 고정한다.
  - Sharpe 목적이면 `objectives = concat(각 search 의 유한 목적값)`, `sr_var = var(objectives)/ann`. 연율화 Sharpe 의 분산을 `ann` 으로
    나누면 일별 SR 분산이 된다(`SR_ann = SR_d·√ann`). 단위 변환이 맞다(`TestDeflatedSharpeUnits`).
  - **시도 간 분산의 추정 대상.** 이 분산은 서로 다른 train 구간(확장 윈도라 길이가 폴드마다 다름)의 IS Sharpe 를 한데 모은 것이다.
    폴드 간 수준 차이(시장 국면)가 분산에 섞여 SR₀ 를 키우므로 DSR 은 보수 쪽으로 기운다. 반대로 모든 목적값이 같으면(탐색 공간이
    사실상 한 점) `var = 0` → `expected_max_sharpe` 가 0 → 시도 수와 무관하게 디플레이션이 사라진다. 그 경우는 선택이 실제로
    없으므로 수학적으로는 맞지만, 경고가 없다.
  - `searches` 가 비면 `np.concatenate([])` 가 `ValueError` 다. `run_walk_forward` 는 폴드가 최소 1개라 도달하지 않는다.
  - OOS 는 앙상블(상위 k 평균)일 수 있는데 DSR 은 그 시계열을 "선택된 전략"으로 취급한다. 시도 수는 그대로 센다.
- `sharpe()`: std ≤ 0 이면 NaN. 빈 시리즈면 std 가 NaN 이라 비교가 거짓 → `mean/NaN` = NaN. 관측 수 하한이 없다(목적함수는 60).
- `param_stability()`: `params_per_fold`(폴드별 best 하나)를 표로. `ensemble_k > 1` 이면 실제로 test 를 돈 파라미터 집합과 다르다 —
  `report.py` 관문 ③(IQR/범위 ≤ 1/3)은 best 만 본다.

### 4.5 `annualized_sharpe`

```text
r = returns.dropna();  sd = std(r, ddof=1)
len(r) < 60 또는 sd == 0  → −inf
SR = mean(r − rf/ann) / sd · √ann
```

`05-math-spec.md` §5 의 프로젝트 전역 규약과 같다. `sd` 가 NaN(관측 1개)인 경우는 60 미만 조건이 먼저 잡는다. 엔진 산출의 앞쪽
대기일(수익 0)과 현금 구간도 관측에 포함되며 그 날들에도 rf 를 뺀다 — 현금의 실제 이자(rf)를 수익으로 넣지 않으므로 현금 구간이
길수록 Sharpe 가 불리해진다(현금 = 0% 가정과 rf 차감의 조합). 복잡도 O(T).

### 4.6 `annualized_calmar`

```text
equity = cumprod(1 + r);  years = len(r)/ann
cagr   = equity[-1]^(1/years) − 1
mdd    = min(equity / cummax(equity) − 1)
Calmar = cagr / max(abs(mdd), 1e-4)
```

- MDD 기준점이 원금 1.0 이 아니라 `1+r₀` 다(첫날 손실 누락). `taa/evaluate.py` 는 원금을 붙이도록 고쳤지만 여기는 그대로다.
  엔진 산출의 첫 1~2일은 대개 0 이라 실영향은 작다.
- `equity[-1] < 0`(하루 −100% 초과 손실 + 비용)이면 음수의 분수 거듭제곱이 Python `float` 에서 복소수가 되어 `float(...)` 가
  `TypeError` 를 낸다. 롱온리에서 사실상 불가능하고, 나더라도 수정된 `search._safe_eval` 이 경고와 함께 −inf 로 기록한다.
- `_MIN_DRAWDOWN = 1e-4` 하한은 낙폭 0 근처의 발산을 막는다(`TestCalmarObjective::test_no_drawdown_is_not_infinite`).
- Calmar 목적이면 `objective_is_sharpe=False` 라 DSR 이 기본 분산을 쓴다(4.4).

### 4.7 `OBJECTIVES`

두 항목. `objective is annualized_sharpe` 동일성 비교로 Sharpe 여부를 판정하므로, `functools.partial(annualized_sharpe, risk_free_rate=0)`
같은 래퍼는 Sharpe 가 아닌 것으로 분류되어 기본 분산 경로를 탄다(보수 쪽, 문제는 아니다).

### 4.8 `top_k_params`

유한 목적값 시도를 내림차순 정렬해 앞 k 개의 `params`. 동률은 `sorted` 가 안정 정렬이라 먼저 평가된 시도가 앞선다.
**유한값이 하나도 없으면 `[result.best_params]`** — 이는 첫 시도(모두 −inf 인 `max` 의 첫 원소)다. 수정 브랜치의 `search` 는 "모든 시도가
**예외로** 실패"할 때만 `RuntimeError` 를 던지므로, 예외 없이 전부 −inf/NaN 인 탐색(예: train 관측 60일 미만, 또는 일부 예외 + 나머지
−inf)은 여기로 와서 임의 파라미터로 test 를 돈다. `run_walk_forward` 는 그 뒤 "최적 …" 을 INFO 로 남긴다. `test_audit_fix_cli_search.py::
test_all_neg_inf_without_exception_keeps_old_behaviour` 가 이 동작을 의도적으로 고정한다(§5, 1-6 잔여).

### 4.9 `run_walk_forward`

1. `walk_forward_folds` 로 분할.
2. `wants_fold = "train_end" in inspect.signature(evaluate).parameters` — 평가기가 `train_end` 키워드를 이름으로 선언했을 때만 넘긴다.
   `**kwargs` 로만 받는 평가기나 `functools.partial` 래핑은 이름이 보이지 않아 `train_end` 를 못 받고, pipeline 의 evaluator 처럼
   `train_end or start` 로 폴백하면 **test 평가에서 팩터 선택 기준이 test 시작일**이 된다(선택기는 자체 지연을 두지만 의도와 다르다).
   지금 유일한 평가기(`FactorPipeline.evaluator`)는 이름으로 선언하므로 잠복이다.
3. 폴드 루프:
   - `search(lambda p: objective(call(p, train_start, train_end, train_end)), space, method, n_trials, seed=seed+k)`. 람다가 루프 변수
     `fold` 를 닫지만 `search` 가 즉시 소비하므로 안전하다(`noqa: B023` 주석). grid 면 `n_trials_per_fold` 는 무시되고 격자 4단계가
     쓰인다(`search` 리뷰 참고).
   - `searches`·`chosen`(best) 기록.
   - `picked = top_k_params(result, ensemble_k)`, `members = [call(p, test_start, test_end, train_end)]`.
   - 앙상블: `pd.concat(members, axis=1).mean(axis=1)` — 일별로 k 개 전략 수익을 평균한 것은 "매일 k 슬리브를 균등으로 재조정"한
     포트폴리오와 같다. 슬리브 간 재조정 비용은 넣지 않는다(작다).
   - 폴드 진행 로그(test 구간, best, RSS).
4. OOS 이어 붙이기와 중복 제거, `objective_is_sharpe = objective is annualized_sharpe`.

**폴드 경계의 엔진 거동(1-3 수정 후).** 각 test 평가는 빈 보유에서 출발해 `span[0]` 신호 → `span[1]` 체결이다. 이어 붙인 OOS 에서는
폴드마다 체결일 하루가 0 수익이고 편도 전량 매수 비용이 붙는다(`engine.py` 리뷰 4.6). 1-3 이전의 약 7주 현금 구간은 없어졌다.

**실패 모드.** `search` 의 `RuntimeError`(전 시도 예외)·`MemoryError` 는 그대로 전파되어 전체 실행이 멈춘다(의도). 평가기의 test 호출
예외는 잡지 않는다.

**복잡도·메모리.** 시간 ≈ Σ_k (시도 수 × train 백테스트 + k × test 백테스트). 확장 윈도라 train 길이가 폴드마다 자라 O(폴드²)
(AUDIT '동시성 메모'). 같은 파라미터를 같은 구간에서 다시 평가하는 베이지안 중복(B-11)을 메모하지 않는다. 메모리는 OOS 조각과
`SearchResult` 들뿐이고 무거운 것은 평가기(파이프라인 패널)다. `CLAUDE.md` §6 에 따라 병렬로 돌리지 않는다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Critical | `src/opt_portfolio/factor/optimize/walkforward.py::WalkForwardResult.deflated_sharpe` | DSR 이 원시 수익률 SR 로 계산되어 sr_var(초과수익 목적값)와 규약이 섞였다. 두 분기 모두 `risk_free_rate_per_period=RISK_FREE_RATE/ann` 을 넘기도록 고쳤다 | A 1-1 — 수정됨(PR fix/audit-critical-high) |
| Medium | `src/opt_portfolio/factor/optimize/walkforward.py::top_k_params` · `run_walk_forward` | 예외 없이 전 시도가 −inf/NaN 이면(관측 부족, 또는 일부 예외 + 나머지 −inf) 첫 시도를 "최적"으로 test 를 돌리고 INFO 성공 로그를 남긴다. 수정은 '전부 예외'만 막았고 테스트가 이 잔여 동작을 고정한다 | 신규(A 1-6 잔여) |
| Low | `src/opt_portfolio/factor/optimize/walkforward.py::walk_forward_folds` | `int(min_train_years)`·`int(train_window_years)` 소수 절단 | A 1-20 (미수정) |
| Medium | `src/opt_portfolio/factor/optimize/walkforward.py::run_walk_forward` | 베이지안이 같은 파라미터를 같은 구간에서 재평가 — 메모 없음 | B-11 (미수정) |
| Low | `src/opt_portfolio/factor/optimize/walkforward.py::_rss_gb` | 페이지 크기 4096 하드코딩 | B-12 (미수정) |
| Medium | `src/opt_portfolio/factor/optimize/walkforward.py` (import) | `opt_portfolio.config.RISK_FREE_RATE` import — 격리 규칙 밖 | 3-C (미수정) |
| Low | `src/opt_portfolio/factor/optimize/walkforward.py::walk_forward_folds` | 마지막 test 가 60 달력일 미만이면 그 꼬리를 OOS 에서 조용히 버린다(최대 59일, 로그 없음 — 규칙 §1) | 신규 |
| Low | `src/opt_portfolio/factor/optimize/walkforward.py::walk_forward_folds` (독스트링) · `05-math-spec.md` §5 | embargo 는 달력일인데 "월간이면 21일 이상", "≥ 보유기간"이라 적는다. 21 달력일은 월간(≈30일)·분기(≈91일) 보유기간보다 짧다. 지금 누수는 없지만 문서 계약과 코드가 다르다 | 신규 |
| Low | `src/opt_portfolio/factor/optimize/walkforward.py::run_walk_forward` | `train_end` 전달 여부를 시그니처의 이름으로만 판정 — `**kwargs`·`partial` 평가기는 못 받아 선택 기준일이 test 시작으로 폴백(잠복) | 신규 |
| Low | `src/opt_portfolio/factor/optimize/walkforward.py::WalkForwardResult.deflated_sharpe` | 목적값이 전부 같으면 `sr_var=0` → SR₀=0 으로 디플레이션이 사라지는데 경고가 없다. 반대로 폴드 간 수준 차이가 분산에 섞여 평소엔 보수 쪽 | 신규 |
| Low | `src/opt_portfolio/factor/optimize/walkforward.py::annualized_calmar` | MDD 기준점이 원금 1.0 이 아니라 `1+r₀`(TAA 와 규약 불일치), 최종 자산 음수면 복소수 → `TypeError` | 신규 |
| Low | `src/opt_portfolio/factor/optimize/walkforward.py::WalkForwardResult.param_stability` | `ensemble_k > 1` 이면 표가 실제로 test 를 돈 파라미터 집합이 아니라 폴드별 best 만 보여 준다(관문 ③ 판정 대상과 OOS 의 불일치) | 신규 |

## 6. 테스트 커버리지

- `tests/factor/test_backtest_optimize.py::TestWalkForward` — 폴드가 겹치지 않고 embargo 를 지킴, 합성 평가기에서 참 파라미터 복원.
  `TestTrainWindow` — 확장 윈도가 자람, 롤링이 미끄러짐, test 가 항상 train 뒤.
- `tests/factor/test_production.py::TestPipelineE2E::test_walk_forward_integration` — 합성 스토어 + 실제 evaluator 통합.
- `tests/factor/test_quant_math.py::TestSharpeConvention` — `annualized_sharpe` 가 rf 를 뺌, 기본값이 프로젝트 상수, `stats()` 와 일치.
  `TestCalmarObjective` — 깊은 낙폭이 낮은 점수, 낙폭 0 이 무한대 아님, 짧은 표본 −inf. `TestDeflatedSharpeUnits` — 연율화 목적값을
  일별 분산으로 변환, 단위 오류로 0 에 짜부라지지 않음.
- `tests/factor/test_audit_fix_research.py::TestDeflatedSharpeExcessReturns` — rf=0 이면 이전 호출과 동일, rf 는 수익률의 평행이동,
  양의 rf 는 DSR 을 엄격히 낮춤, walk-forward DSR 이 두 분기 모두 초과수익을 씀(1-1 수정 고정).
- `tests/factor/test_ensemble.py::TestTopKParams`·`TestEnsembleEffect` — 상위 k 순서, k 초과 안전, 비유한 제외, 빈 탐색이면 best,
  평균이 분산을 줄임, 인덱스 보존.
- `tests/factor/test_audit_fix_cli_search.py::TestSearchFailures` — 전 시도 예외면 `RuntimeError`(간접적으로 walk-forward 중단),
  전부 −inf 면 옛 동작 유지(위 Medium 잔여를 고정).
- **공백**
  - `_rss_gb` 테스트 없음.
  - `ensemble_k > 1` 경로로 `run_walk_forward` 전체를 도는 테스트 없음(평균 OOS·`param_stability` 와의 관계).
  - 소수 학습 연수 절단(A 1-20), 꼬리 60일 미만 절단, 경계일 중복 제거(`keep="first"`)를 직접 확인하는 테스트 없음.
  - `wants_fold` 판정(이름 없는 `**kwargs` 평가기) 테스트 없음.
  - 목적값 분산 0 일 때 DSR(디플레이션 소실) 테스트 없음.
  - 폴드 경계에서 OOS 이어 붙이기의 현금일·재매수 비용(1-3 잔여)을 재는 테스트 없음.
