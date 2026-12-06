# `src/opt_portfolio/factor/report.py` — 심층 코드 리뷰·데이터 흐름 명세

기준 커밋 `5825a3d`(브랜치 `docs/deep-file-reviews`). 코드는 실행하지 않고 읽기만으로 검토했다. 감사 ID 는
`AUDIT_MASTER.md`(2026-12-06)의 절 번호다.

## 1. 역할과 위치

- **서브시스템:** 팩터 엔진(`factor/`). 백테스트 결과를 외부 의존성 없는 단일 HTML 티어시트 문자열로 만든다. 모듈
  docstring 이 밝힌 임무는 "자기기만 방지"다 — 최상단에 판정 게이트 5개, walk-forward 가 없으면 '참고용' 배지.
- **이 모듈을 import 하는 곳:**
  - `src/opt_portfolio/factor/cli.py::cmd_report` — 함수 안에서 지연 import, `render_tearsheet` 호출 후 `Path.write_text`
  - `tests/factor/test_production.py::TestReport`
  - (`analysis/report.py` 의 `BacktestReporter` 는 레거시 VAA 의 별개 모듈이다.)
- **이 모듈이 import 하는 것:** `json`, `dataclasses.dataclass`, `datetime`(`datetime`·`timezone`), `numpy`, `pandas`,
  `opt_portfolio.factor.backtest.engine.BacktestResult`, `opt_portfolio.factor.optimize.walkforward.WalkForwardResult`.
- **격리 규칙:** 팩터 엔진 내부 import 만 한다. 다만 import 하는 `engine`·`walkforward` 가 VAA 설정 모듈
  `opt_portfolio.config` 에서 `RISK_FREE_RATE` 를 가져오므로(감사 C, 3-C) 이 모듈도 간접적으로 격리 밖 모듈에 기댄다.
  패키지 루트가 레거시 VAA 를 즉시 싣는 문제(B-10)도 그대로 받는다.
- **실행 가능성:** `opt-factor report` 서브파서에 `--tickers-file` 이 없어 `cmd_report` 가 `_pipeline` 에서 항상
  `AttributeError` 로 죽는다(A 1-5 — `fix/audit-critical-high`(PR #86)에서 수정됨). 수정 전에는 이 모듈에 닿는 경로가 테스트뿐이었다.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `render_tearsheet` | 함수 | `(result: BacktestResult, *, title: str, config_summary: dict[str, str], ic_table=None, walk_forward=None, coverage=None, universe_avg=None) -> str` | 완결된 HTML 문자열을 돌려준다. 파일 저장은 호출 측. 입력 `result.returns` 는 **일별** 순수익률, 지표는 `result.stats()`(연 252, rf 5% 차감 Sharpe·Sortino) |
| `Gate` | frozen dataclass | `name, verdict, detail, color` | 판정 게이트 한 칸. `verdict` ∈ {통과, 실패, 미실행}, `color` ∈ {good, critical, muted}(CSS 변수 이름) |
| `_judgment_gates` | 내부 | `(wf: WalkForwardResult or None) -> list[Gate]` | ① OOS Sharpe > 0.5, ② DSR > 0.95, ③ 안정성, ④ PBO(항상 미실행), ⑤ 비용 2배(항상 미실행) |
| `_scale` | 내부 | `(v, lo, hi, a, b) -> float` | 선형 사상. `hi <= lo` 면 중점 |
| `_equity_svg` | 내부 | `(equity, width=1040, height=260) -> str` | 로그 스케일 에쿼티 SVG + 크로스헤어 데이터 |
| `_drawdown_svg` | 내부 | `(equity, width=1040, height=130) -> str` | 낙폭 면적 SVG |
| `_hbar_path` | 내부 | `(x0, x1, y, h, r=4.0) -> str` | 끝만 둥근 가로 막대 path |
| `_holding_freq_svg` | 내부 | `(holdings, width=1040) -> str` | 종목별 보유 빈도 막대 |
| `_holdings_section` | 내부 | `(holdings, n_target, universe_avg) -> str` | 최근 보유 칩·퍼널·빈도 막대 |
| `_diverging_color` | 내부 | `(v, vmax) -> str` | 월수익 → rgb 보간 색 |
| `_monthly_heatmap` | 내부 | `(returns) -> str` | 일별 수익률 → 월별 복리 → 연×월 표 |
| `_fmt` | 내부 | `(v, kind) -> str` | pct / ratio / 정수 포맷, 비유한값은 "—" |
| `_CSS`·`_TOOLTIP_JS` | 상수 | 문자열 | 인라인 스타일·스크립트 |

지표 규약(타일): CAGR = (Π(1+r))^(252/T) − 1, Sharpe = (mean(r) − 0.05/252)/std(r)·√252, Sortino =
(mean(r) − 0.05/252)·252 / (std(r<0)·√252), 최대 낙폭 = min(equity/cummax − 1)(음수, 원금 시점 미포함), Calmar = CAGR /
abs(MDD). 정의는 `factor/backtest/engine.py::BacktestResult.stats` 에 있고 이 모듈은 표시만 한다. 게이트 ② 의 DSR 은
rf 미차감(A 1-1) — 같은 화면 안에서 ① 과 ② 의 규약이 다르다.

## 3. 데이터 흐름

```text
BacktestResult
  ├─ stats()             ──▶ 타일 7개 (CAGR, Sharpe, Sortino, MDD, Calmar, 평균 회전율, 리밸런싱 수)
  ├─ returns (일별)       ──▶ _monthly_heatmap: (1+r).resample("ME").prod()−1 → pivot(연×월) → 표
  │                      ──▶ span 문자열 (returns.index[0] ~ [-1])
  ├─ equity (일별)        ──▶ _equity_svg: log → 좌표 → polyline + data-points(≤ 약 400점)
  │                      ──▶ _drawdown_svg: eq/cummax − 1 → 면적
  └─ holdings (리밸런싱일 × 보유 이력 종목, 0 채움)
                         ──▶ _holdings_section: 마지막 행 칩, 퍼널, _holding_freq_svg((h != 0).mean())
WalkForwardResult or None ─▶ _judgment_gates → 게이트 카드 5개, 배지(공식/참고용), 경고 문구
ic_table (문자열 셀)      ──▶ <table>
coverage (store.coverage) ─▶ 푸터 "테이블 N행"
config_summary            ──▶ 부제 "k v · k v"
title                     ──▶ <title>, <h1>                     (이스케이프 없음)
  ▼
HTML 문자열 ── cli.cmd_report: Path(args.out).write_text(html)   (인코딩 인자 없음)
```

- 주기: 입력은 일별이고 월 히트맵만 월별로 묶는다. 연율화 252 는 `stats()` 안에 있다.
- **정렬·구간:** `walk_forward` 를 넘겨도 타일·차트·히트맵은 전부 `result`(단일 백테스트)에서 나온다. 게이트만
  `walk_forward` 를 본다. 두 입력이 같은 구간·같은 파라미터라는 검사가 없다.
- 행 탈락: `equity.dropna()`, `returns.dropna()` — NaN 행을 조용히 뺀다. 엔진 출력에는 보통 NaN 이 없다.
  `_holding_freq_svg` 는 보유 빈도 0 인 열을 뺀다(의도).

## 4. 심층 리뷰

### 4.1 `_CSS`·`_TOOLTIP_JS`

- 외부 폰트·CDN 이 없다 — docstring 의 "자기완결" 약속을 지킨다. 라이트/다크는 `prefers-color-scheme` 와
  `data-theme` 두 경로로 정의한다.
- 다크 테마에서 `--good`·`--warn`·`--serious`·`--critical` 은 재정의되지 않는다(라이트 값 그대로).
- 대비(WCAG 2.x, 손계산 상대휘도):
  - 게이트 판정 글자는 `color:var(--good)`(#0ca30c)를 쓴다. `--surface`(#fcfcfb) 대비 약 3.3:1 — 14px 굵은 글씨는
    "큰 글씨"(18.66px 굵게)가 아니므로 4.5:1 기준에 못 미친다. 같은 목적의 `--good-text`(#006300)가 이미 있는데 타일
    에서만 쓴다.
  - `.badge.official` 은 흰 글자 on #0ca30c 로 약 3.4:1.
  - `--muted`(#898781) on `--surface` 는 약 3.5:1 — 게이트 detail·부제·히트맵 범례 같은 12px 글씨에 쓰인다.
  - 히트맵 셀은 글자색 #0b0b0b 고정이라 가장 진한 빨강(#d03b3b) 셀에서 약 4.1:1, 파랑(#2a78d6) 셀에서 약 4.4:1.
- `.tile .value.pos`·`.negv` 규칙은 `.tile .value` 아래에만 걸린다. 히트맵 연간 셀이 `class="pos"`/`"negv"` 를 달지만
  스타일이 적용되지 않는다(색 구분 의도가 죽어 있다).
- 툴팁 JS: `tip.innerHTML = el.dataset.tip` 과 `tip.innerHTML = p[2]` — 데이터 문자열을 HTML 로 해석한다. 지금 들어가는
  값은 날짜·숫자·티커다. 티커가 HTML 특수문자를 담으면 그대로 마크업이 된다(§4.8).
- 크로스헤어는 `svg.viewBox.baseVal.width` 로 마우스 x 를 viewBox 좌표로 바꾸고 가장 가까운 점을 선형 탐색한다 —
  점이 약 400개라 비용이 작다.

### 4.2 `Gate`

- frozen dataclass, 필드 검증 없음. `color` 는 CSS 변수 이름이라 `"muted"` → `var(--muted)` 로 그대로 들어간다.

### 4.3 `_judgment_gates`

- `wf is None` 이면 다섯 개 모두 "미실행". `cmd_report` 는 `walk_forward` 를 넘기지 않으므로 **CLI 로 만든 티어시트는
  언제나 이 분기**다. 배지가 '참고용'이 되는 것은 의도대로다.
- `wf` 가 있으면:
  1. `oos_sharpe = wf.sharpe()` — 초과수익 Sharpe(연 252, rf 5%).
  2. `dsr = wf.deflated_sharpe()` — rf 미차감 SR 로 계산(A 1-1). 같은 화면의 ① 과 규약이 다르다.
  3. **안정성 ③:** `numeric = param_stability().select_dtypes("number")`(bool 제외). 열마다
     `(q75 − q25) / (max − min)` 을 내고 그 최댓값 ≤ 1/3 이면 통과.
     - `05-math-spec.md` 판정 절차는 "폴드 간 IQR 이 **공간의** 1/3 이내"라고 적는다. 분모는 탐색 공간의 폭이어야 한다.
       코드는 **관측된 폴드 값의 범위**(max − min)를 쓴다.
     - 그 결과: 값이 두 개뿐이면 선형 보간 사분위로 IQR = 0.5·(max − min) 이라 비율이 항상 0.5 → 실패다. 고르게
       퍼진 값도 비율이 0.5 근처다. 반대로 모든 폴드가 같은 값이면 분모 0 → NaN → "단일값"으로 통과한다. 이 게이트는
       "흔들리면 거의 항상 실패, 안 흔들리면 통과"인 이진 판정이 되어, 흔들림의 **크기**를 공간 대비로 재지 못한다.
     - 범주형 파라미터(`weighting` 등)는 아예 보지 않는다 — 폴드마다 `equal`↔`hrp` 로 바뀌어도 통과한다.
     - 폴드가 1개면(`len(numeric) <= 1`) "수치 파라미터 없음"으로 통과한다. 문구가 사실과 다르다(파라미터는 있는데
       폴드가 하나다).
  4. ④ PBO·⑤ 비용 2배는 `wf` 가 있어도 항상 "미실행"이다. `opt-factor pbo`(`cmd_pbo`)가 따로 있지만 결과를 이 화면에
     넣는 경로가 없다. 그래서 제목 "이 5개를 통과해야 전략이다" 아래 화면은 구조적으로 5개 통과를 보여 줄 수 없다.
- NaN 처리: `oos_sharpe`·`dsr` 가 NaN 이면 `> 문턱` 이 False → "실패"로 표시된다(보수적, 양호). detail 에 "nan" 이 찍힌다.
- 복잡도 O(폴드 × 파라미터).

### 4.4 `_scale`

- `a + (v − lo)/(hi − lo)·(b − a)`. `hi <= lo` 이면 중점. `v` 가 NaN·inf 면 그대로 NaN·inf 를 돌려준다.

### 4.5 `_equity_svg`

1. `eq = equity.dropna()`; `log_eq = np.log(eq)`. equity 가 0 이하이면 `-inf`·NaN 이 되어 좌표 문자열에 `nan`/`-inf`
   가 들어간다(브라우저가 polyline 전체를 버린다). 엔진 equity 가 0 이 되려면 일 수익 −100% 가 필요하다.
2. 빈 `eq` 면 `log_eq.min()` 이 `ValueError`. 다만 `render_tearsheet` 는 그 전에 `result.returns.index[0]` 에서
   `IndexError` 를 낸다.
3. x 는 관측 순서 등간격(달력 간격이 아니다 — 거래일 축). y 는 로그 범위를 높이에 사상.
4. 그리드: 배수 1, 1.25, 1.5, 2, 3, 5 중 범위 안의 것만 그린다. 1 미만(손실 구간)이나 5 초과에는 선이 없다. 주석
   "25/50/100% 수익 수준선"은 실제 목록과 맞지 않는다. 장기 백테스트(예: 20배)면 위쪽 대부분에 눈금이 없다.
5. 연도 눈금: `Series(range(len(eq)), index=eq.index).resample("YS").first().dropna()` — 각 해의 첫 관측 위치. 인덱스가
   `DatetimeIndex` 가 아니면 `TypeError`.
6. 툴팁 점: `step = max(1, len//400)` 로 솎는다. `data-points='…json…'` 은 작은따옴표 속성이다. JSON 안에 `'` 가 없으므로
   (날짜·숫자·`<br><b>` 뿐) 속성이 깨지지 않는다. HTML 속성 안의 `<b>` 는 유효하다.
7. 엔진 `equity = (1 + net).cumprod()` 는 원금 시점(1.0)을 앞에 붙이지 않는다. 차트의 첫 점은 첫날 수익 반영 후 값이다.
   TAA 가 같은 이유로 고친 결함(`docs/taa/01-results.md` §4-5·§4-6)과 같은 규약 차이다. 엔진의 첫날은 보통 수익 0
   (첫 리밸런싱 전, A 1-3)이라 실제 영향은 작다.
- 복잡도 O(D), 출력 크기 O(D) (일별 7,000점이면 polyline 약 100KB).

### 4.6 `_drawdown_svg`

- `dd = eq/cummax − 1`, `lo = dd.min()`. `lo == 0`(낙폭 없음)이면 `_scale` 이 중점을 돌려 평평한 선이 된다. 라벨은
  `{lo:.0%}` — 반올림으로 −0.4% 는 "−0%" 로 보인다.
- 원금 시점이 없으므로 첫날 손실은 낙폭에 안 잡힌다(§4.5-7, 엔진 규약). `stats()` 의 최대 낙폭 타일도 같다.
- 빈 `eq` 면 `dd.min()` 이 NaN, `xs[0]` 이 `IndexError`.

### 4.7 `_hbar_path`

- 반지름을 `min(r, 막대 길이, h/2)` 로 줄여 짧은 막대에서도 path 가 꼬이지 않는다. 길이 0 이면 직사각형 path.

### 4.8 `_holding_freq_svg`

- `freq = (holdings != 0).mean()` — 리밸런싱 **행** 중 보유한 비율이다. 리밸런싱 간격이 같으면 기간 비율과 같지만,
  `continue` 로 건너뛴 리밸런싱(엔진의 후보 0, A 1-14)은 행이 없어 분모에서 빠진다. 문구 "100% = 전 구간 보유"는
  근사다.
- 엔진의 `holdings` 는 `DataFrame(holdings_log).T.fillna(0.0)` 이라 NaN 이 없다 — `!= 0` 이 NaN 을 보유로 세는 함정은
  지금 입력에서는 생기지 않는다.
- 티커를 `<text>{ticker}</text>` 와 `data-tip="{ticker}<br>…"` 에 이스케이프 없이 넣는다. `data-tip` 은 JS 가
  `innerHTML` 로 쓴다. 티커에 `"`·`<`·`&` 가 있으면 속성이 깨지거나 마크업으로 해석된다. Sharadar 티커는 보통 영숫자·
  `.`·`-` 라 실제 위험은 낮다.
- 높이는 종목 수에 비례한다(행당 22px). 전 기간 등장 종목이 수백 개면 SVG 가 수천 픽셀 높이가 된다 — 상한이 없다.

### 4.9 `_holdings_section`

- `holdings.empty` 면 빈 문자열.
- `latest = holdings.iloc[-1]` 의 양수 비중을 칩으로 보여 준다. 칩 비중은 **목표 비중**이고 타이밍 익스포저(0 이면
  현금)를 반영하지 않는다.
- **퍼널의 첫 숫자:** `holdings.shape[1]` 을 "후보"라고 표시한다. 엔진 `holdings` 의 열은 **한 번이라도 보유한 종목**
  이므로 이 값은 퍼널 마지막의 "전 기간 등장"(`n_unique`)과 같다(가중치가 0 인 열이 없으면). 그래서 퍼널이
  "150 후보 → 필터 통과 평균 3,000 → 매 리밸런싱 30종목"처럼 앞 숫자가 뒤 숫자보다 작은, 의미 없는 순서가 된다.
- `universe_avg` 가 0.0 이면 falsy 라 퍼널 단계가 빠진다(0 이면 표시할 이유가 더 크다).

### 4.10 `_diverging_color`

- `t = min(abs(v)/vmax, 1)` 로 중립 (240,239,236) 과 극색을 선형 보간한다. 비유한값·`vmax <= 0` 이면 `var(--grid)`.
  `vmax` 가 NaN 이면 `vmax <= 0` 이 False 이고 `t = min(nan, 1.0)` 이 NaN 이 되어 `round(nan)` 이 `ValueError` 를 낸다 —
  호출부(§4.11)는 유한 셀이 하나라도 있을 때만 부르므로 `vmax` 는 유한하다.
- 주석은 "다크에서도 판독 가능하도록 고정 헥스"라고 하지만 글자색 #0b0b0b 고정과 함께 다크 테마 페이지에 밝은 셀이
  박히는 구조다(가독성은 유지된다).

### 4.11 `_monthly_heatmap`

1. `monthly = (1 + r.dropna()).resample("ME").prod() − 1` — 일별 수익을 월별로 복리. 첫·끝 부분월도 한 달로 표시된다.
2. `pivot_table(index="y", columns="m", values="r")` — 연×월. `pivot_table` 의 기본 집계 `mean` 은 (연, 월) 당 값이
   하나라 무해하다.
3. `vmax = nanquantile(abs(pivot), 0.95) or 0.05` — 95% 분위로 색 범위를 잡는다. 분위가 0 이면 0.05.
4. 셀: 유한하면 `data-tip` + 배경색 + `{v·100:+.1f}`, 아니면 빈 칸.
5. 연간 = 그 해 월수익의 복리. 부분 연도도 그대로 복리라 "연간 수익률"이 아니라 "그 해 관측 구간 수익률"이다.
- 복잡도 O(D + 연수 × 12).

### 4.12 `_fmt`

- `np.isfinite(v)` 가 False 면 "—". `kind` 가 pct·ratio 가 아니면 천 단위 구분 정수. `v` 가 `None` 이면
  `np.isfinite(None)` 이 `TypeError` — `stats.get(..., np.nan)` 이 기본값을 주므로 도달하지 않는다.

### 4.13 `render_tearsheet`

1. `stats = result.stats()` — 관측 2 미만이면 `{}` 이고 타일이 전부 "—" 가 된다.
2. 배지: `walk_forward is not None` 이면 "공식 — walk-forward OOS". **그러나 타일·차트·히트맵은 `result` 에서만
   나온다.** 호출자가 단일 백테스트 `result` 와 walk-forward 객체를 함께 넘기면, 단일 백테스트 숫자 위에 "공식 OOS"
   배지가 붙는다. 이 모듈의 임무(자기기만 방지)와 정면으로 어긋나는 잠복 경로다. 지금 호출부(`cmd_report`)는
   `walk_forward` 를 넘기지 않아 발현되지 않는다.
3. 게이트 HTML — `g.name`·`g.verdict`·`g.detail` 은 이 모듈이 만든 문자열이다.
4. 타일 7개. `"negv"` 클래스는 pct 이면서 음수일 때만. NaN 은 `< 0` 이 False.
5. `config_html` — `config_summary` 의 키·값을 이스케이프 없이 넣는다.
6. `ic_html` — `ic_table` 의 열 이름·셀을 이스케이프 없이 넣는다. 팩터 라이브러리에 `label="R&D / 시가총액"`
   (`factor/library/experimental.py`)이 있다. `&D` 는 정의된 엔티티가 아니라 브라우저가 글자 그대로 보여 주지만, HTML
   으로는 부적합하다. 호출부 `cmd_report` 는 `t` 열을 **문자열**(`f"{t:.2f}"`)로 만든 뒤 `sort_values("t")` 하므로
   정렬이 사전식이다("10.50" < "2.30", 음수 처리도 틀린다). 표의 순서가 t 값 순서가 아니다.
7. `coverage_html` — `r.rows` 가 0 인 테이블은 뺀다.
8. 경고 문구는 '참고용'일 때만.
9. `generated` 는 UTC 현재 시각 — 같은 입력이어도 출력 바이트가 매번 다르다(재현 가능성 비교 시 이 줄을 빼야 한다).
10. `span = returns.index[0] ~ [-1]` — 빈 `returns` 면 `IndexError`.
11. **`n_target` 계산:** `int(stats.get("n_stocks_target", 0)) or int((holdings != 0).sum(axis=1).max() or 0)`.
    - `BacktestResult.stats()` 는 `"n_stocks_target"` 키를 만들지 않는다 — 앞쪽은 항상 0 이고 죽은 분기다.
    - `holdings` 가 비어 있으면(리밸런싱이 한 번도 성사되지 않은 결과) `.max()` 가 NaN, `NaN or 0` 은 NaN(참값),
      `int(NaN)` 은 `ValueError` 다. `_holdings_section` 이 빈 보유를 처리하기 **전에** 인자를 계산하다 죽는다.
12. HTML 골격: `<meta charset>` 로 시작하고 `<!DOCTYPE html>`·`<html lang>`·`<head>`·`<body>` 가 없다. 브라우저는
    doctype 이 없으면 **쿼크 모드**로 렌더한다. `lang` 이 없어 스크린리더가 한국어 텍스트를 잘못된 언어로 읽을 수 있다.
13. **이스케이프:** `title` 이 `<title>`·`<h1>` 에 그대로 들어간다(A 3-7). 같은 계열로 `config_summary`·`ic_table`·
    `coverage` 테이블 이름·티커(`data-tip` → `innerHTML`)도 이스케이프가 없다. 입력이 로컬 CLI 인자·내부 데이터라 위험은
    낮지만, 공개 산출물로 배포하는 파일이므로 `html.escape` 를 일괄 적용하는 편이 맞다.
14. **파일 출력:** 이 함수는 문자열만 돌려준다. `cmd_report` 의 `Path(args.out).write_text(html)` 은 `encoding` 을 주지
    않아 로케일 기본 인코딩을 쓴다. 리눅스 UTF-8 로케일(또는 C 로케일 강제 UTF-8)에서는 문제없지만, cp949 같은 로케일에서는
    "⚠️" 등 문자에서 `UnicodeEncodeError` 가 난다. `<meta charset="utf-8">` 선언과 실제 바이트가 어긋날 수 있다.
    덮어쓰기 확인·원자적 쓰기(임시 파일 후 rename)도 없다. docstring 의 "불변 HTML 파일"은 같은 경로에 다시 쓰면
    지켜지지 않는다.
- 복잡도 O(D + 보유 종목 수 + IC 행 수). 출력 크기는 일 수에 선형.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Medium | `factor/report.py::_judgment_gates` | 안정성 게이트 ③ 의 분모가 `05-math-spec.md` 의 "공간"(탐색 범위)이 아니라 관측된 폴드 값 범위다. 값이 둘 이상 다르면 IQR/범위가 약 0.5 라 거의 항상 실패하고, 모두 같으면 통과하는 이진 판정이 된다. 범주형 파라미터는 보지 않고, 폴드 1개를 "수치 파라미터 없음"으로 통과시킨다 | 신규-1 |
| Medium | `factor/report.py::render_tearsheet` | `walk_forward` 가 있으면 "공식 — walk-forward OOS" 배지를 붙이지만 타일·차트·히트맵은 단일 백테스트 `result` 에서 나온다. 두 입력의 일치를 검사하지 않는다. 현재 호출부가 `walk_forward` 를 넘기지 않아 잠복 상태다. 공식 배지일 때는 `wf.oos_returns` 로 지표·차트를 만들어야 한다 | 신규-2 |
| High | `factor/cli.py::cmd_report`(이 모듈의 유일한 운영 호출부) | `--tickers-file` 인자가 없어 `opt-factor report` 가 항상 `AttributeError` 로 죽는다. 이 모듈은 테스트로만 실행된다 | A 1-5 — 수정됨(PR #86) |
| Low | `factor/report.py::render_tearsheet` | `title` 이스케이프 없음. 같은 계열로 `config_summary`·`ic_table` 셀(`R&D / 시가총액`)·`coverage` 이름·티커(`data-tip` → JS `innerHTML`)도 이스케이프 없음 | A 3-7 (범위 확장) |
| Low | `factor/report.py::render_tearsheet` | 보유 기록이 비면 `int((holdings != 0).sum(axis=1).max() or 0)` 이 `int(NaN)` → `ValueError` 로 죽는다. 앞쪽 `stats.get("n_stocks_target")` 은 `stats()` 가 만들지 않는 키라 죽은 분기다 | 신규-3 |
| Low | `factor/report.py::_holdings_section` | 퍼널 첫 숫자 "후보"가 `holdings.shape[1]`(한 번이라도 보유한 종목 수)라 마지막 "전 기간 등장"과 같은 값이다. 후보 수가 아니다 | 신규-4 |
| Low | `factor/report.py::_judgment_gates` | ④ PBO·⑤ 비용 2배는 `wf` 가 있어도 항상 "미실행"이다. `cmd_pbo` 결과를 넣을 경로가 없어 "5개를 통과해야 전략이다" 화면이 구조적으로 완전 통과를 보일 수 없다. ① 은 rf 차감, ② 는 rf 미차감(A 1-1)으로 한 화면 안 규약이 다르다 | 신규-5 (② 규약은 A 1-1) |
| Low | `factor/report.py::render_tearsheet` | `<!DOCTYPE html>`·`<html lang="ko">` 가 없어 쿼크 모드로 렌더되고 문서 언어가 선언되지 않는다 | 신규-6 |
| Low | `factor/report.py::_CSS` | 대비 부족: 게이트 판정 `--good` 글자(약 3.3:1, `--good-text` 미사용), 공식 배지(약 3.4:1), `--muted` 12px 글자(약 3.5:1), 히트맵 극단 셀(약 4.1~4.4:1). 다크 테마는 상태색을 재정의하지 않는다 | 신규-7 |
| Low | `factor/report.py::_monthly_heatmap` | 연간 셀의 `pos`/`negv` 클래스는 CSS 선택자가 `.tile .value` 아래로 한정되어 적용되지 않는다 | 신규-8 |
| Low | `factor/cli.py::cmd_report` | `Path.write_text(html)` 에 `encoding="utf-8"` 이 없다. 같은 경로 덮어쓰기·원자적 쓰기 보호도 없다 | 신규-9 |
| Low | `factor/cli.py::cmd_report` | IC 표의 `t` 를 문자열로 만든 뒤 정렬해 사전식 순서가 된다. 티어시트의 IC 표 순서가 t 값 순서가 아니다(`cmd_validate` 는 숫자로 정렬해 맞다) | 신규-10 |
| Low | `factor/report.py::_equity_svg` | 그리드 배수가 1~5배로 고정되어 손실 구간(1 미만)과 5배 초과 구간에 눈금이 없다. 주석("25/50/100%")이 목록과 다르다. 0 이하 equity 는 `log` 가 비유한값을 내 polyline 이 깨진다 | 신규-11 |
| Low | `factor/report.py::_drawdown_svg` | 엔진 equity 에 원금 시점이 없어 첫날 손실이 낙폭에서 빠진다. TAA 가 고친 규약(`01-results.md` §4-5·§4-6)과 다르다. 엔진 첫날은 보통 수익 0 이라 영향은 작다 | 신규-12 |

신규 Critical·High 는 없다(High 1건은 기존 A 1-5, PR #86 에서 수정됨).

## 6. 테스트 커버리지

- `tests/factor/test_production.py::TestReport::test_tearsheet_renders_gates_and_charts` — 합성 컨텍스트로 파이프라인을
  돌려 `render_tearsheet` 를 부르고, "판정 게이트"·"미실행"·"참고용"·"사용 금지" 문구, `<svg` 2개 이상, "월별 수익률",
  파일 쓰기 가능을 확인한다. `walk_forward=None` 경로 하나만 다룬다.
- 빈틈:
  - `walk_forward` 가 있는 경로(게이트 ①~③ 의 통과·실패, 안정성 계산, 공식 배지)를 검사하는 테스트가 없다.
  - 빈 보유(`ValueError`), 빈 수익률, 0 이하 equity, 이스케이프(특수문자 제목·티커) 테스트가 없다.
  - `cmd_report` 자체를 부르는 테스트가 없다 — A 1-5 가 오래 남은 이유였다(PR #86 이 파서 대조 테스트를 추가했다). 감사의 제안대로 모든 서브커맨드를
    `main([...])` 로 파싱만 해 보는 스모크 테스트가 이 모듈의 실행 경로도 지킨다.
  - 생성 HTML 의 정적 검증(doctype, 속성 따옴표 균형)이 없다.
