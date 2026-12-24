# 데이터 계약 — 스토어 스키마 · PIT 규약 · 벤더 실측 · 운영 절차

> 이 문서의 벤더 관련 항목은 **2026-08-05 실계정 실측**으로 검증됨.
> 추정으로 쓰인 초판의 내용은 대부분 틀렸고, 그 차이가 버그 4건을 낳았다.

## 1. 스토어 스키마 (DuckDB, 벤더 중립)

| 테이블 | 키 | 내용 | 공시일 |
|---|---|---|---|
| `fundamentals` | (ticker, calendardate, dimension) | SF1 분기 재무 | `datekey` (실제 공시일) |
| `institutions` | (ticker, calendardate) | 13F 티커 집계 | 분기말 + 45일 |
| `insiders` | (ticker, calendardate) | Form 4 분기 집계 | 분기말 + 3일 |
| `prices` | (ticker, date) | 일별 가격·거래량·시총 (SEP + DAILY 병합) | 해당일 |
| `tickers` | (ticker) | 섹터·소재지·유형·이름 | — |
| `actions` | (ticker, date, action) | 분할·배당·상장·폐지·분사 | 해당일 |
| `sp500` | (date, ticker, action) | 지수 편입·편출 이력 (1957~) | 해당일 |
| `store_meta` | (key) | 스토어 전체 사실 — `survivorship_biased=true` 면 `report`·`optimize`·`status` 가 경고를 찍는다 (이슈 #98) | — |

**현재 적재 상태** (2026-08-16 실측, 08-15 벌크 재구축 후):

| 테이블 | 행수 | 직전(08-15 이전) |
|---|---|---|
| `prices` | 45,663,897 | 46,331,751 |
| `actions` | 670,830 | 672,349 |
| `fundamentals` | 654,911 | 654,637 |
| `sp500` | 59,672 | 60,172 |
| `tickers` | 43,919 | 44,938 |
| `institutions` | **669,593** | 0 |
| `insiders` | 312,911 | 0 |

`institutions` 는 벌크 CSV 리더가 실제 헤더(`date`)가 아니라 `calendardate` 를
기대해 한 번도 동작한 적이 없었다 (2026-08-15 발견·수정, 이제 66.9만행).
애널리스트 추정치(`estimates`) 테이블은 없다 — Sharadar 가 주지 않아 지웠다
(`00-overview.md` §2).

**`prices` 가 줄어든 것은 절단이 아니다.** 벤더가 SEP 벌크에서 워런트를 뺐다.

| | 08-12 벌크 | 08-15 벌크 |
|---|---|---|
| 종목 | 21,960 | 20,927 |
| 행 | 46,257,136 | 45,606,053 |
| 최신일 | 2026-08-10 | 2026-08-14 |
| 파일 크기 | 999,691,701 B | 988,694,275 B |

사라진 1,037종목의 벤더 `category` 는 `Domestic Common Stock Warrant` 917 ·
`ADR Common Stock Warrant` 115 · `Canadian ... Warrant` 3 — **1,035가 워런트**다.
나머지 2는 개명이며 신 벌크에 그대로 있다: `ARIA`→`ARIA1`(ARIAD, 상장
1994-09-19 · 폐지 2017-02-15 동일), `BNRG`→`BRNX`(Brenmiller→Brenx, 상장
2022-05-25 동일). 신규 상장 4종(`ADIG`·`WLCO` 등)이 더해져 순 −1,033이다.

성과 영향은 없다 — 워런트는 DAILY 가 시총을 주지 않아 유니버스 밴드에서 이미
100% 탈락하던 것들이고, 채택 유니버스 6,895종목 중 이번에 심볼이 바뀐 것은
`ARIA`·`BNRG` 둘뿐이다(유니버스 파일 갱신함).

> **4일치가 더 들어간 가격 파일이 1.1% 작아졌다** — 이것이 먼저 눈에 띈
> 신호였다. 행수·종목수 기대값 대조만으로는 "벤더가 줄인 것"과 "우리가
> 자른 것"을 구분할 수 없다. 판정은 항상 **원본 벌크와의 대조**로 한다.

빈 테이블이 조용한 오류로 번지지는 않는다 — 전략 설정의 `subscribed` 가
`["SF1","SEP"]` 이면 SF2/SF3 를 요구하는 팩터(`flow_proxy` 3종)는 `requires`
메타로 자동 제외되고 경고가 남는다. **다만 "쓸 수 있다고 문서에 적혀 있는데
실제로는 비어 있는 것"과 "설계상 없는 것"은 구분해서 적어야 한다.**

**13F 와 내부자를 분리한 이유**: 같은 분기라도 공시 지연이 다르다 (+45일 vs +3일).
한 테이블에 datekey 하나로 합치면 둘 중 하나의 가용 시점이 왜곡된다.

**prices 가 두 소스를 병합하는 이유**: SEP 은 가격, DAILY 는 시총/EV 를 같은
(ticker, date) 키에 채운다. `merge_fields=True` 로 COALESCE 업데이트하지 않으면
나중에 적재되는 쪽이 통째로 스킵된다.

**DAILY 미적재는 조립 단계에서 멈춘다** (이슈 #120, 리뷰 SC-4 잔여). 팩터 `requires` 와 전략
`subscribed` 는 구독 단위 선언이라 mcap·ev 를 `"SEP"` 로 묶어 둔다 — `requires` 에 `"DAILY"` 를
넣으면 `subscribed: ["SF1","SEP"]` 인 기존 설정에서 시총 팩터가 빠져 게시 수치가 움직인다. 대신
스토어를 보는 `PITStore.build_context` 가, mcap·ev 를 요청했고(`price_fields=None` 포함) 범위
안에 가격 행이 있는데 어느 DAILY 필드에도 값이 한 칸도 없으면 `MissingDataError` 를 던진다.
DAILY 는 있는데 요청한 한 필드만 빈 경우(`ev`)와 DAILY 가 가격보다 일찍 끝나는 경우(증분에서
`daily` 누락)는 경고로 남긴다. 시작 쪽 어긋남은 보지 않는다 — DAILY 는 원래 SEP 보다 늦게
시작한다(§5). 펀드(ETF)만 조립할 때는 DAILY 가 시총을 주지 않으므로 `price_fields` 에서 mcap·ev
를 뺀다.

## 2. PIT 불변식 (코드가 강제)

1. **`datekey >= reportperiod`** — 위반 행은 `validate_pit_frame()` 이 거부.
   ⚠️ `calendardate` 가 아니라 `reportperiod` 기준이다. `calendardate` 는
   표준화된 달력 분기말이라 비표준 결산월 기업(NKE 5월 결산)은
   `datekey < calendardate` 가 정상이다. `datekey` 가 결측·해석 불가인 행도 위반이다
   (언제 공개됐는지 모른다). SF1 은 API·벌크 CSV 두 경로 모두 `drop_pit_violations()` 가
   위반 행을 경고와 함께 버리고, **한 적재의 누적 위반이 1% 를 넘으면** 멈춘다
   (2026-12-07 통일 — 그 전에는 API 는 한 행에 멈추고 CSV 는 20만 행 청크마다 1% 를 쟀다).
   판정 규칙은 `factor/data/provider.py::_pit_violations` 하나다.
2. **최초 공시 우선** — 같은 (ticker, 분기) 재공시(정정)는 무시된다.
   시장이 처음 본 숫자가 백테스트가 봐야 하는 숫자다.
   ⚠️ **"최초"는 배치 안에서만 datekey 로 정해진다.** 한 적재 배치 안에서는 가장 이른 datekey
   행이 이기지만, 배치 사이에서는 **먼저 적재된 행**이 이긴다 (`PITStore._upsert` 는 이미 있는
   키를 건너뛴다). 나중 배치가 더 이른 datekey 를 가져와도 무시되므로 결과가 적재 순서에
   의존한다 (리뷰 ST-13). 값과 datekey 는 같은 벤더 행에서 함께 오므로 look-ahead 는 생기지
   않는다 — 늦은 공시일로 늦게 쓰일 뿐이라 보수적 방향이다. 운영자가 지킬 것:
   - 분기 테이블(SF1·SF3·SF2)은 **과거에서 현재 순서로** 적재한다. 풀 히스토리를 먼저
     넣고 증분(`--since`)을 그 뒤에 붙인다. 증분을 먼저 넣고 히스토리를 나중에 채우면 증분
     배치의 정정 공시가 원공시를 밀어낸다.
   - 순서가 어긋났거나 의심되면 덧적재로는 고칠 수 없다 — 이미 들어간 행은 바뀌지 않는다.
     **새 스토어에 히스토리부터 전량 재적재**한다.
   - "배치"는 업서트 호출 한 번이다. API 적재는 프로바이더가 내놓는 묶음(티커 청크·응답
     페이지)마다, 벌크 CSV 는 **20만 행 청크마다** 한 배치라, 한 CSV 안에서도 같은 키가 청크
     경계를 넘으면 파일 순서가 승자를 정한다. 벌크 파일의 행 정렬은 실측하지 않았다
     (CLAUDE.md §4 — 추측해서 적지 않는다).
   - 순서가 어긋나 원공시가 나중에 오면 `skipped_existing` 으로 세지만, 같은 범위를 다시
     적재할 때의 정상 건너뜀과 구분되지 않는다. 적재 로그로는 드러나지 않으니 순서를 지키는
     것이 유일한 방어다.
3. **소스별 공시일 분리** — SF1·SF3(+45일)·SF2(+3일)의 datekey 가 각각 관리되고,
   혼합 소스 표현식은 BinOp 에서 **늦은 쪽 공시일**을 따른다
   (`Panel.avail` element-wise max 전파).
4. **집계의 확정 시점** — 분기 중 도착하는 데이터(Form 4)의 분기 합계는
   분기가 끝나야 확정이다. datekey = 분기말 + 마감유예.
5. **추정치는 소급 금지** — 애널리스트 추정치는 수집 시작일부터만 PIT 성립한다. 지금은 추정치 소스가 없다(FMP 어댑터 삭제, 원장 D-1).
6. **횡단면 연산은 승격 뒤에** — 윈저·z 점수·랭크·중립화처럼 한 행의 종목을 섞는 연산은 분기 그리드
   (calendardate 행)에서 돌리지 않는다. 그 행에는 같은 분기를 다른 날 공시한 종목이 함께 있어, 먼저
   공시한 종목의 점수에 늦게 공시한 종목의 값이 섞인다(리뷰 QL-1, 2026-12-07 수정). `CrossSection`·
   `Neutralize` 노드가 분기 자식을 공시일로 일별 승격한 뒤 거래일 행마다 돈다. 파이프라인은
   `FactorSpec.score_panel` 로 신호일에서만 승격하고 꼬리(역수 → 윈저 → 중립화 → 부호)를 건다 — 꼬리가
   전부 행 단위라 전 거래일에서 건 결과와 비트 단위로 같다. 시계열 연산(ttm·lag·차분)은 분기 그리드에
   남고, 횡단면 결과 위에 분기 전용 연산을 걸면 `GridError` 가 난다.

## 3. Sharadar 직판 API 실측 (2026-08-05)

```
https://api.sharadar.com/v1.0/data/{slug}?api_key=..&format=json&limit=..
```

| 항목 | 실측 결과 |
|---|---|
| 테이블 슬러그 | `fundamentals` `sep` `sfp` `daily` `sf2` `sf3` `sf3a` `tickers` `actions` `sp500` `events` `metrics` (전부 200). `prices`·`institutions` 는 403 |
| 날짜 컬럼 | **전 테이블이 `date` 로 통일** — SF1 의 datekey, SF2 의 filingdate, SF3A 의 calendardate 가 전부 `date` 로 온다 (`_DIRECT_RENAME` 에서 복원) |
| 숫자 타입 | **문자열로 옴** — 합산 전 `to_numeric` 필수 |
| DAILY 단위 | **marketcap/ev 가 백만 달러** (SF1 은 달러). 미환산 시 배수가 10⁶배 왜곡 |
| `limit` | 최대 10,000 — 코드는 `factor/data/limits.py` 의 `SHARADAR_PAGE_LIMIT` 하나만 본다 (티커 상한 `MAX_TICKERS_PER_REQUEST` = 30, 타임아웃·재시도도 같은 파일) |
| `from`/`to` | 정상 동작 (양쪽 다) |

### ⚠️ 절단 방향이 ticker 필터 유무로 뒤집힌다

결과가 `limit` 을 넘으면 서버가 일부만 돌려주는데, **어느 쪽 끝을 주는지가 다르다**:

| ticker 필터 | `sort=date.asc` 효과 | 반환 |
|---|---|---|
| **있음** | 선택까지 지배 | **가장 오래된 N행** |
| 없음 | 페이지 내부 정렬만 | **가장 최근 N행** |

→ 어댑터는 **항상 티커 청크로 요청**(필터 있음 상태 강제)하고 `from` 을 올리며
과거→최신으로 마칭한다. 무필터 대량조회 경로는 CLI 에서 제거했고, 어댑터도 날짜 커서가
있는 테이블을 티커도 `from` 도 없이 요청하면 `ValueError` 로 거부한다
(`_paginate_direct`, 2026-12-07). `page_size` 는 생성 시 1~10,000 으로 검증한다 — 상한보다
크면 모든 페이지가 '짧은 페이지'로 보여 첫 페이지 뒤에 조용히 끝난다.

청크 크기(`_DIRECT_CHUNK`): SEP·DAILY 5개, SF1·SF3A·SF2·TICKERS 30개. 30 은 벤더 하드
리밋(`MAX_TICKERS_PER_REQUEST`, 2026-08-11 실측)이고, `--chunk` 로 더 크게 줘도
`_ticker_groups` 가 30 으로 자른다. (초판의 SF1·SF3A 100 / SF2 40 / TICKERS 200 은 전부
400 "Too many tickers" 로 죽는 값이었다.)

NDL 폴백(`--api ndl`)은 커서 페이지네이션이다. 티커 목록은 쿼리 값 하나로 가므로
`NDL_TICKER_PARAM_MAX_CHARS`(2,000자)씩 나눠 보내고, 같은 커서가 다시 오거나 페이지 상한
(`MAX_NDL_PAGES_PER_QUERY`)에 닿으면 `TruncatedDataError` 다. `accessible_tickers()` 는 직판
전용이다 — NDL 에서는 `--tickers` 나 `--universe store` 로 유니버스를 명시한다.

SF2(Form 4) 증분은 `--since` 를 **그 분기의 첫날로 내려** 요청한다. 분기 중간부터 받으면
이미 끝난 분기를 일부 신고만으로 합산해 넣고, 최초 우선 업서트가 그 부분합을 고정한다.
직판 페이지 경계에서 다시 받은 줄은 '페이지 안 같은 내용의 최대 개수'만 남겨 지운다 —
한 신고 안에 내용이 같은 거래 줄이 둘이면 둘 다 남는다. 주식수가 전부 결측인
(ticker, 분기)는 0 이 아니라 결측으로 적재한다.

벌크 CSV 의 `ticker` 열은 빈 칸만 결측으로 읽는다. pandas 기본값은 "NA"·"NULL"·"None" 도
결측으로 읽어, 그 문자열이 티커인 종목이 키 결측으로 사라졌다 (나머지 열은 기본값 그대로).

### 벤더 컬럼 함정

| 컬럼 | 문제 | 대응 |
|---|---|---|
| `assetsavg` `equityavg` `invcapavg` | **ARQ 차원에서 전부 null** | `avg_balance()` 로 (전분기+당분기)/2 직접 계산 |
| `debt`/`debtusd`, `cashneq`/`cashnequsd` | 원시·USD 공존 → 리네임 충돌 | USD 우선, 충돌 원시 컬럼 선제 제거. USD 변형 없이 원시만 오면 원시 컬럼을 버리고 경고한다 (`normalize_columns`) |
| `close`/`closeadj` | 동일 | `closeadj` 우선. `closeadj` 없이 `close` 만 오면 버리고 경고한다 |

## 4. 구독 티어 실측

**현재 구독 (2026-08 기준): Bundle · 풀 히스토리.** 실적재 결과는 20,931종목 /
1997~2026 / 폐지 종목 포함이며, 생존편향은 해소됐다. 아래는 그 전 무료 티어의
실측 기록으로, **왜 유료 전환이 필요했는지의 근거**로 남긴다.

### 4.1 무료 티어의 정체 (역사 기록)

| 항목 | 결과 |
|---|---|
| 유니버스 | **S&P 500 현재 구성종목 500개** (다우 30 아님) |
| 비회원 종목 | PLUG·RIOT·FUBO 등 → 0건 |
| 히스토리 | **5년** (2021-08~) |
| 과거 편출 종목 | ❌ `sp500` 테이블에 `action=current` 만 → **생존편향 존재** |

**가격은 두 축이다** (2026-08-11 공식 문서 확인). 데이터셋 축 —
Fundamentals $19 / Prices $9 / Investors $9 / **Bundle $29**. 히스토리 축 —
`years` 를 5 / 10 / full 로 선택하며 Bundle 기준 $30 / $49 / $69.
히스토리는 나중에 비례정산으로 업그레이드된다. 직판 문서 기준 펀더멘털
풀 히스토리는 **1998년~**, 유니버스는 "nearly 18,000 active and delisted".
티어 선택 근거는 `06-provider-review.md`, 필요 Sharpe 계산은 `05-math-spec.md` 참조.

**유니버스 권한 — 해결 (2026-08-11, 벤더 직접 확인)**

> "Yes, delisted tickers are included in our paid plans - this is an
> important feature for us." — Sharadar, Vince

유료 플랜은 폐지 종목을 포함한다. 무료 티어의 500종목 제한은 무료 티어에만
걸린 것이다. **따라서 Norgate 추가 구독은 불필요하다.**

**⚠️ 그런데 유료 전환이 우리 코드의 두 지점을 깨뜨린다** (2026-08-11 코드 검토):

1. `accessible_tickers()` 는 최근 4개 분기 SF1 으로 유니버스를 찾는다 →
   **폐지 종목이 원리적으로 안 잡힌다.** 이 목록으로 적재하면 폐지 종목을
   돈 주고 받아놓고 버린다. 전체 유니버스는 **TICKERS 벌크 CSV** 로 확정하고
   `--tickers` 로 명시해야 한다.
2. TICKERS 는 날짜 커서가 없어 단일 요청인데, 18,000종목은 페이지
   한도(10,000)를 넘는다 → 무필터 조회는 이제 `TruncatedDataError` 로
   즉시 실패한다 (조용히 잘리지 않는다).

## 4-1. 구독 첫날 실행 순서

풀 히스토리 Bundle 결제 직후, 위에서 아래로 그대로 실행한다.

```bash
export SHARADAR_API_KEY=...

# ① 벤더 계약 검증 — 전사(轉寫)된 가정이 실제 응답과 맞는지 먼저 본다
uv run python scripts/record_sharadar_fixtures.py
uv run pytest tests/factor/test_vendor_contract.py -q     # skip 이 사라져야 정상

# ② 유니버스 확정 — 폐지 종목이 여기서 들어온다.
#    TICKERS 벌크 CSV 를 받아 적재한다 (API 무필터 조회는 10,000 에서 잘린다).
opt-factor ingest --store us.duckdb --provider csv --kind tickers --csv tickers.csv

# ③ 본 적재 — 유니버스를 스토어에서 가져온다 (자동 탐색은 폐지 종목을 놓친다).
#    풀 히스토리는 티커당 행수가 5년의 5~6배라 청크를 줄인다.
opt-factor ingest --store us.duckdb --provider sharadar --universe store \
  --tables sf1,sep,daily,sf3,sf2,sp500 --chunk 1
#    sp500 은 기본 유니버스(`universe.index_membership: "sp500"`)가 쓴다. SPY 는 SEP 에 없으니
#    `scripts/ensure_benchmark.py` 로 넣는다.

# ④ 수치 검증 — 아래 SQL 로 절단 여부를 확인한다 (status 만으로는 부족)
opt-factor status --store us.duckdb

# ⑤ 공식 성과
opt-factor optimize --store us.duckdb \
  --config configs/strategy.json --space configs/space.json
```

`configs/strategy.json` 과 `configs/space.json` 은 즉시 실행 가능한 기본값이며
`tests/factor/test_shipped_configs.py` 가 코드와의 정합을 지킨다. 구독 데이터셋이
늘면 `subscribed` 를 갱신한다 — 미구독 팩터는 자동 제외된다.

**②가 핵심이다.** `--universe store` 없이 돌리면 `accessible_tickers()` 자동
탐색이 최근 분기 재무가 있는 종목만 찾아, 돈 주고 받은 폐지 종목을 그대로 버린다.

## 5. 운영 절차

```bash
export SHARADAR_API_KEY=...        # 직판 (기본)
# 또는 NASDAQ_DATA_LINK_API_KEY + --api ndl 로 폴백 (직판 키가 비었을 때만 쓴다)
# 키는 `settings.Settings.from_env()` 만 읽고, repr·예외 메시지에는 `**********` 로 가려진다

# 전체 적재 — TICKERS 벌크를 먼저 넣고 그 목록으로 받는다. `--universe store` 가 없으면 자동
# 탐색(accessible_tickers)이 살아 있는 종목만 찾아 생존편향 스토어가 된다.
opt-factor ingest --store us.duckdb --provider csv --kind tickers --csv tickers.csv
opt-factor ingest --store us.duckdb --provider sharadar --universe store \
  --tables sf1,sep,daily,sf3,sf2,sp500

# 키 없는 무료 경로 — SEC 재무 + Yahoo 가격, 생존편향 스토어 (§6.4)
opt-factor ingest --store sec.duckdb --provider sec --fsds-dir ~/data/sec_fsds --download

# 특정 종목만 (파일럿)
opt-factor ingest --store us.duckdb --provider sharadar --tables sf1,sep \
  --tickers AAPL,MSFT,NVDA

# 일간 증분 (cron)
opt-factor ingest --store us.duckdb --provider sharadar --tables sf1,sep,daily,sp500 \
  --since $(date -d '-14 day' +%F)   # 분할 판정에 겹침 5거래일이 필요하다

# 상태 · 검증 · 백테스트 · 리포트 · 공식 성과
opt-factor status   --store us.duckdb
opt-factor validate --store us.duckdb --config strategy.json
opt-factor backtest --store us.duckdb --config strategy.json      # 참고용
opt-factor report   --store us.duckdb --config strategy.json --out tearsheet.html
opt-factor optimize --store us.duckdb --config strategy.json --space space.json  # 공식
```

### 적재 후 반드시 확인할 것

절단 버그가 전부 "성공" 보고와 함께 조용히 발생했다. `status` 만으로는 부족하다:

```sql
-- 종목당 거래일 수가 기대치(연 252일 × 년수)에 맞는가
SELECT COUNT(*)/COUNT(DISTINCT ticker) FROM prices;
-- 시총 결측이 아래 정상값 근처인가 (DAILY 병합 확인. 0 은 정상이 아니다)
SELECT COUNT(*) FROM prices WHERE mcap IS NULL;
-- 종목당 분기 수가 기대치(4 × 년수)에 맞는가
SELECT COUNT(*)/COUNT(DISTINCT ticker) FROM fundamentals;
```

**풀 히스토리 번들 기준 정상값** (2026-08-15 실측):

| 검사 | 값 |
|---|---|
| `prices` 종목 수 | 20,931 |
| `prices` 행 수 | 46,308,506 (재구축 직전. 재구축 뒤는 §1 의 45,663,897) |
| 날짜 범위 | 1997-12-31 ~ 최근 거래일 |
| `fundamentals` 종목 수 | 17,040 (종목당 38.4분기) |
| `prices.mcap` 결측 — 전체 | 13.5% |
| `prices.mcap` 결측 — 보통주 | 6.2% |

> **`mcap` 결측 0 을 기대하면 안 된다.** DAILY 는 우선주·워런트·2종 주식에
> 시총을 주지 않는다(각 100% 결측). 연도별로도 고르지 않다 — 1998년 92%,
> 2013년 3.1%, 2022년 25%. DAILY 커버리지가 SEP 보다 늦게 시작하고, 시총이
> 없는 종류의 상장 비중이 시기마다 다르기 때문이다.
>
> 시총이 없으면 유니버스 밴드 필터에서 조용히 탈락한다. 그래서 이 숫자는
> "0 인가"가 아니라 **"평소와 같은가"** 로 본다. 갑자기 오르면 벤더 커버리지가
> 아니라 DAILY 병합 실패를 의심한다.

(파일럿용 S&P500 5년 스토어 기준값: 종목당 1,237거래일 / mcap 결측 0 / 19.8분기.)

## 6. 무료 경로 스파이크 — SEC EDGAR Financial Statement Data Sets (2026-12-20 실측)

이슈 #98 P2(결정 D1)의 "코드 전 실측"이다. 프로바이더 코드보다 먼저 이 숫자를 커밋한다(§4).
벤더 데이터는 커밋하지 않는다 — 아래는 우리가 잰 비율·건수뿐이다.

### 6.1 방법

- **원본**: `https://www.sec.gov/files/dera/data/financial-statement-data-sets/<YYYY>q<N>.zip`
  2009q1~2026q3 71개(5.4 GB, 2009q1 은 빈 파일(행 0), 2026q4 는 아직 없음 → 404). SEC fair-access 에 맞춰 요청 사이 1초,
  개인 정보 없는 설명형 User-Agent(`opt-factor-research/0.1 (+https://www.sec.gov/os/accessing-edgar-data)`).
  User-Agent 를 빼거나 너무 일반적인 값을 주면 **HTTP 403 "Request Rate Threshold Exceeded"** 가
  HTML 로 온다(상태 코드를 보지 않으면 HTML 을 zip 으로 저장한다).
- **필터**: `sub.txt` 에서 `form` ∈ {10-K, 10-Q, 10-KT, 10-QT}(원본 공시 389,451건, 정정 10-K/A·10-Q/A
  17,341건은 버린다). `num.txt` 에서 `segments`·`coreg` 가 빈 행(연결 기준 총계), `uom` USD/shares,
  `ddate` = 그 공시의 `period`(그 공시 자신의 기간 값 — 비교 기간으로 다시 실린 값은 쓰지 않는다).
- **최초 공시 우선**: (cik, period) 마다 `filed`·`accepted` 가 가장 이른 원본 하나(389,239건). 공시일은
  `sub.filed` 다.
- **이산 분기**: 손익은 대개 3개월 값(`qtrs=1`)이 직접 있다. 현금흐름표는 누적(YTD)만 실린다 —
  Q2 = YTD6 − YTD3, Q4 = FY − YTD9 처럼 직전 분기 공시의 누적값을 뺀다. 매출 279,473건 중 직접 값
  235,359건, 차감으로만 얻은 값 44,114건 / 영업현금흐름 361,634건 중 차감으로만 얻은 값 263,712건(73%).
  두 공시 모두 그 분기의 공시일 이전에 공개됐으므로 PIT 를 깨지 않는다.
- **calendardate**: `period` 에서 가장 가까운 달력 분기말(Sharadar 규약 — NKE 11-30 → 12-31).
- **태그 우선순위**(앞에 있는 것부터): revenue = `Revenues` → `RevenueFromContractWithCustomerExcludingAssessedTax`
  → `SalesRevenueNet` → `…IncludingAssessedTax` → `SalesRevenueGoodsNet` → `SalesRevenueServicesNet`;
  gp = `GrossProfit`, 없으면 revenue − cor(`CostOfRevenue` → `CostOfGoodsAndServicesSold` → `CostOfGoodsSold`
  → `CostOfServices`); intangibles = `IntangibleAssetsNetIncludingGoodwill`, 없으면 `Goodwill` +
  `IntangibleAssetsNetExcludingGoodwill`(→ `FiniteLivedIntangibleAssetsNet`); ncfo =
  `NetCashProvidedByUsedInOperatingActivities`(→ `…ContinuingOperations`); capex =
  `PaymentsToAcquirePropertyPlantAndEquipment`(→ `PaymentsToAcquireProductiveAssets`, SEC 는 양수,
  Sharadar 는 음수); fcf = ncfo − capex; shares = `dei:EntityCommonStockSharesOutstanding`(표지 날짜) →
  `CommonStockSharesOutstanding`.
- **Sharadar 대조**: 스토어 `~/data/us_micro.local.duckdb`(2026-09-10 까지) `tickers.secfilings` 의 CIK 로
  `Domestic Common Stock*` 종목을 잇고, (cik, calendardate) 로 ARQ 와 붙였다. Sharadar ARQ 2009-06-30 이후
  319,086행. "일치" = |SEC − Sharadar| ≤ 1% × max(|Sharadar|, 1).
- **가격**: Sharadar 에서 폐지된 `Domestic Common Stock*` 무작위 60종목(마지막 거래일 2010~2025) + 잘 알려진
  폐지 15종목을 골라, 마지막 거래일 전 90일을 무료 소스에서 조회하고 Sharadar 미수정 종가와 2% 안에서
  맞는 날의 비율을 쟀다. 티커 끝의 재사용 숫자(`RA2`)는 떼고 조회했다.

### 6.2 결과

**PIT** — 통과.

| 항목 | 값 |
|---|---|
| `filed ≥ period` | 99.996% (389,188행 중 위반 14행 — `drop_pit_violations` 1% 한도 안) |
| 공시일 − 결산일 (5% / 50% / 95%) | 28 / 43 / 95일 |
| SEC `filed` = Sharadar `datekey` (같은 날) | 99.39% (±3일 99.60%, SEC 가 늦음 0.40%, 빠름 0.21%) |

**히스토리** — 2009 년부터는 **안 된다.** XBRL 의무화가 단계적이었다(대형 가속 공시자 2009-06,
나머지 대형 2010-06, 소형 보고 기업 2011-06). Sharadar ARQ 행 중 SEC 원본과 붙은 비율:

| 연도 | 2009 | 2010 | 2011 | 2012 | 2015 | 2019 | 2022 | 2025 |
|---|---|---|---|---|---|---|---|---|
| 붙은 비율 | 8.2% | 22.8% | 74.0% | 92.1% | 94.7% | 94.5% | 96.6% | 97.1% |
| 그중 폐지 종목 | 4.2% | 15.8% | 71.6% | 92.3% | 95.7% | 94.9% | 97.9% | 99.5% |

실사용 가능한 시작은 **2011Q3**, 폭이 Sharadar 와 비슷해지는 것은 **2012** 다. 폐지 종목도 공시가
남는다 — 2010 년 이후 재무가 있는 Sharadar 폐지 보통주 5,007종목 중 4,630종목(92.5%)이 SEC 원본
공시를 가진다.

**필드 커버리지·일치율** (2012~2026, Sharadar 값이 있는 행 기준. 비금융 = Sharadar 섹터가
Financial Services·Real Estate 가 아님 — E안은 금융을 뺀다)

| 필드 | 커버리지 (비금융) | 커버리지 (금융) | 일치 ≤1% | 일치 ≤5% |
|---|---|---|---|---|
| assets | 99.6% | 99.5% | 99.55% | 99.63% |
| revenue | 85.9% | 50.0% | 97.41% | 97.97% |
| gp (`GrossProfit` 또는 revenue − cor) | 63.8% | 8.7% | 92.56% | 93.44% |
| gp, 위가 없으면 revenue (Sharadar 식 대체) | 86.4% | 50.1% | 74.8% | — |
| intangibles (태그 없으면 0) | 99.7% | 99.5% | 88.8% | — |
| ncfo | 97.7% | — | 98.75% | 98.94% |
| capex | 81.2% | — | 71.78% | 78.14% |
| fcf (capex 없으면 0) | 94.6% | — | 71.8% | — |

- revenue 가 빈 비금융 28,020행의 **72%는 Sharadar 도 매출 0** 이다(임상 단계 바이오 등). 매출 0 을 맞은
  것으로 치면 커버리지는 96.1%. 매출이 없는 공시에 0 을 채우지는 않는다 — 태그 누락과 구별할 수 없다.
- gp 의 빈칸은 매출원가를 따로 적지 않는 기업이다. Sharadar 는 그때 gp = revenue 로 채우는 것으로 보인다
  (SEC 에 gp 가 없고 Sharadar 에 있는 행의 50.5%가 gp = revenue). 그 대체를 따라 하면 커버리지는 오르지만
  아래처럼 GP_A 순위 일치가 무너진다.
- capex 는 Sharadar 정의(유형 + 무형 취득, 처분 차감으로 보임)와 태그가 달라 일치율이 가장 낮다.

**팩터 순위 일치** — 분기별 횡단면 Spearman 의 중앙값(최솟값), 2012~2026 58분기, 비금융, 분기당 100종목 이상

| 팩터 (E안 SF1 4개) | Spearman |
|---|---|
| GP_A — gp 엄격(대체 없음) | **0.974** (0.938) |
| GP_A — gp 없으면 revenue 대체 | 0.837 (0.800) |
| IT_TURNOVER (revenue / intangibles) | 0.973 (0.949) |
| FCF / assets (PFCR 의 재무 쪽) | 0.962 (0.919) |
| REVENUE_GROWTH_YOY | 0.992 (0.961) |

E안 재무 입력 5개(gp·assets·revenue·intangibles·fcf)가 모두 있는 비율 — Sharadar 에 다섯 개가 다 있고
매출 ≠ 0 인 비금융 행 기준: gp 엄격 **68.4%**, gp 대체 91.7%.

**티커 매핑** — `sub.txt` 에는 티커가 없다(CIK 만). 무료 매핑 두 가지를 Sharadar 티커와 대조:

| 방법 | 상장 중 (4,658) | 폐지 (5,836) |
|---|---|---|
| `https://www.sec.gov/files/company_tickers.json` (현재 상장사만) | 95.7% | 2.9% |
| XBRL 인스턴스 파일명 접두어(`aapl-20090926.xml` → AAPL) | 62.7% | 53.9% |

**가격(폐지 종목)** — 통과 못 함. 생존편향이 남는다.

| 소스 | 결과 |
|---|---|
| Yahoo chart API (`query1.finance.yahoo.com/v8/finance/chart`, 키 없음) | 무작위 폐지 60종목 중 **4종목(6.7%)** 만 Sharadar 와 맞는 가격. 404 가 대부분, 2종목은 같은 티커의 다른 회사(일치 0%·1.6%). 잘 알려진 폐지 15종목(TWTR·CELG·ATVI·XLNX·SIVB·BBBY·SHLD·WFM·LNKD …) 중 FRCB 1종목만. 상장 중 종목은 정상 |
| Stooq CSV (`stooq.com/q/d/l/`) | 자바스크립트 브라우저 확인 페이지가 와서 프로그램으로 받을 수 없다 |
| Tiingo·Alpha Vantage | 무료지만 키 등록이 필요해 이 스파이크에서 재지 않았다 (Tiingo 는 폐지 종목을 준다고 문서화돼 있다 — 미확인) |

### 6.3 판정

| 기준 | 결과 | 판정 |
|---|---|---|
| PIT: `filed ≥ period` ≥ 99%, 공시일이 Sharadar 와 같은 날 ≥ 95% | 99.996% · 99.39% | 통과 |
| E안 재무 팩터 순위 일치 중앙값 ≥ 0.9 | 0.962~0.992 (gp 엄격) | 통과 |
| E안 재무 입력 커버리지 ≥ 80% (비금융) | 필드별 86~99.7%, 다섯 개 동시 68.4% (gp 엄격) | 부분 — gp 가 병목 |
| 2009 년부터 | 2011Q3 부터 | 실패 (원본의 구조적 한계) |
| 무료 가격 소스가 폐지 종목을 준다 | Yahoo 6.7% | 실패 → `survivorship_biased=true` |

> 계획·이슈에 숫자 기준이 없어서 이 기준은 **결과를 본 뒤** 정했다 — 사후 기준이라는 점을 감안해 읽는다.

**결론: 재무는 무료 경로로 쓸 만하고, 가격은 생존편향을 안고 간다.** D1 은 생존편향이 남는 조합도 경고를
단 채로 허용했으므로 `--provider sec` 를 구현한다. 구현이 지킬 것:

1. gp 는 엄격 규칙(`GrossProfit` 또는 revenue − cor)만 쓴다 — 대체하면 커버리지는 오르지만 틀린 값이
   조용히 들어온다(GP_A 일치 0.974 → 0.837). 비워 두면 결측이 드러난다(§1).
2. 스토어 메타데이터에 `survivorship_biased=true`·`fundamentals_start=2011-07-01` 을 남기고, 모든 리포트와
   `optimize` 출력에 경고를 찍는다.
3. 이 경로로 잰 성과는 Sharadar 성과(README·`07-experiment-log` §5.8)와 비교하지 않는다 — 시작 연도와
   생존편향이 다르다.
4. 비용 가정은 정가 그대로다(§1).

### 6.4 `--provider sec` 사용과 구현 실측 (2026-12-20)

```bash
# 새 스토어에만 적재한다 — 다른 출처가 든 스토어는 거부한다. 재무 적재는 RSS ~10.6GB 라 상한 안에서(§6)
systemd-run --user --scope -p MemoryMax=20G -p MemorySwapMax=0 -- \
  uv run opt-factor ingest --store ~/data/sec.duckdb --provider sec \
    --fsds-dir ~/data/sec_fsds --download          # FSDS 71개 zip(5.4GB) + 재무 + 티커 + Yahoo 가격 + SPY
uv run opt-factor status --store ~/data/sec.duckdb  # survivorship_biased=true 와 경고가 보인다
```

- 적재가 스토어 메타에 `data_source=sec`·`survivorship_biased=true`·`fundamentals_start=2011-07-01` 을 남기고,
  `report`·`optimize`·`status` 가 생존편향 경고를 찍는다. 비용 가정은 정가 그대로다.
- **재무 전량 적재**(2009q1~2026q3, `--tables sf1,tickers`): 6분 17초, 최대 RSS 10.6GB. 208,239행 ·
  5,265종목 · 2009-03-31~2026-09-30. PIT 위반 2행 제외(PW·SDCH, 누적 0.001%).
  **티커가 없는 CIK 9,836개(180,861행, 전체의 46%)가 빠진다** — `company_tickers.json` 은 현재 상장사만
  싣기 때문이다. 연도별 행 수: 2012 9,138 · 2016 11,037 · 2020 13,736 · 2025 18,848. 생존편향은 가격만이
  아니라 **유니버스 자체**에 있다.
- 원본 대조(2023~2024, AAPL·MSFT·NKE·JNJ 20분기): revenue·gp·intangibles·fcf·datekey 가 Sharadar 와
  같다. 예외 하나 — JNJ 2023Q4 매출 21.4B vs Sharadar 13.5B(Kenvue 분리로 FY 값이 재분류돼 FY − YTD9 가
  어긋난다). 시총(`closeunadj` × 공시된 최신 발행주식수 × 그 기준일 뒤의 분할 비율)은 AAPL·NKE 2024-03 첫 주에 Sharadar 와 0.1~0.2% 안.
  NKE 처럼 주식 클래스가 여럿이면 발행주식수가 클래스별로만 실려 클래스 합을 쓴다.
- 섹터는 SIC 근사다: Sharadar 보통주 17,007종목 중 섹터 일치 80.0%, **금융(Financial Services·Real Estate)
  여부 일치 98.5%**(SPAC SIC 6770 은 Sharadar 처럼 Industrials, REIT 6798 은 Real Estate).
- 가격 파일럿(무작위 120종목 + SPY, 2011~): 458,311행, 가격 없는 종목 1개. E안 설정(10종목)으로 `report`
  가 끝까지 돌고(SEC 스토어에는 `sp500` 테이블이 없다 — 지금은 `index_membership: null` 이 필요하다) HTML 에 경고가 들어간다. `ebit` 을 주지 않아 Altman Z 부실 필터는 경고와 함께 생략된다
  (Sharadar 의 ebit 정의를 SEC 태그로 재현하는 실측을 아직 안 했다 — 추측해서 채우지 않는다, §4).
- Yahoo chart API 는 비공식이다 — 형식이 예고 없이 바뀔 수 있고, 개인 연구 용도로만 쓴다.
