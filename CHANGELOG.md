# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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

### Known issues (미수정, 테스트는 현 동작을 고정)

- `ou_process.py` 두 시뮬레이션의 `range(1, forecast_days)` 는 21일 지평을
  20걸음만 걷고, `future_dates` 는 현재값 열을 첫 미래 영업일로 라벨한다.
- `OUForecaster.calibrate` 의 μ 가 0.999 로 클립된 slope 로 계산되어 추세
  시계열에서 회귀 목표가 비현실적으로 커진다.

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
