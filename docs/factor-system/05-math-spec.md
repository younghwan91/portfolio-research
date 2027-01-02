# 수학 프로토콜 스펙 — 검증 · 최적화 · 정산

이 문서는 시스템의 수학적 결정 사항과 그 근거를 기록한다.
**사용자의 역할은 `run_walk_forward()` 를 호출하는 것뿐이다** — 나머지 규율은 코드가 강제한다.

---

## 1. 체결 규약 (전 모듈 공통)

```
신호: 리밸런싱일 t 종가까지의 정보          (scores.loc[t])
체결: t+1 종가                             (engine._select → exec_date)
수익: t+1 → t+2 부터 새 비중으로 귀속       (engine 세그먼트)
```

`research/ic.py` 의 `forward_returns` 와 `backtest/engine.py` 가 **같은 규약**을 쓴다.
IC 로 검증한 예측력이 백테스트에서 그대로 재현되게 하기 위함이다 — 규약이 어긋나면
IC 는 좋은데 백테스트가 안 되는(또는 그 반대) 원인 불명의 괴리가 생긴다.

타이밍 오버레이(200일 이평·변동성 타게팅)도 같은 규약이다 — t 종가 판정, t+1 종가 체결, t+2 수익부터
(`engine.EXPOSURE_LAG_DAYS = 2`). 2026-12 까지는 1 이라 판정한 그날 종가에 체결한 셈이었고, 이탈 신호가
뜬 다음 날의 하락을 공짜로 피했다(#100 리뷰 M4, #145). 전환·리밸런싱 비용과 회전율은 체결일(t+1)에
체결 후 노출로 잰다.

**상장폐지**도 같은 규약이다. 보유 중 가격이 끊긴(그 뒤로 관측이 없는) 종목은 마지막
관측가로 청산한다 — 엔진은 그 비중을 현금(수익 0)으로 옮기고, `forward_returns` 는 청산가를
마지막 관측가로 둔다. 2026-12 전까지 `forward_returns` 는 청산가를 NaN 으로 두어 폐지 종목이
IC·분위에서 통째로 빠졌다 — 부실 노출 팩터일수록 낙관 쪽이다(IC-2). 진입가 0 이 만드는
±inf 는 NaN 으로 바꾼다(IC-6).

**횡단면 범위**: 윈저·중립화·순위·IC 는 신호일에 살 수 있는 종목(`FactorPipeline.eligible` — 유니버스
마스크에서 벤치마크를 뺀 것)만으로 계산한다. 패널에는 나중에 지수에 들어올 종목도 실려 있어, 전 종목으로
순위를 매기면 그 종목들이 지금 구성종목의 점수를 바꾼다(2026-12-24 까지 그랬다). 유니버스 없이 팩터만 보는
연구 스크립트(`factor_lab.py`)는 패널 전체를 쓴다. 점수는 신호일의 유니버스로 매기므로, 두 신호일 사이에
유니버스에 들어온 종목은 다음 신호일부터 살 수 있다(신호일이 아닌 날 시작하는 폴드의 첫 편입도 같다).

## 2. 팩터 검증 (research/)

| 도구 | 수식 | 판정 기준 |
|---|---|---|
| Rank IC | 날짜별 Spearman(스코어, 순방향수익) | 겹침보정 t ≥ 2 |
| IC-IR | mean(IC)/std(IC) | ≥ 0.3 양호 |
| 분위 스프레드 | Q10 − Q1 동일가중 수익 | 겹침보정 t ≥ 3 + 단조성 ≥ 0.8 |
| 회전율 | 상위 분위 월간 교체율 | 스프레드 ÷ (회전율×비용) > 2 |

인접 관측의 보유기간이 겹치면 t 가 부풀어 오른다. 겹침 배수 = 보유기간 ÷ 그리드 간격
(최소 1)으로 유효표본을 n/배수 로 줄여 t 를 계산한다.

- IC: `summarize_ic(ic, horizon=배수)` — **기본값이 없다**. 일별 IC·h일 보유면 h, 월간
  그리드·21일 보유면 1. (예전 기본 21 은 월간 샘플에서 t 를 √21 배 작게 만들었다.)
- 분위 스프레드: `analyze_quantiles(..., horizon=보유 거래일)` 이 그리드 중앙 간격(영업일)으로
  배수를 계산한다. `horizon` 을 안 넘기면 겹침 없음으로 보되, 그리드가 월간보다 촘촘하면
  (중앙 간격 < 15영업일) 거부한다. 결과에 스프레드 표본 수 `n_periods` 와 `overlap` 을 담는다.
- 회전율: `freq` 구간마다 마지막 날짜의 **행 전체**를 스냅샷으로 쓴다. 입력 그리드가 `freq`
  보다 성기면(빈 구간) 단위가 바뀌므로 거부한다.

## 3. 스코어 합성 (portfolio/score.py)

- 정규화: **rank-normal** (rank → Φ⁻¹). z-score 대비 극단값 강건.
- 합성: 1단계 — 팩터마다 정규화한 뒤 팩터 가중치로 가중 평균(`composite_score`).
  카테고리 묶음은 없으므로 같은 카테고리 팩터를 여러 개 넣으면 그만큼 표가 늘어난다 — 가중치로
  조정한다. (2단계 카테고리 합성 `composite_by_category` 는 호출처가 없어 2026-12 에 지웠다.)
- 가중치에 IC 를 쓸 때는 **트레일링 IC 만**, 음수 IC 는 0 클립(`trailing_ic_weights` 도 호출처가
  없어 지웠다 — 레짐 경로는 `pipeline.regime_scores` 가 직접 계산한다).
- `min_coverage`: 관측 팩터 가중치 합이 50% 미만인 종목은 랭킹에서 제외.

## 4. 비중 결정 (portfolio/weights.py)

| 스킴 | 정식화 | 추정 대상 |
|---|---|---|
| equal | 1/N | 없음 (기준선) |
| inverse_vol | wᵢ ∝ 1/σᵢ | 분산만 |
| risk_parity | min ½wᵀΣw − Σbᵢln wᵢ (Spinu, 볼록) | Σ |
| hrp | 클러스터링 + 재귀 이분할 (역행렬 불사용) | Σ (강건) |
| mvo | max μᵀw − (δ/2)wᵀΣw, μ = z·ir_scale | μ, Σ |
| black_litterman | μ_post = π + τΣ(τΣ+Ω)⁻¹(Q−π), Q = π + ir_scale·z | μ, Σ, 확신도 |

- 공분산은 전 스킴 공통 **Ledoit-Wolf 상수상관 수축** (`covariance.py`).
  수축 강도 δ* 는 닫힌형 — **하이퍼파라미터가 아니므로 PO 대상에서 제외**한다.
- BL 의 `view_confidence` 가 "팩터를 얼마나 믿는가"의 연속 다이얼:
  0 → 시장 포트폴리오, ∞ → 순수 팩터 베팅. **PO 의 핵심 축.**
- 모든 스킴 출력은 `cap_and_normalize` (water-filling) 로 상한 준수.

## 5. 파라미터 최적화 — 유일한 공식 경로

```python
from opt_portfolio.factor.optimize.walkforward import run_walk_forward

result = run_walk_forward(
    evaluate,  # (params, start, end) → 일별 수익률 (백테스트 클로저)
    space={  # 탐색 공간 — 이것이 곧 전략의 자유도
        "n_stocks": ("int", 10, 50),
        "weighting": ("cat", ["equal", "hrp", "black_litterman"]),
        "view_confidence": ("float", 0.05, 2.0),
        "rebalance": ("cat", ["ME", "QE"]),
    },
    calendar=trading_days,
    method="bayesian",  # GP-EI: 적은 시도 = 낮은 SR₀ = 유리한 DSR
    n_trials_per_fold=24,
    embargo_days=21,  # 달력일 — 아래 "embargo" 참고
)

result.oos_returns  # 공식 성과 (train 에 쓰인 적 없는 수익률만)
result.sharpe()  # OOS Sharpe
result.deflated_sharpe()  # 전 시도 횟수로 정산한 유의확률 — 0.95 이상만 신뢰
result.param_stability()  # 폴드별 선택 파라미터 — 널뛰면 노이즈 피팅 경고
```

### 규율이 코드에 박힌 지점

1. **전체 표본 최적화 API 가 없다.** `search()` 는 있지만 OOS 성과를 만들지 않으므로
   보고할 수 없다. 공식 성과는 `WalkForwardResult.oos_returns` 뿐.
2. **모든 시도가 기록된다.** `SearchResult.trials` — 최고값만 돌려주는 인터페이스는
   의도적으로 만들지 않았다. n_trials 없이는 DSR 을 계산할 수 없기 때문.
3. **embargo** 는 train 끝과 test 시작 사이의 **달력일** 간격이다(`embargo_days`, 기본 21).
   보유기간(월간 ≈ 30 달력일, 분기 ≈ 91 달력일)보다 짧으므로 "embargo ≥ 보유기간"
   계약은 **아니다**. 그래도 누수가 없는 이유는 둘이다 — train 목적함수는 `train_end`
   까지 실현된 일별 수익만 쓰는 백테스트라 순방향 수익 겹침이 목적값에 들어가지 않고,
   순방향 수익을 쓰는 팩터 선택(`research/selection.py`)은 IC 확정 지연(`lag` 2개월)을
   따로 두며 월간보다 촘촘한 그리드를 거부한다. embargo 는 그 위의 여유 간격이다(WF-8).
4. **실패한 시도는 −∞ 로 기록**되어 탐색은 계속되되 통계에는 남는다.

### Sharpe 규약 — 초과수익 기준 (프로젝트 전역)

아래 관문의 Sharpe 는 전부 **초과수익 기준**이다.

```
Sharpe = mean(r − rf/ann) / std(r, ddof=1) × √ann        rf = constants.RISK_FREE_RATE
```

- 무위험이자율은 **`constants.RISK_FREE_RATE` 단일 상수**(`config.RISK_FREE_RATE` 는 그
  재노출)를 따른다. 팩터 엔진(`annualized_sharpe`, `WalkForwardResult.sharpe`,
  `BacktestResult.stats`)과 기존 자산배분(`analysis/metrics.py`)이 같은 식·같은 rf 를
  쓴다(MET-6). TAA(`taa/evaluate.py`)도 월 수익률에서 rf/12 를 뺀다(EVA-1 수정) — 다만
  월별 관측이고 구간이 달라 일별 전략과 나란히 비교할 때는 그 차이를 감안한다. `analysis/metrics.py` 는 "중앙화된 공식"을 표방하지만
  `factor/`·`taa/` 는 이 모듈을 import 하지 않고 각자 구현한다 — 일치는 이 문서의 규약으로
  맞추는 것이지 코드 공유로 보장되는 것이 아니다.
- `ann` 은 수익률 시계열의 연간 관측 수다(일별 252, 월별 12). 기본값에 기대지 않고
  호출자가 넘긴다 — 저장소가 연율화 주기를 두 번 틀렸다.
- rf 를 빼지 않으면 아래 ①·⑤ 관문이 대략 **rf / 변동성** 만큼 느슨해진다
  (변동성 15%, rf 5% 기준 약 0.33). 관문 수치는 초과수익 기준으로 정해진 값이다.
- 회귀 방지: `tests/factor/test_quant_math.py::TestSharpeConvention`.

### 지표 규약 — Sortino · MDD · Calmar (프로젝트 전역)

새 코드와 보고서는 아래 정의를 따른다. 엔진 `BacktestResult.stats`(#113), 가격 팩터
`DownsideStd`(#107), `analysis/metrics.py`·`analysis/risk.py`, `walkforward.annualized_calmar`(#116),
`report.py` 낙폭 그림(#118)은 옮겼다. 예외는 하나 — `RiskAnalyzer.calculate_max_drawdown` 은
레거시 VAA(`BacktestResult` 의 Calmar, 시각화)가 양수를 전제해 양수로 남긴다.

```
r_t   : 기간 수익률, t = 1..T          ann : 연간 관측 수 (일별 252, 월별 12)
MAR   : 기간당 rf = RISK_FREE_RATE / ann (Sharpe 분자와 같은 기준)

하방편차  DD = √( (1/T) · Σ_t min(r_t − MAR, 0)² )      ← 전체 T 로 나눈다 (반편차)
Sortino  = mean(r − MAR) / DD × √ann

자산곡선  E_0 = 1 (원금, 첫 수익 전),  E_t = Π_{s≤t} (1 + r_s)
낙폭      D_t = E_t / max_{0≤s≤t} E_s − 1
MDD      = min_t D_t                                    ← 0 이하, 음수 부호 (−0.20 = −20%)
CAGR     = E_T^(ann/T) − 1
Calmar   = CAGR / |MDD|
```

- **Sortino 하방편차는 반편차(semi-deviation)다.** MAR 아래로 내려간 칸만 제곱하되 나누는
  수는 전체 관측 수 T 다. "음수 수익만 골라 표본표준편차"(ddof=1)는 비정석이다 — 손실 크기가
  고르면 하방편차가 0 에 가까워져 Sortino 가 폭발하고, 음수가 하나면 NaN 이다(PR-3·EN-11·RISK-10).
  MAR 아래 관측이 하나도 없으면(DD = 0) Sortino 는 NaN 이다(무한대로 보고하지 않는다).
- **MDD 는 원금 시점 E_0 = 1 을 곡선 맨 앞에 붙여 잰다.** 첫 수익부터 쓰면 첫 기간 손실이
  자기 자신의 고점이 되어 낙폭에서 빠진다(TAA 가 이 문제를 고쳤다 — `taa/evaluate.py::summarize`,
  `baa_bal_tranche` MDD −9.72% → −11.33%). 부호는 음수로 통일한다.
- **전손.** E_t ≤ 0 이 되면 그 뒤는 전손이다 — MDD = −1, CAGR = −1 로 둔다. 음수 자산의
  분수 거듭제곱(복소수)이나 −100% 미만 낙폭을 만들지 않는다.
- **Calmar 의 MDD = 0.** 보고 지표로는 NaN 이다. 탐색 목적함수(`annualized_calmar`)만 발산을
  막으려고 |MDD| 에 1bp 하한을 둔다.
- MDD 기준점을 바꾸면 Calmar 목적함수의 값이 바뀌어 탐색 선택이 달라질 수 있다 — 공식
  성과(`optimize`) 재측정 대상이다.

### 판정 절차 (전략 승인 조건)

문턱 상수의 단일 출처는 `research/overfitting.py` 의 `DSR_GATE_THRESHOLD`(0.95)·
`PBO_GATE_THRESHOLD`(0.3) 다. CLI(`cmd_optimize`·`cmd_pbo`)는 숫자를 따로 적지 않고 이 상수를
import 한다.

| 단계 | 조건 | 실패 시 |
|---|---|---|
| ① OOS Sharpe | > 0.5 | 폐기 |
| ② Deflated Sharpe | ≥ 0.95 | "통계적으로 우연과 구분 불가" — 폐기 |
| ③ 파라미터 안정성 | 폴드 간 IQR 이 공간의 1/3 이내 | 해당 축 고정 후 재실험 |
| ④ PBO (`opt-factor pbo`, 탐색 목적함수로 순위) | < 0.3 | 탐색 공간 축소 후 재실험 |
| ⑤ 비용 민감도 | 비용 2배에도 Sharpe > 0.3 | 실전 투입 불가 (kr-quant 의 교훈) |

`PBOResult.is_overfit`(PBO > 0.5)은 "선택이 동전 던지기보다 나쁘다"는 이론 경계일 뿐
관문이 아니다.

## 6. 과최적화 정산 수식 (research/overfitting.py)

**Deflated Sharpe** (Bailey & López de Prado 2014):

```
SR₀ = √V[SR] · [(1−γ)Φ⁻¹(1−1/N) + γΦ⁻¹(1−1/(Ne))]      γ = 0.5772…
DSR = Φ( (SR−SR₀)√(T−1) / √(1 − γ₃SR + (γ₄−1)/4·SR²) )
```

- **SR 은 기간 단위 초과수익 Sharpe 다**: SR = mean(r − rf_p) / std(r), rf_p =
  `RISK_FREE_RATE / ann` (`deflated_sharpe_ratio(..., risk_free_rate_per_period=rf_p)`).
  팩터 경로(`WalkForwardResult.deflated_sharpe`)는 rf_p 를 넘긴다. 원시 수익률로 재면 SR 이
  rf/σ 만큼 부풀어 DSR 이 낙관 쪽으로 기운다(A 1-1). 연율화 SR 을 넣지 않는다 — 왜도·첨도
  보정이 기간 단위를 전제한다.
- V[SR] 는 walk-forward 시도 로그에서 실측한다 (`WalkForwardResult.deflated_sharpe`, Sharpe
  목적일 때 — 연율화 목적값의 분산을 ann 으로 나눠 기간 단위로 바꾼다).
- V[SR] 를 넘기지 않으면 (1 + SR²/2)/T 를 쓴다. 이 값은 **보수적이지 않다** — 시도 간
  분산이 추정 오차뿐이라는 귀무 하의 최소값이라 SR₀ 를 가장 작게(디플레이션을 가장 약하게)
  잡는다. Calmar 목적과 TAA 경로가 이 기본값을 쓴다(OF-5).
- 관문: DSR ≥ `DSR_GATE_THRESHOLD`(0.95).

**PBO** (CSCV): 표본을 S=10 블록으로 나눠 C(10,5)=252 조합의 IS/OOS 반전마다
IS 최적 전략의 OOS 상대순위 ω 를 구하고, ω ≤ 0.5 빈도를 PBO 로 한다.
블록 단위 분할인 이유: 일별 셔플은 자기상관을 파괴해 PBO 를 과소평가한다.

- **순위 기준 = 탐색 목적함수.** PBO 는 실제 선택 규칙의 과적합을 잰다. 탐색이
  초과수익 Sharpe 나 Calmar 로 고르면 PBO 도 같은 함수로 IS 최적과 OOS 순위를 정한다
  (`objective=` 또는 `risk_free_rate_per_period=`). 원시 Sharpe 로 순위를 매기면 σ 가 다른
  후보 사이에서 IS 최적이 바뀌어 다른 규칙을 재게 된다(OF-2).
- **동률 규약.** 후보 수 N 이 홀수면 IS 최적이 OOS 에서 정확히 중앙(ω = 0.5, λ = 0)일 수
  있다. 이 경우를 과적합 쪽으로 센다(λ ≤ 0). 반대로 세면 PBO 가 낮아지는 낙관 쪽이다(OF-3).
- `n_blocks` 는 2 이상 짝수여야 한다(홀수면 IS/OOS 블록 수가 비대칭). 전부 NaN 인 행은
  버리고, 부분 결측은 수익 0(현금)으로 채우되 채운 칸 수를 경고로 남긴다(OF-4).

## 7. 의도된 비대칭 — 무엇을 PO 하고 무엇을 하지 않는가

| PO 대상 (walk-forward 안) | PO 금지 (구조로 고정) |
|---|---|
| n_stocks, rebalance 주기 | 체결 규약 (t+1) |
| 비중 스킴, view_confidence, ir_scale | LW 수축 강도 (닫힌형) |
| 팩터별 가중치 (`w_<팩터명>`) | 비용 모델 계수 (실측값) |
| max_weight, cov_window | embargo (달력일 21 고정 — §5 "embargo") |
| | 타이밍 (`timing_ma_days`), winsorize 상수 |

허용하는 키는 `pipeline.BACKTEST_PARAM_KEYS` 와 `w_<팩터명>` 이 전부이고, 다른 키는 로더가 거부한다.

비용·체결·수축까지 PO 에 넣으면 최적화기는 반드시 "비용이 낮고 미래를 보는" 설정을
찾아낸다. 자유도는 전략 쪽에만 주고, 물리 법칙 쪽은 잠근다.
