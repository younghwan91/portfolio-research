# `src/opt_portfolio/factor/pipeline.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `fix/audit-critical-high`(커밋 `11fb6e1`, main `7e11f6f` 위 감사 수정 1커밋). 코드는 실행하지 않고 읽기만으로
검토했다. 감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다. 수정 브랜치가 해결한 항목은
"수정됨(PR fix/audit-critical-high)"으로 적는다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진(`factor/`)의 조립부. `PITStore.build_context()` 가 만든 `PanelContext` 하나 위에서
  팩터 패널 → 합성 스코어 → 유니버스 마스크 → 타이밍 노출 → `run_backtest` 를 잇는다. walk-forward PO 가 부르는
  평가 클로저(`FactorPipeline.evaluator`)도 여기서 만든다. 공식 성과 경로(`opt-factor optimize`)의 핫패스다.
- **누가 import 하는가** (`grep -rn "factor.pipeline import" src scripts tests`):
  - `src/opt_portfolio/factor/cli.py` — `FactorPipeline`, `StrategyConfig`(`_pipeline`, 모든 실행 서브커맨드).
  - `src/opt_portfolio/factor/tui.py` 는 직접 import 하지 않고 `cli.cmd_backtest`·`cli.cmd_holdings` 를 거친다.
  - 테스트: `tests/factor/test_production.py`, `test_dsl.py`, `test_regime.py`, `test_shipped_configs.py`,
    `test_audit_fix_perf_equivalence.py`.
  - `scripts/` 는 이 모듈을 import 하지 않는다(`factor_lab.py` 는 `ctx.eval_daily(spec.scoring_expr())` 를 직접 부른다).
- **무엇을 import 하는가**:
  - 모듈 수준: `backtest.engine`(`BacktestConfig`, `BacktestResult`, `run_backtest`), `backtest.timing`
    (`momentum_exposure`, `volatility_target_exposure`), `dsl.context.PanelContext`, `dsl.expr.Given`(수정 브랜치에서 추가),
    `dsl.registry`(`REGISTRY`, `FactorSpec`), `optimize.search.Params`, `optimize.walkforward.Evaluator`,
    `portfolio.score`(`composite_score`, `rank_normalize`), `universe.filters`(`UniverseConfig`, `build_universe`).
  - 함수 안 지연 import: `research.ic`(`forward_returns_at`, `rank_ic`), `research.regime.classify`,
    `research.selection.SELECTORS`.
- **import 시점 부수효과**: 로거 생성, `_BT_KEYS`·`_SCORE_CACHE_SIZE` 상수 정의뿐이다. 다만 `backtest.engine`·
  `optimize.walkforward` 가 VAA 설정 모듈 `opt_portfolio.config` 를 import 하고(감사 3-C), 패키지 루트
  `opt_portfolio/__init__.py` 가 레거시 VAA 전체(yfinance·matplotlib)를 싣는다(감사 B-10). 이 파일을 import 하는 것만으로
  그 비용을 낸다.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `_BT_KEYS` | 상수 | `frozenset[str]` | `BacktestConfig` 로 그대로 넘기는 PO 키 7개(`n_stocks`, `rebalance`, `weighting`, `max_weight`, `cov_window`, `ir_scale`, `view_confidence`) |
| `_SCORE_CACHE_SIZE` | 상수 | `int = 4` | 합성 스코어 LRU 크기. 프레임 1장 = 신호일 × 종목(풀 폭 ≈60MB) |
| `StrategyConfig` | frozen dataclass | 필드 18개(§4.1) | 전략 한 개의 JSON 직렬화 가능한 선언. `cli.load_strategy` 가 만든다. `factor_weights` 가 dict 라 해시 불가(키로 쓰지 않는다) |
| `StrategyConfig.resolved_factors` | 메서드 | `() -> list[FactorSpec]` | `factors` 순서대로 `REGISTRY.get` 하고 `spec.requires ⊆ subscribed` 인 것만 남긴다. 하나도 없으면 `ValueError`. 모르는 이름은 `UnknownFactorError`. 제외는 **로그 없음**(§5) |
| `FactorPipeline` | 클래스 | `(ctx: PanelContext)` | `ctx.daily["close"]` 필수(없으면 `ValueError`). 캐시 6종을 인스턴스에 둔다(§3.3). `ctx` 는 공유·변경된다(승격 캐시 비우기) |
| `FactorPipeline.factor_panel` | 메서드 | `(spec, signal_dates: DatetimeIndex) -> DataFrame` | 출력 (신호일 × 종목), 스코어링 표현식(역수·윈저·중립화·부호 적용 완료)의 값. 분기 그리드 팩터는 셀별 공시일(`Panel.avail`)로 승격된 뒤 신호일로 ffill 샘플링된다 — 신호일 d 의 값은 `datekey ≤ d` 인 최신 분기값이다. `(name, len, first, last)` 키로 영구 캐시 |
| `FactorPipeline.signal_dates` | 메서드 | `(freq: str) -> DatetimeIndex` | `close.index` 를 `freq` 로 리샘플해 각 구간의 **마지막 실제 거래일**. 마지막 구간이 덜 찼으면 데이터 마지막 날이 신호일이 된다. 캐시 없음(O(D)) |
| `FactorPipeline.scores` | 메서드 | `(config, factor_weights=None) -> DataFrame` | `factor_weights or config.factor_weights` 로 `_composite` 호출. 출력 (신호일 × 종목 합집합), 클수록 좋음, 커버리지 미달 NaN. 반환 프레임은 캐시와 공유된다(읽기 전용으로 써야 한다) |
| `FactorPipeline._composite` | 내부 메서드 | `(specs, freq, weights) -> DataFrame` | `composite_score(신호일 패널, weights)` 의 LRU(4). 키 = (팩터 이름 순서, freq, 가중치 항목 순서) |
| `FactorPipeline._forward_returns` | 내부 메서드 | `(freq, horizon) -> DataFrame` | `forward_returns(close, horizon).reindex(signal_dates(freq))` 와 비트 동일한 값(`forward_returns_at`). `(freq, horizon)` 영구 캐시. fwd[t] = close[t+1+h]/close[t+1] − 1 |
| `FactorPipeline.regime_scores` | 메서드 | `(config, *, min_months=60, horizon=21) -> DataFrame` | 신호일마다 "현재 레짐과 같은 과거 레짐에서 평균 IC>0 인 팩터"를 IC 비례로 가중한 rank-normal 합. 근거 부족이면 1/N. 출력 (신호일 × `close.columns`). `(factors, benchmark, freq, min_months, horizon)` 영구 캐시 |
| `FactorPipeline.selected_scores` | 메서드 | `(config, train_end, *, horizon=21) -> DataFrame` | `train_end` 까지 관측 가능한 IC 로 `SELECTORS[select_method]` 가 고른 팩터만 균등 합성. 선택은 `(factors, k, method, train_end)` 영구 캐시, 합성은 `_composite` LRU |
| `FactorPipeline.universe` | 메서드 | `(config: UniverseConfig) -> DataFrame` | `build_universe` 결과 (거래일 × 종목) bool 마스크. `UniverseConfig` 키 영구 캐시. 새로 만든 직후 `ctx.clear_promote_cache()` |
| `FactorPipeline.exposure` | 메서드 | `(config) -> Series \| None` | 타이밍·변동성 타깃 둘 다 꺼져 있으면 `None`. 아니면 판정일 기준 일별 노출(0~1, 변동성 타깃은 `[vol_min, vol_max]`). 시프트(t+1 적용)는 엔진 몫. 캐시 없음 |
| `FactorPipeline.run` | 메서드 | `(config, start=None, end=None) -> BacktestResult` | 단일 백테스트(참고용). 스코어 → 승격 캐시 비우기 → `run_backtest` |
| `FactorPipeline.evaluator` | 메서드 | `(base: StrategyConfig) -> Evaluator` | `evaluate(params, start, end, train_end=None) -> pd.Series`(일별 순수익). 생성 시 유니버스·노출·일별 수익률·전 팩터 패널을 미리 만들고 승격 캐시를 비운다(`ctx` 변경) |

## 3. 데이터 흐름

### 3.1 전체 흐름

```text
PITStore.build_context(start, end, tickers, benchmark, price_fields)
  └─ PanelContext: quarterly{field: calendardate×ticker}, availability(+by_source),
                   daily{close, closeunadj, volume, mcap: date×ticker}, meta{sector, ..., benchmark_return}
FactorPipeline(ctx)
  self.close = ctx.daily["close"]                                   D × N (거래일 × 종목, 수정주가)
  ├─ signal_dates(freq)  close.index → resample(freq).last()        D_sig (월말 거래일 ≈ 357)
  ├─ factor_panel(spec, dates)                                      D_sig × N  [_panel_cache 영구]
  │    base = spec.expr.eval(ctx)
  │    base.grid == "daily" 이고 dates ⊂ base.index → base.data.reindex(dates)   (B-2 수정)
  │    scoring = replace(spec, expr=Given(base)).scoring_expr()     꼬리: 1/x → winsor → neutralize → −x
  │    daily   = ctx.eval_daily(scoring)                             분기면 to_daily(데이터, avail) 로 D × N 승격
  │    panel   = daily.reindex(dates, method="ffill")
  ├─ scores / _composite                                             D_sig × N  [_score_cache LRU 4]
  │    composite_score({name: factor_panel}, weights)               rank-normal 가중 평균, 커버리지 50%
  ├─ regime_scores                                                   D_sig × N  [_regime_cache 영구]
  │    classify(close[benchmark]) → reindex(dates, ffill)
  │    fwd = _forward_returns(freq, 21)                              [_fwd_cache 영구]
  │    ic[name] = rank_ic(panel, fwd)                                D_sig × F
  │    i 마다: usable = ic[: i − lag] (lag=2) → 같은 레짐 ≥12 → 평균 IC>0 팩터 비례 가중, 아니면 1/N
  ├─ selected_scores(train_end)                                      [_selection_cache 영구] + _composite
  ├─ universe(cfg) → build_universe(ctx, cfg)                        D × N bool  [_universe_cache 영구]
  │    → ctx.clear_promote_cache()                                   (B-1 수정)
  ├─ exposure(cfg)                                                   D (판정일 기준 노출)
  └─ run(cfg) / evaluator(cfg)
        └─ run_backtest(close, scores, bt_config, universe, market_caps=mcap, exposure, sectors, start, end, returns)
             신호 t 종가 → 체결 t+1 종가 → 수익 t+1→t+2 부터 (05-math-spec §1)
```

### 3.2 look-ahead 방지 지점

- **분기 → 일별 승격**: `factor_panel` 이 `ctx.eval_daily` 를 거치므로 분기 그리드 값은 `PanelContext.to_daily` 에서
  `datekey ≤ d` 로만 노출된다. 혼합 소스는 `Panel.avail` 의 element-wise max(늦은 공시일)로 승격된다(CLAUDE.md §3).
  꼬리 연산은 분기 그리드에서 걸린 뒤 승격된다(B-2 수정도 분기 경로는 순서를 바꾸지 않는다).
- **신호일 샘플링**: `reindex(dates, method="ffill")` 는 d 이하의 최신 행만 끌어온다. 일별 패널의 행 d 는 d 종가까지의
  정보만 쓴다(가격 트랜스폼이 `shift(+k)` 만 쓰는 한. `dsl/expr.py` 리뷰 §5 의 음수 lag 지적 참고).
- **t+1 체결**: 엔진 몫이다. 순방향 수익(`forward_returns_at`)도 t+1 진입이라 IC 와 엔진 규약이 같다.
- **레짐·선택의 IC 지연**: `regime_scores` 는 행 i 에서 IC 행 `0 … i−lag−1`(lag = `max(1, horizon//21)+1` = 2)만 쓴다.
  IC 행 j 는 fwd 창이 j+1 … j+22 거래일이라 월간 그리드에서는 i 이전에 확정된다(1개월 여유). `selected_scores` 는
  `research/selection.py` 가 `usable[:-DEFAULT_LAG]`(2행)로 같은 지연을 둔다. **두 지연 모두 "행 = 1개월"을 전제한다** —
  `signal_freq` 가 월보다 촘촘하면 깨진다(§5).
- **선택 시점**: `evaluate` 는 `train_end` 를 받으면 train·test 두 호출 모두 그 폴드의 학습 끝으로 고른다.
  `train_end` 가 없으면 `start` 로 대신한다(`cmd_pbo` 경로, §5).

### 3.3 캐시

| 캐시 | 위치 | 키 | 값 | 수명·한도 | 비고 |
|---|---|---|---|---|---|
| 패널 | `_panel_cache` | `(spec.name, len(dates), dates[0], dates[-1])` | D_sig × N | 영구, 무제한(팩터 수만큼) | 팩터 F 개면 F × 60MB(풀 폭) |
| 합성 | `_score_cache` | `(팩터 이름 튜플, freq, 가중치 items 튜플 또는 None)` | D_sig × N | LRU 4 | B-3 수정됨. 순서 보존 키(ulp 동일성) |
| 순방향 수익 | `_fwd_cache` | `(freq, horizon)` | D_sig × N | 영구 | B-4 수정됨 |
| 레짐 | `_regime_cache` | `(factors, benchmark, freq, min_months, horizon)` | D_sig × N | 영구 | `subscribed` 는 키에 없다 |
| 선택 | `_selection_cache` | `(factors, k, method, train_end)` | `list[str]` | 영구 | `horizon`·`freq` 는 키에 없다 |
| 유니버스 | `_universe_cache` | `UniverseConfig` | D × N bool | 영구 | bool 이라 float 의 1/8 |
| 승격(컨텍스트) | `ctx._promote_cache` | `(id(분기), id(avail))` | D × N float | LRU 4, `universe`·`run`·`evaluator` 가 비움 | B-1 수정됨 |

### 3.4 행이 줄어드는 곳과 로그(CLAUDE.md §1)

| 지점 | 무엇이 빠지나 | 로그 |
|---|---|---|
| `StrategyConfig.resolved_factors` | 구독 데이터셋 밖 팩터 | **없음** — 독스트링은 "경고 후 제외"라고 적는다(§5 신규) |
| `factor_panel` 의 ffill reindex | 신호일 이전에 공시가 없는 분기 값(NaN) | 없음(정상 동작) |
| `composite_score` | 커버리지 50% 미만 종목 | 없음(정상 동작, `portfolio/score.py` 리뷰) |
| `regime_scores` 의 `sum(Series)` | 가중 팩터 하나라도 NaN 인 종목 전체 | **없음** — `composite_score` 와 규칙이 다르다(§5 신규) |
| `selected_scores` | 선택되지 않은 팩터 | INFO 로그(`폴드 팩터 선택`) |
| `exposure` 의 `bench.fillna(0.0)` | 벤치마크 수익 결측일의 수익(0 으로 대체) | 없음 |

## 4. 심층 리뷰

### 4.1 `StrategyConfig`

- 필드: `factors`(이름 튜플), `factor_weights`(None=균등), `universe: UniverseConfig`, `backtest: BacktestConfig`,
  `timing_ma_days`(None=타이밍 없음), `timing_reentry_days=5`, `target_vol`·`vol_window=63`·`vol_min_exposure=0.0`·
  `vol_max_exposure=1.0`, `benchmark="SPY"`, `signal_freq="ME"`, `regime_conditional=False`, `select_top_k=0`,
  `select_method="ic"`, `subscribed=("SF1", "SEP")`.
- `frozen=True` 지만 `factor_weights` 가 dict 라 `hash(config)` 는 `TypeError` 다. 파이프라인은 config 를 키로 쓰지 않고
  `config.factors`(튜플)와 `UniverseConfig`(해시 가능)를 쓰므로 문제없다. `cli._build_dataclass` 가 리스트를 튜플로 바꾸는
  이유가 이 해시 가능성이다.
- 검증 없음: `select_top_k` 와 `regime_conditional` 을 둘 다 켜면 `evaluate` 는 `select_top_k` 를 먼저 보고 레짐을 조용히
  무시한다. `run` 은 반대로 `regime_conditional` 만 보고 `select_top_k` 를 무시한다(§5). `signal_freq` 값 검증도 없다.

### 4.2 `StrategyConfig.resolved_factors`

1. `have = frozenset(self.subscribed)`.
2. `self.factors` 순서대로 `REGISTRY.get(name)` — 등록 안 된 이름은 `UnknownFactorError`(라이브러리가 import 되지 않았으면
   전부 여기서 죽는다. `cli._pipeline` 이 `opt_portfolio.factor.library` 를 먼저 import 한다).
3. `spec.requires <= have` 인 것만 리스트에 넣는다. 빠진 팩터는 **아무 로그도 남지 않는다.** 독스트링("경고 후 제외")과
   다르다. `REGISTRY.available()` 은 같은 판정에 `logger.warning` 을 남기는데 이 경로는 그 함수를 쓰지 않는다.
4. 결과가 비면 `ValueError`.
- 호출 빈도: `scores`·`regime_scores`·`selected_scores`(2회)·`evaluator`·`cli` 에서 매번 다시 계산한다. F 번의 dict 조회라
  비용은 무시할 만하다.
- 실패 시나리오: SF2 팩터(`insider_*`)를 넣고 `subscribed` 에 `"SF2"` 를 빼먹으면 전략이 조용히 팩터 하나 적게 돈다.
  `cmd_report` 의 "팩터" 칸은 `len(config.factors)` 라 줄어든 사실도 표에 안 드러난다.

### 4.3 `FactorPipeline.__init__`

- `close` 가 없으면 `ValueError`. 캐시 6개를 만든다(§3.3). `_score_cache` 는 `OrderedDict`(LRU), 나머지는 dict.
- `self.close` 는 `ctx.daily["close"]` 의 참조다. 복사하지 않으므로 메모리는 늘지 않지만, 누가 `ctx.daily["close"]` 를
  제자리 변경하면 캐시(`_fwd_cache` 등)와 어긋난다. 현재 코드에서 제자리 변경은 없다.

### 4.4 `FactorPipeline.factor_panel`

단계(수정 브랜치 기준, B-2 수정됨):

1. 키 `(spec.name, len(signal_dates), signal_dates[0], signal_dates[-1])`. `signal_dates` 가 비면 `signal_dates[0]` 에서
   `IndexError` 다(빈 `close` 에서만 일어난다).
2. 캐시 미스면 `base = spec.expr.eval(ctx)` — 기본 표현식만 평가한다(꼬리 없음).
3. `base.grid == "daily"` 이고 신호일이 `base.data.index` 에 **전부** 있으면 `base.data.reindex(signal_dates)` 로 행을 줄인다.
   가드가 필요한 이유: `mcap` 피벗은 전부 NaN 인 날짜를 버리므로(`store.py`) `F.mcap` 을 기본식으로 하는 팩터의 인덱스에
   신호일이 빠질 수 있다. 그 경우 옛 경로는 ffill 로 앞 행을 가져오므로, 줄이지 않고 전체에서 계산해야 같은 값이 된다.
4. `replace(spec, expr=Given(base)).scoring_expr()` — 같은 `FactorSpec` 정의(invert·winsor·neutralize·direction)로 꼬리를 다시
   건다. `Given` 은 평가된 패널을 그대로 내놓는 리프다(`dsl/expr.py::Given`).
5. `ctx.eval_daily(scoring)` — 일별이면 그대로, 분기면 `to_daily(data, avail)` 로 **전 거래일 D × N 으로 승격**한다.
6. `daily.reindex(signal_dates, method="ffill")` 를 캐시한다. 일별 축소 경로에서는 인덱스가 이미 신호일이라 항등이다.

동일성 논증(B-2): 꼬리 연산 네 개는 모두 행(날짜) 단위다.
- 역수 `1.0 / x` 는 `_eval_pair` 가 상수를 같은 모양으로 브로드캐스트한 뒤 `_safe_div` — 셀 단위.
- `winsor` 는 `quantile(axis=1)` 과 `clip(axis=0)` — 행 단위.
- `neutralize` 는 `_residualize` 의 날짜 루프 — 행 단위. 설계행렬은 섹터 더미(정적 라벨의 타일링)와 `size`·`beta`
  (`_aligned_daily` 로 같은 날짜 행을 reindex) — 각 행이 같은 날짜만 읽는다.
- 부호 `-x` — 셀 단위.
그러므로 신호일 행에서 꼬리를 건 값과, 전 거래일에서 건 뒤 신호일 행을 뽑은 값은 같은 부동소수 연산 순서를 거친다.
`tests/factor/test_audit_fix_perf_equivalence.py::TestFactorPanelEquivalence` 가 `check_exact=True` 로 고정한다.

메모리·복잡도:
- 일별 팩터: 기본식 D × N 은 여전히 한 번 만들고(예: `mom` 은 `close.shift` 두 장), 꼬리만 D_sig × N 이다. 중립화 더미
  타일링이 D × N × K 에서 D_sig × N × K 로 약 21배 줄었다.
- **분기 팩터: 꼬리는 분기 그리드(≈120행)에서 가볍지만, 5단계 `eval_daily` 가 결과를 전 거래일 D × N 으로 승격한다.**
  이 프레임은 승격 LRU 에 들어가 `del daily` 로도 해제되지 않고, 신호일 행(약 5%)만 쓰인다. `to_daily` 를 신호일 캘린더로
  직접 부르면 각 신호일 d 의 값(`datekey ≤ d` 의 최신 분기)이 같으므로 비트 동일하게 D × N 을 피할 수 있다(§5 신규).
  E안 5팩터 중 GP_A·IT_TURNOVER·REVENUE_GROWTH_YOY 가 이 경로다.
- 캐시 키가 신호일 전체가 아니라 (길이, 처음, 끝)이다. 길이와 양 끝이 같은 서로 다른 신호일 집합(예: 서로 다른 freq 가
  우연히 같은 길이·양 끝을 가지는 경우)은 같은 키가 된다. 현재 설정은 전부 `"ME"` 라 일어나지 않는다(Low).

### 4.5 `FactorPipeline.signal_dates`

- `pd.Series(cal, index=cal).resample(freq).last().dropna()` — 각 구간(월)의 마지막 **실제 거래일**. 거래일이 없는 구간은
  `dropna` 로 빠진다. 결과는 `close.index` 의 부분집합이라 B-2 가드와 `forward_returns_at` 의 빠른 경로가 성립한다.
- 마지막 구간이 덜 찬 경우(스토어가 2026-09-10 에서 멈췄다) 2026-09-10 이 신호일이다. `holdings` 에는 의도된 동작이고,
  백테스트에서는 마지막 신호의 체결일(t+1)이 데이터 밖이다 — 엔진이 처리한다(`backtest/engine.py` 리뷰).
- 호출마다 O(D) 리샘플을 한다. `_composite` 미스, `regime_scores`, `selected_scores`, `evaluator`, `_forward_returns` 에서
  부른다. 비용은 작다.

### 4.6 `FactorPipeline.scores`

- `weights = factor_weights or config.factor_weights` — 빈 dict 도 falsy 라 설정 가중치로 돌아간다.
- `_composite(config.resolved_factors(), config.signal_freq, weights)` 로 위임한다(B-3 수정됨).
- 반환 프레임은 캐시 객체 그 자체다. 소비자 `backtest/engine.py::_select`(`scores.loc[...]`·`searchsorted`)와
  `holdings.py::current_holdings`(`scores.loc[[score_date]]`)는 읽기만 한다. 앞으로 제자리 변경(`scores.fillna(..., inplace=True)`
  등)을 넣는 소비자가 생기면 이후 모든 시도가 오염된다 — 방어 장치(복사 또는 `flags.writeable=False`)는 없다(Low).

### 4.7 `FactorPipeline._composite`

1. 키 `(tuple(s.name for s in specs), freq, None 또는 tuple(weights.items()))`. 정렬하지 않는다 —
   `composite_score` 가 dict 순서대로 더하므로 순서가 다르면 ulp 차이가 날 수 있어서다(독스트링).
2. 히트면 `move_to_end` 후 반환. 미스면 신호일·패널을 만들고 `composite_score(panels, weights)`, 넣고 4개 초과분을 오래된
   순으로 버린다.
- 일관성: 패널 캐시를 지우지 않으므로 같은 키는 언제나 같은 입력이다. `ctx` 승격 캐시를 비워도 패널은 영향이 없다.
- `w_` 연속 파라미터 탐색이면 시도마다 키가 달라 LRU 가 계속 미스한다(비용은 수정 전과 같다). 현재 `configs/space*.json`
  에는 `w_` 키가 없어 모든 시도가 같은 키를 쓴다.
- 가중치 값이 `int` 와 `float`(1 과 1.0)로 섞이면 `tuple(items)` 해시가 같아 같은 키가 된다 — 값도 같으므로 무해하다.

### 4.8 `FactorPipeline._forward_returns`

- `forward_returns_at(self.close, dates, horizon)` 를 `(freq, horizon)` 으로 캐시한다(B-4 수정됨).
- `close` 가 float64 이고 인덱스가 유일하며 신호일이 전부 캘린더 안이면 D_sig 행만 위치로 뽑는다. 아니면 정의대로
  D × N 세 장을 만든다(`research/ic.py` 리뷰 §4.2).
- fwd 의 마지막 `1+h` 거래일 안쪽 신호일은 NaN(청산가 없음)이다. 상장폐지로 청산가가 NaN 인 종목도 NaN 이 되어 IC 에서
  빠진다(`research/ic.py` 리뷰의 상장폐지 지적).

### 4.9 `FactorPipeline.regime_scores`

1. 캐시 키 `(config.factors, benchmark, freq, min_months, horizon)` — `subscribed` 가 키에 없어, 같은 팩터 목록에
   구독만 다른 두 설정이 한 파이프라인에서 돌면 첫 결과를 재사용한다(Low, 실사용 경로에서는 설정이 하나다).
2. `dates`, `specs = resolved_factors()`, `panels = factor_panel(...)`.
3. `benchmark = close.get(config.benchmark)` — 없으면 `ValueError`. `classify(benchmark).reindex(dates, method="ffill")`.
   `classify` 는 추세(`pct_change(TREND_DAYS) > 0`)와 확장 윈도 분위수 변동성 임계로 판정한다 — 과거만 본다
   (`tests/factor/test_regime.py::TestClassify::test_threshold_uses_only_past_data`).
4. `fwd = _forward_returns(freq, horizon)`, `ic = DataFrame({name: rank_ic(panel, fwd)})` — D_sig × F.
5. `normalized = {name: rank_normalize(panel)}` — F 장의 D_sig × N.
6. `lag = max(1, horizon // 21) + 1` → horizon 21 이면 2. 행 i 마다:
   - `usable = ic.iloc[: max(0, i − lag)]` — IC 행 0 … i−3.
   - `regime_now = regimes.iloc[i]`. `classify` 가 UNKNOWN 이면 문자열 값이라 truthy 다. 현재 레짐이 UNKNOWN 이어도 과거
     UNKNOWN 표본이 12개 이상이면 그 표본으로 가중한다 — "모르는 레짐끼리 묶기"가 된다(UNKNOWN 은 히스토리 앞부분에만 나와 실데이터에서는 드물다). `reindex(ffill)` 가 첫 신호일
     앞에서 NaN 을 내면 NaN 도 truthy 지만 `== NaN` 비교가 전부 False 라 1/N 으로 후퇴한다.
   - `len(usable) ≥ min_months` 이고 같은 레짐 표본 ≥ 12 면 `mean_ic` 중 양수만 합 1 로 정규화.
   - 아니면 `dict.fromkeys(panels, 1/F)` — `config.factor_weights` 는 무시한다.
   - `row = sum(normalized[n].loc[date] * w)` — Series 덧셈이라 **가중 팩터 중 하나라도 NaN 인 종목은 NaN** 이다.
     `composite_score` 는 관측 가중치 합으로 나누고 커버리지 50% 이상이면 점수를 주므로, 레짐 경로의 후보 집합이 체계적으로
     좁다(§5 신규). 같은 팩터 목록으로 레짐 on/off 를 비교하면 가중 방식과 후보 규칙이 함께 바뀐다.
   - `out.loc[date] = row` — 열 정렬 대입이라 패널에 없는 종목은 NaN(초기값 0.0 이 남지 않는다).
7. 캐시에 넣고 반환.
- 수식: 행 i 의 점수 `s_i = Σ_f w_{i,f} · Φ⁻¹(rank_pct_f − 0.5/n_f)`, `w_{i,f} = IC̄_f⁺ / Σ IC̄⁺`(같은 레짐, 지연 적용).
- 복잡도: Python 루프 O(D_sig · F · N)(감사 B-12). 1회 계산 후 캐시.
- 중복 구현: `research/regime.py::weights_for_regime` 이 같은 로직을 따로 갖고 테스트는 그쪽만 검증한다(감사 D-3).
- **월간 전제**: `lag` 는 "horizon 거래일 ≈ horizon/21 개월"로 신호 행 수를 정한다. `signal_freq="W"` 면 IC 행 j 의 창
  (≈4.4주)이 i−3 주에서 시작해 i 를 넘는다 — 미래 수익이 가중에 들어간다(§5 신규, 현재 설정은 전부 `"ME"`).

### 4.10 `FactorPipeline.selected_scores`

1. 키 `(factors, select_top_k, select_method, Timestamp(train_end))`. 미스면 `SELECTORS[select_method]`(오타는 `KeyError`),
   전체 패널, `fwd = _forward_returns(freq, horizon)` 로 `select(panels, fwd, end=train_end, k=k)`.
2. 선택은 `research/selection.py` 가 `fwd.index ≤ end` 에서 마지막 `DEFAULT_LAG=2` 행을 버린 구간만 본다. 관측이
   `min_months=36` 미만이면 **전체 팩터**(1/N 후퇴)를 돌려준다.
3. 합성: `chosen = [s for s in resolved_factors() if s.name in names]`(설정 순서) → `_composite(chosen, freq, None)` —
   선택 경로는 `config.factor_weights` 와 `w_` 오버라이드를 둘 다 무시하고 균등 가중이다.
- 캐시 키에 `horizon`·`freq` 가 없다. 현재 호출은 전부 기본값이라 무해하다(Low).
- `train_end` 가 학습 끝이 아니라 데이터 시작일이면(아래 `evaluator` 의 `train_end or start`) 관측 0 → 전체 팩터를 고른다.
  `cmd_pbo` 가 이 경로다(§5 신규).

### 4.11 `FactorPipeline.universe`

- 미스면 `build_universe(ctx, config)` 후 `ctx.clear_promote_cache()`(B-1 수정됨). 유니버스 필터의 Altman Z·순이익 승격
  프레임(`universe/filters.py` 의 `ctx.eval_daily`)이 LRU 에 남아 폴드 루프 내내 살아 있던 문제를 없앤다.
- 마스크 자체는 D × N bool(풀 폭 ≈160MB)로 영구 캐시된다.

### 4.12 `FactorPipeline.exposure`

1. `timing_ma_days` 와 `target_vol` 이 둘 다 None 이면 `None`.
2. 벤치마크 가격: `ctx.meta["benchmark_return"]`(`store.build_context` 가 `close[benchmark].pct_change(fill_method=None)` 으로
   넣는다)이 있으면 `(1 + bench.fillna(0)).cumprod()` 로 지수를 재구성한다. 없으면 `close[benchmark]`, 그것도 없으면
   `ValueError`.
   - 재구성 지수는 결측일 수익을 0 으로, **결측 다음 날 수익도 NaN→0** 으로 만든다(`fill_method=None` 은 결측 다음 날 수익을
     NaN 으로 둔다). 벤치마크에 가격 공백이 있으면 공백 전후 변화가 지수에서 영구히 사라진다(감사 1-13 과 같은 계열). SPY 는
     실데이터에 공백이 없어 현재 영향은 없다(Low).
3. 이평 타이밍: `momentum_exposure(bench_close, ma_days, reentry_days)` — 워밍업(이평 미정의) 구간은 1.0(투자).
4. 변동성 타깃: `volatility_target_exposure(bench_close.pct_change(), ...)` — 워밍업·실현변동성 0 은 1.0.
   `pct_change()` 는 기본 `fill_method` 를 쓴다. 재구성 지수에는 NaN 이 없어 무해하지만, `close_b` 경로에서 결측이 있으면
   pandas 2.x 의 폐기 경고와 함께 앞값 채움이 일어난다.
5. 둘 다 있으면 곱한다(`extra.reindex(combined.index).fillna(1.0)`). `backtest/timing.py::combine_exposures` 와 같은 로직의
   중복 구현이다(감사 D-3).
- 노출 변경의 거래비용은 엔진이 물린다(감사 1-2, 수정됨(PR fix/audit-critical-high)).

### 4.13 `FactorPipeline.run`

1. `scores = regime_scores(config)` 또는 `scores(config)` — `select_top_k` 는 보지 않는다. `select_top_k>0` 설정을
   `opt-factor backtest`·`report`·`holdings` 로 돌리면 선택 없이 전체 팩터 합성으로 돈다(독스트링에 없다, Low).
2. `ctx.clear_promote_cache()`.
3. `run_backtest(close, scores, config.backtest, universe=universe(cfg), market_caps=ctx.daily.get("mcap"),
   exposure=exposure(cfg), sectors=ctx.meta.get("sector"), start, end)` — `returns` 는 넘기지 않아 엔진이 직접 만든다.

### 4.14 `FactorPipeline.evaluator`

생성 시(한 번):
1. `universe_mask = universe(base.universe)`, `exposure = exposure(base)`, `mcap = ctx.daily.get("mcap")`.
2. `daily_returns = close.pct_change(fill_method=None)` — D × N 한 장을 폴드 내내 공유한다. 가격 공백 다음 날 수익이 NaN 이
   되고 엔진이 0 으로 채워 재개 갭이 사라진다(감사 1-13, Medium, 미수정).
3. `for spec in base.resolved_factors(): factor_panel(spec, dates)` 후 `ctx.clear_promote_cache()`(B-1 수정됨). 첫 evaluate 에서
   하던 계산을 앞당길 뿐 같은 키·같은 신호일이다(`TestClearPromoteCache::test_evaluator_prewarms_panels_and_clears`).
   - 이 시점에 `closeunadj`·`volume` 일별 패널(풀 폭 ≈2.5GB)을 놓을 수 있지만 놓지 않는다(감사 B-8, Medium, 미수정).

`evaluate(params, start, end, train_end=None)`(호출마다):
1. `bt_kwargs` = `_BT_KEYS` 에 있는 키, `weight_overrides` = `w_` 접두 키(`float` 변환).
2. `unknown = set(params) − _BT_KEYS − {w_<n>}` — `w_` 로 시작하는 키는 **항상 통과**한다. `w_GP_AA` 같은 오타는 잡히지 않고
   효과도 없다(감사 1-9, Medium, 미수정).
3. `bt_config = replace(base.backtest, **bt_kwargs)` — 값 검증은 `BacktestConfig` 몫이다.
4. `weights = {**(base.factor_weights or {}), **overrides}` — `factor_weights=None` 에서 일부만 지정하면 나머지 팩터 가중치가
   0 이 된다(감사 1-9).
5. 분기: `select_top_k>0` → `selected_scores(base, train_end or start)`; `regime_conditional` → `regime_scores(base)`;
   아니면 `scores(base, weights)`. 앞의 두 경로에서 `w_` 는 조용히 무시되고 시도 수만 늘린다(감사 1-9).
6. `run_backtest(..., returns=daily_returns)` 의 `result.returns` 를 돌려준다.
- 예외는 위로 전파된다. `optimize/search.py` 의 `_safe_eval` 이 경고 로그와 함께 −inf 로 바꾸고, 전 시도 실패면 멈춘다
  (감사 1-6, 수정됨(PR fix/audit-critical-high)).
- **`train_end or start`**: walk-forward 는 `train_end` 를 항상 넘긴다(`walkforward.py` 의 `wants_fold`). `cmd_pbo` 는
  `evaluate(params, start, end)` 로 부르므로 `train_end=None` → `start`(데이터 첫날)로 선택한다. 관측 0 이라 선택기가 전체
  팩터를 돌려주고, PBO 는 `select_top_k` 전략이 아니라 "전체 팩터 균등 합성"을 잰다(§5 신규).

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| High | `factor/pipeline.py::FactorPipeline.universe` · `run` · `evaluator` | 승격 LRU(일별 프레임 최대 4장, 풀 폭 ≈5GB)가 walk-forward 끝까지 남았다. 유니버스 완성 후·패널 전부 계산 후 `ctx.clear_promote_cache()` 를 부른다 | B-1 — 수정됨(PR fix/audit-critical-high) |
| High | `factor/pipeline.py::FactorPipeline.factor_panel` | 일별 그리드 팩터의 꼬리(윈저·중립화)를 D 행 전체에서 계산하고 신호일만 남겼다. 신호일로 먼저 줄이고 `Given` 리프 위에 꼬리를 다시 건다(값 비트 동일, 가드 포함) | B-2 — 수정됨(PR fix/audit-critical-high) |
| High | `factor/pipeline.py::FactorPipeline._composite` | 합성 스코어를 시도마다 다시 만들었다. 순서 보존 키의 LRU(4) | B-3 — 수정됨(PR fix/audit-critical-high) |
| High | `factor/pipeline.py::FactorPipeline._forward_returns` | `selected_scores`·`regime_scores` 가 폴드마다 D × N 순방향 수익 세 장을 만들었다. `forward_returns_at` + `(freq, horizon)` 캐시 | B-4 — 수정됨(PR fix/audit-critical-high). `cli.py` 의 `cmd_validate`·`cmd_report` 는 그대로(`cli.py` 리뷰) |
| Medium | `factor/pipeline.py::FactorPipeline.evaluator` | `w_` 키 오타가 통과하고, `factor_weights=None` 에서 일부만 지정하면 나머지 팩터 가중치가 0, 선택·레짐 경로에서는 `w_` 가 조용히 무시된다 | A 1-9 — 미수정 |
| Medium | `factor/pipeline.py::FactorPipeline.evaluator` | 패널을 미리 만든 뒤에도 `closeunadj`·`volume` 일별 패널(≈2.5GB)을 폴드 루프 내내 보유한다. 패널 미리 계산과 승격 캐시 비우기는 들어갔고 필드 해제만 빠졌다 | B-8 — 부분 수정 |
| Medium | `factor/pipeline.py::FactorPipeline.evaluator` | `daily_returns = close.pct_change(fill_method=None)` → 엔진 `fillna(0)` 로 거래정지 재개 갭이 사라진다 | A 1-13 — 미수정(원인은 엔진 규약) |
| Medium | `factor/pipeline.py::StrategyConfig.resolved_factors` | 구독 밖 팩터를 **로그 없이** 뺀다. 독스트링은 "경고 후 제외"라 적고, 같은 판정의 `FactorRegistry.available` 은 경고를 남긴다. CLAUDE.md §1 위반 — 설정한 팩터보다 적게 돈 사실이 어디에도 안 남는다 | 신규 |
| Medium | `factor/pipeline.py::FactorPipeline.regime_scores` | 행 합을 `sum(Series)` 로 해 가중 팩터 하나라도 NaN 인 종목을 통째로 NaN 으로 만든다. `composite_score` 는 커버리지 50% 이상이면 점수를 준다. 레짐 on/off 비교에서 가중 방식과 후보 집합이 함께 바뀌고, 이 탈락은 로그되지 않는다 | 신규 |
| Medium | `factor/pipeline.py::FactorPipeline.regime_scores` · `selected_scores` | IC 지연을 신호 **행** 수(레짐 `horizon//21+1`, 선택 `DEFAULT_LAG=2`)로 둔다 — 행 = 1개월 전제다. `signal_freq` 가 주간이면 21거래일 창이 판정일을 넘어 미래 수익이 가중·선택에 들어간다. 가드 없음(현재 설정은 전부 `"ME"` — 잠복) | 신규 |
| Medium | `factor/pipeline.py::FactorPipeline.evaluator` | `train_end` 가 없으면 `start` 로 선택한다. `cmd_pbo` 는 `train_end` 없이 전 구간을 부르므로 `select_top_k>0` 전략의 PBO 가 실제로는 "전체 팩터 균등 합성"의 PBO 가 된다(관측 0 → 선택기 1/N 후퇴). 경고 없음 | 신규 |
| Medium | `factor/pipeline.py::FactorPipeline.factor_panel` | 분기 그리드 팩터는 꼬리 후 `eval_daily` 가 전 거래일 D × N 으로 승격하고(승격 LRU 에도 들어간다) 신호일 행만 쓴다. `to_daily` 를 신호일 캘린더로 직접 부르면 값이 같으면서 D × N 을 피한다(E안 5팩터 중 3개가 이 경로). 성능만, 수치 영향 없음 | 신규 |
| Medium | `factor/pipeline.py::FactorPipeline.exposure` · `regime_scores` | 타이밍 결합과 레짐 가중을 인라인으로 재구현하고, 테스트는 복제본(`combine_exposures`·`weights_for_regime`)만 검증한다 | B D-3 — 미수정 |
| Low | `factor/pipeline.py::FactorPipeline.regime_scores` | 신호일마다 `out.loc[date] = row` Python 루프 O(D_sig·F·N)(1회, 캐시됨) | B-12 — 미수정 |
| Low | `factor/pipeline.py::FactorPipeline.run` · `evaluator` | `run` 은 `select_top_k` 를 무시하고 `regime_conditional` 만 본다. `evaluate` 는 반대로 `select_top_k` 가 우선이다. 둘 다 켠 설정을 검증하지 않는다 — `backtest`/`report`/`holdings` 가 walk-forward 와 다른 스코어로 돈다 | 신규 |
| Low | `factor/pipeline.py::FactorPipeline.exposure` | 벤치마크 지수를 `(1 + ret.fillna(0)).cumprod()` 로 재구성해 가격 공백 다음 날 수익을 버린다(1-13 계열). SPY 는 공백이 없어 현재 무영향 | 신규 |
| Low | `factor/pipeline.py::FactorPipeline.selected_scores` · `regime_scores` | 캐시 키에 `horizon`·`signal_freq`(선택), `subscribed`(레짐)가 없다. 현재 호출은 기본값뿐이라 잠복 | 신규 |
| Low | `factor/pipeline.py::FactorPipeline.factor_panel` | 캐시 키가 신호일 전체가 아니라 (길이, 처음, 끝)이다. 서로 다른 신호일 집합이 같은 키가 될 수 있고, 빈 신호일이면 `IndexError` | 신규 |
| Low | `factor/pipeline.py::FactorPipeline.scores` · `_composite` | 캐시된 프레임을 호출자와 공유한다. 현재 소비자는 읽기만 하지만 쓰기 방지 장치가 없어, 제자리 변경 하나가 이후 모든 시도를 오염시킨다 | 신규 |

## 6. 테스트 커버리지

| 테스트 | 덮는 것 |
|---|---|
| `tests/factor/test_audit_fix_perf_equivalence.py::TestFactorPanelEquivalence` | B-2: 레지스트리 팩터 4개(PGPR·SIZE·MOM_12_1 일별, GP_A 분기)와 임시 중립화 스펙 3개(섹터, 섹터+사이즈, 분기 섹터)에서 옛 경로와 `check_exact=True` 동일. 중립화 회귀가 신호일 행에서만 도는지(spy). 신호일이 인덱스에 빠졌을 때 ffill 폴백 |
| `tests/factor/test_audit_fix_perf_equivalence.py::TestScoreCache` | B-3: 반복 호출 캐시 히트, 가중치 차이, LRU 한도, `selected_scores` 가 옛 경로와 동일 |
| `tests/factor/test_audit_fix_perf_equivalence.py::TestForwardReturnsAt::test_pipeline_cache_matches_old_formula` | B-4: `_forward_returns` 가 `forward_returns(...).reindex` 와 동일 |
| `tests/factor/test_audit_fix_perf_equivalence.py::TestClearPromoteCache` | B-1: `universe` 가 승격 캐시를 비우는지, `evaluator` 가 패널을 미리 만들고 비우는지, 비운 뒤 값이 같은지 |
| `tests/factor/test_dsl.py::TestPanelCacheMemory` | 패널 캐시가 일별이 아니라 신호일 그리드를 들고 있는지, 반복 호출 값 동일 |
| `tests/factor/test_production.py::TestPipelineE2E` | 합성 스토어에서 `run`·`n_stocks`·`evaluator` 의 모르는 파라미터 거부·walk-forward 통합 |
| `tests/factor/test_regime.py::TestRegimeScoresNoLookAhead` | `regime_scores` 가 미래 데이터 추가에 과거 점수가 변하지 않는지(히스토리 길이 2200 vs 2900) |
| `tests/factor/test_shipped_configs.py` | 배포 설정의 팩터 이름이 해석되고 공간 키가 파이프라인에 받아들여지는지 |

공백:
- `resolved_factors` 가 팩터를 뺄 때 경고를 남기는지 확인하는 테스트가 없다(현재 남기지 않는다).
- `exposure` 의 이평 × 변동성 타깃 결합, `benchmark_return` 재구성 경로를 직접 부르는 테스트가 없다(`test_vol_target.py`·
  `test_static_timing.py` 는 `backtest/timing.py` 함수만 본다).
- `regime_scores` 의 NaN 전파(종목 탈락)와 `composite_score` 커버리지 규칙의 차이를 고정하는 테스트가 없다.
- `signal_freq` 가 `"ME"` 가 아닐 때 레짐·선택의 지연이 미래를 보지 않는지 검사하는 테스트가 없다.
- `evaluate(params, start, end)`(train_end 없음)로 `select_top_k` 전략을 부를 때의 동작(= `cmd_pbo` 경로)을 다루는 테스트가 없다.
- `evaluator` 의 `w_` 오버라이드 경로(부분 지정, 오타) 테스트가 없다.
- 분기 팩터의 승격이 신호일 캘린더로 바로 갈 수 있다는 동일성(신규 성능 지적)을 검증하는 테스트가 없다.
