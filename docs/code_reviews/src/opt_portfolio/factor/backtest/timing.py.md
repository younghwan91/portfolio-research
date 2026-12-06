# `src/opt_portfolio/factor/backtest/timing.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다. 체결 규약은 `docs/factor-system/05-math-spec.md` §1을 따른다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진(`factor/`)의 백테스트 층. 포트폴리오 전체의 **익스포저 오버레이**(0 = 전량 현금, 1 = 전량 투자,
  1 초과 = 레버리지)를 판정일 기준 시계열로 만든다. 운용 후보 E안(`configs/strategy_lean_timed.json`: `timing_ma_days=200`,
  `timing_reentry_days=5`)의 "200일 타이밍"이 이 모듈의 `momentum_exposure` 다.
- **누가 import 하는가** (`grep -rn "backtest.timing\|momentum_exposure\|volatility_target_exposure\|combine_exposures\|macro_exposure" src scripts tests`):
  - `src/opt_portfolio/factor/pipeline.py::FactorPipeline.exposure` — `momentum_exposure`, `volatility_target_exposure` 를 부르고,
    둘을 곱으로 **직접** 결합한다(`combine_exposures` 를 쓰지 않는다, D-3).
  - `combine_exposures` — `tests/factor/test_backtest_optimize.py` 에서만 쓴다(D-3).
  - `macro_exposure` — 참조 0(D-2).
  - 테스트: `tests/factor/test_backtest_optimize.py::TestTiming`(3개), `tests/factor/test_vol_target.py::TestVolatilityTarget`(6개).
- **무엇을 import 하는가**: `pandas` 뿐이다.
- **import 시 부작용**: 없다.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `momentum_exposure` | 함수 | `(benchmark_close: pd.Series, ma_days: int = 200, reentry_days: int = 0) -> pd.Series` | 입력은 벤치마크 **수준**(가격·지수) 시계열. 출력은 같은 인덱스의 {0.0, 1.0} 시리즈. `close_t > MA_t` 면 1. 이평 워밍업(앞 `ma_days − 1` 행)은 1.0. `reentry_days > 0` 이면 이탈 후 연속 `reentry_days` 일 상회해야 복귀(히스테리시스). **판정일 t 기준** — t+1 적용 시프트는 엔진 몫 |
| `macro_exposure` | 함수 | `(signals: dict[str, pd.Series], reduction: float = 0.5) -> pd.Series` | 신호(True = 위험) k 개 발동 시 `reduction ** k`. 신호 시리즈는 발표일 기준이어야 한다. 빈 딕셔너리면 `ValueError`. 미참조 |
| `combine_exposures` | 함수 | `(*exposures: pd.Series) -> pd.Series` | 외부 조인 정렬, 결측은 1.0, 원소별 곱, `[0, 1]` 클립. 인자 0개면 `IndexError`. 테스트 전용 |
| `volatility_target_exposure` | 함수 | `(returns: pd.Series, target_vol: float = 0.15, *, window: int = 63, max_exposure: float = 1.0, min_exposure: float = 0.0, ann: int = 252) -> pd.Series` | 입력은 **일별 단순수익률**. `exposure_t = clip(target_vol / (std_t(window, ddof=1) × √ann), min, max)`. 워밍업·실현변동성 0 은 1.0(클립 밖일 수 있다). 판정일 기준 |

단위: 익스포저는 무차원 배율, `target_vol` 은 연율 소수(0.15 = 15%), `window`·`ma_days`·`reentry_days` 는 거래일 수.

## 3. 데이터 흐름

```text
store.build_context(benchmark="SPY")
  └─ meta["benchmark_return"] = close["SPY"].pct_change(fill_method=None)      (close = closeadj, 배당 재투자 기준)
pipeline.FactorPipeline.exposure(config)
  ├─ bench = meta["benchmark_return"]  있으면  bench_close = (1 + bench.fillna(0)).cumprod()   ← 총수익 지수(시작 1.0)
  │                                    없으면  bench_close = close[config.benchmark] (없으면 ValueError)
  ├─ timing_ma_days → momentum_exposure(bench_close, 200, 5)                  (거래일 × 1, {0,1})
  ├─ target_vol     → volatility_target_exposure(bench_close.pct_change(), target_vol, window, min, max)
  └─ combined = parts[0] × parts[1].reindex(parts[0].index).fillna(1.0)      ← 클립 없음 (combine_exposures 와 다름)
engine.run_backtest(..., exposure=combined)
  └─ exp_applied = exposure.reindex(calendar).ffill().shift(1).fillna(1.0)    ← 판정 t → 적용 t+1
     net = port_ret × exp_applied                                             ← 노출 전환 비용 없음 (A 1-2)
```

- **모양**: 모두 1차원 시리즈(약 7,450 거래일). 2차원 패널은 없다.
- **PIT·시프트**: 이 모듈의 계산은 `rolling` 뿐이라 t 시점 값은 t 까지의 데이터만 쓴다. t+1 적용은 엔진의 `shift(1)` 이 보장한다
  (`tests/factor/test_vol_target.py::test_uses_only_past_data` 가 미래 데이터 추가 전후의 동일성을 본다). 엔진의 마지막
  `fillna(1.0)` 은 캘린더 첫날을 투자 상태로 둔다.
- **총수익 지수 위의 이평**: 운용 경로에서 이평은 `closeadj` 수익률을 누적한 **배당 재투자 지수** 위에서 계산된다. Faber(2007)의
  원형은 가격 지수다. 배당만큼 지수가 위로 기울어 가격 지수보다 "이평 상회"가 약간 잦아진다. 결함이 아니라 설계 선택이며 문서에
  없을 뿐이다.
- **값이 사라지는 곳**: (1) `benchmark_return` 의 NaN 을 `fillna(0)` 으로 메운다 — 가격 공백일과 그다음 날의 수익률(`fill_method=None`
  이라 공백 다음 날도 NaN)이 0 이 되어 공백 전후의 지수 변화가 영구히 빠진다(A 1-13 과 같은 기전, SPY 는 공백이 거의 없다).
  (2) 이 모듈 안에서는 NaN 이 "투자 상태 1.0"으로 바뀐다(§4.1·§4.4).

## 4. 심층 리뷰

### 4.1 `momentum_exposure`

- **단계별 동작**
  1. `ma = rolling(ma_days, min_periods=ma_days).mean()` — 창 안에 NaN 이 하나라도 있으면 관측 수가 모자라 NaN.
  2. `above = benchmark_close > ma` — **엄격 부등호**. NaN 비교는 False.
  3. `reentry_days ≤ 0`: `above.astype(float).where(ma.notna(), 1.0)` — 이평이 없는 날은 1.0, 나머지는 상회 여부.
  4. `reentry_days > 0`: 상태기계. 초기 `invested=True`, `streak=0`. 날짜마다
     - `ma` 가 NaN 이면 그날 1.0, 상태는 **그대로 두고** 다음 날로.
     - 투자 중이면 `not above` 일 때 이탈(`invested=False`, `streak=0`).
     - 이탈 중이면 상회일마다 `streak += 1`, 하회일엔 0, `streak ≥ reentry_days` 면 복귀.
     - 그날 값 = 상태(1.0/0.0).
- **판정 규칙 확인**: 이탈은 즉시(하회 첫날), 복귀는 지연(연속 k 일). `reentry_days=1` 은 0 과 같은 결과를 낸다(이탈 다음 상회일 즉시
  복귀). 이탈 당일이 상회일 수는 없으므로(이탈 조건이 하회) `streak` 은 이탈 다음 날부터 센다. 테스트가 "복귀 시점 차이 ≥ 9일"
  (k=10)을 확인한다.
- **엣지 케이스**
  - **중간 NaN 이 `ma_days` 동안 투자 상태를 강제한다**. 벤치마크 시계열 중간에 NaN 이 하나 있으면 그 뒤 `ma_days`(200) 행 동안
    `ma` 가 NaN 이고, 두 경로 모두 그 기간을 **1.0** 으로 낸다. 히스테리시스 경로는 내부 상태가 "이탈"이어도 출력은 1.0 이라 상태와
    출력이 어긋난다. 신호가 시장 이탈을 말하는 구간이 데이터 공백 하나로 200일간 투자로 바뀌는 셈이다. 운용 경로는
    `bench.fillna(0).cumprod()` 로 NaN 없는 지수를 넘기므로 지금은 일어나지 않는다. 그러나 `benchmark_return` 이 없을 때의 폴백
    (`close[config.benchmark]` 원시 가격)은 NaN 을 그대로 넘긴다. `close` 피벗의 인덱스는 "어떤 종목이든 종가가 있는 날"의 합집합이라
    벤치마크에 행이 없는 날짜가 섞이면 NaN 이 생긴다. 이 폴백은 `build_context(benchmark=...)` 를 거치지 않은 컨텍스트(스크립트·
    테스트)에서 탄다. 함수가 NaN 입력을 거부하거나 `ffill` 해야 한다. §5 신규 Low.
  - **엄격 부등호와 평탄 구간**: 지수가 이평과 정확히 같으면 0(현금)이다. 운용 경로의 지수는 벤치마크 상장 전 구간이면
    `fillna(0)` 때문에 1.0 으로 평탄하고, `ma_days` 뒤부터는 `close == ma` 라 0 이 된다 — 벤치마크가 캘린더보다 늦게 시작하면 그
    구간을 현금으로 본다. SPY(1993 상장)와 현 스토어(1994-08-11 또는 1997-12-31 시작)에서는 해당하지 않는다. §5 신규 Low(위 항과 합침).
  - **인덱스 중복**: 날짜 인덱스가 중복되면 `ma.loc[date]` 가 시리즈를 돌려주고 `pd.isna(...)` 결과로 `if` 를 평가하다 `ValueError`
    (ambiguous)로 죽는다(히스테리시스 경로만). 피벗 인덱스는 유일하므로 운용 경로에서는 일어나지 않는다.
  - `ma_days ≤ 0` 은 pandas `rolling` 이 `ValueError` 를 낸다.
- **복잡도**: 벡터 경로 O(D). 히스테리시스 경로는 날짜마다 `.loc` 읽기 2~3회·쓰기 1회의 파이썬 루프, O(D)지만 라벨 조회 상수가 크다
  (D≈7,450, AUDIT B-12). 모듈 독스트링의 "6,000일 루프는 밀리초 단위"는 `.loc` 기반 루프에 대해 낙관적이다(수십~수백 ms 로 추정,
  실측 안 함).

### 4.2 `macro_exposure`

- **동작**: 빈 입력이면 `ValueError`. 신호들을 열로 이어 붙여 외부 조인하고, 결측을 `False`(위험 아님)로 채운 뒤 행 합 k 를 세어
  `reduction ** k` 를 낸다.
- **판단**
  - **결측 = 위험 신호 없음**이라는 채움은 낙관 방향이다. 한 신호의 데이터가 늦게 시작하거나 발표 공백이 있으면 그 구간은 그 신호가
    "괜찮다"고 말한 것으로 처리된다(규칙 §1-b). 결측 구간은 앞값 유지(`ffill`, 발표일 기준 정렬을 전제로) 또는 명시적 경고가 맞다.
  - object 열에 `fillna(False)` 를 하면 pandas 2.x 는 암묵 다운캐스팅 FutureWarning 을 낸다. `scripts/factor_lab.py`·
    `scripts/regime_ic.py` 의 전역 경고 억제(AUDIT 3-10)가 이런 경고를 숨긴다.
  - `reduction` 범위 검증이 없다(1 초과면 위험 신호가 노출을 **늘린다**).
  - 참조 0(D-2). 독스트링은 "어댑터가 붙기 전에 인터페이스를 고정"이라 하지만, 테스트도 없어 인터페이스가 고정되지도 않았다.
  §5 신규 Low.
- **복잡도**: O(D × 신호 수).

### 4.3 `combine_exposures`

- **동작**: 첫 시리즈에서 시작해 나머지를 차례로 외부 조인(`align(join="outer")`), 양쪽 결측을 1.0 으로 채워 곱하고, 마지막에 `[0, 1]`
  로 자른다.
- **운용 경로와의 차이**: AUDIT D-3 은 "파이프라인은 같은 곱 결합을 따로 구현한다"고 적었지만 실제로는 **두 가지가 다르다**.
  (1) `pipeline.FactorPipeline.exposure` 는 첫 시리즈 인덱스로 `reindex`(왼쪽 조인)하고, (2) **클립하지 않는다**. 그래서
  `vol_max_exposure > 1`(레버리지 허용)이면 운용 경로는 1 을 넘는 노출을 그대로 엔진에 넘기고, 테스트가 검증하는 이 함수는 1 로 자른다.
  테스트는 운용 동작이 아닌 복제본을 지키는 셈이다. 현재 설정들은 `vol_max_exposure: 1.0`(또는 `target_vol: null`)이라 결과가 같다.
  파이프라인이 이 함수를 쓰게 하되 클립 정책(레버리지 허용 여부)을 인자로 정해야 한다.
- **엣지 케이스**: 인자 0개면 `exposures[0]` 에서 `IndexError`. 1개면 클립만 한다.
- **복잡도**: O(D × 인자 수).

### 4.4 `volatility_target_exposure`

- **단계별 동작**
  1. `realized = returns.rolling(window, min_periods=window).std(ddof=1) × √ann` — 연율 실현변동성.
  2. `target_vol / realized.where(realized > 0)` — 0·음수(불가능)·NaN 은 NaN.
  3. `.clip(min_exposure, max_exposure)`.
  4. `.fillna(1.0)` — 워밍업과 변동성 0 구간은 1.0.
- **판단**
  - **클립 뒤에 채운다**. `fillna(1.0)` 이 클립 뒤라서 워밍업·무변동 구간의 1.0 은 `[min, max]` 를 벗어날 수 있다. 예를 들어
    `max_exposure=0.8`(상시 디레버리지 설계)이면 처음 63거래일과 무변동 구간은 0.8 이 아니라 1.0 이다. `min_exposure > 1` 인 레버리지
    하한 설계도 마찬가지다. 독스트링의 "관측이 모자란 초기 구간은 1.0(중립)"은 의도된 동작이지만 상·하한 계약과 충돌한다는 점을 적지
    않았다. `fillna(1.0).clip(min, max)` 순서가 계약과 맞다. §5 신규 Low.
  - **실현변동성 0 → 1.0**: 수학적으로는 `target / 0 → ∞ → max_exposure` 여야 하지만 1.0 으로 둔다. 운용 경로에서 지수 평탄 구간
    (벤치마크 상장 전 `fillna(0)` 구간)이면 이 경우가 된다. 보수적 선택이라 문제는 작다.
  - **중간 NaN 이 `window` 동안 1.0 을 강제한다**: `returns` 에 NaN 이 하나 있으면 그 뒤 `window`(63) 행 동안 표준편차가 NaN 이고
    노출이 1.0 이 된다. 운용 경로 입력은 `bench_close.pct_change()`(첫 행만 NaN)라 워밍업과 겹친다. 이 호출은 `fill_method` 를 지정하지
    않아 pandas 2.x 의 `pct_change` 기본 `pad` 지원 중단 FutureWarning 을 낼 수 있다(호출자 `pipeline.py` 쪽 문제).
  - **검증이 없다**: `target_vol ≤ 0` 이면 노출이 0 이하로 계산돼 `min_exposure` 로 잘린다(전 기간 최소 노출). `min > max` 는 pandas
    `clip` 의 하한·상한 역전이라 의미 없는 결과가 된다. `window < 2` 면 `ddof=1` 표준편차가 전부 NaN → 전 기간 1.0. 셋 다 설정 오타로
    조용히 "타이밍 없음"과 같은 결과를 낸다.
- **엣지 케이스 확인(테스트)**: 저변동 시장일수록 높은 노출, 목표 추종, 레버리지 상한, 과거 데이터만 사용, 워밍업 1.0, 하한 유지 —
  모두 `tests/factor/test_vol_target.py` 가 본다.
- **복잡도**: O(D) 벡터 연산.

### 4.5 노출 전환 비용 (이 모듈과 엔진의 경계)

- 이 모듈은 노출만 만든다. 이탈(1→0)·재진입(0→1)은 포트폴리오 전량 매도·매수인데, 엔진은 그 전환에 비용을 물리지 않는다. 변동성
  타깃은 매일 노출을 조금씩 바꾸므로 회전이 더 잦다. E안(편도 20bp)은 왕복마다 약 40bp 가 빠져 있다(AUDIT A 1-2, 재확인 ✓).
  모듈 독스트링이 "휩쏘가 이 전략의 실질 비용이다"라고 쓰면서 그 비용이 백테스트에 없다는 점이 이 결함의 핵심이다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| High | `src/opt_portfolio/factor/backtest/engine.py::run_backtest` (이 모듈의 노출을 적용하는 곳) | 이평 이탈·재진입과 변동성 타깃의 노출 변경에 거래비용이 없다. E안 성과가 낙관 쪽으로 기운다 | A 1-2 |
| Low | `src/opt_portfolio/factor/backtest/timing.py::momentum_exposure` | 입력 중간의 NaN 하나가 `ma_days`(200) 행 동안 노출을 1.0 으로 강제한다(히스테리시스 경로는 내부 상태 "이탈"과 출력 1.0 이 어긋난다). 엄격 `>` 라 평탄 구간(`close == ma`)은 0 이다. 운용 경로는 NaN 없는 지수를 넘겨 잠복이지만 `close` 폴백 경로는 NaN 을 넘길 수 있다 | 신규 |
| Low | `src/opt_portfolio/factor/backtest/timing.py::volatility_target_exposure` | `fillna(1.0)` 이 `clip` 뒤라 워밍업·무변동 구간이 `[min_exposure, max_exposure]` 를 벗어난다(`max_exposure<1` 설계에서 1.0). `target_vol ≤ 0`·`min > max`·`window < 2` 검증이 없어 오타가 "타이밍 없음"처럼 조용히 돈다 | 신규 |
| Low | `src/opt_portfolio/factor/backtest/timing.py::macro_exposure` | 결측 신호를 `False`(위험 없음)로 채우는 낙관 방향 처리, `reduction > 1` 미검증. 참조 0 이라 잠복 | 신규 |
| Low | `src/opt_portfolio/factor/backtest/timing.py::macro_exposure` | 참조 0 | D-2 |
| Medium | `src/opt_portfolio/factor/backtest/timing.py::combine_exposures` · `src/opt_portfolio/factor/pipeline.py::FactorPipeline.exposure` | 테스트는 복제본만 검증한다. 게다가 두 구현은 같지 않다 — 운용 경로는 왼쪽 조인·**클립 없음**, 이 함수는 외부 조인·`[0,1]` 클립. `vol_max_exposure > 1` 이면 결과가 갈린다 | D-3 (보강) |
| Low | `src/opt_portfolio/factor/backtest/timing.py::momentum_exposure` | 히스테리시스 루프의 날짜별 `.loc` 읽기·쓰기(O(D) 파이썬 루프). 독스트링의 "밀리초 단위"는 낙관적 | B-12 |

## 6. 테스트 커버리지

- `tests/factor/test_backtest_optimize.py::TestTiming`
  - `test_exposure_zero_below_ma` — 하락 추세에서 워밍업 이후 0.
  - `test_reentry_hysteresis_delays_reentry` — V자 반등에서 k=10 복귀가 즉시 복귀보다 늦다(≥ 9일).
  - `test_combined_exposure_is_product` — `combine_exposures` 의 곱(운용 경로가 아닌 복제본).
- `tests/factor/test_backtest_optimize.py::TestEngine::test_zero_exposure_flattens_portfolio` — 노출 0 이면 수익이 평평하다(엔진 쪽).
- `tests/factor/test_vol_target.py::TestVolatilityTarget`(6개) — 저변동 > 고변동 노출, 목표 추종, 상한(1.5), 과거만 사용, 워밍업 1.0,
  하한 0.2 유지.
- **공백**
  - `momentum_exposure`: 중간 NaN, 평탄 구간(`close == ma`), 워밍업 경계(`ma_days − 1` 행까지 1.0), `reentry_days=1` 과 0 의 동치, 인덱스
    중복 — 없음.
  - `volatility_target_exposure`: `max_exposure < 1` 에서 워밍업 값, `target_vol ≤ 0`·`min > max`·`window < 2` — 없음.
  - `pipeline.FactorPipeline.exposure`(운용 결합 경로)와 `combine_exposures` 의 동치·클립 차이 — 없음.
  - `macro_exposure` — 테스트 0.
  - 노출 전환 비용(A 1-2) — 없음.
