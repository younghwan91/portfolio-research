# `src/opt_portfolio/taa/registry.py` — 심층 코드 리뷰·데이터 흐름 명세

기준 커밋 `5825a3d`(브랜치 `docs/deep-file-reviews`). 코드는 실행하지 않고 읽기만으로 검토했다. 감사 ID 는
`AUDIT_MASTER.md`(2026-12-06)의 절 번호다.

## 1. 역할과 위치

- **서브시스템:** TAA. 사전등록 9개 구성의 단일 목록이다. 이 목록의 길이가 DSR 의 `n_trials` 이고, 행렬의 열이
  PBO 의 구성 수다.
- **이 모듈을 import 하는 곳:**
  - `src/opt_portfolio/taa/evaluate.py` — `MA_OVERLAY`·`N_TRIALS`·`REGISTERED`·`TRANCHE`
  - `scripts/run_taa.py` — `REGISTERED`(티커 목록 수집)
  - `tests/taa/test_registry.py`
- **이 모듈이 import 하는 것:** `taa.strategy.StrategySpec` 만.
- **격리 규칙:** 준수한다.

## 2. 공개 API

| 심볼 | 종류 | 값·시그니처 | 계약 |
|---|---|---|---|
| `REGISTERED` | `dict[str, StrategySpec]` | 9개: `spy`, `static_60_40`, `vaa_g4`, `baa_agg`, `baa_bal`, `baa_agg_ma`, `baa_bal_ma`, `baa_bal_tranche`, `baa_bal_ma_tranche` | 삽입 순서가 `evaluate_all` 의 출력 행 순서다. "늘리지 않는다"(docstring) |
| `MA_OVERLAY` | `frozenset[str]` | `baa_agg_ma`, `baa_bal_ma`, `baa_bal_ma_tranche` | 200일 이평 오버레이 대상 |
| `TRANCHE` | `frozenset[str]` | `baa_bal_tranche`, `baa_bal_ma_tranche` | 트랜치 대상. `baa_bal_ma_tranche` 는 두 집합 모두에 속한다 |
| `N_TRIALS` | `int` | `len(REGISTERED)` = 9 | `deflated_sharpe_ratio` 의 `n_trials` |
| `_BAA_CANARY` | 튜플 | `SPY, EFA, EEM, AGG` | BAA·VAA 공통 카나리아 |
| `_BAA_DEFENSIVE` | 튜플 | `TIP, DBC, BIL, IEF, TLT, LQD, AGG` | BAA 방어 풀(Keller 원식의 BND 자리에 AGG) |
| `_BAA_BAL_OFFENSIVE` | 튜플 | `SPY, QQQ, IWM, VGK, EWJ, EEM, VNQ, DBC, GLD, TLT, HYG, LQD` | BAA-G12 공격 풀(VWO 자리에 EEM) |
| `_spy`·`_static_60_40`·`_vaa_g4`·`_baa` | 팩토리 | `() -> StrategySpec`, `_baa(name, offensive, top_off, top_def)` | 스펙 생성 |

## 3. 데이터 흐름

입력 데이터가 없는 선언 모듈이다. 흐름은 소비 쪽에 있다.

```text
REGISTERED ──▶ scripts/run_taa.py: ∪ spec.tickers() → load_prices(18종목)
           └─▶ taa/evaluate.py::evaluate_all
                 name ∈ TRANCHE    → run_with_tranches(ma_overlay = name ∈ MA_OVERLAY)
                 name ∈ MA_OVERLAY → run_with_ma_overlay
                 그 밖             → run_backtest
N_TRIALS ─────▶ taa/evaluate.py::summarize → deflated_sharpe_ratio(n_trials=9)
```

티커 합집합(18): AGG, BIL, DBC, EEM, EFA, EWJ, GLD, HYG, IEF, IWM, LQD, QQQ, SHY, SPY, TIP, TLT, VGK, VNQ.
`01-results.md` 실행 로그의 "18종목"과 일치한다.

## 4. 심층 리뷰

### 4.1 기준선 팩토리 `_spy`·`_static_60_40`

- 카나리아·풀이 비고 `top_n_*=0`, `static_weights` 만 있다. `select_weights` 가 첫 줄에서 정적 비중을 돌려주므로
  `top_n=0` 의 0 나눗셈 경로에 닿지 않는다.
- `static_60_40` 은 SPY 60 / IEF 40. 월간 드리프트 복원 비용이 0 으로 계산된다(`taa/backtest.py` 리뷰 신규-5).

### 4.2 `_vaa_g4`

- 카나리아 = 공격 = `SPY, EFA, EEM, AGG`, 방어 `LQD, IEF, SHY`, 각 상위 1, `selection="13612w"`, 현금 없음.
  Keller(2017) VAA-G4 와 같다. 주석 "경보기와 투자 대상이 같다 — 이것이 VAA 의 병이다"는 설계 가설이고,
  `01-results.md` 예상 1 은 "방어 빈도는 BAA 와 거의 같았다(55.65% vs 55.25%)"고 결론지었다 — 이 비교의 구간 문제는
  `taa/evaluate.py` 리뷰 신규-2 를 본다.

### 4.3 `_baa`·`_BAA_AGG`·`_BAA_BAL`

- `baa_agg`: 공격 `QQQ, EEM, EFA, AGG` 상위 1, 방어 상위 3. Keller(2022) BAA-G4(QQQ, VWO, VEA, BND)의 대용 ETF 판이다.
- `baa_bal`: 공격 12종 상위 6, 방어 상위 3. BAA-G12 와 같다.
- 대용 ETF(EEM↔VWO, EFA↔VEA, AGG↔BND)는 상장일이 더 이르다는 이유로 보이지만 근거가 모듈에 적혀 있지 않다.
  논문 수치와 비교할 때 알아야 하는 정보다.
- 변형 4개(`*_ma`, `*_tranche`)는 기본 스펙과 이름만 다른 새 객체다. `_BAA_AGG` 는 `baa_agg` 에만 쓰이고
  `baa_agg_ma` 는 같은 인자로 다시 만든다 — 일관성은 테스트가 아니라 코드 복사로 유지된다. 이름이 다른 이유는
  `BacktestOutput.returns.name` 이 스펙 이름을 쓰기 때문이다.

### 4.4 `MA_OVERLAY`·`TRANCHE`

- 실행 방식은 스펙이 아니라 이름 집합으로 정한다. 스펙 자체에는 "오버레이/트랜치" 정보가 없어서 스펙만 보고는
  구성을 재현할 수 없다. `evaluate_all` 의 디스패치 순서(TRANCHE 먼저)가 `baa_bal_ma_tranche` 를 맞게 처리한다
  (`01-results.md` §4-3 의 수정). 이 결합 규칙이 레지스트리가 아니라 `evaluate.py` 에 있다는 점이 그 결함을 낳은
  구조다.
- 두 집합의 원소가 `REGISTERED` 키인지는 `test_variant_flags_reference_registered_names` 가 검사한다.

### 4.5 `N_TRIALS`

- `len(REGISTERED)` 로 유도되어 수동 불일치를 막는다(테스트 `test_n_trials_stays_coupled_to_registry_count`).
- **9 에 패시브 기준선 2개가 들어 있다.** DSR 관점에서 `spy`·`static_60_40` 은 탐색의 산물이 아닌데도 n=9 로 디플레이트
  된다. `01-results.md` §4-4 는 같은 문제를 PBO 에 대해서만 기록했다. 반대로 BAA 계열에 대해 9 는 "실제 탐색"을
  과소평가할 수 있다 — BAA 논문 자체가 여러 변형 중 고른 결과라는 이전 탐색은 정산되지 않는다(문서 범위 밖).
- 모듈 docstring 이 가리키는 `07-experiment-log.md` §6 은 "알려진 한계" 절로 존재한다(참조 유효).

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Low | `taa/registry.py::N_TRIALS` | 패시브 기준선 2개가 DSR 시도 수에 들어간다. 기준선의 DSR 도 n=9 로 디플레이트된다. PBO 쪽 같은 문제는 `01-results.md` §4-4 에 있지만 DSR 쪽은 기록이 없다 | 신규-1 |
| Low | `taa/registry.py::_baa` | 원 논문의 VWO·VEA·BND 대신 EEM·EFA·AGG 를 쓰는 근거(상장일)가 모듈·결과 문서에 없다. 논문 수치와 비교할 때 필요한 정보다 | 신규-2 |
| Low | `taa/registry.py::MA_OVERLAY` | 오버레이·트랜치 여부가 스펙이 아니라 이름 집합에 있고, 결합 규칙은 `evaluate.py` 의 `if` 순서에 있다. 구성 9 가 구성 8 의 복제본이 되었던 결함(`01-results.md` §4-3)의 구조적 원인이 남아 있다. 스펙에 `ma_overlay`·`n_tranches` 필드를 두면 디스패치가 사라진다 | 신규-3 |

Critical·High 신규는 없다.

## 6. 테스트 커버리지

- `tests/taa/test_registry.py::TestRegistry` — 정확히 9개, `N_TRIALS` 결합, VAA 13612W·BAA SMA13 선택, VAA 카나리아 =
  공격, BAA 카나리아 ≠ 공격, BAA 만 현금 dual momentum, BAA-bal 6/3 보유, 변형 플래그가 등록 이름 참조, 정적 기준선에
  신호 없음.
- 빈틈: 변형 스펙이 기본 스펙과 이름 외에 같은지(예: `baa_agg_ma` 와 `baa_agg` 의 풀·보유 수 동일) 검사하지 않는다.
  티커 합집합이 18개인지 고정하는 테스트가 없다.
