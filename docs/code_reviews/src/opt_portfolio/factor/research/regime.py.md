# `src/opt_portfolio/factor/research/regime.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진의 연구 층. 벤치마크(SPY) 종가로 시장 상태를 추세 × 변동성 2×2 로 나누고, 레짐별
  팩터 IC 표와 그 표에서 팩터 가중치를 만드는 도구를 담는다. 레짐은 예측이 아니라 "조건부 학습의 조건"이다
  (모듈 독스트링).
- **누가 import 하는가** (`grep -rn "research.regime" src scripts tests`):
  - `src/opt_portfolio/factor/pipeline.py::FactorPipeline.regime_scores` — `classify` 만(함수 안 지연 import).
    `StrategyConfig.regime_conditional=True` 일 때의 운용 경로다(예: `configs/strategy_quantus_regime.json`).
  - `scripts/regime_ic.py` — `classify`, `factor_ic_by_regime`(전체 표본 연구표).
  - `tests/factor/test_regime.py` — `classify`, `weights_for_regime`, `Regime`, 상수들.
  - `weights_for_regime` 은 테스트에서만 쓴다. `regime_scores` 는 같은 로직을 인라인으로 다시 구현한다(감사 D-3).
- **무엇을 import 하는가**: `numpy`, `pandas`, `enum.Enum`; `factor_ic_by_regime` 안에서
  `opt_portfolio.factor.research.ic.rank_ic`(지연 import).

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `TREND_DAYS` | 상수 | `252` | 추세 판정 기간(거래일) |
| `VOL_DAYS` | 상수 | `63` | 실현변동성 창(거래일) |
| `VOL_QUANTILE` | 상수 | `0.6` | "고변동" 판정 분위수(확장 창) |
| `MIN_HISTORY` | 상수 | `504` | 확장 분위수의 최소 비결측 관측 수 |
| `Regime` | `str` Enum | `BULL_CALM`, `BULL_TURBULENT`, `BEAR_CALM`, `BEAR_TURBULENT`, `UNKNOWN` | 값은 로그·설정에 쓰는 소문자 문자열. `str` 을 상속해 `== "bull_calm"` 비교가 된다 |
| `classify` | 함수 | `(benchmark_close: pd.Series) -> pd.Series` | 입력의 NaN 을 **버린 뒤**의 날짜 인덱스로 레짐 문자열(object) 시리즈를 돌려준다. 히스토리 부족 구간은 `"unknown"`. 입력이 비면 빈 시리즈. t 의 판정은 t 까지의 종가만 쓴다 |
| `factor_ic_by_regime` | 함수 | `(panels: dict[str, pd.DataFrame], forward_returns: pd.DataFrame, regimes: pd.Series) -> pd.DataFrame` | 행 = 팩터, 열 = 레짐, 값 = 그 레짐 날짜들의 평균 Rank IC. 레짐 날짜가 12 미만인 열은 그 팩터 행에서 빠진다(NaN). 전체 표본 표라 look-ahead 가 있다(연구용) |
| `weights_for_regime` | 함수 | `(ic_table: pd.DataFrame, regime: str, *, floor: float = 0.0) -> dict[str, float]` | IC > floor 인 팩터만 IC 비례(합 1). 하나도 없으면 **모든 팩터 1.0**(합 = 팩터 수, 정규화 안 됨). 레짐 열이 없으면 `{}` |

## 3. 데이터 흐름

```text
운용 경로 (regime_conditional=True)
   benchmark = close[config.benchmark]                                   (D, 일별)
   classify(benchmark)
      close  = dropna(benchmark)                                         (D' ≤ D, NaN 날짜 제거 — 로그 없음)
      trend  = close.pct_change(252) > 0                                 (t vs t−252)
      vol    = std(pct_change, 63) · √252                                (t−62..t)
      thr    = vol.expanding(min_periods=504).quantile(0.6)              (t 까지의 vol 분포)
      turb   = vol > thr
      known  = thr, vol, pct_change(252) 모두 비결측
      out    = "unknown" 기본, known 에서 2×2 라벨                        (D', object)
   .reindex(signal_dates, method="ffill")                                (D_sig)
   → pipeline.regime_scores: 현재 레짐과 같은 과거 신호일의 IC 평균(지연 lag 행) → 가중치

연구 경로 (scripts/regime_ic.py)
   factor_ic_by_regime(panels, fwd, classify(spy))
      aligned = regimes.reindex(fwd.index, ffill)
      for 팩터: ic = rank_ic(panel.reindex(dates), fwd)
                각 레짐 r (날짜 ≥ 12개): mean(ic[aligned == r])
      → (팩터 × 레짐) 표
   weights_for_regime(표, 레짐)  — 테스트 전용
```

- **look-ahead**: `classify` 는 모든 연산이 후행(trailing)이라 t 의 레짐은 t 종가까지만 본다. 확장 창 분위수는 t 당일
  vol 을 포함하지만 그것도 t 시점에 관측 가능하다. 테스트 `test_threshold_uses_only_past_data` 가 "뒤에 데이터를 덧붙여도
  앞 판정이 바뀌지 않는다"를 고정한다. 신호일 t 의 스코어도 t 종가까지 쓰고 체결은 t+1 이라 규약이 맞다.
  `factor_ic_by_regime` 은 전체 표본 평균이라 **설계상 look-ahead** 다 — 연구표로만 써야 하고, 그 표를
  `weights_for_regime` 에 넣어 백테스트에 쓰면 미래를 본다. 운용 경로(`regime_scores`)는 이 함수를 쓰지 않고 지연을 건
  자체 구현을 쓴다.
- **행이 줄어드는 지점**: `classify` 의 `dropna()`. 벤치마크 결측일이 출력에서 빠진다(로그 없음). 파이프라인은
  `reindex(method="ffill")` 로 메우므로 결과적으로 결측일에는 직전 레짐이 쓰인다.

## 4. 심층 리뷰

### 4.1 상수와 `Regime`

- 252/63/0.6/504 는 문헌 관례(12개월 모멘텀, 분기 변동성)와 "60% 분위 위 = 고변동"이라는 자의적 경계다. 이 값들은
  `StrategyConfig` 로 노출되지 않아 PO 대상이 아니다. 05-math-spec §7 의 "구조로 고정" 철학과 맞는다.
- `MIN_HISTORY = 504` 는 확장 분위수의 `min_periods` 로 쓰인다. `realized_vol` 은 처음 63행(수익률 1행 + 창 62행)이
  NaN 이므로 첫 판정은 대략 63 + 503 = 566번째 거래일(약 2.25년)부터다.
- `Regime(str, Enum)` 의 값을 `.value` 로 문자열 시리즈에 넣는다. 레짐 비교는 문자열 동등성으로 한다.

### 4.2 `classify`

**알고리즘**

```text
c        = benchmark.dropna().astype(float)
trend_t  = c_t / c_{t−252} − 1 > 0
σ_t      = std(r_{t−62..t}, ddof=1) · √252,   r_t = c_t / c_{t−1} − 1
θ_t      = Quantile_0.6( {σ_s : s ≤ t, σ_s 비결측} ),  비결측 수 ≥ 504 일 때만
turb_t   = σ_t > θ_t
label_t  = (trend_t ? "bull" : "bear") + "_" + (turb_t ? "turbulent" : "calm"),  판정 불가면 "unknown"
```

- 확장 분위수는 시간이 지날수록 기준이 거의 고정된다(초기 몇 년 후 표본이 수천 개). 장기적으로 "고변동"이 전체 기간의
  약 40% 가 되도록 맞춰진다.
- `trend_up` 이 정확히 0(동일 가격)이면 bear 로 분류된다(`> 0`).
- **독스트링 불일치**: Args 는 "결측은 앞값으로 채운다"고 하지만 코드는 `dropna()` 로 **버린다.** Returns 는 "같은
  인덱스의 시리즈"라고 하지만 실제 인덱스는 결측일이 빠진 인덱스다. 입력과 같은 인덱스를 기대하고 위치 기반으로 쓰면
  어긋난다. 현 호출자(`regime_scores`, `regime_ic.py`)는 라벨 기반 `reindex(..., method="ffill")` 를 써서 영향이 없다.
  또 결측을 앞값으로 채운 경우와 버린 경우는 결과가 다르다: 버리면 `pct_change(252)` 가 "252 관측 전"이 되어 결측일이
  많은 구간에서 실제 달력상 기간이 길어진다.
- **결측일과 FutureWarning**: `dropna()` 뒤라 `pct_change` 의 기본 `fill_method` 가 아무것도 채우지 않는다. 경고 경로가 없다.
- **엣지 케이스**: 빈 입력 → 빈 object 시리즈. 504 + 63 미만 길이 → 전부 `"unknown"`(테스트로 고정). 0 가격 →
  `pct_change` inf → σ inf → 분위수·비교가 inf 를 포함해 "turbulent" 로 기운다(SPY 에서는 비현실적).
- **복잡도**: `expanding().quantile` 은 pandas 구현상 각 시점마다 정렬된 창을 유지해 O(D log D)~O(D²) 사이다(구현
  의존). D ≈ 7,450 이면 1회 수십 ms 수준이고, 파이프라인이 `_regime_cache` 로 한 번만 부른다.

### 4.3 `factor_ic_by_regime`

- `aligned = regimes.reindex(forward_returns.index, method="ffill")` — 신호일마다 직전 레짐.
- 팩터마다 `rank_ic(panel.reindex(dates), forward_returns)` → 날짜별 IC(횡단면 20종목 미만이면 NaN).
- `{str(reg): mean(ic[aligned == reg]) for reg in aligned.dropna().unique() if (aligned == reg).sum() >= 12}`
  - 문턱 12 는 **그 레짐의 날짜 수**를 센다. IC 가 NaN 인 날짜도 세므로 실제 IC 관측이 12 미만이어도 평균을 낸다
    (주석 "관측 1년 미만 레짐은 신뢰하지 않는다"와 다르다).
  - `"unknown"` 레짐도 열로 나온다(초기 2년여). 연구표에서 해석할 때 걸러야 한다.
  - 월간 그리드면 12 날짜 = 12개월이지만, 다른 그리드(주간)면 12주라 "1년" 이라는 주석과 맞지 않는다.
- `pd.DataFrame(rows).T.sort_index()` — 팩터 행 정렬. 어떤 레짐이 문턱을 못 넘은 팩터는 그 칸이 NaN.
- **look-ahead(설계상)**: 전 기간 평균이다. 독스트링이 "지금과 비슷했던 때 무엇이 통했나"의 답이라고 하지만, 이 표를
  과거 시점 의사결정에 쓰면 미래 IC 를 포함한다. 독스트링에 "연구표 전용, 백테스트 가중에 쓰지 말 것"이 없다.
- 복잡도: 팩터 F 개 × `rank_ic` O(D · N log N).

### 4.4 `weights_for_regime`

- `ic = ic_table[regime].dropna()`; `positive = ic[ic > floor]`; `positive / positive.sum()`.
- **폴백 척도 불일치**: 양수 IC 가 없으면 `dict.fromkeys(ic_table.index, 1.0)` — 합이 1 이 아니라 팩터 수다.
  `composite_score` 는 가중치 척도에 불변(분모가 관측 가중치 합)이고, `regime_scores` 처럼 가중합을 내도 날짜 안에서
  상수배라 순위는 같다. 그러나 독스트링의 "균등 가중으로 후퇴"(1/N)와 반환값이 다르고, 날짜마다 폴백 여부가 바뀌는
  가중합 소비자에서는 날짜 간 척도가 N 배로 튄다. 합 1 을 가정하는 소비자는 틀린다. 운용 경로(`regime_scores`)의
  인라인 구현은 `1.0 / len(panels)` 로 정규화한다 — 같은 로직의 두 구현이 이미 어긋나 있다(감사 D-3 의 위험이 실현된 예).
- **음수 floor**: `floor < 0` 이면 음수 IC 가 `positive` 에 들어가고 합으로 나누면 부호가 섞인 가중치가 나온다.
  예: floor = −0.05, IC = {−0.01, 0.02} → 합 0.01 → {−1.0, 2.0}. 합이 0 에 가까우면 가중치가 폭발한다. 인자 검증이 없다.
- 폴백은 `ic_table.index` 전체(그 레짐에서 IC 가 NaN 인 팩터 포함)를 쓴다. 양수 분기는 NaN 팩터를 뺀다. 두 분기의
  팩터 집합 정의가 다르다.
- 레짐 열이 없으면 `{}`. `composite_score` 에 `{}` 를 넘기면 falsy 라 균등이 된다 — 결과적으로 폴백과 같지만 우연이다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Medium | `src/opt_portfolio/factor/research/regime.py::weights_for_regime` | 테스트는 이 함수만 검증하는데 운용 경로 `pipeline.regime_scores` 는 같은 로직을 따로 구현한다. 이미 폴백 척도가 다르다(여기 1.0 × N, 파이프라인 1/N) | B D-3 |
| Low | `src/opt_portfolio/factor/research/regime.py::weights_for_regime` | 폴백이 합 1 이 아닌 1.0 × N 을 돌려준다(독스트링 "균등 가중" 과 불일치). `floor < 0` 이면 부호가 섞인·폭발하는 가중치가 나온다(인자 검증 없음) | 신규 |
| Low | `src/opt_portfolio/factor/research/regime.py::classify` | 독스트링은 "결측은 앞값으로 채운다·같은 인덱스" 라 하지만 코드는 `dropna()` 로 결측일을 버리고 줄어든 인덱스를 돌려준다. 결측이 많으면 252·63 이 거래일이 아닌 관측 수가 되어 기간 의미가 바뀐다 | 신규 |
| Low | `src/opt_portfolio/factor/research/regime.py::factor_ic_by_regime` | 문턱 12 가 IC 관측 수가 아니라 레짐 날짜 수를 센다(NaN IC 포함). `"unknown"` 레짐도 열로 나온다. 전체 표본 표라 look-ahead 인데 "연구 전용" 경고가 독스트링에 없다 | 신규 |

## 6. 테스트 커버리지

- `tests/factor/test_regime.py::TestClassify` — 상승·저변동 → `bull_calm`, 하락 → `bear*`, 짧은 히스토리 → 전부
  `unknown`, 뒤에 폭락을 덧붙여도 앞 판정 불변(look-ahead 불변식).
- `tests/factor/test_regime.py::TestRegimeWeights` — 양수 IC 비례·합 1, 레짐별 팩터 집합 변화, 전부 음수 → 균등
  (값이 같음만 확인, 합은 확인 안 함), 없는 레짐 → `{}`.
- `tests/factor/test_regime.py::TestRegimeScoresNoLookAhead` — 파이프라인 `regime_scores` 가 뒤 데이터 추가에 불변.

**공백**
- `factor_ic_by_regime` 테스트가 없다(문턱 12, `unknown` 열, 정렬).
- `classify` 의 결측 입력(독스트링과 다른 동작), 0 가격, `trend == 0` 경계가 시험되지 않는다.
- `weights_for_regime` 폴백의 합(=N)과 음수 floor 가 시험되지 않는다.
- 운용 경로 `regime_scores` 와 `weights_for_regime` 이 같은 가중치를 내는지 대조하는 테스트가 없다(D-3 의 근본 수정 —
  `regime_scores` 가 이 함수를 호출하게 바꾸면 테스트가 실제 경로를 지킨다).
