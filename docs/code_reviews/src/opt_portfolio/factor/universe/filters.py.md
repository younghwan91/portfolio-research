# `src/opt_portfolio/factor/universe/filters.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `docs/deep-file-reviews`(main `5825a3d` 기반). 코드는 실행하지 않고 읽기만으로 검토했다.
감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다. 설계 문서는 `docs/factor-system/02-universe-spec.md`.

## 1. 역할과 위치

- **서브시스템**: 팩터 엔진의 유니버스 층. 날짜 × 종목 불리언 마스크를 만들어 엔진 `_select` 가 후보를 거르는 데 쓴다.
  필터는 알파가 아니라 **실현 가능성**(유동성·페니스톡·PTP 원천징수)과 회계 위험(부실·적자) 방어다.
- **누가 import 하는가** (`grep -rn "universe.filters" src scripts tests`):
  - `src/opt_portfolio/factor/pipeline.py` — `StrategyConfig.universe: UniverseConfig`, `FactorPipeline.universe` 가
    `build_universe` 결과를 `UniverseConfig` 키로 캐시한다(frozen dataclass 라 해시 가능).
  - `src/opt_portfolio/factor/cli.py` — `_build_dataclass(UniverseConfig, raw["universe"])`(JSON 리스트 → 튜플 강제).
  - 테스트: `tests/factor/test_production.py::TestUniverse`, `tests/factor/test_universe_mcap_band.py`.
  - `scripts/run_backtests.sh` 주석이 이 파일의 시총 하한 설명을 인용한다.
- **무엇을 import 하는가**: `logging`, `dataclasses.dataclass`, `pandas`;
  `opt_portfolio.factor.dsl.context`(`MissingDataError`, `PanelContext`), `opt_portfolio.factor.dsl.expr.F`,
  `opt_portfolio.factor.library._composites`(`ALTMAN_DISTRESS = 1.81`, `altman_z_expr`),
  `opt_portfolio.factor.universe.sectors`(`FINANCIAL_SECTORS`, `wics_mask`).

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `PTP_SEED` | frozenset | 19개 티커 | IRS §1446(f) PTP 휴리스틱 시드. 완전 목록 아님 |
| `_PTP_NAME` | 정규식 | 단어 경계 `L.P.`(점 선택) 또는 `Partners` | 대소문자 구분 |
| `_HOLDING_NAME` | 정규식 | 단어 경계 `Holding`/`Holdings` | 대소문자 무시로 사용 |
| `UniverseConfig` | frozen dataclass | 필드 아래 표 | `wics_industries` 와 `sectors` 동시 지정 금지, `min_mcap_usd > max_mcap_usd` 금지(`ValueError`). 해시 가능해야 한다(튜플 필드) |
| `build_universe` | 함수 | `(ctx: PanelContext, config: UniverseConfig) -> pd.DataFrame` | 출력은 `close` 와 같은 (날짜 × 종목) 불리언 마스크(정렬이 어긋나면 합집합으로 커질 수 있음 — §4.2). True = 편입 가능. `close` 가 없으면 `ValueError`. 재무 필터는 공시일 기준으로 승격된 값을 쓴다 |
| `_meta` | 내부 함수 | `(ctx, key, columns) -> pd.Series` | `ctx.meta.get(key)` 를 종목 인덱스로 정렬. 없으면 전부 `pd.NA` 인 object 시리즈 |

`UniverseConfig` 필드:

| 필드 | 기본값 | 의미 | 결측 데이터일 때 |
|---|---|---|---|
| `exclude_financials` | True | 섹터 ∈ {Financial Services, Real Estate} 제외 | 섹터 미상은 통과 |
| `exclude_holdings` | False | 사명에 Holding(s) 제외 | 사명 미상은 통과 |
| `exclude_distressed` | True | Altman Z < 1.81 제외 | Z 미계산은 통과, 필드 없으면 경고 후 필터 생략 |
| `exclude_deficit_quarter` | False | 최근 분기 `netinc > 0` 만 | 결측은 **제외** |
| `exclude_deficit_ttm` | False | TTM `netinc > 0` 만 | 결측은 **제외** |
| `exclude_china` | True | 소재지에 China 또는 Hong Kong 제외 | 소재지 미상은 통과 |
| `exclude_ptp` | True | 사명 패턴 또는 시드·`extra_ptp_tickers` 제외 | 사명 미상은 시드로만 |
| `extra_ptp_tickers` | `()` | 추가 PTP 티커 | — |
| `smallcap_bottom_pct` | None | 그날 시총 백분위 ≤ 값만 | `mcap` 패널이 없으면 **필터 생략(무경고)**, 시총 결측 종목은 제외 |
| `min_mcap_usd` / `max_mcap_usd` | None | 절대 시총 밴드(달러) | `mcap` 패널이 없으면 **필터 생략(무경고)**, 시총 결측 종목은 제외 |
| `min_price_usd` | 5.0 | 수정 전 종가 ≥ 값 (0 이면 끔) | `closeunadj` 없으면 수정 종가로 대체(무경고, A 1-21), 가격 결측은 제외 |
| `min_adv_usd` | 1,000,000 | 20일 평균 거래대금 ≥ 값 (0 이면 끔) | `volume` 패널이 없으면 **필터 생략(무경고)**, 거래대금 결측은 제외 |
| `wics_industries` | `()` | WICS 산업 → 섹터·산업 키워드 | 미지 WICS 이름은 `KeyError` |
| `sectors` | `()` | Sharadar 섹터명 직접 | 미지 섹터명은 검사 없음 → 0종목 |

## 3. 데이터 흐름

```text
FactorPipeline.universe(config) → build_universe(ctx, config)          (1회, UniverseConfig 키로 캐시)
   close = ctx.daily["close"]                       (D × N, 수정 종가 = Sharadar closeadj)
   mask  = close.notna()                            (가격 있는 날만)
   ── 일별 실현 가능성 ─────────────────────────────────────────────
   min_price : mask &= closeunadj ≥ 5               (없으면 close 로 대체)
   min_adv   : mask &= rolling20(volume · close) ≥ 1e6   (min_periods=5; volume 없으면 생략)
   mcap 밴드 : mask &= mcap ≥ lo, mcap ≤ hi            (mcap 없으면 생략)
   smallcap  : mask &= rank_pct(mcap, 행) ≤ p          (mcap 없으면 생략)
   ── 정적 메타 (현재 TICKERS 스냅샷) ─────────────────────────────
   static (N) = ¬금융 ∧ ¬지주 ∧ ¬중국 ∧ ¬PTP ∧ (WICS 또는 섹터)
   mask &= static 을 D 행으로 복제한 프레임
   ── 재무 (분기 → 공시일 승격) ───────────────────────────────────
   deficit_q : mask &= eval_daily(netinc) > 0
   deficit_t : mask &= eval_daily(netinc.ttm()) > 0
   distressed: mask &= ¬(eval_daily(AltmanZ) < 1.81)    (필드 없으면 경고 후 생략)
   → mask (D × N, bool)
engine._select: universe.loc[신호일] 이 True 인 종목만 후보 (신호일이 인덱스에 없으면 필터 생략)
```

- **모양**: 출력은 `close` 와 같은 날짜 × 종목. 다른 일별 패널(`closeunadj`·`volume`·`mcap`)은 `&=` 에서 라벨 정렬된다.
  스토어 피벗은 필드마다 전부 NaN 인 행·열을 버리므로(감사 B-5) 라벨 집합이 다를 수 있다 — §4.2.
- **look-ahead**: 일별 필터는 그날 값(종가·20일 후행 거래대금·그날 시총)이라 신호일 t 의 정보다. 체결은 t+1 이므로
  미래가 없다. 재무 필터는 `ctx.eval_daily` 가 분기 값을 공시일(`datekey`) 이후로만 펼치므로 PIT 다(CLAUDE.md §3,
  테스트 `test_deficit_filter_is_point_in_time`). **예외: 정적 메타**(섹터·사명·소재지)는 현재 TICKERS 스냅샷을 전 기간에
  적용한다 — 과거 시점의 사명·소재지·섹터가 아니다(§4.2).
- **줄어드는 지점과 로그**: 필터마다 편입 종목이 줄지만 어떤 필터가 몇 종목·몇 셀을 뺐는지 **로그가 하나도 없다.**
  유일한 로그는 Altman Z 필드 부족 경고다. 규칙 §1 "필터·조인·병합 후 행 수가 줄면 로그로 남긴다"에 어긋난다.

## 4. 심층 리뷰

### 4.1 `UniverseConfig`

- frozen + 튜플 필드라 해시 가능하고 `FactorPipeline._universe_cache` 키로 쓰인다. CLI 의 `_build_dataclass` 가 JSON
  리스트를 튜플로 바꿔 이 성질을 지킨다. 파이썬에서 직접 리스트를 넣으면 `TypeError: unhashable` 로 캐시 단계에서 실패한다
  (즉시 드러나므로 문제는 작다).
- `__post_init__` 은 두 모순(WICS·섹터 동시, 밴드 역전)만 검사한다. 다음은 검사하지 않는다:
  `smallcap_bottom_pct ∉ (0, 1]`, 음수 `min_price_usd`/`min_adv_usd`, `sectors` 의 섹터명 오타(→ 0종목), 밴드와
  `smallcap_bottom_pct` 동시 지정(둘 다 적용 — 의도일 수 있음).
- `min_price_usd`·`min_adv_usd` 를 0 으로 끄는 설정(예: `configs/strategy_select_residual.json`)은 규칙 §1-b 에 따라
  이유를 남겨야 한다 — 이 클래스는 그 사실을 기록하지 않는다(설정 파일 쪽 책임).

### 4.2 `build_universe`

**일별 실현 가능성**

- `min_price`: `ctx.daily.get("closeunadj", close)` — 수정 전 종가가 없으면 **수정 종가로 조용히 대체**한다. 수정 종가는
  과거일수록 작아 $5 필터가 과거 종목을 대량으로 떨어뜨린다(A 1-21). `_pipeline` 은 `closeunadj` 를 싣지만 다른 호출자
  (TUI·스크립트·테스트 컨텍스트)는 빠뜨릴 수 있다.
- `min_adv`: `(volume × close).rolling(20, min_periods=5).mean()`.
  - `close` 는 Sharadar `closeadj` 다(스토어가 `closeadj` 를 `close` 로 쓴다 — `04-data-contract.md` §3 벤더 컬럼 함정,
    `sharadar.py::_drop_raw_close`). 벤더 정의상 `closeadj` 는 분할과 배당을 모두 조정한 값이다(저장소에 이 정의의
    실측 기록은 없다 — 확인 대상). 배당 조정 계수는 과거로 갈수록 1 보다 작으므로, 과거 거래대금이 실제보다 작게
    잡혀 $1M 문턱이 과거에 더 엄격해진다. 배당을 오래 지급한 종목일수록 더 많이 빠진다. 방향은 비관 쪽이지만 과거
    유니버스 구성 자체를 바꾼다. 거래대금은 "수정 전 종가 × 수정 전 거래량" 또는 "분할만 조정한 종가 × 분할 조정
    거래량"이어야 한다. **Sharadar `volume` 의 조정 기준은 `04-data-contract.md` 에 실측 기록이 없다** — 규칙 §4 에 따라
    실계정·벌크로 확인한 뒤 고쳐야 하고, 추측으로 고치면 안 된다.
  - `min_periods=5` 라 상장 직후 4거래일은 결측 → 제외. 20일 창 안에 거래량 결측일이 있으면 남은 날만 평균한다.
  - `"volume" in ctx.daily` 가 거짓이면 **필터 전체가 조용히 꺼진다.** 기본 on 인 방어 장치가 데이터 부재로 사라진다
    (규칙 §1-b: 낙관 방향 어긋남은 스스로 드러나지 않는다).
- 시총 밴드·`smallcap_bottom_pct`: `"mcap" in ctx.daily` 가 거짓이면 사용자가 명시적으로 요청한 필터가 **경고 없이 생략**된다.
  Altman Z 필터는 같은 상황에서 경고를 남긴다(일관성 없음).
  - 시총 결측 셀은 `NaN ≥ lo` 가 거짓이라 **제외**된다. CLAUDE.md §2 에 따르면 보통주의 약 6% 가 시총 결측이 정상이다.
    밴드를 켜면 이들이 조용히 빠진다. `02-universe-spec.md` §1 의 "확인된 것만 제외한다(NaN 은 통과)" 원칙과 반대다.
  - `smallcap_bottom_pct` 는 그날 **전체 종목**(금융·페니·중국 포함, 유니버스 필터 전)에서 백분위를 낸다. 다른 필터를 통과한
    집합 안의 하위 p 가 아니다. "유니버스의 하위 20%"로 읽으면 틀린다.
- **라벨 정렬**: `mask &= other` 는 pandas 라벨 정렬(외부 조인)을 하고 빠진 칸은 거짓으로 채운다. `mcap` 피벗에 전부 NaN 인
  날짜 행이 없으면 그날 마스크 전체가 거짓이 된다(밴드 사용 시). 열 집합이 `close` 보다 넓어지면 아래 정적 마스크 단계에서
  `static.to_numpy()`(길이 N) 와 `mask.columns` 길이가 달라 `ValueError` 로 실패한다 — 큰 소리로 실패하므로 조용한 오류는 아니다.

**정적 메타**

- `_meta` 로 섹터·산업·사명·소재지를 종목 인덱스에 맞춘다. `ctx.meta` 에 키가 없으면 전부 `pd.NA` 다. 그러면
  `exclude_financials`(`isin` 거짓 → 통과), `exclude_china`·`exclude_holdings`·사명 PTP(빈 문자열 → 불일치 → 통과)가
  **전부 무력화**되고 경고도 없다. 테스트 컨텍스트(`meta=pd.DataFrame(index=tickers)`)나 TICKERS 를 적재하지 않은 스토어에서
  생긴다.
- PTP: `name.str.contains(_PTP_NAME, case=True)` 또는 티커 ∈ 시드. `\bL\.?P\.?\b` 는 마지막 점 뒤 단어 경계가 없을 때
  정규식이 점을 덜 소비하도록 되돌아가 `L.P` 까지 일치하므로 "Energy Transfer L.P." 도 잡힌다. `Partners` 는 C-corp 사명
  (예: "… Partners Inc")도 잡는 과잉 제외 휴리스틱이다 — 02 스펙 §2 가 휴리스틱임을 밝힌다.
- 중국: 소재지 문자열에 `China`·`Hong Kong`. 케이맨 등에 등록한 중국 영업 기업(VIE)은 잡지 못한다(휴리스틱).
- **PIT 아님**: 메타는 현재 스냅샷이다. 사명을 바꾼 기업(과거 "… Holdings" → 현재 다른 이름), LP 에서 법인으로 전환한
  기업, 섹터 재분류, 본사 이전이 과거 날짜에 현재 기준으로 적용된다. CLAUDE.md §3 의 PIT 불변식은 재무에 대한 것이지만,
  유니버스 구성에도 같은 종류의 시간 불일치가 들어간다. 영향은 작지만 문서화되어 있지 않다(02 스펙 §4 "알려진 한계"에 없음).
- `sectors=`: `sector.isin(config.sectors)` 는 섹터명 검증이 없다. `"Technolgy"` 같은 오타는 0종목 유니버스를 만들고, 엔진은
  모든 리밸런싱에서 `pool.empty → continue` 로 수익 0 을 낸다(A 1-14 경로). `wics_mask` 는 미지 WICS 이름을 `KeyError` 로
  막는데 섹터명은 막지 않는다. `sectors.SECTORS` 상수(감사 D-2 의 미참조 심볼)가 정확히 이 검증에 쓰일 수 있다.
- 브로드캐스트: `pd.DataFrame([static.to_numpy()] * len(mask.index), ...)` 는 D 개짜리 파이썬 리스트를 만든 뒤 2D 화한다.
  `mask &= static.to_numpy()[None, :]` 와 결과가 같다(감사 B-12).

**재무 필터**

- `exclude_deficit_quarter`/`_ttm`: `eval_daily(...).reindex_like(close) > 0`. 결측은 `NaN > 0` 이 거짓이라 **제외**된다.
  테스트 `test_deficit_filter_is_point_in_time` 는 "첫 TTM 공시 전에는 흑자 기업도 편입 불가(검증 불가 = 제외)"를 의도로
  고정한다. 그러나 `02-universe-spec.md` §1 은 "확인된 것만 제외한다 — 재무 미공시로 NaN 인 종목은 통과"라고 일반 원칙을
  적는다. 적자 필터에 대해서는 문서와 구현(테스트)이 반대다. 둘 중 하나를 고쳐야 한다(CLAUDE.md "구현이 문서와 어긋나면
  고친다").
- `exclude_distressed`: `MissingDataError` 를 잡아 경고 후 생략, 계산되면 `¬(Z < 1.81)` 이라 NaN Z 는 통과(문서와 일치).
  Altman Z 는 제조업 원식이고 금융주에는 무의미하다(`altman_z_expr` 독스트링). `exclude_financials=False` 로 두고
  `exclude_distressed=True` 면 금융주가 무의미한 Z 로 걸러진다 — 조합 검증이 없다.
  `altman_z_expr` 승격 결과는 승격 LRU 에 남아 walk-forward 내내 메모리를 잡는다(감사 B-1).
- 재무 필터를 마지막에 적용하는 순서는 결과에 영향이 없다(불리언 AND 는 교환 가능).

**복잡도·메모리**: D × N 불리언 프레임 여러 장(각 D·N 바이트, 풀 폭 약 156 MB)과 `volume × close` float 프레임(1.25 GB),
`rolling` 임시본, Altman Z 일별 승격(1.25 GB)이 피크다. 파이프라인이 결과를 캐시하므로 1회다.

### 4.3 `_meta`

`ctx.meta.get(key)` — `ctx.meta` 가 DataFrame 이면 열, dict 면 값. 없으면 `pd.NA` 시리즈. 키 부재를 호출자에게 알리지
않으므로 위 "정적 메타 무력화"의 근원이다. `series.reindex(columns)` 는 메타에 없는 종목을 NaN 으로 만든다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Medium | `src/opt_portfolio/factor/universe/filters.py::build_universe` | 요청한 방어 필터가 데이터 부재 시 경고 없이 꺼진다: `volume` 없으면 ADV, `mcap` 없으면 시총 밴드·`smallcap_bottom_pct`, 메타 키 없으면 금융·중국·지주·사명 PTP 필터가 무력화. 같은 상황의 Altman Z 만 경고한다(규칙 §1-b) | 신규 |
| Medium | `src/opt_portfolio/factor/universe/filters.py::build_universe` | 필터별 제외 종목·셀 수를 로그로 남기지 않는다(규칙 §1 "필터 후 줄면 로그"). 시총 결측(보통주 약 6%)이 밴드에서 조용히 빠지는 것도 드러나지 않는다 | 신규 |
| Medium | `src/opt_portfolio/factor/universe/filters.py::build_universe` | ADV 를 배당 조정 종가(`closeadj`) × `volume` 으로 계산해 과거 거래대금이 배당 누적 계수만큼 작게 잡힌다(과거 유니버스가 더 좁아짐). `volume` 의 조정 기준은 실측 기록이 없어 확인이 먼저다(규칙 §4) | 신규 |
| Low | `src/opt_portfolio/factor/universe/filters.py::build_universe` | `closeunadj` 가 없으면 최소주가 필터가 수정 종가로 조용히 대체된다 | A 1-21 |
| Low | `src/opt_portfolio/factor/universe/filters.py::build_universe` | 적자 필터는 재무 결측을 제외(테스트가 의도로 고정)하지만 `02-universe-spec.md` §1 은 "NaN 은 통과"를 일반 원칙으로 적는다. 시총 밴드도 결측을 제외한다. 문서와 구현 불일치 | 신규 |
| Low | `src/opt_portfolio/factor/universe/filters.py::build_universe` | 섹터·사명·소재지 메타가 현재 스냅샷이라 과거 날짜에 현재 분류를 적용한다(PIT 아님). 02 스펙 §4 "알려진 한계"에 없다 | 신규 |
| Low | `src/opt_portfolio/factor/universe/filters.py::UniverseConfig` | `sectors` 섹터명 오타를 검증하지 않아 0종목 유니버스가 조용히 만들어진다(`wics_industries` 는 `KeyError`). `smallcap_bottom_pct` 범위, 음수 문턱도 검사하지 않는다 | 신규 |
| Low | `src/opt_portfolio/factor/universe/filters.py::build_universe` | `smallcap_bottom_pct` 가 다른 필터 적용 전 전체 종목 기준 백분위다. "유니버스의 하위 p" 로 읽으면 틀린다(문서화 필요) | 신규 |
| Low | `src/opt_portfolio/factor/universe/filters.py::build_universe` | 정적 마스크를 D 개짜리 리스트로 복제해 2D 화한다(브로드캐스트로 대체 가능, 수치 동일) | B-12 |

## 6. 테스트 커버리지

- `tests/factor/test_production.py::TestUniverse::test_special_tickers_are_excluded` — 합성 스토어의 FINCO(금융)·
  CHINACO·OILLP(L.P.)·PENNY($2) 제외, 정상 종목 유지.
- `tests/factor/test_production.py::TestUniverse::test_deficit_filter_is_point_in_time` — TTM 적자 기업 제외, 첫 공시 전
  흑자 기업도 제외, 공시 후 편입.
- `tests/factor/test_production.py::TestUniverse::test_wics_industry_filter` — `소프트웨어` → Software 산업 편입, 금융 제외.
- `tests/factor/test_universe_mcap_band.py::TestMarketCapBand` — 상한·하한·중간 밴드·밴드 없음·역전 검증.

**공백**
- 데이터 부재 시 필터 생략 경로(`volume`·`mcap`·메타 없음)의 테스트가 없다. 지금 동작(조용한 생략)을 고정하는 테스트도,
  막는 테스트도 없다.
- `closeunadj` 대체(A 1-21), `smallcap_bottom_pct`, `exclude_holdings`, `extra_ptp_tickers`, 사명 정규식(`L.P.`/`LP`/
  `Partners`), `sectors=` 경로와 오타가 시험되지 않는다.
- ADV 계산의 가격 기준(수정 전/후)을 고정하는 테스트가 없다.
- 시총 결측 종목이 밴드에서 빠지는 동작을 명시하는 테스트가 없다.
