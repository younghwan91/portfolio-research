# `src/opt_portfolio/factor/library/quality.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 교차 참조 ID 는 `AUDIT_MASTER.md`(2026-12-06) 의 것이다.

## 1. 역할과 위치

- **서브시스템:** 팩터 엔진 라이브러리. 카테고리 `quality` 의 핵심 팩터 35개를 등록한다(수익성·회전율·마진·
  R&D 집약도·발생액·변동성·재무구조·이익변동성·복합 스코어). 같은 카테고리로 `experimental.py`(9개)와
  `oap.py`(11개)가 더 등록해 `quality` 는 모두 55개다(`docs/factor-library.md` 표와 일치).
- **이 모듈을 import 하는 곳:** `factor/library/__init__.py` 만(`from . import (..., quality, ...)`,
  `# noqa: F401` — import 부수효과로 등록). 모듈 수준 이름(`ROE`, `RND_FACTORS` 등)을 직접 쓰는 코드는 없다
  (AUDIT D-2 의 "데드가 아닌 것" 목록이 `RND_FACTORS` 를 명시한다).
- **이 모듈이 import 하는 것:** `factor.dsl.expr.F`, `factor.dsl.registry.factor`,
  `factor.library._quarterly_ops.{avg_balance, quarterly_rolling_std}`,
  `factor.library._composites.{altman_z_expr, piotroski_f_expr}`. 뒤의 두 import 는 모듈 중간에 있어
  `# noqa: E402` 가 붙어 있다.
- **import 시 부수효과:** `factor(...)` 35번 호출 → 전역 `REGISTRY` 에 35개 `FactorSpec` 등록. 같은 이름이
  이미 있으면 `DuplicateFactorError` 로 import 자체가 실패한다.

## 2. 공개 API

모든 심볼은 `FactorSpec`(frozen dataclass) 이다. `requires` 기본은 `("SF1",)`. "그리드"는 `spec.expr` 평가 결과의
그리드, "꼬리"는 `FactorSpec.scoring_expr()` 가 붙이는 역수→윈저→중립화→부호 반전이다.

| 심볼(등록명) | 식 (`spec.expr`) | 그리드 | direction | 꼬리 | requires |
|---|---|---|---|---|---|
| `ROE` | `netinc / avg_balance(equity)` | 분기 | +1 | winsor 1% | SF1 |
| `ROA` | `netinc / avg_balance(assets)` | 분기 | +1 | winsor 1% | SF1 |
| `ROE_TTM` | `ttm(netinc) / avg_balance(equity)` | 분기 | +1 | winsor 1% | SF1 |
| `ROA_TTM` | `ttm(netinc) / avg_balance(assets)` | 분기 | +1 | winsor 1% | SF1 |
| `ROIC` | `(ebit - taxexp) / avg_balance(invcap)` | 분기 | +1 | winsor 1% | SF1 |
| `GPIC` | `gp / avg_balance(invcap)` | 분기 | +1 | winsor 1% | SF1 |
| `RIC` | `rnd / avg_balance(invcap)` | 분기 | +1 | winsor 1% + 섹터 중립 | SF1 |
| `GP_E` | `gp / equity` | 분기 | +1 | winsor 1% | SF1 |
| `GP_A` | `gp / assets` | 분기 | +1 | winsor 1% | SF1 |
| `GP_A_TTM` | `ttm(gp) / assets` | 분기 | +1 | winsor 1% | SF1 |
| `GP_IT` | `gp / intangibles` | 분기 | +1 | winsor 1% + 섹터 중립 | SF1 |
| `OP_IT` | `opinc / intangibles` | 분기 | +1 | winsor 1% + 섹터 중립 | SF1 |
| `ROIT` | `netinc / intangibles` | 분기 | +1 | winsor 1% + 섹터 중립 | SF1 |
| `ROCE` | `ebit / (assets - liabilitiesc)` | 분기 | +1 | winsor 1% | SF1 |
| `IT_TURNOVER` | `revenue / intangibles` | 분기 | +1 | winsor 1% + 섹터 중립 | SF1 |
| `ASSET_TURNOVER` | `revenue / avg_balance(assets)` | 분기 | +1 | winsor 1% | SF1 |
| `ASSET_TURNOVER_TTM` | `ttm(revenue) / avg_balance(assets)` | 분기 | +1 | winsor 1% | SF1 |
| `GPM` | `gp / revenue` | 분기 | +1 | winsor 1% | SF1 |
| `OPM` | `opinc / revenue` | 분기 | +1 | winsor 1% | SF1 |
| `NPM` | `netinc / revenue` | 분기 | +1 | winsor 1% | SF1 |
| `RND_REVENUE` | `rnd / revenue` | 분기 | +1 | winsor 1% + 섹터 중립 | SF1 |
| `RND_GP` | `rnd / gp` | 분기 | +1 | winsor 1% + 섹터 중립 | SF1 |
| `RND_OPINC` | `rnd / opinc` | 분기 | +1 | winsor 1% + 섹터 중립 | SF1 |
| `RND_NETINC` | `rnd / netinc` | 분기 | +1 | winsor 1% + 섹터 중립 | SF1 |
| `AC_A` | `(netinc - ncfo) / avg_balance(assets)` | 분기 | −1 | winsor 1% → 부호 반전 | SF1 |
| `AC_E` | `(netinc - ncfo) / avg_balance(equity)` | 분기 | −1 | winsor 1% → 부호 반전 | SF1 |
| `VOL_52W` | `std252(pct1(close)) * 252**0.5` | 일별 | −1 | winsor 1% → 부호 반전 | SEP |
| `VOL_60D` | `std60(pct1(close)) * 252**0.5` | 일별 | −1 | winsor 1% → 부호 반전 | SEP |
| `OPINC_DEBT` | `opinc / debt` | 분기 | +1 | winsor 1% | SF1 |
| `DEBT_RATIO` | `debt / equity` | 분기 | −1 | winsor 1% → 부호 반전 | SF1 |
| `RETENTION` | `retearn / equity` | 분기 | +1 | winsor 1% | SF1 |
| `CURRENT_RATIO` | `assetsc / liabilitiesc` | 분기 | +1 | winsor 1% | SF1 |
| `EARNINGS_VOL` | `q_std20(netinc / assets)` | 분기 | −1 | winsor 1% → 부호 반전 | SF1 |
| `F_SCORE` | `piotroski_f_expr()` | 분기 | +1 | 없음(`winsor=0.0`) | SF1 |
| `ALTMAN_Z` | `altman_z_expr()` | 일별 | +1 | winsor 1% | SF1, SEP |

모듈 수준 비공개 이름: `_SF1 = ("SF1",)`, `_SF1_SEP = ("SF1", "SEP")`, `_RND_RATIOS`(4튜플 목록),
`_ACCRUAL = F.netinc - F.ncfo`, `_DAILY_RET = F.close.pct_change(1)`.

## 3. 데이터 흐름

### 3.1 입력 필드

| 표준 필드 | Sharadar | kind | 단위 |
|---|---|---|---|
| `netinc`, `gp`, `revenue`, `opinc`, `ebit`, `taxexp`, `rnd`, `ncfo` | SF1 ARQ 같은 이름 | flow | 달러, 한 분기 |
| `equity`, `assets`, `invcap`, `intangibles`, `liabilitiesc`, `assetsc`, `retearn` | SF1 ARQ 같은 이름 | stock | 달러, 분기말 잔액 |
| `debt` | SF1 `debtusd` | stock | 달러(USD 환산본) |
| `close` | SEP `closeadj` | price | 달러, 분할·배당 수정 |

`invcap` 의 벤더 평균본(`invcapavg`)·`assetsavg`·`equityavg` 는 ARQ 에서 null 이라 쓰지 않고
`avg_balance` 로 직접 계산한다(`_quarterly_ops.py` 리뷰 참조).

### 3.2 분기 팩터의 경로 (35개 중 32개)

```text
PITStore.build_context
  └─ fundamentals(ARQ) → 필드별 pivot (calendardate × ticker), availability = datekey(min) pivot
F.<field>.eval → Panel(data, "quarterly", avail = availability_by_source["SF1"])
  ├─ ttm():        flow 이면 rolling(4, min_periods=4).sum(), stock 이면 그대로
  ├─ avg_balance:  (x + lag1(x)) / 2
  ├─ BinOp("/"):   _safe_div — 분모 abs ≤ 1e-9 → NaN, ±inf → NaN
  └─ avail:        같은 소스라 max 해도 SF1 datekey 그대로
FactorSpec.scoring_expr()               ← 분기 그리드 위에서 실행된다 (§4.11, QL-1)
  ├─ winsor(0.01): calendardate 행마다 1%/99% 분위수로 clip
  ├─ neutralize(("sector",)): calendardate 행마다 섹터 더미 OLS 잔차
  └─ direction < 0: 부호 반전
PanelContext.eval_daily → to_daily(data, avail): (거래일 d, 종목 t) ← datekey ≤ d 인 최신 calendardate 값
FactorPipeline.factor_panel → reindex(signal_dates, method="ffill")
```

- **look-ahead 차단 지점:** `to_daily` 의 `np.searchsorted(keys, cal_values, side="right") - 1`
  (`datekey <= d`). `TTM`·`Shift` 는 과거 행만 참조하므로 현재 행 `datekey` 로 승격해도 미래가 새지 않는다.
- **새는 지점(QL-1):** 윈저·중립화가 승격 **전에**, calendardate 행 단위로 돈다. 한 행에는 같은 분기를
  보고한 모든 종목이 있는데, 그 종목들의 `datekey` 는 수 주~수 개월 차이가 난다. 먼저 공시한 종목 A 의
  꼬리 처리 값이 나중에 공시한 동종 업체들의 같은 분기 값으로 계산된 분위수·섹터 평균을 담은 채,
  A 의 `datekey` 에 일별로 노출된다.
- **NaN 전파:** 분모가 0 또는 결측이면 NaN, `ttm` 은 4분기가 다 있어야 값, `avg_balance` 는 직전분기가
  있어야 값. 승격 후 그 종목의 다음 공시 전까지 NaN 이 유지된다(이전 분기 값으로 되돌아가지 않는다 —
  `to_daily` 는 최신 공시 행의 값을 그대로 쓰며 NaN 도 그 값이다).

### 3.3 일별 팩터의 경로 (`VOL_52W`, `VOL_60D`, `ALTMAN_Z`)

- `VOL_*`: `close`(D×N) → `pct_change(1)`(pandas 2.3.3 기본 `fill_method` = pad, §4.8) →
  `rolling(n, min_periods=max(2, n//2)).std()`(ddof=1) → `× sqrt(252)` (`Const` 브로드캐스트 곱) →
  일별 그리드 윈저(행마다 분위수) → 부호 반전.
- `ALTMAN_Z`: `_composites.py` 리뷰 §3.3. 분기 항목이 SF1 `datekey` 로 승격된 뒤 일별에서 결합된다.

### 3.4 모양

- 분기 패널: (≈120 calendardate × 전 티커). 일별 패널: (거래일 × 전 티커). 파이프라인은 일별 결과를
  곧바로 신호일 그리드로 줄인다(`FactorPipeline.factor_panel`).

## 4. 심층 리뷰

### 4.1 수익성 — `ROE`, `ROA`, `ROE_TTM`, `ROA_TTM`

- `ROE = netinc_q / ((equity_q + equity_{q-1}) / 2)`. 분기 순이익 대 분기 평균 자기자본. 연율화하지 않는다
  (횡단면 랭크·z 점수는 상수배에 불변이라 랭킹에는 영향이 없다).
- `ROE_TTM = Σ_{4분기} netinc / ((equity_q + equity_{q-1}) / 2)`. 주석("TTM 비율 = ttm(분자)/분모")대로
  분자에만 `ttm` 을 건다. 분모는 **분기 2점 평균**이라 4분기 플로우와 기간이 다르다(연간 평균
  `(x_q + x_{q-4})/2` 가 정의상 맞다, QL-5).
- **엣지:** 자기자본이 음수(자본잠식)면 `netinc < 0` 인 적자 기업의 ROE 가 **양수**가 된다. 윈저 1% 로도
  부호는 못 고친다(QL-2). ROA 는 총자산이 양수라 이 문제가 없다.
- **NaN:** 직전 분기 자본/자산이 없으면 NaN. TTM 은 4분기 연속 필요.

### 4.2 `ROIC`

- `(ebit - taxexp) / avg_balance(invcap)`. 노트는 "NOPAT / 평균 투하자본".
- NOPAT 을 `EBIT − 법인세비용` 으로 근사한다. 표준 정의는 `EBIT × (1 − 유효세율)` 이고, 법인세비용에는
  영업외손익에 대한 세금·이연법인세가 섞인다. `taxexp < 0`(세금 환급·이연법인세 자산 인식)이면 NOPAT 이
  EBIT 보다 커진다(QL-6).
- `invcap` 이 0 이하면 NaN 또는 음수 ROIC. 투하자본 음수(운전자본 음수가 큰 기업)는 부호가 뒤집힌다.

### 4.3 `GPIC`, `RIC`

- `GPIC = gp / avg_balance(invcap)`, `RIC = rnd / avg_balance(invcap)`. 노트가 "[정의 추정]"을 명시한다.
- `RIC` 는 섹터 중립화. R&D 미보고 종목은 `rnd` NaN → 팩터 NaN(0 으로 채우지 않는다).

### 4.4 총이익성 — `GP_E`, `GP_A`, `GP_A_TTM`

- `GP_A = gp_q / assets_q`. Novy-Marx(2013) 는 **연간** 매출총이익 / 총자산이다. 분기 GP 를 쓰면 같은
  calendardate 행 안에서는 모든 종목이 같은 달력 분기라 비교는 되지만, 계절성이 강한 업종(4분기 소매)이
  해당 행에서 높게 나온다(QL-7). `GP_A_TTM` 이 연간 정의에 가깝다.
- E안(`configs/strategy_lean_timed.json`) 5팩터 중 하나다. 꼬리는 분기 그리드 윈저 1% 다(QL-1 의 윈저 경로).
- `GP_E = gp / equity` — 자본잠식 기업은 부호가 뒤집힌다(QL-2).
- 분모는 기말 잔액(평균 아님). Novy-Marx 도 기말 총자산을 쓴다.

### 4.5 무형자산 계열 — `GP_IT`, `OP_IT`, `ROIT`, `IT_TURNOVER`

- 분모 `intangibles`(SF1, 영업권 포함 여부는 벤더 정의 따름). 0 이면 NaN 이라 **무형자산이 없는 기업은
  팩터에서 빠진다.** 무형자산이 아주 작은 기업은 값이 폭발하고 윈저 1% 가 상단을 자른다.
- 넷 다 섹터 중립화가 걸린다. `IT_TURNOVER`(매출/무형자산)는 E안 5팩터 중 하나이고 **분기 그리드에서 윈저 +
  섹터 중립화**가 돈다 — QL-1 의 직접 영향 대상이다.
- 넷 다 "[정의 추정]" 노트가 붙어 있다(스펙 `01-factor-spec.md` §3.1 의 `[?]`).

### 4.6 `ROCE`

- `ebit / (assets - liabilitiesc)`. 사용자본 = 총자산 − 유동부채. 표준 정의와 같다.
- `assets - liabilitiesc` 는 `BinOp` 로 먼저 계산된 뒤 `_safe_div` 의 분모가 된다. 0 근처·음수(유동부채가
  총자산보다 큰 부실 기업)면 NaN 또는 부호 반전.

### 4.7 회전율·마진 — `ASSET_TURNOVER(_TTM)`, `GPM`, `OPM`, `NPM`

- `ASSET_TURNOVER = revenue_q / avg_balance(assets)`, TTM 판은 분자만 4분기 합(분모는 분기 2점 평균, QL-5).
- 마진 3종은 같은 분기의 플로우끼리 나눈다. `revenue = 0`(매출 없는 바이오)이면 NaN.
  `revenue < 0`(드물지만 정정·환입)이면 부호 반전.

### 4.8 변동성 — `VOL_52W`, `VOL_60D`

- `_DAILY_RET = F.close.pct_change(1)` → `PctChange` 노드는 그리드 검사를 하지 않고
  `DataFrame.pct_change(1)` 을 그대로 부른다. pandas 2.3.3(`uv.lock`)의 기본 `fill_method` 는 폐기 예정인
  pad 다. 결측 가격을 앞 값으로 채운 뒤 수익률을 내므로 거래정지 구간이 0 수익률로 들어가 변동성이
  낮게 나온다. pandas 3 에서 기본값이 바뀌면 값이 조용히 달라진다(`price.py` 리뷰 PR-4 에 정리).
- `rolling(252, min_periods=126).std()` × √252 — 연율 표본표준편차. `rolling_std(60)` 은 min 30.
- direction −1(저변동성 이상현상). 스펙 `01-factor-spec.md` §3.5 와 같다.
- `close` 는 `closeadj`(배당 수정)라 배당락일의 가격 하락이 수익률에서 빠진다. 총수익 변동성으로 올바르다.

### 4.9 재무구조 — `OPINC_DEBT`, `DEBT_RATIO`, `RETENTION`, `CURRENT_RATIO`

- `OPINC_DEBT = opinc / debt`. 노트 "이자보상배율 근사". **차입금 0 인 기업은 NaN** 이라 가장 안전한
  무차입 기업이 팩터에서 빠지고, 차입금이 아주 작은 기업은 값이 폭발한다(QL-2).
- `DEBT_RATIO = debt / equity`, direction −1. **자본잠식(equity < 0) 기업은 비율이 음수 → 부호 반전 후 큰
  양수 → 최상위로 랭크된다.** 가장 위험한 기업이 "부채비율이 가장 낮은" 기업으로 읽힌다(QL-2).
- `RETENTION = retearn / equity`. 누적결손(retearn < 0)과 자본잠식이 겹치면 양수가 된다(QL-2).
- `CURRENT_RATIO = assetsc / liabilitiesc`. 유동부채 0 이면 NaN.

### 4.10 이익변동성 — `EARNINGS_VOL`

- `quarterly_rolling_std(netinc / assets, window=20)` → 20분기 창, min_periods 10, ddof=1.
- 분모는 기말 총자산(평균 아님). 스펙 §3.5 #63 과 같다.
- 분기 ROA 의 계절성이 그대로 표준편차에 들어간다. 매출이 계절적인 업종은 이익이 안정적이어도 변동성이
  높게 잡힌다(QL-7).
- 모듈 중간의 주석("rolling_std(일별 전용) 대신 … 전용 노드가 필요하다")이 설계 이유를 적는다.

### 4.11 `scoring_expr` 꼬리가 분기 그리드에서 도는 문제 (QL-1, 모든 분기 팩터 공통)

- `FactorSpec.scoring_expr()`(`factor/dsl/registry.py`) 는 `self.expr` 위에 `winsor` → `neutralize` →
  부호 반전을 쌓는다. 이 노드들(`CrossSection`, `Neutralize`)은 **child 의 그리드에서** 행 단위로 돈다.
  분기 팩터의 행은 calendardate 다.
- `_cross_section_rows(how="winsor")`: 행마다 `quantile(0.01)`·`quantile(0.99)` 로 clip.
- `Neutralize.eval` → `PanelContext.design_matrix(("sector",), panel)` 가 섹터 더미를 calendardate 행 수만큼
  타일링하고, `_residualize` 가 행마다 `[1, 더미]` 로 OLS 해 잔차를 낸다. 섹터 더미만 있으면 잔차는
  "같은 분기·같은 섹터 평균과의 차이"다.
- 결과 패널은 `with_data` 로 **child 의 avail 을 그대로** 들고 나가고, `eval_daily` 가 종목별 `datekey` 로
  승격한다. 따라서 3월 결산 분기를 4월 20일에 공시한 A 의 값은 4월 20일부터 노출되지만, 그 값에서 뺀
  섹터 평균에는 5월 중순(10-Q 마감)·6월(10-K 늦은 공시)에 공시한 동종 업체의 같은 분기 값이 들어 있다.
- 이것은 CLAUDE.md §3(PIT 불변식)의 위반이다. 효과 크기는 재지 않았다. 윈저는 1% 꼬리만 바꾸므로
  작고, 섹터 중립화는 모든 값을 바꾸므로 더 크다.
- **영향 범위:** 이 파일의 분기 팩터 32개 중 `F_SCORE`(꼬리 없음)를 뺀 31개(윈저), 그중 섹터 중립 9개(`RIC`, `GP_IT`, `OP_IT`, `ROIT`,
  `IT_TURNOVER`, `RND_*` 4개). 다른 파일: `growth.py` 26개 전부(윈저 + 섹터 중립), `acceleration.py`
  재무 가속 12개, `experimental.py`·`oap.py` 의 분기 팩터, `flow_proxy.py` 의 13F 팩터. **E안 5팩터 중
  `GP_A`, `IT_TURNOVER`, `REVENUE_GROWTH_YOY` 3개가 해당한다.**
- AUDIT B-2 의 수정 제안은 "분기 그리드 팩터는 지금처럼 꼬리를 분기 그리드에서 적용한 뒤 승격해야 한다"고
  적어 이 경로를 그대로 둔다. B-2 를 반영할 때 이 문제를 함께 다뤄야 한다.
- **수정 방향:** 분기 그리드 결과를 먼저 `to_daily`(또는 신호일)로 승격하고, 꼬리를 날짜 행 단위로 건다.
  그러면 각 날짜의 횡단면은 그날까지 공시된 값만 담는다. 수치가 바뀌므로 E안 재측정이 필요하다.

### 4.12 R&D 집약도 — `RND_FACTORS`

- 딕셔너리 컴프리헨션으로 4개를 등록한다(`RND_REVENUE`, `RND_GP`, `RND_OPINC`, `RND_NETINC`). 전부
  섹터 중립화, direction +1.
- `RND_OPINC`·`RND_NETINC` 는 분모(영업이익·순이익)가 음수일 수 있다. 적자 기업의 R&D 비율이 음수가 되어
  최하위로 가고, 흑자가 작은 기업은 값이 폭발한다. "R&D 집약도"라는 의도와 다르게 **분모 크기**가
  랭킹을 지배한다(QL-2).

### 4.13 발생액 — `AC_A`, `AC_E`

- `(netinc - ncfo) / avg_balance(assets|equity)`, direction −1. Sloan(1996) 의 현금흐름 기반 발생액이다
  (원 논문은 대차대조표 기반이지만 현금흐름 기반이 표준적인 대체다). `tests/factor/test_dsl.py` 가
  direction −1 을 고정한다.
- `AC_E` 는 자본잠식 기업에서 부호가 뒤집힌다(QL-2).
- `experimental.py::ACCRUAL_CF` 가 `AC_A` 와 분모만 다른(기말 vs 평균) 같은 신호를 또 등록한다
  (`experimental.py` 리뷰 EX-4).

### 4.14 복합 스코어 — `F_SCORE`, `ALTMAN_Z`

- `F_SCORE`: `winsor=0.0` 이라 `scoring_expr` 의 `if self.winsor:` 가 거짓 → 윈저 없음. 노트대로 이산값이다.
- `ALTMAN_Z`: `requires=("SF1", "SEP")`, 기본 윈저 1%(일별 그리드). 식과 분기 플로우 문제는
  `_composites.py` 리뷰 CM-1(High).
- 두 import 가 모듈 중간(`# noqa: E402`)에 있다. 순환 import 회피가 아니라 단순 배치다 — 상단으로 옮겨도
  `_composites` 는 `quality` 를 import 하지 않으므로 문제없다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT ID |
|---|---|---|---|
| High | `factor/dsl/registry.py::FactorSpec.scoring_expr` → `factor/dsl/expr.py::Neutralize`, `::CrossSection` (이 파일의 분기 팩터 31개) | 윈저·섹터 중립화가 **분기 그리드의 calendardate 행**에서 돌고 결과가 종목별 `datekey` 로 승격된다. 먼저 공시한 종목의 점수에 나중에 공시한 동종 업체의 같은 분기 값(분위수·섹터 평균)이 들어간다 — CLAUDE.md §3 PIT 위반. E안 5팩터 중 `GP_A`·`IT_TURNOVER`·`REVENUE_GROWTH_YOY` 가 해당한다. 크기는 미측정. AUDIT B-2 의 수정안이 이 순서를 유지하라고 적으므로 함께 고쳐야 한다. (QL-1) | 신규(B-2 관련) — 수정됨(PR fix/pit-tail-altman-ttm, `tests/factor/test_pit_tail.py`) |
| Medium | `factor/library/quality.py::DEBT_RATIO`, `::ROE`, `::ROE_TTM`, `::GP_E`, `::AC_E`, `::RETENTION`, `::RND_OPINC`, `::RND_NETINC`, `::OPINC_DEBT` | 음수·0 분모를 다루지 않는다. 자본잠식 기업은 `DEBT_RATIO`(direction −1)에서 **최상위**, `ROE` 에서 적자인데 양수가 된다. `RND_OPINC`/`RND_NETINC` 는 분모 부호·크기가 랭킹을 지배한다. `OPINC_DEBT` 는 무차입 기업을 NaN 으로 뺀다. 윈저로는 부호를 못 고친다. 분모 ≤ 0 을 NaN 으로 두는 가드가 필요하다. (QL-2) | 신규 |
| Low | `factor/library/quality.py` 모듈 docstring | "퀄리티 팩터 (36개)" 라고 적지만 이 파일은 35개를 등록한다. `quality` 카테고리 전체는 55개(`docs/factor-library.md`). (QL-3) | 신규 |
| Low | `factor/library/quality.py::VOL_52W`, `::VOL_60D` | `F.close.pct_change(1)` 이 pandas 폐기 예정 기본값(pad)에 기댄다. 상세는 `price.py` 리뷰 PR-4. (QL-4) | 신규(PR-4 와 동일 원인, 중복 집계 안 함) |
| Low | `factor/library/quality.py::ROE_TTM`, `::ROA_TTM`, `::ASSET_TURNOVER_TTM` | 4분기 합 분자를 **분기 2점 평균** 분모로 나눈다. 연간 평균(`(x_q + x_{q-4})/2`)이 정의상 맞다. 랭킹 영향은 작다. (QL-5) | 신규 |
| Low | `factor/library/quality.py::ROIC` | NOPAT 을 `ebit - taxexp` 로 근사해 영업외 세금·이연법인세가 섞이고, 세금 환급 시 NOPAT > EBIT 이 된다. (QL-6) | 신규 |
| Low | `factor/library/quality.py::GP_A`, `::EARNINGS_VOL` 등 분기 플로우 팩터 | 한 분기 플로우를 써서 계절성이 횡단면에 들어간다(4분기 행의 소매업 GP_A 상승, 계절 업종의 이익변동성 과대). TTM 판이 따로 있는 팩터는 선택의 문제지만 `EARNINGS_VOL` 은 TTM 판이 없다. (QL-7) | 신규 |
| Medium | `factor/library/quality.py::ALTMAN_Z` | 식 자체의 분기/연간 불일치. `_composites.py` 리뷰 CM-1(High, 유니버스 필터 경로)과 같은 원인이다. 팩터로서의 영향은 랭크 불변이 아니므로(X3·X5 만 1/4) Medium. (QL-8) | 신규(CM-1 과 동일 원인, 중복 집계 안 함) |
| (참고) | `factor/library/quality.py::DEBT_RATIO`, `::OPINC_DEBT` | 분자·분모 중 `debt` 만 USD 환산본(`debtusd`)이고 `equity`·`opinc` 는 벤더 원시 필드다. 외국 통화 보고 종목에서 비율이 환율만큼 틀린다. `value_price.py` 리뷰 VP-5. | 신규(VP-5 와 동일 원인, 중복 집계 안 함) |

## 6. 테스트 커버리지

- 이 파일의 팩터를 이름으로 참조하는 테스트(`grep -rn` 결과):
  - `tests/factor/test_dsl.py::TestRegistry::test_accruals_direction_is_negative` — `AC_A.direction == -1`.
  - `tests/factor/test_production.py` — `GP_A` 를 `PER_TTM`·`MOM_12_1` 과 함께 합성 컨텍스트에서 백테스트·
    walk-forward·CLI 로 돌린다(값 검증이 아니라 실행 검증).
  - `tests/factor/test_regime.py` — `VOL_` 접두 이름을 레짐 테스트에서 참조.
  - `tests/factor/test_dsl.py::TestRegistry::test_all_factors_register_without_collision` — 등록 개수 ≥ 120.
- `ROE`, `ROIC`, `IT_TURNOVER`, `RND_*`, `DEBT_RATIO`, `EARNINGS_VOL`, `F_SCORE`, `ALTMAN_Z` 등 대부분은
  **값을 검증하는 테스트가 없다.**
- `tests/factor/test_dsl.py::TestTransforms::test_sector_neutralize_removes_group_mean` 은 **일별** `close` 에
  중립화를 걸고 모양만 확인한다. 분기 그리드 중립화와 그 PIT 성질(QL-1)은 테스트되지 않는다.
- **공백(우선순위 순):**
  1. QL-1 회귀 테스트: 두 종목이 같은 분기를 다른 날 공시하는 합성 컨텍스트에서, 먼저 공시한 종목의 일별
     점수가 늦게 공시한 종목의 값에 따라 바뀌지 않아야 한다(지금은 바뀐다).
  2. 음수 자본 종목이 `DEBT_RATIO` 상위로 오지 않는지(QL-2).
  3. 등록된 전 팩터를 작은 합성 컨텍스트에서 `eval_daily(spec.scoring_expr())` 해 예외·전부 NaN·상수 패널이
     없는지 보는 스모크 테스트. `growth.py` 의 GridError(GR-1)와 `acceleration.py` 의 상수 팩터(AC-1)를 잡는다.
