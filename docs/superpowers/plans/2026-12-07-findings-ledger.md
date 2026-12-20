# 감사·리뷰 발견 원장 (2026-12-07)

기준 커밋은 `main` 88c0cc6 이다. 출처는 `AUDIT_MASTER.md`(감사)와
`docs/code_reviews/` 의 파일별 리뷰 46개(+ 색인 `README.md`)다. 코드를 실행하지 않고
정적 판독과 `grep` 으로만 현 상태를 대조했다. 상위 계획은
[`2026-12-07-resolve-remaining-findings.md`](2026-12-07-resolve-remaining-findings.md) 다.

**종료 (2026-12-07).** 318행 전부 닫혔다 — fixed 280 · no-longer-applies 3 · wontfix 12 ·
blocked 23. 열린 행은 없다. 수정 그룹 PR 은 #103~#111, #113~#119 이고 그 전 #86·#88·#89·#90 이
일부를 먼저 고쳤다. 검증은 GitHub CI 와 정적 교차 검토뿐이다 — 실데이터 재측정은
[#100](https://github.com/younghwan91/portfolio-research/issues/100). 등급별 집계는 §3.

**갱신 (2026-12-20).** fixed 291 · no-longer-applies 3 · wontfix 14 · blocked 10 — FMP 어댑터
삭제로 D-1 과 그 뒤의 7행(FMP-4~8·PV-5·SC-3)을, `vaa` extra(#150)와 OU 결함 3-K 두 건(#OUPR)을 닫았다. EN-3·CM-4 는 #100 에서
wontfix 로 정했다.

## 0. 읽는 법

- **위치**는 `src/opt_portfolio/` 기준 `경로::심볼` 이다. 그 밖의 파일은 레포 루트 기준이다.
- **감사 ID** 는 `A 1-x`, `B-x`, `IO-x`, `3-x`, `3-C`, `3-K`, `D-x` 를 그대로 쓴다.
- **리뷰 ID**: 로컬 ID 가 있는 리뷰(AC, CM, EV, EX, FP, GR, OA, PR, QL, QO, VP)는 그대로
  쓴다. 로컬 ID 가 없는 리뷰는 `접두-n` 으로 적고, n 은 그 리뷰 §5 표의 행 번호(1부터)다.
  리뷰가 쓴 "신규-N" 과 번호가 다를 수 있으니 행 번호를 기준으로 읽는다. ID 있는 리뷰의
  번호 없는 행은 `파일#행` 으로 적는다.
- **접두**: FMP fmp, PV provider, SC schema, SH sharadar, ST store, CTX context, EXP expr,
  REG registry, PL pipeline, CLI cli, HD holdings, RP report, TUI tui, IC ic,
  OF overfitting, QT quantiles, RG regime, SEL selection, CO costs, EN engine, TM timing,
  SR search, WF walkforward, CV covariance, SCO score, WT weights, UF filters, SEC sectors,
  TB taa/backtest, TD taa/data, EVA taa/evaluate, TR taa/registry, TS taa/signals,
  TST taa/strategy, MET metrics, RISK risk.
- **중복 제거**: 같은 근본 원인을 여러 리뷰가 인용하면 한 행에 ID 를 모두 적는다.
  등급은 가장 높은 것을 쓴다.
- **그룹 칸**: `G-a + G-b` 는 두 그룹이 각자 소유한 파일 쪽을 고친다는 뜻이고,
  `G-a → G-b` 는 앞 그룹이 먼저라는 뜻이다. 원장을 만들 때 이미 닫혀 있던 행은 `—`,
  #89 로 닫힌 행은 `PIT PR` 이다. 종료 뒤에도 배정 그룹을 남겨 둔다.
- **상태**: `fixed (#NN)` 병합된 PR(둘 이상이면 각 그룹 PR, `—` 뒤는 남은 부분),
  `no-longer-applies — 사유` 착수 시점에 이미 해당 없음, `blocked — 풀리는 조건`,
  `wontfix — 사유`.

## 1. 원장

| ID | 등급 | 위치 | 한 줄 요약 | 제안 수정 | 그룹 | 상태 |
|---|---|---|---|---|---|---|
| A 1-1 · OF-1 · WF-1 | Critical | `factor/research/overfitting.py::deflated_sharpe_ratio` · `factor/optimize/walkforward.py::WalkForwardResult.deflated_sharpe` | 팩터 경로 DSR 이 rf 미차감 원수익률 SR 로 계산됐다 | 기간당 rf 인자 추가, 호출자 전부 전달 (TAA 호출부는 EVA-1 행) | — | fixed (#86) |
| A 3-1 · FMP-1 · SH-1 · CLI-1 | Critical | `factor/data/sharadar.py::_default_get_json` · `factor/data/fmp.py::_default_get_json` | HTTP·연결 오류 메시지에 API 키가 남았다 | 키 없는 메시지, `from None` 으로 체인 끊기 | — | fixed (#86) |
| A 1-2 · EN-1 · CO-5 · TM-1 | High | `factor/backtest/engine.py::run_backtest` | 타이밍·변동성 타깃 노출 변경에 비용이 없었다 | `abs(Δexposure) × linear_rate` 차감 | — | fixed (#86) |
| A 1-3 · EN-2 | High | `factor/backtest/engine.py::run_backtest` | walk-forward test 폴드가 첫 신호일까지 현금이었다 | `span[0]` 을 신호일로 삽입 (잔여는 EN-3 행) | — | fixed (#86) |
| A 1-4 · SH-3 · ST-5 · flow_proxy#1 | High | `factor/data/sharadar.py::insiders`·`load_csv` · `factor/data/store.py::PITStore._upsert` | SF2 분기 합계가 청크·페이지 부분합으로 저장됐다 | 전량 수집 후 1회 집계, 진행 중 분기 제외 (기존 스토어 값은 별도 행) | — | fixed (#86) |
| A 1-5 · CLI-2 · RP-3 | High | `factor/cli.py::_build_parser` | `opt-factor report` 가 항상 `AttributeError` 로 죽었다 | 인자 추가 + 전 서브커맨드 인자 대조 테스트 | — | fixed (#86) |
| A 1-6(일부) · SR-1 | High | `factor/optimize/search.py::_safe_eval` | 탐색이 예외를 로그 없이 −inf 로 삼켰다 | 경고·집계·`MemoryError` 전파·전부 예외면 중단 (잔여는 SR-2 행) | — | fixed (#86) |
| A 3-2 · FMP-2 · SH-2 | Medium | `factor/data/sharadar.py::_default_get_json` · `factor/data/fmp.py::_default_get_json` | 연결 오류·잘린 JSON 이 재시도되지 않았다 | `TransientAPIError` 로 변환 | — | fixed (#86) |
| B-1 · CTX-1 · PL-1 | High | `factor/dsl/context.py::PanelContext.clear_promote_cache` · `factor/pipeline.py::FactorPipeline.evaluator` | 승격 LRU(≈5GB)가 walk-forward 끝까지 남았다 | 캐시 비우기 메서드 + 파이프라인 호출 | — | fixed (#86) |
| B-2 · CTX-2 · EXP-1 · PL-2 · experimental#8 · value_ev#4 · value_price#7 | High | `factor/pipeline.py::FactorPipeline.factor_panel` · `factor/dsl/expr.py::Given` | 일별 그리드 중립화를 D 행 전체에서 돌렸다 | 신호일 행으로 먼저 줄이고 꼬리 적용 (잔여는 EXP-2 행) | — | fixed (#86) |
| B-3 · PL-3 | High | `factor/pipeline.py::FactorPipeline._composite` | 합성 스코어를 시도마다 다시 만들었다 | 순서 보존 키 LRU | — | fixed (#86) |
| B-4(일부) · IC-1 · PL-4 | High | `factor/research/ic.py::forward_returns_at` · `factor/pipeline.py::FactorPipeline._forward_returns` | 폴드마다 D×N 순방향 수익 세 장을 만들었다 | 신호일 위치 계산 + 캐시 (잔여는 CLI-7 행) | — | fixed (#86) |
| D-2(삭제분) · SC-10 · SCO-3 · IC-3 · SEC-3 · QO-4 · CM-5 · flow_proxy#6 | Low | `factor/data/schema.py::fields_by_source` 외 10개 | 미참조 심볼 11개, `05-math-spec.md` §3 의 2단계 합성 서술 | 삭제 + 스펙 §3 정정 (grep 으로 11개 부재 확인) | — | fixed (#88) |
| SCO-2 · SCO-4 | Medium | `factor/portfolio/score.py::trailing_ic_weights` | IC 확정 지연 미절단 look-ahead, NaN 행까지 관측 수로 셈 | 함수 삭제로 소멸 | — | fixed (#88) |
| A 3-10(일부) | Low | `analysis/backtest.py` · `analysis/optimizer.py` · `strategies/vaa.py` | 라이브러리 코드의 `print` | `logging` 전환 (스크립트 경고 억제는 별도 행) | — | fixed (#88) |
| REG-4 | Low | `factor/dsl/registry.py::FactorSpec.scoring_expr` | 독스트링 "선언된 순서대로" 가 실제 고정 순서와 다름 | 실제 순서(역수→윈저→중립화→부호) 명시 | — | fixed (#88) |
| RG-3 | Low | `factor/research/regime.py::classify` | 독스트링 "결측은 앞값으로" 가 `dropna` 동작과 다름 | 독스트링 정정 | — | fixed (#88) |
| CO-4 | Low | `factor/backtest/costs.py::CostModel` | 정가 원칙(할인 반영 금지)이 문서에 없음 | `commission_bps` 설명에 정가 기준 명시 | — | fixed (#88) |
| QL-1 · growth#1 · acceleration#4 · experimental#7 · flow_proxy#7 · oap#6 | High | `factor/dsl/registry.py::FactorSpec.scoring_expr` · `factor/dsl/expr.py::Neutralize`·`CrossSection` | 분기 그리드 윈저·중립화가 공시일 승격 전에 돌아 늦게 공시한 동료 값이 섞인다 (§3, E안 3팩터) | 꼬리를 공시일 승격 뒤 행에서 적용 | PIT PR | fixed (#89) |
| CM-1 · QL-8 | High | `factor/library/_composites.py::altman_z_expr` | X3·X5 가 TTM 이 아닌 단일 분기 → Z 과소, 유니버스 과소 | `F.ebit.ttm()`·`F.revenue.ttm()`, 제외 비율 전후 비교 | PIT PR | fixed (#89) |
| B-7 · CTX-3 | Medium | `factor/dsl/context.py::PanelContext.to_daily` | 종목별 열 교체가 블록을 쪼개고 반복마다 `to_datetime` | numpy 버퍼에 쓰고 한 번에 감싼다 (값 동일) | G-after-PIT·a | fixed (#108) |
| CTX-4 | Medium | `factor/dsl/context.py::PanelContext.design_matrix` | 분기 그리드에 size·beta 중립화를 걸면 분기말 reindex 로 전 종목 NaN (잠복) | 분기 그리드의 연속 통제변수 거부 | G-after-PIT·a | fixed (#108) — 실경로는 #89 가 닫았고 분기 그리드 통제변수 가드 추가 |
| CTX-5 | Low | `factor/dsl/context.py::PanelContext._avail_for` | 소스별 공시일 없으면 SF1 datekey 로 조용히 폴백 → 13F 최대 45일 look-ahead (잠복) | 폴백 대신 `MissingDataError` | G-after-PIT·a | fixed (#108) |
| CTX-7 | Low | `factor/dsl/context.py::PanelContext.trading_calendar` | `calendar` 없으면 daily 첫 프레임 인덱스(삽입 순서 의존) | `calendar` 필수화 또는 `close` 인덱스 | G-after-PIT·a | fixed (#108) |
| EXP-4 | Low | `factor/dsl/expr.py::Shift`·`Momentum`·`Expr.lag` | 음수 `periods` 로 미래 행을 당겨 온다 (§3, 잠복) | 생성 시 `periods ≥ 0` 검사 | G-after-PIT·a | fixed (#108) |
| EXP-5 | Low | `factor/dsl/expr.py::Diff`·`Shift`·`PctChange` | 그리드 검사가 없어 같은 periods 가 분기/거래일로 뜻이 바뀐다 | 분기 그리드 `PctChange` 거부, 그리드별 의미 문서화 | G-after-PIT·a | fixed (#108) |
| EXP-6 · PR-4 · QL-4 | Low | `factor/dsl/expr.py::PctChange` | pandas 기본 `fill_method=pad` 의존, 엔진(`None`)과 규약이 다르다 | `fill_method` 명시, A 1-13 과 같은 공백 규약 | G-after-PIT·a | fixed (#108) |
| EXP-7 · GR-2 · acceleration#5 | Medium | `factor/dsl/expr.py::_GROWTH_DENOM_FLOOR`·`Growth` | 주석·스펙은 "매출 대비 0.1%" 인데 구현은 절대값 1e-9 → 성장률 폭발 | 상대 가드 구현 (E안 `REVENUE_GROWTH_YOY` 수치 변경, 재측정 대기 표기) | G-after-PIT·a | fixed (#108) |
| EXP-8 | Low | `factor/dsl/expr.py::Const` | 상수 단독 팩터가 내부 예외 `_ConstOnly` 로 죽는다 | 사용자용 메시지 예외로 변환 | G-after-PIT·a | fixed (#108) |
| EXP-9 | Low | `factor/dsl/expr.py::_residualize` | 통제변수 결측·관측 부족 날짜를 NaN 으로 버리며 무로그 | 탈락 셀·날짜 수 로그 | G-after-PIT·a | fixed (#108) |
| VP-4 | Low | `factor/dsl/registry.py::FactorSpec.scoring_expr` | 역수 `1/(mcap/x)` 가 `x == 0` 에서 0 이 아닌 NaN | 역수를 `x/mcap` 형태로 직접 계산 | G-after-PIT·a | fixed (#108) |
| REG-2 | Low | `factor/dsl/registry.py::derive_growth`·`derive_acceleration` | `derived_from` 미기재 → `factors` 의 auto 표시 누락 | `derived_from` 채움 | G-after-PIT·a | fixed (#108) |
| REG-3 | Low | `factor/dsl/registry.py::FactorSpec` | `direction`·`winsor`·`category` 런타임 검증 없음 | `__post_init__` 검증 | G-after-PIT·a | fixed (#108) |
| REG-5 | Low | `factor/dsl/registry.py::FactorSpec.evaluate`·`formula` | 운용·스크립트·테스트 참조 0 | 삭제 | G-after-PIT·a | fixed (#108) — `formula` 삭제, `evaluate` 는 #89 뒤 테스트가 써서 유지 |
| A 1-9 · PL-5 · SCO-1 | Medium | `factor/pipeline.py::FactorPipeline.evaluator` · `factor/portfolio/score.py::composite_score` | `w_` 오타 통과, 부분 지정 시 나머지 0, 패널 없는 키가 커버리지 문턱을 올린다 | 모르는 팩터 거부, 기본 균등, `total_w` 를 패널 키로 | G-after-PIT·b | fixed (#119) |
| PL-8 · REG-1 | Medium | `factor/pipeline.py::StrategyConfig.resolved_factors` | 구독 밖 팩터를 로그 없이 뺀다 (§1) | 제외 팩터 경고 (`FactorRegistry.available` 경로 재사용) | G-after-PIT·b | fixed (#119) |
| B-8 · PL-6 · CLI-5 | Medium | `factor/pipeline.py::FactorPipeline.evaluator` | `closeunadj`·`volume` 일별 패널(≈2.5GB)을 탐색 내내 보유 | 패널 선계산 후 필드 해제 (독스트링에 부작용 명시) | G-after-PIT·b | fixed (#119) |
| PL-9 | Medium | `factor/pipeline.py::FactorPipeline.regime_scores` | `sum(Series)` 라 NaN 하나면 종목 탈락 — `composite_score` 커버리지 규칙과 다름, 무로그 | `composite_score` 와 같은 커버리지 규칙 | G-after-PIT·b | fixed (#119) |
| PL-12 | Medium | `factor/pipeline.py::FactorPipeline.factor_panel` | 분기 팩터를 전 거래일 D×N 으로 승격한 뒤 신호일만 쓴다 | `to_daily` 를 신호일 캘린더로 호출 (값 동일) | G-after-PIT·b | no-longer-applies — #89 이후 `FactorSpec.score_panel` 이 분기 팩터를 신호일에서만 승격 |
| PL-14 · B-12(pipeline) | Low | `factor/pipeline.py::FactorPipeline.regime_scores` | 신호일마다 `out.loc[date] = row` Python 루프 | numpy 버퍼에 쓰고 한 번에 감싼다 | G-after-PIT·b | fixed (#119) |
| PL-15 | Low | `factor/pipeline.py::FactorPipeline.run`·`evaluator` | `select_top_k`·`regime_conditional` 우선순위가 두 경로에서 반대 | 둘 다 켠 설정을 로드 시 거부 | G-after-PIT·b | fixed (#119) |
| PL-17 | Low | `factor/pipeline.py::FactorPipeline.selected_scores`·`regime_scores` | 캐시 키에 `horizon`·`signal_freq`·`subscribed` 없음 (잠복) | 키에 추가 | G-after-PIT·b | fixed (#119) |
| PL-18 | Low | `factor/pipeline.py::FactorPipeline.factor_panel` | 캐시 키가 (길이, 처음, 끝) — 충돌 가능, 빈 신호일 `IndexError` | 신호일 전체 해시 키, 빈 입력 검사 | G-after-PIT·b | fixed (#119) |
| PL-19 | Low | `factor/pipeline.py::FactorPipeline.scores`·`_composite` | 캐시 프레임을 호출자와 가변 공유 | 읽기 전용 배열 플래그 또는 복사 | G-after-PIT·b | fixed (#119) |
| SCO-5 | Low | `factor/portfolio/score.py::composite_score` | `min_coverage` 로 NaN 처리한 셀 수 무로그 | 셀 수 로그 | G-after-PIT·b | fixed (#119) |
| A 1-21 · UF-4 | Low | `factor/universe/filters.py::build_universe` | `closeunadj` 없으면 최소주가 필터가 수정주가로 조용히 대체 | `MissingDataError` | G-after-PIT·c | fixed (#104) |
| UF-1 | Medium | `factor/universe/filters.py::build_universe` | 입력이 없으면 ADV·시총·메타 방어 필터가 경고 없이 꺼진다 (§1-b) | 요청 필터의 입력 부재 시 예외 | G-after-PIT·c | fixed (#104) |
| UF-2 | Medium | `factor/universe/filters.py::build_universe` | 필터별 제외 종목·셀 수 무로그, 시총 결측 조용히 제외 | 필터별 제외 수 로그 | G-after-PIT·c | fixed (#104) |
| UF-5 | Low | `factor/universe/filters.py::build_universe` · `docs/factor-system/02-universe-spec.md` §1 | 적자·시총 결측 제외가 스펙 "NaN 통과" 와 다름 | 스펙을 구현(테스트 고정)에 맞춤 | G-after-PIT·c | fixed (#104) |
| UF-6 · SC-9 | Low | `factor/universe/filters.py::build_universe` · `factor/data/schema.py::_META` | 메타(섹터·사명·소재지)가 현재 스냅샷 → 과거에 현재 분류 적용 | 02 스펙 §4 알려진 한계에 기록 | G-after-PIT·c | fixed (#104) |
| UF-7 | Low | `factor/universe/filters.py::UniverseConfig` | 섹터명 오타 → 0종목 유니버스, 범위·음수 문턱 미검사 | 섹터 어휘로 검증 (SEC-3 의 활용 제안 포함) | G-after-PIT·c | fixed (#104) |
| UF-8 | Low | `factor/universe/filters.py::build_universe` | `smallcap_bottom_pct` 가 필터 전 전체 기준 백분위 | 독스트링·02 스펙 명시 | G-after-PIT·c | fixed (#104) |
| UF-9 · B-12(filters) | Low | `factor/universe/filters.py::build_universe` | 정적 마스크를 D 개 리스트로 복제 | 브로드캐스트 (값 동일) | G-after-PIT·c | fixed (#104) |
| CM-3 | Low | `factor/library/_composites.py::piotroski_f_expr` | ROA·CFO·회전율이 단일 분기 값 | TTM 화 (01 스펙의 기간 명시는 G-lib-a) | G-after-PIT·c + G-lib-a | fixed (#104, #115) |
| SEC-1 | Low | `factor/universe/sectors.py::WICS_TO_SECTOR` | 매핑 정확도 실데이터 검증 기록 없음, 키워드 겹침 | 로컬 스토어 industry 분포로 대조 후 수정 | G-after-PIT·c | blocked — 실스토어 industry 분포 대조 필요(로컬 실행). 의심 매핑은 02 스펙 §3, 빈 선택은 SEC-2 경고 (#104) |
| SEC-2 | Low | `factor/universe/sectors.py::wics_mask` | 선택 결과 0종목이어도 무경고 | 경고 | G-after-PIT·c | fixed (#104) |
| SH-4 | Medium | `factor/data/sharadar.py::insiders`·`_finalize_insiders` | `--since` 가 분기 중간이면 끝난 분기를 부분 집계해 영구 고정 (A 1-4 잔여, 휴면) | `since` 를 분기 시작으로 내림 | G-ingest | fixed (#106) |
| SH-5 | Medium | `factor/data/sharadar.py::SharadarProvider.__init__`·`_march_forward` | `page_size` > 10,000 이면 첫 페이지 뒤 조용히 종료 (§1) | 생성 시 벤더 상한 검증 | G-ingest | fixed (#106) |
| PV-1 | Medium | `factor/data/provider.py::normalize_columns` | USD·수정 변형이 없으면 원시 컬럼이 표준 필드로 조용히 통과 | 원시 폴백 시 경고 또는 변형 필수 단언 | G-ingest | fixed (#106) |
| A 1-18 · SH-16 | Low | `factor/data/sharadar.py::_csv_fundamentals` | `dimension` 열 없으면 `KeyError: True` | 열 존재 검사 + 필터 행 수 로그 | G-ingest | fixed (#106) |
| A 3-3 · SH-17 | Low | `factor/data/sharadar.py::_paginate_ndl` | NDL 커서 페이지네이션 상한·반복 검사 없음 | 페이지 상한 + 커서 반복 검사 | G-ingest | fixed (#106) |
| SH-19 · 3-C(청크) | Low | `factor/data/sharadar.py::_DIRECT_CHUNK` · `docs/factor-system/04-data-contract.md` §3 | 문서 청크 크기와 코드(상한 30)가 다르다 | 문서를 코드에 맞춤 | G-ingest | fixed (#106) |
| SH-6 | Low | `factor/data/sharadar.py::_paginate_direct` | `tickers=None`·`from` 없는 테이블은 최신 N행만 — 어댑터가 거부 안 함 | 어댑터에서 거부 | G-ingest | fixed (#106) |
| SH-7 · CLI-11 | Low | `factor/data/sharadar.py::load_csv`·`_load_insiders_csv` · `factor/cli.py::_read_ticker_file` | `read_csv` 기본 `na_values` 로 "NA"·"NULL" 티커가 NaN → 조용히 버림 | 티커 열 `keep_default_na=False` | G-ingest + G-cli | fixed (#106, #118) |
| SH-8 | Low | `factor/data/sharadar.py::_insider_partial_sums` | 해석 불가 주식수 무계수, 전부 NaN 그룹이 0 으로 저장 | 계수 로그, `min_count=1` | G-ingest | fixed (#106) |
| SH-9 | Low | `factor/data/sharadar.py::insiders` | 전 열 `drop_duplicates` 가 같은 거래 두 줄을 지움, NDL 전량 메모리 | 신고 줄 키 기준 중복 제거 | G-ingest | fixed (#106) |
| PV-3 · SH-11 · SH-13 | Low | `factor/data/provider.py::validate_pit_frame` · `factor/data/sharadar.py::fundamentals`·`_csv_fundamentals`·`_csv_institutions` | PIT 위반 정책이 경로마다 다르다 (API 중단, CSV 청크 1%, 기관 미검증) | 공용 판정 함수 하나로 | G-ingest | fixed (#106) |
| PV-2 | Low | `factor/data/provider.py::validate_pit_frame` | NaT 가 비교에서 통과, 해석 불가 문자열은 일반 예외 | NaT 계수·명시 처리 | G-ingest | fixed (#106) |
| SH-12 | Low | `factor/data/sharadar.py::_default_get_json` | 키가 쿼리스트링 — DEBUG 로깅 시 urllib3 가 기록, `InvalidURL` 도 5회 재시도 | 영구 오류 재시도 제외, urllib3 로거 상한 | G-ingest | fixed (#106) |
| SH-14 | Low | `factor/data/sharadar.py::_ticker_param`·`accessible_tickers` | NDL 티커 한 값 URL 길이, `api="ndl"` 에서도 직판 URL | NDL 청크 길이 상한, API 별 URL | G-ingest | fixed (#106) |
| SH-15 | Low | `factor/data/sharadar.py::_fetch` | 재시도 `before_sleep` 로그 없음 | `before_sleep_log` | G-ingest | fixed (#106) |
| SH-20 · FMP-9 | Low | `factor/data/sharadar.py` · `factor/data/fmp.py` (예외 클래스) | 같은 이름의 예외를 모듈마다 정의 | 공용 예외 모듈 | G-ingest | fixed (#106) |
| PV-4 · D-2(DataProvider) | Low | `factor/data/provider.py::DataProvider` | 참조 0, 실제 어댑터 인터페이스와도 어긋남 | 삭제 (또는 실제 인터페이스로 갱신) | G-ingest | fixed (#106) |
| SC-4 | Low | `factor/data/schema.py::_PRICE`(mcap, ev) · `SourceTable` | 원천은 DAILY 인데 `source="SEP"`, 어휘에 DAILY 없음 | DAILY 추가, 미적재 검출 | G-ingest | fixed (#106) |
| SC-5 | Low | `factor/data/schema.py::FIELDS` | 이름 중복 검사 없이 dict 로 조립 | 조립 시 중복 예외 | G-ingest | fixed (#106) |
| SC-6 | Low | `factor/data/schema.py::FieldSpec` | frozen 인데 `vendor: dict` → `hash()` TypeError | `MappingProxyType` 또는 튜플 쌍 | G-ingest | fixed (#106) |
| SC-7 | Low | `factor/data/schema.py::_BALANCE` | `*avg` 필드가 ARQ 에서 전부 null 인데 desc 에 경고 없음 | desc 에 `avg_balance()` 안내 | G-ingest | fixed (#106) |
| ST-1 | Medium | `factor/data/store.py::PITStore.detect_adjustment_factors` | 겹침 1행이면 std=0 → 정정 1행 비율로 전 이력 재조정 | 최소 겹침 일수·계수 범위 검증 | G-store | fixed (#111) |
| ST-2 | Medium | `factor/data/store.py::PITStore.detect_adjustment_factors` | 비율 불일치 티커를 무로그로 건너뛰어 경계 가짜 수익이 남는다 | 경고 + 티커 목록 | G-store | fixed (#111) |
| ST-3 | Medium | `factor/data/store.py::PITStore.known_tickers` | `tickers` 테이블을 안 봐 `--universe store` 가 비거나 좁혀짐 (휴면) | `tickers` 테이블 사용 | G-store | fixed (#111, #118) |
| ST-4 · CLI-12 · TUI-2 | Medium | `factor/data/store.py::PITStore.__init__` · `factor/cli.py::_open_existing` · `factor/tui.py::show_store` | 읽기 전용 모드가 없고 열 때마다 DDL — 원본 스토어는 `status` 도 실패 | `read_only` 모드 추가 후 읽기 명령 전환 | G-store → G-cli | fixed (#111, #118) |
| B-5 · ST-6 | Medium | `factor/data/store.py::PITStore._load_prices` | object 티커 4,570만 행 + `pivot_table` 4회 + `ORDER BY` (피크 6~8GB) | 정수 코드 산포, 기존 경로와 `assert_frame_equal` 대조 | G-store | fixed (#111) — 스토어 복사본 대조 완료(아래 G-store) |
| B-9 · ST-7 | Medium | `factor/data/store.py::PITStore._load_quarterly`·`build_context` | 분기 테이블 `SELECT *` + 44필드 전부 피벗 | 필요한 필드 목록만 조회 | G-store | fixed (#111, #123) — `build_context(quarterly_fields=)` 추가(#111), 호출 쪽 `cli.strategy_fields`·`context_fields` 연결(#123) |
| A 1-19 · ST-9 | Low | `factor/data/store.py::PITStore._upsert_events` | DELETE·INSERT 가 트랜잭션 밖, 독스트링과 반대로 최신 우선 | BEGIN/COMMIT/ROLLBACK, 독스트링 정정 | G-store | fixed (#111) |
| ST-10 | Low | `factor/data/store.py::PITStore._upsert_events` | NULL 키 미제거 → 중복 누적·기존 행 소실 | 키 결측 행 제거 + 로그 | G-store | fixed (#111) |
| ST-11 | Low | `factor/data/store.py::PITStore._upsert` | `COALESCE` 가 덮어쓰기(주석과 다름), 병합 갱신 행 미계수 | 주석·계약 정정, 갱신 행 수 반환 | G-store | fixed (#111) |
| ST-12 | Low | `factor/data/store.py::PITStore._upsert` | 배치 중복·`to_numeric` 손실 무계수 | 원인별 감소 로그 | G-store | fixed (#111) |
| ST-13 | Low | `factor/data/store.py::PITStore._upsert` | "최초 공시 우선" 이 배치 간에는 적재 순서 의존 — 미문서 | 모듈 독스트링·데이터 계약 기록 | G-store | fixed (#111, #122) — 모듈 독스트링(#111), `04-data-contract.md` §2(#122) |
| ST-14 | Low | `factor/data/store.py::PITStore._init_schema` | PK·UNIQUE 제약 없음 | 적재 후 키 중복 단언 | G-store | fixed (#111, #118) |
| ST-15 | Low | `factor/data/store.py::PITStore.upsert_tickers` | 기존 티커 행 미갱신, 불안정 정렬 | 갱신 정책 + 안정 정렬 | G-store | fixed (#111) |
| ST-16 | Low | `factor/data/store.py::PITStore.coverage` | `actions`·`sp500` 미보고 | 보고 항목 추가 | G-store | fixed (#111) |
| ST-17 | Low | `factor/data/store.py::PITStore.build_context` | 벤치마크·필드 부재 무경고, `tickers=[]` 가 전 종목, `'ARQ'` 리터럴 | 경고, 빈 목록 거부, 상수 사용 | G-store | fixed (#111) |
| ST-18(검증) | Low | `factor/data/store.py::PITStore.rescale_prices` | 계수 0·음수 허용, 인덱스 없는 티커별 UPDATE | 계수 검증 (원시값 단정은 SC-8 행) | G-store | fixed (#111) |
| IO-3 · ST-20 | Low | `factor/data/store.py::PITStore.__init__` | DuckDB `memory_limit`·`threads` 미지정 | 옵션 + `SET` | G-store | fixed (#111) |
| A 1-7 · HD-1 · CLI-3 · TUI-1 | Medium | `factor/holdings.py::current_holdings` · `factor/cli.py::cmd_holdings` · `factor/tui.py::show_holdings` | 엔진과 다른 선정·비중 규칙, BL 시총 look-ahead, 노출 미반영 | 엔진 `_weights_for`·`select_with_band` 재사용 + 마지막 리밸런싱 대조 테스트 | G-cli | fixed (#118) |
| A 1-8 · HD-2 | Medium | `factor/holdings.py::current_holdings` | `--as-of` 가 데이터 이전이면 최신일로 감긴다 | 위치 < 0 이면 예외 | G-cli | fixed (#118) |
| PL-11 · CLI-4 | Medium | `factor/cli.py::cmd_pbo` · `factor/pipeline.py::FactorPipeline.evaluator` | `train_end` 없이 평가 → `select_top_k>0` 전략의 PBO 가 1/N 합성을 잰다 | `cmd_pbo` 가 거부·선택 고정, evaluator 경고 | G-cli + G-after-PIT·b | fixed (#118, #119) |
| RP-1 | Medium | `factor/report.py::_judgment_gates` | 게이트 ③ 분모가 탐색 공간이 아닌 관측 범위 → 사실상 이진 판정 | 공간 범위 분모, 범주형·폴드 1개 처리 | G-cli | fixed (#118) |
| RP-2 | Medium | `factor/report.py::render_tearsheet` | 공식 배지인데 지표·차트는 단일 백테스트에서 나온다 (잠복) | 배지일 때 `wf.oos_returns` 사용 | G-cli | fixed (#118) |
| B-4(잔여) · CLI-7 | Low | `factor/cli.py::cmd_validate`·`cmd_report` | 순방향 수익을 D×N 세 장으로 만든다 | `forward_returns_at` 사용 | G-cli | fixed (#118) |
| 3-C(키 안내) · CLI-8 | Low | `factor/cli.py::_ingest_sharadar` | 키 없음 메시지가 `NASDAQ_DATA_LINK_API_KEY` 만 말한다 | `SHARADAR_API_KEY` 안내 | G-cli | fixed (#118) |
| CLI-9 | Low | `factor/cli.py::_ingest_sharadar` | 키 검사가 네트워크 호출 뒤 | 검사를 앞으로 | G-cli | fixed (#118) |
| CLI-10 | Low | `factor/cli.py::_ingest_sharadar` | `--tables` 정규화·사전 검증 없음 → 부분 적재 후 실패 | strip·소문자화·사전 검증 | G-cli | fixed (#118) |
| CLI-13 | Low | `factor/cli.py::cmd_holdings` | 타이밍 출력이 `--as-of` 무시, "None일" 라벨, 이진 문구 | `as_of` 기준 연속 노출 표시 | G-cli | fixed (#118) |
| CLI-14 | Low | `factor/cli.py::cmd_report` | 팩터 수가 구독 밖 포함, IC 행 이름이 빈 라벨 가능 | `resolved_factors`, 이름 폴백 | G-cli | fixed (#118) |
| A 3-7 · RP-4 | Low | `factor/report.py::render_tearsheet` | 제목·셀·티커(`innerHTML`) HTML 이스케이프 없음 | `html.escape` 전면 적용 | G-cli | fixed (#118) |
| CLI-15 | Low | `factor/cli.py::_ingest_csv` | `--since`·`--tables`·`--api`·`--chunk` 를 조용히 무시 | 지정 시 거부 | G-cli | fixed (#118) |
| CLI-16 | Low | `factor/cli.py::_build_dataclass` | 설정 타입 검증 없음, 방어 장치 0 무경고 (§1-b) | 타입 검증 + 경고 | G-cli | fixed (#118) — §1-b 경고, 타입 검증은 #102 |
| CLI-17 | Low | `factor/cli.py::cmd_validate` | 패널 루프 후 승격 캐시 미해제 | `clear_promote_cache` | G-cli | fixed (#118) |
| D-3(PBO) · CLI-18 · OF-7 | Low | `factor/cli.py::cmd_pbo` · `factor/research/overfitting.py::PBOResult.is_overfit` | `pbo < 0.3` 직접 비교, `is_overfit`(0.5)은 테스트 전용, 독스트링이 사실과 다름 | 관문 문턱 상수를 overfitting 에 두고 CLI 가 사용, 독스트링 정정 | G-research → G-cli | fixed (#110, #118) |
| ST-19 | Low | `factor/cli.py::_ingest_csv` | CSV 가격 적재가 재조정 탐지를 거치지 않는다 | `detect_adjustment_factors` 호출 (ST-1·ST-2 뒤) | G-store → G-cli | fixed (#111, #118) |
| HD-3 | Low | `factor/holdings.py::current_holdings` | 유니버스 행이 없거나 비면 필터 없이 선정 (주석과 반대) | 예외 | G-cli | fixed (#118) |
| HD-4 | Low | `factor/holdings.py::current_holdings` | `price` 가 배당 조정 종가라 과거 체결가가 아니다 | `closeunadj` 출력 | G-cli | fixed (#118) |
| HD-5 | Low | `factor/holdings.py::current_holdings` | 월중 `as_of` 면 스코어·유니버스 날짜가 섞인다 | 신호일 하나로 통일 | G-cli | fixed (#118) |
| HD-6 | Low | `factor/holdings.py::current_holdings` | NaN 비중이 CSV 로 나갈 수 있음, 합·유한성 검사 없음 | 유한·합 1 단언 | G-cli | fixed (#118) |
| HD-7 | Low | `factor/holdings.py::rebalance_plan` | 0→0 이 "매도", 음수가 "매수", `current` 합 미검증 | 라벨 규칙·입력 검증 | G-cli | fixed (#118) |
| RP-5 | Low | `factor/report.py::render_tearsheet` | 빈 보유에서 `int(NaN)` ValueError, 죽은 분기 | 가드, 죽은 분기 삭제 | G-cli | fixed (#118) |
| RP-6 | Low | `factor/report.py::_holdings_section` | 퍼널 "후보" 가 전 기간 등장 수와 같은 값 | 실제 후보 수 전달 | G-cli | fixed (#118) |
| RP-7 | Low | `factor/report.py::_judgment_gates` | ④ PBO·⑤ 비용 2배가 항상 "미실행" (② rf 규약은 #86 으로 해소) | PBO·비용 2배 결과 입력 경로 | G-cli | fixed (#118) |
| RP-8 | Low | `factor/report.py::render_tearsheet` | `<!DOCTYPE html>`·`lang` 없음 | 추가 | G-cli | fixed (#118) |
| RP-9 | Low | `factor/report.py::_CSS` | 판정 글자·배지·muted·히트맵 대비 3.3~4.4:1, 다크 테마 상태색 | 4.5:1 이상 색 | G-cli | fixed (#118) |
| RP-10 | Low | `factor/report.py::_monthly_heatmap` | 연간 셀 `pos`/`negv` 클래스가 적용되지 않음 | 선택자 범위 수정 | G-cli | fixed (#118) |
| RP-11 | Low | `factor/cli.py::cmd_report` | `write_text` 에 `encoding` 없음, 원자적 쓰기 없음 | utf-8 + 임시 파일 교체 | G-cli | fixed (#118) |
| RP-12 | Low | `factor/cli.py::cmd_report` | IC 표 `t` 를 문자열로 정렬 | 숫자로 정렬 | G-cli | fixed (#118) |
| RP-13 | Low | `factor/report.py::_equity_svg` | 그리드 1~5배 고정, 0 이하 equity 에서 polyline 깨짐 | 범위 기반 눈금, 비유한 가드 | G-cli | fixed (#118) |
| TUI-3 | Low | `factor/tui.py::run` | `except Exception` 이 트레이스백·`MemoryError` 를 삼킨다 | `MemoryError` 재던짐, `logger.exception` | G-cli | fixed (#118) |
| TUI-4 | Low | `factor/tui.py::show_backtest` | 메뉴마다 `_pipeline` 으로 패널을 다시 만든다 | 세션 캐시 | G-cli | fixed (#118) |
| TUI-5 | Low | `factor/tui.py::_describe` | 인코딩 없음, 한 파일 예외가 목록 전체를 막음 | utf-8, 파일별 예외 처리 | G-cli | fixed (#118) |
| TUI-6 | Low | `factor/tui.py::main` | `--config` 존재 미검사 | 시작 시 검사 | G-cli | fixed (#118) |
| TUI-7 | Low | `factor/tui.py::CONFIG_DIR` | `parents[3]` 이 소스 트리 레이아웃 가정 | 인자·환경변수로 | G-cli | fixed (#118) |
| TUI-8 | Low | `factor/tui.py::show_holdings` | `Namespace` 수작업 — 서브파서와 속성 일치 미보장 | 파서로 생성 또는 대조 테스트 | G-cli | fixed (#118) |
| A 1-13 · EN-4 · PL-7 · PL-16 | Medium | `factor/backtest/engine.py::run_backtest` · `factor/pipeline.py::FactorPipeline.evaluator`·`exposure` | 거래정지 재개 갭 수익이 `fill_method=None`+`fillna(0)` 로 사라진다 | 일시 공백은 마지막 관측가로 잇고 폐지 후 NaN 유지 (수치 변경, 재측정 대기) | G-engine → G-after-PIT·b | fixed (#113, #119) |
| A 1-14 · EN-5 | Medium | `factor/backtest/engine.py::run_backtest` | 후보 0 인 리밸런싱일에 보유 중인데 수익 0 | 직전 보유 유지 + 경고 | G-engine | fixed (#113) |
| B-6 · EN-6 | Medium | `factor/backtest/engine.py::run_backtest` | 세그먼트마다 전 종목 수익률 행 복사, 불리언 마스크 O(D) | 위치 슬라이스 + 보유 열만 (값 동일) | G-engine | fixed (#113) |
| 3-C(격리) · EN-7 · WF-6 | Medium | `factor/backtest/engine.py` · `factor/optimize/walkforward.py` (import) · `config.py` | 팩터 엔진이 VAA 설정 모듈의 `RISK_FREE_RATE` 를 import | 상수를 `factor/` 에 두고 `config.py` 가 재수출 | G-engine → G-optimize | no-longer-applies — fd6eaad 부터 엔진·`walkforward.py` 가 `opt_portfolio.constants`(표준 라이브러리 전용)에서 import, `config.py` 는 재수출 |
| CO-1 · EN-8 | Medium | `factor/backtest/costs.py::CostModel.rebalance_cost` · `factor/backtest/engine.py::run_backtest` | `adv_dollars` 미전달 → √충격 비용이 조용히 0 (§1-b, 잠복) | impact 설정 시 ADV 계산·전달, 없으면 거부 | G-engine | fixed (#113) |
| CO-2 | Low | `factor/backtest/costs.py::CostModel.rebalance_cost` | ADV 결측 0(낙관), ADV 0 이면 inf | 결측 경고, 0 ADV 가드 | G-engine | fixed (#113) |
| CO-3 | Low | `factor/backtest/costs.py::CostModel` | 음수 bp·계수 검증 없음, 0 비용 무경고 | `__post_init__` 검증·경고 | G-engine | fixed (#113) |
| EN-9 | Low | `factor/backtest/engine.py::select_with_band`·`run_backtest` | 풀 크기 `int()` 와 밴드 `round()` 가 달라 밴드 안 종목이 잘린다 | 같은 반올림 규칙 | G-engine | fixed (#113) |
| EN-10 | Low | `factor/backtest/engine.py::_select` | 유니버스 인덱스에 날짜가 없으면 필터를 조용히 건너뜀 | 예외 | G-engine | fixed (#113) |
| EN-12 | Low | `factor/backtest/engine.py::BacktestResult.stats`·`run_backtest` | 보고 회전율: 첫 매수 0.5, 노출 0 구간 리밸런싱 포함 | 보고 정의 정정 (비용 계산은 유지) | G-engine | fixed (#113) |
| EN-13 | Low | `factor/backtest/engine.py::_drift_segment` | Σw0 = 1 전제를 검사하지 않는다 | 단언 | G-engine | fixed (#113) |
| EN-14 | Low | `factor/backtest/engine.py::BacktestConfig`·`_weights_for` | `cov_window<60` 이면 영원히 동일가중, `value` 조용한 폴백 | 설정 검증 + 폴백 경고 | G-engine | fixed (#113) |
| TM-2 | Low | `factor/backtest/timing.py::momentum_exposure` | 중간 NaN 하나가 200행 동안 노출 1.0 을 강제 | NaN 처리 규칙 + 문서 | G-engine | fixed (#113) |
| TM-3 | Low | `factor/backtest/timing.py::volatility_target_exposure` | `fillna(1.0)` 이 clip 뒤, 인자 검증 없음 | 순서 교정·인자 검증 | G-engine | fixed (#113) |
| TM-4 · TM-5 | Low | `factor/backtest/timing.py::macro_exposure` | 결측을 위험 없음으로 채움, `reduction>1` 미검증, 운용 참조 0 (테스트 전용) | 삭제(테스트 포함) 또는 결측=위험·검증 | G-engine | fixed (#113) |
| D-3(타이밍) · TM-6 · PL-13(exposure) | Medium | `factor/backtest/timing.py::combine_exposures` · `factor/pipeline.py::FactorPipeline.exposure` | 테스트는 복제본만 검증, 두 구현이 조인·클립에서 다르다 | 의미 확정 후 운용 경로가 `combine_exposures` 호출 | G-engine → G-after-PIT·b | fixed (#113, #119) |
| TM-7 · B-12(timing) | Low | `factor/backtest/timing.py::momentum_exposure` | 히스테리시스 루프의 날짜별 `.loc` | numpy 배열 루프 | G-engine | fixed (#113) |
| A 1-6(잔여) · SR-2 · WF-2 | Medium | `factor/optimize/search.py::_check_failures` · `factor/optimize/walkforward.py::top_k_params` | 유한 시도가 0개(예외+−inf 혼합, 전부 −inf)여도 첫 시도로 test 를 돈다 | 유한 시도 없으면 `RuntimeError` (고정 테스트 갱신) | G-optimize | fixed (#116) |
| B-11 · SR-3 · WF-4 · CLI-6 | Medium | `factor/optimize/walkforward.py::run_walk_forward` · `factor/optimize/search.py::_bayesian` | bayesian 이 같은 파라미터를 같은 구간에서 재평가 (범주형 3값에 24회) | (파라미터, 구간) 메모, `n_trials` 는 유지 | G-optimize | fixed (#116) |
| A 1-20 · WF-3 · CLI-19 | Low | `factor/optimize/walkforward.py::walk_forward_folds` | 소수 학습 연수가 `int()` 로 잘린다 | `months=round(x*12)` | G-optimize | fixed (#116, CLI 사전 검사 #118) |
| WF-5 · B-12(walkforward) | Low | `factor/optimize/walkforward.py::_rss_gb` | 페이지 크기 4096 하드코딩 | `os.sysconf("SC_PAGE_SIZE")` | G-optimize | fixed (#116) |
| SR-4 | Low | `factor/optimize/search.py::search`·`grid_params` | grid 가 `n_trials` 무시, 격자 상한 없음 | 무시 시 경고, 상한 검사 | G-optimize | fixed (#116) |
| SR-5 | Low | `factor/optimize/search.py::_bayesian`·`_propose_ei` | GP 제안 예외가 `_safe_eval` 밖, −inf 영역 반복 제안 | 제안 실패 시 랜덤 폴백, −inf 반영 | G-optimize | fixed (#116) |
| SR-6 | Low | `factor/optimize/search.py::search` | `n_trials=0` 이면 `max([])` | 입력 검증 | G-optimize | fixed (#116) |
| SR-7 | Low | `factor/optimize/search.py::grid_params` | kind 미검증(오타가 cat), int 축이 `np.int64` | kind 검증, `int()` 변환 | G-optimize | fixed (#116) |
| WF-7 | Low | `factor/optimize/walkforward.py::walk_forward_folds` | 60일 미만 마지막 test 꼬리를 무로그 폐기 | 로그 | G-optimize | fixed (#116) |
| WF-8 | Low | `factor/optimize/walkforward.py::walk_forward_folds` · `docs/factor-system/05-math-spec.md` §5 | embargo 달력일과 "≥ 보유기간" 문서 계약 불일치 | 문서·독스트링 정정 | G-optimize + G-research | fixed (#116, #110) |
| WF-9 | Low | `factor/optimize/walkforward.py::run_walk_forward` | `train_end` 전달을 시그니처 이름으로만 판정 | 명시 프로토콜·플래그 | G-optimize | fixed (#116) |
| WF-10 | Low | `factor/optimize/walkforward.py::WalkForwardResult.deflated_sharpe` | 목적값이 전부 같으면 sr_var=0 → 디플레이션 소멸, 무경고 | 경고 | G-optimize | fixed (#116) |
| WF-12 | Low | `factor/optimize/walkforward.py::WalkForwardResult.param_stability` | `ensemble_k>1` 이면 표가 실제 test 파라미터 집합이 아니다 | 앙상블 집합 표시 | G-optimize | fixed (#116) |
| A 1-10 · CV-1 · CV-5 · WT-4 | Medium | `factor/portfolio/covariance.py::ledoit_wolf_cc`·`nearest_psd` · `factor/portfolio/weights.py::_prep_cov`·`hrp` | 무변동 종목 하나가 공분산 전체를 NaN 으로 → `LinAlgError` | var ≤ 0 이면 원인 종목명 예외, 엔진은 equal 폴백 + 경고 | G-portfolio → G-engine | fixed (#105, #113, holdings #118) |
| A 1-11 · WT-3 | Medium | `factor/portfolio/weights.py::_solve_mvo`·`risk_parity` | SLSQP `res.success` 무시 | 미수렴 경고 + 동일가중 폴백 | G-portfolio | fixed (#105) |
| WT-1 | Medium | `factor/portfolio/weights.py::cap_sector_weights` | 재배분 후 종목 상한 미재적용 (sectorcap 설정 6.25% > 6%) | 두 상한 교대 적용, 동시 불가 알림 | G-portfolio | fixed (#105) |
| WT-2 | Medium | `factor/portfolio/weights.py::cap_sector_weights` | 받을 종목이 전부 0 비중이면 축소 전으로 복귀 → 섹터 상한 무시 | 0 비중 처리 + 경고 | G-portfolio | fixed (#105) |
| WT-5 | Low | `factor/portfolio/weights.py::cap_and_normalize` | `n·max_weight < 1` 이면 1/n 을 무경고 반환 (E안 16종목 이하) | 경고 | G-portfolio | fixed (#105) |
| WT-6 | Low | `factor/portfolio/weights.py::cap_and_normalize` | 고정 종목 미제외로 느린 수렴, 경계에서 미세 초과 | water-filling | G-portfolio | fixed (#105) |
| WT-7 | Low | `factor/portfolio/weights.py::compute_weights` | 출력 사후검사(유한·합 1·상한) 없음 | 단언 | G-portfolio | fixed (#105) |
| WT-8 | Low | `factor/portfolio/weights.py::cap_sector_weights` | 실행 불가 상한이면 원본을 무로그 반환 | 경고 | G-portfolio | fixed (#105) |
| WT-9 | Low | `factor/portfolio/weights.py::black_litterman` | 시총 결측 0, `to_numeric` 없음 — 스킴마다 결측 처리 다름 | `value_weight` 와 같은 처리 | G-portfolio | fixed (#105) |
| WT-10 | Low | `factor/portfolio/weights.py::compute_weights` | `**kwargs` 가 스킴에 따라 버려지거나 TypeError | 스킴별 허용 키 검증 | G-portfolio | fixed (#105) |
| WT-11 · CV-4 | Low | `factor/portfolio/weights.py::WeightFn`·`DEFAULT_IR_SCALE` · `factor/portfolio/covariance.py::annualize` | 미참조 별칭·함수, 252·IR 상수가 엔진과 중복 | 삭제, 상수 한 곳 (엔진은 G-engine 에서 참조) | G-portfolio → G-engine | fixed (#105, #113) |
| WT-12 | Low | `factor/portfolio/weights.py::hrp` | 원 논문의 d̃ 대신 d 로 연결 | 독스트링에 명시 | G-portfolio | fixed (#105) |
| CV-2 | Low | `factor/portfolio/covariance.py::ledoit_wolf_cc` | `dropna(how="any")` 로 줄어든 행 수 무로그 | 로그 | G-portfolio | fixed (#105) |
| CV-3 | Low | `factor/portfolio/covariance.py::ledoit_wolf_cc` | inf 수익률을 거르지 않는다 | 입력 유한성 검사 | G-portfolio | fixed (#105) |
| IC-2 · QT-1 | Medium | `factor/research/ic.py::forward_returns`·`rank_ic` · `factor/research/quantiles.py::quantile_returns` | 보유 중 상장폐지 종목이 IC·분위에서 빠져 낙관 쪽 | 폐지 시 마지막 관측가 청산, 빠진 수 로그 | G-research | fixed (#110) |
| OF-2 | Medium | `factor/research/overfitting.py::probability_of_backtest_overfitting` | IS 최적을 원수익률 SR 로 골라 탐색 규칙과 다르다 | 탐색 목적함수로 순위 | G-research | fixed (#110) |
| SEL-1 | Medium | `factor/research/selection.py::select_factors_residual` | 첫 후보 기여도가 NaN 이면 그게 max 로 뽑혀 전진 선택 중단 | NaN 제외 후 max | G-research | fixed (#110) |
| D-3(레짐) · RG-1 · RG-2 · PL-13(regime) | Medium | `factor/research/regime.py::weights_for_regime` · `factor/pipeline.py::FactorPipeline.regime_scores` | 테스트는 복제본만, 폴백 척도(1.0×N 대 1/N)가 다름, `floor<0` 미검증 | 함수 의미·검증 확정 후 운용 경로가 호출 | G-research → G-after-PIT·b | fixed (#110, #119) |
| PL-10 · SEL-2 | Medium | `factor/pipeline.py::FactorPipeline.regime_scores`·`selected_scores` · `factor/research/selection.py::select_factors` | IC 지연을 신호 행 수로 둔다 → ME 외 그리드에서 미래 수익 유입 (잠복) | ME 외 거부 또는 거래일 기준 지연 | G-research + G-after-PIT·b | fixed (#110, #119) |
| SEL-3 | Low | `factor/research/selection.py::SELECTORS` | 오타 KeyError 가 탐색에서 −inf 로 기록, 로드 시 검증 없음 | 검증 함수 제공, 설정 로드에서 호출 | G-research → G-after-PIT·b | fixed (#110, #119) |
| IC-5 | Low | `factor/research/ic.py::summarize_ic` | 기본 `horizon=21` 이 일별 전제, 월간 표본에서 t 과소 | 인자 필수화 | G-research | fixed (#110) |
| IC-6 | Low | `factor/research/ic.py::forward_returns`·`rank_ic` | 진입가 0 이면 ±inf 가 순위에 들어간다 | inf → NaN | G-research | fixed (#110) |
| OF-3 | Low | `factor/research/overfitting.py::probability_of_backtest_overfitting` | N 홀수면 중앙 순위 λ=0 이 과적합에서 빠진다 | 동률 규약 명시 | G-research | fixed (#110) |
| OF-4 | Low | `factor/research/overfitting.py::probability_of_backtest_overfitting` | 부분 결측 0 채움 무로그, `n_blocks` 홀수 미검사 | 로그·검증 | G-research | fixed (#110) |
| OF-5 | Low | `factor/research/overfitting.py::deflated_sharpe_ratio` | sr_var 기본값을 "보수적" 이라 적지만 반대 | 독스트링 정정 | G-research | fixed (#110) |
| OF-6 | Low | `factor/research/overfitting.py::deflated_sharpe_ratio` · `docs/factor-system/05-math-spec.md` §5·§6 | DSR 관문이 독스트링·CLI(≥)·스펙(>) 마다 다르고 스펙에 초과수익 규약 없음 | CLI 기준으로 문서 통일 | G-research | fixed (#110) |
| QT-2 | Low | `factor/research/quantiles.py::analyze_quantiles` | `spread_t` 에 보유 겹침 보정 없음 | `horizon` 인자·그리드 검사 | G-research | fixed (#110) |
| QT-3 | Low | `factor/research/quantiles.py::top_quantile_turnover` | 입력 그리드와 `freq` 가 다르면 단위가 바뀐다 | 그리드 검사 | G-research | fixed (#110) |
| QT-4 | Low | `factor/research/quantiles.py::analyze_quantiles` | 스프레드 t 의 표본 수 `n` 미보고 | 결과에 포함 | G-research | fixed (#110) |
| RG-4 | Low | `factor/research/regime.py::factor_ic_by_regime` | 문턱이 날짜 수, `unknown` 열, 전체 표본 look-ahead 경고 없음 | 관측 수 문턱, 연구 전용 명시 | G-research | fixed (#110) |
| SEL-4 | Low | `factor/research/selection.py::select_factors` | `[:k]` 뒤 `min_ic` 적용으로 k 미만 선택, 후퇴 사유 무로그 | 문턱 후 자르기, 사유 로그 | G-research | fixed (#110) |
| B-12(selection) | Low | `factor/research/selection.py::select_factors_residual` | 신호일마다 `concat`·`lstsq`·레이블 setitem | numpy 배열화 | G-research | fixed (#110) |
| A 3-10(잔여) | Low | `scripts/factor_lab.py` · `scripts/regime_ic.py` | 전역 `warnings.filterwarnings("ignore")` 가 조용한 절단 신호를 숨긴다 | 특정 경고만 필터 | G-research | fixed (#110) |
| QL-2 · EX-3 · OA-4 | Medium | `factor/library/quality.py::DEBT_RATIO` 외 8개 · `factor/library/experimental.py::SGNA_GP`·`TAX_EBIT` · `factor/library/oap.py::BOOK_LEVERAGE`·`CH_EQUITY` | 음수·0 분모로 부호가 뒤집혀 자본잠식·적자 기업이 상위 | 분모 ≤ 0 이면 NaN | G-lib-a | fixed (#115) |
| VP-1 | Medium | `factor/library/value_price.py::PEG_TTM` | 성장률 ≤ 0 NaN 미구현 → 음수 PEG 최상위, 1년 vs 스펙 3년 | 가드 + 스펙 정합 | G-lib-a | fixed (#115) |
| EV-1 | Medium | `factor/library/value_ev.py::EV_EXPR`·`EV_FACTORS`·`EV` | 스펙의 "EV ≤ 0 은 NaN" 미구현 → 순현금 기업 부호 반전 | 가드 | G-lib-a | fixed (#115) |
| EX-2 | Medium | `factor/library/experimental.py::CBOP` | 인용 논문 정의와 다르다 (GP 기반, 1분기 GP + 1년 잔액 변화) | 정의 맞춤 또는 실험 이름·독스트링 정정 | G-lib-a | fixed (#115) — TTM 매출총이익으로, 원 논문과 남은 차이(GP·유동부채)는 독스트링 기록 |
| VP-2 · EV-2 | Low | `factor/library/value_price.py::PACR` · `factor/library/value_ev.py::EV_FACTORS["EV_AC"]` | 발생액이 클수록 좋다고 보는 방향 — 다른 발생액 팩터와 반대 | 방향 근거 기록 또는 반전 | G-lib-a | fixed (#115) — 방향 근거 기록, IC 를 본 뒤라 부호는 뒤집지 않음 |
| EV-3 | Low | `factor/library/value_ev.py::EV_EXPR` · `docs/factor-system/01-factor-spec.md` §2 | 스펙 첫 식의 소수주주지분이 빠졌고 스펙 안 두 식도 다르다 | 스펙 식 하나로 정리, 코드 정합 | G-lib-a | fixed (#115) |
| VP-3 | Low | `factor/library/value_price.py::PER` 등 | 스펙은 분기 연율화, 코드는 한 분기 순이익 | 스펙 정정 | G-lib-a | fixed (#115) |
| EX-4 | Low | `factor/library/experimental.py::ACCRUAL_CF` | `AC_A` 와 분모만 다른 같은 신호 — 시도 수만 늘림 | 하나 제거 또는 탐색 풀 제외 | G-lib-a | wontfix — 설정 3개가 쓰고 그 풀에 `AC_A` 가 함께 없다, 근거는 독스트링 (#115) |
| EX-5 | Low | `factor/library/experimental.py::NET_ISSUANCE` | Daniel·Titman 인용과 다른 식 | 독스트링 정정 | G-lib-a | fixed (#115) |
| EX-6 | Low | `docs/factor-library.md` (CBOP 예제) | 예제의 `neutralize` 가 실제 정의와 다름 | 예제 정정 | G-lib-a | fixed (#115) |
| OA-1 | Low | `factor/library/oap.py::COMPOSITE_DEBT_ISSUANCE` | 독스트링은 로그 증가율, 코드는 비율 | 일치시킴 | G-lib-a | fixed (#115) |
| OA-2 | Low | `factor/library/oap.py::CH_ASSET_TURNOVER` | 인용 논문 ATO(순영업자산)와 다름 | 정의 맞춤 또는 독스트링 정정 | G-lib-a | fixed (#115) |
| OA-3 | Low | `factor/library/oap.py::INV_GROWTH` | 인용 논문 식과 다를 가능성 (SignalDoc 대조 필요) | 원문 대조 후 정정 | G-lib-a | fixed (#115) |
| OA-5 | Low | `factor/library/oap.py::CH_NNCOA` | 자산·부채 범위 불일치로 보임 (원 코드 미확인) | 원 코드 대조 후 정정 | G-lib-a | no-longer-applies — 코드가 OAP SignalDoc `ChNNCOA` 정의와 일치 (#115 에서 대조) |
| QL-3 | Low | `factor/library/quality.py` (모듈 독스트링) | "36개" 라 적지만 35개 등록 | 수 정정 | G-lib-a | fixed (#115) |
| QL-5 | Low | `factor/library/quality.py::ROE_TTM`·`ROA_TTM`·`ASSET_TURNOVER_TTM` | 4분기 합을 분기 2점 평균으로 나눈다 | 연간 평균 분모 | G-lib-a | fixed (#115) |
| QL-6 | Low | `factor/library/quality.py::ROIC` | NOPAT 을 `ebit - taxexp` 로 근사 | 실효세율 기반 또는 문서화 | G-lib-a | fixed (#115) |
| QL-7 | Low | `factor/library/quality.py::GP_A`·`EARNINGS_VOL` | 단일 분기 플로우의 계절성, `EARNINGS_VOL` TTM 판 없음 | TTM 판 추가 (기존 팩터 유지) | G-lib-a | fixed (#115) |
| GR-1 | Medium | `factor/library/growth.py::GROWTH_FACTORS["DIVYIELD"]` | `DIVYIELD_GROWTH_*` 가 매번 `GridError` — 계산된 적 없음 | 등록 제외 또는 분기 기반 재정의, 스펙 표 정정 | G-lib-b → G-lib-a | fixed (#107, #115) |
| AC-1 | Medium | `factor/library/acceleration.py::MA_ACCEL_FACTORS[(3, 3, 10)]` | `MA63/MA63` 이라 항상 0 | 삭제 또는 스펙 식 재정의 | G-lib-b | fixed (#107) |
| AC-2 | Low | `factor/library/acceleration.py::MA_ACCEL_FACTORS[(10, 1, 5)]` | short > long 이라 부호 의미가 다른 가속 팩터와 엇갈림 | 파라미터 교정 또는 독스트링 | G-lib-b | fixed (#107) |
| AC-3 | Low | `factor/library/acceleration.py::ACCEL_FACTORS["ACCRUAL"]` | 수준(−1)과 가속(+1) 방향 근거 미기재 | 근거 기록 | G-lib-b | fixed (#107) |
| PR-2 | Low | `factor/library/price.py::RSI` | 하락 없는 창이 100 이 아닌 NaN | `avg_loss == 0` 이면 100 | G-lib-b | fixed (#107) |
| PR-3 · EN-11(Sortino) · RISK-10 | Low | `factor/library/price.py::DownsideStd` · `factor/backtest/engine.py::BacktestResult.stats` · `analysis/risk.py::RiskAnalyzer.calculate_sortino_ratio` | Sortino 하방편차가 음수 수익만의 표본표준편차 (비정석) | 정석 반편차로 통일, 05 스펙 명시 | G-lib-b + G-engine + G-shared | fixed (#107, #113, #114; 스펙 #110·#115) |
| PR-5 | Low | `factor/library/price.py::Beta` | 공분산·분산 표본 불일치, `KeyError`, meta 계약 위반 | 공통 표본, `MissingDataError` | G-lib-b | fixed (#107) |
| PR-6 | Low | `factor/library/price.py` (모듈 독스트링) | "27개" 라 적지만 24개 등록 | 수 정정 | G-lib-b | fixed (#107) |
| PR-7 | Low | `factor/library/price.py::SHARPE_MOM_FACTORS`·`SORTINO_MOM_FACTORS` | 같은 rolling 식을 두 번 평가 | 공통 부분식 공유 | G-lib-b | fixed (#107) |
| PR-8 | Low | `factor/library/price.py::CLOSE_UNADJ` | "필터용" 이라면서 정식 팩터로 등록 — IC 스캔에 들어감 | 카탈로그 제외 | G-lib-b | fixed (#107) |
| GR-3 | Low | `factor/library/growth.py::_GROWTH_BASES` | 한글 라벨 6개 끝 공백 | 공백 제거 | G-lib-b | fixed (#107) |
| FP-1 | Low | `factor/library/flow_proxy.py::INSIDER_NET_BUY` | 거래 없는 분기가 결측이라 4분기 TTM 이 거의 NaN | 거래 없음 = 0 (스토어 부분합 문제는 별도 행) | G-lib-b | fixed (#107) |
| FP-2 | Low | `factor/library/flow_proxy.py::INSIDER_NET_BUY`·`INST_HOLD_CHG` | 스펙 §4.5 와 정의가 다르다 (창·기관 신호) | 스펙 또는 코드 정합 | G-lib-b → G-lib-a | fixed (#107, #115) |
| FP-3 | Low | `factor/library/flow_proxy.py` (모듈 독스트링) | 카테고리 분리 주장을 코드가 구현하지 않음 | 독스트링 정정 | G-lib-b | fixed (#107) |
| QO-1 | Low | `factor/library/_quarterly_ops.py::QuarterlyRolling` | `window < 4` 면 평가 시점 ValueError | 생성 시 검사 | G-lib-b | fixed (#107) |
| QO-2 | Low | `factor/library/_quarterly_ops.py::QuarterlyRolling` | `how: str` 오타가 평가 시점에만 드러남 | `Literal` 타입 | G-lib-b | fixed (#107) |
| QO-3 | Low | `factor/library/_quarterly_ops.py::avg_balance`·`QuarterlyRolling` | 행 기반 분기 연산 — 좁은 티커 컨텍스트에서 기간 어긋남 | 분기말 연속성 가드 | G-lib-b | fixed (#107) |
| A 1-12 · TB-1 | Medium | `taa/backtest.py::_ma_overlay_from_base` | 현금 전환·복귀 비용 면제, base 회전비용도 사라짐 | 전환 = 전량 회전 비용 차감 (TAA 수치 변경) | G-taa | fixed (#109) |
| IO-1 · TD-1 | Medium | `taa/data.py::load_prices` | 303MB 벌크를 `csv.DictReader` 로 행 단위 스캔 | `read_csv` 청크 + `round_trip` | G-taa | fixed (#109) |
| EVA-1 | Medium | `taa/evaluate.py::summarize` | Sharpe·DSR 이 rf 미차감 — A 1-1 의 TAA 호출부 | 규약 결정 후 차감, 결과표 명시 | G-taa | fixed (#109) |
| TB-2 | Medium | `taa/backtest.py::_run_backtest_core` | 비보유 티커 결측월이 결정월 최대 5개를 조용히 지운다 | 필요 티커만 검사 + 경고 | G-taa | fixed (#109) |
| TB-3 | Medium | `taa/backtest.py::_build_tranche_sleeves` · `docs/taa/01-results.md` §3 | 슬리브 체결 시점이 같아 timing luck 분산 안 됨, 문서와 다름 | 문서 정정 (또는 구현) | G-taa | fixed (#109) |
| TB-4 | Low | `taa/backtest.py::_ma_overlay_from_base` | 벤치마크 결측 하루가 약 200일 현금을 만든다 | NaN 판정 규칙 정정 | G-taa | fixed (#109) |
| TB-5 | Low | `taa/backtest.py::_run_backtest_core` | 회전을 직전 목표 대비로 — 드리프트 비용 0 | 드리프트 후 비중 대비 | G-taa | fixed (#109) |
| TB-6 | Low | `taa/backtest.py::_ma_overlay_from_base` | 오버레이 현금 달이 `defensive_ratio` 에 없다 | 반영 | G-taa | fixed (#109) |
| TB-7 | Low | `taa/backtest.py::run_with_tranches` | 슬리브 교집합 행 수 무로그 | 로그 | G-taa | fixed (#109) |
| TB-8 | Low | `taa/backtest.py::_run_backtest_core` | 평가 가능 월이 하나면 빈 결과를 예외 없이 반환 | 예외 | G-taa | fixed (#109) |
| TB-9 | Low | `taa/backtest.py::run_backtest` | `cost_bps` 편도인데 설계 문서는 왕복 | 규약 하나로 | G-taa | fixed (#109) |
| TB-10 | Low | `taa/backtest.py::run_with_tranches` | 슬리브 산술평균의 의미, `defensive_ratio` 구간 | 독스트링 명시 | G-taa | fixed (#109) |
| TD-2 | Low | `taa/data.py::load_prices` | 빈 `closeadj` 무계수, 티커별 행 수 미보고 | 계수·보고 | G-taa | fixed (#109) |
| TD-3 | Low | `taa/data.py::load_prices` | (ticker, date) 중복이 일반 `ValueError` | 중복 정책 + 위치 메시지 | G-taa | fixed (#109) |
| TD-4 | Low | `taa/data.py::load_prices` | 0·음수·inf 가격 미검증 | 값 검증 | G-taa | fixed (#109) |
| TD-5 | Low | `taa/data.py::load_prices` | BOM CSV 에서 `KeyError: 'ticker'` | `utf-8-sig` | G-taa | fixed (#109) |
| EVA-2 | Low | `taa/evaluate.py::evaluate_all` | `defensive` 열만 다른 구간에서 잰다 | 공통 구간으로 | G-taa | fixed (#109) |
| EVA-3 | Low | `taa/evaluate.py::verdict` | NaN 지표가 관문을 통과 | NaN 이면 기각 사유 | G-taa | fixed (#109) |
| EVA-4 | Low | `taa/evaluate.py::common_window` | 줄인 행 수 무로그, 중간 구멍 미구분 | 구성별 로그 | G-taa | fixed (#109) |
| EVA-5 | Low | `taa/evaluate.py::summarize` | 독스트링 수치가 `01-results.md` 와 다름 | 정정 | G-taa | fixed (#109) |
| EVA-6 | Low | `taa/evaluate.py::verdict` | 사유 문구에 "60/40" 하드코딩 | `baseline_name` 사용 | G-taa | fixed (#109) |
| EVA-8 | Low | `taa/evaluate.py::ADOPTION` | "불변" 상수가 가변 dict, PBO 문턱 대비 미문서 | `MappingProxyType`, 문서 대비 | G-taa | fixed (#109) |
| TR-1 | Low | `taa/registry.py::N_TRIALS` | 패시브 기준선 2개가 DSR 시도 수에 포함 (미기록) | `01-results.md` 에 기록 또는 제외 | G-taa | fixed (#109) |
| TR-2 | Low | `taa/registry.py::_baa` | EEM·EFA·AGG 대체 근거 미기록 | 근거 기록 | G-taa | fixed (#109) |
| TR-3 | Low | `taa/registry.py::MA_OVERLAY` | 오버레이·트랜치가 이름 집합 디스패치 (복제 결함의 구조 원인) | 스펙 필드로 | G-taa | fixed (#109) |
| TS-1 | Low | `taa/signals.py::to_monthly` | `.last()` 가 월말 결측을 묵은 가격으로 메운다 (§1) | 월 마지막 거래일 행 직접 선택 | G-taa | fixed (#109) |
| TS-3 | Low | `taa/signals.py::momentum_13612w` | Keller /4 정규화 생략이 미기재 | 독스트링 명시 | G-taa | fixed (#109) |
| TS-4 | Low | `taa/signals.py::sma_ratio` | 현재 월 포함 여부가 흐림 | 독스트링 명시 | G-taa | fixed (#109) |
| TST-1 | Low | `taa/strategy.py::select_weights` | SMA13 NaN 미필터 — 선택되거나 조용히 현금 | NaN 제외 | G-taa | fixed (#109) |
| TST-2 | Low | `taa/strategy.py::select_weights` | `picks` 가 비면 ZeroDivisionError, 정적 비중 합 미검증 | 검증 | G-taa | fixed (#109) |
| TST-3 | Low | `taa/strategy.py::StrategySpec` | `selection` 오타가 조용히 SMA13 | `__post_init__` 검증 | G-taa | fixed (#109) |
| TST-4 | Low | `taa/strategy.py::StrategySpec` | frozen 인데 `static_weights` dict → hash TypeError | `MappingProxyType` 또는 튜플 | G-taa | fixed (#109) |
| TST-5 | Low | `taa/strategy.py::is_defensive` | 카나리아 NaN 을 공격으로 읽는다 | NaN 이면 방어 또는 예외 | G-taa | fixed (#109) |
| A 3-8 · MET-1 | Low | `analysis/metrics.py` (import) · `run.py` | 절대 경로 import 와 `src.` 경로가 섞여 `config` 이중 로드 | 상대 import, `run.py` 는 패키지 import | G-shared + G-legacy | fixed (#114, #117) |
| MET-2 · RISK-3 | Low | `analysis/metrics.py::calculate_sharpe_ratio` · `analysis/risk.py::RiskAnalyzer.calculate_sharpe_ratio` | 기본 주기가 12 와 252 로 반대, 독스트링은 √252 | 기본값 제거, 호출부 명시 (레거시 호출부는 G-legacy) | G-shared → G-legacy | fixed (#114, #117) |
| MET-3 | Low | `analysis/metrics.py::calculate_sharpe_ratio` | 정의 불가를 0.0 으로 보고 | NaN | G-shared | fixed (#114) |
| MET-4 | Low | `analysis/metrics.py::calculate_cagr` | 잘못된 입력 0.0, 음수 최종값 TypeError | 예외·NaN | G-shared | fixed (#114) |
| MET-6 | Low | `analysis/metrics.py` · `docs/factor-system/05-math-spec.md` | "중앙화" 목적 미달, 스펙의 시스템 간 비교 가능 주장이 TAA 에 불성립 | 독스트링·스펙 정정 | G-shared + G-research | fixed (#114, #110) |
| EN-11(MDD) · WF-11 · RP-14 · MET-5 | Low | `factor/backtest/engine.py::BacktestResult.stats` · `factor/optimize/walkforward.py::annualized_calmar` · `factor/report.py::_drawdown_svg` · `analysis/metrics.py::calculate_max_drawdown` | MDD 기준점이 원금 1.0 이 아닌 `1+r₀` (TAA 와 다름), 부호 반대, 음수 자산 복소수 | 원금 시점 규약 통일 (Calmar 목적값이라 선택이 바뀔 수 있음) | G-engine + G-optimize + G-cli + G-shared | fixed (#113, #116, #118, #114) |
| RISK-1 | Low | `analysis/risk.py::RiskAnalyzer.calculate_sortino_ratio` | 주기 252 고정 (월별에 부풀림) | 주기 인자 | G-shared | fixed (#114) |
| RISK-2 | Low | `analysis/risk.py::RiskAnalyzer.calculate_calmar_ratio` | 산술평균×252 / MDD — 다른 모듈의 CAGR/MDD 와 다른 정의 | CAGR 기반 | G-shared | fixed (#114) |
| RISK-4 | Low | `analysis/risk.py::RiskAnalyzer.calculate_var` | `abs(quantile)` 이 이익 분위를 손실로 보고, 미지 `method` 조용히 parametric | `max(−q, 0)`, method 검증 (고정 테스트 갱신) | G-shared | fixed (#114) |
| RISK-5 | Low | `analysis/risk.py::RiskAnalyzer.calculate_cvar` | `method` 미전달, VaR 부호 문제 상속 | 전달 | G-shared | fixed (#114) |
| RISK-6 | Low | `analysis/risk.py::RiskAnalyzer.calculate_beta` | 계산 불가를 1.0 으로 보고, 줄어든 행 무로그 | NaN + 로그 | G-shared | fixed (#114) |
| RISK-7 | Low | `analysis/risk.py::RiskAnalyzer.calculate_returns` | 기본 `pct_change()`(pad) | `fill_method` 명시 | G-shared | fixed (#114) |
| RISK-8 | Low | `analysis/risk.py::RiskAnalyzer.calculate_all_metrics` | 전 지표 252 고정, IR 분자·분모 표본 다름 (미참조) | 주기 인자, 공통 표본 (삭제는 하지 않음) | G-shared | fixed (#114) |
| RISK-9 | Low | `analysis/risk.py::RiskAnalyzer.calculate_max_drawdown` | ndarray 입력 위치가 Timestamp 주석과 다름, 빈 입력 ValueError | 타입·빈 입력 처리 | G-shared | fixed (#114) |
| B-10 · 3-C(루트) · RISK-12 | Medium | `__init__.py` | 패키지 루트가 레거시 VAA·yfinance·pyplot 을 즉시 import | PEP 562 지연 import (공개 API 유지) | G-legacy | fixed (#117) |
| A 1-15 | Medium | `analysis/backtest.py::BacktestEngine` (월 루프) | 건너뛴 달 때문에 수익률 날짜 라벨이 밀린다, CAGR 이 요청 years 기준 | `dates_recorded.append` 를 `continue` 뒤로, 실제 구간 CAGR | G-legacy | fixed (#117) |
| A 1-16 | Medium | `core/cache.py::DataCache.save_data`·`get_missing_date_ranges` | `auto_adjust` 가격이 수집 시점별 기준으로 이어 붙는다 | 티커 단위 통째 교체 | G-legacy | fixed (#117) |
| A 1-17 | Medium | `core/cache.py::DataCache.save_data`·`get_incremental_data` · `analysis/data_fetcher.py::DataFetcher.fetch_all_asset_data` | 저장·다운로드 실패를 삼키고 일부 티커가 빠진 패널 반환 | 빠진 티커 예외 | G-legacy | fixed (#117) |
| A 3-4 | Low | `core/portfolio.py` (yfinance 호출) · `core/cache.py` (`yf.download`) | 타임아웃 없음, 빠진 티커는 경고만 → 포트폴리오 가치 과소 | `timeout` 명시 + 빠진 티커 예외 | G-legacy | fixed (#117) |
| A 3-5 | Medium | `.github/workflows/*.yml` | 최상위 `permissions` 없음, 액션 태그 미고정, auto-merge 가 `github.actor` 조건 | `contents: read`, SHA 고정, `pull_request.user.login` | G-repo | fixed (#90, #103; 재발 방지 테스트 #127) |
| A 3-6 | Low | `.gitignore` | `*.wal`·`*.parquet`·`*.sqlite`·`*.pem`·`credentials*.json` 없음 | 패턴 추가 | G-repo | fixed (#103; 재발 방지 테스트 #127) |
| 3-C(00-overview) | Low | `docs/factor-system/00-overview.md` §9 | 없는 파일을 적고 `pipeline.py`·`cli.py`·`optimize/`·`holdings.py` 누락 | 파일 목록 갱신 | G-repo | fixed (#103; 재발 방지 테스트 #127) |
| 3-C(guide) | Low | `docs/guide.md` | `make typecheck` 범위를 `mypy src/` 로 적는다 | Makefile 에 맞춤 | G-repo | fixed (#103; 재발 방지 테스트 #127) |
| VP-5 · SC-1 · quality#9 · value_ev#5 · experimental#9 · oap#7 | Medium | `factor/data/schema.py::_INCOME`·`_BALANCE`·`_CASHFLOW` · 가치·퀄리티 배수 전반 | `mcap`·`debt`·`cashneq` 만 USD, 손익·자본은 원시 — 비 USD 보고 종목 배수가 환율만큼 틀릴 수 있다 | 벤더 실측 후 매핑 통일 또는 비 USD 제외 | — | blocked — 벤더 통화 실측 필요(§4), Sharadar 구독 해지로 확인 불가 |
| EX-1 · CM-2 · flow_proxy#8 | Medium | `factor/library/experimental.py::NET_ISSUANCE` · `factor/library/_composites.py::piotroski_f_expr` · `factor/library/flow_proxy.py::INST_HOLD_CHG`·`INSIDER_NET_BUY` | `sharesbas` 를 분할 조정 없이 차분 — 분할이 발행으로 읽힐 수 있다 | 벤더 정의(`sharefactor`) 실측 후 조정 경로 | — | blocked — 주식수 분할 기준 벤더 실측 필요(§4), 구독 해지 |
| FMP-4 | Medium | `factor/data/fmp.py::FMPProvider.short_interest` | `date` 를 공표일로 가정 — 결제일이면 약 8 거래일 look-ahead (고아 모듈이라 잠복) | FMP 실계정으로 날짜 의미 확인 | — | fixed (#151) — FMP 어댑터 삭제로 해소(2026-12-20 사용자 결정: 무료 SEC 제공자가 목적을 대신한다) |
| SC-8 · ST-18(문서) | Low | `factor/data/schema.py::_PRICE`(open·high·low·volume) · `factor/data/store.py::PITStore.rescale_prices` | 분할 조정 여부가 정의·데이터 계약에 없고 독스트링은 원시값이라 단정 | 실측 후 `04-data-contract.md` 기록 | — | blocked — 가격·거래량 조정 기준 벤더 실측 필요(§4), 구독 해지 |
| PR-1 · UF-3 | Medium | `factor/library/price.py::TURNOVER` · `factor/universe/filters.py::build_universe` (ADV) | 거래대금을 `volume × closeadj` 로 계산 — 배당 조정계수가 과거 거래대금을 줄이고 미래 정보가 섞인다 (E안 ADV 필터) | SC-8 실측 뒤 미수정 종가 × 확인된 거래량 | — | blocked — SC-8(거래량 조정 기준) 실측 선행 |
| SH-10 | Low | `factor/data/sharadar.py::institutions`·`insiders` | 직판에서 `calendardate.gte`·`filingdate.gte` 필터 동작 실측 기록 없음 | 실계정 확인 후 기록 | — | blocked — 벤더 실측 필요(§4), 구독 해지 |
| A 1-4(스토어 잔여) | Medium | 로컬 스토어 복사본 (`insiders` 테이블) | 이미 적재된 SF2 부분합은 최초 공시 우선이라 재적재로도 안 덮인다 | `insiders` 비우고 재적재 | — | blocked — SF2 재적재 필요, 구독 해지·로컬 벌크에 SF2 없음 |
| D-1 · FMP-3 · ST-8 · value_price#6 · flow_proxy#5 | Medium | `factor/data/fmp.py` 전체 · `factor/data/store.py::PITStore.upsert_estimates`·`build_context` | 고아 모듈 — 업서트·`estimates` 쿼리·FMP 팩터 3개가 연쇄로 도달 불가 | 삭제 또는 `ingest --provider fmp` 연결 | — | fixed (#151) — FMP 어댑터 삭제로 해소(2026-12-20 사용자 결정: 무료 SEC 제공자가 목적을 대신한다) |
| FMP-5 | Low | `factor/data/fmp.py::FMPProvider.analyst_estimates` | 독스트링과 다른 비율, EPS 0 → inf, 음수 분모 부호 반전 | D-1 결정에 따름 | — | fixed (#151) — FMP 어댑터 삭제로 해소(2026-12-20 사용자 결정: 무료 SEC 제공자가 목적을 대신한다) |
| FMP-6 | Low | `factor/data/fmp.py::FMPProvider.analyst_estimates`·`short_interest` | `validate_pit_frame` 미호출 | D-1 결정에 따름 | — | fixed (#151) — FMP 어댑터 삭제로 해소(2026-12-20 사용자 결정: 무료 SEC 제공자가 목적을 대신한다) |
| FMP-7 | Low | `factor/data/fmp.py::FMPProvider.short_interest`·`analyst_estimates` | 빈 응답 티커 무로그 건너뜀, 벤더 오류 dict 가 내용 없는 ValueError | D-1 결정에 따름 | — | fixed (#151) — FMP 어댑터 삭제로 해소(2026-12-20 사용자 결정: 무료 SEC 제공자가 목적을 대신한다) |
| FMP-8 | Low | `factor/data/fmp.py` | 엔드포인트·스키마 실측 기록 없음, 속도 제한·세션 없음 | D-1 결정에 따름 | — | fixed (#151) — FMP 어댑터 삭제로 해소(2026-12-20 사용자 결정: 무료 SEC 제공자가 목적을 대신한다) |
| PV-5 · SC-2 | Low | `factor/data/schema.py::_INCOME`(opinc, ebit) · `factor/data/provider.py::normalize_columns` | FMP `operatingIncome` 이 두 필드에 매핑돼 `ebit` 만 남는다 | D-1 결정에 따름 | — | fixed (#151) — FMP 어댑터 삭제로 해소(2026-12-20 사용자 결정: 무료 SEC 제공자가 목적을 대신한다) |
| SC-3 | Low | `factor/data/schema.py::_FLOW_PROXY`(short_interest) | FMP 필드가 `prices` 에 영구 NULL 컬럼을 만든다 | D-1 결정에 따름 | — | fixed (#151) — FMP 어댑터 삭제로 해소(2026-12-20 사용자 결정: 무료 SEC 제공자가 목적을 대신한다) |
| EXP-2 · B-2(잔여) | Medium | `factor/dsl/expr.py::_residualize` | 섹터 단독 중립화의 날짜 루프 OLS — 그룹 평균 제거로 대체 가능 | 그룹 평균 제거 | — | blocked — 사용자 결정(결과가 ulp 단위로 바뀜) |
| EN-3 | Low | `factor/backtest/engine.py::run_backtest` | A 1-3 잔여: 폴드마다 빈 보유에서 출발, 편도 매수 비용·밴드 초기화 (비관 쪽 약 3%) | 폴드 간 보유 상태 인계 | — | wontfix (#100) — 실측: 인계하면 CAGR +0.45%p/년(15·50bps 모두, Sharpe +0.02). 비관 쪽 편향이라 공식 수치를 보수적으로 두고, 폴드를 이전 폴드의 파라미터 선택에서 독립으로 둔다 |
| CM-4 | Low | `factor/library/_composites.py::altman_z_expr` | 제조업 원식을 비제조업에도 쓴다 (스펙 각주는 Z'') | Z'' 분기 도입 | — | wontfix (#100) — 실측: 비제조업(SIC 2000~3999 밖, 659/1,133종목)에 Z''(컷 1.1)를 쓰면 제외 셀 71.5만 → 84.9만, Sharpe 0.881 → 0.869 · DSR 0.968 → 0.963 (50bps 0.744 → 0.733 · 0.883 → 0.872). 관문 판정 불변. 결과를 본 뒤 유니버스를 바꾸면 미정산 시도가 하나 더 늘어나므로 사전 정의를 유지하고 민감도로 기록 |
| 3-K(OU 지평) | Medium | `strategies/ou_process.py` (`range(1, forecast_days)`) | 21일 지평을 20걸음만 걷고 첫 미래일 라벨이 어긋난다 (감사 미등급) | 걸음 수·라벨 교정 | — | fixed (#OUPR) — 2026-12-20 사용자 결정, 고정 테스트는 고친 기대값으로 |
| 3-K(μ 클립) | Medium | `strategies/ou_process.py::OUForecaster.calibrate` | 0.999 로 클립한 slope 로 μ 계산 — 추세 시계열에서 목표 과대 (감사 미등급) | 클립 전 값으로 μ | — | fixed (#OUPR) — 2026-12-20 사용자 결정, 고정 테스트는 고친 기대값으로 |
| D-4 · RISK-11 | Low | `utils/visualization.py::create_*` 4개 · `analysis/risk.py::calculate_all_metrics`·`get_risk_report` · `config.py::get_all_tickers` | 미참조 심볼 7개 | 삭제 | — | blocked — 보존 대상 삭제는 사용자 확인 필요 |
| D-5 | Low | `core/`·`analysis/`·`strategies/`·`utils/helpers.py` (23개) | 레거시 VAA 미참조·테스트 전용 심볼 | 삭제 | — | blocked — 보존 대상 삭제는 사용자 확인 필요 |
| 의존성(vaa extra) | Low | `pyproject.toml` | 레거시 전용 `yfinance`·`matplotlib`·`python-dateutil` 을 선택 의존성으로 | `[project.optional-dependencies] vaa` | — | fixed (#150) — 2026-12-20 사용자 결정 |
| CTX-6 · EXP-3 · B-12(expr·context) | Low | `factor/dsl/context.py::PanelContext.groups` · `factor/dsl/expr.py::_apply_cross_section`·`_group_masks` | 그룹 라벨을 행×N object 로 타일링 | — | — | wontfix — 라이브러리 사용처 없음, 쓰게 될 때 groupby 로 (감사 판단) |
| B-12(quantiles) | Low | `factor/research/quantiles.py` (`iterrows`) | 신호일 약 357행 `iterrows` | — | — | wontfix — 감사가 영향 미미로 판정 |
| CTX-8 | Low | `factor/dsl/context.py::PanelContext.eval_daily` | `expr: object` + `type: ignore` | — | — | wontfix — 순수 타입 위생, 동작 무관 |
| IO-2 · SH-18 | Low | `factor/data/sharadar.py::_default_get_json` | 세션 미사용, 티커 청크 순차 | — | — | wontfix — 구독 해지로 경로 휴면, 이득 측정 불가 |
| IO-4 | Low | `core/cache.py` (메타 갱신·누락 범위 쿼리) | 티커별 N+1 쿼리 | — | — | wontfix — 티커 10여 개라 비용 작음 (예외 삼킴은 A 1-17 행) |
| A 3-9 | Low | `core/cache.py::DataCache._lock` | 만들고 쓰지 않는 락 | — | — | wontfix — 스레드 사용 없음, 레거시는 삭제 금지 |
| D-3(is_significant) · IC-4 | Low | `factor/research/ic.py::ICSummary.is_significant` | 테스트에서만 쓰는 속성 | — | — | wontfix — 운용 경로 중복이 아닌 편의 속성 |
| D-3(zero) · CO-6 | Low | `factor/backtest/costs.py::CostModel.zero` | 테스트 픽스처 전용 | — | — | wontfix — 감사·리뷰가 유지 권장 |
| EVA-7 | Low | `taa/evaluate.py::evaluate_all` | PBO 를 패시브 기준선에도 적용 | — | — | wontfix — `01-results.md` §4-4 에 이미 기록 |
| TS-2 | Low | `taa/signals.py::to_monthly` | 마지막 관측이 월말이 아니면 반달치를 한 달로 라벨 | — | — | wontfix — `01-results.md` §5·`run_taa.py` 경고로 문서화 |
| 3-C(commission) | Low | `configs/strategy.json` | `commission_bps: 50` 이 코드 기본 5 와 다르다 | — | — | wontfix — 정가보다 보수적인 템플릿 값, 감사도 규칙 위반 아님 |

## 2. 그룹

그룹마다 추적 이슈가 있다(아래 각 절의 '이슈' 줄). 그룹 밖 이슈는 둘이다 —
재측정 [#100](https://github.com/younghwan91/portfolio-research/issues/100),
키 없는 데모·무료 데이터 경로 [#98](https://github.com/younghwan91/portfolio-research/issues/98).
우선순위와 순서는 레포 루트의 [`ROADMAP.md`](../../../ROADMAP.md) 에 있다.

### 공통 규칙

- 한 소스 파일은 한 그룹에만 속한다. 그 모듈의 테스트 파일(`tests/`, `tests/factor/`)도
  같은 그룹이 고친다.
- `CHANGELOG.md`, `README.md`, `README.ko.md` 는 진행 중 PIT PR 이 고치므로 `G-after-PIT`
  가 소유한다. 다른 그룹은 PIT PR 병합 뒤 자기 항목을 덧붙이기만 한다(추가 전용).
- 수치가 바뀌는 수정(A 1-13, EXP-7, A 1-12, EVA-1, IC-2, OF-2, MDD 행 등)은 README 의
  재측정 대기 주석과 CHANGELOG 에 적는다. 재측정은 순차 walk-forward 로 따로 한다.
- 두 그룹에 걸친 행은 각 그룹이 자기 파일 쪽만 고친다. 화살표가 있으면 앞 그룹이 먼저다.

### G-after-PIT (PIT PR #89 병합 뒤)

이슈: [#93](https://github.com/younghwan91/portfolio-research/issues/93) · PR: a #108, b #119, c #104

PR 하나로는 크므로 파일이 겹치지 않는 하위 PR 셋으로 나눈다. 원장 표의
`G-after-PIT·a`, `·b`, `·c` 가 아래 a, b, c 다.

- **a. DSL**: `factor/dsl/registry.py`, `factor/dsl/expr.py`, `factor/dsl/context.py`
  - B-7, CTX-4, CTX-5, CTX-7, EXP-4, EXP-5, EXP-6, EXP-7, EXP-8, EXP-9, VP-4, REG-2,
    REG-3, REG-5
- **b. 파이프라인**: `factor/pipeline.py`, `factor/portfolio/score.py`
  - A 1-9, PL-8, B-8, PL-9, PL-12, PL-14, PL-15, PL-17, PL-18, PL-19, SCO-5
  - 다른 그룹과 나눠 고치는 행: A 1-13(pipeline 쪽), D-3 타이밍(PL-13),
    D-3 레짐(PL-13), PL-10, SEL-3(로드 시 호출), PL-11(evaluator 경고)
- **c. 유니버스**: `factor/universe/filters.py`, `factor/universe/sectors.py`,
  `factor/library/_composites.py`, `docs/factor-system/02-universe-spec.md`
  - A 1-21, UF-1, UF-2, UF-5, UF-6, UF-7, UF-8, UF-9, CM-3, SEC-1, SEC-2
- 공용 기록 파일: `CHANGELOG.md`, `README.md`, `README.ko.md`
- 선행: PIT PR(`fix/pit-tail-altman-ttm`). b 는 G-engine(A 1-13, D-3 타이밍)과
  G-research(D-3 레짐, PL-10, SEL-3) 뒤에 둔다.

### G-ingest

- 이슈: [#94](https://github.com/younghwan91/portfolio-research/issues/94) (G-store 와 함께)
- PR: #106
- 파일: `factor/data/sharadar.py`, `factor/data/fmp.py`, `factor/data/provider.py`,
  `factor/data/schema.py`, `docs/factor-system/04-data-contract.md`
- ID: SH-4, SH-5, PV-1, A 1-18, A 3-3, SH-19, SH-6, SH-7(적재 쪽), SH-8, SH-9, PV-3,
  PV-2, SH-12, SH-14, SH-15, SH-20, PV-4, SC-4, SC-5, SC-6, SC-7
- 선행 없음. API 경로는 휴면이라 녹화 픽스처로만 검증한다.
  `fmp.py` 의 개별 결함은 D-1 결정 뒤에 다룬다.

### G-store

- 이슈: [#94](https://github.com/younghwan91/portfolio-research/issues/94) (G-ingest 와 함께)
- PR: #111
- 파일: `factor/data/store.py`
- ID: ST-1, ST-2, ST-3, ST-4(스토어 쪽), B-5, B-9, A 1-19, ST-10, ST-11, ST-12, ST-13,
  ST-14, ST-15, ST-16, ST-17, ST-18(검증), IO-3
- 선행 없음. B-5 는 스토어 복사본에서 기존 경로와 프레임 동일성 대조가 필요하다
  (로컬 실행이 허락된 뒤).
- **스토어 복사본 대조 (2026-12-20, #94).** `~/data/us_micro.local.duckdb` 의 새 복사본을
  `read_only=True` 로 열었다. 옛 경로는 `tests/factor/test_store.py::_old_load_prices`(B-5 전
  코드 그대로)다. 프로세스 하나에 한 경로만 돌리고, 피크는 `/usr/bin/time -v` 최대 RSS 로 쟀다.
  `systemd-run --scope -p MemoryMax=24G` 아래에서 돌렸다.

  | 대조 | 결과 |
  |---|---|
  | B-5, 역대 S&P500 1,191종목 × `optimize` 4필드 | 4필드 `check_exact` 동일 (close 7,217 × 1,173, 셀 5,509,090) |
  | B-5, 역대 S&P500 × 8필드 전부 | 8필드 동일 |
  | B-5, 전 종목 20,967 × 4필드 | 4필드 동일 (close 셀 45,330,325) |
  | B-9, 같은 S&P500 컨텍스트 — E안 필드 9개 대 44개 전부 | 고른 9필드·`availability`·소스별 공시일 동일. 고른 쪽은 SF1 만 읽는다(전부는 SF1·SF2·SF3) |

  | 피크 RSS (옛 → 새) | 옛 경로 | 새 경로 |
  |---|---|---|
  | B-5, S&P500 × 4필드 | 3.14 GB · 7.8 s | **1.87 GB** · 13.2 s |
  | B-5, 전 종목 × 4필드 | 18.95 GB · 139 s | **10.67 GB** · 34 s |
  | B-5, 전 종목 × 8필드 | 24 GB 상한에서 OOM 종료 | **18.44 GB** · 81 s |
  | B-9, S&P500 `build_context` (44 → 9필드) | 2.07 GB | **1.91 GB** |
  | `optimize` E안 전체 (walk-forward 24폴드, #100) | 기록 없음(옛 로그는 폴드 시점 RSS 1.1 GB 뿐) | 1.92 GB · 약 70 s |

  B-9 의 절감은 S&P500 폭에서 작다(분기 패널이 일별보다 작다). 작은 폭에서는 새 B-5 경로가
  옛 경로보다 느리다(13.2 대 7.8 s). 메모리는 줄었다.

### G-cli

- 이슈: [#95](https://github.com/younghwan91/portfolio-research/issues/95)
- PR: #118
- 파일: `factor/cli.py`, `factor/holdings.py`, `factor/tui.py`, `factor/report.py`
- ID: A 1-7, A 1-8, PL-11(CLI 쪽), RP-1, RP-2, CLI-7, CLI-8, CLI-9, CLI-10,
  CLI-11(티커 파일 쪽), CLI-12, TUI-2(ST-4 호출부), CLI-13, CLI-14, A 3-7, CLI-15,
  CLI-16, CLI-17, D-3 PBO, ST-19, HD-3~HD-7, RP-5~RP-13, RP-14(MDD 행), TUI-3~TUI-8
- 선행: G-store(ST-4 읽기 전용 모드, ST-1, ST-2), G-research(PBO 문턱 상수).

### G-engine

- 이슈: [#91](https://github.com/younghwan91/portfolio-research/issues/91) (G-portfolio → G-engine → G-optimize 를 한 이슈로)
- PR: #113
- 파일: `factor/backtest/engine.py`, `factor/backtest/costs.py`,
  `factor/backtest/timing.py`, `config.py`
- ID: A 1-13(엔진 쪽), A 1-14, B-6, 3-C 격리(상수 이동, 재수출), CO-1, CO-2, CO-3,
  EN-9, EN-10, EN-11(Sortino, MDD 행의 엔진 쪽), EN-12, EN-13, EN-14, TM-2, TM-3,
  TM-4, D-3 타이밍(의미 확정), TM-7, A 1-10 의 equal 폴백, WT-11 의 IR 상수 참조
- 선행: G-portfolio(A 1-10 예외 타입, IR 상수). 후행: G-optimize, G-after-PIT b.
- `config.py` 는 레거시 설정 모듈이지만 재수출 한 줄만 바꾼다(값 동일, 삭제 없음).

### G-optimize

- 이슈: [#91](https://github.com/younghwan91/portfolio-research/issues/91)
- PR: #116
- 파일: `factor/optimize/search.py`, `factor/optimize/walkforward.py`
- ID: A 1-6 잔여, B-11, A 1-20, WF-5, SR-4, SR-5, SR-6, SR-7, WF-6(import 전환), WF-7,
  WF-8(독스트링 쪽), WF-9, WF-10, WF-11(MDD 행), WF-12
- 선행: G-engine(3-C 상수 위치).

### G-portfolio

- 이슈: [#91](https://github.com/younghwan91/portfolio-research/issues/91)
- PR: #105
- 파일: `factor/portfolio/covariance.py`, `factor/portfolio/weights.py`
- ID: A 1-10, A 1-11, WT-1, WT-2, WT-5, WT-6, WT-7, WT-8, WT-9, WT-10, WT-11, WT-12,
  CV-2, CV-3
- 선행 없음. 후행: G-engine.

### G-research

- 이슈: [#92](https://github.com/younghwan91/portfolio-research/issues/92)
- PR: #110
- 파일: `factor/research/ic.py`, `factor/research/overfitting.py`,
  `factor/research/quantiles.py`, `factor/research/regime.py`,
  `factor/research/selection.py`, `docs/factor-system/05-math-spec.md`,
  `scripts/factor_lab.py`, `scripts/regime_ic.py`
- ID: IC-2, OF-2, SEL-1, D-3 레짐, PL-10(선택기 쪽), SEL-3, IC-5, IC-6, OF-3, OF-4,
  OF-5, OF-6, OF-7(PBO 문턱 상수), QT-2, QT-3, QT-4, RG-4, SEL-4, B-12(selection),
  A 3-10 잔여, WF-8(스펙 쪽), MET-6(스펙 쪽), Sortino·MDD 규약의 스펙 명시
- 선행 없음. 후행: G-cli, G-after-PIT b. Sortino·MDD 규약은 여기서 스펙에 먼저 정한다.

### G-lib-a (가치, 퀄리티, 실험)

- 이슈: [#96](https://github.com/younghwan91/portfolio-research/issues/96) (G-lib-b 와 함께)
- PR: #115
- 파일: `factor/library/quality.py`, `factor/library/value_price.py`,
  `factor/library/value_ev.py`, `factor/library/experimental.py`,
  `factor/library/oap.py`, `docs/factor-library.md`,
  `docs/factor-system/01-factor-spec.md`
- ID: QL-2, VP-1, EV-1, EX-2, VP-2, EV-3, VP-3, EX-4, EX-5, EX-6, OA-1, OA-2, OA-3,
  OA-5, QL-3, QL-5, QL-6, QL-7, 그리고 GR-1, FP-2, CM-3 의 스펙 정정
- 선행: G-lib-b(GR-1, FP-2 의 코드 쪽 결정). E안의 `PFCR` 는 VP-4(G-after-PIT a)만 닿는다.

### G-lib-b (가격, 성장, 가속, 수급)

- 이슈: [#96](https://github.com/younghwan91/portfolio-research/issues/96) (G-lib-a 와 함께)
- PR: #107
- 파일: `factor/library/price.py`, `factor/library/growth.py`,
  `factor/library/acceleration.py`, `factor/library/flow_proxy.py`,
  `factor/library/_quarterly_ops.py`
- ID: GR-1, AC-1, AC-2, AC-3, PR-2, PR-3(Sortino 행의 가격 팩터 쪽), PR-5, PR-6, PR-7,
  PR-8, GR-3, FP-1, FP-2, FP-3, QO-1, QO-2, QO-3
- 선행 없음. 후행: G-lib-a. GR-1, AC-1 은 카탈로그 팩터 수와 DSR 시도 수를 바꾼다.

### G-taa

- 이슈: [#97](https://github.com/younghwan91/portfolio-research/issues/97) (G-shared, G-legacy 와 함께)
- PR: #109
- 파일: `taa/backtest.py`, `taa/data.py`, `taa/evaluate.py`, `taa/registry.py`,
  `taa/signals.py`, `taa/strategy.py`, `docs/taa/01-results.md`
- ID: A 1-12, IO-1, EVA-1, TB-2~TB-10, TD-2~TD-5, EVA-2~EVA-6, EVA-8, TR-1, TR-2, TR-3,
  TS-1, TS-3, TS-4, TST-1~TST-5
- 선행 없음. A 1-12, EVA-1 은 `01-results.md` 수치를 바꾼다(채택 0개 결론은 PBO 로 유지).

### G-shared

- 이슈: [#97](https://github.com/younghwan91/portfolio-research/issues/97)
- PR: #114
- 파일: `analysis/metrics.py`, `analysis/risk.py`, `utils/visualization.py`
- ID: A 3-8(metrics 쪽), MET-2, MET-3, MET-4, MET-5(MDD 행), MET-6(독스트링 쪽), RISK-1,
  RISK-2, RISK-4, RISK-5, RISK-6, RISK-7, RISK-8, RISK-9, RISK-10(Sortino 행)
- 선행: G-research(Sortino·MDD 규약). 후행: G-legacy(MET-2 호출부).
  `visualization.py` 는 D-4 결정 전까지 손대지 않는다.

### G-legacy (구 VAA: 버그 수정만, 삭제 금지)

- 이슈: [#97](https://github.com/younghwan91/portfolio-research/issues/97)
- PR: #117
- 파일: `__init__.py`, `core/cache.py`, `core/portfolio.py`, `analysis/backtest.py`,
  `analysis/data_fetcher.py`, `run.py`
- ID: B-10, A 1-15, A 1-16, A 1-17, A 3-4, A 3-8(`run.py` 쪽), MET-2 의 레거시 호출부
- 선행: G-shared(MET-2). `strategies/ou_process.py` 의 3-K 두 건은 사용자 확인 전까지
  손대지 않는다.

### G-repo

- 이슈: [#99](https://github.com/younghwan91/portfolio-research/issues/99) (PyPI 배포·CI 후속과 함께)
- PR: #103 (A 3-5 의 나머지는 #90), 재발 방지 테스트 #127 (`tests/test_repo_hygiene.py`)
- 파일: `.github/workflows/ci.yml`, `.github/workflows/release.yml`,
  `.github/workflows/dependabot-auto-merge.yml`, `.github/workflows/codeql.yml`,
  `.github/workflows/commit-identity.yml`, `.gitignore`,
  `docs/factor-system/00-overview.md`, `docs/guide.md`
- ID: A 3-5, A 3-6, 3-C(00-overview), 3-C(guide)
- 선행 없음.

### 순서 요약

```text
1차 (서로 독립): G-ingest, G-store, G-portfolio, G-research, G-lib-b, G-taa, G-repo
2차: G-engine (G-portfolio 뒤), G-cli (G-store, G-research 뒤),
     G-lib-a (G-lib-b 뒤), G-shared (G-research 뒤)
3차: G-optimize (G-engine 뒤), G-legacy (G-shared 뒤),
     G-after-PIT a, c (PIT PR 뒤), b (PIT PR, G-engine, G-research 뒤)
```

그룹별 ID 목록은 행의 첫 ID 로 줄여 적었다. 같은 행의 나머지 ID 는 §1 원장에 있다.

## 3. 집계

행 단위(중복 제거 뒤 고유 발견) 집계다. 2026-12-07 종료 뒤 2026-12-20 의 사용자 결정(FMP 삭제·`vaa` extra·OU 수정, EN-3·CM-4 wontfix)까지 반영했다.

| 등급 | fixed | no-longer-applies | wontfix | blocked | 계 |
|---|---|---|---|---|---|
| Critical | 2 | 0 | 0 | 0 | 2 |
| High | 11 | 0 | 0 | 0 | 11 |
| Medium | 61 | 2 | 0 | 5 | 68 |
| Low | 217 | 1 | 14 | 5 | 237 |
| 계 | 291 | 3 | 14 | 10 | 318 |
|---|---|---|---|---|---|
| Critical | 2 | 0 | 0 | 0 | 2 |
| High | 11 | 0 | 0 | 0 | 11 |
| Medium | 59 | 2 | 0 | 7 | 68 |
| Low | 217 | 1 | 14 | 5 | 237 |
| 계 | 289 | 3 | 14 | 12 | 318 |
|---|---|---|---|---|---|
| Critical | 2 | 0 | 0 | 0 | 2 |
| High | 11 | 0 | 0 | 0 | 11 |
| Medium | 57 | 2 | 0 | 9 | 68 |
| Low | 210 | 1 | 12 | 14 | 237 |
| 계 | 280 | 3 | 12 | 23 | 318 |

- 원장을 만들 때의 상태는 fixed 18(#86 12, #88 6), in-progress 2(#89), open 265, blocked 22,
  wontfix 11 이었다. in-progress 2 는 #89 로 닫혔다.
- open 265 를 그룹 칸의 첫 그룹으로 나눈 결과는 다음과 같다.

| 그룹 | PR | open | fixed | 그 밖 |
|---|---|---|---|---|
| G-after-PIT·a | #108 | 14 | 14 | |
| G-after-PIT·b | #119 | 11 | 10 | no-longer-applies 1 (PL-12) |
| G-after-PIT·c | #104 | 11 | 10 | blocked 1 (SEC-1) |
| G-ingest | #106 | 21 | 21 | |
| G-store | #111 | 18 | 18 | |
| G-cli | #118 | 35 | 35 | |
| G-engine | #113 | 18 | 17 | no-longer-applies 1 (3-C 격리) |
| G-optimize | #116 | 13 | 13 | |
| G-portfolio | #105 | 14 | 14 | |
| G-research | #110 | 20 | 20 | |
| G-lib-a | #115 | 18 | 16 | wontfix 1 (EX-4), no-longer-applies 1 (OA-5) |
| G-lib-b | #107 | 17 | 17 | |
| G-taa | #109 | 33 | 33 | |
| G-shared | #114 | 13 | 13 | |
| G-legacy | #117 | 5 | 5 | |
| G-repo | #103 | 4 | 4 | |

- **blocked 10 이 풀리는 조건** (2026-12-20 갱신)
  - 벤더 실계정 6: VP-5(통화), EX-1(주식수 분할), SC-8 과 그 뒤의 PR-1·UF-3(가격·거래량 조정),
    SH-10(필터 동작), A 1-4 스토어 잔여(SF2 재적재).
  - 사용자 결정 3: EXP-2(그룹 평균 중립화), D-4·D-5(레거시 삭제).
  - 실스토어 조회 1: SEC-1(WICS 매핑).
  - 풀린 것: D-1(FMP 삭제 대 연결)과 그 뒤의 FMP-4~8·PV-5·SC-3 은 **삭제**로(2026-12-20 결정),
    `vaa` extra 는 #150 으로, OU 3-K 두 건은 #OUPR 로, EN-3·CM-4 는 #100 실측 뒤 wontfix 로 닫았다.
- **fixed 지만 남은 부분이 있는 행**(상태 칸 `—` 뒤): EX-2(원 논문과 남은 정의 차이 기록), CTX-4,
  REG-5, CLI-16. B-9 는 #123, ST-13 은 #122 로 닫았다.
- **수치가 바뀌는 수정**은 README·README.ko 의 재측정 대기 주석과 `CHANGELOG.md` 에 모았다.
  재측정은 [#100](https://github.com/younghwan91/portfolio-research/issues/100).
