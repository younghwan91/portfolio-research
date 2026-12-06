# `src/opt_portfolio/factor/research/ic.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `fix/audit-critical-high`(커밋 `11fb6e1`, main `7e11f6f` 위 감사 수정 1커밋, 이후 main `0f474bd` 로 병합 —
이 파일은 두 커밋에서 같다). 코드는 실행하지 않고 읽기만으로 검토했다. 감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적
감사)의 번호다. 수정 브랜치가 해결한 항목은 "수정됨(PR fix/audit-critical-high)"으로 적는다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진의 연구(`research/`) 층. 팩터 예측력 진단의 기초 수식 — 순방향 수익률, 날짜별 Spearman Rank IC,
  IC 요약(평균·IR·겹침 보정 t), IC 감쇠 — 을 담는다. `05-math-spec.md` §1(체결 규약)·§2(팩터 검증)의 구현이다.
- **누가 import 하는가** (`grep -rn "research.ic import" src scripts tests`):
  - `factor/pipeline.py` — `forward_returns_at`(`_forward_returns`, 수정 브랜치), `rank_ic`(`regime_scores`). 둘 다 함수 안 지연 import.
  - `factor/research/selection.py` — `rank_ic`(`select_factors`, `select_factors_residual`).
  - `factor/research/regime.py` — `rank_ic`.
  - `factor/research/quantiles.py` — `MIN_CROSS_SECTION`.
  - `factor/cli.py` — `forward_returns`, `rank_ic`, `summarize_ic`(`cmd_validate`, `cmd_report`).
  - `scripts/factor_lab.py`(`forward_returns`, `rank_ic`, `summarize_ic`), `scripts/regime_ic.py`(`forward_returns`).
  - 테스트: `tests/factor/test_quant_math.py::TestIC`, `tests/factor/test_audit_fix_perf_equivalence.py::TestForwardReturnsAt`.
- **무엇을 import 하는가**: `dataclasses`, `numpy`, `pandas`. 팩터 엔진의 다른 모듈에 의존하지 않는 잎(leaf) 모듈이다.
- **import 시점 부수효과**: `MIN_CROSS_SECTION = 20` 상수뿐이다.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `MIN_CROSS_SECTION` | 상수 | `int = 20` | 날짜별 IC 를 내는 최소 동시 관측 종목 수. 미만이면 그 날 NaN. `quantiles.py` 도 같은 값을 쓴다 |
| `forward_returns` | 함수 | `(close: DataFrame, horizon: int) -> DataFrame` | 입력 (거래일 × 종목) 수정종가. 출력 같은 모양. `fwd[t] = close[t+1+h] / close[t+1] − 1` — 위치(행) 기준 shift. 마지막 `1+h` 행은 NaN. 진입·청산가 중 하나가 NaN 이면 NaN, 진입가 0 이면 ±inf 또는 NaN(0/0) |
| `forward_returns_at` | 함수(수정 브랜치 추가) | `(close, dates: DatetimeIndex, horizon) -> DataFrame` | `forward_returns(close, horizon).reindex(dates)` 와 **비트 동일**. 출력 (dates × 종목). 인덱스가 유일하고 전 열 float64 이며 dates 가 전부 인덱스 안이면 dates 행만 위치로 계산, 아니면 정의대로 계산 |
| `_rows_at` | 내부 함수 | `(close, positions: ndarray) -> ndarray` | 위치 행의 float64 값, 범위 밖 위치는 NaN 행 |
| `rank_ic` | 함수 | `(scores: DataFrame, fwd: DataFrame) -> Series` | 두 패널을 inner 정렬하고, 날짜마다 **두 쪽 모두 관측된 종목만**으로 평균 순위를 다시 매겨 Pearson(순위) = Spearman ρ. 동시 관측 < 20 이거나 순위 분산 0 이면 NaN. 출력 인덱스 = 두 패널의 공통 날짜 |
| `ICSummary` | frozen dataclass | `(mean, std, ir, t_stat, hit_rate, n_obs)` | `is_significant(threshold=2.0)` → `\|t\| ≥ threshold`(테스트 전용, 감사 D-3) |
| `summarize_ic` | 함수 | `(ic: Series, horizon: int = 21) -> ICSummary` | NaN 제외 n < 2 면 전부 NaN(`n_obs=n`). `t = mean/std · √max(n/h, 2)`, `ir = mean/std`(std = 표본표준편차, ddof=1). **`horizon` 은 "관측 간 겹침 배수"다** — 일별 IC 면 보유기간, 월간 샘플이면 1 |
| `ic_decay` | 함수 | `(scores, close, horizons=(5,10,21,63,126)) -> Series` | 보유기간별 평균 IC. 참조 0(감사 D-2) |

## 3. 데이터 흐름

```text
close (D × N, 수정종가)                      scores (D_sig × N, 신호일 그리드 팩터 패널)
  │
  ├─ forward_returns(close, h)               entry = close.shift(−1), exit = close.shift(−1−h)
  │     → D × N 세 장 (entry, exit, 결과)      fwd = exit / entry − 1
  │     → .reindex(dates)                     D_sig × N        (cli.cmd_validate·cmd_report, scripts)
  │
  └─ forward_returns_at(close, dates, h)     pos = index.get_indexer(dates)
        → _rows_at(pos+1), _rows_at(pos+1+h)  D_sig × N 두 장(ndarray)
        → exit / entry − 1                    D_sig × N        (pipeline._forward_returns, 캐시)
                │
rank_ic(scores, fwd)
  scores, fwd = align(inner)                 공통 날짜 × 공통 종목
  valid = scores.notna() & fwd.notna()
  x = rank(scores.where(valid), axis=1)      평균 순위, 날짜별
  y = rank(fwd.where(valid), axis=1)
  ρ_t = Σ(x−x̄)(y−ȳ) / √(Σ(x−x̄)² Σ(y−ȳ)²)   valid 수 < 20 → NaN
                │
summarize_ic(ρ, horizon)                     mean, std, IR, t(겹침 보정), hit rate
  └─ 소비자: cli 검증표, selection(평균 IC 순위), regime(레짐별 평균 IC)
```

- **체결 규약**: t 신호 → t+1 진입 → t+1+h 청산. 엔진(t 신호, t+1 체결)과 같다(`05-math-spec.md` §1). 신호일 종가는 수익률에
  들어가지 않는다(`tests/factor/test_quant_math.py::TestIC::test_forward_return_excludes_signal_day`).
- **look-ahead**: `forward_returns` 는 정의상 미래 가격이다. 이것을 쓰는 쪽(선택·레짐)이 "IC 행 t 는 t+1+h 가 지나야 확정"이라는
  지연을 두어야 한다 — `selection.py` 의 `DEFAULT_LAG=2`, `pipeline.regime_scores` 의 `lag`. 두 지연 모두 신호 그리드 = 월을
  전제한다(`pipeline.py` 리뷰 §5).
- **행이 빠지는 곳**: `rank_ic` 는 한쪽이라도 NaN 인 종목을 빼고, 날짜별 동시 관측 < 20 이면 그 날을 NaN 으로 만든다.
  `summarize_ic` 는 NaN 날짜를 `dropna` 로 버린다. **보유 기간 안에 상장폐지된 종목은 청산가가 NaN 이라 fwd 가 NaN 이 되고
  IC 에서 빠진다**(§5 신규). 어느 것도 로그가 없다.

## 4. 심층 리뷰

### 4.1 `forward_returns`

- `entry = close.shift(-1)`, `exit_ = close.shift(-1 - horizon)`, `exit_ / entry - 1.0`.
- shift 는 **행 위치** 기준이다. 인덱스가 거래일 캘린더면 h 거래일이다. 종목별 가격 공백(NaN)을 건너뛰지 않는다 — t+1 이 공백이면
  그 신호일의 fwd 는 NaN 이다.
- 0 가격: 진입가 0 이면 x/0 = ±inf, 0/0 = NaN. `rank_ic` 의 `notna` 는 inf 를 관측으로 친다 — inf 는 순위 최상·최하로 들어간다.
  Sharadar 수정종가에 0 은 드물다.
- **상장폐지**: 폐지 후 가격은 NaN 이 된다. 보유 창 안에서 폐지되면 `exit_` 가 NaN → fwd NaN → IC·분위 분석에서 제외된다.
  폐지 직전 마지막 관측가 대비 손실도, 폐지 자체의 손실(델리스팅 수익)도 반영되지 않는다. 폐지 종목은 직전에 크게 하락한 경우가
  많아, 부실·저가 노출이 큰 팩터일수록 IC 가 낙관 쪽으로 기울 수 있다(CLAUDE.md §1-b, 방향은 팩터마다 다름).
- 메모리: D × N float64 세 장(풀 폭 장당 ≈1.25GB). 신호일만 필요하면 `forward_returns_at` 를 써야 한다.

### 4.2 `forward_returns_at`(B-4 수정됨)

단계:
1. 인덱스가 유일하지 않거나 float64 가 아닌 열이 있으면 정의대로 `forward_returns(...).reindex(dates)`. 중복 인덱스에서는
   `get_indexer` 가 `InvalidIndexError` 를 내고 `reindex` 도 실패하므로 같은 실패를 낸다. 정수·object 열은 shift 가 dtype 을 float 로
   승격하는 방식이 다를 수 있어 흉내 내지 않는다.
2. `pos = close.index.get_indexer(dates)` — 캘린더 밖 날짜(−1)가 하나라도 있으면 정의대로 계산(reindex 는 NaN 행을 넣는다).
3. `entry = _rows_at(close, pos + 1)`, `exit_ = _rows_at(close, pos + 1 + horizon)` — 범위 밖 위치는 NaN 행.
4. `np.errstate(divide, invalid 무시)` 아래 `exit_ / entry − 1.0`, `DataFrame(fwd, index=dates, columns=close.columns)`.

동일성 논증:
- shift(−k) 의 행 r 값 = 원래 행 r+k 값(범위 밖 NaN). 위치 인덱싱과 정의가 같다.
- IEEE 754 나눗셈·뺄셈은 정확히 반올림되므로 numpy 직접 연산과 pandas 연산(numpy 또는 numexpr 경유)이 같은 비트를 낸다.
  0/0 → NaN, x/0 → ±inf 도 같다(pandas 는 프레임 나눗셈에서 inf 를 NaN 으로 바꾸지 않는다).
- 인덱스가 정렬돼 있지 않아도 shift 와 위치 인덱싱이 둘 다 행 순서를 따르므로 같다.
- `tests/factor/test_audit_fix_perf_equivalence.py::TestForwardReturnsAt` 가 결측 하루·0 가격·상장폐지 꼬리·연속 0 을 넣고
  `horizon` 여러 값에서 `check_exact=True` 로 비교한다. 폴백 경로(캘린더 밖 날짜, 비 float64)도 검사한다.

메모리·복잡도: D_sig × N 두 장(ndarray) + 결과 1장. `close.iloc[positions]` 는 행 선택 복사(D_sig × N). 풀 폭에서 ≈3.7GB 일시
피크가 ≈180MB 로 준다(감사 B-4 추정).

엣지 케이스:
- `horizon` 이 음수면 정의 쪽 shift 가 양수가 되어 과거 가격이 된다. `_rows_at` 의 `positions ≥ 0` 검사가 정의와 같은 NaN 을 만든다
  — 의미는 없지만 동일하다.
- `dates` 가 비면 0 행 프레임.

### 4.3 `_rows_at`

- `out = full((len(positions), N), NaN)`, `ok = 0 ≤ positions < n_rows`, `out[ok] = close.iloc[positions[ok]].to_numpy(float64)`.
- `close` 가 블록이 여러 개인 프레임이면 `to_numpy` 가 통합 복사를 한다(행 선택 후라 D_sig × N 크기).

### 4.4 `rank_ic`

단계:
1. `scores.align(fwd, join="inner")` — 공통 날짜·종목만. 신호일 그리드 패널과 일별 fwd 를 넣으면 신호일 행만 남는다
   (`ic_decay` 가 그렇게 쓴다).
2. `valid = scores.notna() & fwd.notna()`.
3. `x = scores.where(valid).rank(axis=1)`, `y = fwd.where(valid).rank(axis=1)` — 평균 순위(동률 평균). 동시 관측 종목만 순위를
   매기므로 한쪽만 NaN 인 종목이 순위를 왜곡하지 않는다.
4. 행 평균을 빼고 공분산 `Σ xm·ym`, 분모 `√(Σxm² · Σym²)` — NaN 은 합에서 건너뛴다(pandas `sum` 기본 `skipna`).
5. `ic = cov / den.where(den > 0)` — 순위 분산 0(전 종목 동률)이면 NaN.
6. `ic.where(valid.sum(axis=1) ≥ 20)`.

수학: 동률 평균 순위의 Pearson 상관 = 동률 보정 Spearman ρ. `−1 ≤ ρ ≤ 1`.

엣지 케이스:
- fwd 에 ±inf 가 있으면 `notna` 가 참이라 순위에 들어간다 — 극단 순위 하나라 Spearman 에는 영향이 작다.
- 동시 관측이 정확히 20 이면 값을 낸다.

메모리·복잡도: 공통 모양의 프레임 6~8장(`where` 두 장, `rank` 두 장, `xm`·`ym`·곱·제곱). 신호일 그리드면 장당 ≈60MB(풀 폭).
`rank(axis=1)` 은 O(행 · N log N). `selection.select_factors_residual` 은 후보·폴드마다 이 함수를 다시 부른다.

### 4.5 `ICSummary` / `ICSummary.is_significant`

- `n < 2` 이면 `ICSummary(nan, nan, nan, nan, nan, n)` — `hit_rate` 는 float 필드라 NaN 으로 둔다.
- `is_significant` 는 테스트에서만 쓰인다(감사 D-3). `cli.cmd_validate` 는 t 를 표로만 보여 준다.

### 4.6 `summarize_ic`

1. `clean = ic.dropna()`, `n = len(clean)`. `n < 2` → 전부 NaN.
2. `mean`, `std(ddof=1)`.
3. `n_eff = max(n / max(horizon, 1), 2.0)`, `t = mean / std · √n_eff`(std > 0), `ir = mean / std`.
4. `hit_rate = mean(clean > 0)`.

수학: 일별 IC 를 h일 보유로 계산하면 인접 IC 가 h−1 일을 공유해 자기상관이 생긴다. 유효 표본을 n/h 로 줄이는 것은 겹침 블록 수에
해당하는 보수적 근사다(Newey-West HAC 와 같은 정밀 보정이 아니다). `05-math-spec.md` §2 가 이 규약을 적는다.

엣지 케이스·함정:
- **기본값 `horizon=21` 은 일별 IC 를 전제한다.** 월간 샘플(겹침 없음)에서는 `horizon=1` 을 넘겨야 한다. `cli.cmd_validate`·
  `cmd_report` 는 `horizon=1` 을 넘긴다(주석 "월간 샘플 — 겹침 없음"). `scripts/factor_lab.py::evaluate` 는 월간 그리드에 `horizon=21`
  을 넘겨 t 가 √21 ≈ 4.6배 작게 나온다 — 그 스크립트는 `ic_ir` 만 출력하고 승격 판정은 분위 스프레드 t 로 하므로 현재 결론에는
  영향이 없다(§5 Low).
- `n_eff` 하한 2 — 관측이 매우 적어도 √2 배는 준다.
- `std == 0`(상수 IC) → t·IR NaN.

### 4.7 `ic_decay`

- 보유기간마다 `forward_returns(close, h)` 로 **D × N 세 장**을 만들고 `rank_ic(scores, fwd)` 평균을 낸다. 신호일 그리드 `scores` 를
  넣으면 fwd 의 95% 행은 버려진다. `forward_returns_at` 로 바꾸면 같은 값으로 메모리를 줄일 수 있다.
- 참조 0 이다(감사 D-2). 쓰지 않을 거면 지우고, 쓸 거면 `forward_returns_at` 로 바꾼다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| High | `factor/research/ic.py::forward_returns_at` · `_rows_at` | 폴드마다 D × N 순방향 수익 세 장을 만들고 신호일 행만 남겼다. 신호일 행만 위치로 계산하는 함수를 추가(정의와 비트 동일, 폴백 포함) | B-4 — 수정됨(PR fix/audit-critical-high) |
| Medium | `factor/research/ic.py::forward_returns` · `rank_ic` | 보유 창 안에서 상장폐지된 종목은 청산가 NaN → fwd NaN → IC·분위에서 빠진다. 폐지 손실(마지막 관측가 대비, 델리스팅 수익)이 예측력 측정에 들어가지 않는다. 부실 노출 팩터의 IC 가 낙관 쪽으로 기울 수 있고(CLAUDE.md §1-b), 빠진 종목 수가 로그되지 않는다 | 신규 |
| Low | `factor/research/ic.py::ic_decay` | 참조 0. 남긴다면 보유기간마다 D × N 세 장을 만드는 `forward_returns` 대신 `forward_returns_at` 를 써야 한다 | B D-2 — 미수정 |
| Low | `factor/research/ic.py::ICSummary.is_significant` | 테스트에서만 쓰인다 | B D-3 — 미수정 |
| Low | `factor/research/ic.py::summarize_ic` | 기본 `horizon=21` 이 "일별 IC" 전제다. 월간 샘플에서 기본값이나 21 을 넘기면 t 가 √21 배 작아진다(`scripts/factor_lab.py::evaluate` 가 그렇게 부른다 — 출력은 IR 만 써서 현재 무영향). 그리드에서 겹침을 계산하거나 인자를 필수로 바꾸는 편이 안전하다 | 신규 |
| Low | `factor/research/ic.py::forward_returns` · `rank_ic` | 진입가 0 이면 fwd 가 ±inf 가 되고 `notna` 를 통과해 순위에 들어간다. 0 가격은 드물지만 inf 를 NaN 으로 다루는 편이 `_safe_div`(DSL) 규약과 맞다 | 신규 |

## 6. 테스트 커버리지

| 테스트 | 덮는 것 |
|---|---|
| `tests/factor/test_quant_math.py::TestIC::test_perfect_factor_has_ic_one` | 완전 예측 팩터의 IC = 1 |
| `tests/factor/test_quant_math.py::TestIC::test_noise_factor_has_ic_near_zero` | 잡음 팩터 IC ≈ 0, `summarize_ic(horizon=5)` 의 비유의 |
| `tests/factor/test_quant_math.py::TestIC::test_forward_return_excludes_signal_day` | t+1 진입 규약 |
| `tests/factor/test_audit_fix_perf_equivalence.py::TestForwardReturnsAt` | `forward_returns_at` 동일성(여러 horizon, 결측·0·폐지·연속 0 실제 발생 확인, 전 캘린더, 캘린더 밖 폴백, 비 float64 폴백, 파이프라인 캐시) |

공백:
- `rank_ic` 의 `MIN_CROSS_SECTION` 경계(19 vs 20), 전 종목 동률(분모 0), inf 포함 행을 다루는 테스트가 없다.
- `summarize_ic` 의 `n < 2`, `std == 0`, `n_eff` 하한 2 를 고정하는 테스트가 없다.
- 상장폐지 종목이 IC 에서 빠지는 동작(신규 지적)을 드러내는 테스트가 없다.
- `ic_decay` 테스트가 없다(참조도 0).
