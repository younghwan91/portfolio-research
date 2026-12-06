# `src/opt_portfolio/taa/data.py` — 심층 코드 리뷰·데이터 흐름 명세

기준 커밋 `5825a3d`(브랜치 `docs/deep-file-reviews`). 코드는 실행하지 않고 읽기만으로 검토했다. 감사 ID 는
`AUDIT_MASTER.md`(2026-12-06)의 절 번호다.

## 1. 역할과 위치

- **서브시스템:** TAA. Sharadar 펀드 벌크(SFP, `funds.csv.zip`)에서 요청한 ETF 의 일별 `closeadj` 패널을 만든다.
  TAA 의 유일한 데이터 입구다.
- **이 모듈을 import 하는 곳:**
  - `src/opt_portfolio/taa/__init__.py` — `load_prices` 를 재수출(`__all__`)
  - `scripts/run_taa.py` — `load_prices(tickers)` 로 18개 ETF 패널을 만든다
  - `tests/taa/test_data.py`
- **이 모듈이 import 하는 것:** 표준 라이브러리 `csv`·`io`·`zipfile`·`pathlib.Path`, `pandas`.
- **격리 규칙:** 준수한다. 팩터 엔진의 `PITStore`·`sharadar.py` 를 쓰지 않고 벌크 zip 을 직접 읽는다. 원본이 같아
  "두 서브시스템의 성과가 비교 가능"하다는 모듈 docstring 의 주장은 원본 파일이 같다는 뜻이지 같은 적재 코드를
  쓴다는 뜻이 아니다.

## 2. 공개 API

| 심볼 | 종류 | 시그니처 | 계약 |
|---|---|---|---|
| `DEFAULT_ZIP` | 모듈 상수 | `Path.home() / "data/sharadar/raw/funds.csv.zip"` | import 시점에 한 번 정해진다 |
| `PRICE_COLUMN` | 모듈 상수 | `"closeadj"` | 배당조정 종가. 바꾸면 채권 ETF 수익이 뒤집힌다(TLT 실측: close −8.6% vs closeadj +48.7%) |
| `load_prices` | 함수 | `(tickers: list[str], zip_path: Optional[Path] = None) -> DataFrame` (소스 표기는 PEP 604 합집합) | 반환: 인덱스 = 거래일(오름차순 `DatetimeIndex`), 컬럼 = 요청 티커(알파벳순), 값 = `closeadj`. 주기 일별, 단위 달러(조정). 요청 티커가 하나라도 없으면 `ValueError`, 파일이 없으면 `FileNotFoundError` |

## 3. 데이터 흐름

```text
funds.csv.zip ─ zip 안 *.csv 정확히 1개(아니면 ValueError)
  │ csv.DictReader(TextIOWrapper(utf-8))  — 행마다 dict 생성, 전체 스캔
  │ row["ticker"] ∉ wanted → 건너뜀
  │ row["closeadj"] == "" → 건너뜀                      ← 행 탈락, 개수 집계·로그 없음
  │ rows.append((ticker, date 문자열, float(closeadj)))
  ▼
rows 가 비면 ValueError
  ▼
DataFrame(ticker, date, px).pivot(index=date, columns=ticker, values=px)   ← (ticker,date) 중복이면 ValueError
  │ index → DatetimeIndex, sort_index
  ▼
요청 티커 중 열이 없는 것 → ValueError
  ▼
panel[sorted(wanted)]  (상장 전·공백일은 NaN, 날짜는 18종목 날짜의 합집합)
```

- 기간 필터가 없다 — 벌크 전 구간을 싣는다. TAA 는 18종목 × 약 7,200일이라 결과 패널은 작다(≈1MB).
- **행이 줄어드는 곳:** 요청 외 티커(의도), `closeadj` 빈 문자열(로그 없음). 그 밖의 결측은 피벗 후 NaN 으로 남고,
  하류(`taa/signals.py::to_monthly` 의 `.last()`)가 월말 결측을 직전 값으로 덮는다.
- 적재 후 확인(규칙 §2): 이 함수는 티커별 행 수·첫/마지막 날짜를 내지 않는다. `scripts/run_taa.py` 가 전체 패널의
  종목 수와 시작·끝 날짜만 출력한다.

## 4. 심층 리뷰

### 4.1 `DEFAULT_ZIP`·`PRICE_COLUMN`

- `DEFAULT_ZIP` 은 import 시점의 `Path.home()` 으로 고정된다. 테스트는 `zip_path` 를 직접 넘기므로 문제없다.
  `HOME` 이 다른 계정(예: airflow)에서 import 되면 그 계정의 홈을 본다 — CLAUDE.md 의 데이터 환경(원본은 uid 50000
  소유)과 무관하게 벌크 zip 은 사용자 홈 아래에 있다.
- `PRICE_COLUMN` 주석의 실측 수치(TLT 2010-01-04 close 89.81 / closeadj 55.163)는 이 레포의 규칙 §4("벤더 데이터
  함정 — 실측을 남긴다")를 따른 것이다.

### 4.2 `load_prices`

단계별 동작:

1. `path = zip_path or DEFAULT_ZIP`; 없으면 `FileNotFoundError`.
2. `wanted = set(tickers)` — 중복 티커는 합쳐진다. 빈 목록이면 모든 행을 건너뛰고 `rows` 가 비어 `ValueError`
   ("아무 행도 못 찾았다") — 메시지가 원인(빈 요청)을 가리키지 않지만 시끄럽게 실패한다.
3. zip 안 `.csv` 가 정확히 하나인지 검사한다(양호 — 다른 파일을 조용히 고르지 않는다).
4. `csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8"))` 로 **모든 행을 Python 에서 스캔**한다.
   - 헤더에 `ticker`·`date`·`closeadj` 가 없으면 `KeyError`(시끄럽다). UTF-8 BOM 이 있으면 첫 헤더가
     `"﻿ticker"` 가 되어 역시 `KeyError` 다(`utf-8-sig` 가 아님).
   - 펀드 벌크는 303MB(압축)다. 행마다 dict 를 만들고 문자열 비교를 하므로 분 단위로 추정된다(B IO-1).
     주석은 "ETF 수십 종목에는 무해"라고 하지만, 비용은 요청 종목 수가 아니라 **벌크 전체 행 수**에 비례한다.
     주석의 전제가 틀렸다.
5. `raw == ""` 이면 `continue`. 빈 `closeadj` 행의 개수를 세지도 로그하지도 않는다(규칙 §1 — 요청보다 적게 받은
   경우). 그 날은 피벗 후 NaN 이 되고, 월말이 아닌 한 하류에서 보이지 않는다.
6. `float(raw)` — `"nan"`·`"inf"` 문자열도 통과한다. 0 이나 음수 가격 검사도 없다. 0 이 들어오면 하류
   `pct_change` 가 `inf` 를 만든다.
7. `frame.pivot(index="date", columns="ticker", values="px")` — (ticker, date) 중복이 있으면 pandas 가
   `ValueError("Index contains duplicate entries…")` 를 낸다. 시끄럽지만 어느 티커·날짜인지 알려 주지 않는다.
   SFP 벌크에 정정 행(`lastupdated` 가 다른 같은 날짜 행)이 섞이면 이 경로로 실패한다.
8. `panel.index = pd.DatetimeIndex(panel.index)` — 날짜 문자열을 파싱한다. 형식 검증은 pandas 에 맡긴다.
9. 누락 티커 검사 → `ValueError`(양호, docstring 의 계약 그대로).
10. `panel[sorted(wanted)]` — 열 순서를 알파벳순으로 고정한다.

복잡도: 시간 O(R) (R = 벌크 전체 행 수, 수천만), 메모리 O(r) (r = 일치 행 수, ≈13만). 스트리밍이라 메모리는 작다.

### 4.3 모듈 docstring 의 주장 검증

- "구독을 종료해도 남는다" — 맞다. 벌크 zip 은 로컬 파일이다(Sharadar 2026-09-14 해지 후에도 사용 가능).
- "팩터 엔진과 원본이 같다" — 원본 벤더는 같다. 하지만 팩터 엔진은 SEP(주식) 테이블을 `PITStore` 로 싣고, TAA 는
  SFP(펀드) 벌크를 직접 읽는다. 같은 파일이 아니다. SPY 는 팩터 엔진에서 `scripts/ensure_benchmark.py` 로 같은
  `funds.csv.zip` 에서 싣는다 — 이 점에서만 원본이 실제로 같다.

## 5. 발견 사항

| 심각도 | 위치 | 내용 | AUDIT_MASTER ID |
|---|---|---|---|
| Medium | `taa/data.py::load_prices` | 303MB 벌크를 `csv.DictReader` 로 행마다 dict 를 만들며 스캔한다. 주석의 "ETF 수십 종목에는 무해"는 비용이 벌크 행 수에 비례한다는 점을 놓친다 | B IO-1 |
| Low | `taa/data.py::load_prices` | 빈 `closeadj` 행을 세지 않고 건너뛴다. 티커별 행 수·기간도 내지 않는다. 요청보다 적게 받은 사실이 드러나지 않는다(규칙 §1·§2) | 신규-1 |
| Low | `taa/data.py::load_prices` | (ticker, date) 중복 시 pandas 의 일반 `ValueError` 로 죽는다. 중복 정책(최신 `lastupdated` 우선 등)과 위치를 알리는 메시지가 없다 | 신규-2 |
| Low | `taa/data.py::load_prices` | 가격 값 검증이 없다(0·음수·`inf` 문자열). 0 이 들어오면 하류 수익률이 `inf` 가 된다 | 신규-3 |
| Low | `taa/data.py::load_prices` | 인코딩이 `utf-8` 이라 BOM 이 있는 CSV 에서 `KeyError: 'ticker'` 로 실패한다. 시끄럽지만 원인이 안 보인다 | 신규-4 |

Critical·High 신규는 없다.

## 6. 테스트 커버리지

- `tests/taa/test_data.py::TestLoadPrices` — `closeadj` 사용(close 아님), 요청 티커만 필터, 누락 티커 예외,
  정렬된 `DatetimeIndex`. 임시 zip 을 만들어 네트워크·실데이터 없이 돈다.
- 빈틈: 빈 `closeadj` 행 처리, (ticker, date) 중복, zip 안 CSV 0개·2개, 빈 `tickers`, BOM, 비정상 가격 값 — 모두 테스트가
  없다.
