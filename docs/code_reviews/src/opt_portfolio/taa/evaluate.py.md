# `src/opt_portfolio/taa/evaluate.py` — 심층 코드 리뷰·데이터 흐름 명세

기준 커밋 `5825a3d`(브랜치 `docs/deep-file-reviews`). 코드는 실행하지 않고 읽기만으로 검토했다. 감사 ID 는
`AUDIT_MASTER.md`(2026-12-06)의 절 번호다. 결과 문서는 `docs/taa/01-results.md`(2026-08-17, 채택 0개)다.

## 1. 역할과 위치

- **서브시스템:** TAA. 9개 구성을 모두 돌리고, 공통 구간으로 자른 뒤 지표(CAGR·MDD·변동성·Calmar·Sharpe·DSR)를
  계산하고, 채택 관문(PBO·MDD·DSR·Calmar)을 적용한다.
- **이 모듈을 import 하는 곳:** `scripts/run_taa.py`(`evaluate_all`·`verdict`), `tests/taa/test_evaluate.py`
  (`ADOPTION`·`common_window`·`evaluate_all`·`summarize`·`verdict`, 모듈 자체를 monkeypatch).
- **이 모듈이 import 하는 것:** `numpy`, `pandas`, `opt_portfolio.factor.research.overfitting.deflated_sharpe_ratio`,
  `taa.backtest`(세 진입점), `taa.registry`(`MA_OVERLAY`·`N_TRIALS`·`REGISTERED`·`TRANCHE`).
- **격리 규칙:** `..factor.research.overfitting` import 는 CLAUDE.md 가 허용한 **유일한 예외**다. 그 밖의 `factor/`
  import 는 없다. `factor/__init__.py`·`factor/research/__init__.py` 에 import 문이 없어 이 예외가 팩터 엔진의 다른
  모듈을 끌고 오지 않는다(grep 확인). PBO(`probability_of_backtest_overfitting`)는 이 모듈이 아니라
  `scripts/run_taa.py` 가 직접 import 한다.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `ADOPTION` | 상수 dict | `mdd_limit=-0.20, dsr_gate=0.95, pbo_limit=0.5` | 설계 문서 §6 의 채택 기준. "결과를 보고 바꾸지 않는다" |
| `_MONTHS_PER_YEAR` | 상수 | `12` | 연율화 계수 |
| `summarize` | 함수 | `(name: str, returns: Series) -> dict[str, float or str]` | 입력은 **월별** 순수익률. CAGR(기하, 원금 1.0 포함), MDD(음수, 원금 포함), 변동성(std·√12), Calmar(CAGR/abs(MDD)), Sharpe(mean·12/vol, **rf 미차감**), DSR(월별 그대로, n_trials=9, rf 미차감), months |
| `common_window` | 함수 | `(returns: dict[str, Series]) -> DatetimeIndex` | 모든 인덱스의 교집합(정렬). 빈 dict 면 `ValueError` |
| `evaluate_all` | 함수 | `(daily, start, end, cost_bps) -> (metrics DataFrame, matrix DataFrame)` | 9개를 실행 → 교집합으로 자름 → 결측이 남으면 `ValueError` → 지표표(행 = 구성, `defensive` 열 포함)와 수익률 행렬(공통 구간 × 9, PBO 입력) |
| `verdict` | 함수 | `(metrics, pbo, baseline_calmar, baseline_name=None) -> DataFrame` | 행마다 `adopted`(bool)·`reason`(문자열). PBO > 0.5, MDD < −20%, DSR < 0.95, Calmar ≤ 기준선(기준선 행 자신은 제외) 중 하나라도 걸리면 기각 |

### 저장소 전체의 성과 지표 규약 비교

같은 이름의 지표가 파일마다 다른 규약을 쓴다. 숫자를 나란히 놓을 때 이 표를 본다.

| 위치 | Sharpe | rf | 연율화 | Calmar | MDD 부호·원금 |
|---|---|---|---|---|---|
| `taa/evaluate.py::summarize` | mean(r)·12 / (std(r)·√12) | **미차감** | 12 | CAGR / abs(MDD) | 음수, 원금 포함 |
| `factor/research/overfitting.py::deflated_sharpe_ratio`(TAA·팩터 공용) | mean(r) / std(r) (기간 단위) | **미차감**(A 1-1) | 없음 | — | — |
| `factor/backtest/engine.py::BacktestResult.stats` | (mean(r) − rf/252) / std(r) · √252 | 5% 차감 | 252 | CAGR / abs(MDD) | 음수, 원금 미포함 |
| `factor/optimize/walkforward.py::annualized_sharpe` | 위와 같음 | 5% 차감 | 252 | — | — |
| `analysis/metrics.py::calculate_sharpe_ratio` | (mean(r) − rf/p) / std(r − rf/p) · √p | 5% 차감 | p, 기본 12 | — | 양수 |
| `analysis/risk.py::RiskAnalyzer.calculate_sharpe_ratio` | (mean(r)·p − rf) / (std(r)·√p) | 5% 차감 | p, 기본 252 | mean·252 / MDD | 양수 |

`docs/factor-system/05-math-spec.md` 는 팩터 엔진과 `analysis/metrics.py` 가 같은 rf 를 써서 "두 시스템의 숫자를 직접
비교할 수 있다"고 적는다. TAA 는 그 규약 밖에 있다.

## 3. 데이터 흐름

```text
daily (18 ETF 일별 closeadj)
  │ for name, spec in REGISTERED:
  │     TRANCHE → run_with_tranches(ma_overlay = name ∈ MA_OVERLAY)
  │     MA_OVERLAY → run_with_ma_overlay
  │     else → run_backtest
  │     rets[name] = out.returns (월별, 실현 월말 라벨)
  │     defensive[name] = out.defensive_ratio          ← 각 구성의 "전체 실행 구간" 기준
  ▼
window = ∩ rets[name].index                            ← 앞쪽 행 탈락(spy·60/40·vaa 의 2007-07~2008-06), 로그 없음
  │ 비면 ValueError
  ▼
matrix = DataFrame({name: r.reindex(window)})          ← 결측 남으면 ValueError
  ▼
rows = summarize(name, matrix[name]) + defensive[name]
  ▼
(metrics, matrix)  ── scripts/run_taa.py: months < 200 이면 중단 → PBO(matrix) → verdict
```

- 주기: 월별. 연율화 12. rf 없음.
- **공통 구간:** `scripts/run_taa.py` 실측 2008-07-31 ~ 2026-08-31, 218개월. spy·60/40·vaa_g4 는 `START=2007-06-30` 부터
  돌아 230개월을 내고, 교집합이 앞 12개월을 버린다. 버린 개월 수는 출력하지 않는다. `run_taa.py` 가 공통 구간의 시작·
  끝·길이는 출력한다.
- **교집합의 부작용:** 한 구성의 `returns` 에 중간 구멍이 있으면(`taa/backtest.py` 리뷰 신규-1) 교집합이 9개 전부에서
  그 달을 지운다. 그 뒤 `matrix.isna()` 검사는 정의상 통과한다 — 이 검사는 `reindex` 결측만 잡고, 구멍은 못 잡는다.
  `summarize` 의 `years = len/12` 도 구멍만큼 짧아진다.

## 4. 심층 리뷰

### 4.1 `ADOPTION`

- 가변 dict 다. 테스트(`test_adoption_constants_match_the_spec`)가 값을 고정하지만, 런타임에 다른 모듈이 바꾸는 것은
  막지 못한다. `MappingProxyType` 이면 "결과를 보고 바꾸지 않는다"를 코드로 강제할 수 있다.
- PBO 문턱 0.5 는 팩터 엔진의 관문 ④(`05-math-spec.md`: PBO < 0.3)와 다르다. 설계 문서 §6 이 TAA 용으로 정한 값이라
  결함은 아니지만, 두 서브시스템의 "채택"이 같은 엄격도가 아니라는 점은 문서에 드러나 있지 않다.

### 4.2 `summarize`

```text
equity = concat([1.0], cumprod(1 + r))            # 원금 포함 (01-results §4-6 수정)
years  = len(r) / 12
CAGR   = equity[-1] ** (1/years) − 1
MDD    = min(equity / cummax(equity) − 1)         # 음수
vol    = std(r, ddof=1) · √12
Calmar = CAGR / abs(MDD)    (MDD == 0 이면 NaN)
Sharpe = mean(r) · 12 / vol (vol == 0 이면 NaN)   # rf 미차감, 산술평균 연율화
DSR    = deflated_sharpe_ratio(r, n_trials=9)     # 월별 그대로, sr_var 기본값 (1 + 0.5·SR²)/T
```

- **원금 포함:** `ignore_index=True` 로 붙여 날짜 인덱스를 버린다 — MDD 값만 쓰므로 무해하다. `BacktestOutput.equity`
  를 쓰지 않고 다시 만드는 이유는 공통 구간으로 자른 수익률을 받기 때문이다(docstring).
- **CAGR:** `years` 는 관측 개수/12 다. 월이 연속이라는 가정에 기댄다(구멍이 있으면 실제 달력 기간보다 짧다).
  `len(returns) == 0` 이면 `ZeroDivisionError` — `evaluate_all` 이 빈 공통 구간을 먼저 막는다. 최종 equity 가 음수면
  복소수 거듭제곱 → `float()` 가 `TypeError` 를 낸다(월수익 −100% 미만은 레버리지 없이 불가능하므로 이론적 경로).
- **Sharpe — rf 미차감:** TAA 의 Sharpe 는 원시 Sharpe 다. 팩터 엔진(5% 차감), `analysis/metrics.py`(5% 차감)와 규약이
  다르다. 2008~2026 실제 단기금리 평균은 5% 보다 훨씬 낮으므로 "5% 를 빼야 맞다"는 뜻은 아니다. 문제는 **같은 레포에서
  같은 이름의 숫자가 다른 정의를 쓴다는 것**이다. `01-results.md` 표의 Sharpe 0.83~1.03 은 팩터 엔진 README 의 Sharpe 와
  직접 비교할 수 없다. 또 TAA 의 현금(BIL)·오버레이 현금(수익 0)이 섞여 있어 원시 Sharpe 는 현금 비중이 큰 방어형 구성에
  상대적으로 유리하다.
- **DSR — rf 미차감:** A 1-1 이 팩터 쪽 호출부(`walkforward.py`)만 짚었다. TAA 의 이 호출부도 같은 함수에 원시 월수익을
  넘긴다. TAA 안에서는 Sharpe·DSR 이 둘 다 원시라 내부 일관성은 있다. 채택 관문 0.95 를 초과수익 기준으로 재면 BAA
  계열 DSR(0.976~0.997)이 내려간다. 채택이 PBO 로 이미 0개이므로 결론은 바뀌지 않는다.
- **DSR 의 `sr_var`:** 기본값 (1 + 0.5·SR²)/T 는 "한 전략의 SR 추정 분산"이다. 9개 구성의 실제 SR 분산은 `matrix` 로 바로
  잴 수 있는데 쓰지 않는다. 월 SR 이 0.18~0.30 범위면 실제 분산이 기본값보다 작아, 지금 방식이 SR₀ 를 크게 잡는
  **보수적** 방향이다(결함 아님, 기록).
- **docstring 의 실측 수치:** "MDD 가 −9.72%로 보고됐으나 실제는 −11.33%다 (Calmar 0.835 → 0.716)" — `01-results.md`
  §0·§4-6 은 −11.31%, 0.717 이라 적는다. 둘 중 하나가 갱신되지 않았다.
- 복잡도 O(T).

### 4.3 `common_window`

- 교집합을 순차로 구하고 정렬한다. 빈 dict 면 `ValueError`, `assert idx is not None` 은 타입 좁히기.
- 줄어든 행 수를 구성별로 알려 주지 않는다(규칙 §1). 교집합은 "앞쪽 워밍업 차이"와 "중간 구멍"을 구분하지 않는다.
  첫·끝 날짜 사이에서 연속인지(`len(window) == 월 수`) 검사하면 중간 구멍을 잡을 수 있다.
- 복잡도 O(Σ T log T).

### 4.4 `evaluate_all`

1. `kw = {"start", "end", "cost_bps"}` — 세 진입점에 같은 키워드로 넘긴다. `# type: ignore[arg-type]` 세 곳.
2. **디스패치 순서:** `TRANCHE` 를 먼저 검사하고 `ma_overlay=name in MA_OVERLAY` 를 함께 넘긴다. 주석이 구성 9 의
   조용한 중복(`01-results.md` §4-3)을 설명한다. 테스트 `test_dispatches_tranche_and_ma_overlay_together_when_both_apply`
   가 고정한다.
3. `defensive[name] = out.defensive_ratio` — **각 구성의 전체 실행 구간**에서 잰 값이다. 지표표의 다른 열은 공통 구간
   (218개월) 값인데 이 열만 구간이 다르다. vaa_g4 는 230개월 중 방어 비율, BAA 계열은 218(트랜치는 슬리브 평균)개월 중
   비율이다. `01-results.md` 예상 1 의 "방어 비중 `baa_agg` 55.25% vs `vaa_g4` 55.65% — 거의 같다"는 서로 다른 구간을
   비교한 것이다. 2007-07~2008-06 은 하락장 초입이라 vaa_g4 쪽 비율에 영향이 있을 수 있다. 결론("거의 같다")이 바뀌는지는
   재계산 전에는 모른다.
4. 오버레이 구성의 `defensive_ratio` 는 base 값이다 — 이평 현금 달이 방어 비율에 없다. 표의 `baa_agg` 와 `baa_agg_ma`
   방어 비율이 똑같이 0.5525 인 이유다.
5. 공통 구간 → `matrix` → 결측 검사 → `summarize`. 행 순서는 `REGISTERED` 순서다.
- 비용 `cost_bps` 하나를 9개 구성에 똑같이 적용한다(공정). 오버레이 전환 비용은 없다(A 1-12).
- 복잡도: 9 × 백테스트 비용. 트랜치 2개가 각각 4 슬리브라 실질 15회 실행.

### 4.5 `verdict`

1. 행마다 `reasons` 를 모은다.
2. `pbo > 0.5` — 9개 전부에 일괄 적용된다. 기준선까지 "PBO 초과"로 기각되는 문제는 `01-results.md` §4-4 에 기록되어
   있다(채택 결과는 같다).
3. `row["mdd"] < -0.20`, `row["dsr"] < 0.95`, `row["calmar"] <= baseline_calmar` — **NaN 이면 모든 비교가 False 라
   관문을 통과한다.** `summarize` 는 vol·MDD 가 0 이거나 관측이 10 미만이면 NaN 을 낸다(DSR 은 `t_obs < 10` 또는
   std 0 일 때 NaN). NaN 지표가 채택 쪽으로 기본값을 삼는다. `pbo` 가 NaN 이어도 같다.
4. `baseline_name` 행은 Calmar 관문을 건너뛴다(자기 자신과의 비교 회피). `scripts/run_taa.py` 는
   `baseline_name="static_60_40"` 을 넘긴다.
5. reason 문구에 `"60/40"` 이 하드코딩되어 있다 — `baseline_name` 이 다른 구성이어도 "60/40" 이라고 쓴다.
6. 반환: `adopted`(bool), `reason`(" · " 로 이은 문자열 또는 "—").
- 복잡도 O(9).

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Medium | `taa/evaluate.py::summarize` | Sharpe·DSR 이 rf 를 빼지 않는다. 팩터 엔진·`analysis/metrics.py`(5% 차감)와 같은 이름의 지표가 다른 정의다. DSR 은 A 1-1 과 같은 함수·같은 결함의 **TAA 쪽 호출부**인데 A 1-1 의 호출부 목록에 없다. 채택은 PBO 로 이미 0개라 결론은 그대로다. 규약을 정하고(rf 상수 또는 BIL 실수익 차감) 문서·결과표에 명시한다 | 신규-1 (A 1-1 계열) |
| Low | `taa/evaluate.py::evaluate_all` | `defensive` 열만 각 구성의 전체 실행 구간에서 잰 값이다(다른 열은 공통 218개월). `01-results.md` 예상 1 의 vaa_g4 대 baa_agg 방어 비중 비교가 서로 다른 구간이다. 오버레이 현금 달도 빠진다 | 신규-2 |
| Low | `taa/evaluate.py::verdict` | NaN 지표(MDD·DSR·Calmar·PBO)는 비교가 False 라 관문을 통과한다. NaN 이면 기각 사유("지표 계산 불가")를 붙여야 한다 | 신규-3 |
| Low | `taa/evaluate.py::common_window` | 교집합이 줄인 행 수를 구성별로 알리지 않고, 앞쪽 워밍업 차이와 중간 구멍을 구분하지 않는다. 뒤따르는 `matrix.isna()` 검사는 중간 구멍을 정의상 잡지 못한다(규칙 §1) | 신규-4 |
| Low | `taa/evaluate.py::summarize` | docstring 의 실측(−11.33%, Calmar 0.716)이 `01-results.md`(−11.31%, 0.717)와 다르다. 모듈 docstring 의 "230개월 대 219개월"도 결과 문서의 공통 구간 218개월과 한 달 어긋난다 | 신규-5 |
| Low | `taa/evaluate.py::verdict` | reason 문구가 `baseline_name` 과 무관하게 "60/40" 을 하드코딩한다 | 신규-6 |
| Low | `taa/evaluate.py::evaluate_all` | PBO 를 패시브 기준선에도 적용한다 | 신규 아님 — `01-results.md` §4-4 에 기록 |
| Low | `taa/evaluate.py::ADOPTION` | "바꾸지 않는다"는 상수가 가변 dict 다. PBO 문턱(0.5)이 팩터 관문 ④(0.3)와 다르다는 사실이 문서에 대비되어 있지 않다 | 신규-7 |

Critical·High 신규는 없다.

## 6. 테스트 커버리지

- `tests/taa/test_evaluate.py`
  - `TestSummarize` — CAGR·MDD·Calmar, 원금 포함 MDD(첫 달 손실), 연 12 연율화.
  - `TestVerdict` — MDD·DSR·Calmar 각각 기각, 전부 통과 시 채택, 높은 PBO 일괄 기각, `ADOPTION` 상수, 기준선 자기 비교
    제외, 제외가 다른 행에 무영향, `baseline_name=None` 기존 동작.
  - `TestCommonWindow` — 교집합, 짧은 시리즈 보존.
  - `TestEvaluateAll` — 가짜 스펙으로 공통 구간 절단, 트랜치+오버레이 동시 디스패치.
- 빈틈: Sharpe 의 rf 규약을 고정하는 테스트가 없다(팩터 쪽 `tests/factor/test_quant_math.py::TestSharpeConvention` 과
  대비). NaN 지표의 관문 통과, `defensive` 열의 구간, 중간 구멍이 교집합에서 사라지는 경로 — 테스트가 없다. DSR 호출의
  `n_trials` 가 `N_TRIALS` 와 같은지는 monkeypatch 테스트가 간접적으로만 다룬다.
