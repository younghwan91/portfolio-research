# `src/opt_portfolio/taa/backtest.py` — 심층 코드 리뷰·데이터 흐름 명세

기준 커밋 `5825a3d`(브랜치 `docs/deep-file-reviews`). 코드는 실행하지 않고 읽기만으로 검토했다. 감사 ID 는
`AUDIT_MASTER.md`(2026-12-06)의 절 번호다.

## 1. 역할과 위치

- **서브시스템:** TAA(ETF 전술적 배분). 월별 리밸런싱 엔진이며, 9개 사전등록 구성(`taa/registry.py`)이 전부 이
  모듈의 세 진입점(`run_backtest`·`run_with_ma_overlay`·`run_with_tranches`) 중 하나를 탄다.
- **이 모듈을 import 하는 곳**(grep `taa.backtest`·`from .backtest`):
  - `src/opt_portfolio/taa/evaluate.py` — `run_backtest`·`run_with_ma_overlay`·`run_with_tranches`
  - `tests/taa/test_backtest.py` — `run_backtest`
  - `tests/taa/test_variants.py` — `BacktestOutput`·`_build_tranche_sleeves`·세 진입점
  - `scripts/run_taa.py` 는 직접 부르지 않고 `evaluate_all` 을 거친다.
- **이 모듈이 import 하는 것:** `dataclasses.dataclass`, `numpy`, `pandas`, 같은 패키지의
  `taa.signals`(`momentum_13612w`·`sma_ratio`·`to_monthly`), `taa.strategy`(`StrategySpec`·`is_defensive`·
  `select_weights`).
- **격리 규칙:** 준수한다. `factor/`·`strategies/`·`analysis/`·`core/` 를 import 하지 않는다. TAA 의 유일한
  예외(`factor.research.overfitting`)는 이 파일이 아니라 `taa/evaluate.py` 가 쓴다. 다만 `opt_portfolio` 패키지
  루트가 레거시 VAA 전체를 즉시 import 하므로(B-10) `taa.backtest` 를 import 하면 yfinance·matplotlib 까지 로드된다
  — 이 파일의 결함은 아니다.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `BacktestOutput` | frozen dataclass | `returns: Series, equity: Series, selections: Series, defensive_ratio: float` | `returns` 는 **월별** 순수익률(비용 차감 후), 인덱스는 **실현 월말**. `equity` 는 원소가 하나 더 많다(진입 시점 원금 10,000 이 맨 앞). `selections` 는 실현 월별 보유 티커를 쉼표로 이은 문자열. `defensive_ratio` 는 방어 국면 비율(0..1) |
| `run_backtest` | 함수 | `(spec, daily, start=None, end=None, cost_bps=10.0) -> BacktestOutput` | 입력 `daily` 는 일별 배당조정 가격 패널(date × ticker). 신호는 t 월말, 수익은 t+1 월. 비용은 편도 `cost_bps` × 회전(Σ abs(Δw)). 연율화 없음, rf 없음 |
| `run_with_ma_overlay` | 함수 | `(spec, daily, benchmark="SPY", ma_days=200, **kwargs) -> BacktestOutput` | `run_backtest(spec, daily, **kwargs)` 결과 위에 벤치마크 200일 이평 판정을 얹는다. 판정 실패 월은 수익 0(현금, 이자 없음) |
| `run_with_tranches` | 함수 | `(spec, daily, n_tranches=4, ma_overlay=False, benchmark="SPY", ma_days=200, start=None, end=None, cost_bps=10.0) -> BacktestOutput` | 신호 관측일을 0·5·10·15 영업일 앞당긴 슬리브 n 개의 월수익을 산술평균한다. `ma_overlay=True` 면 슬리브마다 오버레이 후 평균 |
| `_TRANCHE_OFFSET_DAYS` | 상수 | `5` | 슬리브 k 의 관측 지연 = k × 5 행(거래일) |
| `_equity_from_returns` | 내부 함수 | `(returns, entry_date) -> Series` | 원금 10,000 을 `entry_date` 에 붙이고 `(1+r).cumprod()×10,000` 을 잇는다 |
| `_run_backtest_core` | 내부 함수 | `(spec, mom, sel, fwd, month_index, start, end, cost_bps) -> BacktestOutput` | 신호(`mom`·`sel`)와 실현(`fwd`)을 따로 받는 실제 루프 |
| `_ma_overlay_from_base` | 내부 함수 | `(base, signal_daily, benchmark, ma_days) -> BacktestOutput` | 판정용 가격 패널과 실현 수익의 출처를 분리한 오버레이 |
| `_build_tranche_sleeves` | 내부 함수(테스트가 직접 호출) | `(spec, daily, n_tranches, ma_overlay, benchmark, ma_days, start, end, cost_bps) -> list[BacktestOutput]` | 평균 전 슬리브 목록 |

- **주기:** 입력 일별 → 내부 전부 월말(`resample("ME")`). 출력 월별.
- **연율화·rf:** 이 모듈은 연율화도 rf 차감도 하지 않는다. 지표 계산은 `taa/evaluate.py::summarize`(연 12, rf 없음).
- **비용 단위:** `cost_bps` 는 "비중 1 단위를 움직일 때"의 bp 다. 회전을 Σ abs(w_new − w_prev) 로 세므로 A→B 전량 교체는
  회전 2 = 2 × `cost_bps` 다. 곧 `cost_bps` 는 **편도** 비용이고 왕복은 그 두 배다.

## 3. 데이터 흐름

```text
daily (일별 closeadj, date × ticker, 상장 전 NaN)
  │ to_monthly = resample("ME").last()           ← 월 안의 마지막 "유효값" (NaN 은 건너뜀)
  ▼
monthly (월말 × ticker)
  ├─ momentum_13612w(monthly) → mom  (12·r1 + 4·r3 + 2·r6 + 1·r12, pct_change(fill_method=None))
  ├─ sma_ratio(monthly, 13)    → sel  (p_t / mean(p_{t-12..t}))
  └─ pct_change(fill_method=None).shift(-1) → fwd  (fwd[t] = p_{t+1}/p_t − 1)
  ▼
_run_backtest_core
  usable = mom 에서 spec.tickers() 중 하나라도 NaN 인 행 제거 → start/end 로 자름     ← 행 탈락, 로그 없음
  for date in usable:
      마지막 월(다음 달 없음) → continue                                              ← 1행 탈락(정상)
      weights = select_weights(spec, mom, sel, date)
      선택 종목의 fwd 가 NaN → ValueError (조용한 절단 금지)
      gross = Σ w·fwd[date]
      turnover = Σ abs(w − prev), cost = turnover · cost_bps / 1e4
      returns[month_index[pos+1]] = gross − cost
  ▼
BacktestOutput(returns 월별, equity = [10,000 @ 첫 date] + cumprod, selections, defensive_ratio)
```

- **정렬:** `fwd` 의 인덱스와 `month_index` 는 같은 `monthly.index` 에서 나오고 `resample("ME")` 는 빈 달도 행으로
  만들므로 `month_index[pos+1]` 은 항상 바로 다음 달력월이다. 신호 t 월말 → 실현 t+1 월말 라벨로 룩어헤드가 없다.
- **행이 사라지는 곳과 로깅 여부(규칙 §1):**
  1. `to_monthly` 의 `.last()` 는 월말 결측을 직전 유효값으로 대체한다 — 월 전체가 비어야만 NaN 이 된다. 로그 없음.
  2. `usable = mom.dropna(how="any", subset=needed)` — 필요한 티커 **하나라도** 13612W 가 NaN 인 달은 통째로 루프에서
     빠진다. 워밍업 12개월은 정상이지만, 구간 중간의 결측 월도 같은 경로로 조용히 빠진다(§5 신규-1). 로그 없음.
  3. 마지막 달 `continue` — 정상.
  4. 선택 종목 `fwd` NaN — 예외(양호).
- **오버레이 흐름:** `signal_daily[benchmark]` → `rolling(ma_days, min_periods=ma_days).mean()` → `close > ma`(일별 bool)
  → `resample("ME").last()` → `shift(1)`(t 월말 판정을 t+1 실현 행으로) → `reindex(base.returns.index)` →
  `base.returns.where(aligned, 0.0)`.
- **트랜치 흐름:** 슬리브 k 의 신호 패널 = `daily.shift(k·5)` → 같은 신호 파이프라인. `fwd` 와 `month_index` 는 원본
  `daily` 에서 한 번만 만들어 모든 슬리브가 공유한다. 슬리브 수익 인덱스의 교집합(`common`)으로 자른 뒤 산술평균한다.

## 4. 심층 리뷰

### 4.1 `BacktestOutput`

- 네 필드의 frozen dataclass. `equity` 가 `returns` 보다 1 원소 길다는 불변식을 docstring 이 명시하고,
  `tests/taa/test_variants.py::TestEquityConvention` 이 세 진입점 전부에서 고정한다.
- `selections` 는 쉼표 문자열이다 — 비중 정보는 없고 동일가중이라는 사실(`select_weights`)에 기대어 해석해야 한다.
  BIL 이 여러 번 대체되어 비중이 2/3 가 되어도 문자열에는 `BIL` 한 번만 나온다(`sorted(weights)` 가 dict 키라서).
- frozen 이지만 내부 `pd.Series` 는 가변이다 — 호출자가 `out.returns.iloc[0] = …` 하면 그대로 바뀐다.

### 4.2 `_equity_from_returns`

```text
growth = (1 + returns).cumprod() * 10_000
equity = concat([Series([10_000], index=[entry_date]), growth])
```

- 원금 시점을 앞에 붙여 `equity[-1] == equity[0]·Π(1+r)` 가 성립한다. 첫 달 손실이 MDD 에 잡힌다
  (`docs/taa/01-results.md` §4-5 의 수정).
- `entry_date` 와 `returns.index[0]` 사이에는 정확히 한 달 간격이 있다고 가정하지만 검사하지 않는다. 트랜치에서는
  이 가정이 깨질 수 있다(§4.7).
- 복잡도 O(T).

### 4.3 `_run_backtest_core`

단계별 동작:

1. `needed = spec.tickers()` — 카나리아·공격·방어·현금·정적 비중 티커의 합집합(정렬).
2. `usable = mom.dropna(how="any", subset=needed).index` — 13612W 가 전부 정의된 월만 남긴다. `sel`(SMA13)의 NaN
   여부는 보지 않는다. 13612W 는 13개 월말가(인덱스 0..12)가, SMA13 도 13개가 필요해 워밍업 길이는 같다. 그러나
   구간 중간에 `sel` 만 NaN 인 경우(롤링 창 안의 결측)는 걸러지지 않는다(`taa/strategy.py` 리뷰 참조).
3. `start`·`end` 필터. 빈 결과면 `ValueError` — 양호.
4. 루프: `pos = month_index.get_loc(date)`; 다음 달이 없으면 건너뛴다. `realization_date = month_index[pos+1]`.
5. `weights = select_weights(spec, mom, sel, date)` — 합 1.0 인 dict.
6. **결측 검사:** `missing = [t for t in weights if not np.isfinite(nxt[t])]` 가 비어 있지 않으면 예외.
   선택되지 않은 티커의 결측은 검사하지 않는다(그 달 수익에 안 들어가므로 정상).
7. `gross = Σ w_t · fwd_t` — 월초 비중으로 한 달 보유한 단순 가중합. 월중 리밸런싱은 없다(월별 전략이므로 정확).
8. **비용:** `turnover = Σ_{t∈W∪P} abs(w_t − p_t)`, `cost = turnover × cost_bps / 1e4`. `prev` 는 **직전 목표 비중**이다.
   한 달 보유 뒤 가격 변동으로 드리프트한 실제 비중이 아니다. 그래서
   - 정적 60/40 은 매달 60/40 으로 되돌리는 실제 매매가 있는데도 회전 0, 비용 0 이다.
   - 동적 전략도 같은 종목을 유지하면 드리프트 복원 비용이 0 이다.
   docstring 은 "매달 물리면 기준선이 부당하게 불리"하다는 이유로 의도된 선택이라고 적었지만, 드리프트 복원은 실제
   거래다. 방향은 낙관(규칙 §1-b)이고 크기는 월 드리프트 수준(ETF, 10bp)이라 작다(§5 신규-5).
   첫 달은 `prev = {}` 라 회전 1(편도 진입) — 진입 비용은 문다. 마지막 청산 비용은 없다.
9. 비용은 실현 월 수익에서 뺀다(`gross − cost`). 비용 시점과 신호 시점이 같은 월말이라 정확하다.
10. `entry_date` 는 첫 회전 시점(`date`)이다.
11. `defensive_flags` 는 `is_defensive(spec, mom, date)` — 정적 스펙은 카나리아가 비어 항상 False.
12. 결과 조립: `returns` 이름은 `spec.name`. `entry_date is None`(루프가 한 번도 수익을 기록하지 않음)이면 원금 없는
    `(1+returns).cumprod()·1e4` — 이때 `returns` 가 비어 있으므로 빈 equity 가 나온다. **예외를 던지지 않는다.**
    `usable` 이 마지막 달 하나뿐일 때만 생기는 경로다(§5 신규-8).

엣지 케이스:

- `fwd` 에 선택 티커 열이 없으면 `KeyError`(시끄럽다).
- `usable` 이 비연속이면(중간 결측) 출력 `returns` 인덱스에 구멍이 생긴다. `prev` 는 구멍 이전 비중으로 남아
  다음 회전이 구멍을 건너뛴 비중 변화로 계산된다. 구멍 달의 수익은 0 도 아니고 보유도 아니고 **존재하지 않는다.**
- 복잡도: O(T·K), T = 월 수(≈230), K = 스펙 티커 수(≤ 23). `fwd.loc[date]`·`select_weights` 의 `.loc` 이 지배적이지만
  T 가 작아 무시할 만하다.

### 4.4 `run_backtest`

```text
monthly = to_monthly(daily)
mom = momentum_13612w(monthly); sel = sma_ratio(monthly, 13)
fwd = monthly.pct_change(fill_method=None).shift(-1)
```

- `fill_method=None` 으로 pad 경고와 0% 둔갑을 막는다(양호).
- `daily` 는 검증하지 않는다 — 인덱스가 `DatetimeIndex` 가 아니면 `resample` 이 `TypeError` 를 낸다(시끄럽다).
- 기본 `cost_bps=10.0`. `scripts/run_taa.py::COST_BPS` 도 10.0. 설계 문서(`2026-08-17-taa-strategy-design.md` 비용
  민감도 행)는 "왕복 10bps 기본"이라 적었지만 코드는 편도 10bp(왕복 20bp)다 — 코드가 보수적인 방향으로 어긋난다
  (§5 신규-9).

### 4.5 `_ma_overlay_from_base`

1. `ma = signal_daily[benchmark].rolling(ma_days, min_periods=ma_days).mean()`.
2. `(signal_daily[benchmark] > ma)` — **`ma` 가 NaN 이면 비교 결과가 False(현금)다.** 주석은 "판정을 못 내리는 첫
   구간은 투자 상태로 기본 처리"라고 하지만, 그 처리(`fillna(True)`)는 `shift(1)` 이 만든 첫 행 하나에만 적용된다.
   - 첫 `ma_days` 행 동안은 현금으로 판정된다. 벌크의 가격 패널은 1997-12-31 에 시작하므로(`01-results.md` §0 실행
     로그) 이 구간은 공통 구간(2008-07~)보다 훨씬 앞에서 끝나 결과에 영향이 없다.
   - 벤치마크 열에 구간 중간 NaN 이 하루라도 있으면 `min_periods=200` 때문에 이후 200행 동안 `ma` 가 NaN 이고, 약
     10개월이 **경고 없이 현금**이 된다(규칙 §1). 18개 ETF 의 합집합 달력에서 SPY 만 빠진 날이 생기면 발생한다.
     (§5 신규-4)
3. `.resample("ME").last()` — bool 열에는 NaN 이 없으므로 그 달 마지막 행의 판정이다. 빈 달은 NaN 이 된다.
4. `.astype("boolean").shift(1).fillna(True).astype(bool)` — nullable boolean 으로 silent-downcasting 경고를 피한다.
   t 월말 판정이 t+1 행으로 간다. `base.returns` 의 인덱스(실현 월말 t+1)와 맞다 — 룩어헤드 없음.
5. `aligned = invested.reindex(base.returns.index)…fillna(True)` — 인덱스 불일치도 "투자"로 채운다.
6. `returns = base.returns.where(aligned, 0.0)` — 현금 달은 수익 0. **세 가지가 함께 사라진다:**
   - 현금 전환(전량 매도)과 복귀(전량 매수) 비용 — A 1-12.
   - base 가 그 달에 이미 뺀 회전 비용도 0 으로 덮인다.
   - 현금 이자(BIL 수익)가 없다 — 이쪽은 비관 방향이다. 2008~2026 평균 단기금리 약 1% 내외라 현금 달 비중만큼
     CAGR 을 깎는다. 비용 면제(낙관)와 이자 0(비관)이 반대 방향으로 섞여 순효과를 코드만으로는 모른다.
7. 복귀 달의 base 회전은 "현금 직전 base 비중 → 복귀 비중"으로 계산된다. 실제는 0 → 복귀 비중(회전 1)이다.
8. `equity` 는 base 의 진입 시점을 물려받는다. `selections` 는 현금 달을 `"CASH"` 로 덮는다. `defensive_ratio` 는
   base 값을 그대로 둔다 — 오버레이 현금 달은 방어 비율에 들어가지 않는다(§5 신규-6).
- 복잡도 O(D) (D = 일 수, ≈7,200).

### 4.6 `run_with_ma_overlay`

- `run_backtest(spec, daily, **kwargs)` 후 `_ma_overlay_from_base(base, daily, benchmark, ma_days)`.
- `**kwargs: object` + `# type: ignore[arg-type]` — mypy 가 키 오타를 못 잡지만 런타임 `TypeError` 로 드러난다.
- docstring 은 "효과가 없거나 마이너스일 수 있다"는 사전 예상을 적어 두었고 결과(`01-results.md` 예상 2)는 반대로
  나왔다. docstring 은 예상의 기록이므로 틀린 것은 아니지만, 결과와 다르다는 표시가 없다.

### 4.7 `_build_tranche_sleeves`

1. `monthly`·`month_index`·`fwd` 를 원본 `daily` 에서 한 번 만든다.
2. 슬리브 k: `signal_daily = daily.shift(k·5)` — **행 단위** 이동이라 "5 영업일"은 합집합 달력의 5 행이다. 양의 shift 는
   과거 값을 끌어오므로 룩어헤드가 없다.
3. `to_monthly(signal_daily)` → 월말 라벨의 값은 실제 월말보다 k·5 행 이른 가격이다. `mom_k`·`sel_k` 계산.
4. `_run_backtest_core(spec, mom_k, sel_k, fwd, month_index, …)` — **실현(fwd)과 체결 시점은 모든 슬리브가 같은
   월말이다.**
5. `ma_overlay` 면 슬리브별 `_ma_overlay_from_base(sleeve, signal_daily, …)`.

방법론 검토:

- 슬리브 사이에 다른 것은 **신호의 나이**뿐이다. 모든 슬리브가 같은 월말 종가에 체결하고 같은 월말까지 보유한다.
  timing luck 의 주된 원천은 "어느 날 체결하는가"인데 그것은 분산되지 않는다. 지금 구현은 "관측 지연이 다른 신호의
  앙상블"이다. docstring 은 이를 정확히 적었지만(`슬리브가 다른 건 "언제 신호를 관측하는가" 뿐`),
  `docs/taa/01-results.md` §3 은 재구현을 "리밸런싱 시점만 슬리브마다 다르게 배치"라고 적는다 — 문서와 코드가
  어긋난다(§5 신규-3). 설계 문서의 강건성 항목("리밸런싱일을 월중 1~21일로 바꿔가며")도 실행되지 않았다.
- k=3 슬리브는 15 거래일(약 3주) 묵은 신호로 매매한다. 룩어헤드는 없지만 정보가 늦다 — 트랜치 수익이 낮아지는 쪽의
  편향이다.
- 슬리브별 `_run_backtest_core` 가 독립적으로 `usable` 을 정하므로 슬리브마다 시작 월이 다를 수 있다(시프트된 패널의
  첫 유효 월말이 늦어질 수 있음).
- 복잡도 O(n_tranches · (D + T·K)).

### 4.8 `run_with_tranches`

1. 슬리브 목록을 만든다.
2. `common` = 슬리브 `returns.index` 의 교집합. **교집합으로 줄어든 행 수를 로그로 남기지 않는다**(규칙 §1, §5 신규-7).
3. `returns = Σ_k r_k.reindex(common) / n_tranches` — 월마다 슬리브 수익을 산술평균한다. 이는 매월 말 슬리브 사이
   자본을 다시 1/n 로 맞추는 것과 같다(슬리브 간 재조정을 비용 없이 하는 셈). 진짜 트랜치(슬리브 자본이 각자 드리프트)
   와는 다르다. 크기는 작다.
4. `assert isinstance(returns, pd.Series)` — `sum()` 의 타입 좁히기용. `python -O` 에서는 사라진다(무해).
5. `equity = _equity_from_returns(returns, outs[0].equity.index[0])` — 진입 시점을 슬리브 0 에서 가져온다. 다른 슬리브가
   늦게 시작해 `common[0]` 이 슬리브 0 의 첫 실현 월보다 늦으면, 원금 시점과 첫 수익 사이에 한 달 이상의 간격이 생긴다.
   수치(MDD·최종값)에는 영향이 없고 라벨만 어긋난다.
6. `selections` 는 슬리브 0 것만, `defensive_ratio` 는 슬리브별 **전체 구간** 비율의 평균이다(공통 구간이 아니다).
- `n_tranches <= 0` 이면 `outs` 가 비어 `outs[0]` 에서 `IndexError`. `n_tranches` 는 호출부에서 기본 4 만 쓰인다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Medium | `taa/backtest.py::_ma_overlay_from_base` | 현금 전환·복귀 비용이 없고, base 가 그 달 뺀 회전비용도 `where(aligned, 0.0)` 로 사라진다. 현금 이자도 0 이라 비관 요인과 섞인다 | A 1-12 |
| Medium | `taa/backtest.py::_run_backtest_core` | `usable = mom.dropna(how="any", subset=needed)` 가 구간 중간에 **보유하지 않은** 티커 하나의 결측 월말가 때문에 생긴 NaN 달을 조용히 건너뛴다. 13612W 가 1·3·6·12개월 차분이라 결측 월 하나가 최대 5개 결정월(t, t+1, t+3, t+6, t+12)을 지운다. 출력 `returns` 에 구멍이 생기고 `evaluate_all` 의 교집합이 9개 구성 전부에서 그 달을 지운다. 로그가 없다(규칙 §1). `test_mid_series_missing_price_raises…` 는 정적 SPY 스펙이라 보유 티커 경로만 검사한다 | 신규-1 |
| Medium | `taa/backtest.py::_build_tranche_sleeves` | 슬리브는 신호 관측 지연만 다르고 체결·실현 시점은 모두 같은 월말이다. 체결일 timing luck 은 분산되지 않는다. `docs/taa/01-results.md` §3 의 "리밸런싱 시점만 슬리브마다 다르게 배치"는 코드와 다르다 | 신규-3 |
| Low | `taa/backtest.py::_ma_overlay_from_base` | `close > ma` 에서 `ma` 가 NaN 이면 False(현금)다. 주석의 "판정 불가 구간은 투자로 기본 처리"는 `shift` 가 만든 첫 행에만 해당한다. 벤치마크 열에 결측이 하루라도 있으면 `min_periods=ma_days` 때문에 약 200 거래일이 경고 없이 현금이 된다 | 신규-4 |
| Low | `taa/backtest.py::_run_backtest_core` | 회전을 직전 **목표** 비중 대비로 계산한다. 드리프트 복원 매매(정적 60/40 의 월간 재조정 등) 비용이 0 이다. 낙관 방향(규칙 §1-b), 크기는 작다 | 신규-5 |
| Low | `taa/backtest.py::_ma_overlay_from_base` | 오버레이 현금 달이 `defensive_ratio` 에 반영되지 않는다(base 값 그대로) | 신규-6 |
| Low | `taa/backtest.py::run_with_tranches` | 슬리브 교집합(`common`)으로 줄어든 행 수를 로그하지 않는다. 진입 시점은 슬리브 0 것이라 `common[0]` 과 한 달 넘게 벌어질 수 있다 | 신규-7 |
| Low | `taa/backtest.py::_run_backtest_core` | 평가 가능한 월이 마지막 달 하나뿐이면 예외 없이 빈 `returns`·빈 `equity`·`defensive_ratio=0.0` 을 돌려준다 | 신규-8 |
| Low | `taa/backtest.py::run_backtest` | `cost_bps` 는 편도(왕복 = 2배)인데 설계 문서는 "왕복 10bps 기본"이라 적었다. 코드가 보수적인 쪽으로 어긋난다. 문서나 docstring 중 하나를 고쳐 규약을 하나로 둔다 | 신규-9 |
| Low | `taa/backtest.py::run_with_tranches` | 슬리브 월수익 산술평균은 매월 슬리브 자본을 비용 없이 1/n 로 재조정하는 것과 같다. `defensive_ratio` 는 공통 구간이 아니라 슬리브 전 구간 평균이다 | 신규-10 |

Critical·High 신규는 없다.

## 6. 테스트 커버리지

- `tests/taa/test_backtest.py::TestRunBacktest` — 정적 100% SPY 추종, 비용 감소, 진입 후 비용 0, 룩어헤드 없음(값까지
  대조), equity 항등식, 정적 스펙 방어 비율 0, 구간 중간 **보유 티커** 결측의 예외.
- `tests/taa/test_variants.py` — `TestMaOverlay`(폭락 낙폭 감소, 항상 이평 위면 무변화), `TestTranches`(다중 시드 분산
  감소, 단일 슬리브와 다름, 인덱스가 plain 과 같음), `TestTrancheSleeveCorrelation`(슬리브 상관 하한 — §3 의 회귀를 잡는
  유일한 테스트), `TestComposition`(트랜치+이평 합성), `TestEquityConvention`(세 진입점 파라미터화 불변식).
- 빈틈:
  - 보유하지 않은 티커의 중간 결측이 달을 지우는 경로(신규-1)를 검사하는 테스트가 없다.
  - 오버레이 전환 비용(A 1-12)·현금 이자 0 을 고정하는 테스트가 없다.
  - 벤치마크 결측 시 200일 현금화(신규-4) 테스트가 없다.
  - 동적 스펙(BAA·VAA)의 회전·비용 수치를 손계산과 대조하는 테스트가 없다. 정적 스펙만 비용을 검사한다.
  - `n_tranches` 경계값(0, 1)과 슬리브 시작월 불일치(신규-7) 테스트가 없다.
