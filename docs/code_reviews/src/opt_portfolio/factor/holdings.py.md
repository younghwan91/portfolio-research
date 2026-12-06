# `src/opt_portfolio/factor/holdings.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진의 운용 출구. 백테스트가 "과거에 무엇을 샀어야 했나"라면 이 모듈은 "오늘 무엇을 사는가"를
  답한다. 모듈 독스트링의 핵심 약속은 **백테스트 엔진과 같은 규칙**(선정 `_select`, 비중 `compute_weights`)을 쓴다는 것이다.
- **누가 import 하는가** (`grep -rn "factor.holdings" src scripts tests`):
  - `src/opt_portfolio/factor/cli.py::cmd_holdings` — `current_holdings`, `rebalance_plan`(함수 안 지연 import).
    `opt-factor holdings --store … --config … [--as-of] [--current] [--out]`.
  - `tests/factor/test_holdings.py` — `current_holdings`, `rebalance_plan`.
- **무엇을 import 하는가**: `pandas`; `opt_portfolio.factor.backtest.engine`(`MIN_COV_OBS = 60`, 비공개 `_select`),
  `opt_portfolio.factor.portfolio.weights.compute_weights`. 비공개 함수(`_select`)를 모듈 밖에서 가져오는 결합이 있다.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `current_holdings` | 함수 | `(scores: pd.DataFrame, close: pd.DataFrame, *, n_stocks=20, weighting="equal", max_weight=0.10, universe: pd.DataFrame \| None = None, market_caps: pd.Series \| None = None, cov_window=252, as_of: pd.Timestamp \| None = None) -> pd.DataFrame` | 신호일(`as_of` 또는 스코어 마지막 날) 기준 상위 `n_stocks`. 출력 인덱스 = 티커, 컬럼 `weight`(합 1 목표, 무차원)·`score`(합성 스코어)·`price`(거래일의 **수정 종가**). `weight` 내림차순. 후보가 없으면 빈 프레임(컬럼만). 엔진과 달리 밴드·섹터 상한·`ir_scale`/`view_confidence`·타이밍 노출을 적용하지 않는다(A 1-7) |
| `rebalance_plan` | 함수 | `(target: pd.Series, current: pd.Series) -> pd.DataFrame` | 두 비중의 합집합 티커에 대해 `target`·`current`(결측 0)·`diff = target − current`·`action`(매수/매도/유지). `diff` 내림차순. 편도 회전율은 `diff.abs().sum()/2`(엔진 비용 모델 규약과 같다 — 두 비중이 각각 합 1 일 때만 의미가 같다) |

## 3. 데이터 흐름

```text
cmd_holdings
   pipeline, config = _pipeline(args)                       (스토어 → 컨텍스트, close·closeunadj·volume·mcap 적재)
   scores   = regime_scores(config) 또는 scores(config)     (D_sig × N, 월말 그리드)
   universe = pipeline.universe(config.universe)            (D × N, bool)
   mcap     = ctx.daily["mcap"].iloc[-1]                    (데이터 마지막 날 시총 — as_of 무시, A 1-7 e)
   current_holdings(scores, close, n_stocks, weighting, max_weight, universe, mcap, cov_window, as_of)
      signal_date = as_of 또는 scores.index[-1]
      trade_date  = close.index 에서 signal_date 이하 마지막 날     (앞서면 −1 → 마지막 날로 감김, A 1-8)
      score_date  = scores.index 에서 signal_date 이하 마지막 날    (같은 감김)
      latest      = scores.loc[[score_date]] 를 trade_date 로 라벨 교체      (1 × N)
      mask        = universe 의 signal_date 이하 마지막 행을 trade_date 로 라벨 교체 (없으면 None → 필터 없음)
      selected    = engine._select(latest, close, mask, trade_date, n_stocks)   (≤ n, 스코어)
      window      = close.loc[:trade_date, names].tail(cov_window)
      returns     = window.pct_change().dropna(how="all")       (기본 fill_method=pad, how="all" — 엔진과 다름, A 1-7 d)
      len(returns) < 60 이고 equal/value 가 아니면 weighting = "equal"
      weights     = compute_weights(weighting, returns, selected, max_weight, market_caps)
      → DataFrame(weight, score, price = close.loc[trade_date, names]) 정렬
   (CLI) 타이밍 노출은 출력만 하고 CSV 비중에 반영하지 않는다(A 1-7 f)
   (CLI) --current CSV → rebalance_plan(target=held.weight, current)
```

- **look-ahead**: 스코어·유니버스·종가·수익률 창은 모두 `signal_date`/`trade_date` 이하만 쓴다. 예외는 CLI 가 넘기는
  `market_caps = mcap.iloc[-1]` 로, 과거 `--as-of` 재현 시 BL·value 가중에 **미래 시총**이 들어간다(A 1-7 e).
  `--as-of` 가 데이터 시작보다 이르면 `searchsorted − 1 = −1` 이 마지막 행을 가리켜 **오늘 보유목록**을 오류 없이 낸다(A 1-8).
- **조용히 달라지는 지점**: 유니버스 행을 찾지 못하면(`loc < 0` 또는 빈 유니버스) 필터 없이 선정한다. 관측 부족 시
  스킴이 `equal` 로 바뀐다. 둘 다 로그가 없다.

## 4. 심층 리뷰

### 4.1 `current_holdings`

**단계별**

1. `signal_date`: `as_of` 가 있으면 그 날, 없으면 `scores.index[-1]`(마지막 월말 신호일). `as_of` 가 없을 때 신호일은
   "오늘"이 아니라 **마지막 월말**이다. 월중에 실행하면 지난달 말 스코어로 지난달 말 종가 기준 목록이 나온다(의도된 규약 —
   엔진도 월말 신호로 리밸런싱한다).
2. `trade_date = close.index[searchsorted(signal_date, "right") − 1]`: 신호일 이하 마지막 거래일. 신호일이 휴일이어도
   직전 거래일을 잡는다. 신호일이 데이터 시작보다 이르면 인덱스 −1 → **마지막 거래일**로 감긴다(A 1-8).
3. `score_date` 도 같은 방식(같은 감김). 주석의 설명대로 `_select` 는 `date not in scores.index` 일 때 searchsorted 로 이전
   스코어를 집는데, 그 경로가 "한 달 전 스코어"를 집는 사고를 막으려고 쓸 행을 명시적으로 고정하고 라벨을 `trade_date` 로
   바꾼다. `as_of` 가 월중이면 `score_date` 는 지난 월말, `trade_date`·유니버스는 `as_of` 근처라 **서로 다른 날짜의 정보를
   섞는다.** 엔진은 신호일 하나(월말)에서 스코어·유니버스·종가를 같이 본다. 월중 `as_of` 의 결과는 엔진이 낼 수 없는 조합이다.
4. 유니버스: `searchsorted − 1 ≥ 0` 이면 그 행을 `trade_date` 라벨로 바꿔 넘긴다. 주석은 "있어야 할 필터가 사라지는 쪽이
   더 위험하다"고 하는데, `loc < 0` 이거나 `universe` 가 비어 있으면(`len(universe) == 0`) `mask = None` 으로 **필터 없이**
   선정한다 — 주석이 경계한 바로 그 결과다. 실제로는 유니버스 인덱스가 `close` 와 같아서 `loc < 0` 이면 2단계에서 이미
   감김(A 1-8)이 일어나 있다.
5. `_select(latest, close, mask, trade_date, n)`: 스코어 NaN 제거 → `close.loc[trade_date]` 가 있는 종목만 → 유니버스 True 만 →
   `nlargest(n)`. 엔진은 밴드용으로 `n × hold_multiple` 을 뽑고 `select_with_band` 로 기존 보유를 유지하지만 여기는 단순 상위 n
   이다(A 1-7 a — `strategy_band_*.json` 계열에서 실제 보유와 다르다).
6. 수익률 창: `close.loc[:trade_date, names].tail(cov_window)` → `pct_change()`(pandas 기본 `fill_method="pad"`: 결측 가격을
   앞값으로 채워 수익률 0 을 만들고, pandas 2.x 에서 FutureWarning) → `dropna(how="all")`. 엔진은 `fill_method=None` 후
   `dropna(how="any")` 로 관측 수를 센다(A 1-7 d). 신규 상장 종목이 섞이면 엔진은 관측 부족으로 `equal` 폴백하는데 여기는
   행 수가 충분해 공분산 스킴을 돌리고, 그 안에서 LW 가 NaN 행을 다시 버려 실제 관측이 훨씬 적은 공분산을 쓴다.
7. 폴백: `len(returns) < 60` 이고 `equal`/`value` 가 아니면 `equal`. 엔진은 `value` 도 폴백한다(A 1-7 d). 로그 없음.
8. `compute_weights(weighting, returns, selected, max_weight, market_caps)`: `ir_scale`·`view_confidence` 를 넘기지 않아
   MVO/BL 이 모듈 기본값(0.03, 0.5)으로 돈다(A 1-7 c). 섹터 상한(`cap_sector_weights`)을 적용하지 않는다(A 1-7 b).
9. 출력: `weights.reindex(names)` — 엔진은 여기서 `fillna(1/n 또는 0)` 를 하지만 holdings 는 하지 않는다. NaN 비중이 남으면
   (weights 리뷰 §5 의 NaN 경로) CSV 에 NaN 이 그대로 나간다. CLI 는 `held['weight'].sum()` 만 출력해 NaN 이 합에서 빠진 값을 보여준다.
10. `price = close.loc[trade_date, names]`: 스토어 `close` 는 Sharadar `closeadj`(벤더 정의상 분할·배당 조정, 저장소 실측
    기록 없음)다. 조정은 과거 쪽으로 적용되므로 최신 날짜에서는 실제 종가와 같지만, 과거 `--as-of` 에서는 실제 체결 가능
    가격이 아니다. 주문 수량 계산에 쓰면 틀린다.
    `closeunadj` 를 써야 한다.

**엣지 케이스**
- 스코어가 비면 `scores.index[-1]` 에서 `IndexError`.
- 선정 종목이 `n_stocks` 보다 적으면(유니버스가 얇음) 1/k 가 `max_weight` 를 넘을 수 있고 `cap_and_normalize` 가 조용히
  균등을 돌려준다(weights 리뷰 §4.1).
- 선정 종목 1개 + 공분산 스킴: 관측 60 이상이면 `ledoit_wolf_cc` 가 `ValueError("관측 부족")`(n < 2).
- `weighting="value"` + `market_caps=None`: 균등 폴백.

**복잡도**: `_select` O(N), 창 슬라이스 O(cov_window · n), 비중 계산 O(n³) 이하. 1회 실행이라 무시할 만하다.

### 4.2 `rebalance_plan`

```text
names = target ∪ current
tgt, cur = 각자 reindex(names).fillna(0)
diff = tgt − cur
action: 기본 "유지";  cur ≤ 0 → "매수";  tgt ≤ 0 → "매도"   (뒤에 쓴 규칙이 이긴다)
```

- `cur ≤ 0` 과 `tgt ≤ 0` 이 동시에 참인 행(두 쪽 다 0 — 예: `--current` CSV 에 비중 0 으로 적힌 비보유 종목)은 "매도"가
  된다. 매도할 것이 없는 종목에 매도 지시가 나간다.
- 음수 비중(공매도)은 `cur ≤ 0` 이라 "매수"로 표시된다. 롱온리 전제라 실사용 영향은 작지만 검증이 없다.
- "유지"는 비중이 크게 바뀌어도(증액·감액) "유지"다. 실제 매매량은 `diff` 열이 담는다.
- `current` 가 합 1 이 아니면(현금 보유, CSV 단위가 % 등) 회전율 `diff.abs().sum()/2` 의 의미가 엔진 규약과 달라진다.
  입력 정규화·검증이 없다. CLI 는 `ticker`·`weight` 열 존재만 확인한다.
- 목표 비중에 타이밍 노출이 반영되지 않으므로(A 1-7 f) 노출 0(현금 신호)인 날에도 전량 매수 계획이 나온다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Medium | `src/opt_portfolio/factor/holdings.py::current_holdings` | 엔진과 다른 규칙: 밴드(`select_with_band`) 없음, 섹터 상한 없음, `ir_scale`/`view_confidence` 미전달, `pct_change` pad + `dropna(how="all")` 관측 계산, `value` 폴백 차이, 타이밍 노출 미반영. CLI 의 `mcap.iloc[-1]` 은 과거 `--as-of` 에 미래 시총(look-ahead) | A 1-7 |
| Medium | `src/opt_portfolio/factor/holdings.py::current_holdings` | `--as-of` 가 데이터 시작보다 이르면 `searchsorted − 1 = −1` 로 최신 날짜에 감겨 오늘 목록을 오류 없이 낸다 | A 1-8 |
| Low | `src/opt_portfolio/factor/holdings.py::current_holdings` | 유니버스 행을 못 찾거나 유니버스가 비면 `mask=None` 으로 필터 없이 선정한다 — 바로 위 주석("있어야 할 필터가 사라지는 쪽이 더 위험하다")과 반대 동작, 로그 없음 | 신규 |
| Low | `src/opt_portfolio/factor/holdings.py::current_holdings` | `price` 가 배당 조정 종가라 과거 `--as-of` 에서 실제 체결 가격이 아니다. 주문 수량 계산에 쓰면 틀린다(`closeunadj` 필요) | 신규 |
| Low | `src/opt_portfolio/factor/holdings.py::current_holdings` | 월중 `as_of` 면 스코어는 지난 월말, 유니버스·거래 가능 여부는 `as_of` 기준으로 서로 다른 날짜를 섞는다 — 엔진이 낼 수 없는 조합 | 신규 |
| Low | `src/opt_portfolio/factor/holdings.py::current_holdings` | 엔진의 `fillna` 를 하지 않아 NaN 비중이 CSV 로 그대로 나갈 수 있다. 비중 합·유한성 검사가 없다 | 신규 |
| Low | `src/opt_portfolio/factor/holdings.py::rebalance_plan` | 목표·현재 모두 0 인 행이 "매도"로 표시된다. 음수 비중은 "매수". `current` 합 1 검증이 없어 회전율 의미가 엔진 규약과 달라질 수 있다 | 신규 |

## 6. 테스트 커버리지

- `tests/factor/test_holdings.py::TestCurrentHoldings` — 상위 n 선정, 비중 합 1, equal 이 균등, 유니버스 마스크 제외.
  고정 가격(전부 100)이라 수익률이 0 이고, 공분산 스킴은 시험하지 않는다.
- `tests/factor/test_holdings.py::TestRebalancePlan` — 매수/매도/유지, 편도 회전율, 빈 current → 전부 매수.
- `tests/factor/test_holdings.py::TestPriceFieldSelection` — 스토어의 가격 필드 선택 적재(이 모듈이 아니라 `PITStore` 경로).

**공백**
- `as_of` 경로 전체(월중·휴일·데이터 이전 — A 1-8)가 시험되지 않는다.
- **엔진 대조 테스트가 없다** — 모듈 독스트링이 가장 중요하다고 한 성질("백테스트와 같은 규칙")을 지키는 테스트가 없다.
  `run_backtest` 의 마지막 리밸런싱 `holdings` 행과 `current_holdings` 결과를 밴드·섹터 상한·value/BL 설정에서 대조해야 한다
  (A 1-7 의 근본 수정 제안과 같다).
- `weighting` 이 `value`/`hrp`/`mvo`/`black_litterman` 인 경로, 관측 부족 폴백, `market_caps` 전달이 시험되지 않는다.
- `rebalance_plan` 의 0/0 행, 음수 비중, 합이 1 이 아닌 `current` 가 시험되지 않는다.
