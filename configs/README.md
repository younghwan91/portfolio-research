# configs/ — 전략 설정

[English](README.en.md)

## 여기서 시작

파일이 30개가 넘지만 처음에는 셋만 보면 된다.

| 파일 | 왜 먼저 보나 |
|---|---|
| [`strategy_lean_timed.json`](strategy_lean_timed.json) | **E안 — 옛 운용 후보, 2026-12-20 관문 탈락(#100).** 대형주 5팩터 + 200일 이동평균 타이밍, 방어 장치를 전부 켠 채 잰다. 원래는 미래 편입 정보인 종목 목록(언젠가 S&P 500 에 든 종목 전부)으로 쟀다. 지금 이 설정을 돌리면 기본값인 시점 기준 편입(`index_membership: "sp500"`)이 적용되고, 그렇게 재면 Sharpe 0.327 · DSR 0.206 이다. README 의 성과 표가 이 설정이다 |
| [`strategy.json`](strategy.json) | **스키마 예제.** 모든 필드를 한 번씩 적었다. 새 설정은 이것을 복사해 시작한다 |
| [`strategy_quantus.json`](strategy_quantus.json) | **기각 사례.** 초소형주 8팩터. 최소 주가·거래대금·슬리피지를 0 으로 끄고 잰 성과는 좋았지만, 켜자 Sharpe 1.05 → −0.22 로 무너졌다 (`07-experiment-log.md` §5.5) |

데이터 없이 설정 형식과 파이프라인을 먼저 보려면 `opt-factor demo` 를 돌린다 —
합성 스토어와 데모용 `strategy.json` 을 만들어 backtest → optimize → report 까지 간다
(합성 데이터라 수치에는 의미가 없다).

## 전체 목록

**전부 공개한다.** 옛 채택 전략, 기각된 후보, 검증 실험까지 다 있다. 다만 옛 결과를 다시
내려면 JSON 말고도 필요한 것이 있다 — 당시의 `optimize` 옵션(`scripts/run_backtests.sh`:
`space_small.json`, `--method grid --trials 3 --objective calmar`)과 종목 목록이다. 종목 목록 대신
대형주 계열은 `universe.index_membership: "sp500_ever"`, 시총 밴드 계열은 `null` 을 넣는다. 기본값
`"sp500"` 은 2026-12 에 생겼다. 엔진 수정(`CHANGELOG.md`) 뒤라 숫자는 조금 다르다.

| 파일 | 무엇인가 |
|---|---|
| `strategy.json` · `space.json` | 스키마 전 필드를 보여주는 기본 예제 (중대형주 밴드) |
| `strategy_quantus*.json` | 옛 채택 계열(G안) — 초소형주 8팩터, `_timed` 가 200일 타이밍 포함. 방어를 켜면 무너져 기각 |
| `strategy_lean*.json` | 대형주(역대 S&P500) 5팩터 — `_timed` 가 E안 |
| `strategy_mid*.json` · `strategy_micro.json` · `strategy_small_agg.json` | 유니버스 사다리 실험 |
| `strategy_band_*.json` | 시총 밴드 사다리 (`07-experiment-log.md` §3.4) |
| `strategy_cost_*.json` | 현실적 비용 검증 (§5.5) |
| `strategy_v2_*.json` | 방어 켠 밴드 후보 (§5.7) |
| `strategy_select*.json` | 학습 구간 내 팩터 선별 |

```bash
opt-factor optimize --store us.duckdb \
  --config configs/strategy_lean_timed.json \
  --space configs/space.json --objective calmar
```

## 스키마와 주석

로더(`src/opt_portfolio/factor/config_schema.py`)는 엄격하다. 모르는 키나 틀린 타입이
있으면 파일 경로와 키 경로(`backtest.cost.slipage_bps`)를 담은 오류로 멈춘다.
필드 목록과 기본값은 `ARCHITECTURE.md` §6 에 있다.

`_` 로 시작하는 키는 주석이라 어느 깊이에서든 건너뛴다. 방어 장치(슬리피지·최소 주가·
최소 거래대금)를 0 으로 끄는 설정은 그 이유를 여기에 적는다 (`CLAUDE.md` §1-b).

```json
{
  "universe": {"_why": "§5.5 초소형 밴드 재현 — 방어를 끈 값", "min_price_usd": 0.0},
  "backtest": {"cost": {"_why": "슬리피지 0 은 실현되지 않는다", "slippage_bps": 0.0}}
}
```

## 왜 감추지 않는가

2026-08-15 에는 감췄다. 초소형주 전략은 **용량이 극도로 작아서** 같은 종목을 사는
사람이 늘면 자기 체결가가 밀리고, 종목만 감춰도 **시총 밴드와 팩터 조합이 종목을
결정하기 때문에 레시피가 있으면 같은 종목이 나온다.** 그 논리는 지금도 맞다.

**틀린 것은 그게 지킬 만한 물건이라는 전제였다.**

2026-08-16 검증에서 두 가지가 드러났다:

1. **채택 전략은 방어 장치를 켜면 무너진다** (§5.5) — 최소 주가·최소 거래대금을
   켜면 유니버스의 98% 가 사라져 Sharpe −0.22 · DSR 0.002 다. 시총 밴드와 유동성
   필터가 서로 배타적이다.
2. **용량 상한이 1억 남짓이다** — 실제 보유 종목의 일 거래대금 중앙값이 약 $45k,
   그중 둘은 아예 0 이었다.

즉 감춘 레시피는 **실제로 굴릴 수 있는 물건이 아니었다.** 반대로 당시 쓸 만하다고 본
대형주 전략(`strategy_lean_timed.json`)은 용량 제약이 없어 **남이 따라 사도 체결가가
밀리지 않는다.** (이 전략도 2026-12-20 에 관문에서 탈락했다. 지금 채택된 전략은 없다.)

> 감춘 것이 쓸 것을 보호하지 않았고, 쓸 것은 감출 이유가 없었다.

## 숫자를 그대로 믿지는 마시라

설정마다 **어떤 방어를 끄고 잰 것인지**가 다르다. 옛 채택 계열(`strategy_quantus*`)은
슬리피지 0 · 최소 주가 0 · 최소 거래대금 0 이고, 그 상태의 성과는 실현되지 않는다.

어떤 설정이 무엇을 껐고 그래서 결과가 어떻게 달라지는지는
`docs/factor-system/07-experiment-log.md` 에 전부 적혀 있다. 지금 채택된 전략은
0건이고, 기각한 근거가 전부 거기 있다.
