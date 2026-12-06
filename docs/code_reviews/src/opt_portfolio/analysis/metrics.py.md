# `src/opt_portfolio/analysis/metrics.py` — 심층 코드 리뷰·데이터 흐름 명세

기준 커밋 `5825a3d`(브랜치 `docs/deep-file-reviews`). 코드는 실행하지 않고 읽기만으로 검토했다. 감사 ID 는
`AUDIT_MASTER.md`(2026-12-06)의 절 번호다.

## 1. 역할과 위치

- **서브시스템:** 공유(shared). CLAUDE.md 가 서브시스템 사이 공유를 허용한 세 모듈(`analysis/metrics.py`·
  `analysis/risk.py`·`utils/visualization.py`) 중 하나다. CAGR·Sharpe·MDD 단일 함수 셋을 제공한다.
- **이 모듈을 import 하는 곳**(grep, 정의 줄 제외):
  - `src/opt_portfolio/analysis/__init__.py` — 세 함수 재수출
  - `src/opt_portfolio/analysis/performance.py` — `calculate_cagr`
  - `src/opt_portfolio/analysis/backtest.py` — `calculate_cagr`(레거시 `BacktestResult.calculate_metrics`)
  - `tests/test_metrics.py`, `tests/factor/test_quant_math.py`(`calculate_sharpe_ratio` 의 rf 회귀 방지)
  - **`factor/`·`taa/` 의 소스는 이 모듈을 import 하지 않는다.** "공유" 모듈이지만 실제 소비자는 레거시 VAA 뿐이고,
    `calculate_sharpe_ratio`·`calculate_max_drawdown` 은 소스 안에서 재수출 외 호출자가 없다(테스트만 부른다).
- **이 모듈이 import 하는 것:** `numpy`, `pandas`, `opt_portfolio.config.RISK_FREE_RATE`(=0.05).
- **격리 규칙:** 허용된 공유 모듈이다. import 하는 `opt_portfolio.config` 는 레거시 VAA 설정 모듈이고, **절대 경로**로
  가져온다. 같은 패키지의 `analysis/risk.py` 는 상대 경로(`..config`)를 쓴다. `run.py` 가 `src.opt_portfolio.*` 로
  import 하면 `config` 가 두 모듈 객체로 로드된다(A 3-8).

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `calculate_cagr` | 함수 | `(initial_value: float, final_value: float, years: float) -> float` | (final/initial)^(1/years) − 1. `years <= 0` 또는 `initial <= 0` 이면 0.0 |
| `calculate_sharpe_ratio` | 함수 | `(returns: Series, risk_free_rate: float = RISK_FREE_RATE, periods_per_year: int = 12) -> float` | 기간 수익률 → 연율 Sharpe. rf 차감(기본 5%), **기본 주기 월별(12)**. 정의 불가(빈 값·상수)면 0.0 |
| `calculate_max_drawdown` | 함수 | `(equity_curve: Series) -> float` | 자산 곡선 → 최대 낙폭 **양수**(0.20 = 20%). 빈 값이면 0.0 |

Sharpe 수식:

```text
excess = r − rf / p
Sharpe = mean(excess) / std(excess, ddof=1) · √p          (std(excess) == std(r))
```

## 3. 데이터 흐름

```text
calculate_cagr:   (initial, final, years) ─ 검증(years>0, initial>0) ─▶ (final/initial)^(1/years) − 1
calculate_sharpe: returns ─ empty·nunique<=1 → 0.0 ─▶ excess = r − rf/p ─▶ std 0·NaN → 0.0 ─▶ mean/std·√p
calculate_mdd:    equity ─ empty → 0.0 ─▶ (eq − cummax)/cummax ─▶ abs(min)
```

- 주기·정렬·행 탈락: 입력 시리즈 하나만 받으므로 정렬 문제가 없다. NaN 은 pandas 의 `skipna` 로 조용히 빠진다(로그 없음).
  `nunique(dropna=True)` 도 NaN 을 무시한다.

## 4. 심층 리뷰

### 4.1 모듈 docstring

- "Sharpe = (평균수익 − 무위험수익) / 수익 표준편차 × √252(연환산)" 이라 적지만 함수 기본값은 `periods_per_year=12`
  다. docstring 과 기본값이 어긋난다. 같은 공유 패키지의 `RiskAnalyzer.calculate_sharpe_ratio` 는 기본 252 다 — 두 공유
  모듈이 기본 주기를 반대로 잡았다.
- "Centralizing these prevents duplication and ensures consistent formulas" — 실제로는 `analysis/risk.py` 가 Sharpe·MDD 를
  따로 구현하고, 팩터 엔진(`factor/backtest/engine.py::BacktestResult.stats`)과 TAA(`taa/evaluate.py::summarize`)도 각자
  구현한다. 중앙화의 목적이 달성되지 않았다(아래 규약 표).

### 4.2 `calculate_cagr`

- `years <= 0` 또는 `initial_value <= 0` → **0.0**. 계산 불가를 "수익 0%"로 보고한다. NaN 이나 예외가 더 정직하다
  (규칙 §1 의 "성공처럼 보이는 실패"와 같은 모양).
- `final_value < 0` 이면 음수의 분수 거듭제곱이 복소수가 되고 `float()` 가 `TypeError` 를 낸다. `final_value == 0` 이면
  −1.0(−100%).
- `years` 는 호출자가 준다. 레거시 `BacktestResult.calculate_metrics` 는 실제 관측 구간이 아니라 요청한 `years` 를 넘긴다
  (A 1-15 가 지적). 이 함수는 그 값을 검증할 수 없다.
- 복잡도 O(1).

### 4.3 `calculate_sharpe_ratio`

1. `returns.empty or returns.nunique(dropna=True) <= 1` → 0.0. 주석이 설명하는 결함(부동소수 1e-18 표준편차로 inf)을
   막는다. 그러나 **정의 불가를 0.0 으로 보고한다** — 팩터 엔진(`stats()` 는 NaN)·TAA(`summarize` 는 NaN)와 다르다.
   0.0 은 "rf 만큼 벌었다"는 그럴듯한 값이라 표에서 구분되지 않는다.
2. `periodic_rf = rf / p`, `excess = r − periodic_rf`. 단순 나눗셈(기하 환산 아님) — 팩터 엔진과 같은 근사다.
3. `std = excess.std()`(ddof=1). 비유한·0 이면 0.0.
4. `mean(excess)/std·√p`. 산술평균 연율화.
- NaN 이 섞이면 평균·표준편차 모두 NaN 을 건너뛴다. 관측 수가 줄어든 사실은 드러나지 않는다.
- `nunique` 는 O(T) 해시 — 큰 일별 시리즈에서도 문제없다.

### 4.4 `calculate_max_drawdown`

- `(eq − cummax)/cummax` 의 최솟값 절댓값 — **양수**로 돌려준다. 팩터 엔진·TAA 는 음수(−0.20)로 쓴다. 같은 레포에서
  부호 규약이 둘이다.
- 원금 시점을 붙이지 않는다 — 호출자가 넘긴 곡선의 첫 값이 이미 첫 기간 수익을 반영했다면 첫 기간 손실이 빠진다.
  TAA 가 이 문제를 두 번 겪고 고쳤다(`docs/taa/01-results.md` §4-5·§4-6). 이 함수의 docstring 은 입력 규약(원금 포함
  여부)을 말하지 않는다.
- `cummax` 가 0 이면(곡선이 0 에서 시작) 0/0 → NaN, `abs(NaN)` → NaN 을 돌려준다. 음수 자산 곡선은 의미가 없다.
- 날짜(고점·저점)를 돌려주지 않는다 — `RiskAnalyzer.calculate_max_drawdown` 이 날짜까지 주는 중복 구현이다.
- 복잡도 O(T).

### 4.5 저장소 전체 지표 규약 비교

| 위치 | Sharpe | rf | 기본 연율화 | 정의 불가 시 | MDD 부호 |
|---|---|---|---|---|---|
| `analysis/metrics.py::calculate_sharpe_ratio` | mean(r − rf/p)/std·√p | 5% 차감 | 12 | 0.0 | 양수 |
| `analysis/risk.py::RiskAnalyzer.calculate_sharpe_ratio` | (mean·p − rf)/(std·√p) | 5% 차감 | 252 | 0.0(vol==0), 그 밖 NaN | 양수 |
| `factor/backtest/engine.py::BacktestResult.stats` | (mean(r) − rf/252)/std(r)·√252 | 5% 차감 | 252 | NaN | 음수 |
| `factor/optimize/walkforward.py::annualized_sharpe` | 위와 같음 | 5% 차감 | 252 | −inf(60일 미만) | — |
| `factor/research/overfitting.py::deflated_sharpe_ratio` | mean/std(기간) | 미차감(A 1-1) | 없음 | NaN | — |
| `taa/evaluate.py::summarize` | mean·12/(std·√12) | 미차감 | 12 | NaN | 음수 |

이 모듈과 `RiskAnalyzer` 의 Sharpe 는 대수적으로 같은 값이다((mean·p − rf)/(std·√p) = (mean − rf/p)/std·√p). 차이는 기본
주기와 퇴화 입력 처리뿐이다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Low | `analysis/metrics.py`(모듈 import) | `from opt_portfolio.config import RISK_FREE_RATE` 절대 경로. `run.py` 의 `src.opt_portfolio` 경로와 섞이면 `config` 가 이중 로드된다. 같은 패키지 `risk.py` 는 상대 경로다 | A 3-8 |
| Low | `analysis/metrics.py::calculate_sharpe_ratio` | 모듈 docstring 은 √252 라 적지만 기본 `periods_per_year=12` 다. 공유 짝 모듈 `RiskAnalyzer` 는 기본 252 라 두 공유 모듈의 기본 주기가 반대다. 기본값을 없애 호출자가 주기를 반드시 넘기게 하는 편이 안전하다(레포가 연율화 주기를 이미 두 번 틀렸다 — `taa/evaluate.py` docstring) | 신규-1 |
| Low | `analysis/metrics.py::calculate_sharpe_ratio` | 정의 불가(빈 값·상수)를 0.0 으로 보고한다. 팩터 엔진·TAA 는 NaN 이다. 0.0 은 실제 값과 구분되지 않는다 | 신규-2 |
| Low | `analysis/metrics.py::calculate_cagr` | 잘못된 입력(`years <= 0`, `initial <= 0`)을 0.0 으로 보고하고, 음수 최종값은 `TypeError` 다 | 신규-3 |
| Low | `analysis/metrics.py::calculate_max_drawdown` | 양수 부호(팩터·TAA 는 음수), 원금 시점 규약 미명시, `analysis/risk.py` 와 중복 구현 | 신규-4 |
| Low | `analysis/metrics.py`(모듈 전체) | "중앙화로 일관된 공식"이 목적이지만 `factor/`·`taa/` 는 이 모듈을 쓰지 않고 각자 구현한다. `05-math-spec.md` 의 "두 시스템 숫자를 직접 비교할 수 있다"는 팩터 엔진과 이 모듈 사이에서만 성립하고 TAA(rf 미차감)에는 성립하지 않는다 | 신규-5 |

Critical·High 신규는 없다.

## 6. 테스트 커버리지

- `tests/test_metrics.py` — `TestCalculateCagr`(알려진 성장, 0 수익, 단조 증가, `years` 0·음수, 초기값 0),
  `TestCalculateSharpeRatio`(양·음 부호, 표준편차 0, 상수 수익이 inf 가 아니라 0, 관측 1개, rf 차감, 빈 입력),
  `TestCalculateMaxDrawdown`(평탄, 전손 약 100%, 알려진 낙폭, 단조 증가, 빈 입력, 음수 아님).
- `tests/factor/test_quant_math.py` — 이 모듈에 2% rf 가 따로 박혀 있던 문제의 회귀 방지(`RISK_FREE_RATE` 공유).
- 빈틈: `final_value < 0` 의 `TypeError`, NaN 섞인 입력, `periods_per_year` 기본값과 실제 주기 불일치를 잡는 테스트가
  없다. `RiskAnalyzer.calculate_sharpe_ratio` 와 같은 값인지 대조하는 테스트가 없다.
