# `src/opt_portfolio/factor/backtest/costs.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다. 비용 가정의 원칙은 `CLAUDE.md` §1·§1-b 와
`docs/factor-system/05-math-spec.md` §7("비용 모델 계수(실측값)는 PO 금지")을 따른다.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진(`factor/`)의 백테스트 층. 리밸런싱 한 번의 거래비용을 **포트폴리오 수익률 차감분**(무차원 비율)으로
  계산하는 동결 데이터클래스 `CostModel` 하나를 정의한다.
- **누가 import 하는가** (`grep -rn "CostModel\|rebalance_cost\|linear_rate" src scripts tests`):
  - `src/opt_portfolio/factor/backtest/engine.py` — `BacktestConfig.cost: CostModel = field(default_factory=CostModel)`,
    `run_backtest` 가 체결일마다 `config.cost.rebalance_cost(traded)` 를 부른다. **`adv_dollars` 는 넘기지 않는다.**
  - `src/opt_portfolio/factor/cli.py::load_strategy` — 설정 JSON 의 `backtest.cost` 를 `_build_dataclass(CostModel, ...)` 로 만든다
    (모르는 키는 `SystemExit`). `cmd_report` 가 `linear_rate × 1e4` 를 bp 로 표시한다.
  - 테스트: `tests/factor/test_backtest_optimize.py::TestEngine`(`CostModel.zero()`, `CostModel(commission_bps=50, slippage_bps=50)`).
- **무엇을 import 하는가**: `dataclasses.dataclass`, `numpy`, `pandas`.
- **import 시 부작용**: 없다.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `CostModel` | `@dataclass(frozen=True)` | `commission_bps: float = 5.0, slippage_bps: float = 10.0, impact_coeff: float = 0.0, portfolio_value: float = 0.0` | `commission_bps` 는 **편도** 수수료 bp(정가 기준, `CLAUDE.md` §1 — 개인 할인 반영 금지), `slippage_bps` 는 호가 스프레드 + 체결 지연 bp(편도), `impact_coeff` 는 √ 시장충격 계수(0 = 끔), `portfolio_value` 는 운용 규모 USD(충격 계산에만) |
| `CostModel.linear_rate` | 프로퍼티 | `-> float` | `(commission_bps + slippage_bps) / 10_000`. 거래대금 1 단위(비중 1.0)당 선형 비용률. 기본 0.0015(15bp) |
| `CostModel.rebalance_cost` | 메서드 | `(traded_weight: pd.Series, adv_dollars: pd.Series \| None = None) -> float` | 입력은 종목별 `\|Δ비중\|`(매수·매도 모두 양수, 합 = 왕복 회전율 × 2 = 편도 거래 총량). 출력은 그 리밸런싱의 비용률(수익률에서 뺄 값). 선형항 `Σ\|Δw\| × linear_rate` + (조건부) √충격항 `Σ \|Δw\|·k·√(\|Δw\|·V / ADV)` |
| `CostModel.zero` | 클래스메서드 | `() -> CostModel` | 수수료·슬리피지 0(충격 기본값도 0). 테스트 전용(D-3) |

단위 요약: bp 입력 → 비율 출력. `traded_weight` 는 비중(포트폴리오 가치 대비), `adv_dollars` 는 달러, `portfolio_value` 는 달러.

## 3. 데이터 흐름

```text
설정 JSON backtest.cost {commission_bps, slippage_bps, impact_coeff, portfolio_value}
  └─ cli.load_strategy → CostModel(...)  (frozen, 검증 없음)
        └─ BacktestConfig.cost
              └─ engine.run_backtest, 리밸런싱 신호일 t 마다:
                    new_w   = _weights_for(...)                         (선정 종목 비중, 합 1)
                    traded  = |new_w − current_w|  (fill 0)             (종목별 Δ, current_w = 직전 세그먼트 드리프트 비중)
                    turnover_log[t] = Σ traded / 2                       (표시용 편도 회전율)
                    port_ret[exec_date] −= CostModel.rebalance_cost(traded)   ← adv_dollars 없음 → 선형항만
                    ...
              net = port_ret × exposure(t−1 판정, 1일 시프트)            ← 비용도 노출을 곱받는다 (A 1-2)
```

- **차감 시점**: 체결일(`exec_date` = 신호일 다음 거래일) 하루의 수익률에서 뺀다. 그날 `port_ret` 은 직전 세그먼트의 드리프트
  수익률과 합산된 값이라, 비용이 그날 수익률과 섞여 하나의 일별 값이 된다.
- **노출과의 곱**: 엔진이 마지막에 `port_ret` 전체에 노출을 곱하므로 노출 0 인 날의 리밸런싱 비용은 0 이 되고, 노출이 바뀌는
  이탈·재진입 자체에는 비용이 없다(AUDIT A 1-2, 재확인 ✓). 이 파일은 그 계산에 쓰일 `linear_rate` 를 이미 제공한다(A 1-2 수정안이
  `config.cost.linear_rate` 를 쓴다).
- **값이 사라지는 곳**: √충격항의 `impact.fillna(0.0)` — ADV 가 없는 종목은 충격 0 으로 처리된다(아래 §4.3).
- **첫 리밸런싱**: `current_w` 가 비어 있어 `traded` 합 = 1.0 → 비용 = `linear_rate`(전량 매수 편도). walk-forward 는 폴드마다 이
  전량 매수 비용을 다시 문다(A 1-3 의 부수 효과).

## 4. 심층 리뷰

### 4.1 `CostModel` (필드·기본값)

- **기본값**: 수수료 5bp(정가, `CLAUDE.md` §1 사용자 결정), 슬리피지 10bp("대형주 기준", 모듈 독스트링). E안 설정
  (`configs/strategy_lean_timed.json`)은 `commission_bps: 5.0` + `slippage_bps: 15.0` = 편도 20bp 다. 저장소의 여러 설정은 `commission_bps: 50`
  (`configs/strategy.json` 등)이나 `slippage_bps: 0`(예: `strategy_band_*.json`, `strategy_quantus*.json`)을 쓴다 — 규칙 §1-b 는
  방어 장치를 0 으로 끌 때 이유를 남기라고 한다. 이 파일의 결함은 아니지만, 클래스가 0 을 경고 없이 받는다는 점은 아래 §4.4.
- **검증이 없다**: 음수 bp·음수 계수를 받는다. 음수 `slippage_bps` 는 거래할수록 수익이 느는 모델이 된다(PO 대상이 아니므로
  탐색이 이것을 고르지는 않는다, 05-math-spec §7). JSON 에서 문자열(`"5"`)이 오면 `linear_rate` 에서 `TypeError` 로 시끄럽게 죽는다.
  §5 신규 Low.
- **동결**: `frozen=True` 라 해시 가능하고, `BacktestConfig` 를 캐시 키로 쓰는 경로에서도 안전하다.

### 4.2 `CostModel.linear_rate`

- `(commission_bps + slippage_bps) / 10_000`. 편도 단가이므로 `Σ|Δw|`(매수·매도 양쪽)에 곱하면 왕복 비용이 정확히 나온다.
  예: 전 종목 교체(회전율 100%, `Σ|Δw| = 2`) × 15bp = 30bp.
- `cli.py::cmd_report` 의 "비용 N bp" 표시는 편도 단가다. 왕복으로 읽으면 절반으로 오해한다(표시 문제).

### 4.3 `CostModel.rebalance_cost`

- **단계별 동작**
  1. `total_traded = float(traded_weight.sum())` — NaN 은 `sum` 이 건너뛴다(pandas 기본 `skipna=True`).
  2. `cost = total_traded × linear_rate`.
  3. `impact_coeff > 0` 이고 `portfolio_value > 0` 이고 `adv_dollars is not None` 일 때만:
     `trade_dollars = traded_weight × portfolio_value`, `participation = trade_dollars / adv_dollars.reindex(traded_weight.index)`,
     `impact = impact_coeff × √(participation.clip(lower=0))`, `cost += Σ(traded_weight × impact.fillna(0))`.
  4. `cost` 반환(float).
- **충격항에 도달하는 호출자가 없다**: 유일한 운용 호출자 `engine.run_backtest` 는 `rebalance_cost(traded)` 로 부른다. 그러므로
  설정에서 `impact_coeff > 0`, `portfolio_value > 0` 을 켜도 3단계 조건의 `adv_dollars is not None` 이 늘 거짓이라 **충격 비용이
  조용히 0** 이다. 독스트링이 말하는 "종목별 20일 평균 거래대금"을 계산하는 코드도 엔진에 없다. 사용자는 운용 규모를 넣고 충격이
  반영됐다고 믿게 되는데, 결과는 낙관 쪽이고 아무 경고도 없다 — 규칙 §1-b("낙관적인 방향의 어긋남은 스스로 드러나지 않는다")의
  전형이다. 현재 `configs/*.json` 중 `impact_coeff` 를 켠 설정은 없다(검색 결과 0)라 잠복 결함이다. `impact_coeff > 0` 인데
  `adv_dollars` 가 없으면 예외를 던지거나, 엔진이 `closeunadj × volume` 20일 평균을 넘겨야 한다. §5 신규 Medium.
- **엣지 케이스(충격항이 켜졌을 때)**
  - ADV 결측(상장 직후, 거래 정지, `adv_dollars` 에 없는 종목) → `participation` NaN → `impact.fillna(0.0)` 로 **충격 0**. 유동성이
    가장 나쁜 종목이 가장 싸게 계산되는 낙관 방향이다. 로그 없음.
  - ADV = 0 → `participation = inf` → `impact = inf` → 해당 종목 `traded > 0` 이면 비용 `inf`, 수익률 −∞ → equity 가 NaN·−inf 로 번진다.
    `traded = 0` 이면 `0 × inf = NaN` 이 되지만, `fillna` 는 곱하기 **전에** `impact` 에만 걸리므로 이 NaN 은 `sum` 이 건너뛴다.
  - `adv_dollars` 인덱스가 `traded_weight` 와 다르면 `reindex` 로 맞춘다(없는 종목은 위 결측 경로).
  - 충격 모델에 종목 변동성 항(σ)이 없다. 통상의 √ 법칙(비용 ∝ σ·√(Q/ADV))과 달리 `impact_coeff` 하나가 변동성까지 흡수한다는
    가정은 독스트링에 없다(설계 메모).
  §5 신규 Low.
- **선형항의 엣지 케이스**: 빈 `traded_weight` → 0. NaN Δ(가중 계산 실패로 NaN 비중이 나온 경우) → `sum` 이 건너뛰어 그 종목 비용이
  빠진다. 엔진은 `fill_value=0.0` 으로 차를 만들므로 정상 경로에서는 NaN 이 없다.
- **실패 모드**: 예외 없음(문자열 필드 제외).
- **복잡도**: O(n), n = 거래 종목 수(수십).

### 4.4 `CostModel.zero`

- 수수료·슬리피지 0 인 인스턴스. 테스트 픽스처용(D-3, 유지 권장). 운용 설정에서 이것과 같은 값(0/0)을 쓰면 규칙 §1-b 의 "방어 장치를
  0 으로 끄면 이유를 남긴다"에 해당하는데, 클래스는 0 비용 설정에 경고를 내지 않는다. 경고 자리는 설정 로딩(`cli.load_strategy`)이
  더 적절하다.

### 4.5 모듈 독스트링

- "수수료(commission)는 협상 가능하지만 슬리피지는 유동성의 함수다"는 사실 서술이지만, `CLAUDE.md` §1 은 "개인 수수료 할인·면제는
  비용 가정에 넣지 않는다 — 정가 기준, 비용 가정 완화를 제안하지 않는다"고 못 박는다. 독스트링이 협상 가능성을 언급하면서 정가 원칙을
  적지 않아, 읽는 사람이 `commission_bps` 를 낮춰도 된다고 오해할 여지가 있다. §5 신규 Low(문서).

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Medium | `src/opt_portfolio/factor/backtest/costs.py::CostModel.rebalance_cost` · 호출자 `src/opt_portfolio/factor/backtest/engine.py::run_backtest` | 엔진이 `adv_dollars` 를 넘기지 않아 `impact_coeff`·`portfolio_value` 를 설정해도 √충격 비용이 **조용히 0** 이다. ADV 계산 코드도 없다. 낙관 방향의 무경고 어긋남(규칙 §1-b). 현재 켠 설정은 없어 잠복 | 신규 |
| Low | `src/opt_portfolio/factor/backtest/costs.py::CostModel.rebalance_cost` | (충격항이 켜졌을 때) ADV 결측 종목은 `fillna(0)` 로 충격 0(낙관), ADV 0 은 비용 `inf` 로 수익률 시계열을 깨뜨린다. 변동성 항이 없다는 가정도 문서에 없다 | 신규 |
| Low | `src/opt_portfolio/factor/backtest/costs.py::CostModel` | 음수 bp·음수 계수·음수 운용 규모 검증이 없다(`__post_init__` 부재). 0 비용 설정에도 경고가 없다(§1-b 의 "이유를 남긴다"를 코드가 돕지 않는다) | 신규 |
| Low | `src/opt_portfolio/factor/backtest/costs.py` (모듈 독스트링) | 수수료 "협상 가능"만 적고 `CLAUDE.md` §1 의 정가 원칙(할인 반영 금지)을 적지 않는다 | 신규 |
| High | `src/opt_portfolio/factor/backtest/engine.py::run_backtest` (이 모델의 사용처) | 타이밍·변동성 타깃 노출 변경에 비용을 물리지 않고, 리밸런싱 비용도 노출을 곱받아 노출 0 이면 사라진다 | A 1-2 |
| Low | `src/opt_portfolio/factor/backtest/costs.py::CostModel.zero` | 테스트 전용(유지 권장) | D-3 |

## 6. 테스트 커버리지

- `tests/factor/test_backtest_optimize.py::TestEngine::test_costs_reduce_equity` — 50bp + 50bp 모델의 최종 자산이 0 비용보다 작다(방향만).
- `tests/factor/test_backtest_optimize.py::TestEngine` 의 나머지 4개 — `CostModel.zero()` 를 픽스처로 쓴다.
- `tests/factor/test_production.py::TestCLI::test_strategy_config_rejects_typos` — 최상위 설정 키 오타 거부만 본다. `cost` 블록의
  오타(`_build_dataclass(CostModel, ...)` 의 거부)는 시험하지 않는다.
- **공백**
  - `linear_rate`·`rebalance_cost` 의 **값**을 확인하는 테스트가 없다(예: `Σ|Δw| = 2`, 15bp → 0.003).
  - √충격항은 테스트 0 — 켜지는 조건, ADV 결측·0, 엔진이 ADV 를 넘기지 않는 사실 모두 시험되지 않는다.
  - 노출 전환 비용(A 1-2) 단위 테스트 없음(AUDIT 이 점검 장치로 제안).
  - 음수·0 비용 설정의 경고·거부 테스트 없음(해당 동작이 없다).
