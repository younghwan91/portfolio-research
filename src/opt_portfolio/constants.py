"""
시장 관례 상수 — 서브시스템이 함께 쓰는 숫자의 단일 정의.

팩터 엔진·TAA·기존 VAA 가 같은 뜻의 숫자(연 거래일 252, 1bp = 1/10,000 등)를
각자 리터럴로 적으면, 한쪽만 고쳤을 때 두 숫자가 조용히 어긋난다. 그래서 뜻이
있는 숫자는 여기 이름을 붙여 한 번만 정의한다.

이 모듈은 표준 라이브러리만 쓰고 패키지의 다른 모듈을 import 하지 않는다 —
격리 규칙(`CLAUDE.md`)상 어느 서브시스템이 import 해도 교차 의존이 생기지 않는다.

벤더 API 한도(페이지 행수·티커 수·타임아웃)는 팩터 엔진만의 것이라
`factor/data/limits.py` 에 둔다. 비밀값(API 키)은 `settings.py` 가 맡는다.
"""

from __future__ import annotations

#: 한 해의 거래일 수 — 일별 수익률의 연율화 계수이자 "1년" 룩백 길이.
TRADING_DAYS_PER_YEAR = 252

#: 한 달의 거래일 수 — 1개월 순방향 수익 기간·엠바고의 기본값.
TRADING_DAYS_PER_MONTH = 21

#: 한 해의 개월 수 — 월별 수익률의 연율화 계수.
MONTHS_PER_YEAR = 12

#: 1 (소수 비율) 에 해당하는 bp 수. `bps / BPS_PER_UNIT` 가 소수 비율이다.
BPS_PER_UNIT = 10_000.0

#: 연 무위험 이자율 (소수). 모든 Sharpe·DSR 은 이 값을 뺀 초과수익으로 잰다.
#: 미국 3개월 T-Bill 기준 (2025년). 바꾸면 게시된 Sharpe 가 전부 달라진다.
RISK_FREE_RATE = 0.05
