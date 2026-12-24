# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed — 데이터 무결성 (2026-12-24 리뷰)

- **SEC 시총**: 분할 뒤 다음 공시까지 시총이 분할 비율만큼 틀렸다(10:1 이면 1/10). 주식수 기준일 뒤의 분할을 곱한다.
- **SEC 분기 값**: 누적 차감에 같은 태그끼리만 쓴다. 총매출에서 세후 매출을 빼 4분기 매출이 두 배가 될 수 있었다.
  이 두 건은 `--provider sec` 로 만든 스토어를 다시 적재해야 반영된다.
- **가격 증분 적재**: 재조정 계수를 정할 수 없는데 새 날짜를 이어 붙이는 종목은 넣지 않고 매번 알린다. 옛 구현은
  넣으면서 증거를 덮어 다음 적재부터 조용했다. 저가주는 소수 셋째 자리 반올림을 감안해 판정한다. 여러 청크로 나뉜
  전체 재적재에서 계수를 두 번 곱하던 것도 막는다.
- 다른 회사에 재사용된 티커(`permaticker` 변경), 읽지 못한 DAILY 시총, 100일 넘게 갱신되지 않은 지수 편입 이력을
  경고한다.
- 위험·수익 그림의 팩터 전략 점을 공개 수익률 파일에서 계산한다. 초소형주(방어 ON) 점이 −16.42% / −96.2% 로 적혀
  있었는데 파일의 값은 −12.8% / −99.2% 다. README 성과 표도 파일과 대조하는 테스트를 넣었다.

### Performance (2026-12-25 리뷰)

- 백테스트의 리밸런싱마다 그날까지의 수익률 이력 전체를 복사하던 것과 팩터 중립화가 날짜마다 pandas 프레임을
  만들던 것을 없앴다. 백테스트 결과는 일곱 비중 방식 모두에서 바이트 단위로 같다.

### Fixed — 첫 사용 (2026-12-25 리뷰)

- **가이드의 첫 적재 명령(TICKERS 벌크 CSV)이 죽던 것**을 고쳤다. 벤더의 `permaticker` 는 숫자인데 테스트 데이터만
  문자열이었다.
- 데이터 부족·쓰기 권한·깨진 스토어·팩터 이름 오타·모르는 비중 스킴과 주기는 트레이스백 대신 한 줄로 알린다.
- `holdings --current` 의 계획이 비중을 줄이거나 늘릴 종목을 `유지` 로 적던 것을 `축소`·`확대` 로 적는다.

### Removed·Changed (2026-12-25 리뷰 — 중복·죽은 코드)

- `scripts/factor_lab.py --tickers-file` 이 쉼표로 나눈 파일에서 종목 대부분을 조용히 버리던 것을 고쳤다(CLI 와 같은
  읽기). 열 `turnover` 는 `rank_change` 로 이름을 바꿨다 — `validate` 의 회전율과 다른 값이다.
- `scripts/run_backtests.sh` 가 저장소의 `configs/` 를 기본으로 쓴다(예전: `~/data/configs` 사본).
- TUI "데이터 상태" 가 생존편향 경고를 보여 준다. `ingest --provider sec --tables ""` 는 전부 적재하지 않고 멈춘다.
- 데모의 `oos_returns.csv` 는 내용이 JSON 이라 `oos_returns.json` 으로 바꿨다.
- 쓰는 곳이 없는 `weights_for_regime`·`FactorRegistry.available`·`scripts/update_readme_performance.py` 를 지웠다.
  `current_holdings` 는 `config` 를 반드시 받는다.

### Packaging (2026-12-25 리뷰)

- **pandas 3 에서 기본 유니버스(시점 기준 S&P 500)를 만들 때 죽던 것**을 고쳤다(`assignment destination is
  read-only`). 새로 설치하면 pandas 3 이 깔리는데 CI 는 잠긴 2.3 으로만 돌아 드러나지 않았다.
- `pandas` 하한을 2.2.0 으로 올렸다. 2.0·2.1 은 설치되지만 `opt-factor demo` 부터 `Invalid frequency: QE` 로 죽었다.
  CI 가 PR 마다 하한 버전으로, 머지 뒤와 매주 최신 버전으로 전체 테스트를 돈다.
- wheel 에 `py.typed` 를 넣어 패키지를 import 하는 쪽에서도 타입 힌트가 쓰인다. sdist 에서 단독으로 돌지 않는 테스트와
  내부 문서를 뺐다.

### Docs (2026-12-24 리뷰)

- 적재 안내대로 하면 생존편향 스토어가 만들어지고 `optimize` 가 SPY·`sp500` 이 없어 멈추던 것을 고쳤다
  (`--universe store`, `sp500` 테이블, `ensure_benchmark.py`). 기본 유니버스 키 `index_membership` 을 설정 표에
  넣고, 채택된 전략이 있는 것처럼 읽히던 문장과 끝난 일을 다음 할 일로 적은 ROADMAP 을 고쳤다.
- 문서의 `opt-factor` 명령이 실제 옵션과 맞는지, 설정 표에 빠진 키가 없는지 테스트가 본다.

### Security (2026-12-24 리뷰)

- `opt-portfolio` 와 README 가 아직 등록되지 않은 PyPI 이름(`portfolio-research[vaa]`) 대신 저장소에서 설치하게
  안내한다. 첫 릴리스(#99) 전에 누가 그 이름을 선점하면 안내를 따른 사용자가 남의 코드를 실행한다.
- 릴리스 워크플로는 `main` 에 있는 커밋의 태그만 올린다. twine 버전을 고정했다.
- dependabot PR 은 `develop` 으로 오고, 나온 지 7일 지난 버전만 받는다.
- 커밋 신원 검사가 범위 오류를 삼키고 0개를 본 채 통과하던 것을 고쳤다.
- 응답 헤더가 깨졌을 때 `urllib3` 경고에 API 키가 남던 것을 가린다.

### Added — 절대 규칙을 고정하는 테스트 (2026-12-24 변이 검사)

- 폴드 팩터 선택의 학습 끝, 레짐 IC 지연, 공식 경로의 비용·타이밍·유니버스, CLI 가 넘기는 옵션을 망가뜨려도
  통과하던 자리에 테스트를 넣었다(`tests/factor/test_absolute_rules.py`). 방어 장치를 끈 공개 설정 17개에
  이유(`_note`)를 적고, 이유 없는 설정이 들어오면 실패한다.
- xfail 은 엄격 모드다 — 결함이 고쳐지면 실패로 알린다.

### Fixed — 조용히 끝나던 실패 (2026-12-24 리뷰)

- **`ingest --provider sec`**: 생존편향 표시를 첫 행보다 먼저 남긴다. 옛 구현은 중간에 죽으면 표시 없는 편향
  스토어를 남기고 재실행도 거부했다. 429·5xx·연결 실패는 최대 5회 재시도한다. 차단 페이지를
  `company_tickers.json` 으로 저장하지 않는다.
- **`ingest`**: 요청한 티커 중 행이 하나도 오지 않은 수와 예시를 알린다. CSV 에 하나도 없으면 실패한다.
- **벤치마크가 종목 가격보다 5거래일 넘게 일찍 끝나면 멈춘다**(`BENCHMARK_MAX_LAG_DAYS`,
  `scripts/ensure_benchmark.py` 도). 옛 구현은 경고 없이 마지막 판정을 계속 썼다.
- **`--out` 디렉터리는 계산 전에 확인하고** 산출물은 임시 파일로 쓴 뒤 바꾼다. `backtest --out` 은 받기만 하고
  무시하던 옵션이었다 — 이제 통계 JSON 을 쓴다.
- **`holdings --current`**: 티커를 대문자로 맞추고 중복·빈 비중을 거부한다. 소문자 티커는 전량 매도 후 재매수
  계획(회전율 100%)이 됐다. 후보에 없는 보유 종목은 경고한다.
- **`scripts/run_backtests.sh`** 는 실패한 작업이나 모르는 `JOBS` 이름이 있으면 1 로 끝난다.
- 없는 설정·CSV 파일과 잘못된 날짜는 한 줄 메시지로 알리고, 빈 스토어 파일을 만들지 않는다.

### Fixed — 살 수 없는 종목이 점수를 바꾸던 문제 외 (2026-12-24 리뷰)

- **팩터 횡단면(윈저·중립화·순위·IC)을 그날 유니버스 안에서만 계산한다**(`FactorPipeline.eligible`). 옛 구현은
  패널에 실린 전 종목으로 순위를 매긴 뒤 선정 때만 유니버스를 걸었다. 팩터가 둘 이상이면 나중에 지수에
  들어올 종목이 지금 구성종목의 합성 점수를 바꿨다 — 구성을 통한 look-ahead 다. "후보를 좁혀도 결과가 같다"
  는 아래 항목의 설명도 이제야 점수까지 성립한다. **모든 다중 팩터 설정의 수치가 바뀌며, 게시 수치는 수정 전
  값이고 다시 재지 않았다.**
- **벤치마크(SPY)는 종목으로 담기지 않는다.** 지수 조건도 시총 밴드도 없는 설정에서 필터를 통과했다.
- **팩터 선택과 레짐 가중의 최소 관측을 유효 IC 수로 센다.** 그리드 행 수로 세어 IC 가 한 달뿐인 팩터가
  60 달짜리를 이겼다. 히스토리 부족(`unknown`) 구간은 레짐으로 치지 않고 1/N 을 쓴다.
- **뒤 분기보다 늦게 공시된 분기는 뺀다**(경고). `ttm`·`yoy` 가 전제하던 공시 순서를 스토어가 보장한다. 지금
  Sharadar 스토어에는 그런 행이 없어(655,108 행 중 0) 결과가 같다.

### Fixed — 타이밍 오버레이가 종목 신호와 같은 날 체결한다 (#145)

- **노출 전환을 판정 다음 날 종가에 체결한다**(`engine.EXPOSURE_LAG_DAYS = 2` — t 판정, t+1 체결, t+2 수익).
  옛 시프트 1 은 판정한 그날 종가에 거래한 셈이라 종목 신호보다 하루 빨랐다(낙관 쪽, #100 리뷰 M4). 타이밍을
  켠 모든 설정의 수치가 바뀐다. 게시된 E안 수치는 이 수정 전 값이고 다시 재지 않았다.
- **전환·리밸런싱 비용과 회전율은 체결일(t+1)의 체결 후 노출로 잰다.** 첫 편입일에 전환이 겹쳐도 사지 않은
  포트폴리오에 비용을 물지 않고, 구간 마지막 날에 체결한 전환도 비용을 문다.

### Changed — 시점 기준 지수 편입이 기본 유니버스 (#145)

- **`universe.index_membership` 기본값이 `"sp500"` 이다.** 그날 실제 S&P 500 구성종목만 후보다. 분기
  스냅샷 사이는 편입·편출 이벤트로 굴리고(스냅샷 114개 전부에서 어긋남 0), 첫 스냅샷 이전은 이벤트를
  거꾸로 되돌린다. 이력이 없으면 `MissingDataError` 로 멈춘다. 옛 "한 번이라도 편입" 은
  `"sp500_ever"` 로만 고를 수 있고 쓸 때마다 경고한다. 시총 밴드 설정은 `index_membership: null` 을 명시한다.
- **`--tickers-file` 없이 돌리면 후보를 스토어에서 유도한다** — 유니버스 조건(지수·시총·주가)을 하루라도
  만족한 보통주. 손실 없는 상위집합이라 결과를 바꾸지 않고 패널만 줄인다. 옛 고정 목록(`universe_quantus.txt`
  등)은 이 상위집합보다 작았다(밴드에 잠깐 든 보통주 9,913개 중 3,063개 누락). `--tickers-file` 을 쓰면 경고한다.
- 임시 스크립트 `scripts/pit_sp500_sensitivity.py` 는 지웠다. 같은 E안을 엔진 옵션으로 재면 Sharpe
  0.347 · DSR 0.234 다(스크립트 0.327 — 차이는 스냅샷 사이 이벤트 반영과 1998년 이전 처리).

### Fixed — 구 VAA OU 예측의 두 결함 (3-K)

- **시뮬레이션이 지평을 끝까지 걷는다.** `OUForecaster.simulate`·`simulate_momentum_ou` 가
  `range(1, forecast_days)` 로 21일 지평을 20걸음만 걸었고, 예측 프레임은 현재값 열을 첫 미래 영업일로
  라벨했다. 이제 0열(현재) + 지평 걸음이고, 예측 프레임은 미래 열만 싣는다. `simulate(..., return_paths=True)`
  의 경로는 열이 하나 늘어 `(시뮬레이션 수, 지평 + 1)` 이다.
- **μ 를 클립 전 기울기로 계산한다.** 0.999 로 클립한 기울기와 클립 전 절편을 섞어 μ = 1000×절편이
  됐다(0..99 추세의 회귀 목표가 1000). 클립 전 기울기가 `SLOPE_MAX` 이상(단위근 근처)이면 표본 평균을 쓴다.
  `calibrate` 결과에 `raw_slope` 가 더해졌다.
- 구 VAA 의 OU 전략(1·3·6개월 예측) 선택 결과가 바뀔 수 있다(2026-12-20 사용자 결정). 현 동작을 고정하던
  테스트는 지우지 않고 고친 기대값과 이유를 주석으로 남겼다. CHANGELOG 의 Known issues 항목은 지웠다.

### Removed — 고아 FMP 어댑터 (원장 D-1)

- **`factor/data/fmp.py` 를 지웠다**(2026-12-20 결정). 어떤 `ingest` 경로에도 연결되지 않은 모듈이었고,
  Sharadar 밖 보조 데이터라는 목적은 무료 SEC 제공자(`factor/data/sec.py`)가 대신한다. 그것만 쓰던 것도
  함께 지웠다: `estimates` 테이블·`PITStore.upsert_estimates`, 스키마의 `FMP` 원천과 `fmp` 벤더 매핑,
  `short_interest`·`eps_growth_fwd`·`eps_est_fwd` 필드, `PEG_FWD`·`SHORT_INT_CHG`·`INST_SHORT_COMBO`
  팩터(155 → 152개 — 데이터가 없어 한 번도 활성화된 적이 없어 IC 스캔 시도 수는 그대로다),
  `Settings.fmp_api_key`. 원장의 blocked 8행(D-1, FMP-4~8, PV-5·SC-2, SC-3)은 삭제로 닫혔다.
  기존 스토어의 `estimates` 테이블·`prices.short_interest` 컬럼은 남아 있어도 무시된다.

### Changed — 구 VAA 의존성을 선택 extra `vaa` 로 (#99)

- **기본 설치가 가벼워졌다.** 구 VAA 만 쓰는 `yfinance`·`matplotlib`·`python-dateutil` 을
  `portfolio-research[vaa]` 로 옮겼다. 팩터 엔진(`opt-factor`)·TAA 는 extra 없이 돈다.
- `opt-portfolio` 는 extra 가 없으면 트레이스백 대신 `install portfolio-research[vaa]` 안내를 내고 코드 1 로
  끝난다(`ui.entry`). `make install`·CI 의 typecheck·test 잡은 `--extra vaa` 로 레거시 경로를 계속 시험하고,
  `scripts/check_wheel.sh` 는 기본 설치(안내 확인)와 `[vaa]` 설치(메뉴 기동)를 둘 다 본다.

### Changed — TAA PBO 를 초과수익 Sharpe 순위로 (#120)

- **TAA PBO 도 Sharpe·DSR 과 같은 초과수익(월 rf/12) 순위로 잰다**(`taa.evaluate.taa_pbo`, 2026-12-20
  결정). 원수익률 순위는 변동성이 다른 구성 사이에서 IS 최적을 바꿔 실제 선택 규칙이 아닌 것을 쟀다.
  게시값 0.897 → **0.778**(BAA 6개 0.897 → 0.877). 0.5 관문 위라 "채택 0개" 결론은 그대로다.

### Changed — E안 재측정: 관문 탈락 (#100)

- **E안을 감사 수정 후 다시 쟀고, 관문을 넘지 못한다.** 고정 목록(`universe_sp500_ever.txt`)으로 재면
  CAGR 19.56% · Sharpe 0.881 · DSR 0.968 이다. 하지만 그 목록은 S&P 500 에 한 번이라도 든 종목 전부라
  미래 편입 정보다(보유의 32% 만 그날 구성종목이었다). 시점 기준 편입으로 재면 CAGR 8.84% · Sharpe 0.327 ·
  DSR 0.206 으로 SPY 에 진다. README 표제·그림을 이 값으로 바꿨고, 튜닝은 하지 않았다.
  재현은 당시 `scripts/pit_sp500_sensitivity.py`(#145 에서 엔진 옵션으로 대체), 산출물은 `results/remeasure-2026-12/` 에 있다.
- `results/oos/oos_lean_timed_{train5,slip50}.json` 을 재측정 실행으로 바꿨다. 전략 탐색 PBO 는 0.283 이고,
  감사 전 산출물과 섞여 판정 불가로 표기한다. `strategy_search_cost.py` 는 관문 상수를 공유하고
  초과수익 순위 PBO(0.313)도 출력한다. `make_readme_charts.py` 는 저장소 `results/` 를 먼저 읽는다.
- EN-3 · CM-4 는 측정한 뒤 wontfix 로 정했다(원장 참고).

### Changed — PyPI 배포 준비 (#99)

- **배포 이름을 `portfolio-research` 로(결정 D2).** import 경로 `opt_portfolio` 와 콘솔 스크립트
  (`opt-factor`·`opt-factor-tui`·`opt-portfolio`)는 그대로다. 작성자·프로젝트 URL 의 자리표시자를 실제 값으로.
- **`release.yml` 이 trusted publishing(OIDC)으로 올린다.** 태그 → 빌드·검사 → TestPyPI → TestPyPI 에서
  설치 확인 → PyPI → 깨끗한 러너에서 `uvx --from portfolio-research opt-factor --help` → GitHub Release.
  `id-token: write` 는 두 publish 잡에만 있다. 아직 아무것도 배포하지 않았다.

### Fixed — 원장 밖 후속 (#120)

- **DAILY(mcap·ev) 미적재를 조립 단계에서 잡는다(SC-4 잔여).** 팩터 `requires` 는 mcap 을 "SEP" 로
  묶어 구독 검사가 DAILY 누락을 못 봤고, 시총 팩터·시총 가중이 빈 시총 위에서 조용히 빠졌다. 이제
  `PITStore.build_context` 가 요청 범위에 가격은 있는데 DAILY 값이 한 칸도 없으면 `MissingDataError` 를
  던지고, DAILY 가 가격보다 일찍 끝나면 경고한다. `requires` 는 바꾸지 않았다 — 바꾸면 `subscribed` 가
  SF1·SEP 뿐인 설정에서 팩터가 빠져 게시 수치가 움직인다. 배치 사이 '최초 공시 우선'이 적재 순서에
  의존한다는 것(ST-13)과 운영 수칙을 `04-data-contract.md` §2 에 적었다.
- **DSL 분기 이동을 달력 분기 단위로(QO-3 의 DSL 쪽).** `ttm`·`qoq`·`yoy`·`accel`·`lag` 가 행 단위로
  움직여, 분기 행이 빠진 컨텍스트에서 조용히 더 먼 분기와 비교·합산했다. 라이브러리(#107)와 같은 헬퍼로
  고쳤다. 전 종목 컨텍스트의 게시 수치는 바뀌지 않을 것으로 보지만 재측정(#100)에서 확인한다.
- **필요한 분기 필드만 싣는다(B-9 호출 쪽).** `opt-factor` 와 연구 스크립트가 팩터·유니버스 필터가 읽는
  분기 필드만 스토어에서 싣는다(`Expr.required_fields`·`registry.context_fields`·`cli.strategy_fields`).
  필드가 빠지면 `MissingDataError` 로 멈추고, 도출할 수 없는 팩터가 끼면 경고 후 전 필드를 싣는다.

### Fixed — 감사·리뷰 잔여 발견 (2026-12-07, #103~#119)

[발견 원장](docs/superpowers/plans/2026-12-07-findings-ledger.md) 318행을 모두 닫았다 — fixed 280(앞선
#86·#88·#89 의 20행 포함), no-longer-applies 3, wontfix 12, blocked 23. 검증은 GitHub CI 와 정적 교차
검토뿐이다. **재측정 대상**으로 표시한 수정은 게시 수치(README·`07-experiment-log` §5.8·
`docs/taa/01-results.md`·`results/analysis/`)를 바꾸며, 재측정은 #100 에서 한다.

- **백테스트 엔진(#113).** 거래정지 뒤 재개일 수익을 마지막 관측가 대비로 반영하고(A 1-13), 후보가 0 인
  리밸런싱일에는 직전 보유를 유지한다(A 1-14). `stats()` 는 05 스펙 규약(반편차 Sortino, 원금 기준 MDD,
  전손 −1)을 따르고 보고 회전율은 첫 매수를 1.0 으로 센다. √충격 비용을 켜고 ADV 가 없으면 예외, 음수
  비용은 거부한다. 공분산이 퇴화하면 경고와 함께 동일가중으로 폴백한다. 타이밍 결합 규칙은
  `combine_exposures` 하나(곱, 클립 없음)다. **재측정 대상.**
- **파이프라인(#119).** walk-forward 수익률도 엔진의 `close_to_close_returns` 로 만들어 재개일 수익을 버리지
  않는다(A 1-13, **E안 재측정 대상**). 레짐 가중은 `ic_proportional_weights` 와 `composite_score` 커버리지
  규칙을 써서 팩터 하나만 빠져도 종목이 떨어지지 않는다(PL-9). `w_` 오타·부분 지정, `select_method` 오타,
  선택·레짐 동시 사용, 월간보다 촘촘한 그리드는 설정을 읽을 때 거부한다. 구독 밖 팩터 제외와 커버리지
  탈락은 로그로 남기고, 탐색 중 쓰지 않는 `closeunadj`·`volume` 패널은 놓는다.
- **walk-forward 탐색(#116).** 유한한 목적값이 하나도 없으면(예외와 −inf 혼합, 전부 −inf) 첫 시도로 검증
  구간을 돌던 동작을 고쳐 폴드 번호와 함께 `RuntimeError` 로 멈춘다. 베이지안 탐색은 같은 파라미터를 다시
  평가하지 않고, 소수 학습 연수는 정수로 잘리지 않는다. Calmar 목적함수의 MDD 를 원금(E₀=1) 기준으로 재므로
  calmar 로 고른 공식 결과는 **재측정 대상**이다(WF-11).
- **포트폴리오 비중(#105).** 무변동 종목 하나가 공분산 전체를 NaN 으로 만들던 결함을 원인 종목명을 담은
  `DegenerateCovarianceError` 로 바꾸고, 최적화기가 수렴하지 못하면 경고 후 동일가중으로 폴백한다. 섹터
  상한이 종목 상한과 비중 0 종목을 함께 다룬다. BL 의 시총 결측 처리를 `value_weight` 와 맞추고 출력
  사후검사·스킴별 키워드 검증을 더했다. mvo·BL·sectorcap 설정은 재측정 대상이다(E안 동일가중은 그대로).
- **DSL(#108).** 성장률 분모가 매출의 0.1% 미만이면 NaN 으로 두어 폭발값을 막고(EXP-7), 배수형 역수는
  분모 0 칸을 0 으로 낸다(VP-4). E안 `REVENUE_GROWTH_YOY`·`PFCR` 가 바뀐다 — **재측정 대상.** 음수 이동·
  분기 `pct_change`·SF1 외 공시일 폴백을 거부하고, 상수만 있는 식은 사용자용 오류로, 중립화 탈락은 로그로
  남긴다. 승격 루프는 numpy 버퍼로 바꿨고 값은 비트 단위로 같다(B-7).
- **유니버스(#104).** 켠 필터에 필요한 `closeunadj`·`volume`·`mcap`·메타 키가 없으면 필터가 조용히 꺼지지
  않고 `MissingDataError` 로 멈추며, 최소주가 필터가 수정 종가로 대체되던 경로(A 1-21)를 없앴다. 필터마다
  제외한 셀·종목 수를 로그로 남기고, 섹터명 오타·범위 밖 설정값을 거부하며, WICS 0종목은 경고한다.
  Piotroski F-score 의 플로우 항목을 TTM 으로 바꿔(CM-3) `F_SCORE` IC 가 바뀐다.
- **연구 통계(#110).** 보유 중 상장폐지 종목을 IC·분위 분석에서 빼지 않고 마지막 관측가로 청산한다(IC-2,
  엔진과 같은 규약). PBO 는 탐색 목적함수로 순위를 매길 수 있고(OF-2), 후보 수가 홀수일 때 중앙 순위를
  과적합으로 센다(OF-3 — 게시 PBO 가 오를 수 있다). 관문 문턱은 `PBO_GATE_THRESHOLD`·`DSR_GATE_THRESHOLD`
  상수 하나다. 잔차 선택기의 NaN 조기 종료를 고쳤고, 월간보다 촘촘한 그리드는 거부한다.
  `05-math-spec.md` 에 Sortino(반편차)·MDD(원금 기준, 음수)·Calmar 규약을 정했다.
- **팩터 라이브러리(#107, #115).** 계산된 적 없는 `DIVYIELD_GROWTH_*`, 항상 0 인 `MA_ACCEL_3_3_10`, 필터
  입력인 `CLOSE_UNADJ` 를 빼고 `EARNINGS_VOL_TTM` 을 더해 카탈로그가 158개에서 155개가 됐다(IC 스캔 시도
  수도 그만큼). 자본잠식·순현금·EPS 감소 기업이 차입금비율·EV 배수·PEG 에서 부호가 뒤집혀 상위로 가던
  것을 분모 ≤ 0 이면 NaN 으로 막는다(QL-2·EX-3·OA-4·EV-1·VP-1). RSI 는 하락 없는 창에서 100, Sortino
  분모는 표준 하방편차, 베타는 공통 관측일 표본, 내부자 순매수는 거래 없는 분기를 0 으로 본다. TTM 비율
  분모는 연초·연말 평균이고 CBOP 는 TTM 매출총이익이다. 스펙 01 과 카탈로그 문서를 코드에 맞췄다. E안
  5팩터는 그대로지만 `results/analysis/` IC 표의 해당 팩터는 재측정 대상이다.
- **데이터 적재(#106).** API·벌크 CSV 의 PIT 위반 처리를 공용 판정 하나(적재 누적 1%)로 통일하고 공시일
  결측을 위반으로 센다. 직판 `page_size` 상한, 무필터·`from` 없는 직판 요청 거부, NDL 커서 반복·상한 검사와
  티커 URL 길이 분할을 넣었다. SF2 증분은 분기 첫날부터 다시 받고, 같은 거래 두 줄을 보존하며, 주식수가
  전부 결측인 분기는 0 이 아니라 결측으로 둔다. 벌크 CSV 는 "NA"·"NULL" 티커를 보존하고, 두 어댑터는
  예외 클래스를 공유한다. 저장된 수치는 바뀌지 않는다(재적재 때만 차이).
- **PIT 스토어(#111).** 읽기 전용 열기(`read_only=True`)와 DuckDB 메모리·스레드 상한을 더했다. 가격 적재를
  정수 코드 산포로 바꿔 object 티커 열과 피벗을 없앴고(옛 경로와의 프레임 대조 테스트 동반), 분기 테이블은
  요청한 필드만 읽을 수 있다. 겹침이 짧거나 일관되지 않은 수정주가 재조정은 경고만 하고 이력을 고치지
  않는다. 이벤트 업서트는 한 트랜잭션에서 돌고 키 결측 행을 버린다. 감소 원인별 행 수, 키 중복 확인
  (`assert_unique_keys`), `tickers` 테이블 기반 유니버스(`listed_tickers`)를 제공한다.
- **CLI·보유목록·티어시트·TUI(#118).** 읽기 명령은 스토어를 읽기 전용으로 열어 쓰기 권한 없는 원본에서도
  `status` 가 돈다. 보유목록은 엔진과 같은 선정·비중 경로(밴드·섹터 상한·퇴화 폴백)를 쓰고 `price` 열은
  미조정 종가다 — `results/analysis/holdings_*.csv` 를 다시 만들면 값이 달라진다. 적재는 잘못된 옵션·
  테이블을 적재 전에 거부하고 수정주가 재조정을 따라간다. `optimize`·`pbo` 의 잘못된 인자는 패널을 만들기
  전에 한 줄로 끝난다. `pbo` 는 탐색 목적함수로 순위를 매겨 값이 바뀐다. 티어시트는 사용자 문자열을
  이스케이프하고, 관문 ③④⑤를 실제로 판정하며, 공식 배지일 때 OOS 수익률로 그린다.
- **TAA(#109).** 이평 오버레이의 현금 전환·복귀가 전량 회전 비용을 물고(A 1-12), 회전은 드리프트 후 실제
  비중 대비로 세며(TB-5), Sharpe·DSR 은 팩터 엔진과 같은 초과수익 기준이다(EVA-1). 월말 결측·비보유 티커
  결측·벤치마크 결측 하루가 달을 지우거나 현금을 만들지 않고 경고·예외로 드러난다. 벌크 적재는
  `read_csv` 청크로 바뀌고 중복·비정상 가격을 거부한다. `docs/taa/01-results.md` 수치는 수정 전 측정이며
  **재측정 대상**이다("채택 0개" 는 재측정한 PBO 가 0.5 이하일 때만 뒤집힌다).
- **공유 지표(#114).** `analysis/metrics.py`·`analysis/risk.py` 를 05 스펙 규약에 맞췄다. Sortino 는 전체
  관측 기준 반편차, Calmar 는 CAGR/MDD, metrics 의 MDD 는 원금 시점부터 재며 음수로 보고한다. 정의할 수
  없는 Sharpe·CAGR·베타·Calmar 는 0.0·1.0·inf 대신 NaN 이고, VaR·CVaR 은 이익을 손실로 보고하지 않는다.
  연율화 주기를 넘기지 않으면 `FutureWarning` 을 낸다. E안·TAA·구 VAA 의 게시 수치는 바뀌지 않는다.
- **구 VAA(#117, 삭제 없음).** 패키지 루트를 지연 import 로 바꿔 `import opt_portfolio.factor` 가 yfinance·
  matplotlib·구 VAA 를 싣지 않는다(B-10). 레거시 캐시는 수정주가를 티커 단위로 통째 교체하고 이어 붙은
  캐시를 감지해 다시 받으며, 저장·다운로드 실패나 빠진 티커는 예외다(A 1-16·A 1-17·A 3-4). VAA 백테스트의
  날짜 라벨 밀림을 고치고 CAGR 을 실제 구간으로 잰다(A 1-15). 성과 보고서 Sharpe 는 월 12회로 연율화한다.
  `run.py` 는 패키지 이름으로 import 한다. OU 결함 두 건은 이때 그대로 뒀다(2026-12-20 '구 VAA OU 예측의 두 결함' 에서 수정).
- **저장소 위생(#103).** Dependabot 자동 머지를 `github.actor` 가 아니라 PR 작성자와 같은 저장소 출처로
  거르고, CodeQL 기본 토큰을 읽기 전용으로 낮췄다. `.gitignore` 가 DuckDB WAL·parquet·sqlite·`*.pem`·
  `credentials*.json` 을 막는다. `00-overview.md` §9 트리와 `guide.md` 의 `make typecheck` 범위를 현재
  코드에 맞췄다.

### Changed — 설정·상수·입출력 스키마 중앙화 (2026-12-07)

- API 키는 `Settings.from_env()`(`opt_portfolio/settings.py`) 한 곳에서만 읽고, `repr`·`str` 에서 가린다.
- 뜻 있는 숫자(252·21·12·bp·무위험이자율)는 `opt_portfolio/constants.py`, 벤더 한도·타임아웃·재시도는
  `factor/data/limits.py` 에 이름을 붙여 한 번만 정의한다. 기존 import 경로(`config.RISK_FREE_RATE`,
  `sharadar.MAX_TICKERS_PER_REQUEST`)는 그대로 된다.
- 전략·탐색공간 JSON 을 적재 시점에 타입 힌트로 검사한다(`factor/config_schema.py`). 모르는 키·틀린 타입은
  파일명과 키 경로를 담은 오류로 멈춘다 — 예전엔 탐색공간 오타가 walk-forward 안에서 `KeyError` 로 났다.
  `_` 로 시작하는 키는 주석으로 건너뛰므로 방어 장치를 끈 이유(CLAUDE.md §1-b)를 설정 파일에 적을 수 있다.
- 보유목록 CSV·리밸런싱 계획·OOS JSON 의 컬럼·키를 생산자와 소비자가 같은 정의로 쓴다
  (`factor/io_schema.py`). 디스크 형식은 바뀌지 않는다. 설계 노트: `docs/design/typed-config.md`.

### Fixed — 리뷰 High (2026-12-07)

두 수정 모두 E안(`configs/strategy_lean_timed.json`)의 점수와 유니버스를 바꾼다. 게시 수치(README·
`07-experiment-log` §5.8)는 이 수정 전에 잰 것이고 재측정하지 않았다.

- **분기 팩터의 스코어링 꼬리가 공시일 전에 동종 업체 값을 섞었다(QL-1, CLAUDE.md §3).** 윈저·섹터
  중립화가 분기 그리드의 calendardate 행에서 돌아, 먼저 공시한 종목의 점수에 나중에 공시한 종목의 같은
  분기 값(분위수·섹터 평균)이 들어간 채 먼저 공시한 날부터 노출됐다. 이제 `CrossSection`·`Neutralize`
  노드가 분기 자식을 공시일로 일별 승격한 뒤 거래일 행마다 돈다 — 모든 호출 경로(`FactorSpec.evaluate`,
  `eval_daily`, 표현식 중간의 `zscore` 인 `INST_SHORT_COMBO`)가 같은 규칙을 따른다. 파이프라인·
  `factor_lab.py`·`regime_ic.py` 는 새 `FactorSpec.score_panel` 로 신호일에서만 승격한 뒤 꼬리를 건다
  (`PanelContext.promote_at`). 꼬리가 행 단위라 전 거래일 경로와 비트 단위로 같다. E안 5팩터 중
  `GP_A`·`IT_TURNOVER`·`REVENUE_GROWTH_YOY` 와 분기 팩터 전부가 해당한다. 회귀 테스트
  `tests/factor/test_pit_tail.py` 는 늦게 공시한 종목의 값을 바꿔도 그 전 구간 점수가 그대로인지,
  등록 팩터에 시계열 연산 아래 횡단면 연산이 없는지 본다.
- **Altman Z 가 한 분기 EBIT·매출을 썼다(CM-1).** 계수와 부실 경계 1.81 은 연간 값으로 보정됐는데 X3·X5
  가 분기 값이라 Z 가 체계적으로 낮았다(연간 매출/자산 1.0, EBIT/자산 0.08 이면 약 0.95 낮음). 유니버스
  부실 필터(`exclude_distressed`, 기본값·전략 설정 전부 켬)가 건전한 기업을, 특히 자산회전율이 높은 업종을
  더 뺐다. 이제 `F.ebit.ttm()`·`F.revenue.ttm()` 이다. 4분기가 다 차지 않은 종목은 Z 가 NaN 이라 필터를
  통과한다(확인된 부실만 제외). 제외 비율의 실데이터 전후 비교는 아직 안 했다.

### Changed — CI 관문 강화 (2026-12-07)

- CI: 최소 토큰 권한(`contents: read`), 잡마다 `timeout-minutes`, `uv sync --locked`(잠금 파일이 어긋나면
  실패), ruff 대상에 `run.py` 추가, 테스트 커버리지 하한 65%(실측 69%), 새 `build` 잡(`uv build` →
  `twine check --strict` → 깨끗한 venv 에 wheel 설치 후 콘솔 스크립트 셋 기동, `scripts/check_wheel.sh`).
- 모든 워크플로의 액션을 커밋 SHA 로 고정(버전 주석, dependabot 이 갱신).
- pre-commit: `check-json`·`check-case-conflict`·`mixed-line-ending`·`check-executables-have-shebangs`·
  `detect-private-key`, check-jsonschema 0.40.0 의 `check-github-workflows`·`check-dependabot`.
- pytest `--strict-markers`, 커버리지 보고에서 `if TYPE_CHECKING:` 제외. `make build`·`make ci` 추가.
- 릴리스가 `dist/.gitignore` 를 자산으로 올리던 것(v3.1.0 의 `default.gitignore`)을 wheel·sdist 만 올리게 고쳤다.

### Changed — 타입 힌트·docstring·로깅 정리 (2026-12-07)

- `src/`·`scripts/`·`run.py` 의 모든 함수·메서드·클래스에 Google 스타일 docstring(Args/Returns/Raises)을
  달고, 맨 `dict`/`list`/`tuple` 주석을 원소 타입이 드러나는 곳부터 구체화했다. 동작은 바뀌지 않는다.
- 구 VAA 의 진행 출력(`analysis/backtest.py`·`analysis/optimizer.py`·`strategies/vaa.py`)을 `print` 에서
  `logging` 으로 옮겼다. `run.py`·`ui/cli.py` 진입점이 `logging.basicConfig(level=INFO)` 를 걸어 화면 출력은
  그대로다. 라이브러리로 import 하는 쪽은 로거 설정으로 끄고 켤 수 있다. CLI·TUI·리포트·스크립트는 출력
  자체가 제품이라 `print` 를 유지한다.
- 호출처가 없는 코드를 지웠다(테스트 포함 전 트리 grep 으로 확인): `schema.fields_by_source`·
  `FieldSpec.is_flow`·`PIT_DATE_COLUMN`·`PERIOD_DATE_COLUMN`, `score.composite_by_category`·
  `trailing_ic_weights`, `ic.ic_decay`, `sectors.SECTORS`, `quarterly_rolling_mean`, `ALTMAN_SAFE`,
  `KRX_PROXY_MAP`. `05-math-spec.md` §3 을 현 구현(1단계 합성)에 맞췄다.

### Fixed — 정적 감사 Critical·High (`AUDIT_MASTER.md` §5, 2026-12-06)

게시 수치(README·`07-experiment-log` §5.8)는 아래 앞의 세 항목을 고치기 전에 잰 것이다. 재측정 전까지
"수정 전 측정"으로 읽는다.

- **DSR 이 초과수익이 아닌 원시 수익률로 계산됐다.** 같은 엔진의 Sharpe 는 전부 `RISK_FREE_RATE` 를
  빼는데 DSR 만 빼지 않아, 유의성 관문이 낙관 쪽으로 기울었다. `deflated_sharpe_ratio` 에
  `risk_free_rate_per_period` 를 두고 walk-forward·`strategy_search_cost.py`·`update_readme_performance.py`
  가 주기에 맞는 값을 넘긴다. TAA 는 자체 Sharpe 가 원시 규약이라 그대로 둔다.
- **타이밍·변동성 타깃의 노출 변경에 거래비용이 없었다.** 첫 체결 이후 `|Δexposure| × linear_rate` 를
  물린다(선형 비용만, √충격은 적용하지 않음).
- **walk-forward 폴드가 첫 리밸런싱 전까지 현금이었다.** 구간 첫날을 신호일로 넣어 직전 스코어로 편입한다 —
  공식 OOS 가 데이터 시작일에 따라 달라지지 않게 한다.
- **API 키가 예외 메시지로 샜다**(Sharadar·FMP). 연결 오류·4xx·잘린 JSON 을 키 없는 메시지로 바꾸고
  원인 체인을 끊는다. 연결 오류와 잘린 본문은 이제 재시도한다.
- **내부자(SF2) 분기 합계가 청크·페이지 부분합으로 저장됐다.** 전량을 본 뒤 한 번 집계하고, 끝나지 않은
  분기는 적재하지 않는다. **이미 스토어에 들어간 부분합은 그대로다** — 최초 공시 우선이라 다시 적재해도
  덮이지 않으므로 `insiders` 테이블을 비우고 재적재해야 한다.
- **`opt-factor report` 가 항상 `AttributeError` 로 죽었다** — `--tickers-file` 이 없었다. 모든 서브커맨드의
  인자 대조 테스트를 둔다.
- **탐색기가 모든 예외를 로그 없이 −inf 로 삼켰다.** 경고를 남기고, `MemoryError` 는 다시 던지고, 모든
  시도가 예외면 임의 파라미터로 진행하지 않고 멈춘다.
- **메모리:** 승격 캐시 해제, 일별 팩터 꼬리 연산을 신호일에서 계산, 합성 스코어·순방향 수익률 캐시.
  수치는 바뀌지 않는다(동일성 테스트 동반).

### Fixed

- **상수 수익률에서 `calculate_sharpe_ratio` 가 inf 를 돌려줬다.** `returns.std() == 0`
  검사는 부동소수 오차(1e-18)로 통과하고 `excess.std()` 는 정확히 0 이 되어
  mean/0 이 됐다. 매 테스트 실행마다 `RuntimeWarning: divide by zero` 가 남았고,
  기존 테스트 두 개는 그 상수 시계열로 inf > 0 을 "양의 Sharpe" 로 통과시키고
  있었다. 이 함수는 factor/·taa/ 와 공유한다.
- `VAAStrategy(use_forecasting=False)` 가 예측 추천 경로에 들어가면 `None.forecast`
  로 죽을 수 있었다 — None 검사를 넣는다.
- `DataCache.get_missing_date_ranges` / `get_incremental_data` 가 `str` 인자를
  `pd.to_datetime` 결과로 덮어써서 타입이 `str | datetime` 으로 남았다.
- `scripts/update_readme_performance.py` 표 각주의 "보유 종목은 공개하지 않는다 —
  초소형주" 문구. 운용 후보가 대형주 E안으로 바뀌고 파라미터를 전부 공개한
  뒤에도 남아 있어, 재생성하면 사실과 다른 문구가 README 에 되살아날 상태였다.
- CLAUDE.md 의 "구독 종료·ingest 실패" 서술. README 는 08-26 에 정정했는데 이
  파일은 넉 달간 그대로였다. 스토어는 `quant-airflow` 가 계속 재구축한다
  (2026-10-05 실측 `prices` 최신일 2026-09-10).

### Changed

- **mypy 가 트리 전체를 막는다.** 구 VAA·분석·코어 코드의 63건을 전부 해소하고
  CI 의 "legacy — 보고용"(continue-on-error) 단계를 없앴다. `make typecheck` =
  `mypy src/ scripts/` + `mypy run.py`.
- 구 VAA 서브시스템에 단위 테스트 139개 추가 — `strategies/` 커버리지 11~27% →
  98~100%, 전체 58% → 65%. 네트워크 없이 돈다.
- 클래스 범위 pytest 픽스처를 classmethod 로 — pytest 10 에서 제거되는 형태였다.
- CI 매트릭스에 Python 3.13 추가. pre-commit ruff 핀 v0.16.2 → v0.16.9.

## [3.1.0] - 2026-08-16

### Added

- **변동성 타게팅** (`backtest/timing.py`) — 실현변동성에 반비례하는 연속 익스포저
  (Moreira & Muir 2017). 기존 오버레이는 켜짐/꺼짐 이진이라 서서히 오르는
  변동성에 점진적으로 대응하지 못했다.
- **파라미터 앙상블** (`--ensemble k`) — 폴드마다 최적값 하나에 검증 구간
  전체를 걸던 것을, 상위 k개 파라미터의 검증 수익률 평균으로 바꾼다.
  `n_stocks` 가 폴드에 따라 15↔47 로 널뛴 것이 동기다.
- **섹터 비중 상한** (`max_sector_weight`) — 팩터는 섹터 중립화하는데 최종
  포트폴리오의 섹터 비중은 아무도 보지 않았다. 실제 보유 19종목 중 6종목이
  Technology 였다 — 팩터 베팅이 아니라 의도하지 않은 매크로 베팅이다.
- `scripts/update_readme_performance.py` — README 성과 표·그래프를 저장된 OOS
  수익률에서 생성한다. 종목명은 쓰지 않는다.
- `scripts/run_backtests.sh` — 풀 히스토리 walk-forward 순차 실행

### Fixed

- **분기→일별 승격 캐시에 크기 제한이 없었다.** 승격 프레임 하나가 362MB
  (9,000 거래일 × 6,895종목)라 팩터를 늘릴수록 선형으로 쌓였다. 팩터 20개짜리
  조합 탐색이 OOM 으로 두 번 죽은 원인이며, **팩터 수가 곧 메모리 한계**였다.
  LRU 4개로 제한 — 폴드 1 기준 RSS 10.4GB → 5.29GB, 이후 폴드에서 증가 없음.
- `close.pct_change()` 를 평가 호출마다(폴드 19 × 시도 3) 다시 만들던 것을
  evaluator 에서 한 번만 계산 — 파라미터와 무관한 500MB 프레임이었다.
- walk-forward 폴드 로그에 RSS 를 남긴다. 진행률만 있어서 메모리가 자라는
  것인지 원래 높은 것인지 사후에 구분할 수 없었다.

## [3.0.0] - 2026-08

미국 주식 팩터 엔진 추가. 기존 VAA 시스템과 완전히 격리된 서브시스템이며,
공유하는 것은 `config.RISK_FREE_RATE` 하나뿐이다.

### Added

- **팩터 엔진** (`src/opt_portfolio/factor/`) — 횡단면 팩터 전략 파이프라인
  - PIT 스토어 (DuckDB bitemporal) · 벤더 중립 `Provider` 프로토콜
  - 선언적 팩터 DSL — 158개 팩터, TTM/QoQ/YoY/가속 파생형 자동 생성
  - 유니버스 필터 (유동성·절대 시총 밴드·섹터·재무 건전성)
  - 비중 스킴 7종 — 균등·시총·역변동성·리스크패리티·HRP·MVO·Black-Litterman
  - walk-forward PO (확장/롤링 윈도 · 엠바고) + grid/random/GP-EI 탐색
  - **Deflated Sharpe · PBO** 로 과최적화 정산
  - 마켓타이밍 오버레이 (이평 + 재진입 히스테리시스)
  - 매매 유예구간(`hold_multiple`) · Calmar 목적함수 · 레짐 분류
  - 학습 구간 내 팩터 선택 (`research/selection.py`)
- **운용 도구** — `opt-factor holdings` (오늘 살 종목 · 매매 계획),
  `opt-factor-tui` (운용 화면)
- **팩터 연구소** (`scripts/factor_lab.py`) — 10분할 · IC · 회전율 일괄 평가
- 문서 `docs/factor-system/` 7종 — 설계·PIT 규약·벤더 실측·실험 기록
- 영문 README (기본) + 한국어 README.ko.md

### Changed

- Sharpe 를 프로젝트 전체에서 **초과수익 기준**으로 통일 (`config.RISK_FREE_RATE`)
- 웹 GUI 제거 — 터미널 UI 만 유지

### Fixed

- **DSR 단위 오류** — 연율화 Sharpe 분산을 기간 단위 자리에 넘겨 DSR 이
  성과와 무관하게 0 에 붙었다. 같은 수익률에서 0.000 vs 0.910.
- **메모리** — 팩터 패널을 일별로 캐시하던 것을 신호일 그리드로 (21배 절감),
  일별 필드를 SQL 단계에서 선택 (OOM 3회의 원인)
- 벤더 함정 — 요청당 티커 30개 상한, DAILY 백만 달러 단위, TICKERS 10,000행
  절단, `isdelisted` 미정규화, PIT 위반 행, ticker 결측 행
- 벤치마크(SPY)가 유니버스 필터에 잘려 마켓타이밍이 죽던 문제

### Removed

- `data_cache.py` (루트) — `core/cache.py` 와 중복이며 참조되지 않았다
- `requirements.txt` — CI·Makefile 어디서도 쓰이지 않으면서 dependabot 만
  물고 있었다 (제거한 streamlit 의 버전 상향 PR 이 계속 올라온 원인).
  의존성 원천은 `pyproject.toml` + `uv.lock` 하나다.

## [2.0.0] - 2025

### Added
- Dynamic VAA backtest engine with monthly walk-forward simulation
- Sharpe Ratio grid-search optimizer (VAA: 20–70%, core: 5–35%)
- Ornstein-Uhlenbeck process forecasting for momentum prediction
- Streamlit Web UI with interactive Plotly charts
- CLI interface with Korean language support
- DuckDB-backed incremental cache (only fetches missing date ranges)
- Risk analytics: Sharpe, Sortino, VaR/CVaR, max drawdown, calmar ratio
- Performance attribution and rolling return analysis
- `AllocationConfig.from_weights()` for dynamic weight customization
- `run.py` interactive menu with 9 options

### Changed
- Full modularization into `core/`, `strategies/`, `analysis/`, `ui/`, `utils/`
- UI translated to Korean
- `CORE_WEIGHT` replaced with individual asset weights (`SPY_WEIGHT`, `TLT_WEIGHT`, `GLD_WEIGHT`, `BIL_WEIGHT`)

## [1.0.0] - 2024

### Added
- Initial VAA (Vigilant Asset Allocation) strategy implementation
- Keller's momentum formula: `12×(1M) + 4×(3M) + 2×(6M) + 1×(12M)`
- Aggressive universe: SPY, EFA, EEM, AGG
- Protective universe: LQD, IEF, SHY
- Core positions: SPY, TLT, GLD, BIL
- Yahoo Finance data fetching via `yfinance`
- MIT License

[Unreleased]: https://github.com/yourusername/opt_portfolio/compare/v2.0.0...HEAD
[2.0.0]: https://github.com/yourusername/opt_portfolio/compare/v1.0.0...v2.0.0
[1.0.0]: https://github.com/yourusername/opt_portfolio/releases/tag/v1.0.0
