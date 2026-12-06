# `src/opt_portfolio/taa/strategy.py` — 심층 코드 리뷰·데이터 흐름 명세

기준 커밋 `5825a3d`(브랜치 `docs/deep-file-reviews`). 코드는 실행하지 않고 읽기만으로 검토했다. 감사 ID 는
`AUDIT_MASTER.md`(2026-12-06)의 절 번호다.

## 1. 역할과 위치

- **서브시스템:** TAA. 전략을 데이터(`StrategySpec`)로 선언하고, 한 시점의 방어 여부(`is_defensive`)와 목표
  비중(`select_weights`)을 계산한다. VAA·BAA·정적 배분이 같은 엔진을 타게 하는 핵심이다.
- **이 모듈을 import 하는 곳:**
  - `src/opt_portfolio/taa/backtest.py` — `StrategySpec`·`is_defensive`·`select_weights`
  - `src/opt_portfolio/taa/registry.py` — `StrategySpec`
  - `tests/taa/test_strategy.py`, `tests/taa/test_backtest.py`, `tests/taa/test_variants.py`
- **이 모듈이 import 하는 것:** `dataclasses.dataclass`, `pandas`.
- **격리 규칙:** 준수한다.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `StrategySpec` | frozen dataclass | `name, canary, offensive, defensive, top_n_offensive, top_n_defensive, selection="sma13", cash_ticker=None, static_weights=None` | 전략 하나의 완전한 선언. `selection` 은 `"13612w"` 또는 그 밖(전부 `"sma13"` 취급) |
| `StrategySpec.tickers` | 메서드 | `() -> list[str]` | 카나리아·공격·방어·현금·정적 비중 티커의 정렬된 합집합 |
| `is_defensive` | 함수 | `(spec, mom: DataFrame, date: Timestamp) -> bool` | 카나리아 13612W 중 하나라도 < 0 이면 True(breadth B=1). 카나리아가 없으면 False |
| `select_weights` | 함수 | `(spec, mom, sel, date) -> dict[str, float]` | `date` 월말의 목표 비중, 합 1.0. 동일가중, 현금 대체분은 합산 |

입력 `mom`·`sel` 은 월말 × 티커 프레임(`taa/signals.py`), `date` 는 월말 라벨이다. 연율화·rf 는 없다.

## 3. 데이터 흐름

```text
select_weights(spec, mom, sel, date)
  static_weights 있음 → dict(static_weights) 그대로 (신호 무시)
  metric = mom if selection == "13612w" else sel
  defensive = is_defensive(spec, mom, date)         ← 판정은 항상 13612W
  pool = defensive ? spec.defensive : spec.offensive
  top_n = defensive ? top_n_defensive : top_n_offensive
  ranked = metric.loc[date, pool].sort_values(desc)  ← NaN 은 맨 뒤
  picks = ranked.index[:top_n]
  defensive & cash_ticker:
      picks = [t if metric[t] > metric[cash] else cash for t in picks]   ← NaN 비교는 False → 현금
  w = 1/len(picks); 같은 티커(현금)는 합산
```

- 행 탈락은 없다. `date` 한 줄만 읽는다.
- NaN 처리: `mom` 의 NaN 은 하류 `_run_backtest_core` 가 `usable` 에서 미리 거른다. `sel` 의 NaN 은 거르지 않는다.

## 4. 심층 리뷰

### 4.1 `StrategySpec`

- `frozen=True` 지만 `static_weights: dict | None` 가 가변이다. frozen dataclass 는 `eq=True` 와 함께 모든 필드로
  `__hash__` 를 만들므로, `static_weights` 가 있는 스펙에 `hash()` 를 부르면 `TypeError: unhashable type: 'dict'` 다.
  지금은 스펙을 dict 키나 set 원소로 쓰는 곳이 없다(`REGISTERED` 는 이름을 키로 쓴다). `select_weights` 가
  `dict(spec.static_weights)` 로 복사해 내보내므로 반환값 변경이 스펙을 오염시키지는 않는다. 하지만
  `REGISTERED["spy"].static_weights["SPY"] = 0.5` 같은 변경은 막지 못한다.
- `selection` 은 문자열 자유 입력이다. `"13612w"` 가 아닌 모든 값이 SMA13 으로 처리된다 — 오타(`"13612W"`)가 조용히
  다른 지표를 고른다. `Literal["13612w", "sma13"]` 이나 `__post_init__` 검증이 없다.
- `top_n_*` 와 풀 크기의 관계를 검증하지 않는다(§4.3 의 0 나눗셈).
- docstring 의 설계 근거(카나리아 분리)는 `docs/taa/01-results.md` 예상 1 결과("오발 빈도는 안 바뀌고 오발 시 덜
  잃는다")와 일치한다.

### 4.2 `StrategySpec.tickers`

- 집합 합집합 후 정렬. `cash_ticker` 는 truthy 일 때만 추가(빈 문자열 무시). 복잡도 O(K log K).
- 하류 `_run_backtest_core` 가 이 목록 **전부**의 13612W 가 정의된 달만 평가한다 — 보유하지 않는 방어 자산 하나의
  결측이 그 달을 지운다(`taa/backtest.py` 리뷰 신규-1).

### 4.3 `is_defensive`

- `scores = mom.loc[date, list(spec.canary)]`; `(scores < 0).any()`. NaN 은 `< 0` 이 False 라 "공격"으로 읽힌다. 현재
  호출 경로에서는 `usable` 이 카나리아 NaN 달을 먼저 지우므로 도달하지 않는다. 다른 호출자가 생기면 NaN 이 조용히
  공격 신호가 된다.
- 경계: 모멘텀이 정확히 0 이면 공격(엄격 부등호). Keller 원식(음수면 방어)과 같다.
- 복잡도 O(C).

### 4.4 `select_weights`

1. 정적 비중이면 복사해 반환 — 신호·날짜를 보지 않는다. 합이 1 인지 검증하지 않는다(정적 비중 합이 0.9 여도 통과,
   남는 0.1 은 수익 0 인 현금처럼 행동하고 회전·비용 계산에서도 빠진다).
2. `metric` 선택: VAA(`"13612w"`)는 공격·방어 모두 13612W 로 순위를 매긴다. BAA(`"sma13"`)는 SMA13 비율로 매긴다.
   카나리아 판정은 두 경우 모두 13612W 다(BAA 원식과 같다: "경보는 빠르게, 선택은 느리게").
3. `ranked = metric.loc[date, pool].sort_values(ascending=False)` — 기본 `kind="quicksort"` 는 안정 정렬이 아니다.
   동점 자산의 순서는 구현 세부에 달려 있다. 월말 비율이 정확히 같을 가능성은 낮아 실무 영향은 작다.
4. `picks = list(ranked.index[:top_n])`. `sel` 에 NaN 이 있으면(롤링 창 안의 결측) 그 자산은 맨 뒤로 간다.
   `top_n` 이 유효 자산 수보다 크면 **NaN 신호 자산이 선택된다.** 그 자산의 `fwd` 가 유한하면 예외 없이 보유된다.
5. **dual momentum(BAA):** 방어 국면에서 `metric[t] > metric[cash]` 가 아니면 현금으로 대체한다. 동점은 현금(테스트
   `test_cash_tie_boundary_replaces_defensive_asset`). 현금 자체(BIL)도 방어 풀에 있으므로 BIL 이 순위로 직접 뽑히면
   `BIL > BIL` 이 False 라 BIL 로 "대체"된다 — 같은 결과라 무해하다. `metric[t]` 가 NaN 이면 False → 현금.
   BIL 의 신호가 NaN 이면 모든 비교가 False → 전액 현금(BIL) — 그러나 BIL 은 `tickers()` 에 들어 있어 13612W NaN
   달은 미리 걸러지고, SMA13 NaN 만 이 경로로 온다.
6. **가중:** `weight = 1.0 / len(picks)`. `picks` 가 비면 `ZeroDivisionError`. 정적 스펙이 아닌데 `top_n_*` 가 0 이거나
   풀이 비면 발생한다. 현재 등록된 스펙에서는 생기지 않는다.
7. 같은 티커(현금 대체)는 합산 — `test_multi_pick_collapse_to_same_cash`.

공격 국면에서는 dual momentum 을 적용하지 않는다 — BAA 원식과 같다(공격 자산은 카나리아가 통과시켰으므로).

복잡도: O(P log P), P = 풀 크기(≤ 12).

### 4.5 원 논문 규칙과의 대조

| 규칙 | 원식(Keller) | 이 구현 | 일치 |
|---|---|---|---|
| 카나리아 판정 | 13612W, 하나라도 < 0 이면 방어(B=1) | `is_defensive` | 예 |
| VAA 선택 | 공격·방어 모두 13612W 최고 1개 | `selection="13612w"`, top 1 | 예 |
| BAA 선택 | SMA12 상대 모멘텀(p0 / 13점 평균) | `sma_ratio(window=13)` | 예 |
| BAA 방어 | 상위 3, BIL 보다 못하면 BIL 로 대체 | dual momentum 분기 | 예 |
| 동일가중 | 예 | `1/len(picks)` | 예 |

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Low | `taa/strategy.py::select_weights` | SMA13(`sel`) NaN 을 거르지 않는다. NaN 자산은 정렬 맨 뒤로 가지만 `top_n` 이 유효 자산 수보다 크면 선택되고, 현금 비교에서는 조용히 현금으로 바뀐다. 하류는 `mom` NaN 만 거른다 | 신규-1 |
| Low | `taa/strategy.py::select_weights` | `picks` 가 비면(`top_n=0` 또는 빈 풀인 비정적 스펙) `ZeroDivisionError`. 정적 비중 합이 1 이 아닌 것도 검증하지 않는다 | 신규-2 |
| Low | `taa/strategy.py::StrategySpec` | `selection` 이 자유 문자열이라 `"13612w"` 외의 모든 값(오타 포함)이 조용히 SMA13 이 된다. `__post_init__` 검증이 없다 | 신규-3 |
| Low | `taa/strategy.py::StrategySpec` | frozen 인데 `static_weights` 가 dict 라 `hash(spec)` 가 `TypeError` 이고, 등록된 스펙의 비중을 제자리에서 바꿀 수 있다. `MappingProxyType` 이나 튜플 쌍으로 둔다 | 신규-4 |
| Low | `taa/strategy.py::is_defensive` | 카나리아 NaN 을 "공격"으로 읽는다. 현재 호출부는 미리 걸러 도달하지 않지만 함수 단독 계약으로는 위험 쪽 기본값이다 | 신규-5 |

Critical·High 신규는 없다.

## 6. 테스트 커버리지

- `tests/taa/test_strategy.py::TestSelectWeights` — 카나리아 전부 양수 → 공격, 하나 음수 → 방어, 현금보다 못한 방어 자산
  대체, 다중 보유 동일가중, 정적 스펙의 신호 무시, `"13612w"` 선택 경로, 현금 동점 경계, 다중 선택이 같은 현금으로 합쳐짐.
- `tests/taa/test_registry.py` 가 등록 스펙의 선언 속성(선택 지표·카나리아·현금 유무·보유 수)을 검사한다.
- 빈틈: `sel` NaN 자산 선택, 빈 `picks`, 알 수 없는 `selection` 문자열, 카나리아 NaN, 정렬 동점 — 테스트가 없다.
