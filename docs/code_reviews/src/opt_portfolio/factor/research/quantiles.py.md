# `src/opt_portfolio/factor/research/quantiles.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진의 연구(검증) 층. 팩터 하나의 분위 스프레드·단조성·상위 분위 회전율을 잰다.
  `docs/factor-system/05-math-spec.md` §2 의 "분위 스프레드(t ≥ 3 + 단조성 ≥ 0.8)"와 "회전율" 관문의 구현이다.
  백테스트·walk-forward 경로에는 들어가지 않는 **진단 도구**다.
- **누가 import 하는가** (`grep -rn "research.quantiles" src scripts tests`):
  - `src/opt_portfolio/factor/cli.py::cmd_validate` — `analyze_quantiles(panel, fwd, n_quantiles=5)`.
    `fwd = forward_returns(close, horizon=21).reindex(signal_dates)`(월말 그리드).
  - `scripts/factor_lab.py` — `analyze_quantiles(panel, fwd, n_quantiles=...)`(`--horizon` 기본 21, `--quantiles`).
  - `tests/factor/test_quant_math.py::TestQuantiles`.
- **무엇을 import 하는가**: `numpy`, `pandas`, `dataclasses.dataclass`,
  `opt_portfolio.factor.research.ic.MIN_CROSS_SECTION`(= 20).

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `assign_quantiles` | 함수 | `(scores: pd.DataFrame, n_quantiles: int = 10) -> pd.DataFrame` | 행(날짜)마다 평균순위 백분위 p ∈ (0, 1] → `ceil(p·n)` ∈ {1..n}. 1 = 최하위, n = 최상위. 입력 NaN 셀은 NaN. 같은 모양, float 값 |
| `quantile_returns` | 함수 | `(scores, fwd, n_quantiles=10) -> pd.DataFrame` | 두 패널을 행·열 inner 정렬, 순방향 수익이 있는 셀만으로 분위 배정, 분위별 동일가중 평균 수익. 출력 (날짜 × 분위 1..n). 분위 구성 종목 수가 `MIN_CROSS_SECTION // n_quantiles` 미만이면 그 셀 NaN |
| `QuantileReport` | frozen dataclass | `mean_by_quantile: pd.Series, spread: float, spread_t: float, monotonicity: float, top_turnover: float` | 분위별 시간평균, Qn − Q1 평균(기간당), 그 t-통계(겹침 미보정), 분위 번호 대 평균수익 Spearman(−1..1), 상위 분위 기간당 교체율 |
| `analyze_quantiles` | 함수 | `(scores, fwd, n_quantiles=10) -> QuantileReport` | 위 셋을 묶는다. 관측 부족이면 각 필드가 NaN |
| `top_quantile_turnover` | 함수 | `(scores, n_quantiles=10, freq="ME") -> float` | `freq` 스냅샷마다 상위 분위 집합 A_t 를 뽑아 `1 − \|A_t ∩ A_{t−1}\| / \|A_{t−1}\|` 의 평균. 비교 가능한 쌍이 없으면 NaN |

## 3. 데이터 흐름

```text
cmd_validate / factor_lab
   panel = FactorPipeline.factor_panel(spec, signal_dates)      (D_sig × N, 신호일 그리드, 방향 처리 완료)
   fwd   = forward_returns(close, 21).reindex(signal_dates)     (D_sig × N, close[t+22]/close[t+1] − 1)
   └─ analyze_quantiles(panel, fwd, n)
        ├─ quantile_returns
        │    scores, fwd = align(inner, 행·열)
        │    q = assign_quantiles(scores.where(fwd.notna()))     (fwd 없는 셀은 분위에서 제외)
        │    for k in 1..n: mean(fwd | q == k), 셀 수 < 20//n 이면 NaN  → qret (D × n)
        ├─ mean_by_q = qret.mean()                               (n, 시간평균, NaN 건너뜀)
        ├─ spread_series = (qret[n] − qret[1]).dropna()          (기간 수 T')
        │    spread = mean;  spread_t = mean / std(ddof=1) · √T'
        ├─ mono = Spearman(1..n, mean_by_q)
        └─ top_turnover = top_quantile_turnover(scores 원본, n)  (fwd 마스크 없이)
```

- **모양**: 입력은 날짜 × 종목, 중간 `qret` 은 날짜 × 분위, 결과는 스칼라·분위 벡터다.
- **NaN**: 스코어 NaN 과 순방향 수익 NaN 셀은 분위 배정에서 빠진다. 순방향 수익 NaN 은 대부분 (a) 마지막 h 거래일
  (미래 가격 없음)과 (b) **보유 기간 중 상장폐지**(청산가 없음)에서 나온다. (b) 는 §4.2 참조.
- **look-ahead**: `fwd` 가 의도적으로 미래 수익이다(평가 목적). 신호일 t 의 스코어와 t+1 진입·t+1+h 청산 수익을
  짝짓는 규약은 엔진 체결 규약과 같다(`05-math-spec.md` §1). 이 모듈은 날짜를 섞지 않는다.
- **행이 줄어드는 지점**: inner 정렬(날짜·종목 교집합), fwd 마스크, 분위 셀 수 문턱, `dropna()`. 어느 것도 로그를
  남기지 않는다. 진단 출력이라 규칙 §1 의 데이터 적재 맥락과는 다르지만, 몇 기간으로 t 를 냈는지(`n`)를 보고서에
  담지 않는 것은 해석을 어렵게 한다.

## 4. 심층 리뷰

### 4.1 `assign_quantiles`

```text
p_ij = rank_ij / count_i       (method="average", NaN 제외)
q_ij = ceil(p_ij · n)          ∈ {1, …, n}   (p ∈ (0,1] 이므로 0 이 나오지 않는다)
```

- `pd.qcut` 의 "경계 중복" 예외를 피하고 날짜마다 같은 정의를 쓴다(독스트링 의도). 관측 수가 n 의 배수가 아니면
  분위 크기가 1 만큼 차이 난다.
- **동점**: 평균순위라 동점 묶음이 같은 분위에 들어가며, 묶음이 크면 그 분위가 커지고 이웃 분위가 비거나 작아진다.
  이진값 팩터(0/1)는 분위 2개에만 몰린다.
- **관측이 n 보다 적으면** 일부 분위가 빈다. 예: 3종목, n=10 → 분위 4, 7, 10 만 채워진다.
- **경계 부동소수점**: `p·n` 이 수학적으로 정수인 경계(예: rank/count·n = 3)에서 `rank/count` 의 반올림이 위로
  가면 `ceil` 이 한 칸 위 분위를 준다. 정수 경계 종목이 이웃 분위로 이동하는 수준의 오차이고, 통계 결과에 미치는
  영향은 무시할 만하다(실행 확인은 하지 않았다).
- 복잡도: O(D · N log N).

### 4.2 `quantile_returns`

- `scores.align(fwd, join="inner")` — 두 패널의 공통 날짜·종목만 쓴다.
- `scores.where(fwd.notna())` 로 순방향 수익이 없는 셀을 분위 배정 **전에** 지운다. 그래서 분위는 "수익이 관측된
  종목들 사이의 순위"다. IC(`rank_ic`)와 같은 처리다.
- **상장폐지 종목의 손실이 빠진다**: `forward_returns` 는 `close[t+1+h] / close[t+1] − 1` 이라 보유 기간 중 폐지되면
  `close[t+1+h]` 가 NaN 이고 셀이 통째로 빠진다. 폐지 직전 하락분(대개 큰 음수)이 어느 분위에도 들어가지 않는다.
  엔진은 폐지 종목을 마지막 관측가로 청산한 것으로 보고 그때까지의 손실을 반영하므로(`engine._drift_segment`),
  분위 분석과 백테스트의 규약이 여기서 갈린다. 부실 종목이 몰리는 하위 분위(또는 저평가 팩터의 상위 분위)의
  평균 수익이 낙관 쪽으로 기운다 — 규칙 §1-b 의 "낙관 방향 어긋남"이 진단 수치에 들어가는 경로다.
  `forward_returns`(`research/ic.py`)의 정의에서 나오므로 IC 에도 같은 편향이 있다.
- 분위 셀 수 문턱 `MIN_CROSS_SECTION // n_quantiles`: n=5 이면 4, n=10 이면 2, n ≥ 21 이면 0(문턱 없음).
  IC 의 날짜 문턱(20종목)과 의미가 다르다 — 날짜 전체가 아니라 분위 하나에 대해 적용한다.
- 출력 컬럼은 정수 1..n. `analyze_quantiles` 가 `qret[n_quantiles]`, `qret[1]` 로 꺼낸다.
- 복잡도: O(n · D · N) 마스크 연산.

### 4.3 `QuantileReport`

frozen dataclass. `mean_by_quantile` 은 가변 Series 를 담으므로 "frozen" 이 내용 불변을 보장하지는 않는다(필드
재할당만 막는다). 연구 출력용이라 문제는 없다.

### 4.4 `analyze_quantiles`

- `spread = mean(Q_n − Q_1)` 은 **기간당** 수익(h=21 거래일 보유)이다. 연율이 아니다. `cmd_validate` 출력의 `spread`
  열도 기간당이다.
- `spread_t = mean / std(ddof=1) · √T'` 는 단순 t 다. **겹침 보정이 없다.** `cmd_validate` 는 월말 그리드에 h=21 이라
  보유 기간이 거의 겹치지 않아 괜찮다. 그러나 이 함수는 그리드를 검사하지 않으므로 일별 그리드 패널을 넣으면 h−1 일이
  겹친 표본으로 t 가 약 √h 배(≈4.6배) 부풀어 `05-math-spec.md` §2 의 "t ≥ 3" 관문이 거짓으로 통과한다. IC 는
  `summarize_ic(horizon=...)` 로 같은 문제를 보정하는데 분위 t 에는 그 인자가 없다.
- `monotonicity`: 분위 번호 1..n 과 `mean_by_q` 의 Spearman. 어떤 분위가 전 기간 NaN 이면 pandas `corr` 가 쌍 단위로
  빼고 계산한다. 평균이 모두 같으면 NaN. n 이 작으면(5) Spearman 값이 이산적이다. 동점이 없을 때 ρ = 1 − Σd²/20 이고 Σd² 는
  짝수라 0.1 단위로 움직인다. 그래서 0.8 관문은 "Σd² ≤ 4", 곧 인접 분위 역전 2쌍 이하와 같다.
- `top_turnover` 는 원본 `scores` 로 계산한다(fwd 마스크 없음). 스프레드와 회전율의 분위 정의가 미세하게 다르다
  (마지막 h 거래일·폐지 종목 포함 여부). 해석에 영향은 작다.
- n_quantiles = 1 이면 스프레드 0, `std = 0` → `spread_t` NaN, 단조성 NaN.

### 4.5 `top_quantile_turnover`

```text
q = assign_quantiles(scores, n)
snapshots = q.resample(freq).last()           (열마다 그 기간 마지막 비결측 값)
A_t = {종목 : snapshot_t == n}
turnover = mean_t [ 1 − |A_t ∩ A_{t−1}| / |A_{t−1}| ]     (A_t, A_{t−1} 모두 비지 않을 때)
```

- `resample().last()` 는 **열마다** 그 기간의 마지막 비결측 값을 고른다. 입력이 일별 그리드면 월말에 NaN 인 종목이
  같은 달 앞 날짜의 분위로 채워져, 서로 다른 날짜의 분위가 한 스냅샷에 섞인다. 월말 그리드 입력(현 호출자)에서는 한
  달에 한 행이라 문제가 없다.
- 입력 그리드가 `freq` 보다 성기면(분기 그리드 + `freq="ME"`) 빈 달은 `members` 가 비어 건너뛰고 `prev` 를 유지한다.
  결과는 "분기당" 교체율인데 독스트링·보고서 이름은 "기간당"이라 단위가 입력에 따라 바뀐다.
- 분모가 `|A_{t−1}|` 이라 상위 분위 크기가 변하면(종목 수 증감) 비대칭이다. 신규 상장으로 분위가 커지면 교체율이
  과소, 줄면 과대가 된다.
- `iterrows` 로 스냅샷마다 Python 루프를 돈다. D_sig ≈ 357 이라 영향은 미미하다(감사 B-12).

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Low | `src/opt_portfolio/factor/research/quantiles.py::quantile_returns` | 보유 기간 중 상장폐지된 종목은 순방향 수익이 NaN 이라 분위에서 통째로 빠진다. 엔진은 폐지까지 손실을 반영하므로 규약이 다르고, 하위(부실) 분위 수익이 낙관 쪽으로 기운다(규칙 §1-b). 원인은 `research/ic.py::forward_returns` 의 정의라 IC 에도 같다 | 신규 |
| Low | `src/opt_portfolio/factor/research/quantiles.py::analyze_quantiles` | `spread_t` 에 보유 기간 겹침 보정이 없다. 일별 그리드 입력이면 t 가 약 √h 배 부풀어 `05-math-spec.md` §2 의 t ≥ 3 관문을 거짓 통과한다. 그리드 검사도 `horizon` 인자도 없다(현 호출자는 월말 그리드라 영향 없음) | 신규 |
| Low | `src/opt_portfolio/factor/research/quantiles.py::top_quantile_turnover` | 입력 그리드와 `freq` 가 다르면 단위가 바뀐다(분기 그리드 → 분기당). 일별 입력은 `resample().last()` 가 열마다 다른 날짜 값을 섞는다 | 신규 |
| Low | `src/opt_portfolio/factor/research/quantiles.py::analyze_quantiles` | 스프레드 t 를 낸 기간 수 `n` 을 보고서에 담지 않는다. 문턱(`MIN_CROSS_SECTION // n`)·inner 정렬·`dropna` 로 줄어든 표본 크기를 사용자가 알 수 없다 | 신규 |

## 6. 테스트 커버리지

- `tests/factor/test_quant_math.py::TestQuantiles::test_monotone_factor_yields_monotone_spread` — 스코어 = 미래수익 +
  약한 잡음일 때 스프레드 > 0, 단조성 = 1, `spread_t > 5`(n=5).
- 간접: `tests/factor/test_production.py::TestCLI` 계열은 `cmd_validate` 를 부르지 않는다(검증 커맨드 E2E 없음).

**공백**
- `assign_quantiles` 의 동점·분위 수보다 적은 관측·NaN 처리, `quantile_returns` 의 셀 수 문턱이 시험되지 않는다.
- `top_quantile_turnover` 는 독립 테스트가 없다(완전 고정 스코어 → 0, 완전 무작위 → 약 1 − 1/n 같은 성질 테스트).
- 상장폐지(순방향 수익 NaN) 종목이 분위 수익에서 빠지는 동작을 명시하는 테스트가 없다 — 규약을 정하고 고정해야 한다.
- 일별 그리드에서 `spread_t` 가 부풀어 오르는 경로를 막는 가드·테스트가 없다.
