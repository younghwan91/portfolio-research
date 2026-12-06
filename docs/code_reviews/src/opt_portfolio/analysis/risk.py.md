# `src/opt_portfolio/analysis/risk.py` — 심층 코드 리뷰·데이터 흐름 명세

기준 커밋 `5825a3d`(브랜치 `docs/deep-file-reviews`). 코드는 실행하지 않고 읽기만으로 검토했다. 감사 ID 는
`AUDIT_MASTER.md`(2026-12-06)의 절 번호다.

## 1. 역할과 위치

- **서브시스템:** 공유(shared) — CLAUDE.md 가 허용한 공유 모듈 셋 중 하나. 내용은 레거시 VAA 의 위험 지표 클래스
  `RiskAnalyzer`(변동성·Sharpe·Sortino·MDD·Calmar·VaR·CVaR·베타·종합 지표·텍스트 보고)다. CLAUDE.md 는 `analysis/` 를
  "보존 대상"으로 둔다.
- **이 모듈을 import 하는 곳**(grep):
  - `src/opt_portfolio/__init__.py` — `RiskAnalyzer` 를 패키지 루트에서 즉시 import(B-10: `factor`·`taa` 를 import 해도 이
    모듈이 로드된다)
  - `src/opt_portfolio/analysis/__init__.py` — 재수출
  - `src/opt_portfolio/analysis/backtest.py` — `BacktestResult.calculate_metrics`(volatility·sharpe·MDD, 월별 12 전달),
    `BacktestEngine.compare_with_benchmark`(beta, 미참조 D-5)
  - `src/opt_portfolio/analysis/performance.py` — `PerformanceAnalyzer`(sharpe·MDD, `generate_performance_report` 는 미참조
    D-5)
  - `tests/test_risk.py`, `tests/test_risk_annualization.py`
  - `factor/`·`taa/` 소스는 이 모듈을 쓰지 않는다.
- **이 모듈이 import 하는 것:** `dataclasses.dataclass`, `numpy`, `pandas`, `..config` 의 `MOMENTUM`
  (`TRADING_DAYS_PER_YEAR=252`)·`RISK_FREE_RATE`(=0.05). `calculate_var` 의 parametric 분기에서만 `scipy.stats` 지연 import.
- **격리 규칙:** 허용된 공유 모듈. 상대 경로 `..config` 로 레거시 설정을 읽는다(`metrics.py` 는 절대 경로 — A 3-8 의
  불일치).

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `RiskMetrics` | dataclass | `volatility, sharpe_ratio, sortino_ratio, max_drawdown, calmar_ratio, var_95, cvar_95, beta=None, tracking_error=None, information_ratio=None` | 지표 묶음 |
| `RiskAnalyzer.__init__` | 생성자 | `(risk_free_rate: float = RISK_FREE_RATE)` | 연 rf(기본 5%) |
| `calculate_returns` | 메서드 | `(prices, method="simple") -> Series` | simple: `pct_change()`(기본 pad) + dropna, log: `log(p/p.shift)` + dropna |
| `calculate_volatility` | 메서드 | `(returns, annualize=True, periods_per_year=252) -> float` | std(ddof=1)·√p |
| `calculate_sharpe_ratio` | 메서드 | `(returns, risk_free_rate=None, periods_per_year=252) -> float` | (mean·p − rf)/(std·√p). vol 0 이면 0.0 |
| `calculate_sortino_ratio` | 메서드 | `(returns, risk_free_rate=None, target_return=0.0) -> float` | (mean·**252** − rf)/(std(r<target)·√**252**). 하방 관측 없음·하방 std 0 → inf. 주기 인자 없음 |
| `calculate_max_drawdown` | 메서드 | `(prices: Series or ndarray) -> (float, peak, trough)` | 양수 MDD, 고점·저점 라벨 |
| `calculate_calmar_ratio` | 메서드 | `(returns, prices) -> float` | mean(r)·**252** / MDD. MDD 0 → inf |
| `calculate_var` | 메서드 | `(returns, confidence=0.95, method="historical") -> float` | historical: abs(q_{1−c}), parametric: abs(Φ⁻¹(1−c; μ, σ)) |
| `calculate_cvar` | 메서드 | `(returns, confidence=0.95) -> float` | historical VaR 이하 수익의 평균 절댓값 |
| `calculate_beta` | 메서드 | `(returns, benchmark_returns) -> float` | 공통 날짜 cov/var. 관측 2 미만·var 0 → 1.0 |
| `calculate_all_metrics` | 메서드 | `(returns, prices, benchmark_returns=None) -> RiskMetrics` | 모든 지표를 **기본값(252)** 으로 계산 — 미참조(D-4) |
| `get_risk_report` | 메서드 | `(metrics) -> str` | 이모지가 들어간 텍스트 보고 — 미참조(D-4) |

## 3. 데이터 흐름

```text
prices ── calculate_returns ──▶ returns (첫 행·NaN 행 탈락, 로그 없음; pad 로 결측일 0% 수익)
returns ─┬─ calculate_volatility(p)         std·√p
         ├─ calculate_sharpe_ratio(p)       (mean·p − rf)/(std·√p)
         ├─ calculate_sortino_ratio         (mean·252 − rf)/(std(r<T)·√252)        ← 주기 고정
         ├─ calculate_var / calculate_cvar  분위수(기간 단위, 연율화 없음)
         └─ calculate_beta(bench)           concat(axis=1).dropna() → cov/var       ← 공통 날짜만, 로그 없음
prices ──── calculate_max_drawdown          expanding max → (p − max)/max → min, idxmin, idxmax
returns+prices ─ calculate_calmar_ratio     mean·252 / MDD                          ← 주기 고정, 산술평균
```

- `calculate_all_metrics` 는 `returns` 와 `prices` 가 같은 구간·같은 주기라고 가정하지만 검사하지 않는다.
- 레거시 운영 경로(`BacktestResult.calculate_metrics`)는 월별 수익률에 `periods_per_year=12` 를 넘기고 volatility·Sharpe·
  MDD 만 쓴다. Sortino·Calmar·VaR·CVaR 는 운영 경로에서 쓰이지 않는다.

## 4. 심층 리뷰

### 4.1 `RiskMetrics`

- 일반(가변) dataclass. 필드 단위가 섞여 있다 — 변동성·Sharpe 는 연율, VaR·CVaR 는 **기간 단위**(일별이면 일, 월별이면
  월). docstring 에 단위가 없다.

### 4.2 `RiskAnalyzer.__init__`

- 연 rf 만 저장한다. 주기는 인스턴스 상태가 아니라 메서드 인자(일부만)다 — 그래서 Sortino·Calmar 처럼 주기 인자가 없는
  메서드가 생겼다. 주기를 생성자에서 받으면 한 인스턴스 안의 규약이 하나로 묶인다.

### 4.3 `calculate_returns`

- simple: `prices.pct_change()` — 기본 `fill_method="pad"`(pandas 2.x 에서 FutureWarning). 결측 가격을 직전 값으로 메워
  0% 수익을 만든다. TAA·팩터 엔진이 `fill_method=None` 으로 막은 바로 그 문제다(규칙 §1).
- log: `np.log(p / p.shift(1))` — 0 가격이면 `-inf`.
- `.dropna()` 가 첫 행과 결측 행을 조용히 뺀다.
- 소스에서 호출자가 없다(grep). 테스트에서도 직접 부르지 않는다.

### 4.4 `calculate_volatility`

- `returns.std()`(ddof=1) × √p. 관측 1개면 NaN. 기본 p=252.
- `tests/test_risk_annualization.py` 가 월별 12 경로를 고정한다(VAA 의 4.58배 부풀림 회귀 방지).

### 4.5 `calculate_sharpe_ratio`

```text
Sharpe = (mean(r)·p − rf) / (std(r)·√p)
```

- `analysis/metrics.py::calculate_sharpe_ratio` 와 대수적으로 같다. 다른 점: 기본 p 가 252(metrics 는 12), 퇴화 처리가
  `annual_vol == 0` 하나뿐이다 — 상수 수익에서 부동소수 오차로 std 가 1e-18 이면 거대한 값이 나온다(`metrics.py` 가 주석으로
  설명하고 막은 결함이 여기에는 남아 있다). 관측 1개면 std NaN → `NaN == 0` 이 False → NaN 을 돌려준다.
- 주석의 실측("보고 3.204 / 실제 0.153")은 기본 252 를 월별 수익률에 쓴 결과다. 기본값이 여전히 252 라 호출자가 인자를
  빠뜨리면 같은 결함이 재발한다. 실제로 `analysis/performance.py::PerformanceAnalyzer.generate_performance_report` 가 월별
  수익률(같은 보고의 "Best Month"·`std·√12`)에 인자 없이 `calculate_sharpe_ratio(returns)` 를 부른다 — Sharpe 가 부풀려
  출력된다. 그 메서드가 미참조(D-5)라 지금은 발현되지 않는다.

### 4.6 `calculate_sortino_ratio`

```text
annual_return = mean(r) · 252
downside      = r[r < target]
Sortino       = (annual_return − rf) / (std(downside, ddof=1) · √252)
```

- **주기 인자가 없다.** 252 로 고정이라 월별 수익률이면 분자가 21배, 분모가 √21 ≈ 4.58배 커진다(Sharpe 에서 고친 결함과
  같은 모양). 운영 호출자가 없어 잠복 상태다.
- 하방 편차 정의: 목표 미만 관측만 골라 **그 관측들의 평균 중심** 표준편차(ddof=1)를 쓴다. 정석 Sortino 의 하방 편차는
  전체 관측 수로 나눈 √(mean(min(r − T, 0)²)) 다. 두 정의는 크게 다를 수 있다(하방 관측이 한 방향으로 몰리면 이 구현의
  편차가 작아져 Sortino 가 커진다). 팩터 엔진 `BacktestResult.stats` 도 같은 비정석 정의(std(r<0))를 쓴다 — 레포 안에서는
  일관된다.
- `target_return` 은 관측 선택에만 쓰고 분자에서는 rf 를 뺀다 — T ≠ rf 일 때 두 기준이 섞인다.
- 하방 관측 0개·하방 std 0 → `inf`. 하방 관측 1개 → std NaN → `NaN == 0` 이 False → NaN.

### 4.7 `calculate_max_drawdown`

1. ndarray 면 Series 로 감싼다 — 인덱스가 정수라 반환 "날짜"가 정수 위치다(타입 주석 `pd.Timestamp` 와 다르다).
2. `running_max = prices.expanding().max()`(= `cummax`), `drawdown = (p − max)/max`.
3. `max_dd = drawdown.min()`, `trough = drawdown.idxmin()`, `peak = prices.loc[:trough].idxmax()`.
4. 반환 `(abs(max_dd), peak, trough)` — **양수**.
- 빈 시리즈·전부 NaN 이면 `idxmin` 이 `ValueError`(pandas 2.x). 0 가격이면 0/0 → NaN.
- 원금 시점 규약을 말하지 않는다. 레거시 `BacktestResult` 는 `equity_curve = [capital]` 로 원금부터 쌓으므로(backtest.py)
  그 경로는 안전하다.
- 복잡도 O(T).

### 4.8 `calculate_calmar_ratio`

```text
Calmar = mean(r) · 252 / MDD(prices)
```

- 분자가 **산술평균 × 252** 다. 팩터 엔진·TAA·레거시 `BacktestResult` 는 CAGR / abs(MDD) 를 쓴다 — 같은 이름의 지표가
  다른 정의다. 변동성이 크면 산술평균 연율이 CAGR 보다 커서 Calmar 가 부풀려진다.
- 주기 고정 252 — 월별이면 21배.
- MDD 0 → `inf`.
- `returns` 와 `prices` 의 구간 일치를 검사하지 않는다.

### 4.9 `calculate_var`

- historical: `returns.quantile(1 − c)` 후 `abs`. **5% 분위가 양수(최악 5% 도 이익)면 `abs` 가 그 이익을 "손실"로
  보고한다.** VaR 는 `max(−q, 0)` 이어야 한다. `tests/test_risk.py::TestCalculateVar::test_var_is_positive` 가 양수 수익
  픽스처로 "VaR 가 양수"를 단언해 이 동작을 고정한다.
- parametric: 정규 가정 `Φ⁻¹(1−c; μ, σ)` 후 `abs` — 같은 부호 문제.
- 기간 단위다(연율화 없음). `get_risk_report` 의 "(5% chance of losing more in a day)" 는 입력이 일별일 때만 맞다.
- `method` 가 "historical" 이 아니면 전부 parametric 으로 간다(오타가 조용히 다른 방법을 고른다).

### 4.10 `calculate_cvar`

- `var = calculate_var(returns, confidence)` — **`method` 를 넘기지 않아 항상 historical** 이다.
- `tail = returns[returns <= −var]`, 평균의 절댓값. 꼬리가 비면 VaR 를 돌려준다.
- §4.9 의 부호 문제가 그대로 전파된다: 5% 분위가 양수 q 면 문턱이 −q 라 꼬리가 비어 VaR(=q, 사실은 이익)를 돌려준다.

### 4.11 `calculate_beta`

- `concat([r, b], axis=1).dropna()` — 공통 날짜만 쓴다. 버린 행 수를 알리지 않는다.
- 관측 2 미만이거나 벤치마크 분산 0 이면 **1.0** 을 돌려준다. 계산 불가를 "시장과 같다"는 그럴듯한 값으로 바꾼다
  (규칙 §1 의 "성공처럼 보이는 실패"). NaN 이 정직하다.
- 두 시리즈의 이름이 같아도 `iloc` 으로 접근하므로 문제없다.

### 4.12 `calculate_all_metrics`

- 모든 하위 메서드를 **기본 주기 252** 로 부른다. 월별 수익률을 넘기면 vol·Sharpe·Sortino·Calmar·TE·IR 이 전부 일별
  가정으로 계산된다. 주기 인자가 없다.
- 추적오차: `active = returns − benchmark_returns`(인덱스 정렬, 비공통 날짜 NaN) → `dropna` → `std·√252`.
- 정보비율: `(mean(returns) − mean(benchmark)) · 252 / TE` — **평균은 각 시리즈의 전체 구간**, TE 는 공통 구간이다. 두
  시리즈 구간이 다르면 분자·분모가 다른 표본에서 나온다.
- 소스·스크립트 어디서도 부르지 않는다(D-4, 보존 대상).

### 4.13 `get_risk_report`

- 이모지와 영문 문구로 된 텍스트. 품질 문턱(Sharpe 2/1/0.5, MDD 15/25%)은 하드코딩. VaR 문구가 일별을 가정한다.
  미참조(D-4).

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Low | `analysis/risk.py::RiskAnalyzer.calculate_sortino_ratio` | 주기 인자 없이 252 고정 — Sharpe·변동성에서 고친 연율화 결함(월별에 252, 수십 배 부풀림)이 Sortino 에 남아 있다. 운영 호출자가 없어 잠복 | 신규-1 |
| Low | `analysis/risk.py::RiskAnalyzer.calculate_calmar_ratio` | 주기 252 고정에 분자가 산술평균 × 252 다. 다른 모든 모듈은 CAGR / abs(MDD) 다 — 같은 이름, 다른 정의 | 신규-2 |
| Low | `analysis/risk.py::RiskAnalyzer.calculate_sharpe_ratio` | 기본 `periods_per_year=252` 가 `analysis/metrics.py`(12)와 반대다. 인자를 빠뜨리면 월별 수익률 Sharpe 가 부풀려진다 — `analysis/performance.py::PerformanceAnalyzer.generate_performance_report` 가 실제로 그렇게 부른다(미참조라 잠복). 상수 수익의 부동소수 std(1e-18) 방어도 `metrics.py` 와 달리 없다 | 신규-3 |
| Low | `analysis/risk.py::RiskAnalyzer.calculate_var` | `abs(quantile)` 이 양수 분위(이익)를 손실로 보고한다. `max(−q, 0)` 이어야 한다. 테스트가 이 동작을 고정한다. 알 수 없는 `method` 는 조용히 parametric 이 된다 | 신규-4 |
| Low | `analysis/risk.py::RiskAnalyzer.calculate_cvar` | `method` 를 전달하지 않아 항상 historical VaR 를 쓰고, VaR 부호 문제를 물려받는다 | 신규-5 |
| Low | `analysis/risk.py::RiskAnalyzer.calculate_beta` | 계산 불가(관측 부족·분산 0)를 1.0 으로 보고한다. 공통 날짜로 줄어든 행 수를 알리지 않는다 | 신규-6 |
| Low | `analysis/risk.py::RiskAnalyzer.calculate_returns` | 기본 `pct_change()`(pad)라 결측 가격이 0% 수익이 된다. 소스 호출자 없음 | 신규-7 |
| Low | `analysis/risk.py::RiskAnalyzer.calculate_all_metrics` | 전 지표를 252 로 계산하고 주기 인자가 없다. 정보비율의 분자(각 시리즈 전 구간 평균)와 분모(공통 구간 TE)의 표본이 다르다. 미참조 | 신규-8 (미참조는 D-4) |
| Low | `analysis/risk.py::RiskAnalyzer.calculate_max_drawdown` | ndarray 입력이면 고점·저점이 정수 위치인데 타입 주석은 `Timestamp` 다. 빈·전부 NaN 입력은 `idxmin` 의 `ValueError` | 신규-9 |
| Low | `analysis/risk.py::RiskAnalyzer.calculate_sortino_ratio` | 하방 편차가 정석(전체 관측 기준 반편차)이 아니라 음수 관측만의 표준편차다. `target_return` 과 rf 가 분자·관측 선택에 따로 쓰인다(팩터 엔진도 같은 비정석 정의라 레포 안에서는 일관) | 신규-10 |
| Low | `analysis/risk.py::RiskAnalyzer.calculate_all_metrics`·`get_risk_report` | 소스·스크립트에서 참조 0. 보존 대상이라 삭제 전 확인 | D-4 |
| Low | `analysis/risk.py`(패키지 루트 import) | `opt_portfolio/__init__.py` 가 `RiskAnalyzer` 를 즉시 import 해 팩터·TAA 실행에서도 레거시 의존성이 로드된다 | B-10 |

Critical·High 신규는 없다.

## 6. 테스트 커버리지

- `tests/test_risk.py`(rf 2% 인스턴스) — 변동성(상수 0, 연율 > 기간, 큰 변동), Sharpe(양·음 부호, std 0), MDD(단조 증가,
  알려진 낙폭, 평탄), VaR(양수 단언 — 신규-4 의 동작을 고정, 높은 신뢰수준이 큰 VaR), 베타(같은 시리즈 1, 역시리즈 음수).
- `tests/test_risk_annualization.py` — 월별 변동성 √12, 일별 값과 다름, 월별 Sharpe 정의 일치, 20배 부풀림 아님, 일별
  경로 252 유지, 레거시 `BacktestResult` 가 월별 주기를 넘기는지.
- 빈틈: Sortino·Calmar·CVaR·`calculate_returns`·`calculate_all_metrics`·`get_risk_report` 는 테스트가 없다. 퇴화 입력
  (관측 1개, 빈 시리즈, ndarray 입력의 날짜 타입), 베타 1.0 대체, VaR 의 이익 분위 — 테스트가 없거나 잘못된 동작을
  고정한다.
