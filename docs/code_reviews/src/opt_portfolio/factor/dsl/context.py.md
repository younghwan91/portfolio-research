# `src/opt_portfolio/factor/dsl/context.py` — 심층 코드 리뷰·데이터 흐름 명세

기준: 브랜치 `fix/audit-critical-high`(커밋 `11fb6e1`, main `7e11f6f` 위 감사 수정 1커밋). 코드는 실행하지 않고 읽기만으로
검토했다. 감사 ID 는 `AUDIT_MASTER.md`(2026-12-06 전수 정적 감사)의 번호다. 수정 브랜치가 해결한 항목은
"수정됨(PR fix/audit-critical-high)"으로 적는다.

## 1. 역할과 위치

- **서브시스템**: 팩터 DSL 의 평가 컨텍스트. 표현식 트리(`dsl/expr.py`)는 원시 테이블을 직접 보지 못하고 이 객체의
  `field` 로만 데이터를 얻는다. 분기 → 일별 승격(`to_daily`)이 CLAUDE.md §3 PIT 불변식의 실행 지점이다 —
  "공시일(datekey) ≤ d 인 최신 분기값만 d 에 노출".
- **누가 import 하는가** (`grep -rn "dsl.context import" src scripts`):
  - `factor/data/store.py`(`build_context` 가 생성), `factor/pipeline.py`, `factor/dsl/expr.py`(TYPE_CHECKING 만),
    `factor/dsl/registry.py`, `factor/universe/filters.py`(`MissingDataError` 포함),
    `factor/library/_composites.py`, `factor/library/_quarterly_ops.py`, `factor/library/price.py`,
    `scripts/factor_lab.py`.
  - 테스트: `tests/factor/test_dsl.py`, `test_promote_cache.py`, `test_regime.py`, `test_universe_mcap_band.py`,
    `test_audit_fix_perf_equivalence.py`, 그리고 `conftest.py` 의 `synth_ctx` 픽스처를 쓰는 테스트 전부.
- **무엇을 import 하는가**: `numpy`, `pandas`, `collections.OrderedDict`, `factor.data.schema`(`FieldKind`, `get_field`),
  `factor.dsl.expr.Panel`. `expr.py` 는 이 모듈을 TYPE_CHECKING 으로만 import 하므로 순환 import 가 없다.
- **import 시점 부수효과**: 로거와 `PROMOTE_CACHE_SIZE = 4` 상수뿐이다.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `PROMOTE_CACHE_SIZE` | 상수 | `int = 4` | 승격 LRU 가 들고 있는 일별 프레임 수 상한 |
| `PanelContext` | dataclass(가변) | `(quarterly={}, availability=None, daily={}, meta={}, calendar=None, availability_by_source={})` | `quarterly`: {필드: (calendardate × ticker)}, `availability`: 같은 모양의 셀별 datekey(기본), `availability_by_source`: {소스: datekey 프레임}(SF3 +45일 등), `daily`: {필드: (거래일 × ticker)}, `meta`: {키: Series}(섹터 등 ticker 색인, 예외로 `benchmark_return` 은 날짜 색인), `calendar`: 평가 캘린더 |
| `PanelContext.field` | 메서드 | `(name: str) -> Panel` | 스키마(`get_field`)의 그리드로 분기 → `Panel(quarterly[name], "quarterly", avail_for(source))`, 일별 → `Panel(daily[name], "daily")`, meta → 캘린더 길이로 타일링한 `Panel(..., "daily")`. 없으면 `MissingDataError`. 스키마에 없는 이름은 `get_field` 가 던진다 |
| `PanelContext.field_kind` | 메서드 | `(name) -> FieldKind` | 스키마의 `kind`("stock"/"flow" 등). TTM 이 합산 여부를 정할 때 쓴다 |
| `PanelContext._avail_for` | 내부 메서드 | `(source) -> DataFrame \| None` | 소스별 공시일, 없으면 기본 `availability` |
| `PanelContext.to_daily` | 메서드 | `(quarterly, avail=None) -> DataFrame` | 출력 (캘린더 × quarterly.columns) float64. 셀 (d, t) = `avail[q, t] ≤ d` 를 만족하는 q 중 avail 이 가장 늦은 분기의 값. avail 이 NaT 인 분기는 무시. avail 이 없으면 `MissingDataError`. `(id(quarterly), id(avail))` LRU 캐시 — **같은 객체가 오면 같은 프레임 객체를 돌려준다** |
| `PanelContext.eval_daily` | 메서드 | `(expr: object) -> DataFrame` | `expr.eval(self)` 후 일별이면 그대로, 분기면 `to_daily(data, panel.avail)` |
| `PanelContext.clear_promote_cache` | 메서드 | `() -> None` | 승격 LRU 를 비운다(수정 브랜치에서 추가). 값은 바뀌지 않는다(다시 승격하면 같은 값) |
| `PanelContext.trading_calendar` | 프로퍼티 | `-> DatetimeIndex` | `calendar` 가 있으면 그것, 없으면 `daily` 의 첫 프레임 인덱스, 둘 다 없으면 `MissingDataError` |
| `PanelContext.groups` | 메서드 | `(key, panel) -> DataFrame` | `meta[key]` 라벨을 panel 모양(행 × 열)으로 타일링한 object 프레임 |
| `PanelContext.design_matrix` | 메서드 | `(keys, panel) -> dict[str, DataFrame]` | 중립화 설계행렬. `"size"` → `log(mcap)`(mcap ≤ 0 은 NaN), `"beta"` → `daily["beta"]`, 그 외 → meta 범주의 원-핫 더미(정렬 첫 범주 제외, 라벨 결측은 NaN). 모든 프레임은 panel 의 (index, columns) 로 정렬 |
| `PanelContext._aligned_daily` | 내부 메서드 | `(name, index, columns) -> DataFrame` | `daily[name].reindex(index, columns)`. 없으면 `MissingDataError` |
| `PanelContext._broadcast_meta` | 내부 메서드 | `(series) -> DataFrame` | 캘린더 길이로 타일링 |
| `MissingDataError` | 예외 | `KeyError` 하위 | "조용한 NaN 대신 명시적 실패" |

## 3. 데이터 흐름

```text
PITStore.build_context()
  ├─ quarterly{field}: calendardate × ticker   (SF1 ARQ 등, 최초 공시 우선 dedup 은 store 몫)
  ├─ availability:     calendardate × ticker   datekey
  ├─ availability_by_source{"SF1","SF3","SF2","FMP"}
  ├─ daily{close, closeunadj, volume, mcap}: 거래일 × ticker
  ├─ meta{sector, industry, ..., benchmark_return}
  └─ calendar: 거래일
        │
Expr.eval(ctx) ── Field.eval → ctx.field(name)
        │            ├─ 분기: Panel(data, "quarterly", avail=_avail_for(schema.source))
        │            ├─ 일별: Panel(daily[name], "daily")
        │            └─ meta: Panel(_broadcast_meta(meta[name]), "daily")      D × N object/float 타일
        │
        ├─ BinOp 혼합 그리드 → _align → ctx.to_daily(분기 data, 분기 avail)  (승격)
        ├─ CrossSection(by=g) → ctx.groups(g, panel)                          (행 × 열 라벨 타일)
        └─ Neutralize → ctx.design_matrix(keys, panel)                        (행 × 열 × K)
        │
ctx.eval_daily(expr) → 분기 결과면 to_daily(panel.data, panel.avail)
        │
to_daily(q, avail):
   avail_aligned = avail.reindex(q.index, q.columns)
   out = NaN(cal × columns)
   종목마다: keys = avail_aligned[t] (NaT 제외) → argsort(stable) → searchsorted(cal, side="right") − 1
             out[t] = values[pos] (pos < 0 → NaN)
   _promote_cache[(id(q), id(avail))] = (q, avail, out); 4개 초과 시 오래된 것 제거
```

- **PIT 보장**: `searchsorted(keys, cal, side="right") − 1` 은 `keys[pos] ≤ d` 인 마지막 위치다. 공시일이 d 와 같은 날이면
  그날 노출된다. 엔진이 t 신호를 t+1 종가에 체결하므로 당일 장 마감 후 공시도 한 영업일 뒤에 거래된다(05-math-spec §1).
- **행이 줄어드는 곳**: avail 이 NaT 인 분기 값은 승격에서 빠진다(PIT 상 안전한 쪽). avail 프레임에 없는 종목 열은
  전부 NaN 이 된다. 둘 다 로그가 없지만, 공시일 없는 값을 노출하지 않는 것이 의도이므로 규칙 §1 위반으로 보지 않는다.
  다만 `availability_by_source` 의 어느 소스가 통째로 빠지면 기본 `availability` 로 **폴백한다** — 소스별 지연(13F +45일)을
  잃고 SF1 공시일로 승격하게 된다. `store.build_context` 가 소스별 프레임을 넣어 주는 한 일어나지 않는다(§5 Low).
- **캐시**: 승격 LRU 4장. 키가 객체 id 라 "같은 프레임 객체의 반복 승격"만 재사용한다 — 한 표현식 안(예: `x / x.lag(4)`
  처럼 같은 `Field` 를 두 번 평가하면 `ctx.quarterly[name]` 같은 객체가 두 번 온다)과, 팩터 사이에 같은 필드 리프를
  공유하는 경우다. 파이프라인은 유니버스 완성 후·패널 전부 계산 후 `clear_promote_cache` 를 부른다(B-1 수정됨).

## 4. 심층 리뷰

### 4.1 모듈 상수 `PROMOTE_CACHE_SIZE`

- 주석이 근거를 적는다: 승격 프레임 하나가 9,000일 × 6,895종목 × 8B ≈ 362MB(풀 폭 20,931종목이면 ≈1.25GB). 무제한이면
  15GB 머신에서 OOM(2026-08-15 실측). 4장이면 풀 폭에서 ≈5GB 다. 수정 전에는 이 4장이 walk-forward 끝까지 남았다(B-1).

### 4.2 `PanelContext`(필드)

- 가변 dataclass 다. `_promote_cache` 는 `repr=False, compare=False` 라 `==` 비교에서 빠지지만, 나머지 필드가 DataFrame 이라
  `ctx1 == ctx2` 는 DataFrame 비교의 진리값 모호성으로 `ValueError` 를 낼 수 있다. 코드에서 컨텍스트를 비교하지 않는다.
- `daily` dict 는 파이프라인과 공유된다. 감사 B-8 의 제안(`ctx.daily.pop("closeunadj")`)은 이 공유 상태를 바꾸는 방식이라
  호출 순서에 주의해야 한다(아직 적용되지 않았다).

### 4.3 `PanelContext.field`

1. `spec = get_field(name)` — 스키마에 없는 이름은 여기서 실패한다(라이브러리 오타 방지).
2. 분기 그리드: `quarterly` 에 없으면 `MissingDataError`(프로바이더 미제공 안내). 있으면 소스별 공시일을 실어 `Panel` 반환.
3. 일별: `daily` → `meta` 순서로 찾는다. meta 필드는 캘린더 길이로 `np.tile` 해 D × N 을 만든다 — 섹터 같은 object 라벨이면
  object 배열 D × N(포인터 8B × D × N, 풀 폭 ≈1.25GB)이다. 현재 라이브러리에서 meta 를 `Field` 로 쓰는 곳은 없다
  (`grep "F\.sector"` 0건 — `universe/filters.py`·`library/price.py` 는 `ctx.meta` 를 직접 읽는다).
4. 둘 다 없으면 보유 필드 목록을 담은 `MissingDataError`.
- 반환 `Panel` 은 컨텍스트 프레임을 **복사하지 않고** 참조한다. 표현식 노드가 `panel.data` 를 제자리 변경하면 컨텍스트가
  오염된다. 현재 노드는 전부 새 프레임을 만든다(`dsl/expr.py` 리뷰).

### 4.4 `PanelContext.field_kind` / `_avail_for`

- `field_kind` 는 스키마 조회뿐이다. `TTM` 은 `Field` 단일 참조일 때만 이것을 본다(`dsl/expr.py::_is_stock`).
- `_avail_for(source)` 는 `availability_by_source.get(source, availability)` — 소스별 프레임이 없으면 **조용히** 기본값을 쓴다.
  SF3(13F, +45일) 필드가 SF1 datekey 로 승격되면 최대 45일 이르게 노출되는 look-ahead 가 된다. 지금은
  `store.build_context` 가 SF3·SF2·FMP 를 따로 넣으므로 실경로에서는 일어나지 않지만, 테스트·스크립트가 컨텍스트를 손으로
  만들 때 막는 장치가 없다(§5 Low). `tests/factor/test_production.py::TestStore::test_source_specific_availability` 가 실경로를
  고정한다.

### 4.5 `PanelContext.to_daily`

단계:
1. `avail_frame = avail or self.availability` — 없으면 `MissingDataError`(공시일 없는 승격은 look-ahead 라 금지).
2. 캐시 조회: 키 `(id(quarterly), id(avail_frame))`, 히트 조건에 `cached[0] is quarterly and cached[1] is avail_frame` 를 더해
   GC 후 id 재사용으로 엉뚱한 결과를 돌려주는 것을 막는다(캐시가 원본 참조를 쥐고 있으므로 원본이 살아 있는 동안 id 가
   재사용되지 않는다 — 이중 안전).
3. `cal = trading_calendar`, `avail_aligned = avail_frame.reindex(index=quarterly.index, columns=quarterly.columns)`.
4. `out = DataFrame(NaN, cal × columns, float64)`.
5. 종목마다:
   - `values` float64, `keys = pd.to_datetime(avail_aligned[t]).to_numpy("datetime64[ns]")`.
   - `valid = ~isna(keys)` — NaT 분기 제외. 전부 NaT 면 열은 NaN 그대로.
   - `order = argsort(keys, kind="stable")` — 공시일 순 정렬. 같은 공시일이면 원래 순서(calendardate 오름차순) 유지 →
     `searchsorted(side="right") − 1` 이 그중 **마지막(가장 최근 회계기간)** 을 고른다.
   - `pos = searchsorted(keys, cal_values, side="right") − 1`, `picked = where(pos ≥ 0, values[clip(pos)], NaN)`.
   - `out[ticker] = picked`.
6. 캐시에 넣고 4개 초과분을 오래된 순으로 버린다.

수식: `out[d, t] = q[argmax_{r : avail[r,t] ≤ d} avail[r,t], t]`(동률이면 마지막 행).

엣지 케이스:
- **값이 NaN 인 분기도 승격된다.** `valid` 는 공시일만 본다. 최신 공시 분기의 값이 NaN 이면 d 에 NaN 이 나오고, 그 전 분기의
  유효 값으로 "되돌아가지" 않는다. 결측을 결측으로 두는 보수적 동작이다.
- **늦게 제출된 과거 분기**: 공시일 순으로 정렬하므로 Q1 이 Q2 보다 늦게 공시되면(지연 제출) Q1 공시일 이후 d 에는 Q1 값이
  보인다 — 가장 최근 회계기간이 아니라 가장 최근 공시가 이긴다. PIT 관점에서는 맞지만, `TTM`·`Growth` 가 "datekey 는 종목 안에서
  단조증가"라고 가정하는 것(`Panel` 독스트링)과 어긋나는 드문 경우다. 최초 공시 우선 dedup 이 store 에서 이뤄진다는 전제다.
- `avail` 프레임이 분기 프레임과 열이 다르면 reindex 로 NaT 가 들어가 그 종목은 전부 NaN 이다(로그 없음).
- 캘린더가 분기 데이터보다 짧거나 길어도 동작한다(searchsorted).

메모리·복잡도:
- 출력 D × N float64 1장(풀 폭 ≈1.25GB) + 종목마다 길이 D 의 임시 배열 두세 개.
- 종목 루프 O(N · (Q log Q + D log Q)). 루프마다 `pd.to_datetime(Series)` 로 시리즈를 만들고 `out[ticker] =` 로 열을 교체해
  pandas 2.x 에서 블록이 쪼개진다(감사 B-7, Medium, 미수정). 후속 `align`·`reindex` 에서 통합 복사가 일어날 수 있다.
- 신호일만 필요한 호출자(파이프라인)도 전 거래일 D 행을 만든다. 파이프라인 쪽 지적은 `pipeline.py` 리뷰 §5(분기 팩터
  승격을 신호일 캘린더로).

### 4.6 `PanelContext.eval_daily`

- `expr: object` 로 받고 `# type: ignore[attr-defined]` 로 `eval` 을 부른다. `dsl/expr.py` 를 런타임 import 하지 않으려는 타입
  타협이다. `Protocol` 하나로 타입을 살릴 수 있다(Low, 위생).
- 분기 결과는 **panel.avail** 로 승격한다 — 혼합 소스 표현식의 element-wise max 공시일이 여기까지 전달된다(CLAUDE.md §3).
- 반환 프레임은 승격 캐시와 공유된다. 호출자가 제자리 변경하면 같은 객체를 다시 승격할 때 오염된 값을 돌려준다.
  `universe/filters.py` 는 `reindex_like` 로 새 프레임을 만들어 쓰고, 파이프라인은 `reindex` 로 새 프레임을 만든다.

### 4.7 `PanelContext.clear_promote_cache`(수정 브랜치 추가)

- `self._promote_cache.clear()` 한 줄. 이미 반환된 프레임을 호출자가 들고 있으면 메모리는 그때 풀리지 않는다 — 캐시의 참조만
  끊는다. 파이프라인은 승격 결과를 신호일로 줄인 뒤 부르므로 실제로 해제된다.
- 호출 지점: `FactorPipeline.universe`(유니버스 생성 직후), `FactorPipeline.run`(스코어 계산 직후),
  `FactorPipeline.evaluator`(전 팩터 패널 계산 직후). 패널마다 비우지 않는 이유는 필드 리프 승격을 팩터끼리 재사용하기 위해서다.
- `cli.cmd_validate` 는 `factor_panel` 을 직접 돌고 이 메서드를 부르지 않는다 — 검증 루프 동안 LRU 4장이 남는다(1회성 명령이라
  Low, `cli.py` 리뷰).

### 4.8 `PanelContext.trading_calendar`

- `calendar` 가 None 이면 `daily` dict 의 **첫 프레임** 인덱스를 쓴다. dict 순서에 의존한다 — 첫 프레임이 전부 NaN 인 날을 버린
  `mcap` 피벗이면 캘린더에 날짜가 빠진다. `store.build_context` 는 `calendar=` 를 넘기므로 실경로에서는 해당 없다(Low).
- 호출마다 새 `DatetimeIndex` 를 만들 수 있다(`pd.DatetimeIndex(frame.index)` — 이미 DatetimeIndex 면 얕은 복사).

### 4.9 `PanelContext.groups`

- `meta[key].reindex(panel.columns)` 를 `np.tile` 로 (행 수 × N) object 프레임으로 만든다. `CrossSection(by=...)` 만 쓴다.
  현재 라이브러리에 사용처가 없다(감사 B-12). 쓰게 되면 일별 그리드에서 D × N object(풀 폭 ≈1.25GB 포인터 + 문자열 공유)다.

### 4.10 `PanelContext.design_matrix`

단계(키마다):
- `"size"`: `mcap = _aligned_daily("mcap", index, columns)` → `log(mcap.where(mcap > 0))`.
- `"beta"`: `_aligned_daily("beta", ...)` — `daily["beta"]` 가 있어야 한다. `cli._pipeline` 의 `price_fields` 는
  `close, closeunadj, volume, mcap` 뿐이라 실경로에서 `"beta"` 중립화는 `MissingDataError` 로 즉시 죽는다(명시적 실패 —
  조용하지 않다). 현재 라이브러리에 `"beta"` 중립화 사용처는 없다.
- 범주형: `labels = meta[key].reindex(columns)`, `categories = sorted(labels.dropna().unique())[1:]`(정렬 첫 범주를 기준으로 제외 —
  더미 트랩 회피), 범주마다 `labels.eq(cat).astype(float).where(labels.notna())` 를 행 수만큼 타일링.
  - 라벨 결측 종목은 모든 더미가 NaN → `_residualize` 의 `dropna` 에서 빠져 잔차 NaN(의도된 동작,
    `tests/factor/test_audit_fix_perf_equivalence.py::_with_sectors` 가 "NaN 으로 빠져야 한다"고 적는다).
  - 범주가 1개면 더미 0개 → 절편만 남아 횡단면 평균 제거가 된다.
  - 기준 범주가 "알파벳 첫 섹터"로 고정된다. 회귀에 절편이 있으므로 잔차는 기준 선택과 무관하다.

수학: 설계 `X = [1, D_2, …, D_K, (log mcap), (beta)]`, 잔차 `e = y − X β̂`. 섹터만이면 `e_{i} = y_i − ȳ_{sector(i)}`(섹터 내 평균
제거)와 같다.

메모리:
- 더미 K−1 장 × (행 × N). Sharadar 섹터 11개 → 더미 10장. 일별 그리드 D 행이면 10 × 1.25GB ≈ 12.5GB(풀 폭)였다(감사 B-2).
  수정 브랜치는 파이프라인에서 일별 기본식을 신호일 행으로 먼저 줄여 행 수를 D_sig 로 낮췄다(B-2 수정됨). 이 메서드 자체는
  그대로 타일링하므로, 신호일 가드가 실패하는 경우(`pipeline.py` 리뷰 §4.4)와 `scripts/factor_lab.py`·외부 호출자의 일별
  경로에서는 여전히 D 행 × K 장을 만든다.

**분기 그리드 + `size`/`beta`**:
- 분기 그리드 panel 의 인덱스는 calendardate(분기말 날짜, 예: 2023-12-31 일요일)다. `_aligned_daily("mcap", index=calendardate)` 는
  일별 mcap 을 그 날짜로 reindex 하므로 **분기말이 비거래일이면 그 행 전체가 NaN** 이다. `_residualize` 는 그 날짜의 모든 종목을
  `dropna` 로 버리고 `continue` — 해당 분기의 팩터 값이 통째로 NaN 이 된다. 로그 없음(CLAUDE.md §1).
- 거래일 분기말이어도 의미상 "회계기간말 시총"이지 "공시일 시점 시총"이 아니다. 미래 정보는 아니지만(분기말 ≤ 공시일)
  일별 팩터의 사이즈 통제와 시점이 다르다.
- 현재 라이브러리의 중립화 키는 전부 `("sector",)` 라 잠복이다(§5 신규).

### 4.11 `PanelContext._aligned_daily` / `_broadcast_meta`

- `_aligned_daily`: 없는 필드는 `MissingDataError`. `reindex` 는 새 프레임을 만든다(행 수 × N).
- `_broadcast_meta`: `np.tile(series.to_numpy(), (D, 1))` — object 시리즈면 object 2D 배열이다. 열 인덱스는 `series.index`
  (메타의 종목 집합)라 일별 프레임과 열이 다를 수 있다. 이후 `BinOp` 의 `align(join="outer")` 가 맞춘다.

### 4.12 `MissingDataError`

- `KeyError` 하위라 `str(exc)` 가 메시지를 따옴표로 감싼다(`KeyError` 의 `__str__` 이 `repr` 을 쓴다). 사용자 메시지 가독성 문제뿐이다.
- `KeyError` 를 잡는 일반 코드(`dict.get` 대체용 `except KeyError`)가 이 예외도 삼킬 수 있다. `universe/filters.py` 는 명시적으로
  `MissingDataError` 를 import 해 다룬다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| High | `factor/dsl/context.py::PanelContext.clear_promote_cache` | 승격 LRU 를 비우는 수단이 없어 일별 프레임 최대 4장(풀 폭 ≈5GB)이 walk-forward 끝까지 남았다. 메서드를 추가하고 파이프라인이 부른다 | B-1 — 수정됨(PR fix/audit-critical-high) |
| High | `factor/dsl/context.py::PanelContext.design_matrix` | 섹터 더미 10장을 D × N 으로 타일링(≈12.5GB). 파이프라인이 일별 기본식을 신호일 행으로 먼저 줄여 행 수를 낮췄다. 이 메서드의 타일링 자체와, 가드 실패·스크립트 경로의 D 행 계산은 그대로다 | B-2 — 수정됨(PR fix/audit-critical-high), 메서드 자체는 미변경 |
| Medium | `factor/dsl/context.py::PanelContext.to_daily` | 종목별 `out[ticker] =` 열 교체가 블록을 쪼개고 반복마다 `pd.to_datetime` 시리즈를 만든다. numpy 버퍼에 쓰고 한 번에 감싸면 된다(값 동일) | B-7 — 미수정 |
| Medium | `factor/dsl/context.py::PanelContext.design_matrix` | 분기 그리드 panel 에 `"size"`/`"beta"` 중립화를 걸면 일별 프레임을 calendardate(분기말, 흔히 비거래일)로 reindex 해 행 전체가 NaN → `_residualize` 가 그 분기 전 종목을 버린다. 팩터가 조용히 NaN 이 된다. 현재 라이브러리는 `("sector",)` 만 써서 잠복. 분기 그리드에서 연속 통제변수를 거부하거나 공시일 기준으로 맞춰야 한다 | 신규 |
| Low | `factor/dsl/context.py::PanelContext._avail_for` | 소스별 공시일 프레임이 없으면 기본(SF1) datekey 로 **조용히** 폴백한다. 13F(+45일) 필드가 최대 45일 일찍 노출되는 look-ahead 경로다. 실경로(`store.build_context`)는 소스별 프레임을 넣으므로 잠복 | 신규 |
| Low | `factor/dsl/context.py::PanelContext.groups` | 그룹 라벨을 행 × N object 로 타일링(사용처 없음) | B-12 — 미수정 |
| Low | `factor/dsl/context.py::PanelContext.trading_calendar` | `calendar` 가 없으면 `daily` dict 첫 프레임의 인덱스(삽입 순서 의존)를 쓴다. mcap 처럼 날짜를 버린 피벗이 먼저면 캘린더가 짧아진다. `build_context` 는 `calendar` 를 넣어 잠복 | 신규 |
| Low | `factor/dsl/context.py::PanelContext.eval_daily` | `expr: object` + `type: ignore` 로 타입 검사를 끈다. `Protocol` 로 대체 가능(위생) | 신규 |

## 6. 테스트 커버리지

| 테스트 | 덮는 것 |
|---|---|
| `tests/factor/test_dsl.py::TestPointInTime` | 공시일 전 분기값 비노출, avail 없으면 승격 거부 |
| `tests/factor/test_dsl.py::TestGridSafety::test_mixed_grid_promotes_to_daily` | 혼합 그리드 BinOp 가 `to_daily` 를 거치는지 |
| `tests/factor/test_dsl.py::TestTransforms::test_sector_neutralize_removes_group_mean` | `design_matrix` 섹터 더미 + `_residualize` = 섹터 평균 제거 |
| `tests/factor/test_production.py::TestStore::test_context_is_point_in_time` · `test_source_specific_availability` · `test_mixed_source_expression_uses_latest_availability` | 실 스토어 경로의 PIT·소스별 공시일·element-wise max |
| `tests/factor/test_promote_cache.py::TestPromoteCacheBound` | LRU 한도, 최근 사용 프레임 생존, 축출된 프레임 재승격 정확성 |
| `tests/factor/test_audit_fix_perf_equivalence.py::TestClearPromoteCache` | `clear_promote_cache` 후 재승격 값 동일, `universe`·`evaluator` 가 비우는지 |
| `tests/factor/test_audit_fix_perf_equivalence.py::TestFactorPanelEquivalence` | 섹터 4개 + 라벨 결측 1종목 컨텍스트에서 `design_matrix`(섹터, 섹터+사이즈) 경로의 신호일 축소 동일성 |
| `tests/factor/test_universe_mcap_band.py` | `eval_daily` 를 쓰는 유니버스 필터 경로 |

공백:
- 같은 공시일을 가진 두 분기(동률)에서 가장 최근 회계기간이 선택되는지, 늦게 제출된 과거 분기의 동작을 고정하는 테스트가 없다.
- 최신 공시 분기 값이 NaN 일 때 이전 값으로 돌아가지 않는다는 동작을 고정하는 테스트가 없다.
- 분기 그리드 + `"size"` 중립화(신규 지적)를 다루는 테스트가 없다 — 현재 동작은 전부 NaN 이다.
- `availability_by_source` 가 빠졌을 때 폴백 동작(경고 여부)을 다루는 테스트가 없다.
- `"beta"` 키가 실경로(`price_fields` 에 beta 없음)에서 `MissingDataError` 로 죽는다는 것을 고정하는 테스트가 없다.
- `trading_calendar` 가 `calendar=None` 일 때 dict 순서에 의존하는 동작을 다루는 테스트가 없다.
