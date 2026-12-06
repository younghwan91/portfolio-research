# `src/opt_portfolio/factor/library/price.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 교차 참조 ID 는 `AUDIT_MASTER.md`(2026-12-06) 의 것이다.

## 1. 역할과 위치

- **서브시스템:** 팩터 엔진 라이브러리. 카테고리 `price` 의 24개 팩터(모멘텀·위험조정수익·RSI·베타·
  거래대금 회전율)를 등록하고, 그에 필요한 일별 전용 `Expr` 노드 3개(`DownsideStd`, `RSI`, `Beta`)를 정의한다.
- **이 모듈을 import 하는 곳:** `factor/library/__init__.py` 만(import 부수효과로 등록). 모듈 수준 이름
  (`MOMENTUM_FACTORS`, `BETA_252` 등)은 어디에서도 직접 쓰지 않지만 정의 시점에 등록되므로 데드 코드가 아니다
  (AUDIT D-2 "데드가 아닌 것" 목록).
- **이 모듈이 import 하는 것:** `numpy`, `pandas`, `factor.dsl.context.PanelContext`,
  `factor.dsl.expr.{Expr, F, Panel, _require_daily}`, `factor.dsl.registry.factor`.
  `_require_daily` 는 `expr.py` 의 **비공개** 헬퍼다(모듈 경계를 넘는 밑줄 이름 사용).
- **import 시 부수효과:** `factor(...)` 24번 → `REGISTRY` 에 24개 등록.

## 2. 공개 API

### 2.1 등록 팩터 (24개)

전부 `requires=("SEP",)`, 일별 그리드, 기본 윈저 1%, 중립화 없음.

| 모듈 이름 | 등록명 | 식 | direction |
|---|---|---|---|
| `MOMENTUM_FACTORS[1]` | `MOM_1M` | `mom(close, 21)` = `close_{t}/close_{t-21} - 1` | −1 |
| `MOMENTUM_FACTORS[3]` | `MOM_3M` | `mom(close, 63)` | +1 |
| `MOMENTUM_FACTORS[6]` | `MOM_6M` | `mom(close, 126)` | +1 |
| `MOMENTUM_FACTORS[12]` | `MOM_12M` | `mom(close, 252)` | +1 |
| `MOM_12_1` | `MOM_12_1` | `close_{t-21}/close_{t-252} - 1` | +1 |
| `CLOSE_UNADJ` | `CLOSE_UNADJ` | `closeunadj` | +1 |
| `SHARPE` | `SHARPE` | `mean252(r) / std252(r) * sqrt(252)` | +1 |
| `SORTINO` | `SORTINO` | `mean252(r) / downside_std252(r) * sqrt(252)` | +1 |
| `SHARPE_MOM_FACTORS[d]` | `SHARPE_MOM_{20,60,120,200}D` | `sharpe(d) - lag(sharpe(d), d)` | +1 |
| `SORTINO_MOM_FACTORS[d]` | `SORTINO_MOM_{20,60,120,200}D` | `sortino(d) - lag(sortino(d), d)` | +1 |
| `RSI_FACTORS[p]` | `RSI_{9,14,25}D` | Wilder RSI(close, p) | −1 |
| `BETA_252` | `BETA` | `Beta(r, 252)` | −1 |
| `BETA_60` | `BETA_60D` | `Beta(r, 60)` | −1 |
| `ABS_BETA_252` | `ABS_BETA` | `abs(Beta(r, 252))` | −1 |
| `ABS_BETA_60` | `ABS_BETA_60D` | `abs(Beta(r, 60))` | −1 |
| `TURNOVER` | `TURNOVER` | `mean20(volume * close) / mcap` | −1 |

여기서 `r = _RET = F.close.pct_change(1)`, `close` = SEP `closeadj`.

### 2.2 노드·헬퍼

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `DownsideStd` | frozen dataclass `Expr` | `DownsideStd(child: Expr, days: int)` | 일별 child 필수(`GridError`). 음수 수익률만 남겨 `rolling(days, min_periods=max(2, days//4)).std()`. 출력 일별, 수익률 단위(일간). |
| `sharpe_expr` | 함수 | `(days: int) -> Expr` | `_RET.ma(days) / _RET.rolling_std(days) * _ANN`. 무위험수익률 차감 없음, 연율화. |
| `sortino_expr` | 함수 | `(days: int) -> Expr` | `_RET.ma(days) / DownsideStd(_RET, days) * _ANN`. |
| `RSI` | frozen dataclass `Expr` | `RSI(child: Expr, period: int)` | 일별 child 필수. 0~100. |
| `Beta` | frozen dataclass `Expr` | `Beta(child: Expr, days: int, benchmark: str = "benchmark_return")` | 일별 child 필수. 벤치마크 일간수익률을 `ctx.meta[benchmark]`(날짜 인덱스 시리즈)에서 읽는다. 없으면 `KeyError`. |
| `_benchmark_series` | 비공개 함수 | `(ctx, name, index) -> pd.Series` | `ctx.meta.get(name)` 을 `index` 로 reindex. |
| `_SEP`, `_RET`, `_ANN`, `_MOMENTUM_WINDOWS`, `_RISK_ADJ_WINDOWS` | 비공개 상수 | — | `("SEP",)`, 일간수익률 Expr, `252**0.5`, `[(1,21),(3,63),(6,126),(12,252)]`, `[20,60,120,200]`. |

## 3. 데이터 흐름

### 3.1 입력

| 표준 필드 | 원천 | 그리드 | 단위·의미 |
|---|---|---|---|
| `close` | SEP `closeadj` | 일별 | 달러, 분할·배당 **소급** 수정(스냅샷 시점 기준) |
| `closeunadj` | SEP `closeunadj` | 일별 | 달러, 미수정 |
| `volume` | SEP `volume` | 일별 | 주식수. 분할 조정 여부는 코드·`04-data-contract.md` 에 기록이 없다 |
| `mcap` | DAILY `marketcap` | 일별 | 달러(어댑터가 백만→달러 환산, CLAUDE.md §4) |
| `meta["benchmark_return"]` | `PITStore.build_context(benchmark=...)` 가 `daily["close"][benchmark].pct_change(fill_method=None)` 로 만든 시리즈 | 일별(날짜 인덱스) | 일간수익률 |

### 3.2 변환

```text
ctx.daily["close"] (거래일 × ticker)
  ├─ Momentum: shift(skip), shift(days) → _safe_div(end, start) - 1.0
  ├─ PctChange(1): DataFrame.pct_change(1)  ← fill_method 기본값(pad, pandas 2.3.3 에서 폐기 예정)
  │     ├─ Rolling mean/std (min_periods = max(2, days//2))
  │     ├─ DownsideStd (음수만, min_periods = max(2, days//4))
  │     └─ Beta: rolling(days).cov(mkt) / rolling(days).var(mkt)   (min_periods = max(20, days//2))
  └─ RSI: diff → gain/loss → ewm(alpha=1/p, adjust=False, min_periods=p)
ctx.daily["volume"] * ctx.daily["close"] → Rolling mean20 → BinOp("/") ctx.daily["mcap"]
        ▼
FactorSpec.scoring_expr: (invert 없음) → winsor(0.01, 일별 행마다) → (중립화 없음) → direction<0 이면 부호 반전
        ▼
eval_daily: 이미 일별 → 그대로 → FactorPipeline.factor_panel 이 신호일로 reindex(ffill)
```

- **모양:** 모든 중간·최종 패널이 (거래일 × ticker). 일별 그리드 윈저는 D 행 전체에서 돈다(AUDIT B-2 의
  "SIZE 와 PFCR 은 일별 그리드 윈저화" 와 같은 비용 구조).
- **PIT:** 모든 연산이 `shift(k≥0)`·후행 rolling·후행 ewm 이라 시점 t 의 값은 t 이하의 가격만 쓴다.
  예외는 **수정주가 자체**다 — `closeadj` 는 스냅샷 시점까지의 배당·분할로 과거를 소급 수정한 값이다.
  수익률 비율(모멘텀·변동성·베타·RSI)에서는 조정계수가 창 안에서 상쇄되거나 정당한 총수익이 되지만,
  **가격 수준**을 쓰는 `TURNOVER` 에서는 미래 배당이 과거 값에 스며든다(§4.9, PR-1).
- **NaN 전파:**
  - 모멘텀: 시작·끝 가격 중 하나라도 NaN 이면 NaN. 상장 후 `days` 거래일 전에는 NaN.
  - `pct_change` pad: 중간 공백은 앞 가격으로 채워 0 수익률, 상장폐지 후 끝없는 pad 로 0 수익률 행진.
    앞쪽(상장 전) NaN 은 채우지 않는다.
  - rolling: 창 안 유효값이 min_periods 미만이면 NaN.
  - `_safe_div`: 분모 abs ≤ 1e-9 이면 NaN, ±inf 는 NaN.

## 4. 심층 리뷰

### 4.1 모멘텀 — `MOMENTUM_FACTORS`, `MOM_12_1`

- `Expr.mom(days, skip)` → `Momentum.eval`: `end = data.shift(skip)`, `start = data.shift(days)`,
  `_safe_div(end, start) - 1.0`. 행 단위 shift 라 "days 거래일"은 `close` 프레임의 행 수다.
- `MOM_12_1 = close_{t-21} / close_{t-252} - 1` — Jegadeesh-Titman(1993) 12-1 모멘텀. 노트·스펙과 같다.
- `MOM_1M` 만 direction −1(단기 반전, Jegadeesh 1990). `tests/factor/test_dsl.py` 가 고정한다.
- `closeadj` 를 쓰므로 창 안의 배당은 총수익으로 들어간다(올바름).
- 엣지: 가격 공백으로 `close_{t-days}` 가 NaN 이면 그날 모멘텀은 NaN(pad 없음 — `Momentum` 은 `pct_change`
  를 쓰지 않는다).
- 복잡도: shift 2회 + 나눗셈 1회, O(D·N).

### 4.2 `CLOSE_UNADJ`

- `F.closeunadj` 를 그대로 팩터로 등록한다. 노트는 "팩터가 아니라 페니스톡 필터용" 이지만 유니버스의
  최소주가 필터(`universe/filters.py::build_universe`)는 `ctx.daily` 의 `closeunadj` 를 직접 읽고 이 팩터를
  쓰지 않는다(`grep -rn CLOSE_UNADJ src scripts tests configs` → 정의 외 참조 없음).
- 그럼에도 direction +1·윈저 1% 의 정식 팩터로 등록되어 카탈로그(158개)와 IC 스캔
  (`results/analysis/ic_all.csv` 의 `CLOSE_UNADJ` 행)에 들어간다. 고가주를 좋다고 보는 팩터로 쓰일 수 있다(PR-8).

### 4.3 `DownsideStd`

- 계산: `downside = data.where(data < 0)`(0 이상은 NaN) → `rolling(days, min_periods=max(2, days//4)).std()`.
- 결과는 **음수 수익률들의 표본표준편차(자기 평균 중심, ddof=1)** 다. Sortino 비율의 표준 분모인
  하방편차 `sqrt(mean(min(r - τ, 0)^2))`(모든 관측 수로 나눔, 목표 τ 기준)와 다르다(PR-3).
  - 매일 −1% 씩 일정하게 잃는 종목은 하방 "표준편차"가 0 → `_safe_div` 가 NaN 을 준다. 가장 나쁜
    종목이 팩터에서 사라진다.
  - 음수일 비율이 낮은 종목도 음수 수익률끼리 퍼져 있지 않으면 분모가 작아져 Sortino 가 커진다.
- `min_periods` 는 창 안의 **음수일 수** 기준이다(NaN 을 세지 않으므로). 252일 창이면 음수일 63개 이상.
- 스펙(`01-factor-spec.md` §4.2)의 `std(r⁻)` 를 글자 그대로 구현한 것이다.

### 4.4 `sharpe_expr`, `sortino_expr`, `SHARPE`, `SORTINO`

- `sharpe = (mean_days(r) / std_days(r)) * sqrt(252)`. Python 우선순위로 나눗셈 후 곱셈이다.
  무위험수익률을 빼지 않는다(횡단면 랭킹에서는 모든 종목에 같은 상수라 영향이 작지만, 순서를 바꿀 수는
  있다 — 분모가 종목마다 다르므로). 스펙 §4.2 와 같은 정의다.
- `Rolling` min_periods = `max(2, days//2)`: 252일 창은 126일, 20일 창은 10일.
- 분모 std 가 0(가격 불변 종목)이면 NaN.

### 4.5 `SHARPE_MOM_FACTORS`, `SORTINO_MOM_FACTORS`

- `sharpe_expr(d) - sharpe_expr(d).lag(d)` — d 일 창 샤프와 d 일 전 같은 창 샤프의 차이. 겹치지 않는 두
  창의 위험조정수익 차이다.
- `sharpe_expr(d)` 를 두 번 호출해 **같은 부분식을 두 번 평가한다**(DSL 에 공통 부분식 제거가 없다).
  창 하나당 rolling mean·std 2회 + `pct_change` 1회가 두 번 돈다. 8개 팩터 × D×N(PR-7).
- `lag` 는 일별 그리드에서도 그리드 검사 없이 `shift(d)` 다(의도대로).

### 4.6 `RSI`, `RSI_FACTORS`

- Wilder RSI: `delta = diff()`, `gain = clip(lower=0)`, `loss = -clip(upper=0)`,
  `avg = ewm(alpha=1/p, min_periods=p, adjust=False).mean()`, `rs = avg_gain / avg_loss.where(avg_loss > 0)`,
  `rsi = 100 - 100/(1 + rs)`, `replace([inf, -inf], 100)`.
- **`replace(inf → 100)` 는 도달하지 않는다.** `avg_loss.where(avg_loss > 0)` 가 0 을 NaN 으로 바꾸므로
  `rs` 는 inf 가 아니라 NaN, RSI 도 NaN 이다. 창 안에서 하락이 한 번도 없던 종목(가장 과매수)은 RSI 가
  100 이 아니라 **NaN 이 되어 팩터에서 빠진다**(PR-2). direction −1(과매수 회피)의 의도와 정반대 효과다.
- 가격 불변(gain = loss = 0)도 NaN(관례적 50 이 아님).
- `ewm(adjust=False)` 는 첫 관측값을 초깃값으로 쓰는 재귀식 `y_t = (1-α) y_{t-1} + α x_t` 이다. Wilder 원식은
  첫 p 개의 단순평균으로 시작하지만, 시계열이 길면 차이는 소멸한다.
- `closeadj` 의 diff 는 배당 소급 조정으로 과거 diff 의 크기가 줄지만 RSI 는 gain/loss 비율이라 창 안
  조정계수가 거의 상쇄된다.
- 노트 "방향은 IC 검증으로 확정할 것" — `ic_all.csv` 에서 `RSI_9D` IC +0.0132(direction −1 적용 후).

### 4.7 `Beta`, `_benchmark_series`, `BETA_252`, `BETA_60`, `ABS_BETA_252`, `ABS_BETA_60`

- 계산: `mkt = ctx.meta["benchmark_return"].reindex(panel.index)`,
  `cov = data.rolling(days, min_periods).cov(mkt)`, `var = mkt.rolling(days, min_periods).var()`,
  `beta = cov / var.where(var > 0)`(행 단위 나눗셈). `min_periods = max(20, days//2)`.
- pandas 의 `DataFrame.rolling().cov(Series)` 는 열마다 `prep_binary` 로 **두 시계열이 모두 있는 날만**
  쓴다. 반면 `var` 는 벤치마크 단독 창 전체를 쓴다. 종목에 공백이 있거나 창이 부분적으로 찼을 때(상장 직후)
  분자·분모 표본이 달라진다(PR-5).
- 종목 수익률 `_RET` 는 pad(공백일 0), 벤치마크는 `fill_method=None`(공백 다음날 NaN) — 같은 엔진 안에서
  수익률 정의가 다르다.
- **meta 계약:** `PanelContext.meta` 의 docstring 은 "{필드명: (ticker → 값) 시리즈}" 인데 `benchmark_return` 은
  **날짜 인덱스** 시리즈다. `ctx.field("benchmark_return")` 으로 읽으면 `_broadcast_meta` 가 날짜를
  열로 펼치는 엉뚱한 프레임이 된다. 지금은 `Beta` 만 `ctx.meta.get` 으로 직접 읽어 문제가 드러나지 않는다.
- 벤치마크가 없으면 `KeyError`(`MissingDataError` 가 아님). `PITStore.build_context(benchmark=None)` 인 컨텍스트에서
  베타 4종은 평가 시점에 죽는다. `results/analysis/ic_all.csv`(124행)에 베타 4종이 없는 것은 IC 스캔 컨텍스트에
  벤치마크가 없어 건너뛴 결과로 보인다(생성 스크립트는 레포에서 찾지 못했다).
- `abs(Beta(...))` 는 `Expr.__abs__` → `UnaryOp(df.abs())`.
- 복잡도: pandas 가 열마다 Python 루프로 rolling cov 를 낸다 — O(N) 번의 O(D) 연산. N≈6,900 에서 느리다.
- 스펙 §4.4 는 이론상 CRSP 시총가중 시장이 맞고 SPY 로 근사한다고 적는다. 코드도 `StrategyConfig.benchmark`
  기본 `"SPY"` 다.

### 4.8 `_RET = F.close.pct_change(1)` 의 기본 fill_method

- `PctChange.eval` 은 `panel.data.pct_change(self.days)` 를 인자 없이 부른다. pandas 2.3.3(`uv.lock`)에서
  기본값은 폐기 예정인 pad 이고, 결측이 있으면 `FutureWarning` 을 낸다. `scripts/factor_lab.py`·
  `scripts/regime_ic.py` 는 전역 `warnings.filterwarnings("ignore")` 로 이 경고를 숨긴다(AUDIT 3-10 의 마지막 항목).
- 현재 동작(pad): 공백일 수익률 0, 재개일에 누적 갭 반영. 상장폐지 후에는 0 이 끝없이 이어진다
  (그 종목은 유니버스에서 빠지므로 점수로는 쓰이지 않는다).
- `pyproject.toml` 은 `pandas>=2.0.0` 이라 상한이 없다. pandas 3 에서 기본값이 바뀌면 `VOL_*`·`SHARPE*`·
  `SORTINO*`·`BETA*` 값이 **경고 없이** 달라진다(PR-4). 명시적으로 `fill_method=None` 또는
  `ffill().pct_change(fill_method=None)` 을 고르는 것이 맞다(AUDIT 1-13 이 엔진 쪽 같은 계열을 다룬다).

### 4.9 `TURNOVER`

- `(F.volume * F.close).ma(20) / F.mcap` — 20일 평균 거래대금 / 시가총액, direction −1(저회전 프리미엄).
- `close` 가 `closeadj` 라 `volume × closeadj` 는 실제 거래대금이 아니다. `closeadj_t = close_t × A_t` 이고
  `A_t ≤ 1` 은 t **이후** 스냅샷까지 지급된 배당으로 정해지는 소급 조정계수다. 분모 `mcap` 은 조정되지
  않은 당일 시총이다. 따라서:
  - 배당을 많이 준 종목일수록, 과거일수록 TURNOVER 가 낮게 나온다(direction −1 이므로 **좋게** 랭크).
  - 그 크기는 t 시점에 알 수 없는 미래 배당에 달려 있다 — 수준 값에 섞인 look-ahead 다(PR-1).
  - 같은 `volume × close` 패턴이 `universe/filters.py::build_universe` 의 `min_adv_usd` 필터에도 있다
    (전 전략 설정이 쓰는 유동성 필터). 이 리뷰의 범위 밖이지만 같은 원인이다.
- `volume` 이 분할 조정되어 있지 않다면(벤더 정의 미확인) 분할 전 기간의 거래대금이 분할 비율만큼
  틀어진다. CLAUDE.md §4 에 따라 실계정 확인이 필요하다.
- 분모·분자는 서로 다른 일별 프레임이라 `_align` 이 outer join 한다. `mcap` 피벗은 전부 NaN 인 날짜 행을
  버리므로(AUDIT B-2 각주) 그런 날은 NaN 이다.
- `ma(20)` min_periods 10.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT ID |
|---|---|---|---|
| Medium | `factor/library/price.py::TURNOVER` | 거래대금을 `volume × closeadj` 로 계산한다. 배당 소급 조정계수가 과거 거래대금을 줄이고 그 크기가 t 이후 배당에 달려 있어, 배당주가 저회전(=좋음)으로 랭크되고 미래 정보가 수준 값에 섞인다. 같은 패턴이 `universe/filters.py::build_universe` 의 ADV 필터에도 있다. 미수정 종가(`closeunadj`)와 분할 조정 여부가 확인된 거래량으로 계산해야 한다. (PR-1) | 신규 |
| Low | `factor/library/price.py::RSI` | `avg_loss.where(avg_loss > 0)` 때문에 하락 없는 창의 RSI 가 100 이 아니라 NaN 이 된다. `replace([inf, -inf], 100.0)` 은 도달하지 않는 코드다. 가장 과매수인 종목이 direction −1 팩터에서 빠진다. (PR-2) | 신규 |
| Low | `factor/library/price.py::DownsideStd` | Sortino 분모가 하방편차(목표 대비, 전체 관측 수 기준)가 아니라 **음수 수익률끼리의 표본표준편차**다. 일정하게 잃는 종목은 분모 0 → NaN 으로 빠진다. (PR-3) | 신규 |
| Low | `factor/library/price.py::_RET` (→ `factor/dsl/expr.py::PctChange`) | `pct_change` 를 fill_method 없이 불러 pandas 폐기 예정 기본값(pad)에 기댄다. 경고는 스크립트가 숨기고, pandas 상한이 없어 업그레이드 시 변동성·샤프·베타가 조용히 바뀐다. 벤치마크 수익률(`fill_method=None`)과도 정의가 다르다. (PR-4) | 신규(1-13 과 같은 계열) |
| Low | `factor/library/price.py::Beta` | 공분산은 종목·벤치마크 공통 관측일, 분산은 벤치마크 전체 창으로 계산해 표본이 다르다(공백·상장 직후 종목의 베타 왜곡). 벤치마크가 없으면 `MissingDataError` 가 아닌 `KeyError` 를 낸다. `meta` 에 날짜 인덱스 시리즈를 넣어 `PanelContext.meta` 의 (ticker→값) 계약을 깬다. (PR-5) | 신규 |
| Low | `factor/library/price.py` 모듈 docstring | "가격 팩터 (27개)" 라고 적지만 24개를 등록한다(`docs/factor-library.md` 의 price 24 와 일치). (PR-6) | 신규 |
| Low | `factor/library/price.py::SHARPE_MOM_FACTORS`, `::SORTINO_MOM_FACTORS` | 같은 `sharpe_expr(d)`/`sortino_expr(d)` 를 두 번 평가한다. 8개 팩터에서 일별 rolling 연산이 2배가 된다. `lag` 를 결과 패널에 거는 노드 하나로 공통 부분식을 공유할 수 있다. (PR-7) | 신규 |
| Low | `factor/library/price.py::CLOSE_UNADJ` | "팩터가 아니라 필터용" 이라면서 direction +1 정식 팩터로 등록되어 카탈로그·IC 스캔에 들어간다. 실제 필터는 이 팩터를 쓰지 않는다. (PR-8) | 신규 |

## 6. 테스트 커버리지

- `tests/factor/test_dsl.py`:
  - `TestGridSafety::test_momentum_on_quarterly_grid_raises` — `mom()` 의 분기 그리드 가드.
  - `TestRegistry::test_accruals_direction_is_negative` — `MOM_1M` direction −1, `MOM_12M` +1.
  - `TestPanelCacheMemory` — `MOM_12_1` 으로 파이프라인 패널 캐시 모양·재호출 동일성.
- `tests/factor/test_production.py` — `MOM_12_1` 을 합성 데이터 백테스트·walk-forward·CLI 에 넣어 실행.
- `tests/factor/test_regime.py` — `MOM_` 팩터를 레짐 가중 테스트에 사용.
- **값 검증이 없는 것:** `SHARPE`, `SORTINO`, `DownsideStd`, `RSI`, `Beta`, `TURNOVER`, `CLOSE_UNADJ`
  (`grep -rn "SHARPE\|SORTINO\|DownsideStd\|RSI\|TURNOVER" tests` → 해당 없음. `tests/test_risk.py` 의 `Beta`
  는 레거시 `RiskAnalyzer.calculate_beta` 다).
- **공백(우선순위 순):**
  1. `RSI` 의 단조 상승 시계열 → 100 (지금은 NaN, PR-2).
  2. `Beta` 를 알려진 β 로 만든 합성 시계열에서 복원하는 테스트, 벤치마크 없을 때의 예외 타입.
  3. `TURNOVER` 가 배당 지급 종목과 무배당 종목에서 같은 실거래대금이면 같은 값인지(PR-1).
  4. `pct_change` 공백 처리를 고정하는 테스트(PR-4) — pandas 업그레이드 시 변화를 잡는다.
