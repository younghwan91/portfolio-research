# AUDIT_MASTER — 전수 정적 코드 감사 (2026-12-06)

기준 커밋 `5825a3d`(main). 코드는 **한 줄도 실행하지 않았다** — 공유 머신의 부하를 막으려고 테스트·린터·인터프리터를
돌리지 않고 읽기만으로 감사했다. 성능 수치는 전부 코드에서 낸 **추정치**이고, 확인은 `opt-factor optimize` 로그의
`RSS` 줄(walkforward.py:316)로 한다.

| 감사 | 범위 | 산출 |
|---|---|---|
| A — 버그·보안 | `src/`·`scripts/`·`.github/`·`.gitignore` | 버그 21 · 보안/운영 10 · 기존 결함 2 |
| B — 성능·데드 코드 | 핫패스·DuckDB 적재·import 그래프·`pyproject` | 병목 12 · I/O 4 · 데드 코드 5군 · 의존성 9 |
| C — 아키텍처 매핑 | 모듈 의존성·외부 인터페이스 | [`ARCHITECTURE.md`](ARCHITECTURE.md), 격리 규칙 위반 2 · 문서 불일치 7 |

**검증:** Critical·High 11건은 통합 단계에서 오케스트레이터가 해당 줄을 직접 다시 열어 확인했다(아래 표의 '재확인').
Medium 이하는 각 감사자가 줄을 인용해 확인한 것을 그대로 옮겼다. 지적마다 수정 전/후 diff 는 §1~§4 본문에 있다.
본문의 코드 인용은 `text` 블록이다(pre-commit 의 ruff-format 이 마크다운 안 python 블록을 고치므로).

## 요약 — 가장 중요한 다섯 가지

1. **DSR 이 초과수익이 아닌 원시 수익률로 계산된다** (`factor/research/overfitting.py:73`, 호출부 `optimize/walkforward.py:145,150`,
   `scripts/strategy_search_cost.py:124,145`, `scripts/update_readme_performance.py:131`). 같은 엔진의 Sharpe 는 전부
   `RISK_FREE_RATE`(5%)를 뺀다. 게시된 DSR 0.996 · 0.982 는 낙관 쪽으로 기울어 있을 수 있고, 감사 A 의 추정으로는
   0.95 관문 근처까지 내려갈 수 있다. **재계산 전에는 어느 쪽인지 모른다** — `scripts/strategy_search_cost.py`(5초)로 잰다.
2. **API 키가 오류 메시지로 샌다** (`factor/data/sharadar.py:485-493`, `factor/data/fmp.py:121-129`). `raise_for_status()`·
   연결 오류의 메시지가 `api_key=` 쿼리스트링을 담고, CLI 가 잡지 않아 터미널·Airflow 로그에 남는다.
3. **200일 타이밍의 현금 전환에 거래비용이 없다** (`factor/backtest/engine.py:205`). E안의 이탈·재진입마다 약 40bp 가
   빠져 있다 — 규칙 §1-b 의 낙관 방향 어긋남.
4. **walk-forward 폴드가 첫 리밸런싱 전까지 현금이다** (`factor/backtest/engine.py:147-148`). 공식 OOS 가 데이터 시작일에
   따라 달라진다. 지금 스토어(1994-08-11 시작)에서는 분기 리밸런싱 폴드마다 약 7주가 수익 0 으로 이어 붙는다.
5. **메모리 5~12GB 의 큰 몫이 버려지는 계산이다** (`factor/dsl/context.py:36,207`, `dsl/expr.py:541`,
   `factor/pipeline.py:139-148,236`). 승격 캐시가 비워지지 않고(≈5GB), 일별 중립화가 신호일로 줄이기 전에 돈다(≈12GB 피크).
   네 건 모두 수치를 바꾸지 않는 수정이다.

1·3·4 는 **게시된 성과 수치를 바꾼다.** 고친 뒤 E안을 다시 재기 전까지 README 의 수치는 "수정 전 측정"으로 읽어야 한다.

## 1. 치명적 버그 및 엣지 케이스 (감사 A)

### 1-1. [Critical] DSR이 초과수익이 아닌 원시 Sharpe로 계산된다. 공식 유의성 관문이 낙관 쪽으로 기운다
- `src/opt_portfolio/factor/research/overfitting.py:73`, 호출부 `src/opt_portfolio/factor/optimize/walkforward.py:145,150`
```text
sr = float(r.mean() / r.std(ddof=1))          # overfitting.py:73 — rf 차감 없음
```
- 같은 저장소의 다른 Sharpe 계산(`walkforward.annualized_sharpe` :182, `WalkForwardResult.sharpe` :158, `BacktestResult.stats` :85)은 모두 `RISK_FREE_RATE`(=0.05, `config.py:251`)를 뺀다. DSR만 원시 SR을 쓴다. 게다가 `sr_var`(:149)는 초과수익 Sharpe인 목적함수 값에서 추정하므로, 한 식 안에서 두 규약이 섞인다.
- 실패 시나리오(추정): 일별 rf ≈ 0.05/252 ≈ 1.98e-4. 연 변동성을 18%로 잡으면 일별 σ ≈ 0.0113이고, 일별 SR이 0.0175 부풀려진다. OOS 약 6,800일이면 z가 `0.0175·√6799 ≈ 1.4`만큼 커진다. E안의 DSR 0.996(z≈2.65)을 초과수익 기준으로 다시 재면 z≈1.2, DSR≈0.89 수준이 될 수 있다. 그러면 0.95 관문 아래다. **반드시 실제 OOS 시계열로 재계산해 확인해야 한다.** 낙관 쪽 어긋남이라 스스로 드러나지 않는다(규칙 §1-b).
```diff
--- a/src/opt_portfolio/factor/optimize/walkforward.py
+++ b/src/opt_portfolio/factor/optimize/walkforward.py
@@ def deflated_sharpe(self, ann: int = 252) -> float:
+        # 다른 Sharpe 와 같은 초과수익 규약 — sr_var(목적함수)도 초과수익 기준이다
+        excess = self.oos_returns - RISK_FREE_RATE / ann
         if not self.objective_is_sharpe:
-            return deflated_sharpe_ratio(self.oos_returns, max(self.n_trials_total, 1))
+            return deflated_sharpe_ratio(excess, max(self.n_trials_total, 1))
 ...
-        return deflated_sharpe_ratio(self.oos_returns, max(self.n_trials_total, 1), sr_var)
+        return deflated_sharpe_ratio(excess, max(self.n_trials_total, 1), sr_var)
```
점검 장치: `deflated_sharpe` 의 SR 이 `sharpe()/√ann` 과 같은지 비교하는 테스트를 추가한다.

### 1-2. [High] 마켓타이밍(익스포저) 전환에 거래비용을 물리지 않는다. E안 성과가 낙관 쪽으로 기운다
- `src/opt_portfolio/factor/backtest/engine.py:151-155, 194-195, 205`
```text
net = port_ret * exp_applied.reindex(span).to_numpy()     # :205
```
- 비용은 리밸런싱일에만 `rebalance_cost(traded)`로 차감한다(:195). 200일 이평 신호로 노출이 1→0(전량 매도), 0→1(전량 매수)로 바뀔 때는 비용이 0이다. 노출 0인 날 리밸런싱하면 그 비용마저 `×0`으로 사라진다. 변동성 타게팅(`target_vol`)은 매일 노출을 바꾸는데도 비용이 0이다.
- 실패 시나리오: E안(`configs/strategy_lean_timed.json`: `timing_ma_days=200`, 편도 20bp)은 이탈·재진입을 한 번 할 때마다 실제로는 약 2×20bp=40bp를 낸다. 1999~2026년에 왕복이 15~25회라면 누적 6~10%p가 빠져 있다(추정). 규칙 §1-b의 "낙관 방향 어긋남"이다. TAA 오버레이에도 같은 결함이 있다(1-12).
```diff
--- a/src/opt_portfolio/factor/backtest/engine.py
+++ b/src/opt_portfolio/factor/backtest/engine.py
@@
-    net = port_ret * exp_applied.reindex(span).to_numpy()
+    exp_span = exp_applied.reindex(span)
+    net = port_ret * exp_span.to_numpy()
+    # 노출 변경 = 포트폴리오 전체를 |Δexposure| 만큼 사고판 것 — 정가 비용을 문다
+    exp_turn = exp_span.diff().abs().fillna(0.0)
+    net = net - exp_turn.to_numpy() * config.cost.linear_rate
```
점검 장치: 노출이 0↔1을 오가는 합성 시계열로 비용이 `2×linear_rate` 빠지는지 단위 테스트를 둔다.

### 1-3. [High] walk-forward의 각 test 폴드는 첫 리밸런싱 전까지 현금(수익 0)이다. 공식 OOS가 달력 시작일에 따라 왜곡된다
- `src/opt_portfolio/factor/backtest/engine.py:147-148`, `src/opt_portfolio/factor/optimize/walkforward.py:94-108, 305`
```text
rb_dates = rebalance_dates(pd.DatetimeIndex(span), config.rebalance)   # span 첫날은 신호일이 아니다
```
- 폴드마다 `run_backtest(start=test_start)`를 새로 돌리고 `current_w`는 빈 상태에서 출발한다. `test_start = calendar[0] + N년`이라 신호 그리드와 맞지 않는다. 2026-10-05 실측 스토어(`prices` 1994-08-11 시작)라면 폴드가 매년 8/11에 시작하고, E안(`rebalance="QE"`)의 첫 신호는 9/30, 체결은 10/1이다. **매 폴드 약 7주(거래일 약 14%)가 수익 0으로 이어 붙는다.** Sharpe는 이 날들에도 rf 5%를 뺀다. 폴드마다 전량 매수 비용(회전율 100%)도 다시 문다.
- 2026-08-14 게시 수치는 1997-12-31 시작 스토어라 12/31 신호가 폴드 첫날과 겹쳐 영향이 거의 없었을 것이다. **현 스토어로 재측정하면 비관 쪽으로 틀린다.** 방향과 무관하게 공식 수치가 데이터 시작일에 따라 달라지는 것 자체가 결함이다.
```diff
--- a/src/opt_portfolio/factor/backtest/engine.py
+++ b/src/opt_portfolio/factor/backtest/engine.py
@@
     rb_dates = rebalance_dates(pd.DatetimeIndex(span), config.rebalance)
     rb_dates = rb_dates[rb_dates < span[-1]]  # 마지막 날 신호는 체결 불가
+    # 평가 구간 첫날에 보유가 없으면 첫 신호일까지 현금으로 계산된다 — 구간 시작에
+    # 직전 신호(_select 가 searchsorted 로 최근 스코어를 집는다)로 한 번 편입한다.
+    if start is not None and (len(rb_dates) == 0 or rb_dates[0] > span[0]):
+        rb_dates = pd.DatetimeIndex([span[0]]).append(rb_dates)
```
(폴드 사이에 보유를 이어 가는 방식이 더 정확하다. 위 diff는 최소 수정안이다.)

### 1-4. [High] 내부자(SF2) 분기 합계를 청크·페이지 단위로 집계한다. 스토어는 첫 부분합만 남긴다
- `src/opt_portfolio/factor/data/sharadar.py:342-343` (CSV 200,000행 청크), `:258-259` (API 페이지), `:593-608` (`_aggregate_insiders`), `src/opt_portfolio/factor/data/store.py:409-415` (`INSERT ... WHERE NOT EXISTS`)
```text
for chunk in pd.read_csv(path, chunksize=200_000):
    yield from readers[kind](_restore_pit_column(chunk, kind))   # insiders → 청크별 groupby sum
```
- (ticker, 분기)가 청크·페이지 경계에 걸리면 각 청크가 부분합을 낸다. 스토어는 PIT "최초 우선" 규칙으로 **첫 부분합만 남기고 나머지는 조용히 버린다.** 직판 API는 경계 날짜 행을 다시 받으므로(:386-389 "중복은 스토어가 멱등 처리") 원시 거래가 두 페이지 합계에 중복으로 들어가기도 한다. 분기 중간에 증분 적재하면 그 분기 행이 부분합으로 고정되고, 이후 적재로도 갱신되지 않는다.
- 실패 시나리오: SF2 벌크가 날짜순이면 거의 모든 분기 경계가 청크 경계와 교차하고, `insider_net_shares`가 실제보다 작게 저장된다. 이 값을 쓰는 `flow_proxy.py:53` 팩터(`insider_net_shares.ttm()/sharesbas`)의 IC와 백테스트가 틀린다. `filingdate` NaT 행은 groupby가 조용히 버린다(:602).
```diff
--- a/src/opt_portfolio/factor/data/sharadar.py
+++ b/src/opt_portfolio/factor/data/sharadar.py
@@ def load_csv(...)
-        for chunk in pd.read_csv(path, chunksize=200_000):
-            yield from readers[kind](_restore_pit_column(chunk, kind))
+        if kind == "insiders":
+            # 분기 합계는 전량을 본 뒤에만 정확하다 — 청크별 합을 내면 스토어가 첫
+            # 부분합만 남긴다 (CLAUDE.md §1). 원시 행을 모은 뒤 한 번 집계한다.
+            raw = pd.concat(
+                _restore_pit_column(c, kind) for c in pd.read_csv(path, chunksize=200_000)
+            ).drop_duplicates()
+            yield _aggregate_insiders(raw)
+            return
+        for chunk in pd.read_csv(path, chunksize=200_000):
+            yield from readers[kind](_restore_pit_column(chunk, kind))
```
API 경로(`insiders()`)도 같은 방식으로 고친다(티커 그룹 단위로 원시 페이지를 모아 중복 제거 후 집계). 진행 중인 분기는 적재하지 않거나 갱신 가능한 테이블로 분리한다.

### 1-5. [High] `opt-factor report`는 항상 `AttributeError`로 죽는다
- `src/opt_portfolio/factor/cli.py:607-614` (report 서브파서에 `--tickers-file` 없음), `:280` (`_pipeline` 이 `args.tickers_file` 접근), `:351`
```text
tickers = _read_ticker_file(Path(args.tickers_file)) if args.tickers_file else None   # :280
```
- 실패 시나리오: `opt-factor report --store s.duckdb --config c.json` → `AttributeError: 'Namespace' object has no attribute 'tickers_file'`. `cmd_report`를 다루는 테스트가 없다(`tests/` grep 결과 0건).
```diff
--- a/src/opt_portfolio/factor/cli.py
+++ b/src/opt_portfolio/factor/cli.py
@@
     p = sub.add_parser("report", help="HTML 티어시트 생성")
     p.add_argument("--store", required=True)
     p.add_argument("--config", required=True)
+    p.add_argument("--tickers-file", default=None, help="후보 유니버스 — 패널 크기를 줄인다")
     p.add_argument("--start", default=None)
```
점검 장치: 모든 서브커맨드를 `main([...])`로 파싱만 해 보는 스모크 테스트를 추가한다.

### 1-6. [High] 탐색기가 모든 예외를 로그 없이 −inf로 삼킨다. 전부 실패해도 임의 파라미터로 OOS를 돈다
- `src/opt_portfolio/factor/optimize/search.py:149-154`, `walkforward.py:229-231, 302-305`
```text
    except Exception:
        return -np.inf
```
- `MemoryError`, `LinAlgError`, 엔진 버그, 데이터 KeyError까지 흔적 없이 "나쁜 시도"로 기록된다. 한 폴드에서 모든 시도가 실패하면 `best = max(trials)`는 첫 랜덤 시도가 되고, `top_k_params`는 `[result.best_params]`를 돌려준다. **그 임의 파라미터로 test 구간을 평가하고 성공 로그(:316)를 남긴다.** 실패한 시도도 `n_trials`에 들어가 DSR 시도 수에 반영된다.
- 실패 시나리오: 공분산 스킴(`hrp`/`mvo`)에서 무변동 종목 하나 때문에 `LinAlgError`(1-10 참조)가 나면 그 스킴 전체가 −inf로 도태된다. 탐색 공간이 조용히 줄어도 아무도 모른다.
```diff
--- a/src/opt_portfolio/factor/optimize/search.py
+++ b/src/opt_portfolio/factor/optimize/search.py
@@
 def _safe_eval(evaluate: Callable[[Params], float], params: Params) -> float:
     try:
         v = float(evaluate(params))
         return v if np.isfinite(v) else -np.inf
-    except Exception:
+    except MemoryError:
+        raise  # 메모리 부족은 '나쁜 파라미터'가 아니다
+    except Exception:
+        logger.warning("시도 실패 → -inf: %s", params, exc_info=True)
         return -np.inf
@@ def _evaluate_all / _bayesian 끝
+    if not _has_finite(trials):
+        raise RuntimeError(f"모든 시도({len(trials)})가 실패했습니다 — 임의 파라미터로 진행하지 않는다")
```
(search.py에는 `logger`가 없으므로 `logging.getLogger(__name__)`를 추가해야 한다. 관측 60일 미만일 때 `annualized_sharpe`가 정상적으로 내는 −inf와, 예외 때문에 생긴 −inf는 구분해서 센다.)

### 1-7. [Medium] `holdings`가 백테스트 엔진과 다른 규칙으로 종목·비중을 낸다
- `src/opt_portfolio/factor/holdings.py:57-69`, `src/opt_portfolio/factor/cli.py:405-415`
```text
returns = window.pct_change().dropna(how="all")              # holdings.py:58 — 기본 fill_method(pad)
if len(returns) < MIN_COV_OBS and weighting not in ("equal", "value"):   # :59
market_caps=mcap.iloc[-1] if mcap is not None else None       # cli.py:412 — as_of 무시
```
- 모듈 docstring(:5-7)은 "두 답이 다른 규칙에서 나오면 검증이 무의미"라고 한다. 실제 차이는 다음과 같다. (a) `hold_multiple` 밴드(`select_with_band`)를 적용하지 않는다. `strategy_band_*.json`의 실제 보유와 백테스트 보유가 달라진다. (b) `max_sector_weight`/`cap_sector_weights`를 적용하지 않는다. (c) `ir_scale`/`view_confidence`를 넘기지 않아 MVO/BL이 기본값으로 돈다. (d) 엔진은 `fill_method=None` 후 `dropna(how="any")`로 관측 수를 세는데(engine.py:282-288), holdings는 pad·`how="all"`을 쓴다. `value`도 엔진은 관측 부족 시 equal로 폴백하지만 holdings는 폴백하지 않는다. (e) BL 시총은 `--as-of`와 무관한 마지막 행이다. 과거 날짜로 재현하면 미래 시총을 쓰는 look-ahead다. (f) 타이밍 노출은 출력만 하고 `--out` CSV 비중에는 반영하지 않는다(노출 0이어도 합 1).
- E안(equal, 밴드·섹터 상한 없음)은 결과가 같지만, 다른 설정이나 운용 전환 시점에 틀린다.
```diff
--- a/src/opt_portfolio/factor/cli.py
+++ b/src/opt_portfolio/factor/cli.py
@@
-        market_caps=mcap.iloc[-1] if mcap is not None else None,
+        market_caps=(mcap.loc[: pd.Timestamp(args.as_of)].iloc[-1] if args.as_of else mcap.iloc[-1])
+        if mcap is not None else None,
--- a/src/opt_portfolio/factor/holdings.py
+++ b/src/opt_portfolio/factor/holdings.py
@@
-    returns = window.pct_change().dropna(how="all")
-    if len(returns) < MIN_COV_OBS and weighting not in ("equal", "value"):
+    returns = window.pct_change(fill_method=None).dropna(how="any")   # 엔진 _weights_for 와 동일
+    if len(returns) < MIN_COV_OBS and weighting != "equal":
```
근본 수정: 엔진의 `_weights_for` + `select_with_band`를 그대로 호출하고, 백테스트 마지막 리밸런싱의 `holdings` 행과 대조하는 테스트를 둔다.

### 1-8. [Medium] `holdings --as-of`가 데이터 시작일보다 이르면 조용히 마지막 날짜로 감긴다
- `src/opt_portfolio/factor/holdings.py:37, 41`
```text
trade_date = close.index[close.index.searchsorted(signal_date, side="right") - 1]
score_date = scores.index[scores.index.searchsorted(signal_date, side="right") - 1]
```
- `searchsorted(...)-1 == -1`이면 `index[-1]`, 곧 **최신 날짜**가 된다. `--as-of 1990-01-01`이 오늘의 보유목록을 오류 없이 출력한다.
```diff
-    trade_date = close.index[close.index.searchsorted(signal_date, side="right") - 1]
+    t_pos = close.index.searchsorted(signal_date, side="right") - 1
+    s_pos = scores.index.searchsorted(signal_date, side="right") - 1
+    if t_pos < 0 or s_pos < 0:
+        raise ValueError(f"as_of {signal_date.date()} 이 데이터 시작보다 이르다")
+    trade_date = close.index[t_pos]
```

### 1-9. [Medium] PO 가중치 파라미터 `w_<팩터>`는 오타를 막지 못하고, 부분 지정이면 나머지 팩터가 0이 된다
- `src/opt_portfolio/factor/pipeline.py:337-347`, `src/opt_portfolio/factor/portfolio/score.py:54-60`
```text
unknown = set(params) - _BT_KEYS - {f"w_{n}" for n in weight_overrides}   # w_* 는 항상 통과
weights = {**(base.factor_weights or {}), **weight_overrides}            # base None 이면 지정한 것만
z = rank_normalize(panel) * w.get(name, 0.0)                             # 빠진 팩터는 0
```
- docstring(:320)은 "나머지 키는 에러, 조용한 오타 무시는 PO를 무의미하게 만든다"고 하지만, `w_GP_AA` 같은 오타는 통과하고 효과도 없다. `factor_weights=None`인 설정에서 `w_GP_A`만 탐색하면 다른 4개 팩터의 가중치가 **0**이 된다. 균등 기준선이 사라진다. 오타 키는 `total_w`(score.py:55)에도 더해져 coverage 문턱이 틀어진다. `regime_conditional`·`select_top_k`에서는 `w_*`가 조용히 무시되고 시도 수만 늘린다. 현재 `configs/space*.json`은 `w_`를 쓰지 않으므로 잠복 결함이다.
```diff
             weight_overrides = {k[2:]: float(v) for k, v in params.items() if k.startswith("w_")}
-            unknown = set(params) - _BT_KEYS - {f"w_{n}" for n in weight_overrides}
+            known_factors = set(base.factors)
+            unknown = (set(params) - _BT_KEYS - {k for k in params if k.startswith("w_")}) | {
+                f"w_{n}" for n in weight_overrides if n not in known_factors
+            }
@@
-                {**(base.factor_weights or {}), **weight_overrides}
+                {**(base.factor_weights or dict.fromkeys(base.factors, 1.0)), **weight_overrides}
```

### 1-10. [Medium] 무변동 종목 하나가 공분산 추정 전체를 NaN으로 만든다 (hrp/risk_parity/mvo/BL)
- `src/opt_portfolio/factor/portfolio/covariance.py:39-45`
```text
sd = np.sqrt(var)
corr = sample / np.outer(sd, sd)        # var=0 → 0/0 = NaN → rbar·target·shrunk 전부 NaN
```
- 거래정지나 호가 정체로 창(252일) 내내 수익률이 0인 종목이 선정되면 `nearest_psd`의 `eigh`가 `LinAlgError`를 낸다. `backtest`/`holdings`는 크래시하고, walk-forward는 1-6 때문에 −inf로 조용히 도태된다. `hrp._cluster_var`(weights.py:167)도 `1/diag=inf`가 된다.
```diff
     var = np.diag(sample).copy()
+    if (var <= 0).any():
+        zero = list(clean.columns[var <= 0])
+        raise ValueError(f"무변동 자산 {zero} — 공분산 스킴에서 제외하거나 equal 로 폴백할 것")
     sd = np.sqrt(var)
```
(엔진 `_weights_for`에서 이 예외를 잡아 equal로 폴백하고 경고를 남기는 편이 운영상 낫다.)

### 1-11. [Medium] 최적화기 수렴 실패를 확인하지 않는다 (MVO/BL/risk parity)
- `src/opt_portfolio/factor/portfolio/weights.py:130-138, 277-287`
```text
res = sp_opt.minimize(..., method="SLSQP", ...)
w = pd.Series(np.clip(res.x, 0.0, None), index=names)     # res.success 무시
```
- SLSQP가 `Iteration limit`이나 `Positive directional derivative`로 끝나도 중간 해를 정규화해 그대로 쓴다. 조용한 실패다.
```diff
     )
+    if not res.success:
+        logger.warning("MVO 최적화 미수렴(%s) — 동일가중 폴백", res.message)
+        return pd.Series(1.0 / n, index=names)
     w = pd.Series(np.clip(res.x, 0.0, None), index=names)
```

### 1-12. [Medium] TAA 이평 오버레이도 현금 전환 비용을 면제한다
- `src/opt_portfolio/taa/backtest.py:186`
```text
returns = base.returns.where(aligned, 0.0)    # 현금 달은 0 — 그 달 회전비용도 함께 사라짐
```
- 1-2와 같은 낙관 편향이다. 현금 진입·복귀 달의 전량 매매 비용이 없고, base에서 이미 뺀 그 달 회전비용도 0으로 덮인다. TAA는 채택 0개라 영향이 작지만, `docs/taa/01-results.md`의 오버레이 수치는 비용 면제 상태로 잰 것이다.
```diff
-    returns = base.returns.where(aligned, 0.0)
+    returns = base.returns.where(aligned, 0.0)
+    switch = aligned.astype(int).diff().abs().fillna(0.0)  # 현금↔투자 전환 = 전량 회전
+    returns = returns - switch * cost_bps / 10_000.0        # cost_bps 를 인자로 받는다
```

### 1-13. [Medium] 가격 공백 다음 첫 수익률이 버려진다 (`fill_method=None` + `fillna(0)`)
- `src/opt_portfolio/factor/backtest/engine.py:137, 328`
```text
r = seg_rets[w0.index].fillna(0.0)
```
- `pct_change(fill_method=None)`는 NaN 하루 뒤의 수익률도 NaN(직전 값 없음)으로 만든다. 거래정지 후 재개한 종목의 공백 전후 가격 변화(예: −50% 갭)는 **영원히 기록되지 않는다.** 폐지 처리(이후 영구 NaN)와 일시 공백을 구분하지 않는 것이 원인이다. 방향은 종목마다 다르지만, 재개 갭은 악재가 많아 낙관 쪽으로 기울 가능성이 크다(신뢰도 중간: 실데이터 공백 빈도는 확인하지 않았다).
```diff
-    rets = close.pct_change(fill_method=None) if returns is None else returns
+    # 일시 공백은 마지막 관측가 대비로 잇고(재개 갭 반영), 폐지 후 NaN 은 유지한다
+    filled = close.ffill().where(close.bfill().notna())   # 마지막 관측 이후는 NaN 그대로
+    rets = filled.pct_change(fill_method=None) if returns is None else returns
```
(`pipeline.evaluator`가 넘기는 `daily_returns`(pipeline.py:328)도 같은 방식으로 만들어야 일관된다. 공백일 자체는 수익 0, 재개일에 누적 갭이 반영된다.)

### 1-14. [Medium] 후보가 빈 리밸런싱일은 보유 중인데도 수익 0으로 계산된다
- `src/opt_portfolio/factor/backtest/engine.py:168-173`
```text
pool = _select(scores, close, universe, signal_date, pool_size)
if pool.empty:
    continue
```
- 직전 세그먼트는 이번 체결일에서 끝났다(:186-187). `continue`하면 다음 리밸런싱까지 `port_ret`이 0이다. 그런데 `current_w`는 그대로라 다음 회전율은 "계속 보유한 것"으로 계산된다. 수익은 현금, 비용은 보유로 계산되어 서로 맞지 않는다. 데이터 공백(예: 스코어 결측 달)에서 나온다. 최소한 경고는 남겨야 한다(규칙 §1).
```diff
         pool = _select(scores, close, universe, signal_date, pool_size)
-        if pool.empty:
-            continue
-        selected = select_with_band(pool, held, config.n_stocks, config.hold_multiple)
-        if selected.empty:
-            continue
-        held = selected.index
-
-        new_w = _weights_for(selected, rets, market_caps, signal_date, config, sectors)
+        selected = (
+            select_with_band(pool, held, config.n_stocks, config.hold_multiple)
+            if not pool.empty
+            else pd.Series(dtype=float)
+        )
+        if selected.empty:
+            if current_w.empty:
+                continue
+            # 후보가 비면 직전 보유를 그대로 들고 간다 (회전 0) — 수익을 0 으로 지우지 않는다
+            logger.warning("%s: 후보 0 — 직전 보유 유지", signal_date.date())
+            new_w = current_w
+        else:
+            held = selected.index
+            new_w = _weights_for(selected, rets, market_caps, signal_date, config, sectors)
```
(engine.py에는 아직 `logger`가 없으므로 추가해야 한다.)

### 1-15. [Medium] 레거시 VAA 백테스트에서 건너뛴 달 때문에 수익률 날짜 라벨이 밀린다
- `src/opt_portfolio/analysis/backtest.py:208, 215-216, 271-274`
```text
dates_recorded.append(next_date)       # :208 — continue 전에 추가
if agg_mom_df.empty:
    continue                           # 수익률은 추가 안 됨
returns_series = pd.Series(monthly_returns, index=dates_recorded[: len(monthly_returns)])
```
- 한 달이라도 건너뛰면 이후 모든 수익률이 앞 달 라벨을 단다. `compare_with_benchmark`의 벤치마크 정렬과 MDD 날짜가 어긋난다. CAGR도 실제 구간이 아니라 요청한 `years`로 계산한다(:66).
```diff
-            dates_recorded.append(next_date)
             ...
             if agg_mom_df.empty:
                 continue
+            dates_recorded.append(next_date)
```

### 1-16. [Medium] 레거시 캐시의 `auto_adjust=True` 가격이 수집 시점별로 이어 붙는다
- `src/opt_portfolio/core/cache.py:271-284, 486-492, 211-215`
- `get_missing_date_ranges`는 양 끝만 본다. 첫 수집 [2020,2023] 뒤 두 번째 수집 [2022,2025]가 2022~를 새 조정 기준으로 `INSERT OR REPLACE`하면 2020~2021은 옛 배당조정 기준으로 남는다. [2020,2024]를 요청하면 "누락 없음"으로 판정해 두 기준이 섞인 시계열을 돌려준다. 경계에 가짜 수익률이 생긴다(팩터 스토어는 `detect_adjustment_factors`로 이 문제를 막지만 레거시 캐시는 막지 않는다).
```diff
-            self.conn.execute("""
-                INSERT OR REPLACE INTO price_data ...
+            # 수정주가는 수집 시점마다 기준이 바뀐다 — 티커 단위로 통째로 교체한다
+            self.conn.execute(
+                "DELETE FROM price_data WHERE ticker IN (SELECT DISTINCT ticker FROM df_long)"
+            )
+            self.conn.execute("""
+                INSERT INTO price_data ...
```

### 1-17. [Medium] 레거시 캐시가 저장 실패와 다운로드 실패를 삼키고 부분 데이터를 돌려준다
- `src/opt_portfolio/core/cache.py:238-239, 349-351, 146-148`
```text
        except Exception as e:
            logger.error("Error saving to cache: %s", e)      # 호출자는 성공으로 진행
...
            return cached_data if not cached_data.empty else pd.DataFrame()
```
- yfinance는 티커별 실패를 예외 없이 NaN 컬럼으로 준다. `save_data`가 NaN을 버리면(:205) 해당 티커 컬럼이 결과에서 빠진다. `DataFetcher.fetch_all_asset_data`(data_fetcher.py:66-69)는 `empty`만 검사하므로, 자산 일부가 빠진 패널로 VAA가 돈다. 규칙 §1의 조용한 절단이다.
```diff
@@ def get_incremental_data(...)
-            return self.get_data(tickers, start, end)
+            out = self.get_data(tickers, start, end)
+            missing = sorted(set(tickers) - set(out.columns))
+            if missing:
+                raise ValueError(f"요청 티커 중 데이터 없음: {missing}")
+            return out
```

### 1-18. [Low] `_csv_fundamentals`는 `dimension` 컬럼이 없으면 `KeyError: True`로 죽는다
- `src/opt_portfolio/factor/data/sharadar.py:519`
```text
frame = df[df.get("dimension", DEFAULT_DIMENSION) == DEFAULT_DIMENSION]   # 컬럼 없으면 df[True]
```
```diff
-    frame = df[df.get("dimension", DEFAULT_DIMENSION) == DEFAULT_DIMENSION]
+    if "dimension" in df.columns:
+        before = len(df)
+        frame = df[df["dimension"] == DEFAULT_DIMENSION]
+        logger.info("SF1 %s 필터: %d → %d행", DEFAULT_DIMENSION, before, len(frame))
+    else:
+        frame = df
```

### 1-19. [Low] 이벤트 업서트의 DELETE와 INSERT가 트랜잭션 밖에 있다. docstring과 반대로 마지막 값이 이긴다
- `src/opt_portfolio/factor/data/store.py:229-252`
- docstring은 "같은 키의 중복은 최초 1건만"이라고 하지만, 기존 행을 지우고 새 행을 넣으므로 **나중 값이 이긴다**. DELETE 뒤 INSERT가 실패하면(타입 캐스팅 등) 기존 actions 행이 사라진다(데이터 손실).
```diff
+        self.conn.execute("BEGIN")
         self.conn.execute(f"DELETE FROM {table} t USING _events s WHERE {joined}")
         self.conn.execute(f"INSERT INTO {table} (...) SELECT ... FROM _events")
+        self.conn.execute("COMMIT")
```
(실패 시 `ROLLBACK`. docstring은 "최신 우선"으로 고친다.)

### 1-20. [Low] `--min-train-years`/`--train-window`의 소수점이 조용히 잘린다
- `src/opt_portfolio/factor/optimize/walkforward.py:94, 105`
```text
first_test = start + pd.DateOffset(years=int(min_train_years))   # 5.5 → 5
```
- CLI는 `type=float`(cli.py:633, 637)인데 `int()`로 자른다. 2.5년을 요청하면 2년으로 돈다.
```diff
-    first_test = start + pd.DateOffset(years=int(min_train_years))
+    first_test = start + pd.DateOffset(months=round(min_train_years * 12))
```

### 1-21. [Low] 유니버스 최소주가 필터가 `closeunadj` 없으면 수정주가로 조용히 대체된다
- `src/opt_portfolio/factor/universe/filters.py:118`
```text
price = ctx.daily.get("closeunadj", close)
```
- 수정주가는 과거일수록 작으므로 $5 필터가 과거 대형주를 대량으로 떨어뜨린다. `_pipeline`이 `closeunadj`를 싣지만(cli.py:297), 다른 호출자가 빠뜨리면 아무 경고도 없다.
```diff
-        price = ctx.daily.get("closeunadj", close)
+        price = ctx.daily.get("closeunadj")
+        if price is None:
+            raise MissingDataError("min_price_usd 필터에는 closeunadj 가 필요하다 (수정주가 대체 금지)")
```

## 2. 성능 및 리소스 병목 (감사 B)

규모 가정(풀 히스토리 스토어):

| 기호 | 값 | 근거 |
|---|---|---|
| N | 20,931 종목 (`--tickers-file` 로 좁히면 약 6,900) | 과제 설명, store.py:442 주석 |
| D | 약 7,450 거래일 (1997–2026) | 29.6년 × 252 |
| D_sig | 약 357 (월말 신호일) | `signal_freq="ME"` |
| 일별 float64 패널 1개 | **D·N·8B ≈ 1.25 GB** (N=6,900이면 0.41 GB) | |
| 신호일 패널 1개 | D_sig·N·8B ≈ 60 MB | |
| 운용 실행 | `--method grid --trials 3`, `space_small.json`(n_stocks 3값), 폴드 약 20개 | scripts/run_backtests.sh:55-59 |

### B-1 [High] 승격 LRU가 일별 프레임 최대 4개(≈5 GB)를 walk-forward 끝까지 쥐고 있다
`src/opt_portfolio/factor/dsl/context.py:36`, `:148-150`

```text
PROMOTE_CACHE_SIZE = 4
...
        self._promote_cache[cache_key] = (quarterly, avail_frame, out)
        while len(self._promote_cache) > PROMOTE_CACHE_SIZE:
            self._promote_cache.popitem(last=False)
```

- `out` 하나가 D×N float64다. 풀 폭이면 1.25 GB, 4개면 **≈5 GB**(N=6,900이면 1.6 GB).
- 파이프라인은 승격 결과를 신호일 그리드로 줄인 뒤 다시 쓰지 않는다. 같은 파일 33-35행 주석이 직접 그렇게 말한다.
  그런데 캐시를 비우는 코드가 없다. `grep -rn _promote_cache` 결과는 context.py와 tests/factor/test_promote_cache.py뿐이다.
- 그 결과 `build_universe` 의 Altman Z 승격(filters.py:179)과 마지막 분기 팩터들의 승격 프레임이 폴드 루프 내내 살아 있다.
  walk-forward 전 구간의 RSS 바닥을 올리는 가장 큰 단일 항목으로 보인다(추정).
- 수치 영향: 없음. 캐시는 같은 객체 id일 때 결과를 재사용할 뿐이다.

```diff
--- a/src/opt_portfolio/factor/dsl/context.py
+++ b/src/opt_portfolio/factor/dsl/context.py
@@ def eval_daily(self, expr: object) -> pd.DataFrame:
         return self.to_daily(panel.data, panel.avail)

+    def clear_promote_cache(self) -> None:
+        """승격 LRU 를 비운다. 승격 결과를 신호일로 줄인 뒤 부른다 — 호출 사이 재사용은 없다(36행 주석)."""
+        self._promote_cache.clear()
+
--- a/src/opt_portfolio/factor/pipeline.py
+++ b/src/opt_portfolio/factor/pipeline.py
@@ def universe(self, config: UniverseConfig) -> pd.DataFrame:
         if config not in self._universe_cache:
             self._universe_cache[config] = build_universe(self.ctx, config)
+            self.ctx.clear_promote_cache()
         return self._universe_cache[config]
```

팩터 패널을 계산한 뒤 비우는 것은 B-8의 `_warm()` 에 함께 넣었다. 패널마다 비우면 `F.fcf` 같은 필드 리프의 승격을
팩터끼리 재사용하지 못하게 되므로, 전부 계산한 뒤 한 번 비운다.

---

### B-2 [High] 일별 그리드 중립화: 섹터 더미 10장을 D×N으로 타일링하고 날짜마다 Python으로 회귀한다
`src/opt_portfolio/factor/dsl/context.py:207-215`, `src/opt_portfolio/factor/dsl/expr.py:541-555`

```text
            for cat in categories:
                dummy = labels.eq(cat).astype(float).where(labels.notna())
                design[f"{key}={cat}"] = pd.DataFrame(
                    np.tile(dummy.to_numpy(dtype="float64"), (len(index), 1)),
```
```text
    for date in data.index:
        y = data.loc[date]
        cols = [c.loc[date] if date in c.index else pd.Series(np.nan, index=data.columns) for c in controls]
        frame = pd.concat([y.rename("__y__"), *[c.rename(f"x{i}") for i, c in enumerate(cols)]], axis=1).dropna()
        ...
        out.loc[date, frame.index] = y_vec - x @ beta
```

- 메모리: Sharadar 섹터 11개에서 더미 10장을 만든다. 일별 그리드면 장당 D×N float64라 **10 × 1.25 GB ≈ 12.5 GB**
  (N=6,900이면 ≈4 GB)가 한꺼번에 잡힌다. 피크 RSS 5–12 GB 범위와 자릿수가 맞는다.
- CPU: D≈7,450번 반복하고, 매번 N폭 시리즈 11개를 `concat` 하고 레이블로 setitem한다. O(D·K·N)의 Python 루프다.
- 해당 팩터: 일별 그리드인데 중립화하는 PRR(`value_price.py:88-97`), PITR(`:116-125`), EV_RD(`value_ev.py:42`) 등.
  E안 5팩터(GP_A, IT_TURNOVER, REVENUE_GROWTH_YOY, PFCR, SIZE)는 중립화를 분기 그리드(약 120행)에서 하므로 가볍다.
  SIZE와 PFCR은 일별 그리드 **윈저화**(`expr.py:509-511` `quantile(axis=1)` 두 번)를 D행 전체에 한다.
- 낭비의 원인: 파이프라인은 결과를 곧바로 신호일 그리드로 줄인다(`pipeline.py:130`). 그러니 일별 행의 95%(D/D_sig≈21배)는
  계산한 뒤 버려진다.

**수정(수치 동일):** `FactorSpec.scoring_expr()` 의 꼬리 연산(역수 → winsor → neutralize → 부호, registry.py:62-71)은
모두 **행(날짜) 단위**다. 그러니 기본 표현식이 일별 그리드일 때 신호일로 먼저 줄이고 꼬리를 적용해도 각 신호일 행의 값은
같다. 분기 그리드 팩터는 지금처럼 꼬리를 분기 그리드에서 적용한 뒤 승격해야 한다(순서를 바꾸면 윈저 횡단면이 달라진다).

```diff
--- a/src/opt_portfolio/factor/dsl/expr.py
+++ b/src/opt_portfolio/factor/dsl/expr.py
@@ class Const(Expr):
+@dataclass(frozen=True, eq=False)
+class Given(Expr):
+    """이미 평가된 Panel 을 리프로 쓴다 — 꼬리 연산만 다시 거는 용도."""
+
+    panel: Panel
+
+    def eval(self, ctx: PanelContext) -> Panel:
+        return self.panel
+
+    def describe(self) -> str:
+        return "<given>"
--- a/src/opt_portfolio/factor/pipeline.py
+++ b/src/opt_portfolio/factor/pipeline.py
@@ def factor_panel(self, spec: FactorSpec, signal_dates: pd.DatetimeIndex) -> pd.DataFrame:
         key = (spec.name, len(signal_dates), signal_dates[0], signal_dates[-1])
         if key not in self._panel_cache:
-            daily = self.ctx.eval_daily(spec.scoring_expr())
+            base = spec.expr.eval(self.ctx)
+            # 꼬리(역수·윈저·중립화·부호)는 전부 행 단위다. 일별 그리드이고 신호일이 전부 있으면
+            # 신호일로 먼저 줄여도 값이 같다 — 일별 D행 대신 D_sig행만 계산한다(≈21배).
+            if base.grid == "daily" and signal_dates.isin(base.data.index).all():
+                base = Panel(base.data.loc[signal_dates], "daily")
+            daily = self.ctx.eval_daily(replace(spec, expr=Given(base)).scoring_expr())
             self._panel_cache[key] = daily.reindex(signal_dates, method="ffill")
             del daily
         return self._panel_cache[key]
```

- `isin(...).all()` 가드가 필요한 이유: 지금 코드의 `reindex(method="ffill")` 는 신호일이 일별 인덱스에 없을 때 앞 행을
  끌어온다. `mcap` 피벗은 전부 NaN인 날짜 행을 버리므로(store.py:550) 인덱스가 close와 다를 수 있다. 그런 날짜에서
  `neutralize(("size",))` 는 설계행렬의 mcap을 다른 날짜에서 읽게 된다. 현재 라이브러리의 중립화 키는 전부 `("sector",)`
  (정적)라 영향이 없지만, 가드를 두면 어떤 키에서도 동일성이 보장된다.
- 꼭 회귀 테스트를 남긴다: 합성 컨텍스트에서 `old = ctx.eval_daily(spec.scoring_expr()).reindex(dates, method="ffill")` 와
  새 경로를 `pd.testing.assert_frame_equal(check_exact=True)` 로 비교하고, 일별·분기·중립화 팩터 각 1개를 넣는다.
- 남는 개선(Medium, **수치가 ulp 단위로 달라질 수 있음**): 섹터만 쓰는 OLS는 섹터 내 평균 제거와 수학적으로 같다.
  `data.sub(data.groupby(labels, axis=1).transform("mean"))` 로 바꾸면 루프가 없어지지만 부동소수점 결과는 비트 단위로
  같지 않다. 연구 수치가 움직이므로 성능 개선으로 분류하지 않고 따로 결정해야 한다.

---

### B-3 [High] 합성 스코어를 시도마다 처음부터 다시 만든다
`src/opt_portfolio/factor/pipeline.py:139-148`, `:356`, `:252` / `src/opt_portfolio/factor/portfolio/score.py:24-67`

```text
            else:
                scores = self.scores(base, factor_weights=weights)
```
```text
    for name, panel in panels.items():
        z = rank_normalize(panel) * w.get(name, 0.0)
        mask = panel.notna() * abs(w.get(name, 0.0))
        num = z.fillna(0.0) if num is None else num.add(z.fillna(0.0), fill_value=0.0)
```

- 패널은 캐시하지만(`_panel_cache`) **합성은 캐시하지 않는다.** 호출할 때마다 F개 팩터에 대해 `rank(axis=1)`,
  `stats.norm.ppf`, `where`, `fillna`, `add` 를 D_sig×N(≈7.5M셀)에서 돌린다. 팩터 1개에 60 MB짜리 임시 프레임이
  약 8–10개 생긴다.
- `configs/space*.json` 다섯 개 모두 `w_` 키가 없다(`grep -l '"w_' configs/*.json` 결과 없음). 그러니 **모든 시도의 스코어가
  같다.** grid 3시도 × 20폴드 + 검증 20회 ≈ 80회, bayesian 기본값(24시도)이면 ≈500회, 똑같은 계산을 반복한다.
- pipeline.py:325-327 주석이 이미 "큰 프레임을 백 번 할당하고 버리면 아레나가 OS로 돌아가지 않아 RSS가 계단식으로
  오른다"고 적어 두었다. 그 계단을 만드는 나머지 원인이 이 반복 할당이다(추정).
- 수치 영향: 없음. 같은 입력에서 같은 함수를 부르는 결과를 재사용할 뿐이다.

```diff
--- a/src/opt_portfolio/factor/pipeline.py
+++ b/src/opt_portfolio/factor/pipeline.py
@@ def __init__(self, ctx: PanelContext) -> None:
         self._selection_cache: dict[tuple, list[str]] = {}
+        #: 합성 스코어 — 가중치가 탐색 공간에 없으면 모든 시도가 같은 프레임을 쓴다.
+        #: w_ 연속 파라미터면 시도마다 키가 달라지므로 작은 LRU 로 묶는다.
+        self._score_cache: OrderedDict[tuple, pd.DataFrame] = OrderedDict()
@@ def scores(self, config, factor_weights=None) -> pd.DataFrame:
         dates = self.signal_dates(config.signal_freq)
         specs = config.resolved_factors()
-        panels = {s.name: self.factor_panel(s, dates) for s in specs}
         weights = factor_weights or config.factor_weights
-        return composite_score(panels, weights)
+        key = (
+            tuple(s.name for s in specs),
+            config.signal_freq,
+            None if weights is None else tuple(sorted(weights.items())),
+        )
+        if key in self._score_cache:
+            self._score_cache.move_to_end(key)
+            return self._score_cache[key]
+        panels = {s.name: self.factor_panel(s, dates) for s in specs}
+        out = self._score_cache[key] = composite_score(panels, weights)
+        while len(self._score_cache) > 4:
+            self._score_cache.popitem(last=False)
+        return out
```

`selected_scores()` 252행의 `composite_score(chosen, None)` 도 같은 방식으로 `(tuple(sorted(names)), freq)` 를 키로 캐시한다.
같은 폴드의 시도들이 같은 `names` 를 쓴다. `run_backtest` 는 `scores` 를 읽기만 하므로(engine.py:262) 공유해도 안전하다.

---

### B-4 [High] `select_top_k>0` 이면 폴드마다 D×N 순방향 수익률을 새로 만든다(≈3.7 GB 일시 피크)
`src/opt_portfolio/factor/pipeline.py:236`, `:187`; `src/opt_portfolio/factor/research/ic.py:33-35`

```text
            fwd = forward_returns(self.close, horizon=horizon).reindex(dates)
```
```text
    entry = close.shift(-1)
    exit_ = close.shift(-1 - horizon)
    return exit_ / entry - 1.0
```

- `selected_scores` 는 `train_end` 마다 캐시를 놓친다(폴드 수만큼). 그때마다 D×N 프레임 세 장(`entry`·`exit_`·결과,
  ≈3×1.25 GB)을 만들고 신호일 357행만 남긴다. `regime_scores`(1회), `cmd_validate`·`cmd_report`(cli.py:308, 355)도 같은
  패턴이다.
- 수치 영향: 없음. 아래 함수는 같은 위치의 같은 두 float를 같은 연산(`/`, `-1.0`)으로 계산한다.

```diff
--- a/src/opt_portfolio/factor/research/ic.py
+++ b/src/opt_portfolio/factor/research/ic.py
+def forward_returns_at(close: pd.DataFrame, dates: pd.DatetimeIndex, horizon: int) -> pd.DataFrame:
+    """`forward_returns(close, horizon).reindex(dates)` 와 같은 값 — D×N 일별 패널을 만들지 않는다."""
+    pos = close.index.get_indexer(dates)
+    if (pos < 0).any():  # 캘린더 밖 날짜 — 정의 그대로 계산한다
+        return forward_returns(close, horizon).reindex(dates)
+    vals = close.to_numpy(dtype="float64")
+    n = len(close.index)
+
+    def at(offset: int) -> np.ndarray:
+        idx = pos + offset
+        out = np.full((len(dates), vals.shape[1]), np.nan)
+        ok = idx < n
+        out[ok] = vals[idx[ok]]
+        return out
+
+    with np.errstate(divide="ignore", invalid="ignore"):
+        fwd = at(1 + horizon) / at(1) - 1.0
+    return pd.DataFrame(fwd, index=dates, columns=close.columns)
--- a/src/opt_portfolio/factor/pipeline.py
+++ b/src/opt_portfolio/factor/pipeline.py
-            fwd = forward_returns(self.close, horizon=horizon).reindex(dates)
+            fwd = self._fwd(config.signal_freq, horizon)   # (freq, horizon) 키로 캐시된 forward_returns_at
```

`forward_returns_at` 와 `forward_returns(...).reindex(dates)` 를 NaN·0 가격·상장폐지 케이스까지 넣어
`assert_frame_equal(check_exact=True)` 로 비교하는 테스트를 같이 추가한다.

---

### B-5 [Medium-High] 가격 적재: 4,570만 행의 object 티커 열과 `pivot_table` 4회
`src/opt_portfolio/factor/data/store.py:542-553`

```text
        raw = self.conn.execute(
            f"SELECT {cols} FROM prices {where} ORDER BY date",
            params,
        ).df()
        ...
        return {
            f: raw.pivot_table(index="date", columns="ticker", values=f, aggfunc="first")
            for f in wanted
```

- 롱 프레임: `ticker`(object, 행마다 파이썬 str ≈ 50–60 B) ≈ 2.5–2.7 GB, `date` 0.37 GB, float 4열 1.46 GB.
  합쳐 **≈4.5 GB**다. 여기에 `pivot_table` 이 필드마다 4,570만 개의 문자열 키를 groupby 해시하고 unstack 임시본을 만든다.
  적재 피크가 6–8 GB로 추정된다.
- `ORDER BY date` 는 피벗 결과를 바꾸지 않는다(pivot이 인덱스를 정렬한다). 그런데도 DuckDB가 4,570만 행을 정렬한다.
- 개선: 티커와 날짜를 정수 코드로 받아 numpy로 산포한다. object 열이 없어지고, 피크는 출력 패널과 int32 코드 2열,
  float 4열 정도로 줄어든다.

```diff
-        raw = self.conn.execute(
-            f"SELECT {cols} FROM prices {where} ORDER BY date",  # noqa: S608
-            params,
-        ).df()
+        sel = f"SELECT * FROM prices {where}"  # noqa: S608 (화이트리스트 컬럼·플레이스홀더만)
+        tickers_ix = self.conn.execute(
+            f"SELECT DISTINCT ticker FROM ({sel}) ORDER BY ticker", params).fetchnumpy()["ticker"]
+        dates_ix = self.conn.execute(
+            f"SELECT DISTINCT date FROM ({sel}) ORDER BY date", params).fetchnumpy()["date"]
+        q = self.conn.execute(
+            f"""WITH s AS ({sel}),
+                 t AS (SELECT ticker, (row_number() OVER (ORDER BY ticker) - 1)::INT AS ti
+                       FROM (SELECT DISTINCT ticker FROM s)),
+                 d AS (SELECT date, (row_number() OVER (ORDER BY date) - 1)::INT AS di
+                       FROM (SELECT DISTINCT date FROM s))
+                SELECT d.di, t.ti, {", ".join(f's."{c}"' for c in wanted)}
+                FROM s JOIN t USING (ticker) JOIN d USING (date)""", params).fetchnumpy()
+        di, ti = q["di"], q["ti"]
+        if len(np.unique(di.astype(np.int64) * len(tickers_ix) + ti)) != len(di):
+            raise ValueError("prices 에 (ticker, date) 중복 — aggfunc='first' 의존 금지 (CLAUDE.md §1)")
+        out = {}
+        for f in wanted:
+            arr = np.full((len(dates_ix), len(tickers_ix)), np.nan)
+            arr[di, ti] = np.asarray(q[f], dtype="float64")   # NULL → masked → nan 처리 필요
+            frame = pd.DataFrame(arr, index=pd.DatetimeIndex(dates_ix), columns=tickers_ix)
+            # pivot_table(dropna=True) 와 같은 모양: 전부 NaN 인 행·열 제거
+            out[f] = frame.dropna(how="all").dropna(how="all", axis=1)
```

**동일성 주의:** 지금의 `pivot_table(aggfunc="first", dropna=True)` 은 (1) 필드별로 전부 NaN인 행과 열을 버리고
(2) 중복 키가 있으면 행 순서상 첫 값을 고른다. 위 스케치는 (1)을 `dropna` 로 재현한다. (2)는 조용히 고르는 대신 예외를
던진다. 업서트가 키 중복을 막으므로(store.py:398-402) 정상 스토어에서는 결과가 같다. `fetchnumpy` 는 NULL을 masked
array로 돌려준다. `np.ma.filled(q[f], np.nan)` 로 바꾸는 처리가 필요하다. 머지 전에는 실스토어 복사본에서 기존 경로와
`assert_frame_equal` 로 비교해야 한다.

---

### B-6 [Medium] 백테스트 세그먼트마다 전 종목 수익률 행을 복사한다
`src/opt_portfolio/factor/backtest/engine.py:187`, `:201`, `:328`

```text
        seg = calendar[(calendar > exec_date) & (calendar <= calendar[next_pos])]
...
        seg_ret, current_w = _drift_segment(new_w, rets.loc[seg])
...
    r = seg_rets[w0.index].fillna(0.0)
```

- `rets.loc[seg]` 는 세그먼트 행(월간 ≈21, 분기 ≈63)×**N열 전체**를 복사한 다음 보유 30열만 쓴다. 세그먼트들이 구간을 빈틈없이
  덮으므로 백테스트 1회마다 ≈D×N×8B(풀 폭 1.25 GB)를 복사한다. walk-forward는 이걸 수백 번(grid 80회, bayesian ≈500회)
  반복한다.
- 불리언 마스크는 리밸런싱마다 O(D) 비교를 한다. 캘린더가 정렬된 유일 값이라 위치 슬라이스와 같다.
- 수치 영향: 없음. 같은 행·같은 열을 고른다.

```diff
-        seg = calendar[(calendar > exec_date) & (calendar <= calendar[next_pos])]
+        # calendar 는 정렬·유일 → (exec_date, calendar[next_pos]] 는 위치 [pos+1, next_pos] 와 같다
+        seg = calendar[pos + 1 : next_pos + 1]
@@
-        seg_ret, current_w = _drift_segment(new_w, rets.loc[seg])
+        # 보유 종목 열만 잘라 넘긴다 — rets.loc[seg] 는 전 종목(~2만 열)을 복사한다
+        seg_ret, current_w = _drift_segment(new_w, rets.iloc[pos + 1 : next_pos + 1][new_w.index])
```

(`rets` 는 `close.pct_change()` 라 인덱스가 `calendar` 와 같다. 136-137행.) 같은 이유로 `_weights_for` 282행의
`rets.loc[:date, names].tail(cov_window)` 도 `rets.iloc[max(0, p - cov_window + 1) : p + 1][names]` 로 바꿀 수 있다(Low).

---

### B-7 [Medium] `to_daily`: 종목별 setitem이 프레임을 블록 수만 개로 쪼갠다
`src/opt_portfolio/factor/dsl/context.py:128-146`

```text
        out = pd.DataFrame(np.nan, index=cal, columns=quarterly.columns, dtype="float64")
        ...
        for ticker in quarterly.columns:
            values = quarterly[ticker].to_numpy(dtype="float64")
            keys = pd.to_datetime(avail_aligned[ticker]).to_numpy(dtype="datetime64[ns]")
            ...
            out[ticker] = picked
```

- 종목 ≈16k개에 대해 루프를 돈다. 반복마다 `pd.to_datetime` 으로 Series를 만들고 `out[ticker] =` 로 기존 열을 교체한다.
  pandas 2.x에서 기존 열을 교체하면 2D 블록이 분할된다. 그래서 결과 프레임은 블록이 매우 많아지고, 다음 연산(`align`,
  `reindex`)에서 통합 복사가 일어나 일시적으로 2배를 쓴다(추정. 확인은 `out._mgr.nblocks`).
- 수치 영향: 없음.

```diff
-        out = pd.DataFrame(np.nan, index=cal, columns=quarterly.columns, dtype="float64")
-        cal_values = cal.to_numpy(dtype="datetime64[ns]")
-
-        for ticker in quarterly.columns:
-            values = quarterly[ticker].to_numpy(dtype="float64")
-            keys = pd.to_datetime(avail_aligned[ticker]).to_numpy(dtype="datetime64[ns]")
+        buf = np.full((len(cal), len(quarterly.columns)), np.nan)
+        cal_values = cal.to_numpy(dtype="datetime64[ns]")
+        q_all = quarterly.to_numpy(dtype="float64")
+        k_all = avail_aligned.apply(pd.to_datetime).to_numpy(dtype="datetime64[ns]")
+
+        for j in range(q_all.shape[1]):
+            values, keys = q_all[:, j], k_all[:, j]
             ...
-            out[ticker] = picked
+            buf[:, j] = picked
+        out = pd.DataFrame(buf, index=cal, columns=quarterly.columns)
```

---

### B-8 [Medium] 유니버스와 팩터를 다 만든 뒤에도 `closeunadj`·`volume` 일별 패널을 끝까지 들고 간다
`src/opt_portfolio/factor/cli.py:297`, `src/opt_portfolio/factor/pipeline.py:322-328`

```text
            price_fields=("close", "closeunadj", "volume", "mcap"),
```
```text
        universe_mask = self.universe(base.universe)
        exposure = self.exposure(base)
        mcap = self.ctx.daily.get("mcap")
        daily_returns = self.close.pct_change(fill_method=None)
```

- 탐색 루프 안에서 엔진이 쓰는 일별 패널은 `close`·`mcap`(가치가중일 때)·`daily_returns` 뿐이다. `closeunadj`·`volume` 은
  유니버스 필터(filters.py:118-123)와 일부 팩터(price.py:54, 225)만 쓴다. 팩터 패널은 첫 evaluate 호출 때 지연 계산된다.
  그래서 지금은 놓을 수 있는 시점이 없다.
- 해법: evaluator를 만들 때 필요한 팩터 패널을 모두 미리 계산하고, 승격 캐시를 비우고, 더는 안 쓰는 일별 필드를 놓는다.
  풀 폭 기준 ≈2.5 GB에 B-1의 최대 5 GB가 더해진다.
- 수치 영향: 없음(같은 패널을 먼저 계산할 뿐이다). `select_top_k`·`regime_conditional` 경로는 `resolved_factors()` 전체
  패널을 쓰므로 미리 계산하는 대상이 같다.

```diff
@@ def evaluator(self, base: StrategyConfig) -> Evaluator:
         universe_mask = self.universe(base.universe)
         exposure = self.exposure(base)
         mcap = self.ctx.daily.get("mcap")
         daily_returns = self.close.pct_change(fill_method=None)
+        # 탐색 전에 팩터 패널을 전부 만들고, 그 뒤로 안 쓰는 큰 프레임을 놓는다 — 폴드 루프의
+        # RSS 바닥을 낮춘다. 놓은 필드를 다시 요구하는 팩터가 생기면 MissingDataError 로 즉시 죽는다.
+        dates = self.signal_dates(base.signal_freq)
+        for spec in base.resolved_factors():
+            self.factor_panel(spec, dates)
+        self.ctx.clear_promote_cache()
+        for name in ("closeunadj", "volume"):
+            self.ctx.daily.pop(name, None)
```

`cmd_holdings`(cli.py:404)는 `mcap` 을 쓰고 evaluator를 거치지 않으므로 영향이 없다. `ctx` 를 바꾸는 부작용이 있으니
메서드 독스트링에 적는다.

---

### B-9 [Medium] 분기 재무를 `SELECT *` 로 다 읽고 필드마다 `pivot_table` 을 한다
`src/opt_portfolio/factor/data/store.py:498-516`, `:448-468`

```text
        raw = self.conn.execute(
            f"SELECT * FROM {table} {where} ORDER BY ticker, calendardate", params
        ).df()
        ...
        for f in fields:
            if f in raw.columns and raw[f].notna().any():
                frames[f] = raw.pivot_table(
                    index="calendardate", columns="ticker", values=f, aggfunc="first"
```

- SF1 필드 ≈45개(schema.py에서 `"SF1"` 45회)를 전부 피벗해 컨텍스트에 둔다(≈118분기×16k×8B ≈15 MB씩, 합 ≈0.7 GB).
  `groupby` 도 45번 돈다. E안과 유니버스(Altman Z)가 실제로 쓰는 필드는 십여 개다.
- 개선: 표현식 트리에서 `Field` 이름을 모아(`dataclasses.fields` 재귀) `build_context(fields=...)` 로 SQL 컬럼을 줄인다.
  테이블 4개(fundamentals·institutions·insiders·estimates)도 `config.subscribed` 로 거른다. 지금 `estimates` 는 항상 비어 있다
  (§3 D-1 참조).
- 수치 영향: 없음. 안 쓰는 열을 읽지 않을 뿐이다. 다만 필요한 필드를 빠뜨리면 `MissingDataError` 가 난다. 조용한 NaN이
  아니라 즉시 실패하므로 §1과 맞는다.

```diff
-    def build_context(self, start=None, end=None, tickers=None, benchmark=None, price_fields=None):
+    def build_context(self, start=None, end=None, tickers=None, benchmark=None, price_fields=None,
+                      quarterly_fields: frozenset[str] | None = None):
@@
-        fund, fund_avail = self._load_quarterly("fundamentals", FUND_FIELDS, tickers, extra="dimension = 'ARQ'")
+        want = lambda fs: fs if quarterly_fields is None else [f for f in fs if f in quarterly_fields]
+        fund, fund_avail = self._load_quarterly("fundamentals", want(FUND_FIELDS), tickers, extra="dimension = 'ARQ'")
@@ def _load_quarterly(...):
+        col_sql = ", ".join(f'"{f}"' for f in ["ticker", "calendardate", "datekey", *fields])
-            f"SELECT * FROM {table} {where} ORDER BY ticker, calendardate", params
+            f"SELECT {col_sql} FROM {table} {where}", params  # noqa: S608 (스키마 화이트리스트)
```

---

### B-10 [Medium] 패키지 루트가 레거시 VAA 전체를 즉시 import한다(yfinance·matplotlib.pyplot)
`src/opt_portfolio/__init__.py:20-25`

```text
from .analysis.backtest import BacktestEngine
from .analysis.risk import RiskAnalyzer
from .core.cache import DataCache, get_cache
from .core.portfolio import Portfolio
from .strategies.momentum import MomentumAnalyzer
from .strategies.vaa import VAAStrategy
```

- `opt-factor`·`opt-factor-tui`·`scripts/run_taa.py`·pytest 모두 `opt_portfolio.factor...` 를 import하는 순간 이 파일을 먼저
  실행한다. 그래서 매 프로세스가 `yfinance`(+ 그 의존성), `matplotlib.pyplot`(analysis/backtest.py:17), `duckdb`,
  `analysis/__init__` 의 6개 모듈을 싣는다. 시작 시간이 1초 안팎, RSS가 수십 MB 늘어나는 것으로 추정한다.
  확인: `python -X importtime -c "import opt_portfolio.factor.cli"`.
- CLAUDE.md의 "서브시스템 격리" 취지와도 어긋난다. 팩터 엔진이 레거시 VAA 모듈이 import될 수 있는지에 실행 시점에 묶인다.
- 수치 영향: 없음. PEP 562 지연 import로 공개 API(`from opt_portfolio import DataCache`)를 그대로 유지한다.

```diff
-from .analysis.backtest import BacktestEngine
-from .analysis.risk import RiskAnalyzer
-from .core.cache import DataCache, get_cache
-from .core.portfolio import Portfolio
-from .strategies.momentum import MomentumAnalyzer
-from .strategies.vaa import VAAStrategy
+_LAZY = {
+    "BacktestEngine": ".analysis.backtest", "RiskAnalyzer": ".analysis.risk",
+    "DataCache": ".core.cache", "get_cache": ".core.cache", "Portfolio": ".core.portfolio",
+    "MomentumAnalyzer": ".strategies.momentum", "VAAStrategy": ".strategies.vaa",
+}
+
+
+def __getattr__(name: str) -> object:  # PEP 562 — 팩터 엔진이 레거시 VAA 를 싣지 않게
+    if name in _LAZY:
+        import importlib
+        return getattr(importlib.import_module(_LAZY[name], __name__), name)
+    raise AttributeError(name)
```

(이 레거시 서브시스템은 보존 대상이다. 바뀌는 것은 import 시점뿐이고 동작은 같다.)

---

### B-11 [Medium] bayesian 탐색이 같은 파라미터를 같은 구간에서 다시 평가한다
`src/opt_portfolio/factor/optimize/walkforward.py:273-300`, `src/opt_portfolio/factor/optimize/search.py:174-179`

- `space_lean.json`(`n_stocks` 3값)과 `space_small.json`(3값)은 범주형뿐이다. CLI 기본값 `--method bayesian --trials 24`
  (cli.py:631-632)로 돌리면 폴드마다 서로 다른 조합은 3개인데 백테스트는 24번 돈다(8배 중복). 운용 스크립트는 grid 3을
  써서 피하지만, 기본값으로 돌린 실험은 그대로 비용을 낸다.
- 수치 영향: 없음. **시도 기록(`trials`)과 `n_trials` 는 그대로 쌓는다.** DSR의 시도 횟수 정산이 바뀌지 않고, 같은 입력의
  결정적 백테스트 결과만 재사용한다.

```diff
@@ def run_walk_forward(...):
     wants_fold = "train_end" in inspect.signature(evaluate).parameters
+    memo: dict[tuple, pd.Series] = {}

     def call(params, start, stop, train_end) -> pd.Series:
-        return (evaluate(params, start, stop, train_end=train_end) if wants_fold
-                else evaluate(params, start, stop))
+        key = (tuple(sorted(params.items())), start, stop, train_end)
+        if key not in memo:  # 결정적 평가기 전제 — 시도 수(n_trials)는 search() 가 따로 센다
+            memo[key] = (evaluate(params, start, stop, train_end=train_end) if wants_fold
+                         else evaluate(params, start, stop))
+        return memo[key]
```

---

### B-12 [Low] 기타 Python 루프(작은 차원이라 우선순위 낮음)

| 위치 | 내용 | 복잡도 | 제안(수치 동일) |
|---|---|---|---|
| `factor/pipeline.py:194-208` | `regime_scores` 신호일마다 `out.loc[date] = row` | O(D_sig·F·N), 1회(캐시됨) | numpy 버퍼에 쓰고 한 번에 감싼다 |
| `factor/research/selection.py:155-162` | 잔차 선택: 신호일마다 `pd.concat`, 후보마다 `lstsq`, `out.loc[...] =` | O(폴드·k·D_sig·F·N) Python | 날짜 루프는 두되 numpy 배열로 바꾸고 `concat`/레이블 setitem을 없앤다 |
| `factor/backtest/timing.py:44-56` | 히스테리시스 타이밍이 날짜마다 `.loc` 읽기·쓰기 | O(D), D≈7,450 | `ma.to_numpy()`·`above.to_numpy()` 로 루프를 돌고 마지막에 Series로 감싼다 |
| `factor/universe/filters.py:164-166` | `pd.DataFrame([static.to_numpy()] * len(mask.index), ...)` 로 D개짜리 리스트를 만든 뒤 2D화 | O(D·N) 할당 + 리스트 | `mask &= static.to_numpy()[None, :]` 브로드캐스트(같은 bool) |
| `factor/dsl/expr.py:498-502`, `context.py:174-183` | 그룹별 횡단면(`zscore(by=...)`)이 object 라벨을 D×N으로 타일링하고 라벨마다 `combine_first` | O(G·D·N) | 지금 라이브러리에 사용처가 없다(`grep "zscore(by\|rank(by"` 결과 없음). 쓰게 되면 `groupby(axis=1)` 로 바꾼다 |
| `factor/research/quantiles.py:235` | `iterrows` | D_sig≈357 | 영향 미미 |
| `factor/optimize/walkforward.py:54` | `pages * 4096` 로 페이지 크기를 하드코딩. ARM 16K/64K 페이지에서 RSS 로그가 틀린다 | — | `os.sysconf("SC_PAGE_SIZE")` |


### 블로킹 I/O, 벡터화·동시성 여지

#### IO-1 [Medium] TAA 펀드 벌크(303 MB zip)를 `csv.DictReader` 로 한 줄씩 스캔한다
`src/opt_portfolio/taa/data.py:56-64`

```text
            reader = csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8"))
            for row in reader:
                t = row["ticker"]
                if t not in wanted:
                    continue
                raw = row[PRICE_COLUMN]
```

- `~/data/sharadar/raw/funds.csv.zip` 은 303 MB(압축)다. 행 수천만 개를 행마다 dict로 만들고 Python에서 비교한다.
  분 단위로 추정된다. 주석(52-55행)도 큰 벌크에서는 느리다고 인정하는데, 실제로 이 파일이 이미 그 규모다.
- 개선: `pd.read_csv(fh, usecols=["ticker", "date", PRICE_COLUMN], chunksize=1_000_000, dtype={"ticker": str},
  float_precision="round_trip")` 로 읽고 청크마다 `isin(wanted)` 으로 거른다.
- **동일성 주의:** pandas의 기본 float 파서는 `float(raw)` 와 1 ulp 다를 수 있다. 그래서 `float_precision="round_trip"`
  이 꼭 필요하다. 빈 문자열은 NaN이 되므로 `dropna(subset=[PRICE_COLUMN])` 로 지금의 `continue` 를 재현한다.

```diff
-            reader = csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8"))
-            for row in reader:
-                ...
-                rows.append((t, row["date"], float(raw)))
+            parts = []
+            for chunk in pd.read_csv(fh, usecols=["ticker", "date", PRICE_COLUMN],
+                                     dtype={"ticker": str, "date": str},
+                                     float_precision="round_trip", chunksize=1_000_000):
+                hit = chunk[chunk["ticker"].isin(wanted)].dropna(subset=[PRICE_COLUMN])
+                if not hit.empty:
+                    parts.append(hit)
+    frame = pd.concat(parts).rename(columns={PRICE_COLUMN: "px"}) if parts else pd.DataFrame()
```

#### IO-2 [Low] Sharadar 수집: 세션 없이 매번 `requests.get` 을 부르고, 티커 청크를 순차로 받는다
`src/opt_portfolio/factor/data/sharadar.py:485-493`, `:372-377`

```text
def _default_get_json(url: str, params: dict) -> dict | list:
    import requests

    resp = requests.get(url, params=params, timeout=60)
```

- 요청마다 TCP·TLS를 새로 연다. 모듈 수준 `requests.Session()` 하나를 쓰면 연결을 재사용한다(수치 영향 없음).
- 청크 병렬화(`ThreadPoolExecutor`)는 429 백오프(tenacity)와 벤더 레이트 리밋 때문에 이득이 불확실하다.
  **구독을 해지(2026-09-14)해서 이 경로는 지금 휴면 상태다.** 우선순위가 가장 낮다.

#### IO-3 [Low] DuckDB 리소스 한도를 정하지 않았다
`src/opt_portfolio/factor/data/store.py:62`

- `duckdb.connect(self.path)` 만 하고 `memory_limit`·`threads` 를 정하지 않는다. DuckDB 기본값은 물리 RAM의 80%다.
  CLAUDE.md §6의 `systemd-run -p MemoryMax=24G` 스코프 안에서 DuckDB가 cgroup 한도를 인식하는지는 버전에 따라 다르다
  (확인 필요). `ORDER BY date`(B-5)로 4,570만 행을 정렬하는 것이 가장 큰 DuckDB 쪽 메모리 사용이다.
- 제안: `PITStore(path, memory_limit="4GB")` 옵션을 두고 연결 직후 `SET memory_limit=...`. 수치 영향은 없다.

#### IO-4 [Low, 보존 대상 — 삭제 전 확인] 레거시 캐시의 N+1 쿼리와 예외 삼키기
`src/opt_portfolio/core/cache.py:218-233`, `:319-322`, `:238-239`

- 티커마다 메타 `INSERT OR REPLACE ... SELECT MIN/MAX/COUNT` 를 날리고(218-233), 티커마다 `get_missing_date_ranges` 쿼리를
  날린다(319-322). VAA 티커가 10여 개라 비용은 작다. `GROUP BY ticker` 쿼리 하나로 합칠 수 있다.
- 성능과는 별개로, `save_data` 는 `except Exception as e: logger.error(...)` 로 저장 실패를 삼킨다(238-239). CLAUDE.md §1
  (조용한 실패) 관점의 리스크라 감사 A/C 쪽으로 넘긴다.

#### 동시성 메모
- 폴드는 서로 독립이라 프로세스 병렬화가 가능하다. 그러나 **CLAUDE.md §6이 walk-forward 병렬 실행을 금지한다**(메모리).
  B-1·B-2·B-5·B-8로 단일 프로세스의 바닥 RSS를 먼저 낮춰야 논의할 수 있다. 그 뒤에도 fork + copy-on-write로 패널을
  공유하는 방식만 의미가 있다(numpy 버퍼는 refcount가 건드리지 않는다).
- 확장 윈도 train 백테스트는 폴드마다 시작 구간을 다시 계산한다(구조적으로 O(폴드²)). 같은 파라미터의 접두 구간을
  재사용하는 방법은 밴드 보유 상태(`held`)와 마지막 세그먼트 경계 때문에 복잡하다. 권하지 않는다.

## 3. 운영 안정성 및 보안 (감사 A·C)

### 3-1. [Critical] HTTP 오류·연결 오류 메시지에 API 키가 그대로 남는다 (Sharadar·FMP)
- `src/opt_portfolio/factor/data/sharadar.py:394-397, 485-493`, `src/opt_portfolio/factor/data/fmp.py:61, 89, 121-129`
```text
resp = requests.get(url, params=params, timeout=60)   # params 에 api_key / apikey
resp.raise_for_status()                               # HTTPError: "... for url: https://...?api_key=XXXX&..."
```
- `requests.HTTPError` 메시지는 `self.url`, 곧 쿼리스트링 전체를 담는다. `ConnectionError`/`ReadTimeout`(urllib3 `MaxRetryError: ... with url: /v1.0/data/sep?api_key=...`)도 마찬가지다. CLI는 예외를 잡지 않으므로 트레이스백이 그대로 출력된다. 401/403(구독 해지 후 재실행, 2026-09-14 해지됨), 404, 네트워크 장애 같은 흔한 실패에서 키가 터미널, quant-airflow 태스크 로그, CI 로그에 남는다.
```diff
--- a/src/opt_portfolio/factor/data/sharadar.py
+++ b/src/opt_portfolio/factor/data/sharadar.py
 def _default_get_json(url: str, params: dict) -> dict | list:
     import requests

-    resp = requests.get(url, params=params, timeout=60)
+    try:
+        resp = requests.get(url, params=params, timeout=(10, 60))
+    except requests.RequestException as exc:
+        # 예외 문자열에 쿼리스트링(api_key)이 들어 있다 — 원인 체인을 끊고 이름만 남긴다
+        raise TransientAPIError(f"{type(exc).__name__}: {url}") from None
     if resp.status_code == 429 or resp.status_code >= 500:
         raise TransientAPIError(f"HTTP {resp.status_code}: {url}")
-    resp.raise_for_status()
+    if resp.status_code >= 400:
+        raise RuntimeError(f"HTTP {resp.status_code}: {url} — {resp.text[:200]}")
```
(FMP `_default_get_json`도 같은 방식으로 고친다. 가능하면 키를 헤더로 보낸다. 점검 장치로, 가짜 키로 404를 받는 테스트에서 예외 문자열에 키가 없는지 단언한다.)

### 3-2. [Medium] 일시적 네트워크 오류는 재시도하지 않는다
- `src/opt_portfolio/factor/data/sharadar.py:458-466, 488-491`, `fmp.py:110-118`
- `@retry(retry_if_exception_type(TransientAPIError))`는 429/5xx만 잡는다. `requests.ConnectionError`/`Timeout`/`ChunkedEncodingError`, 그리고 `resp.json()`의 `JSONDecodeError`(잘린 본문)는 재시도 없이 수 시간짜리 풀 히스토리 적재를 중단시킨다. 2-1의 diff(→`TransientAPIError` 변환)가 이 문제도 함께 고친다. `resp.json()`도 감싸야 한다.

### 3-3. [Low] NDL 커서 페이지네이션에 상한이 없다
- `src/opt_portfolio/factor/data/sharadar.py:438` `while True:`. 직판 경로(:392 `range(500)` + `TruncatedDataError`)와 달리 벤더가 같은 커서를 반복해 돌려주면 무한루프에 빠진다.
```diff
-        while True:
+        seen: set[str] = set()
+        for _ in range(100_000):
 ...
             cursor = payload.get("meta", {}).get("next_cursor_id")
             if not cursor:
                 return
+            if cursor in seen:
+                raise TruncatedDataError(f"NDL 커서 반복: {cursor}")
+            seen.add(cursor)
+        raise TruncatedDataError("NDL 페이지 상한 도달")
```

### 3-4. [Low] 레거시 yfinance 호출에 타임아웃이 없다
- `src/opt_portfolio/core/portfolio.py:137-146` (`yf.Ticker(t).info`, `history(period="1d")`), `src/opt_portfolio/core/cache.py:486`. 실패하면 경고만 남기고 해당 티커 가격이 빠진 dict를 돌려준다(포트폴리오 가치가 과소 계산된다). `yf.download(..., timeout=30)`을 명시하고, 빠진 티커가 있으면 예외를 던지도록 바꾼다.

### 3-5. [Medium] GitHub Actions 공급망·권한
- `.github/workflows/ci.yml`: 최상위 `permissions:`가 없어 저장소 기본 토큰 권한을 상속한다(기본이 write면 모든 PR 잡이 write 토큰으로 돈다). `permissions: { contents: read }`를 추가한다.
- 모든 액션이 메이저 태그를 쓴다(`actions/checkout@v7`, `astral-sh/setup-uv@v7`, `softprops/action-gh-release@v3`, `dependabot/fetch-metadata@v3`, `github/codeql-action/*@v4`). 특히 `release.yml`(`contents: write`)의 서드파티 `softprops/action-gh-release@v3`와 `dependabot-auto-merge.yml`(`contents: write`, `pull-requests: write`)의 `dependabot/fetch-metadata@v3`는 태그가 이동하면 쓰기 토큰이 노출된다. 커밋 SHA로 고정한다(dependabot `github-actions` 생태계로 갱신).
- `dependabot-auto-merge.yml:11` `if: github.actor == 'dependabot[bot]'`. GitHub 권고는 `github.event.pull_request.user.login == 'dependabot[bot]'`다(actor는 재실행이나 다른 이벤트 경로에서 달라질 수 있다).
```diff
-    if: github.actor == 'dependabot[bot]'
+    if: github.event.pull_request.user.login == 'dependabot[bot]'
```
- `pull_request_target`는 쓰지 않는다(양호). `commit-identity.yml`의 `${{ }}` 보간은 SHA·ref_type뿐이라 스크립트 주입 위험은 없다.

### 3-6. [Low] `.gitignore` 빈틈
- `*.duckdb`/`*.db`만 막는다. DuckDB WAL(`*.duckdb.wal`, `*.db.wal`)은 별도 파일이고 커밋 전 데이터를 담는다. `*.parquet`, `*.pem`, `credentials*.json`, `*.sqlite`도 없다(지금은 해당 파일이 추적되지 않음을 `git ls-files`로 확인했다).
```diff
 *.db
 *.duckdb
+*.wal
+*.parquet
+*.sqlite
+*.pem
+credentials*.json
```
- 하드코딩된 비밀은 추적 파일에서 찾지 못했다(`git grep` 패턴 검사). `scripts/record_sharadar_fixtures.py:40-44`는 픽스처에서 `api_key`를 지운다(양호). 다만 녹화 실패 메시지(:75 `{exc}`)는 2-1 경로로 키를 출력할 수 있다.

### 3-7. [Low] 티어시트 HTML에 제목을 이스케이프 없이 넣는다
- `src/opt_portfolio/factor/report.py:505, 508` `<title>{title}</title>`, `<h1>{title}{badge}</h1>`. 입력이 로컬 CLI 인자라 위험은 낮지만, 공개 리포트로 배포하는 산출물이라 `html.escape(title)`로 막는다.

### 3-8. [Low] 실행 경로마다 모듈이 두 번 로드된다
- `src/opt_portfolio/analysis/metrics.py:17` `from opt_portfolio.config import RISK_FREE_RATE`(절대 경로). `run.py`는 `src.opt_portfolio.*`로 임포트하므로(run.py:21-169) `config`가 서로 다른 두 모듈 객체로 로드된다. 상수뿐이라 현재는 무해하다. 하지만 누군가 런타임에 `config`를 바꾸면 한쪽에만 반영된다. 상대 임포트(`from ..config import`)로 통일한다.

### 3-9. [Low] 동시성: `DataCache._lock`을 만들고 쓰지 않는다
- `src/opt_portfolio/core/cache.py:52`. 전역 싱글턴 DuckDB 연결(:500-512)을 스레드 간에 공유하는데, 현재 코드베이스에 스레드 사용은 없다(grep으로 확인). 앞으로 병렬 다운로드를 붙이면 DuckDB 연결은 스레드 안전하지 않으므로 `conn.cursor()`를 스레드별로 쓰거나 `_lock`을 실제로 건다. 지금은 위생 문제다.

### 3-10. [Low] 라이브러리 코드의 `print` 사용 위치 (logger로 옮길 대상)
`ui/cli.py`(81건)·`factor/cli.py`·`factor/tui.py`·`analysis/report.py`(27건)는 표시 계층이라 제외했다. 나머지 라이브러리 위치는 다음과 같다.
- `src/opt_portfolio/analysis/backtest.py:149,150,164,165,166,167,168,169,182,186,193,312,313,367,368,380,384,391`
- `src/opt_portfolio/analysis/optimizer.py:149,232,233,244,293,296,297,300`
- `src/opt_portfolio/strategies/vaa.py:111,112,246,247,249,251,252,254,256,258,260,262,265,268`
- 특히 `analysis/backtest.py:186`은 `print("❌ No data found")` 뒤에 예외를 던진다. 로그 수집 환경에서는 원인 메시지가 사라진다.
- 스크립트의 전역 경고 억제: `scripts/factor_lab.py:25`, `scripts/regime_ic.py:8` `warnings.filterwarnings("ignore")`. pandas의 silent-downcasting·`pct_change` pad 경고까지 숨긴다. 이 경고들은 이 저장소의 조용한 절단 계열 버그를 알려 주는 신호다.

### 3-C. 아키텍처 매핑 중 발견한 것 (감사 C)

- **격리 규칙 밖 import** — `factor/backtest/engine.py:26`·`factor/optimize/walkforward.py:32` 가 VAA 설정 모듈
  `opt_portfolio.config` 에서 `RISK_FREE_RATE` 를 가져온다. 공유 목록(`analysis/metrics.py`·`analysis/risk.py`·
  `utils/visualization.py`)에 없는 모듈이다. 상수를 `factor/` 쪽(예: `factor/backtest/costs.py` 옆)에 두고 `config.py` 가
  그것을 다시 내보내게 하면 값은 같고 방향이 바로 선다.
- **패키지 루트가 VAA 전체를 싣는다** — `opt_portfolio/__init__.py` 때문에 `factor`·`taa` 를 import 하면 yfinance 까지
  로드된다(B-10 과 같은 지적).
- **문서와 코드 불일치**
  - `docs/factor-system/04-data-contract.md` §3 의 청크 크기(SF1/SF3A 100, SF2 40, TICKERS 200)와 코드의
    `_DIRECT_CHUNK`(SEP/DAILY 5, 나머지 30, 상한 30)가 다르다.
  - `docs/factor-system/00-overview.md` §9 가 없는 파일(`dsl/transforms.py`, `universe/builder.py`,
    `research/correlation.py`, `portfolio/constraints.py`, `factor/config.py`)을 적고 `pipeline.py`·`cli.py`·`optimize/`·
    `holdings.py` 를 빠뜨린다.
  - `docs/guide.md` 는 `make typecheck` 가 `mypy src/` 라고 적지만 Makefile 은 `scripts/`·`run.py` 도 검사한다.
  - `_ingest_sharadar` 의 키 없음 오류가 `NASDAQ_DATA_LINK_API_KEY` 만 말한다 — 주 키는 `SHARADAR_API_KEY` 다.
  - `run.py` 는 `src.opt_portfolio.*` 로 import 해서 레포 루트에서만 돈다(A 3-8).
  - `configs/strategy.json` 의 `commission_bps: 50` 은 코드 기본값 5 와 다르다(규칙 위반은 아니고 템플릿 값 차이).

### 3-K. 알려진 결함 — 새 지적 아님

- `src/opt_portfolio/strategies/ou_process.py:183, 252`: `for t in range(1, forecast_days)`는 21일 지평을 20걸음만 걷는다. `future_dates`가 현재값 열을 첫 미래 영업일로 라벨한다.
- `OUForecaster.calibrate`: μ를 0.999로 클립한 slope로 계산해서, 추세 시계열에서 회귀 목표가 비현실적으로 커진다.
- 둘 다 테스트가 현 동작을 고정한다. 고치면 구 VAA 동작이 바뀌므로 먼저 물어야 한다(CLAUDE.md). 새 지적으로 다루지 않는다.

---

### 확인했지만 결함이 아닌 것 (오탐 방지 메모)
- 직판 페이지네이션(`_march_forward`)의 종료 조건과 `TruncatedDataError`(sharadar.py:404-433), 무필터 경로(`accessible_tickers`, CLI의 유니버스 강제)는 규칙 §1·§4와 맞다.
- DAILY `marketcap`/`ev`는 API(:219-221)·CSV(:554-556) 두 경로 모두 백만→달러로 환산한다. SF1 `marketcap`도 `mcap`으로 리네임되지만, 분기 필드가 아니라 `upsert_fundamentals`에서 빠지므로 단위 충돌이 없다.
- `PanelContext.to_daily`(context.py:131-146)의 `datekey ≤ d` 승격, `regime_scores`/`select_factors`의 IC 지연(lag 2개월)에서는 look-ahead를 찾지 못했다.
- DuckDB SQL의 f-string 보간은 전부 테이블·컬럼 화이트리스트나 `?` 플레이스홀더뿐이라 주입 경로가 없다.
- `.env`, `.env.*`, `*.key`, `*.duckdb`, `*.zip`, `*.csv`는 무시 대상이다. 하드코딩된 키는 없다.

## 4. 데드 코드 및 의존성 정리 (감사 B)

판정 기준: 정의 줄을 빼고 `src scripts tests run.py` 어디에도 이름이 나오지 않으면 "미참조"다. 테스트에서만 나오면
"테스트 전용"이다. 동적 호출(`getattr`)은 확인했다(레거시 portfolio.py:259의 `ALLOCATION` 속성 1건만 있고 해당 없음).

### D-1 [Medium] 고아 모듈: `factor/data/fmp.py` 전체(129행)
- `src/opt_portfolio/factor/data/fmp.py:34` `class FMPProvider` 를 import하는 곳이 없다(`grep -rn "fmp import\|data\.fmp"` 결과 없음).
  CLI `ingest --provider` 선택지는 `["sharadar", "csv"]` 뿐이다(cli.py:539).
- 연쇄 효과: `PITStore.upsert_estimates`(store.py:214)도 미참조다. 그런데 `build_context` 는 늘 비어 있는 `estimates` 테이블을
  쿼리한다(store.py:465). `requires=("FMP", ...)` 팩터 3개(flow_proxy.py:71, 84, value_price.py:207)는 데이터 경로가 없어
  `resolved_factors()` 에서 항상 걸러진다. 사실상 도달할 수 없는 정의다.
- 선택지: (a) 삭제하고 `docs/factor-system/00-overview.md` 의 FMP 언급을 "미구현"으로 고친다. (b) 계획된 기능이면
  `ingest --provider fmp` 를 연결한다. 방치하면 CLAUDE.md "구현과 문서 불일치 방치 금지"에 걸린다.

```diff
-# src/opt_portfolio/factor/data/fmp.py  (파일 삭제)
--- a/src/opt_portfolio/factor/data/store.py
-    def upsert_estimates(self, df: pd.DataFrame) -> int:
-        return self._upsert(
-            "estimates", df, keys=("ticker", "calendardate"), fields=ESTIMATE_FIELDS
-        )
```

### D-2 팩터 엔진(`factor/`) — 미참조

| 심각도 | 위치 | 심볼 | 비고 |
|---|---|---|---|
| Low | `factor/portfolio/score.py:70` | `composite_by_category` | 참조 0. 모듈 독스트링(7-10행)이 설명하는 "두 단계 합성"이 실제로는 쓰이지 않는다. 문서와 구현이 어긋남 |
| Low | `factor/portfolio/score.py:91` | `trailing_ic_weights` | 참조 0 |
| Low | `factor/backtest/timing.py:59` | `macro_exposure` | 참조 0. 독스트링상 "어댑터 전 인터페이스 고정"용 |
| Low | `factor/research/ic.py:103` | `ic_decay` | 참조 0 |
| Low | `factor/library/_quarterly_ops.py:37` | `quarterly_rolling_mean` | 참조 0 |
| Low | `factor/data/schema.py:358` | `fields_by_source` | 참조 0 |
| Low | `factor/data/schema.py:36` | `FieldSpec.is_flow` | 참조 0(TTM은 `ctx.field_kind(...) == "stock"` 을 쓴다, expr.py:486) |
| Low | `factor/data/schema.py:370`, `:373` | `PIT_DATE_COLUMN`, `PERIOD_DATE_COLUMN` | 참조 0. 컬럼명은 문자열 리터럴로 하드코딩돼 있다 |
| Low | `factor/data/provider.py:22` | `DataProvider` (Protocol) | 참조 0. 타입 주석에도 안 쓰인다 |
| Low | `factor/universe/sectors.py:18` | `SECTORS` | 참조 0(`FINANCIAL_SECTORS` 만 쓰인다) |
| Low | `factor/library/_composites.py:108` | `ALTMAN_SAFE` | 참조 0(`ALTMAN_DISTRESS` 만 쓰인다) |
| Low | `factor/library/flow_proxy.py:89` | `KRX_PROXY_MAP` | 참조 0 |

**데드가 아닌 것(삭제 금지):** `library/price.py:30,97,108,145,191,200,203,212`(`MOMENTUM_FACTORS`, `BETA_252` 등),
`quality.py:166 RND_FACTORS`, `value_price.py:140 TTM_MULTIPLE_FACTORS` 는 모듈 수준 이름만 안 쓰일 뿐이다. 정의하는 순간
`factor(...)` 가 `REGISTRY` 에 **등록하는 부수효과**가 있다(library/__init__.py `# noqa: F401 (import 부수효과로 팩터가 등록됨)`).
`factor/tui.py` 는 pyproject `opt-factor-tui` 엔트리포인트다.

### D-3 팩터 엔진 — 테스트 전용

| 위치 | 심볼 | 테스트 참조 |
|---|---|---|
| `factor/backtest/timing.py:83` | `combine_exposures` | tests/factor/test_backtest_optimize.py:11,133. 파이프라인은 `exposure()` 안에서 같은 곱 결합을 따로 구현한다(pipeline.py:287-289). 하나로 합치거나 삭제 |
| `factor/research/regime.py:103` | `weights_for_regime` | tests/factor/test_regime.py 5곳. `regime_scores` 는 같은 로직을 인라인으로 다시 구현한다(pipeline.py:198-206) |
| `factor/research/overfitting.py:97` | `PBOResult.is_overfit` | tests/factor/test_static_overfitting.py(untracked, 23:44 추가). `cmd_pbo` 는 `pbo < 0.3` 을 직접 비교한다(cli.py:486) |
| `factor/research/ic.py:71` | `ICSummary.is_significant` | tests/factor/test_quant_math.py:52 |
| `factor/backtest/costs.py:58` | `CostModel.zero` | 테스트 픽스처용. 유지 권장(테스트 가독성) |

`combine_exposures`·`weights_for_regime` 은 "로직 중복 + 테스트는 복제본만 검증"하는 구조다. 운용 경로(`pipeline.exposure`,
`regime_scores`)를 이 함수들로 대체하면 테스트가 실제 경로를 지키게 된다(**[Medium]**, 수치는 같아야 한다. 대체 후 기존
테스트로 확인).

### D-4 공유 모듈(analysis/metrics·risk, utils/visualization, config)

| 심각도 | 위치 | 심볼 | 비고 |
|---|---|---|---|
| Low | `utils/visualization.py:80, 111, 156, 195` | `create_drawdown_chart`, `create_momentum_chart`, `create_returns_histogram`, `create_performance_summary` | 참조 0. 공유 모듈이라 팩터 쪽이 쓰려던 흔적일 수 있다 — 삭제 전 확인 |
| Low | `analysis/risk.py:319`, `:372` | `RiskAnalyzer.calculate_all_metrics`, `get_risk_report` | 참조 0 — **보존 대상, 삭제 전 확인** |
| Low | `config.py:254` | `get_all_tickers` | 참조 0 |

### D-5 레거시 VAA(`strategies/`·`analysis/`·`core/`) — **보존 대상, 삭제 전 확인**

| 위치 | 심볼 | 상태 |
|---|---|---|
| `core/cache.py:150` | `DataCache.get_ohlcv` | 미참조 |
| `core/cache.py:412` | `DataCache.validate_data` | 미참조 |
| `core/cache.py:515` | `clear_global_cache` | 미참조 |
| `analysis/optimizer.py:309` | `quick_optimize` | 미참조 |
| `analysis/backtest.py:87` | `BacktestResult.get_selection_summary` | 미참조 |
| `analysis/backtest.py:611` | `BacktestEngine.compare_with_benchmark` | 미참조 |
| `analysis/performance.py:192`, `:250` | `calculate_drawdown_analysis`, `generate_performance_report` | 미참조 |
| `analysis/performance.py:52`, `:97` | `calculate_rolling_returns`, `analyze_by_year` | 테스트 전용 |
| `core/portfolio.py:41`, `:48` | `Position.unrealized_pnl(_pct)` | 테스트 전용 |
| `strategies/vaa.py:270`, `:289` | `analyze_all_strategies`, `get_win_probabilities` | 테스트 전용 |
| `strategies/ou_process.py:287` | `get_confidence_interval` | 테스트 전용 |
| `strategies/momentum.py:74` | `calculate_momentum_score` | 테스트 전용 |
| `utils/helpers.py:23, 41, 57, 73, 91` | `validate_ticker`, `calculate_trading_days`, `annualize_return`, `calculate_portfolio_value`, `get_color_for_value` | 테스트 전용(`utils/__init__` 은 `format_*` 만 재수출한다) |

도달 불가 분기: 핫패스(engine·pipeline·walkforward·search·filters·store)에서 정적으로 도달할 수 없는 분기는 찾지 못했다.
사실상 도달 불가인 것은 D-1의 FMP 의존 팩터 3개뿐이다.

### 의존성 (`pyproject.toml`)

| 패키지 | 실제 import 위치 | 판정 |
|---|---|---|
| numpy | 전역 | 필요 |
| pandas | 전역 | 필요 |
| duckdb | `factor/data/store.py:32`, `core/cache.py:19`, `scripts/ensure_benchmark.py:38`, `scripts/make_readme_charts.py:134` | 필요 |
| scipy | `factor/portfolio/weights.py:27,149-150`, `factor/portfolio/score.py:19`, `factor/optimize/search.py:23`, `factor/research/overfitting.py:26`, `analysis/risk.py:254` | 필요(팩터 엔진 핵심) |
| tenacity | `factor/data/sharadar.py:31`, `core/cache.py:22`, `factor/data/fmp.py:18` | 필요(sharadar). fmp를 지워도 남는다 |
| requests | `factor/data/sharadar.py:486`(지연 import), `factor/data/fmp.py:122` | 필요(sharadar). dev의 `types-requests` 도 유지 |
| yfinance | `core/cache.py:21`, `core/portfolio.py:19`, `strategies/momentum.py:129,245` | **레거시 VAA만 쓴다.** 그런데 B-10 때문에 팩터 CLI도 매번 import한다 |
| matplotlib | `analysis/backtest.py:17`, `utils/visualization.py:7-8`, `ui/cli.py:241`, `run.py:126`, `scripts/make_readme_charts.py:29-32` | 레거시와 스크립트용. 팩터 엔진 핵심 경로는 쓰지 않지만 B-10 때문에 import된다 |
| python-dateutil | `strategies/momentum.py:17`, `tests/test_momentum.py:16` | 레거시 1곳만 쓴다. pandas의 전이 의존성이라 선언하지 않아도 깔리지만, 직접 import하므로 **선언 유지가 맞다** |

결론: 선언된 9개 모두 어딘가에서 import한다. **지울 의존성은 없다.** 정리할 여지는 두 가지다.
1. [Low, 선택] 레거시 전용인 `yfinance`·`matplotlib`·`python-dateutil` 을 `[project.optional-dependencies] vaa = [...]` 로
   옮기면 팩터 엔진만 설치할 때 의존성이 줄어든다. 단 `opt-portfolio` 엔트리포인트와 `run.py` 가 깨지지 않게 하려면 B-10의
   지연 import가 먼저 들어가야 한다. 설치 방식을 바꾸는 일이므로 사용자 결정이 필요하다.
2. [Medium] B-10(패키지 루트 지연 import)이 실질적 이득이다. 선언을 지우지 않고도 팩터 실행에서 레거시 의존성의
   로드 비용을 없앤다.

## 5. 패치 로드맵 (전 이슈)

심각도 기준 — Critical: 정상 사용에서 연구 수치가 틀리거나 비밀이 샌다 · High: 현실적인 입력에서 크래시·틀린 결과, 또는
운용을 막는 자원 병목 · Medium: 엣지 케이스·견고성 · Low: 위생. ID 는 본문 절 번호다(A=§1·§3, B=§2·§4, C=§3-C).

| 심각도 | ID | 위치 | 내용 | 수치 영향 | 재확인 |
|---|---|---|---|---|---|
| Critical | A 1-1 | `factor/research/overfitting.py:73` · `optimize/walkforward.py:145,150` | DSR 이 rf 미차감 SR 사용 | 게시 DSR 하락 | ✓ |
| Critical | A 3-1 | `factor/data/sharadar.py:485-493` · `factor/data/fmp.py:121-129` | 예외 메시지에 API 키 | 없음 | ✓ |
| High | A 1-2 | `factor/backtest/engine.py:205` | 타이밍·변동성 타깃 노출 변경에 비용 0 | CAGR 하락 | ✓ |
| High | A 1-3 | `factor/backtest/engine.py:147-148` | 폴드 첫 신호 전 현금 | 시작일 의존 제거 | ✓ |
| High | A 1-4 | `factor/data/sharadar.py:258-259,342-343,593-608` · `store.py:409-415` | 내부자 분기합이 청크 부분합으로 고정 | `insider_net_shares` 팩터 | ✓ |
| High | A 1-5 | `factor/cli.py:607-614,280` | `opt-factor report` 가 항상 `AttributeError` | 없음 | ✓ |
| High | A 1-6 | `factor/optimize/search.py:149-154` | 탐색 예외를 로그 없이 −inf, 전부 실패해도 진행 | 실패 시에만 | ✓ |
| High | B-1 | `factor/dsl/context.py:36,148` | 승격 LRU 미해제(≈5GB) | 없음 | ✓ |
| High | B-2 | `factor/dsl/context.py:207` · `dsl/expr.py:541` | 일별 중립화가 D×N 더미 10장(≈12.5GB) | 없음(행 단위) | ✓ |
| High | B-3 | `factor/pipeline.py:139-148,356` | 합성 스코어를 시도마다 재계산 | 없음 | ✓ |
| High | B-4 | `factor/pipeline.py:236` | 폴드마다 D×N 순방향 수익률 | 없음 | ✓ |
| Medium | A 1-7 | `factor/holdings.py:57-69` · `factor/cli.py:405-415` | holdings 가 엔진과 다른 선정·비중 규칙, BL 시총 look-ahead | E안 무영향 | |
| Medium | A 1-8 | `factor/holdings.py:37,41` | `--as-of` 가 데이터 이전이면 최신일로 감김 | 없음 | |
| Medium | A 1-9 | `factor/pipeline.py:337-347` · `portfolio/score.py:54-60` | `w_` 오타 통과, 부분 지정 시 나머지 가중 0 | 잠복 | |
| Medium | A 1-10 | `factor/portfolio/covariance.py:39-45` | 무변동 종목 하나가 공분산 전체 NaN | 공분산 스킴 | |
| Medium | A 1-11 | `factor/portfolio/weights.py:130-138,277-287` | SLSQP 미수렴 무시 | 공분산 스킴 | |
| Medium | A 1-12 | `taa/backtest.py:186` | TAA 오버레이 전환 비용 면제 | TAA 오버레이 | |
| Medium | A 1-13 | `factor/backtest/engine.py:137,328` | 거래정지 후 재개 갭 수익률 소실 | 있음(방향 불명) | |
| Medium | A 1-14 | `factor/backtest/engine.py:168-173` | 후보 0 인 리밸런싱일에 보유 중인데 수익 0 | 데이터 공백 시 | |
| Medium | A 1-15 | `analysis/backtest.py:208,215-216,271-274` | 레거시 VAA 수익률 날짜 라벨 밀림 | 레거시 | |
| Medium | A 1-16 | `core/cache.py:271-284,486-492` | 레거시 캐시가 조정 기준이 다른 가격을 이어 붙임 | 레거시 | |
| Medium | A 1-17 | `core/cache.py:238-239,349-351` · `analysis/data_fetcher.py:66-69` | 레거시 캐시가 실패를 삼키고 부분 데이터 반환 | 레거시 | |
| Medium | A 3-2 | `factor/data/sharadar.py:458-466` · `fmp.py:110-118` | 연결 오류·잘린 JSON 재시도 없음 | 없음 | |
| Medium | A 3-5 | `.github/workflows/*.yml` | 최상위 `permissions` 없음, 액션 태그 미고정, auto-merge 조건 | 없음 | |
| Medium | B-5 | `factor/data/store.py:542-553` | 가격 적재 object 티커 열 + `pivot_table` 4회(피크 6~8GB) | 없음 | |
| Medium | B-6 | `factor/backtest/engine.py:187,201` | 세그먼트마다 전 종목 수익률 복사 | 없음 | |
| Medium | B-7 | `factor/dsl/context.py:128-146` | `to_daily` 종목별 setitem 단편화 | 없음 | |
| Medium | B-8 | `factor/pipeline.py:322-328` | `closeunadj`·`volume` 을 탐색 내내 보유(≈2.5GB) | 없음 | |
| Medium | B-9 | `factor/data/store.py:448-468,498-516` | SF1 45필드 전부 피벗 | 없음 | |
| Medium | B-10 | `src/opt_portfolio/__init__.py:20-25` | 패키지 루트가 레거시 VAA·yfinance 를 즉시 import | 없음 | |
| Medium | B-11 | `factor/optimize/walkforward.py:273-300` | bayesian 이 같은 파라미터를 재평가 | 없음 | |
| Medium | B IO-1 | `taa/data.py:56-64` | 303MB 벌크를 `csv.DictReader` 로 행 단위 스캔 | 없음(round_trip 필요) | |
| Medium | B D-1 | `factor/data/fmp.py` 전체 | 고아 모듈 — 어떤 CLI 도 호출하지 않음 | 없음 | |
| Medium | B D-3 | `factor/backtest/timing.py:83` · `research/regime.py:103` | 테스트는 복제본만 검증(운용 경로는 인라인 재구현) | 없음 | |
| Medium | C | `factor/backtest/engine.py:26` · `optimize/walkforward.py:32` | 팩터 엔진이 VAA 설정 모듈 `opt_portfolio.config` 를 import(격리 규칙 밖) | 없음 | |
| Low | A 1-18 | `factor/data/sharadar.py:519` | `dimension` 열 없으면 `KeyError: True` | 없음 | |
| Low | A 1-19 | `factor/data/store.py:229-252` | 이벤트 업서트 DELETE/INSERT 가 트랜잭션 밖 | 없음 | |
| Low | A 1-20 | `factor/optimize/walkforward.py:94,105` | 소수 학습 연수 절단 | 있음(소수 입력 시) | |
| Low | A 1-21 | `factor/universe/filters.py:118` | `closeunadj` 없으면 수정주가로 조용히 대체 | 다른 호출자 | |
| Low | A 3-3 | `factor/data/sharadar.py:438` | NDL 커서 페이지네이션 상한 없음 | 없음 | |
| Low | A 3-4 | `core/portfolio.py:137-146` · `core/cache.py:486` | 레거시 yfinance 타임아웃 없음 | 없음 | |
| Low | A 3-6 | `.gitignore` | `*.wal`·`*.parquet`·`*.pem`·`credentials*.json` 없음 | 없음 | |
| Low | A 3-7 | `factor/report.py:505,508` | 티어시트 제목 HTML 이스케이프 없음 | 없음 | |
| Low | A 3-8 | `analysis/metrics.py:17` · `run.py` | `src.` 경로 import 로 모듈 이중 로드 | 없음 | |
| Low | A 3-9 | `core/cache.py:52` | 만들고 안 쓰는 `_lock` | 없음 | |
| Low | A 3-10 | `analysis/backtest.py` · `analysis/optimizer.py` · `strategies/vaa.py` | 라이브러리 코드의 `print` 40여 곳, 스크립트의 전역 경고 억제 | 없음 | |
| Low | B-12 | 표 참고 | 작은 Python 루프 7곳 | 없음 | |
| Low | B IO-2~4 | `sharadar.py:485` · `store.py:62` · `core/cache.py` | 세션 미사용 · DuckDB `memory_limit` 미지정 · N+1 쿼리 | 없음 | |
| Low | B D-2 · D-4 · D-5 | 표 참고 | 미참조 심볼 12(팩터) · 7(공유) · 23(레거시, 보존 대상) | 없음 | |

알려진 결함(OU 두 건, `CHANGELOG.md` Known issues)은 테스트가 현 동작을 고정하므로 로드맵에 넣지 않았다 — §3 끝.

