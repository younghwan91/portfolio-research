# 타입 있는 설정과 I/O 스키마

사용자·운영자가 정하는 값과 모듈 경계를 넘는 구조화된 입출력은 **정의가 한 곳**에 있다.
이 문서는 무엇이 어디에 모였는지, 무엇이 아직 남았는지를 적는다.

## 왜

이 저장소의 지배적 실패 유형은 "성공 로그와 함께 틀리는 것"이다 (`CLAUDE.md` §1).
같은 뜻의 숫자·키 이름·컬럼 이름이 두 곳에 따로 적혀 있으면 한쪽만 바뀌어도 양쪽 다
돌아가고 숫자만 틀린다. 설정 파일의 오타 키는 조용히 기본값으로 돌고, API 키는 문자열로
돌아다니다 예외 메시지에 찍힌다 (감사 3-1). 해법은 하나다 — 정의를 한 곳에 두고,
읽는 경계에서 엄격하게 검사한다.

새 의존성은 들이지 않았다. pydantic 대신 표준 라이브러리 `dataclasses`·`typing` 과
명시적인 검사 코드를 쓴다.

## 어디에 무엇이 있나

| 무엇 | 단일 정의 | 쓰는 곳 |
|---|---|---|
| 환경변수·API 키 | `opt_portfolio/settings.py` — `Settings.from_env()`, `Secret`, `redact()` | `SharadarProvider` 생성자, `scripts/record_sharadar_fixtures.py` |
| 시장 관례 숫자 | `opt_portfolio/constants.py` — `TRADING_DAYS_PER_YEAR`(252)·`TRADING_DAYS_PER_MONTH`(21)·`MONTHS_PER_YEAR`(12)·`BPS_PER_UNIT`(10,000)·`RISK_FREE_RATE`(0.05) | 엔진·walk-forward·비중·레짐·IC·라이브러리 연율화, TAA 비용, `analysis/metrics.py`, `config.py`(재공개), 스크립트 |
| 벤더 한도·HTTP 정책 | `factor/data/limits.py` — `SHARADAR_PAGE_LIMIT`·`MAX_TICKERS_PER_REQUEST`·`MAX_PAGES_PER_QUERY`·`HTTP_TIMEOUT_S`·`RETRY_*` | `sharadar.py` |
| 설정 파일 스키마 | 각 dataclass 자체 (`StrategyConfig`·`UniverseConfig`·`BacktestConfig`·`CostModel`). 검사기는 `factor/config_schema.py` | `cli.load_strategy`·`load_space` |
| 산출물 형식 | `factor/io_schema.py` — 보유목록·리밸런싱 계획 컬럼, `--current` 입력, OOS JSON 읽기·쓰기 | `holdings.py`, `cli.cmd_holdings`·`cmd_optimize`, `scripts/` 세 개 |
| 스토어 업서트 키 | `factor/data/store.py` 의 `TABLE_KEYS` (DDL 에 PRIMARY KEY 가 없다) | `PITStore.upsert_*` |
| 최소 관측 문턱 | `walkforward.MIN_OBJECTIVE_OBS`·`MIN_TEST_DAYS`(60), 기존 `engine.MIN_COV_OBS`·`ic.MIN_CROSS_SECTION`·`regime.MIN_HISTORY` | 각 모듈 |

`constants.py`·`settings.py` 는 표준 라이브러리만 쓰고 패키지 안의 무엇도 import 하지 않는다.
그래서 팩터 엔진·TAA·VAA 어느 쪽이 import 해도 격리 규칙의 교차 의존이 생기지 않는다.
이전에는 팩터 엔진이 `RISK_FREE_RATE` 를 VAA 의 `config.py` 에서 가져왔다
(`ARCHITECTURE.md` §3 주석 1). 이제 값은 `constants.py` 에 있고 `config.RISK_FREE_RATE`
는 같은 값을 재공개만 한다.

## 비밀값

- 키 환경변수를 읽는 함수는 `Settings.from_env()` 하나다(TUI 의 설정 폴더 `OPT_FACTOR_CONFIG_DIR` 만 따로 읽는다). 우선순위는 예전과 같다 —
  `SHARADAR_API_KEY`, 비었으면 `NASDAQ_DATA_LINK_API_KEY` (`SHARADAR_KEY_ORDER`).
- 키는 `Secret` 에 싸인다. `repr`·`str`·f-string 이 `**********` 를 보인다. 값은
  `reveal()` 로만 꺼내고, 그 호출은 HTTP 파라미터를 만드는 곳에만 있다.
- 어댑터의 `api_key` 속성은 여전히 평문 문자열이다. 기존 테스트와 호출처가 그렇게
  쓰기 때문이다. 대신 URL·예외 메시지에 키를 싣지 않는 규칙(`_default_get_json`)은 그대로다.
- 남이 만든 문자열(예: requests 예외)을 출력할 때는 `redact(text, secret)` 로 가린다.

## 설정 파일

검사 규칙은 `config_schema.py` 머리말과 `ARCHITECTURE.md` §6 에 있다. 요점은 다음과 같다.

- 모르는 키·틀린 타입은 **파일 경로와 키 경로**(`backtest.cost.slipage_bps`)를 담은
  `ConfigError` 로 멈춘다. CLI 경계(`cli.load_strategy`)가 이를 `SystemExit` 로 바꾼다.
- **`_` 로 시작하는 키는 주석이다.** 방어 장치를 끈 이유(`CLAUDE.md` §1-b)를 설정 파일
  안에 남기는 공식 자리다. 예전 로더에서는 이런 키가 "없는 설정 키"로 거부됐다.
- float 자리의 정수는 받되 바꾸지 않는다. 그래서 `configs/` 의 JSON 35개(strategy 30·space 5)가 예전 로더와
  **repr 까지 같은 객체**로 읽힌다 — `tests/factor/test_config_schema.py` 가 예전 로더의
  사본과 비교해 고정한다.
- 타입 힌트에서 검사를 끌어내므로, dataclass 에 필드를 더하면 로더가 따라온다. 지원하지
  않는 힌트(예: `Literal`, 여러 타입의 Union)를 쓰는 필드가 생기면 왕복 시험
  (`TestRoundTrip`)이 CI 에서 깨진다 — 그때 `_coerce` 에 분기를 더한다.
- space.json 은 이제 적재 시점에 키 이름(`pipeline.BACKTEST_PARAM_KEYS` 또는 `w_<팩터명>`)과
  축 형식을 검사한다. 예전에는 walk-forward 안쪽에서 `KeyError` 가 났다.

## 산출물 형식

디스크 형식은 바꾸지 않았다. 바뀐 것은 정의의 위치다.

- 보유목록 CSV 헤더는 `ticker,weight,score,price,name,sector` (`HOLDINGS_CSV_HEADER`).
  시험이 커밋된 `results/analysis/holdings_*.csv` 의 헤더와 대조한다.
- OOS JSON 은 `{"<유닉스 초>": 일별수익률}` 이다. 예전 생산자는 `Series.to_json()` 을
  인자 없이 불렀다. pandas 문서상 기본 단위는 밀리초인데 커밋된 파일은 초 단위다 —
  DuckDB 가 준 비나노초 인덱스에서 환산이 어긋났을 가능성이 크지만 실행해서 확인하지는
  않았다. 이제 `write_oos_returns` 가 인덱스를 나노초로 맞추고 `date_unit="s"` 를
  명시한다. 공개 문서(`results/README.md`)의 형식이 pandas 판과 인덱스 단위에 흔들리지
  않게 하려는 것이다. 시험이 ns·us·s 인덱스 모두에서 키가 초인지 확인한다.

## 미룬 것 — 동시 작업 중인 파일

다른 브랜치가 아래 파일을 고치고 있어 이번에는 손대지 않았다. 검증은 경계
(`cli` 의 JSON 로더)에서 한다.

| 파일 | 남은 일 |
|---|---|
| `factor/pipeline.py` | 처리됨(findings G-after-PIT b): horizon 기본값은 `TRADING_DAYS_PER_MONTH`, `_BT_KEYS` 는 공개 이름 `BACKTEST_PARAM_KEYS`, `select_method` 는 `__post_init__` 의 `validate_select_method` 가 검사한다(`Literal` 로 좁히지는 않았다) |
| `factor/universe/filters.py` | ADV 창 `rolling(20, min_periods=5)` 에 이름 붙이기. `UniverseConfig` 기본값(5.0 USD·1,000,000 USD)은 이미 한 곳이다 |
| `factor/library/_composites.py` | `ALTMAN_DISTRESS = 1.81` 은 이미 이름이 있다 — 변경 없음 |
| `factor/dsl/expr.py` | docstring 의 `mom(252, skip=21)` 예시뿐 — 변경 없음 |
| `CHANGELOG.md`·`README.md`·`README.ko.md` | 이 변경의 항목 추가 |

이 밖에 일부러 남긴 것:

- 팩터 정의 안의 룩백 창(`mom(252, skip=21)`, `_MOMENTUM_WINDOWS`)은 팩터의 정의라서
  리터럴로 둔다. 연율화 계수(`252**0.5`)만 상수로 바꿨다.
- 기존 VAA(`core/cache.py` 의 yfinance 재시도 3회, `analysis/backtest.py`·`optimizer.py`·
  `performance.py` 의 `×12`)는 보존 대상이라 손대지 않았다. `config.MomentumConfig` 의
  두 거래일 상수만 `constants` 를 가리키게 했다.
- `docs/code_reviews/` 의 파일별 리뷰는 작성 시점의 기록이라 `_build_dataclass` 등 옛 이름을
  그대로 둔다.
