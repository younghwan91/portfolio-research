# `src/opt_portfolio/factor/research/selection.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진의 연구 층이지만 **운용 경로에 들어간다.** `StrategyConfig.select_top_k > 0` 이면
  walk-forward 의 각 폴드에서 학습 구간 정보만으로 팩터 k 개를 골라 그 조합으로 검증 구간을 돈다. 조합 탐색 자체를
  OOS 로 검증해 DSR 시도 수 폭증을 피하려는 장치다(모듈 독스트링: 228회 DSR 0.402 → 57회 0.910 사례).
- **누가 import 하는가** (`grep -rn "research.selection" src scripts tests`):
  - `src/opt_portfolio/factor/pipeline.py::FactorPipeline.selected_scores` — `SELECTORS[config.select_method]`.
    `FactorPipeline.evaluator` 가 `base.select_top_k > 0` 일 때 `selected_scores(base, train_end=train_end or start)` 를 부른다.
  - 테스트: `tests/factor/test_factor_selection.py`(`select_factors`), `tests/factor/test_residual_selection.py`
    (`SELECTORS`, `select_factors`, `select_factors_residual`).
  - 설정: `configs/strategy_select.json`(`ic`), `configs/strategy_select_residual.json`(`residual`), 둘 다 팩터 20개.
- **무엇을 import 하는가**: `pandas`; 함수 안 지연 import 로 `opt_portfolio.factor.research.ic.rank_ic`,
  `opt_portfolio.factor.portfolio.score.rank_normalize`, `numpy`(`_residualize`).

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `DEFAULT_LAG` | 상수 | `2` | IC 확정 지연. 독스트링은 "개월"이지만 실제 단위는 **신호일 행 수**다 |
| `MIN_CROSS_SECTION_FOR_REGRESSION` | 상수 | `30` | 잔차 회귀에 필요한 최소 종목 수 |
| `select_factors` | 함수 | `(panels, forward_returns, end, *, k=5, min_ic=0.0, min_months=36, lag=2) -> list[str]` | `forward_returns.index ≤ end` 인 날짜에서 마지막 `lag` 행을 버린 구간으로 팩터별 평균 Rank IC 를 내고, 상위 k 중 `IC > min_ic` 인 것을 IC 내림차순으로 돌려준다. 구간이 `min_months` 행 미만이거나 통과 팩터가 없으면 **전체 팩터 목록**(입력 순서). `panels` 가 비면 `[]` |
| `_residualize` | 내부 함수 | `(candidates: pd.DataFrame, selected: pd.DataFrame) -> pd.DataFrame` | 한 날짜의 (종목 × 팩터) 두 프레임. 선택 팩터가 모두 있고 후보가 하나라도 있는 종목이 30 미만이면 전부 NaN. 아니면 후보 열마다 `[1, selected]` 에 OLS 회귀한 잔차(관측 30 미만 열은 NaN) |
| `select_factors_residual` | 함수 | 위와 같은 시그니처 | 전진 선택. 1회차는 개별 IC 최대, 이후는 이미 고른 팩터에 회귀한 잔차의 IC 최대. 최대값이 NaN 이거나 `≤ min_ic` 면 멈춘다. 고른 게 없으면 전체 목록 |
| `SELECTORS` | dict | `{"ic": select_factors, "residual": select_factors_residual}` | 설정값 → 함수. 오타는 `KeyError` 로 즉시 실패(의도) |

## 3. 데이터 흐름

```text
FactorPipeline.selected_scores(config, train_end)          (캐시 키: factors, k, method, train_end)
   dates  = signal_dates(config.signal_freq)                         (월말 그리드 ME, D_sig)
   panels = {팩터: factor_panel(spec, dates)}                         (F 개, D_sig × N)
   fwd    = forward_returns(close, horizon=21).reindex(dates)        (close[t+22]/close[t+1] − 1)
   names  = SELECTORS[method](panels, fwd, end=train_end, k=select_top_k)
      usable = {t ∈ fwd.index : t ≤ end}[:-lag]                       (마지막 lag 행 제거)
      len(usable) < min_months → 전체 목록
      ── ic ────────────────────────────────────────────────────────
      IC_f = mean_t rank_ic(panel_f[usable], fwd[usable])            (F 개 스칼라, NaN 팩터 제외)
      상위 k 중 IC > min_ic
      ── residual ──────────────────────────────────────────────────
      Z_f = rank_normalize(panel_f[usable])
      1회차: c_f = mean IC(Z_f)
      m회차: 날짜마다 _residualize(Z_후보(t), Z_선택(t)) → e_f(t);  c_f = mean IC(e_f)
      best = argmax c_f;  NaN 또는 ≤ min_ic → 중단
   logger.info("폴드 팩터 선택 ...", names)
   composite_score({선택 팩터 패널}, None)                          (균등 합성)
```

- **look-ahead**: 핵심 불변식은 "학습 끝 `end` 이후 수익을 보지 않는다"다. t 의 순방향 수익은 t+1 → t+1+h(h=21 거래일).
  월말 그리드에서 `lag=2` 행을 버리면 마지막 사용 신호일은 `end` 이전 세 번째 월말이고, 그 수익 창은 다음 달 말 무렵에
  끝나 `end` 보다 앞선다(한 달 여유). `test_does_not_look_past_end`·`test_selection_uses_only_data_before_end` 가 고정한다.
  단 이 보장은 **월말 그리드에서만** 성립한다(§4.1).
- **표본이 줄어드는 지점**: `≤ end` 절단, `lag` 행 제거, `rank_ic` 의 날짜별 20종목 문턱, `_residualize` 의 30종목 문턱.
  선택 결과는 `logger.info` 로 남지만 **왜** 전체 목록으로 후퇴했는지(히스토리 부족 / 양수 IC 없음 / NaN 중단)는 남지 않는다.

## 4. 심층 리뷰

### 4.1 `DEFAULT_LAG` 와 단위 문제

- 독스트링은 `lag` 를 "IC 확정 지연(개월)", `min_months` 를 "관측(개월)"이라 부르지만, 코드는 `usable[:-lag]`,
  `len(usable) < min_months` 로 **행 수**를 센다. `signal_freq="ME"` 일 때만 행 = 개월이다.
- `StrategyConfig.signal_freq` 는 자유 문자열이고 검사가 없다. 가령 주간(`W-FRI`) 그리드면 `lag=2` 는 2주인데 순방향
  수익 창은 약 4.4주라, 마지막 사용 신호일의 수익 창이 `end` 를 약 2.4주 넘는다. walk-forward 의 embargo(기본 21 달력일)
  안에서 끝나 검증 구간과 겹치지는 않지만, "end 이후 데이터는 보지 않는다"는 계약은 깨진다. 일별 그리드면 수익 창이
  `end` 를 약 4주 넘어 embargo 21일을 지나 **검증 구간 첫 주와 겹친다**(OOS 누출). `min_months=36` 도 주간이면 36주가 된다.
- 현재 `configs/*.json` 은 전부 `signal_freq: "ME"` 라 잠복 상태다. `pipeline.regime_scores` 는 `lag = max(1, horizon // 21) + 1`
  로 같은 문제를 행 단위로 처리한다 — 두 곳 모두 "월간 그리드"를 암묵 전제한다.

### 4.2 `select_factors`

**알고리즘**: 구간 `U` 에서 팩터 f 의 평균 Rank IC `ĪC_f = (1/|U_f|) Σ_{t∈U} IC_f(t)`(NaN 날짜 제외) →
내림차순 정렬 → 상위 k → `ĪC > min_ic` 필터.

- `sorted(..., reverse=True)` 는 안정 정렬이라 동점이면 입력 순서가 우선한다.
- `ranked[:k]` 를 자른 **뒤** `min_ic` 를 적용한다. 그래서 상위 k 중 일부만 통과하면 k 보다 적게 고른다(나머지 양수 IC
  팩터로 채우지 않는다). 상위 k 가 모두 양수면 차이가 없다.
- 평균 IC 만 본다. IC 의 변동성(IR)이나 t 를 보지 않으므로, 관측 날짜가 적어 우연히 높은 평균을 가진 팩터가 뽑힐 수 있다.
  `rank_ic` 의 20종목 문턱이 일부를 막는다.
- `IC` 가 NaN 인 팩터(학습 구간에 데이터가 없음)는 `scores` 에 들어가지 않아 자연히 제외된다(§4.4 와 대조).
- `k ≤ 0` 이면 `[]` → 전체 목록으로 후퇴(파이프라인은 `select_top_k > 0` 일 때만 부른다).
- 반환 순서는 IC 내림차순이지만 파이프라인은 `config.resolved_factors()` 순서로 패널을 다시 모은다. 순서는 합성에
  영향이 없다.
- 복잡도: F × `rank_ic` = O(F · |U| · N log N).

### 4.3 `_residualize`

```text
usable_i = (선택 팩터 전부 관측) ∧ (후보 중 하나라도 관측)
|usable| < 30 → 전부 NaN
X = [1, S_usable]                                   (|usable| × (m+1))
열 c 마다: ok = c 관측;  |ok| < 30 이면 건너뜀(NaN)
   β = lstsq(X_ok, y_ok)                           (최소노름 해 — 공선성에도 예외 없음)
   e = y_ok − X_ok β
```

- 절편을 넣는 이유(주석): rank-normal 값의 평균 차이는 정보 중복이 아니다. rank-normal 이라 평균이 거의 0 이므로
  절편 효과는 작다.
- "양쪽이 함께 관측된 종목만" 원칙대로 선택 팩터 결측 종목은 회귀에서 빠진다. 그래서 회차가 지날수록(선택 팩터가 늘수록)
  잔차를 계산하는 종목 집합이 줄어든다. 커버리지가 낮은 팩터를 먼저 고르면 이후 후보 전체의 IC 가 좁은 부분집합에서
  계산된다.
- `lstsq` 는 선택 팩터끼리 완전 공선이어도 예외 없이 최소노름 해를 낸다. 수치적으로 안정하다.
- 복잡도: 열마다 O(|usable| · m²). 날짜마다 `pd.concat` 으로 (N × F) 프레임을 새로 만든다(감사 B-12).

### 4.4 `select_factors_residual`

**알고리즘(전진 선택)**

```text
Z_f = rank_normalize(panel_f[U])
chosen = []
while 남은 후보 ∧ |chosen| < k:
   chosen 이 비면  c_f = mean_t IC(Z_f(t), fwd(t))
   아니면          c_f = mean_t IC(e_f(t), fwd(t)),  e_f(t) = _residualize(Z_후보(t), Z_chosen(t))[f]
   best = max(c, key=c.get)
   if c_best 가 NaN 또는 c_best ≤ min_ic: break
   chosen += [best]
return chosen 또는 (비면) 전체 목록
```

- `rank_normalize` 는 행 안에서 단조 변환이라 1회차 IC 는 원 패널의 IC 와 같다. 정규화는 2회차부터 회귀 척도를 맞추는
  용도다(주석: "회귀계수가 단위 차이를 흡수하면 겹침과 크기를 구분할 수 없다").
- **NaN 기여도가 선택을 통째로 멈춘다**: `max(contribution, key=...)` 는 파이썬 비교 의미상 첫 원소가 NaN 이면 어떤 값도
  `x > NaN` 을 만족하지 않아 NaN 원소를 "최대"로 돌려준다. 그러면 `not pd.notna(...)` 분기로 `break` 한다. 즉
  **딕셔너리 순서상 첫 후보의 기여도가 NaN 이면** 다른 후보에 양의 기여도가 있어도 선택이 끝난다. 1회차에서 그러면 `chosen`
  이 비어 전체 목록(1/N)으로 후퇴한다. NaN 은 학습 구간에 데이터가 없는 팩터(예: 늦게 시작하는 데이터셋)나 잔차 계산
  종목이 30 미만인 후보에서 나온다. `select_factors` 는 NaN 팩터를 미리 빼므로 이 문제가 없다 — 두 선택기의 동작이
  다르다. 현재 `strategy_select_residual.json` 의 첫 팩터(`PER`)는 긴 히스토리를 가져 1회차는 안전해 보이지만, 2회차
  이후 남은 후보의 첫 원소가 잔차 NaN 이면 같은 일이 생긴다. 로그는 선택 결과만 남기고 중단 사유는 남기지 않는다.
- 매 회차 기여도 비교는 서로 다른 종목 부분집합(§4.3)에서 계산한 IC 를 비교한다.
- `min_ic` 를 회차마다 같은 문턱으로 쓴다. 잔차 IC 는 개별 IC 보다 작아지는 경향이 있어 k 에 도달하기 전에 멈출 수 있다
  (의도된 동작 — "새로 더하는 정보가 없으면 멈춘다").
- 복잡도: 회차 r 마다 `|U|` 날짜 × (`pd.concat` N×F + (F−r) 번 `lstsq` N×(r+1)) → O(k · |U| · F · N · k²) 의 Python
  루프. 월간 그리드 `|U|` ≈ 수백, F = 20, k = 5 면 폴드당 수만 번의 `lstsq` 와 수천 번의 `concat` 이다. 폴드 × 1회
  (캐시)라 walk-forward 전체에서 수십 초~분 단위로 추정한다(실측 아님).

### 4.5 `SELECTORS`

설정 오타를 `KeyError` 로 즉시 죽이는 설계는 규칙 §1(조용한 기본값 후퇴 금지)과 맞다. `StrategyConfig` 쪽에서 미리
검증하지 않으므로 오류가 첫 폴드 평가 때 난다. walk-forward 에서는 이 `KeyError` 가 탐색기 `_safe_eval` 에 삼켜져
−inf 로 기록될 수 있다(A 1-6). 즉 "즉시 실패"라는 의도가 walk-forward 경로에서는 지켜지지 않는다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Medium | `src/opt_portfolio/factor/research/selection.py::select_factors_residual` | `max(contribution, key=...)` 에서 딕셔너리 첫 후보의 기여도가 NaN 이면 NaN 이 "최대"로 뽑혀 `break` 한다. 다른 후보에 양의 기여도가 있어도 전진 선택이 멈추고, 1회차면 전체 목록(1/N)으로 조용히 후퇴한다. `select_factors` 는 NaN 을 미리 빼서 두 선택기 동작이 다르다 | 신규 |
| Low | `src/opt_portfolio/factor/research/selection.py::select_factors` · `::select_factors_residual` | `lag`·`min_months` 가 "개월"로 문서화됐지만 신호일 행 수로 동작한다. 월말 외 그리드면 "end 이후를 보지 않는다" 계약이 깨지고, 일별 그리드면 embargo 21일을 넘어 검증 구간과 겹친다. `signal_freq` 검증이 없다(현 설정은 전부 ME 라 잠복) | 신규 |
| Low | `src/opt_portfolio/factor/research/selection.py::SELECTORS` | 오타를 `KeyError` 로 즉시 죽이려는 설계가 walk-forward 에서는 탐색기의 예외 삼키기로 −inf 기록이 된다. 설정 로드 시점 검증이 없다 | A 1-6 (연관) |
| Low | `src/opt_portfolio/factor/research/selection.py::select_factors` | `[:k]` 를 자른 뒤 `min_ic` 를 적용해, 상위 k 중 일부가 문턱 미달이면 다른 양수 IC 팩터로 채우지 않고 k 보다 적게 고른다. 전체 목록 후퇴 사유(히스토리 부족/양수 없음)를 로그로 남기지 않는다 | 신규 |

## 6. 테스트 커버리지

- `tests/factor/test_factor_selection.py::TestSelectFactors` — 예측 팩터 선택, 잡음 거부, `end` 이후 미사용, 늦게 작동하는
  팩터, 지연이 사용 구간을 줄임, 히스토리 부족 → 전체, `k` 가 풀보다 큼.
- `tests/factor/test_residual_selection.py::TestResidualSelection` — IC 기준은 복제 팩터를, 잔차 기준은 독립 축을 고름,
  `end` 이후 미사용, 짧은 히스토리 → 전체, `SELECTORS` 에 두 방법 등록.
- 간접: `tests/factor/test_production.py::TestPipelineE2E` 는 `select_top_k=0` 이라 선택 경로를 타지 않는다.

**공백**
- 첫 후보의 기여도가 NaN 인 경우(데이터 없는 팩터를 `panels` 맨 앞에 둠)의 테스트가 없다 — §5 첫 행을 재현하는 테스트를
  먼저 두고 고치는 것이 맞다.
- 월말 외 그리드(`W-FRI`)에서의 지연 단위 테스트가 없다.
- `_residualize` 의 30종목 문턱·공선성·부분 관측 경로를 직접 시험하지 않는다.
- `selected_scores` 를 통한 walk-forward 통합(폴드마다 다른 선택이 캐시되는지) 테스트가 없다.
