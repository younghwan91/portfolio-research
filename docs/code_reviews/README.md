# 파일별 심층 코드 리뷰

`src/` 핵심 소스 파일마다 1:1 로 대응하는 심층 리뷰·데이터 흐름 명세다. 원본 경로에 `.md` 를 붙인 경로에 있다
(예: `src/opt_portfolio/factor/pipeline.py` → `docs/code_reviews/src/opt_portfolio/factor/pipeline.py.md`).
코드는 실행하지 않고 읽기만으로 검토했다(2026-12-06~07). 감사 ID(A 1-x, B-x, 3-x, D-x)는 루트의
`AUDIT_MASTER.md` 번호다.

## 각 문서의 구성

1. **역할과 위치** — 서브시스템, 누가 import 하는가, 무엇을 import 하는가, import 시 부작용.
2. **공개 API** — 심볼·시그니처·계약(입력 모양·단위·결측 처리).
3. **데이터 흐름** — 입력에서 출력까지 단계별 변환과 모양·인덱스·단위.
4. **심층 리뷰** — 함수 단위로 정확성·PIT·조용한 절단(CLAUDE.md §1·§3)·성능을 따진다.
5. **발견 사항** — 등급(Critical/High/Medium/Low)과 감사 ID 대조.
6. **테스트 커버리지** — 어떤 테스트가 무엇을 고정하는지, 빈 곳.

인용은 줄 번호가 아니라 `경로::심볼` 로 한다 — 줄 번호는 다음 리팩터에서 바로 어긋난다.

## 기준 커밋과 PR #86

PR #86(`fix/audit-critical-high`)이 감사의 Critical·High 를 고쳤다. 리뷰는 두 기준으로 나뉜다.

| 기준 | 파일 | 감사 ID 상태 표기 |
|---|---|---|
| `11fb6e1`(PR #86 반영) | `factor/{pipeline,cli}.py`, `factor/dsl/{context,expr}.py`, `factor/research/{ic,overfitting}.py`, `factor/backtest/engine.py`, `factor/optimize/{search,walkforward}.py`, `factor/data/{sharadar,fmp}.py` | 문서 안에 "수정됨" 으로 적혀 있다 |
| `5825a3d`(PR #86 이전) | 그 밖의 파일 전부 | 아래 표로 읽는다 |

`5825a3d` 기준 파일들은 PR #86 이 건드리지 않았으므로(`git diff --stat 5825a3d 0f474bd -- src/` 에 없다)
코드 서술은 그대로 유효하다. 다만 이 문서들이 "미수정" 전제로 인용하는 아래 감사 ID 는 다른 파일에서 고쳐졌다.

| 감사 ID | 내용 | 상태 |
|---|---|---|
| A 1-1 | DSR 이 원수익률 Sharpe 로 계산됨 | 수정됨 — 팩터 경로(`walkforward.py`, 스크립트 2개)만. TAA 의 `taa/evaluate.py` 호출부는 원수익률 그대로다(`taa/evaluate.py.md` 참조) |
| A 1-2 | 타이밍 익스포저 전환 비용 누락 | 수정됨(`backtest/engine.py`) |
| A 1-3 | 폴드 첫 리밸런싱 전 현금 보유 | 수정됨(`backtest/engine.py`) |
| A 1-4 | 내부자 거래 분기 부분합 | 수정됨(`data/sharadar.py`). 이미 적재된 부분합은 테이블을 비우고 다시 적재해야 사라진다 |
| A 1-5 | `opt-factor report` AttributeError | 수정됨(`cli.py`) |
| A 1-6 | 탐색이 예외를 삼킴 | 부분 수정 — 모든 시도가 예외면 실패한다. 예외와 −inf 가 섞이면 여전히 첫 시도가 선택된다(`optimize/search.py.md`) |
| A 3-1·3-2 | 예외 메시지의 API 키 노출·타임아웃 | 수정됨(`data/sharadar.py`, `data/fmp.py`) |
| B-1~B-3 | 승격 캐시·일별 중립화·합성 캐시 | 수정됨 |
| B-4 | 순방향 수익률 재계산 | 부분 수정 — `cmd_validate`·`cmd_report` 는 여전히 전체 크기로 만든다 |

## 리뷰에서 새로 나온 주요 발견

감사 이후 이 리뷰에서 처음 나온 것 가운데 무게가 큰 것만 모았다. 전부 정적 추론이며 실데이터로 재지 않았다.
상세와 수정안은 각 문서 §5 에 있다.

| 등급 | 위치 | 내용 |
|---|---|---|
| High | `factor/library/_composites.py::altman_z_expr` | EBIT/TA·Sales/TA 가 TTM 이 아니라 단일 분기 값이다. 1.81 부실 컷은 연간 값을 전제하므로 Z 가 낮게 나와 유니버스가 의도보다 좁다. `configs/` 의 전략 설정 전부(E안 포함)가 이 필터를 켠다. **수정됨(PR fix/pit-tail-altman-ttm)** — X3·X5 를 `.ttm()` 으로 (CM-1) |
| High | `factor/dsl/registry.py::FactorSpec.scoring_expr` | 윈저라이즈·섹터 중립화가 분기 그리드에서 공시일 승격 **전에** 돈다. 일찍 공시한 회사의 점수에 늦게 공시된 동료의 같은 분기 값이 섞인다(CLAUDE.md §3). E안의 `GP_A`·`IT_TURNOVER`·`REVENUE_GROWTH_YOY` 가 해당. B-2 수정과 함께 다뤄야 한다. **수정됨(PR fix/pit-tail-altman-ttm)** — 횡단면 노드가 분기 자식을 먼저 승격하고, 파이프라인은 신호일에서 승격한 뒤 꼬리를 건다 (QL-1). 아래 라이브러리 리뷰들의 QL-1 서술은 수정 전 코드 기준이다 |
| Medium | `factor/library/growth.py` | `DIVYIELD_GROWTH_QOQ/YOY` 가 평가 때마다 `GridError` — `factor_lab` 이 삼켜 IC 표에 없다 |
| Medium | `factor/library/acceleration.py` | `MA_ACCEL_3_3_10` 이 MA63/MA63 이라 항상 0 |
| Medium | `factor/library/value_price.py`, `value_ev.py` | `PEG_TTM` 의 성장률 ≤ 0 제외, EV ≤ 0 → NaN 규칙이 문서에만 있고 구현에 없다 |
| Medium | `factor/pipeline.py::StrategyConfig.resolved_factors` | 구독하지 않은 데이터셋의 팩터를 로그 없이 뺀다(CLAUDE.md §1) |
| Medium | `factor/cli.py::cmd_pbo` | `train_end` 를 넘기지 않아 `select_top_k>0` 전략의 PBO 가 다른 선택 규칙을 잰다 |
| Medium | `factor/research/overfitting.py::probability_of_backtest_overfitting` | 시도를 원수익률 Sharpe 로 순위 매긴다 — 탐색은 초과수익 Sharpe·Calmar 로 고른다 |
| Medium | `factor/data/sharadar.py::SharadarProvider` | `page_size` 를 벤더 상한 10,000 과 대조하지 않는다. 더 크게 주면 첫 페이지 뒤 조용히 멈춘다 |
| Medium | `factor/research/ic.py::forward_returns` | 보유 기간 중 상장폐지 종목이 IC 에서 빠져 낙관 쪽으로 기운다 |

통화(VP-5)·주식분할(EX-1)처럼 벤더 실측이 필요한 의심은 CLAUDE.md §4 에 따라 실계정으로 확인하기 전에는 코드를
고치지 않는다.

## 파일 목록

| 영역 | 리뷰 |
|---|---|
| 데이터 | `factor/data/{provider,schema,store,sharadar}.py.md` (`fmp.py.md` 는 모듈과 함께 삭제, 2026-12-20) |
| DSL | `factor/dsl/{context,expr,registry}.py.md` |
| 팩터 라이브러리 | `factor/library/{_quarterly_ops,_composites,quality,price,value_price,value_ev,growth,acceleration,flow_proxy,experimental,oap}.py.md` |
| 파이프라인·리서치 | `factor/pipeline.py.md`, `factor/research/{ic,overfitting,quantiles,regime,selection}.py.md` |
| 백테스트·최적화 | `factor/backtest/{engine,costs,timing}.py.md`, `factor/optimize/{search,walkforward}.py.md` |
| 포트폴리오·유니버스 | `factor/portfolio/{covariance,score,weights}.py.md`, `factor/universe/{filters,sectors}.py.md`, `factor/holdings.py.md` |
| 진입점 | `factor/{cli,report,tui}.py.md` |
| TAA | `taa/{backtest,data,evaluate,registry,signals,strategy}.py.md` |
| 공유 분석 | `analysis/{metrics,risk}.py.md` |

경로는 모두 `docs/code_reviews/src/opt_portfolio/` 기준이다. 구 VAA(`strategies/`·`core/`·`ui/`·`analysis/` 의
나머지)는 보존 대상이라 리뷰하지 않았다.
