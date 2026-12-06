# `src/opt_portfolio/factor/backtest/engine.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `fix/audit-critical-high`(커밋 `11fb6e1`, 감사 수정 1커밋). 이 파일과 관련 테스트는 지금 main `0f474bd` 와 내용이 같다
(`git diff 11fb6e1 0f474bd` 결과 없음). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다. 수정 브랜치가 해소한 항목은 "수정됨(PR fix/audit-critical-high)"으로
표시한다. 체결 규약은 `docs/factor-system/05-math-spec.md` §1, 비용 원칙은 `CLAUDE.md` §1·§1-b 를 따른다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진(`factor/`)의 백테스트 층. 합성 스코어 패널을 받아 신호일 t → 체결 t+1 → 수익 t+2~ 규약으로
  일별 순수익률(비용 차감, 타이밍 노출 적용)을 만든다. walk-forward 의 시도·검증 평가도 전부 이 함수 한 곳을 지난다.
  공식 성과(`opt-factor optimize` OOS)가 이 파일의 산출물이다.
- **누가 import 하는가** (`grep -rn "backtest.engine" src scripts tests`):
  - `src/opt_portfolio/factor/pipeline.py` — `BacktestConfig`, `BacktestResult`, `run_backtest`.
    `FactorPipeline.run`(단일 백테스트)과 `FactorPipeline.evaluator` 의 클로저 `evaluate`(walk-forward·PBO)가 `run_backtest` 를 부른다.
    evaluator 는 `returns=self.close.pct_change(fill_method=None)` 를 한 번 만들어 넘긴다.
  - `src/opt_portfolio/factor/holdings.py` — `MIN_COV_OBS`, `_select`(비공개 심볼을 운용 매수 목록이 재사용, A 1-7 참고).
  - `src/opt_portfolio/factor/cli.py` — `BacktestConfig`(설정 JSON → 데이터클래스).
  - `src/opt_portfolio/factor/report.py` — `BacktestResult`(티어시트).
  - 테스트: `tests/factor/test_backtest_optimize.py`, `test_no_trade_band.py`, `test_production.py`, `test_quant_math.py`,
    `test_audit_fix_research.py`.
- **무엇을 import 하는가**: `dataclasses`, `numpy`, `pandas`, `opt_portfolio.config.RISK_FREE_RATE`(격리 규칙 밖, 3-C),
  `factor.backtest.costs.CostModel`, `factor.portfolio.weights.{cap_sector_weights, compute_weights}`.
- **import 시 부작용**: 없다. 다만 `opt_portfolio.config` 를 거치며 패키지 루트 `opt_portfolio/__init__.py` 가 레거시 VAA 를
  싣는다(B-10).

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `MIN_COV_OBS` | 상수 | `= 60` | 공분산 스킴이 요구하는 결측 없는 트레일링 관측 일수. 미달이면 `_weights_for` 가 `equal` 로 폴백 |
| `BacktestConfig` | `@dataclass(frozen=True)` | `n_stocks=20, rebalance="ME", weighting="equal", max_weight=0.10, cov_window=252, cost=CostModel(), ir_scale=0.03, view_confidence=0.5, max_sector_weight=1.0, hold_multiple=1.0` | 전략 정의이자 PO 탐색 공간. `rebalance` 는 pandas 오프셋 별칭(`ME`·`QE`·`W-FRI`). `max_weight` 는 종목당 비중 상한(비율). `cov_window` 는 거래일 수. `max_sector_weight=1.0` 은 제약 없음. `hold_multiple<1.0` 이면 `ValueError` |
| `BacktestResult` | `@dataclass` | `returns, equity, holdings, turnover, exposure` | `returns`: 평가 구간 일별 순수익률(비용·노출 반영, 단위 비율). `equity`: `cumprod(1+returns)`(첫 값은 1.0 이 아니라 `1+r₀`). `holdings`: 신호일 × 종목 목표 비중(드리프트 전). `turnover`: 신호일별 `Σ abs(Δw) / 2`. `exposure`: 평가 구간에 적용된(1일 시프트 후) 노출 |
| `BacktestResult.stats` | 메서드 | `(periods_per_year=252, risk_free_rate=RISK_FREE_RATE) -> dict[str, float]` | 연율화 지표 dict. Sharpe·Sortino 는 초과수익(`rf/ann` 차감) 규약. 관측 2개 미만이면 `{}` |
| `rebalance_dates` | 함수 | `(calendar: DatetimeIndex, freq: str) -> DatetimeIndex` | 각 주기의 **마지막 실제 거래일**(라벨 날짜가 아니라 값) |
| `run_backtest` | 함수 | `(close, scores, config, *, universe=None, market_caps=None, exposure=None, sectors=None, start=None, end=None, returns=None) -> BacktestResult` | 입력: `close` 일별 수정 종가(date × ticker, 폐지 후 NaN), `scores` 신호 격자 스코어(클수록 좋음), `universe` 불리언 마스크(일별), `market_caps` 달러 시총(일별), `exposure` 판정일 기준 노출(0~1 이상), `sectors` 종목 → 섹터. 출력은 `[start, end]` 의 일별 순수익률. 비용: 리밸런싱 `rebalance_cost(abs(Δw))`(선형 15bp 기본) + 노출 전환 `abs(Δexposure) × linear_rate`. 빈도: 일별. rf 는 수익률에 반영하지 않는다(현금 = 0%) |
| `select_with_band` | 함수 | `(row, held, n, hold_multiple=1.0) -> pd.Series` | 매매 유예구간 상위 n 선정. 보유 종목은 `round(n × hold_multiple)` 위 안이면 유지 |
| `_select` | 비공개(외부 사용) | `(scores, close, universe, date, n) -> pd.Series` | `date` 이하 가장 최근 스코어 행에서 그날 가격이 있고 유니버스에 든 종목의 상위 n. `holdings.py` 가 import |

비용 모델 요약: 리밸런싱 비용은 체결일 수익률에서, 노출 전환 비용은 새 노출이 적용되는 날 수익률에서 뺀다. √충격항은
`adv_dollars` 를 넘기지 않으므로 이 엔진에서는 **항상 0**이다(`costs.py` 리뷰의 Medium 신규와 같은 지적).

## 3. 데이터 흐름

```text
close(D×N) ──pct_change(fill_method=None)──► rets(D×N)   (또는 호출자가 준 returns)
   │
   ├─ span = calendar ∩ [start, end]          (3일 미만이면 ValueError)
   ├─ rb_dates = rebalance_dates(span, freq), rb_dates < span[-1]
   │    └─ start 가 있고 rb_dates[0] > span[0] 이면 span[0] 을 맨 앞에 삽입   ← 1-3 수정
   ├─ exp_applied = exposure.reindex(calendar).ffill().shift(1).fillna(1.0)
   │
   └─ for 신호일 t in rb_dates:
        pool     = _select(scores, close, universe, t, max(n, int(n·hm)))   # 비면 continue
        selected = select_with_band(pool, held, n, hm)                      # 비면 continue
        new_w    = _weights_for(selected, rets, caps, t, config, sectors)   # 합 1
        exec     = calendar[pos(t)+1]                                       # t+1 체결
        seg      = (exec, calendar[pos(다음 신호)+1]]                       # t+2 ~ 다음 체결일
        traded   = abs(new_w − current_w)  → turnover = Σ/2, cost = Σ·linear_rate
        port_ret[exec] −= cost
        seg_ret, current_w = _drift_segment(new_w, rets.loc[seg])
        port_ret[seg ∩ span] += seg_ret
   │
   ├─ net = port_ret × exp_applied[span]
   ├─ first_exec 이후: net −= abs(Δexp_applied) × linear_rate                ← 1-2 수정
   └─ equity = cumprod(1 + net)
```

**단계별 계약.**

1. **수익률.** `pct_change(fill_method=None)` 는 NaN 다음 날의 수익률도 NaN 으로 만든다. 폐지 이후 NaN 은 의도대로 유지되지만,
   일시 거래정지 후 재개일의 갭 수익률도 영구히 사라진다(A 1-13, 미수정).
2. **평가 구간.** `start`·`end` 는 포함 경계다. 신호·공분산은 구간 이전 데이터를 쓸 수 있다(`_select` 의 `searchsorted`,
   `_weights_for` 의 `rets.loc[:date]`).
3. **신호일.** `rebalance_dates` 의 마지막 거래일. 구간 마지막 날 신호는 체결할 날이 없어 버린다. 수정 브랜치는 `start` 가
   주어지고 첫 신호일이 구간 첫날보다 늦으면 `span[0]` 을 신호일로 넣는다 — walk-forward test 폴드가 첫 월말·분기말까지
   현금으로 이어 붙던 문제(A 1-3)를 없앤다.
4. **노출.** 판정일 t 의 노출이 t+1 수익에 적용된다. 노출 시계열이 시작되기 전 날짜는 `fillna(1.0)` 로 완전 투자로 본다.
5. **선정.** 스코어 행은 `date` 이하 가장 최근 행. 그날 가격이 없는 종목(정지·폐지)과 유니버스 밖 종목을 뺀다.
   **행이 줄어드는 지점**: `dropna`(스코어 결측), 가격 결측, 유니버스 거짓, 상위 n 절단 — 모두 로그가 없다(설계상 정상 필터).
   후보가 0 이면 그 신호일을 통째로 건너뛰고 직전 세그먼트도 끝나 수익이 0 이 된다(A 1-14, 미수정, 로그 없음).
6. **비중.** 공분산 스킴은 결측 없는 관측이 60일 미만이면 `equal` 로 폴백(로그 없음). 섹터 상한은 마지막에 적용.
7. **비용.** `traded = abs(new_w − current_w)`(current_w 는 직전 세그먼트 끝의 드리프트 비중). 선형 비용
   `Σ traded × (commission_bps + slippage_bps)/1e4` 를 체결일 수익률에서 뺀다. 이 차감분도 나중에 노출을 곱받는다.
8. **드리프트.** 세그먼트 안에서 종목별 누적곱으로 비중이 변하고, 세그먼트 끝 비중이 다음 회전율의 기준이 된다.
   폐지(NaN) 종목은 수익률 0 으로 동결 — 마지막 관측가로 현금화한 것과 같다.
9. **노출 적용과 전환 비용.** `net = port_ret × e_t`. 첫 체결일 이후 `abs(e_t − e_{t−1}) × linear_rate` 를 뺀다.
   노출이 일정하면 차감이 0 이라 수정 전과 비트 단위로 같다(`TestExposureSwitchCost::test_constant_exposure_is_unchanged`).

## 4. 심층 리뷰

### 4.1 모듈 독스트링

체결 규약(신호 t 종가 → 체결 t+1 종가 → 수익 t+2 부터)과 드리프트·폐지 처리 원칙을 적는다. 코드와 일치한다. 다만
"상장폐지 종목은 마지막 관측가로 청산"이라는 문장은 일시 정지 종목에도 똑같이 적용되어, 재개 후 수익은 다시 귀속되지만
공백을 건너뛴 갭은 사라진다는 사실(A 1-13)을 적지 않는다. 노출 전환 비용(수정 브랜치 추가)도 독스트링이 아니라
`run_backtest` 독스트링에만 있다.

### 4.2 `MIN_COV_OBS`

60 거래일. `_weights_for` 와 `holdings.py` 가 함께 쓴다. 판정 기준은 `window.dropna(how="any")` 의 행 수라서, 선택 종목 중
하나라도 신규 상장이면 창 전체가 짧아져 공분산 스킴이 통째로 `equal` 로 바뀐다. 의도된 보수적 폴백이지만 로그가 없어
"hrp 로 돌렸다"고 믿은 실험의 일부 리밸런싱이 실제로는 동일가중일 수 있다.

### 4.3 `BacktestConfig`

- 동결 데이터클래스라 `dataclasses.replace(base.backtest, **bt_kwargs)` 로 시도마다 새 인스턴스를 만든다(pipeline evaluator).
- `__post_init__` 은 `hold_multiple ≥ 1.0` 만 검사한다. `n_stocks ≤ 0`, `max_weight ≤ 0` 또는 `max_weight × n_stocks < 1`(실현 불가능한
  상한), `cov_window < MIN_COV_OBS`(공분산 스킴이 영원히 `equal` 로 폴백), 알 수 없는 `rebalance`·`weighting` 문자열은
  검사하지 않는다. 잘못된 `rebalance` 는 `resample` 에서, 잘못된 `weighting` 은 `compute_weights` 에서 예외가 나므로 시끄럽게
  실패하지만, `cov_window < 60` 은 조용히 `equal` 이 된다.
- `cost` 의 `impact_coeff`·`portfolio_value` 를 설정해도 엔진이 ADV 를 넘기지 않아 효과가 없다(§5, `costs.py` 리뷰와 중복).

### 4.4 `BacktestResult` / `BacktestResult.stats`

계산(`r = returns.dropna()`, `ann = periods_per_year`):

```text
cum      = Π(1 + r)
years    = len(r) / ann
vol      = std(r, ddof=1) · √ann
excess   = r − rf/ann
sharpe   = mean(excess) / std(r, ddof=1) · √ann          (vol > 0 일 때)
downside = std(r[r<0], ddof=1) · √ann                    (음수 수익이 있을 때)
sortino  = mean(excess) · ann / downside                 (downside > 0 일 때)
dd       = min(equity / cummax(equity) − 1)
cagr     = cum^(1/years) − 1
calmar   = cagr / abs(dd)                                (dd < 0 일 때)
```

- Sharpe 는 `walkforward.annualized_sharpe` 와 같은 식이다(`TestSharpeConvention::test_backtest_stats_sharpe_matches_walkforward`).
- **Sortino 의 하방 편차가 표준 정의가 아니다.** 표준 하방 편차는 `√(mean(min(r − τ, 0)²))`(전체 표본 기준 반편차)인데, 여기서는
  음수 수익률만 모아 그 평균 둘레의 표준편차를 낸다. 음수 수익의 크기가 고르면 하방 편차가 작게 나와 Sortino 가 부풀고,
  음수 관측이 1개면 `std` 가 NaN 이라 `downside and downside > 0` 이 거짓이 되어 NaN 을 돌려준다. 분자는 초과수익, 분모는
  원시 수익 기준이라 τ 도 일관되지 않다.
- **MDD 의 기준점.** `self.equity` 는 `1+r₀` 에서 시작하므로 첫날 손실은 낙폭에 잡히지 않는다. `taa/evaluate.py` 는 같은 문제를
  "원금 1.0 을 앞에 붙인다"로 고쳤다(그쪽 독스트링에 실측 MDD −9.72% → −11.33% 사례). 팩터 엔진은 신호 대기·체결 지연 때문에
  첫 1~2일 수익이 보통 0 이라 실영향은 작지만, 두 서브시스템의 MDD 규약이 다르다.
- `equity` 는 `returns.dropna()` 가 아니라 원래 `equity` 를 쓰므로 `returns` 에 NaN 이 있으면 두 기준이 어긋난다. `run_backtest`
  산출에는 NaN 이 없으므로 실제 문제는 아니다.
- `avg_turnover` 는 `turnover` 의 단순 평균이다. 첫 매수(현금 → 완전 투자)는 `Σ abs(Δw)/2 = 0.5` 로 기록되어 편도 매수량 1.0 의
  절반으로 보인다. 노출 0 구간의 리밸런싱도 실제 체결이 없는데 회전율로 기록된다. 보고용 수치만의 문제다(비용은 `Σ abs(Δw)`
  기준이라 정확하다).
- 복잡도 O(D). 메모리는 D 길이 Series 몇 개.

### 4.5 `rebalance_dates`

`pd.Series(calendar, index=calendar).resample(freq).last().dropna()` — 각 주기 버킷의 마지막 **값**(= 실제 거래일)을 고른다.
라벨(달력 월말)이 아니라 값이므로 휴일 월말도 정확하다. 빈 버킷(거래일 없는 달)은 `dropna` 로 빠진다. `freq` 가 pandas 별칭이
아니면 `ValueError`. 복잡도 O(D). 주의: `span` 이 월 중간에 시작하면 첫 버킷의 마지막 거래일(첫 월말)이 첫 신호일이 되고,
그 앞의 공백은 4.6 의 삽입 로직이 메운다.

### 4.6 `run_backtest`

**단계별 동작.**

1. `calendar = close.index`, `rets` 준비. `returns` 를 넘기면 그 프레임을 그대로 쓰며 **열·인덱스가 `close` 와 같은지 검사하지
   않는다**(pipeline 은 같은 `close` 에서 만들므로 일치).
2. `span` 을 `[start, end]` 로 자르고 3일 미만이면 `ValueError("평가 구간이 너무 짧습니다")`.
3. `rb_dates` 계산 후 마지막 날 이후 신호 제거. **수정(1-3)**: `start is not None` 이고 첫 신호일이 `span[0]` 보다 늦거나 신호가
   없으면 `span[0]` 을 앞에 넣는다. `start=None`(전체 기간 백테스트)이면 넣지 않는다 — `TestFoldStartInvested` 세 테스트가
   세 경우를 고정한다. 미래 정보 혼입은 없다: `_select` 는 `span[0]` 이하 가장 최근 스코어만 쓰고 체결은 `span[1]` 이다.
4. 노출 시계열 준비(4번 단계, §3).
5. 신호일 루프(i, t):
   - `pool_size = max(n, int(n × hold_multiple))` 로 후보를 넉넉히 뽑는다.
   - `_select` → 비면 `continue`. `select_with_band` → 비면 `continue`. `held = selected.index`.
   - `_weights_for` 로 목표 비중.
   - `pos = calendar.searchsorted(t) + 1` — `t` 는 `calendar` 안의 날짜이므로 `pos` 는 정확히 다음 거래일. `pos ≥ len` 이면 `break`
     (실제로는 `t < span[-1] ≤ calendar[-1]` 이라 도달 불가).
   - 다음 신호(`rb_dates[i+1]`, 없으면 `span[-1]`)의 다음 거래일까지가 세그먼트. 마지막 세그먼트는 `span[-1]` 다음 날까지
     포함할 수 있지만 `common = seg_ret.index ∩ port_ret.index` 가 구간 밖을 버린다.
   - `traded`·`turnover_log`·`holdings_log` 기록, `first_exec` 최초 설정(수정 브랜치 추가).
   - `port_ret[exec] −= rebalance_cost(traded)`. 직전 세그먼트가 이미 `exec` 날의 수익(옛 비중)을 넣어 두었으므로 덧셈 순서는
     무관하다.
   - `seg` 가 비면(마지막 날 체결) `current_w = new_w` 로 두고 다음으로.
   - `_drift_segment` 로 세그먼트 수익과 끝 비중.
6. **노출 적용**: `net = port_ret × exp_span`. 리밸런싱 비용도 노출을 곱받으므로 노출 0 인 날의 리밸런싱은 비용이 없다(실제로도
   체결하지 않으므로 맞다). 대신 그 동안 `current_w` 는 "보유한 것처럼" 드리프트한다.
7. **노출 전환 비용(수정 1-2)**: `exp_turn = abs(diff(exp_span))`, 첫날은 0, `index > first_exec` 인 날만 남겨
   `net −= exp_turn × linear_rate`. 200일 이평 타이밍의 이탈(1→0)·재진입(0→1)마다 15bp(기본)씩, 왕복 30bp 를 문다.
   변동성 타게팅은 매일의 작은 Δ 에 비례해 문다. √충격항은 적용하지 않는다(주석에 명시).
8. `equity = cumprod(1 + net)`, 결과 조립. `holdings` 는 `fillna(0.0)` 로 신호일 × 종목 행렬이 된다.

**타이밍 규약의 미세 비대칭.** 리밸런싱 비용은 체결일(거래가 일어나는 종가의 날)에 차감되고, 노출 전환 비용은 새 노출이
**적용되는 날**(판정일 다음 날, 거래 종가의 다음 날)에 차감된다. 합계는 같고 차감일만 하루 다르다. 결과 수치에는 사실상 영향이
없다.

**walk-forward 폴드 경계(1-3 수정 후 남는 것).** 폴드마다 `current_w` 가 빈 상태에서 시작하므로:

- `span[0]`(앞 폴드의 마지막 날과 같은 날이면 `run_walk_forward` 의 중복 제거로 앞 폴드 값이 남는다)과 체결일 `span[1]` 은
  수익 0 이고, `span[1]` 에 편도 전량 매수 비용(`Σ abs(Δw) = 1` × 15bp)이 매 폴드 붙는다. 앞 폴드는 매도 비용 없이 끝난다.
  폴드 약 20개면 누적 약 3% 의 비용과 약 20일의 현금일이 이어 붙는다 — 방향은 비관 쪽이다.
- 밴드(`hold_multiple`) 상태 `held` 도 폴드마다 초기화된다.
- 삽입한 `span[0]` 신호 바로 뒤(며칠 뒤)에 달력 신호가 오면 두 번 연달아 리밸런싱해 회전 비용이 한 번 더 든다.
  AUDIT 본문이 "폴드 사이에 보유를 이어 가는 방식이 더 정확하다"고 적은 근본 수정은 하지 않았다.

**실패 모드.** 스코어 인덱스가 정렬되지 않으면 `searchsorted` 가 틀린 행을 고른다(검사 없음). `close` 에 중복 날짜가 있으면
`searchsorted` 위치가 어긋난다(검사 없음). `exposure` 에 NaN 이 있으면 `ffill` 로 메워지고, 판정 시작 전 NaN 은 1.0 이 된다.

**복잡도·메모리.** 리밸런싱 R 회마다 `_select`(O(N) 행 복사), `_weights_for`(O(W·n)), 세그먼트 마스크 `(calendar > exec) &
(calendar <= …)`(O(D)) 와 `rets.loc[seg]`(세그먼트 행 × **N 열 전체 복사**, B-6)가 돈다. 백테스트 1회 총 O(R·D + D·N) 이고
풀 폭(N≈2만)에서 약 1.25GB 를 세그먼트 단위로 복사한다. walk-forward 는 이를 수백 번 반복한다(B-6, 미수정).

### 4.7 `select_with_band`

```text
hold_multiple ≤ 1 또는 held 없음 → row.nlargest(n)
keep_rank   = round(n × hold_multiple)
incumbents  = (row 상위 keep_rank) ∩ held, 앞에서 n 개      # 상위 순서 유지
slots       = n − len(incumbents)
challengers = (row − incumbents) 상위 slots
결과        = row[incumbents ∪ challengers] 내림차순
```

- 기존 보유가 상위 `keep_rank` 안이면 남고, 남는 자리를 신규 상위로 채운다. 기존 보유가 거래 불가(가격 없음)면 `row` 에 없으므로
  자연히 빠진다(`test_held_name_no_longer_investable_is_dropped`).
- **풀 크기와 밴드 폭의 반올림이 다르다.** 호출자는 `pool_size = int(n × hold_multiple)`(내림)로 후보를 자르고, 여기서는
  `round(n × hold_multiple)`(은행가 반올림)로 밴드를 잡는다. 예: `n=9, hold_multiple=1.5` → `pool_size=13`, `keep_rank=round(13.5)=14`.
  14위 보유 종목은 밴드 안인데 풀에서 이미 잘려 매도된다. 경계 한 칸의 차이라 영향은 작지만 밴드의 정의가 구현마다 다르다.
- `slots ≤ 0` 인 경로는 `row.loc[incumbents]` 를 정렬하지 않고 돌려준다(다른 경로는 내림차순). 비중 스킴이 순서에 의존하지
  않으므로 결과 차이는 없다.
- 복잡도 O(P log P), P = 풀 크기.

### 4.8 `_select`

1. `date` 가 스코어 인덱스에 없으면 `searchsorted(date, side="right") − 1` 로 가장 최근 행. 음수면 빈 Series.
2. `row = scores.loc[date_eff].dropna()`.
3. `tradeable = close.loc[date].dropna().index` — **신호일** 가격 기준. 체결일(t+1) 가격 존재는 보지 않는다. 신호일 다음 날 폐지되는
   종목을 살 수 있고, 그 종목은 `_drift_segment` 에서 수익 0 으로 동결된다(현금화 가정이라 큰 왜곡은 없다).
4. 유니버스: `universe is not None and date in universe.index` 일 때만 거른다. **`date` 가 마스크 인덱스에 없으면 유니버스 필터를
   조용히 건너뛴다.** 파이프라인의 마스크는 `close.notna()` 에서 출발한 일별 격자라 지금은 항상 들어 있지만, 신호 격자(월말)만
   가진 마스크를 넘기는 호출자가 생기면 삽입된 `span[0]` 같은 비신호일에서 유니버스(시총·주가 하한)가 무시된다.
5. `row.nlargest(n)`.

복잡도 O(N). `scores.loc[date_eff]` 와 `close.loc[date]` 가 N 폭 행을 복사한다.

### 4.9 `_weights_for`

1. `window = rets.loc[:date, names].tail(cov_window)` — 신호일 수익률을 포함한다(신호일 종가까지의 정보라 look-ahead 아님).
2. 공분산 스킴이면서 `window.dropna(how="any")` 행이 60 미만이면 `scheme = "equal"`(로그 없음).
3. `market_caps` 는 `date` 가 그 인덱스에 있을 때만 쓴다. `mcap` 피벗은 전부 NaN 인 날짜 행을 버리므로(B-2 각주) 그런 날짜에는
   `caps=None` → `value_weight` 가 동일가중으로 폴백한다(로그 없음).
4. `mvo`·`black_litterman` 이면 `ir_scale`, BL 이면 `view_confidence` 를 넘긴다.
5. `compute_weights(scheme, window.dropna(how="any"), selected, ...)` → `reindex(names)` → `equal` 이면 결측을 `1/n`, 아니면 0 으로 채운다.
   `compute_weights` 가 `cap_and_normalize` 로 합 1 을 보장하므로 보통 결측은 없다.
6. `max_sector_weight < 1.0` 이고 `sectors` 가 있으면 `cap_sector_weights`. 실현 불가능한 상한이면 원본을 그대로 돌려준다
   (`weights.py`, 로그 여부는 그 리뷰 참고).

실패 모드: 공분산 스킴에서 무변동 종목이 있으면 `LinAlgError`(A 1-10), SLSQP 미수렴은 무시(A 1-11) — 둘 다 이 함수가 잡지 않는다.
walk-forward 에서는 수정된 `search._safe_eval` 이 경고 로그와 함께 −inf 로 기록한다.

### 4.10 `_drift_segment`

```text
r_{d,i}  = seg_rets[d, i]  (NaN → 0)
G_{d,i}  = Π_{s ≤ d} (1 + r_{s,i})
V_d      = Σ_i w0_i · G_{d,i}
ret_0    = V_0 − 1                    (Σ w0 = 1 가정)
ret_d    = V_d / V_{d−1} − 1          (d ≥ 1)
w_end_i  = w0_i · G_{T,i} / V_T
```

- 첫날 수익률을 `V_0 − 1` 로 쓰는 것은 **Σw0 = 1 을 전제**한다. 합이 1 보다 작으면(현금 비중) 첫날에 `−(1 − Σw0)` 의 가짜 손실이
  생기고 이후 수익률은 투자분 기준이라 `1/Σw0` 배 레버리지가 걸린다. 지금 경로(`compute_weights` → `cap_and_normalize`,
  `cap_sector_weights` 의 정규화)는 합 1 을 지키지만 이 함수는 검사하지 않는다.
- NaN → 0 은 폐지 후 가치 동결(현금화)과 같다. 일시 정지 후 재개하면 재개 다음 날부터 다시 수익이 붙지만 공백 동안의 가격 변화는
  잃는다(A 1-13).
- `seg_rets[w0.index]` — `w0` 의 종목이 `rets` 열에 없으면 `KeyError`. 같은 `close` 에서 만들면 일어나지 않는다.
- 복잡도 O(L·n), L = 세그먼트 길이. 다만 호출자가 `rets.loc[seg]` 로 N 열 전체를 먼저 복사한다(B-6).

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| High | `src/opt_portfolio/factor/backtest/engine.py::run_backtest` | 타이밍·변동성 타깃 노출 변경에 비용이 없었다. 첫 체결 이후 `abs(Δexposure) × linear_rate` 를 적용일에 차감하도록 고쳤다 | A 1-2 — 수정됨(PR fix/audit-critical-high) |
| High | `src/opt_portfolio/factor/backtest/engine.py::run_backtest` | test 폴드가 첫 신호일까지 현금이었다. `start` 가 신호일이 아니면 `span[0]` 을 신호일로 넣도록 고쳤다 | A 1-3 — 수정됨(PR fix/audit-critical-high) |
| Low | `src/opt_portfolio/factor/backtest/engine.py::run_backtest` | 1-3 최소 수정의 잔여: 폴드마다 빈 보유에서 출발해 체결일 하루가 수익 0, 편도 전량 매수 비용(15bp)이 매 폴드 붙고 밴드 상태가 초기화된다. 삽입 신호 직후 달력 신호가 오면 연속 리밸런싱으로 회전 비용이 한 번 더 든다. 방향은 비관 쪽(폴드 20개 기준 누적 약 3%) | 신규(A 1-3 잔여) |
| Medium | `src/opt_portfolio/factor/backtest/engine.py::run_backtest` | 거래정지 후 재개 갭 수익률 소실(`fill_method=None` + `fillna(0)`) | A 1-13 (미수정) |
| Medium | `src/opt_portfolio/factor/backtest/engine.py::run_backtest` | 후보 0 인 리밸런싱일을 건너뛰면 보유 중인데 수익 0, 회전율은 보유 기준 — 로그 없음 | A 1-14 (미수정) |
| Medium | `src/opt_portfolio/factor/backtest/engine.py::run_backtest` | 세그먼트마다 `rets.loc[seg]` 로 전 종목 열 복사, 불리언 마스크 O(D) | B-6 (미수정) |
| Medium | `src/opt_portfolio/factor/backtest/engine.py` (import) | `opt_portfolio.config.RISK_FREE_RATE` import — 격리 규칙 밖 | 3-C (미수정) |
| Medium | `src/opt_portfolio/factor/backtest/engine.py::run_backtest` | `config.cost.rebalance_cost(traded)` 가 `adv_dollars` 를 넘기지 않아 `impact_coeff`·`portfolio_value` 를 설정해도 √충격 비용이 조용히 0 | `costs.py` 리뷰의 신규와 중복(여기서는 미집계) |
| Low | `src/opt_portfolio/factor/backtest/engine.py::select_with_band` · `run_backtest` | 풀 크기는 `int(n×hm)`(내림), 밴드 폭은 `round(n×hm)`(은행가 반올림). `n=9, hm=1.5` 면 풀 13·밴드 14 — 밴드 안 14위 보유 종목이 풀에서 잘려 매도된다 | 신규 |
| Low | `src/opt_portfolio/factor/backtest/engine.py::_select` | `date` 가 유니버스 마스크 인덱스에 없으면 유니버스 필터를 조용히 건너뛴다. 지금 마스크는 일별 격자라 잠복 | 신규 |
| Low | `src/opt_portfolio/factor/backtest/engine.py::BacktestResult.stats` | Sortino 하방 편차가 음수 수익만의 표준편차(표준 반편차 아님, 음수 1개면 NaN). MDD·Calmar 가 원금 1.0 이 아니라 `1+r₀` 에서 측정(TAA 는 원금을 붙이도록 고쳤다) | 신규 |
| Low | `src/opt_portfolio/factor/backtest/engine.py::BacktestResult.stats` · `run_backtest` | 보고 회전율: 첫 매수가 0.5 로 기록되고, 노출 0 구간의 리밸런싱도 체결 없이 회전율에 들어간다(비용 계산은 정확) | 신규 |
| Low | `src/opt_portfolio/factor/backtest/engine.py::_drift_segment` | 첫날 수익률 `V_0 − 1` 이 Σw0 = 1 을 전제하지만 검사하지 않는다. 합이 1 미만이면 가짜 첫날 손실과 이후 레버리지가 생긴다(현 경로는 합 1 유지) | 신규 |
| Low | `src/opt_portfolio/factor/backtest/engine.py::BacktestConfig` · `_weights_for` | `cov_window < 60` 이면 공분산 스킴이 영원히 동일가중으로, 시총 행이 없는 날은 `value` 가 동일가중으로 조용히 폴백 — 검증·로그 없음 | 신규 |

## 6. 테스트 커버리지

- `tests/factor/test_backtest_optimize.py::TestEngine` — 단일 자산 매수 후 보유 추적, 신호일 점프를 잡지 않음(look-ahead 없음),
  비용이 자산을 줄임(방향), 노출 0 이면 평탄, 폐지 종목 비중이 현금으로 이동.
- `tests/factor/test_audit_fix_research.py::TestExposureSwitchCost` — 전환일(1→0, 0→1)에 정확히 `linear_rate` 가 빠지고 그 밖의
  날은 0, 첫 체결 전 전환은 무료, 노출 1 상수면 비트 단위 동일, 노출 0.5 상수면 비례 축소만(1-2 수정 고정).
- `tests/factor/test_audit_fix_research.py::TestFoldStartInvested` — 월 중간 시작이면 첫날 편입(직전 스코어만 사용, 2/12 부터 수익),
  신호일 시작이면 추가 리밸런싱 없음, `start=None` 이면 달력 신호 그대로(1-3 수정 고정).
- `tests/factor/test_no_trade_band.py` — `select_with_band` 6경우, 밴드가 진동 종목의 회전을 줄임, `hold_multiple<1` 거부.
- `tests/factor/test_quant_math.py::TestSharpeConvention::test_backtest_stats_sharpe_matches_walkforward` — `stats()["sharpe"]` 규약.
- `tests/factor/test_production.py::TestPipelineE2E` — 합성 스토어로 백테스트·n_stocks·walk-forward 통합.
- `tests/factor/test_audit_fix_perf_equivalence.py` — 파이프라인 캐시가 `run_backtest` 결과를 바꾸지 않음(간접).
- **공백**
  - `_drift_segment` 직접 테스트 없음(Σw0 ≠ 1, 여러 종목 드리프트의 끝 비중 값).
  - `_weights_for` 직접 테스트 없음(60일 폴백, 시총 결측 폴백, 섹터 상한 적용 순서).
  - `stats()` 의 Sortino·Calmar·MDD 값 테스트 없음(Sharpe 만 있다).
  - 후보 0 신호일(A 1-14), 재개 갭(A 1-13) 테스트 없음.
  - 풀 크기·밴드 폭 반올림 불일치 경계(`n=9, hm=1.5`) 테스트 없음.
  - walk-forward 폴드 경계에서 OOS 이어 붙이기의 비용·현금일(1-3 잔여)을 재는 테스트 없음.
  - `returns` 인자가 `close` 와 열·인덱스가 다를 때의 거동 테스트 없음.
