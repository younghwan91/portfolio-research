# `src/opt_portfolio/taa/signals.py` — 심층 코드 리뷰·데이터 흐름 명세

기준 커밋 `5825a3d`(브랜치 `docs/deep-file-reviews`). 코드는 실행하지 않고 읽기만으로 검토했다. 감사 ID 는
`AUDIT_MASTER.md`(2026-12-06)의 절 번호다.

## 1. 역할과 위치

- **서브시스템:** TAA. 월말 리샘플링과 두 모멘텀 신호(13612W, SMA13 비율)를 계산하는 순수 함수 모음이다.
- **이 모듈을 import 하는 곳:** `src/opt_portfolio/taa/backtest.py`(세 함수 전부), `tests/taa/test_signals.py`.
- **이 모듈이 import 하는 것:** `pandas` 만.
- **격리 규칙:** 준수한다. 레거시 VAA 의 `strategies/momentum.py` 와 같은 이름의 지표(13612W)를 따로 구현한다 —
  격리 규칙이 그렇게 요구하므로 중복 자체는 결함이 아니다. 두 구현이 같은 값을 내는지는 어디서도 대조하지 않는다.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `_MOMENTUM_TERMS` | 상수 | `((1, 12), (3, 4), (6, 2), (12, 1))` | (개월, 가중치) |
| `to_monthly` | 함수 | `(daily: DataFrame) -> DataFrame` | 일별 → 월말(`"ME"`) 마지막 유효값. 빈 달은 NaN 행 |
| `momentum_13612w` | 함수 | `(monthly: DataFrame) -> DataFrame` | 월별 입력. 출력 = 12·r1 + 4·r3 + 2·r6 + 1·r12 (단순수익률, 정규화 없음). 첫 12행 NaN. 단위는 "연율 수익률 4개의 합"(평균의 4배) |
| `sma_ratio` | 함수 | `(monthly: DataFrame, window: int = 13) -> DataFrame` | p_t / mean(p_{t−window+1..t}). 현재 월을 포함한 13개 월말가 평균. 첫 `window−1` 행 NaN |

모두 주기 월별, 연율화 계수는 13612W 가중치 안에 들어 있다(12/4/2/1). rf 는 쓰지 않는다.

## 3. 데이터 흐름

```text
daily (date × ticker)
  │ resample("ME").last()      — 월마다 열별 마지막 non-NaN
  ▼
monthly (월말 × ticker)
  ├─ for (k, w) in [(1,12),(3,4),(6,2),(12,1)]:
  │      term_k = w · (p_t / p_{t−k} − 1)        pct_change(k, fill_method=None)
  │  momentum = Σ term_k                          — 하나라도 NaN 이면 NaN
  └─ sma = p_t / rolling(window, min_periods=window).mean()
```

- **정렬:** 모든 출력은 입력 `monthly` 와 같은 인덱스·열이다.
- **행 탈락:** 없음 — NaN 으로 남긴다. 탈락은 하류 `taa/backtest.py::_run_backtest_core` 의 `dropna` 에서 일어난다.
- **결측 전파:** 월말가 하나(p_m)가 NaN 이면 13612W 는 t = m, m+1, m+3, m+6, m+12 다섯 행이 NaN 이 되고, SMA13 은 m..m+12
  열세 행이 NaN 이 된다.

## 4. 심층 리뷰

### 4.1 `to_monthly`

- `daily.resample("ME").last()` — `GroupBy.last()` 는 **열마다 그 달의 마지막 non-NaN 값**을 고른다. 월말 거래일에
  그 티커 가격이 없으면 며칠 전 가격이 "월말가"가 된다. 경고가 없다. `tests/taa/test_backtest.py` 의 주석도 이 동작을
  인정한다("월말 하루만 지워서는 결측이 재현되지 않는다"). 월 전체가 비어야만 NaN 이 된다.
  - 결과: 월말 직전 거래정지·데이터 공백은 묵은 가격으로 메워져 그 달과 다음 달 수익이 둘로 나뉘어 귀속된다. 합은
    보존되지만 월 경계가 틀린다(규칙 §1 의 "조용한" 쪽).
- 마지막 관측일이 월말이 아니면 그 반달치 가격이 "그 달 월말가"가 된다. `docs/taa/01-results.md` §5 와
  `scripts/run_taa.py` 의 경고로 문서화되어 있다(2026-08-14 종료).
- 인덱스가 `DatetimeIndex` 가 아니면 `TypeError`.
- 복잡도 O(D·N).

### 4.2 `momentum_13612w`

- 수식: `score = Σ_{(k,w)} w · pct_change(k, fill_method=None)`.
- Keller–Keuning 원식은 (12·r1 + 4·r3 + 2·r6 + r12) / 4 다. 여기는 /4 가 없다. 이 신호는 부호(`is_defensive` 의 `< 0`)와
  순위(`select_weights` 의 정렬·현금 비교)에만 쓰이므로 결과는 같다. 다만 값을 다른 시스템과 비교하거나 문턱값을
  두게 되면 4배 차이가 난다. docstring 은 "연율화 계수"라고 설명할 뿐 /4 를 뺐다는 말이 없다.
- `fill_method=None` 으로 pad 를 막는다(양호). 주석의 이유도 정확하다.
- `assert score is not None` — 타입 좁히기. `_MOMENTUM_TERMS` 가 상수라 항상 참이다.
- 상장 직후 12개월은 NaN 이다(`test_needs_twelve_months_of_history`).
- 복잡도 O(4·T·N).

### 4.3 `sma_ratio`

- 수식: `p_t / mean(p_{t−12}, …, p_t)` (window=13). Keller 의 BAA "SMA12" 모멘텀(p0 / SMA(13 points) − 1)과 같은
  정의에서 −1 을 뺀 것이다. 비교·정렬에만 쓰이므로 −1 유무는 무관하다.
- docstring "현재가 / 직전 `window` 개월 평균"은 **현재 월을 포함한** 평균이라는 점을 흐린다. "직전"은 현재 월을
  뺀 12개월로 읽힐 수 있다.
- `min_periods=window` — 창 안에 NaN 이 하나라도 있으면 NaN. 결측 월 하나가 13개월 동안 SMA 를 지운다. 하류
  `_run_backtest_core` 는 `sel` 의 NaN 을 걸러내지 않으므로(13612W 만 검사) 이 NaN 은 `select_weights` 의 정렬에서
  맨 뒤로 가거나 현금 비교에서 False 가 된다(`taa/strategy.py` 리뷰 참조).
- 가격이 0 이면 비율이 0, 평균이 0 이면 `inf`.
- 복잡도 O(T·N).

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Low | `taa/signals.py::to_monthly` | `.last()` 는 열별 마지막 유효값을 쓴다. 월말 결측이 묵은 가격으로 조용히 메워지고, 월 전체가 비어야만 NaN 이 된다(규칙 §1). 최소한 "월말 거래일에 값이 없는 (월, 티커)" 수를 경고로 남기거나 `.last()` 대신 월 마지막 거래일 행을 직접 골라 NaN 을 보존한다 | 신규-1 |
| Low | `taa/signals.py::to_monthly` | 마지막 관측일이 월말이 아니면 반달치가 한 달로 라벨된다 | 신규 아님 — `docs/taa/01-results.md` §5, `scripts/run_taa.py` 경고로 문서화 |
| Low | `taa/signals.py::momentum_13612w` | Keller 원식의 /4 정규화가 없다. 부호·순위에는 무관하지만 docstring 에 명시가 없어 값 비교·문턱 도입 시 4배 어긋난다 | 신규-2 |
| Low | `taa/signals.py::sma_ratio` | docstring 의 "직전 `window` 개월 평균"이 현재 월 포함 여부를 흐린다(실제는 포함, 13점) | 신규-3 |

Critical·High 신규는 없다.

## 6. 테스트 커버리지

- `tests/taa/test_signals.py` — `TestToMonthly::test_takes_last_observation_of_month`,
  `TestMomentum13612W`(손계산 일치, 12개월 이력 필요, 하락 시 음수, 결측 월이 0% 가 아니라 NaN 으로 전파),
  `TestSmaRatio`(정의 일치, 상승 > 1 / 하락 < 1).
- 빈틈: 월말 하루 결측이 묵은 값으로 메워지는 동작을 고정하거나 경고하는 테스트가 없다. 레거시
  `strategies/momentum.py` 의 13612W 와 값을 대조하는 테스트가 없다(격리상 의도일 수 있다). 가격 0·음수 입력 테스트가
  없다.
