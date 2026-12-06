"""
벤더 API 한도와 HTTP 정책 — 실측으로 정한 숫자의 단일 정의.

Sharadar·FMP 어댑터가 같은 숫자(페이지 행수 10,000, 타임아웃 (10, 60),
재시도 5회)를 각자 리터럴로 들고 있으면 한쪽만 바뀌어도 아무도 모른다.
특히 페이지 한도는 절단 판정(`CLAUDE.md` §1 — 한도에 닿은 응답은 절단 의심)의
기준이라, 요청에 쓰는 값과 판정에 쓰는 값이 같은 이름이어야 한다.

수치의 근거(실측 날짜·벤더 오류 메시지)는 `docs/factor-system/04-data-contract.md`.
재시도 대상·영구 오류를 가르는 예외 클래스는 두 어댑터가 함께 쓰도록
`factor/data/provider.py` 에 있다.
"""

from __future__ import annotations

#: Sharadar 요청당 행 한도 (직판 `limit`·NDL `qopts.per_page` 최댓값).
#: 응답이 이만큼 차면 뒤가 더 있다고 본다 — 절단 판정의 기준.
SHARADAR_PAGE_LIMIT = 10_000

#: 요청당 티커 개수 상한 — **벤더 하드 리밋** (2026-08-11 실측).
#: 초과 시 400 {"error":"Too many tickers","description":"ticker accepts at most
#: 30 tickers per request"}. 청크 크기는 이 값을 절대 넘을 수 없다.
MAX_TICKERS_PER_REQUEST = 30

#: 한 쿼리의 직판 페이지 전진 상한 — 무한 루프 방지. 닿으면 절단으로 본다.
MAX_PAGES_PER_QUERY = 500

#: 한 쿼리의 NDL 커서 페이지 상한 — 커서가 끝없이 이어지는 경우의 마지막 방어선이다
#: (반복 커서는 따로 바로 잡는다). 직판과 달리 NDL 폴백은 무필터 전량 조회를 허용하므로
#: 크게 잡는다: SEP 풀 히스토리(약 2만 종목 × 30년)가 약 6,000 페이지다. 닿으면 절단으로 본다.
MAX_NDL_PAGES_PER_QUERY = 50_000

#: NDL 요청의 `ticker` 파라미터 최대 길이(쉼표 포함 문자 수). NDL 은 티커 목록을 쿼리 값
#: 하나로 받으므로 유니버스 전체를 넣으면 URL 길이 상한(서버·프록시가 보통 8KB 안팎)을
#: 넘는다. 벤더 수치가 아니라 클라이언트 쪽의 보수적 상한이다 (리뷰 SH-14).
NDL_TICKER_PARAM_MAX_CHARS = 2_000

#: `requests.get` 타임아웃 (연결 초, 읽기 초).
HTTP_TIMEOUT_S: tuple[float, float] = (10, 60)

#: 일시 오류(HTTP 429·5xx·연결 오류·잘린 본문)의 최대 시도 횟수 (첫 시도 포함).
RETRY_MAX_ATTEMPTS = 5

#: 재시도 지수 백오프 배수 (`tenacity.wait_exponential(multiplier=...)`).
RETRY_BACKOFF_MULTIPLIER = 2

#: 재시도 간격 상한 (초).
RETRY_BACKOFF_MAX_S = 60
