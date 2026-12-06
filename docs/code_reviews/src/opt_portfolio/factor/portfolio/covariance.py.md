# `src/opt_portfolio/factor/portfolio/covariance.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진(`factor/`)의 포트폴리오 층. 공분산 기반 비중 스킴(`risk_parity`·`hrp`·`mvo`·
  `black_litterman`)이 쓰는 공분산 행렬을 만든다. 기존 VAA(`strategies/`·`analysis/`·`core/`)와 격리 규칙상
  무관하며, 이 파일은 `numpy`·`pandas` 외에 아무것도 import 하지 않는다.
- **누가 import 하는가** (`grep -rn "portfolio.covariance" src scripts tests`):
  - `src/opt_portfolio/factor/portfolio/weights.py::_prep_cov` — `ledoit_wolf_cc` 와 `nearest_psd` 를 이 순서로 부른다.
    운용 경로의 유일한 호출자다.
  - `tests/factor/test_quant_math.py::TestCovariance` — `ledoit_wolf_cc` 만 직접 시험한다.
  - `annualize` 는 어디에서도 import 하지 않는다(정의 외 참조 0). `weights.py` 는 `* 252.0` 을 직접 곱한다.
- **무엇을 import 하는가**: `numpy`, `pandas` 뿐이다. scipy 도 쓰지 않는다.
- **설계 의도**(모듈 독스트링): 종목 20~100개 × 252일 표본 공분산은 조건수가 나빠 MVO 가 추정오차를 최적화한다.
  Ledoit-Wolf(2004) 상수상관 수축은 강도 δ* 를 닫힌형으로 주므로 하이퍼파라미터가 없고, 그래서 PO 대상이 아니다
  (`docs/factor-system/05-math-spec.md` §4·§7 "LW 수축 강도(닫힌형) — PO 금지").

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `ledoit_wolf_cc` | 함수 | `(returns: pd.DataFrame) -> tuple[pd.DataFrame, float]` | 입력은 (기간 T × 자산 n) **일별 단순수익률**(단위 무차원, 소수). NaN 이 하나라도 있는 행은 통째로 버린다. 버린 뒤 T ≥ 2, n ≥ 2 가 아니면 `ValueError`. 출력은 (n × n) 수축 공분산(**일별 단위**, 인덱스·컬럼 = 입력 컬럼 순서 그대로)과 수축 강도 δ. 계약상 δ ∈ [0, 1] — 단 분산 0 자산이 있으면 NaN 이 된다(§5). 대칭이며, 입력이 유한하면 수학적으로 PSD 다(δ·F + (1−δ)·S, F·S 모두 PSD) |
| `annualize` | 함수 | `(cov_daily: pd.DataFrame, periods: int = 252) -> pd.DataFrame` | 원소별 `× periods`. 일별 → 연율 공분산. 미참조(데드 코드) |
| `nearest_psd` | 함수 | `(cov: pd.DataFrame, eps: float = 1e-10) -> pd.DataFrame` | 대칭 행렬을 고유분해해 고유값을 `eps` 아래에서 잘라 다시 조립한다. 출력은 같은 라벨의 (n × n) 행렬, 최소 고유값 ≥ `eps`(반올림 오차 범위 안에서). NaN·inf 입력이면 `numpy.linalg.eigh` 가 `LinAlgError` 를 던진다 |

## 3. 데이터 흐름

```text
engine._weights_for / holdings.current_holdings
   └─ rets.loc[:date, names].tail(cov_window)        (cov_window ≤ 252행 × 선정 종목 n열, 일별 단순수익률)
        └─ (엔진만) .dropna(how="any")               — holdings 는 dropna(how="all") 만 한다 (A 1-7 d)
             └─ weights.compute_weights(scheme, returns, ...)
                  └─ weights._prep_cov(returns)
                       ├─ ledoit_wolf_cc(returns)
                       │    1) clean = returns.dropna(how="any")             T' × n   (행 감소 — 로그 없음)
                       │    2) x = clean − 열평균                            T' × n   (중심화)
                       │    3) S = xᵀx / T'                                  n × n    (표본 공분산, 1/T 정규화)
                       │    4) var = diag(S), sd = √var                       n
                       │    5) R = S / (sd sdᵀ), r̄ = (ΣR − n)/(n(n−1))       스칼라
                       │    6) F: F_ii = S_ii, F_ij = r̄·sd_i·sd_j             n × n    (상수상관 타깃)
                       │    7) π̂, ρ̂, γ̂ → κ = (π̂ − ρ̂)/γ̂ → δ = clip(κ/T', 0, 1)
                       │    8) Σ̂ = δF + (1−δ)S                              n × n    (일별 단위)
                       └─ nearest_psd(Σ̂)                                    n × n    (고유값 ≥ 1e-10)
                  └─ mvo / black_litterman 은 여기에 × 252.0 (연율)
```

- **모양**: 입력은 날짜 × 종목(시계열 창), 출력은 종목 × 종목이다. 날짜 축은 사라진다.
- **NaN 처리**: 1단계에서 행 단위로 버린다. 상장일이 늦은 종목 하나가 창 안에 있으면 그 종목 상장 전 날짜가 전부
  빠진다. 엔진은 이미 `dropna(how="any")` 를 한 창을 넘기고 관측이 `MIN_COV_OBS`(60) 미만이면 동일가중으로
  폴백하므로 이 함수 안에서 추가 손실은 없다. holdings 는 `how="all"` 만 하므로 이 함수 안에서 행이 대량으로
  줄 수 있고, 줄었다는 로그는 없다(규칙 §1).
- **inf**: `dropna` 는 inf 를 버리지 않는다. 가격 0 이 끼어 `pct_change` 가 inf 를 내면 S·F 전체가 NaN/inf 가 된다.
- **분산 0 자산**: 4단계의 `sd = 0` 이 5단계에서 0/0 = NaN 을 만들고, r̄·F·γ̂·δ·Σ̂ 전체로 퍼진다(A 1-10).
- **look-ahead**: 이 함수는 받은 창만 본다. 창이 `rets.loc[:date]`(신호일 종가까지)이고 체결은 t+1 이므로 미래 정보는
  없다. 창의 끝을 정하는 책임은 호출자에 있다.
- **행이 줄어드는 지점**: 1단계 `dropna(how="any")` 하나뿐이다. 로그를 남기지 않는다.

## 4. 심층 리뷰

### 4.1 `ledoit_wolf_cc`

**알고리즘** — Ledoit & Wolf (2004), "Honey, I Shrunk the Sample Covariance Matrix" 의 상수상관 타깃 추정기이며,
저자 공개 MATLAB `covCor.m` 과 항 하나하나가 대응한다.

1. 중심화: `x = clean − mean`. 표본 공분산은 편향 정규화 `S = xᵀx / T` 다(T−1 아님). LW 원식과 같다.
2. 평균 상관: `R_ij = S_ij / (sd_i sd_j)`, `r̄ = (Σ_ij R_ij − n) / (n(n−1))`. 대각합 n 을 빼서 비대각 평균을 낸다.
3. 타깃: `F_ij = r̄·sd_i·sd_j`(i≠j), `F_ii = S_ii`. `np.fill_diagonal(target, var)` 로 대각을 표본분산으로 둔다.
4. π̂(표본 공분산 원소의 점근 분산 합):

```text
π_ij = (1/T) Σ_t (x_it x_jt − S_ij)²  =  (1/T) Σ_t x_it² x_jt² − S_ij²
코드: y = x**2;  pi_mat = yᵀy / T − S**2;  π̂ = Σ_ij π_ij
```

5. ρ̂(타깃과 표본의 점근 공분산):

```text
θ_ii,ij = (1/T) Σ_t (x_it² − S_ii)(x_it x_jt − S_ij) = (1/T) Σ_t x_it³ x_jt − S_ii S_ij
코드: theta_mat = (x**3)ᵀ x / T − var[:, None] * S ;  대각 0
ρ̂ = Σ_i π_ii + r̄ · Σ_{i≠j} (sd_j / sd_i) θ_ii,ij
코드: rho_hat = diag(pi_mat).sum() + rbar * (outer(1/sd, sd) * theta_mat).sum()
```

   원식의 `(r̄/2) Σ_{i≠j} [√(s_jj/s_ii) θ_ii,ij + √(s_ii/s_jj) θ_jj,ij]` 는 두 항이 (i,j) 순서쌍 전체에 대한 같은 합이므로
   `r̄ · Σ_{i≠j} (sd_j/sd_i) θ_ii,ij` 로 접힌다. `outer(1/sd, sd)[i, j] = sd_j / sd_i` 라 코드와 일치한다.
   θ 의 전개(두 번째 등호)도 `(1/T)Σ x_i² = S_ii`, `(1/T)Σ x_i x_j = S_ij` 를 쓰면 정확히 성립한다.

6. γ̂ = ‖F − S‖²_F (프로베니우스 노름 제곱).
7. κ = (π̂ − ρ̂) / γ̂, δ* = max(0, min(1, κ / T)). `γ̂ ≤ 0` 이면 δ = 0(표본 그대로).
8. Σ̂ = δF + (1−δ)S.

**검증한 성질**
- n = 2 이면 r̄ = R_12 라 F = S, γ̂ = 0 → δ = 0. 두 자산일 때 수축이 일어나지 않는 것은 수학적으로 옳다.
- δ 는 T 가 커질수록 κ/T 로 줄어든다(테스트 `test_shrinks_harder_when_t_small` 이 이질 베타 세계에서 확인).
  iid 데이터에서는 타깃이 참값이라 δ → 1 이 옳은 동작이다(같은 테스트 독스트링).
- 출력 Σ̂ 은 PSD 행렬 두 개의 볼록결합이라 입력이 유한하면 PSD 다. `nearest_psd` 는 반올림 오차 방어용이다.

**엣지 케이스**
- **분산 0 자산**(창 전체 수익률 0 — 거래정지·호가 정체): `sd_i = 0` → `R` 의 i 행·열이 0/0 = NaN → `r̄` NaN →
  F·γ̂ NaN. `γ̂ <= 0` 비교는 NaN 에서 거짓이라 `κ` 가 NaN, `np.clip(NaN, 0, 1)` 은 NaN 을 그대로 돌려준다.
  결과적으로 δ 가 계약(∈[0,1])을 깨고 NaN 이 되며 Σ̂ 전체가 NaN 이다. 예외는 없다(A 1-10).
- **완전 공선 자산**(같은 수익률 두 열): R_ij = 1 이 r̄ 를 끌어올릴 뿐 계산은 유한하다. S 는 특이 행렬이지만 F 와
  섞이면 δ > 0 일 때 정칙이 된다.
- **T < n**(관측보다 종목이 많음): S 는 계수 부족이지만 식은 그대로 돈다. δ 가 커져 F 쪽으로 기운다.
  엔진은 T ≥ 60 을 보장하고 n_stocks 는 20~30 이라 실운용에서는 T > n 이다.
- **T ≥ 2, n ≥ 2 미만**: `ValueError("공분산 추정에 관측 부족 ...")`. 선정 종목이 1개면 공분산 스킴은 전부 예외로
  끝난다(`weights.py` 리뷰 §5 참조).
- **전부 NaN 인 열**: `dropna(how="any")` 가 모든 행을 버려 T = 0 → `ValueError`.
- **inf 수익률**: 걸러지지 않고 S 를 inf/NaN 으로 만든다. 예외 없이 NaN 공분산이 나온다.

**수치 안정성**
- `x**3` 과 `y.T @ y`(4차 모멘트)는 일별 수익률(10⁻²) 규모에서 10⁻⁸ 수준이라 float64 범위 안이다. 극단 수익률
  (+500% 하루)은 4차 모멘트를 지배해 π̂ 를 키우고 δ 를 1 쪽으로 민다. 이것은 추정기의 의도된 반응이다.
- `corr` 는 클리핑하지 않는다. 반올림으로 |R_ij| 가 1 을 살짝 넘어도 r̄ 에만 쓰이므로 문제가 없다.

**복잡도**: `xᵀx`, `yᵀy`, `(x³)ᵀx` 가 각각 O(T·n²). n ≤ 100, T ≤ 252 라 리밸런싱당 마이크로초~밀리초 단위다.
walk-forward 에서 시도 × 리밸런싱 수만큼 호출되지만 병목이 아니다(감사 B 에도 없다).

### 4.2 `annualize`

- `cov_daily * periods` 한 줄이다. 공분산은 i.i.d. 가정에서 기간에 선형이므로 옳다.
- 정의 외 참조가 0 이다. `weights.mvo`·`weights.black_litterman` 은 같은 일을 `* 252.0` 으로 직접 한다.
  상수가 두 군데로 갈라져 있어, 연율 상수를 바꿀 때 한쪽만 바뀔 수 있다. 감사 D-2 표에 없는 미참조 심볼이다.

### 4.3 `nearest_psd`

**알고리즘**: `eigh`(대칭 고유분해) → 고유값을 `[eps, ∞)` 로 클립 → `V diag(λ) Vᵀ` 로 재조립.
Higham(2002) 의 "가장 가까운 상관행렬" 반복법과 달리 한 번의 고유값 클리핑이다. 프로베니우스 노름에서
가장 가까운 PSD 행렬(음의 고유값을 0 으로)이라는 성질은 eps = 0 일 때 성립하고, eps > 0 이면 최소 고유값을
양수로 올려 엄격한 양정치를 만든다.

**엣지 케이스**
- `eps = 1e-10` 은 **절대값**이다. 일별 분산(10⁻⁴ 규모)에 비해 충분히 작아 정상 입력을 거의 바꾸지 않는다.
  반대로 연율 공분산이나 매우 작은 분산(10⁻¹⁰ 미만, 사실상 무변동 자산)에서는 의미가 달라진다.
- 입력에 NaN 이 있으면 `numpy.linalg.eigh` 가 `LinAlgError` 를 던진다(A 1-10 의 크래시 경로). 그래서 분산 0 자산이
  있는 창은 `ledoit_wolf_cc` 에서 조용히 NaN 이 되었다가 여기서 터진다. walk-forward 에서는 탐색기가 예외를 삼켜
  −inf 로 기록한다(A 1-6).
- 입력 대칭성은 검사하지 않는다. `eigh` 는 하삼각만 읽으므로 비대칭 입력이면 상삼각 정보가 조용히 버려진다.
  현 호출자(LW 출력)는 대칭이라 문제없다.
- 출력은 재조립 반올림 때문에 비트 단위 대칭이 아닐 수 있다(10⁻¹⁸ 수준). 다음 단계(`np.linalg.solve`,
  SLSQP)에 영향이 없다.

**복잡도**: O(n³) 고유분해 1회. n ≤ 100 이면 무시할 만하다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Medium | `src/opt_portfolio/factor/portfolio/covariance.py::ledoit_wolf_cc` | 분산 0 자산 하나가 `sd=0` → 0/0 으로 r̄·F·δ·Σ̂ 전체를 NaN 으로 만든다. δ 가 독스트링 계약(∈[0,1])을 깨고 NaN 이 되지만 예외가 없어, 하류 `nearest_psd` 의 `eigh` 에서 `LinAlgError` 로 터진다 | A 1-10 |
| Low | `src/opt_portfolio/factor/portfolio/covariance.py::ledoit_wolf_cc` | `dropna(how="any")` 로 줄어든 행 수를 로그로 남기지 않는다. holdings 경로(`how="all"` 만 적용)에서는 신규 상장 종목 하나 때문에 창이 수십 행으로 줄어도 흔적이 없다(규칙 §1 "필터 후 행 수가 줄면 로그") | 신규 |
| Low | `src/opt_portfolio/factor/portfolio/covariance.py::ledoit_wolf_cc` | inf 수익률(가격 0 → `pct_change`)을 거르지 않아 NaN 공분산이 예외 없이 나온다. 입력 유한성 검사가 없다 | 신규 |
| Low | `src/opt_portfolio/factor/portfolio/covariance.py::annualize` | 정의 외 참조 0 인 데드 코드. 호출부(`weights.mvo`·`weights.black_litterman`)는 `* 252.0` 을 직접 써서 연율 상수가 두 곳으로 갈라졌다 | 신규 |
| Low | `src/opt_portfolio/factor/portfolio/covariance.py::nearest_psd` | NaN 입력을 사전 검사하지 않아 원인(무변동 자산) 대신 `LinAlgError` 로 터진다. 오류 메시지가 원인 종목을 말하지 않는다 | A 1-10 (연관) |

## 6. 테스트 커버리지

- `tests/factor/test_quant_math.py::TestCovariance::test_shrinkage_intensity_bounded_and_psd` — iid 60×15 에서
  δ ∈ [0,1], 최소 고유값 > −1e-12.
- `tests/factor/test_quant_math.py::TestCovariance::test_shrinks_harder_when_t_small` — 이질 베타 팩터 구조에서
  T=40 의 δ 가 T=2000 보다 크다.
- 간접: `TestWeights` 의 `risk_parity`·`hrp`·`mvo`·`black_litterman` 테스트가 `_prep_cov` 를 거친다.
- main 체크아웃의 untracked `tests/factor/test_static_weights.py::TestComputeWeights::test_covariance_schemes_reject_single_asset`
  가 n=1 의 `ValueError("관측 부족")` 를 고정한다(이 브랜치에는 없다).

**공백**
- 분산 0 자산(A 1-10)·inf 입력·전부 NaN 열에 대한 테스트가 없다.
- 수치 정답 대조가 없다: 작은 고정 행렬에서 δ·Σ̂ 를 `sklearn` 이나 `covCor.m` 결과와 비교하는 골든 테스트가
  있으면 항 하나를 잘못 바꿔도 잡힌다. 지금 테스트는 성질(범위·단조성)만 본다.
- `nearest_psd` 를 직접 시험하는 테스트가 없다(음의 고유값을 가진 입력 → 최소 고유값 ≥ eps).
- n = 2 에서 δ = 0 이 되는 성질, NaN 행 제거 후 T 감소 경로가 시험되지 않는다.
