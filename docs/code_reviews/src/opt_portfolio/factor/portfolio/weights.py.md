# `src/opt_portfolio/factor/portfolio/weights.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진의 포트폴리오 층. 선정된 종목(보통 20~30개)에 비중을 매긴다. 스킴 7종(`equal`·`value`·
  `inverse_vol`·`risk_parity`·`hrp`·`mvo`·`black_litterman`)과 두 가지 상한(종목 `max_weight`, 섹터
  `max_sector_weight`)을 담는다. `docs/factor-system/05-math-spec.md` §4 의 구현체다.
- **누가 import 하는가** (`grep -rn "portfolio.weights" src scripts tests`):
  - `src/opt_portfolio/factor/backtest/engine.py` — `compute_weights`, `cap_sector_weights`(`_weights_for` 안).
  - `src/opt_portfolio/factor/holdings.py` — `compute_weights`(`current_holdings`). 섹터 상한은 쓰지 않는다(A 1-7 b).
  - 테스트: `tests/factor/test_quant_math.py`(`TestWeights`·`TestValueWeighting`), `tests/factor/test_sector_cap.py`.
- **무엇을 import 하는가**: `numpy`, `pandas`, `scipy.optimize`(SLSQP·L-BFGS-B), 함수 안 지연 import 로
  `scipy.cluster.hierarchy`·`scipy.spatial.distance.squareform`(HRP), 그리고
  `opt_portfolio.factor.portfolio.covariance`(`ledoit_wolf_cc`, `nearest_psd`).
- **상수**: `DEFAULT_IR_SCALE = 0.03`(z 1 단위당 연 초과수익), `DEFAULT_TAU = 0.05`(BL 사전 불확실성),
  `DEFAULT_RISK_AVERSION = 2.5`(시장 위험회피계수). 엔진의 `BacktestConfig.ir_scale = 0.03` 은 이 상수를 참조하지 않고
  같은 숫자를 다시 적는다.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `cap_and_normalize` | 함수 | `(w: pd.Series, max_weight: float) -> pd.Series` | 음수를 0 으로 자르고 합 1 로 맞춘 뒤 water-filling 으로 각 원소 ≤ `max_weight`. `len(w)·max_weight < 1` 이면 균등 1/n 을 돌려준다(이때 1/n > `max_weight` — 상한 위반). 빈 입력이면 `ZeroDivisionError`. 입력은 바꾸지 않는다. NaN 원소는 그대로 남는다 |
| `equal_weight` | 함수 | `(names: pd.Index) -> pd.Series` | 1/n. 빈 인덱스면 `ZeroDivisionError` |
| `value_weight` | 함수 | `(names: pd.Index, market_caps: pd.Series \| None) -> pd.Series` | 시총 비례. 시총 ≤ 0·결측은 관측 시총의 중앙값으로 채운다. 전부 결측·`None` 이면 균등. 합 1 |
| `inverse_vol` | 함수 | `(returns: pd.DataFrame) -> pd.Series` | w ∝ 1/σ(ddof=1). σ = 0 인 자산은 다른 자산 1/σ 의 평균을 받는다. 전부 σ = 0 이면 전부 NaN |
| `risk_parity` | 함수 | `(returns: pd.DataFrame) -> pd.Series` | Spinu 볼록 정식화로 위험기여도 균등. 합 1, 전부 양수. 공분산은 LW 수축 + PSD 보정 |
| `hrp` | 함수 | `(returns: pd.DataFrame) -> pd.Series` | López de Prado HRP. 합 1, 비음수, 입력 컬럼 순서로 재정렬 |
| `mvo` | 함수 | `(returns, scores, *, max_weight=0.10, risk_aversion=2.5, ir_scale=0.03) -> pd.Series` | `max μᵀw − (δ/2) wᵀΣw`, `Σw = 1`, `0 ≤ w ≤ max(max_weight, 1/n)`. μ = 횡단면 z(scores) × ir_scale(연율), Σ = LW × 252 |
| `black_litterman` | 함수 | `(returns, scores, *, market_caps=None, max_weight=0.10, risk_aversion=2.5, tau=0.05, ir_scale=0.03, view_confidence=0.5) -> pd.Series` | `μ_post = π + τΣ(τΣ+Ω)⁻¹(Q−π)`, P = I, Q = π + ir_scale·z, Ω = diag(τΣ)/c. 그 μ_post 로 `mvo` 와 같은 문제를 푼다 |
| `WeightFn` | 타입 별칭 | `Callable[..., pd.Series]` | 정의 외 참조 0 |
| `SCHEMES` | frozenset | 7개 스킴 이름 | `compute_weights` 의 화이트리스트 |
| `compute_weights` | 함수 | `(scheme, returns, scores, *, max_weight=0.10, market_caps=None, **kwargs: float) -> pd.Series` | 스킴 디스패치 후 **항상** `cap_and_normalize(w, max_weight)`. 알 수 없는 스킴은 `ValueError`. `kwargs` 는 `mvo`/`black_litterman` 에만 전달되고 다른 스킴에서는 조용히 무시된다. 출력 인덱스 = `returns.columns`. 합 1·유한성 사후 검사는 없다 |
| `cap_sector_weights` | 함수 | `(weights: pd.Series, sectors: pd.Series, max_sector_weight: float) -> pd.Series` | 섹터 합 ≤ 상한이 되게 초과 섹터를 비례 축소하고 잉여를 나머지 종목에 비례 배분. 섹터 미상 종목은 각자 독립 버킷. `상한 ≥ 1` 이나 빈 입력은 입력 객체 그대로, 실행 불가(`섹터 수 × 상한 < 1`)면 원본 그대로. **종목 상한 `max_weight` 는 다시 지키지 않는다** |

## 3. 데이터 흐름

```text
engine._weights_for(selected, rets, market_caps, date, config, sectors)
   window = rets.loc[:date, names].tail(cov_window)                 (≤252 × n, 일별 단순수익률)
   scheme = config.weighting;  window.dropna(how="any") 가 60행 미만이면 scheme = "equal" (value 포함)
   caps   = market_caps.loc[date, names ∩ columns]  (date 가 mcap 인덱스에 없으면 None → value 는 균등)
   compute_weights(scheme, window.dropna(how="any"), selected, max_weight, caps, ir_scale?, view_confidence?)
      ├─ equal / value / inverse_vol                     → w (n)
      ├─ risk_parity / hrp / mvo / black_litterman
      │     _prep_cov: ledoit_wolf_cc → nearest_psd       (n × n, 일별)
      │     mvo·BL 은 × 252                                (연율)
      │     scipy 최적화 → w
      └─ cap_and_normalize(w, max_weight)                 → 합 1, ≤ max_weight (실행 가능할 때만)
   .reindex(names).fillna(1/n if equal else 0.0)           (NaN 비중 → 0: 합 < 1 가능)
   if max_sector_weight < 1 and sectors: cap_sector_weights(...)   → 섹터 ≤ 상한, 종목 상한은 재검사 안 함
   → new_w (n) → turnover·비용·_drift_segment
```

- **단위**: 비중은 무차원(합 1 = 100% 투자). μ 와 Σ 는 연율, `risk_aversion` 은 연율 기준 계수다. `risk_parity`·`hrp`·
  `inverse_vol` 은 일별 공분산을 쓰지만 결과가 척도 불변이라 상관없다.
- **NaN**: 공분산 스킴은 LW 가 NaN 행을 버린다. 분산 0 자산이 있으면 공분산 전체가 NaN 이 되고 `nearest_psd` 의
  `eigh` 에서 예외가 난다(A 1-10). 비중에 NaN 이 남는 경로(`inverse_vol` 전부 σ=0, 부분 NaN 을 받은
  `cap_and_normalize`)는 엔진의 `fillna(0.0)` 이 0 으로 바꿔 **비중 합이 1 보다 작아진다** — 빠진 몫은 조용히 현금이 된다.
- **look-ahead**: 창은 신호일 t 종가까지(`rets.loc[:date]`), 체결은 t+1 이다. 시총은 `market_caps.loc[date]`(신호일)라
  미래 정보가 없다. holdings 는 시총에 `mcap.iloc[-1]`(데이터 마지막 행)을 넘겨 과거 `--as-of` 재현 시 미래 시총을
  쓴다(A 1-7 e) — 이 모듈 밖의 결함이다.
- **조용히 줄거나 꺼지는 지점**: (1) 관측 부족 시 스킴이 `equal` 로 바뀐다(엔진, 로그 없음). (2) `cap_and_normalize`
  의 실행 불가 폴백(상한 위반, 로그 없음). (3) `cap_sector_weights` 의 실행 불가 원본 반환(로그 없음). (4) 최적화기
  미수렴 무시(A 1-11).

## 4. 심층 리뷰

### 4.1 `cap_and_normalize`

**알고리즘(water-filling)**

```text
if n·c < 1: return 1/n                           (실행 불가 → 균등, c 위반)
w ← max(w, 0);  w ← w / Σw  (Σw ≤ 0 이면 1/n)
반복 최대 64회:
   over = {i : w_i > c + 1e-12};  없으면 종료
   excess = Σ_{over} (w_i − c);  w_over ← c
   free = {i ∉ over : w_i > 0};  없으면 종료
   w_free ← w_free + excess · w_free / Σ w_free    (비례 배분)
return w / Σw
```

- 같은 반복 안에서는 방금 잘린 종목이 `over` 라 free 에서 빠진다. 그러나 다음 반복에서는 그 종목이 정확히 c 라
  `w > c + 1e-12` 가 거짓이므로 `over` 가 아니고, `w > 0` 이라 **free 에 포함된다.** 표준 water-filling 은 한 번 상한에
  고정된 종목을 이후 배분에서 영구히 제외하지만, 여기서는 잉여가 고정 종목에도 비례로 돌아가 c 를 다시 넘고 다음
  반복에서 또 잘린다.
- 그래서 수렴이 유한 단계가 아니라 **기하급수적**이다. 매 반복 남는 초과분의 비율은 대략 "free 질량 중 고정 종목의
  몫"이다. 예: (0.5, 0.3, 0.2), c = 0.34 → 1회 후 (0.34, 0.396, 0.264) → 2회 후 (0.3715, 0.34, 0.2885) → … 로
  (0.34, 0.34, 0.32) 에 점근한다. 고정 종목 몫이 0.93 쯤 되는 극단(실행 가능 경계 근처, `n·c` ≈ 1)에서는
  0.93⁶⁴ ≈ 0.01 이라 64회 뒤에도 초과분이 처음의 1% 안팎 남아 상한을 미세하게 넘는다. 현 설정(`strategy_lean_vw.json` n=30·c=0.12,
  E안 equal)은 여유가 커서 사실상 무해하다.
- 재배분은 합을 보존하므로 마지막 `w / Σw` 는 Σw ≈ 1 이라 거의 아무것도 바꾸지 않는다.

**엣지 케이스**
- 실행 불가(`n·c < 1`): 1/n > c 인 균등을 돌려준다. E안(`max_weight=0.06`)은 n ≥ 17 이면 실행 가능하지만, 유니버스가
  얇아 후보가 16종목 이하로 줄면 각 1/16 = 6.25% 로 상한을 조용히 넘는다. 경고가 없다.
- NaN 원소: `clip` 이 NaN 을 유지하고, `sum` 은 NaN 을 건너뛰며, `over`·`free` 비교가 NaN 에서 거짓이라 NaN 이 끝까지
  남는다(main 체크아웃 untracked 테스트 `test_nan_weight_does_not_survive` 가 xfail 로 기록).
- 전부 0 또는 음수: `Σw ≤ 0` → 균등.
- 단일 원소: `1·c < 1` 이면 균등(=1.0), 아니면 1.0.
- 빈 입력: `0·c < 1` → `1.0 / 0` → `ZeroDivisionError`.

**복잡도**: O(64·n).

### 4.2 `_prep_cov`

`ledoit_wolf_cc(returns)` 의 공분산만 받아 `nearest_psd` 로 보정한다. δ 는 버린다(로그도 없다). 관측 부족
(`T < 2` 또는 `n < 2`)이면 `ValueError` 가 그대로 올라간다. 즉 선정 종목이 1개면 공분산 스킴 4종은 전부 예외다.

### 4.3 `equal_weight`

`1/len(names)`. 빈 인덱스는 `ZeroDivisionError`.

### 4.4 `value_weight`

```text
caps = to_numeric(market_caps.reindex(names), errors="coerce");  caps ≤ 0 → NaN
관측 0 개 → 균등;  아니면 NaN → median(관측);  w = caps / Σcaps
```

- 결측 시총을 중앙값으로 채우는 것은 "조용히 0 을 주면 그 종목이 사라진다"는 독스트링 근거에 따른 의도된 선택이다.
- 단위는 상관없다(비율). 시총 패널은 DAILY `marketcap` 을 백만 → 달러로 환산한 값이다(감사 "오탐 방지 메모").
- 엔진은 관측 60행 미만이면 `value` 도 `equal` 로 바꾼다. 시총 가중은 수익률 창이 필요 없는데도 그렇다
  (A 1-7 d 가 holdings 와의 차이로 언급).

### 4.5 `inverse_vol`

- σ_i = std(ddof=1). σ = 0 → `where(vol > 0)` 로 NaN → 1/σ NaN → 다른 자산 1/σ 의 평균으로 채움 → 정규화.
- 전부 σ = 0 이면 평균도 NaN → 전부 NaN(untracked 테스트 `test_all_zero_vol_gives_valid_weights` 가 xfail 로 기록).
  엔진에서는 `fillna(0.0)` 로 비중 합 0, 즉 그 세그먼트 전량 현금이 된다. 60일 이상 전 종목 무변동은 현실성이 낮다.
- 상관을 무시하므로 같은 섹터 저변동 종목 묶음에 위험이 집중될 수 있다(모듈 독스트링이 인정).

### 4.6 `risk_parity`

**정식화**(Spinu 2013): `min_w f(w) = ½ wᵀΣw − Σ_i b_i ln w_i`, `b_i = 1/n`, `w > 0`.
`∇f = Σw − b/w = 0` ⇒ `w_i (Σw)_i = b_i` ⇒ 위험기여도 `RC_i = w_i(Σw)_i` 가 모두 같다. f 는 볼록(이차 + 음의 로그)이라
해가 유일하다. 최적 w 의 크기는 `√(b/σ²)` 규모(일별 σ² ≈ 4e-4, n=20 이면 w_i ≈ 10)로 x0 = 1/n 에서 멀지만,
결과를 `res.x / Σ res.x` 로 정규화하므로 척도는 상관없다.

- 해법: L-BFGS-B, 하한 1e-9, 해석적 그래디언트. 기본 수렴 기준(factr 1e7)은 목적함수 규모가 작을 때 이르게
  멈출 수 있다. `res.success` 를 확인하지 않는다(A 1-11).
- 이후 `compute_weights` 의 `cap_and_normalize` 가 상한을 적용하면 RC 균등이 깨진다. 상한이 걸리면 결과는 더 이상
  위험 균등이 아니다(의도된 우선순위: 상한 > RC).
- 복잡도: 반복당 O(n²), 반복 수는 보통 수십.

### 4.7 `hrp`

**알고리즘**

```text
① Σ̂ = _prep_cov(returns);  ρ = Σ̂ / (σσᵀ);  d_ij = √(clip((1 − ρ_ij)/2, 0, 1)),  d_ii = 0
② link = linkage(squareform(d), "single");  order = leaves_list(link)       (준대각화 순서)
③ 재귀 이분할 (리스트를 반으로 자름):
     clusters = [전체];  w = 1
     while clusters:
        c = pop(0);  |c| ≤ 1 이면 건너뜀
        L, R = c 의 앞 절반, 뒤 절반
        V(X) = ivpᵀ Σ_X ivp,  ivp ∝ 1/diag(Σ_X)                  (클러스터 분산, 역분산 가중)
        α = 1 − V(L)/(V(L)+V(R));  w_L *= α;  w_R *= 1 − α
        clusters += [L, R]
④ w / Σw 를 원래 컬럼 순서로 reindex
```

- López de Prado(2016) 원 코드와 비교: 이분할을 **덴드로그램 분기**가 아니라 **잎 순서의 절반**으로 하는 것은
  원 논문과 같다. 다만 원 코드는 정사각 거리행렬 d 를 `linkage` 에 그대로 넘겨 scipy 가 각 행을 관측 벡터로 보고
  "거리의 거리" d̃_ij = ‖d_·i − d_·j‖ 를 쓰게 된다. 이 구현은 `squareform(d)` 로 d 자체를 쓴다. PyPortfolioOpt 등도
  이 방식을 쓰며 결함은 아니지만 원 논문 수치와는 다를 수 있다.
- 단일연결은 사슬 효과(chaining)가 있어 클러스터가 길게 이어질 수 있다. 원 논문 선택 그대로다.
- `ρ` 는 LW 수축 공분산에서 다시 계산하므로 원 표본 상관보다 r̄ 쪽으로 수축되어 있다.
- **엣지 케이스**: 분산 0 자산 → `_prep_cov` 단계에서 이미 NaN/예외(A 1-10). 그 단계를 통과하더라도 `_cluster_var` 의
  `1/diag` 가 inf 가 된다. 두 자산이면 한 번 이분할해 역분산 가중과 같은 결과다. 완전 상관(ρ=1)이면 d = 0 이라
  같은 높이에서 병합된다(문제없음).
- 복잡도: linkage O(n²), 이분할 O(n log n) 번의 부분 이차형식 → O(n² log n). `clusters.pop(0)` 는 O(len) 이지만 n ≤ 100.

### 4.8 `mvo`

- μ = `_scores_to_mu(scores, names, ir_scale)`: 선정 종목 안에서의 횡단면 z × 0.03(연). 선정 종목은 상위 N 이라
  z 분포가 잘린(truncated) 분포다 — 상위 N 안에서의 상대 순서만 μ 에 들어간다.
- Σ = LW × 252. `_solve_mvo` 로 위임.

### 4.9 `black_litterman`

**수식**(P = I, n 개 절대 견해):

```text
w_mkt = caps/Σcaps   (결측 0, 합 0 이면 균등; caps None 이면 균등)
π     = δ Σ w_mkt                          (역최적화 균형 수익, 연율)
z     = 횡단면 z(scores)                    (_scores_to_mu(scale=1))
Q     = π + ir_scale · z                   ⇒ Q − π = ir_scale · z  (π 가 상쇄된다)
Ω     = diag(τΣ) / max(c, 1e-6)
μ_post = π + τΣ (τΣ + Ω)⁻¹ (Q − π)  =  π + τΣ (τΣ + Ω)⁻¹ ir_scale·z
```

- 표준 BL 사후평균 `π + τΣPᵀ(PτΣPᵀ + Ω)⁻¹(Q − Pπ)` 에 P = I 를 넣은 것과 같다. Ω 를 `diag(PτΣPᵀ)` 비례로 두는 것은
  He-Litterman 관례다.
- 극한: c → 0 이면 Ω → ∞, μ_post → π. 이때 MVO 의 비제약 해는 `Σ⁻¹π/δ = w_mkt` 이고 Σw_mkt = 1 이므로 제약을 만족해
  해가 w_mkt 다(상한에 안 걸리면). c → ∞ 면 μ_post → Q. 독스트링 설명과 일치한다.
- `np.linalg.solve(τΣ + Ω, ·)`: τΣ 가 PSD(nearest_psd 로 최소 고유값 ≥ 1e-10·252·τ)이고 Ω 가 양의 대각이면 양정치라
  해가 있다. 분산 0 자산은 그 전에 실패한다.
- **"시장"은 선정 종목뿐이다**: w_mkt 는 상위 N 종목의 시총 비중이다. 진짜 시장 포트폴리오가 아니라 선정 집합의
  시총가중이 사전분포다. 의도로 보이지만 독스트링의 "시장 포트폴리오로 수렴"은 "선정 종목의 시총가중으로 수렴"이 정확하다.
- 시총 결측 처리: 여기서는 0 으로 채운다. `value_weight` 는 중앙값으로 채운다. 같은 시총 입력을 두 스킴이 다르게 다룬다.
- `market_caps` 에 `to_numeric` 을 하지 않는다. 문자열 시총이면 `w_mkt.sum()` 에서 실패한다(`value_weight` 는 강제 변환).
- 복잡도: `solve` O(n³), SLSQP 반복당 O(n²~n³).

### 4.10 `_scores_to_mu`

`s = scores.reindex(names)`; `z = (s − mean)/std(ddof=0)`(std = 0 또는 NaN 이면 0 벡터); `fillna(0) × scale`.
점수 결측 종목은 중립(μ = 0)이 된다. 상위 N 종목만 들어오므로 z 는 "선정 집합 안 상대 위치"다.
`s.std(ddof=0)` 를 두 번 계산한다(사소).

### 4.11 `_solve_mvo`

```text
cap = max(max_weight, 1/n)        (1/n 미만 상한은 실행 불가 → 1/n 으로 올림 = 강제 균등)
min_w  −μᵀw + ½δ wᵀΣw     s.t.  Σw = 1,  0 ≤ w ≤ cap
SLSQP, x0 = 1/n, 해석적 그래디언트, maxiter 500, ftol 1e-10
w = clip(res.x, 0) → cap_and_normalize(w, cap)
```

- 볼록 이차계획이라 전역해가 하나다(Σ PSD). SLSQP 는 이 규모(n ≤ 100)에서 충분하다.
- `res.success` 미확인(A 1-11): 반복 한도·`Positive directional derivative` 종료 시 중간 해를 정규화해 쓴다.
- `res.x` 에 NaN 이 섞이면(공분산 NaN) `cap_and_normalize` 가 NaN 을 유지한다. 전부 NaN 이면 `Σ = 0` 분기로 균등이 된다
  — 실패가 조용히 1/n 으로 바뀐다.
- 이후 `compute_weights` 가 `cap_and_normalize(w, max_weight)` 를 한 번 더 한다. `max_weight < 1/n` 이면 거기서 균등으로
  폴백하므로 두 단계가 일관된다.

### 4.12 `compute_weights`

- 스킴 화이트리스트 검사 → 디스패치 → 공통 `cap_and_normalize`. 설계 의도(스킴 자체가 범주형 PO 파라미터)는
  `configs/space_full.json` 의 `weighting` 6종 탐색으로 실현된다.
- `**kwargs` 는 `mvo`/`black_litterman` 에만 전달된다. `hrp` 에 `view_confidence` 를 넘겨도 조용히 무시된다.
  알 수 없는 키를 `mvo` 에 넘기면 `TypeError` 다(비대칭).
- 사후조건 검사 없음: 출력이 유한한지, 합이 1 인지, 상한을 지키는지 확인하지 않는다. 엔진은 결과를 `fillna(0)`
  해서 NaN 을 현금으로 바꾼다. 규칙 §1 관점에서 조용한 실패 경로다.

### 4.13 `cap_sector_weights`

**알고리즘**

```text
label_i = sector_i (미상이면 ticker 자체 → 독립 버킷)
if 고유 라벨 수 · S < 1: return 원본           (실행 불가 — 로그 없음)
w ← max(w,0)/Σ
반복 최대 64회:
   T_g = Σ_{i∈g} w_i;  over_i = T_{g(i)} > S + 1e-12;  없으면 종료
   w_i ← w_i · S / T_{g(i)}   (over 섹터 비례 축소: 섹터 합 = S, 섹터 안 상대 비중 유지)
   slack = 1 − Σw;  free = ¬over ∧ w > 0
   slack ≤ 1e-12 또는 free 없음 → 종료
   w_free ← w_free + slack · w_free / Σ w_free
return w / Σw
```

- **종목 상한을 다시 지키지 않는다**: 잉여를 free 종목에 비례로 더하므로, 이미 `max_weight` 에 걸려 있던 종목(MVO/BL
  결과에서 흔하다)이나 균등 비중 종목이 `max_weight` 를 넘는다. 예: `configs/strategy_quantus_sectorcap.json`
  (equal, n=20, `max_weight=0.06`, `max_sector_weight=0.25`)에서 Technology 가 8종목(40%)이면 25% 로 줄이고 남는
  15% 를 나머지 12종목에 나눠 각 5% → 6.25% 가 된다. 이 경우 두 제약은 동시에 만족할 수 없지만(12 × 6% + 25% = 97%)
  코드는 어느 쪽을 깼는지 알리지 않는다. 동시 만족이 가능한 경우에도(MVO 의 상한 종목) 종목 상한이 깨진다.
- **비중 0 종목만 남으면 섹터 상한이 풀린다**: free 는 `w > 0` 을 요구한다. 초과하지 않은 섹터의 종목이 전부 비중 0 이면
  (MVO/BL 이 0 으로 자른 경우) 첫 반복에서 `free` 가 비어 종료하고, 마지막 `w / Σw` 가 축소된 섹터를 원래 크기로 되돌린다.
  예: {A(Tech) 0.9, B(Tech) 0.1, C(Energy) 0.0}, S = 0.5 → 결과 {0.9, 0.1, 0.0}. 상한이 조용히 무시된다.
- 실행 불가 판정은 라벨 수로만 한다. 라벨 수가 충분해도 비중 0 종목 때문에 실질적으로 실행 불가일 수 있다(위 항목).
- 섹터 미상 종목을 독립 버킷으로 두는 것은 독스트링 근거대로 의도된 선택이다. 단 섹터 메타가 통째로 없으면 모든 종목이
  독립 버킷이 되어 상한이 사실상 종목 상한으로 바뀐다(경고 없음).
- `max_sector_weight ≥ 1` 또는 빈 입력이면 입력 객체를 그대로 돌려준다(복사 아님). 호출자가 반환값을 수정하면 원본도
  바뀐다. 엔진은 수정하지 않는다.
- 복잡도: O(64 · n) groupby.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Medium | `src/opt_portfolio/factor/portfolio/weights.py::cap_sector_weights` | 잉여 재배분 후 종목 상한 `max_weight` 를 다시 적용하지 않아 상한을 넘는 종목이 생긴다. `strategy_quantus_sectorcap.json` 에서 Tech 8종목이면 나머지가 6.25% > 6%. 동시 만족 불가 여부도 알리지 않는다 | 신규 |
| Medium | `src/opt_portfolio/factor/portfolio/weights.py::cap_sector_weights` | 초과하지 않은 섹터 종목이 전부 비중 0 이면 `free` 가 비어 루프를 빠져나오고, 최종 `w / Σw` 가 축소 전 비중으로 되돌린다 — MVO/BL 처럼 0 비중을 만드는 스킴에서 섹터 상한이 조용히 무시된다 | 신규 |
| Medium | `src/opt_portfolio/factor/portfolio/weights.py::_solve_mvo` · `::risk_parity` | `res.success` 를 확인하지 않고 중간 해를 정규화해 쓴다 | A 1-11 |
| Medium | `src/opt_portfolio/factor/portfolio/weights.py::_prep_cov` · `::hrp` | 무변동 종목 하나로 공분산 전체가 NaN → `eigh` 예외(HRP 는 `_cluster_var` 의 `1/diag` 도 inf) | A 1-10 |
| Low | `src/opt_portfolio/factor/portfolio/weights.py::cap_and_normalize` | `n·max_weight < 1` 이면 1/n(> 상한)을 경고 없이 돌려준다. E안(`max_weight=0.06`)은 후보가 16종목 이하로 줄면 6.25% 가 된다 | 신규 |
| Low | `src/opt_portfolio/factor/portfolio/weights.py::cap_and_normalize` | 상한에 고정된 종목을 다음 반복의 free 집합에서 빼지 않아 수렴이 기하급수적이다. 실행 가능 경계(`n·c` ≈ 1) 근처에서는 64회 뒤에도 상한을 미세하게 넘을 수 있다 | 신규 |
| Low | `src/opt_portfolio/factor/portfolio/weights.py::compute_weights` | 출력 사후검사(유한·합 1·상한)가 없다. NaN 비중(`inverse_vol` 전부 σ=0, NaN 이 남는 `cap_and_normalize`)이 엔진의 `fillna(0)` 에서 현금으로 바뀌어 비중 합 < 1 이 조용히 생긴다 | 신규 |
| Low | `src/opt_portfolio/factor/portfolio/weights.py::cap_sector_weights` | 실행 불가 상한이면 원본을 로그 없이 돌려준다(독스트링은 "조용히 이상한 값을 내지 않는다"지만 조용히 제약을 끈다 — 규칙 §1-b) | 신규 |
| Low | `src/opt_portfolio/factor/portfolio/weights.py::black_litterman` | 시총 결측을 0 으로 채우고(`value_weight` 는 중앙값) `to_numeric` 강제 변환이 없다. 같은 입력을 스킴마다 다르게 다룬다. "시장 포트폴리오"는 실제로 선정 종목의 시총가중이다 | 신규 |
| Low | `src/opt_portfolio/factor/portfolio/weights.py::compute_weights` | `**kwargs` 가 `mvo`/BL 외 스킴에서는 조용히 버려지고 `mvo` 에서는 미지 키가 `TypeError` — 비대칭 | 신규 |
| Low | `src/opt_portfolio/factor/portfolio/weights.py::WeightFn` | 정의 외 참조 0 인 타입 별칭. `DEFAULT_IR_SCALE` 은 엔진 `BacktestConfig.ir_scale` 이 참조하지 않고 숫자를 중복 기재 | 신규 |
| Low | `src/opt_portfolio/factor/portfolio/weights.py::hrp` | 원 논문 코드의 "거리의 거리" d̃ 대신 d 로 연결한다. 결함은 아니나 원 논문 수치와 다를 수 있다(문서화 대상) | 신규 |

## 6. 테스트 커버리지

- `tests/factor/test_quant_math.py::TestWeights` — `risk_parity`(RC 최대/최소 < 1.5, 고변동 저비중),
  `hrp`(합 1, 비음수, 상관 블록 < 독립 블록), `mvo`(상한·점수 기울기), `black_litterman`(확신도 단조성),
  `cap_and_normalize`(water-filling 수치).
- `tests/factor/test_quant_math.py::TestValueWeighting` — 시총 순서, 상한, 시총 없음 → 균등.
- `tests/factor/test_sector_cap.py::TestCapSectorWeights` — 지배 섹터 상한, 합 1, 잉여 이동, 섹터 내 비율 유지,
  이미 만족 시 무변경, 섹터 미상 독립 버킷, 실행 불가 폴백.
- main 체크아웃의 untracked `tests/factor/test_static_weights.py`(이 브랜치에 없음) — 빈 입력·단일 자산·NaN·σ=0·
  `_scores_to_mu` 경계. NaN 생존과 전부 σ=0 은 xfail 로 결함을 기록한다.

**공백**
- 섹터 상한 후 종목 상한 위반(§5 첫 행), 비중 0 종목만 남는 섹터 상한 해제(§5 둘째 행) 테스트가 없다.
- 최적화기 미수렴(A 1-11), 무변동 자산(A 1-10)에 대한 테스트가 없다.
- `compute_weights` 를 통한 `hrp`·`risk_parity`·`mvo`·`black_litterman` 의 상한 적용, `kwargs` 전달 경로가 시험되지 않는다.
- BL 의 c → 0 극한에서 w → 시총가중(상한 내)이 되는 성질, MVO 의 `max_weight < 1/n` 강제 균등 경로가 시험되지 않는다.
