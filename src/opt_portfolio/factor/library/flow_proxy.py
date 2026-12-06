"""
수급 팩터의 미국식 프록시 (5개)

요청하신 개인/기관/외인 순매수강도는 **KRX 투자자별 매매동향 전용 데이터**로,
미국 시장에는 존재하지 않는다. 미국은 투자자 유형별 일별 거래대금을 공시하지
않으며, 대신 공개되는 것은 다음 세 가지다:

| 공시 | 주체 | 주기 | 지연 |
|---|---|---|---|
| 13F | 운용자산 $100M 이상 기관 | 분기 | **45일** |
| Form 4 | 내부자(임원·이사·5% 이상 주주) | 수시 | 2영업일 |
| Short Interest | 브로커 집계 (FINRA) | 격주 | 약 8일 |

퀀트 관점:
- **13F 의 45일 지연이 결정적이다.** KRX 일별 수급은 익일 반영이지만 13F 는
  분기말 후 45일이라, 신호가 이미 가격에 반영된 뒤에 도착한다.
  KRX 일별 수급과 같은 팩터로 취급하면 안 된다.
- 카테고리 `flow_proxy` 는 **메타데이터일 뿐 가중에 영향을 주지 않는다.** 합성 스코어
  (`FactorPipeline.scores` → `composite_score`)는 팩터 단위 균등(또는 지정) 가중이라,
  이 카테고리 팩터를 여럿 고르면 그만큼 비중이 커진다. 카테고리 단위로 묶어 가중하는
  경로는 없다 — 비중은 전략 설정의 팩터 선택·`factor_weights` 로 정한다(리뷰 FP-3).
- 외인순매수강도에는 직접 대응물이 없다. 미국은 자국 시장이라 '외국인'이
  의미 있는 투자자 분류가 아니다. 역방향 수급 신호인 공매도 잔고 변화로
  대체하되, **같은 것이라고 주장하지 않는다.**

정의와 스펙(`01-factor-spec.md` §4.5)의 차이 — 코드 정의를 기준으로 둔다(리뷰 FP-2):
- `INST_HOLD_CHG` 는 13F 보유**주식수**가 아니라 보유**비중**(보유주식수 ÷ 발행주식수)의
  QoQ 변화율이다. 증자·자사주 소각처럼 발행주식수가 바뀌어 생기는 보유주식수 변화를 걸러낸다.
  퍼센트포인트 변화가 아니라 상대 변화라 저보유 종목의 작은 변화가 크게 잡힌다.
- `INSIDER_NET_BUY` 의 창은 90일이 아니라 **최근 4분기**다. SF2 는 스토어에 분기 합계로만
  저장되어(`sharadar._aggregate_insiders`) 분기 경계와 어긋나는 90일 창을 만들 수 없다.
  분모는 유통주식수가 아니라 기본 발행주식수(`sharesbas`) — 스키마에 유통주식수가 없다.
"""

from __future__ import annotations

from opt_portfolio.factor.dsl.expr import F
from opt_portfolio.factor.dsl.registry import factor
from opt_portfolio.factor.library._quarterly_ops import FillZeroAfterFirst

# ------------------------------------------------------- 기관 (13F, SF3)

INST_HOLD_CHG = factor(
    "INST_HOLD_CHG",
    (F.inst_shares / F.sharesbas).qoq(),
    category="flow_proxy",
    label="기관 보유비중 변화 (13F)",
    requires=("SF3", "SF1"),
    notes="기관순매수강도 대체. 보유비중(보유주식수/발행주식수)의 QoQ 변화율. "
    "분기말+45일 공시 지연 — datekey 기준 반영 필수",
)

INST_HOLDER_CHG = factor(
    "INST_HOLDER_CHG",
    F.inst_holders.qoq(),
    category="flow_proxy",
    label="13F 보고 기관 수 변화",
    requires=("SF3",),
    notes="신규 진입 기관 수. 보유량 변화와 상보적 — 소형주에서 더 유효",
)

# ------------------------------------------------------- 내부자 (Form 4, SF2)

#: SF2 분기 집계에는 거래가 있던 분기만 행이 있다. 그대로 `ttm()` 을 걸면 4분기 중 하나만
#: 비어도 NaN 이라 거래가 드문 종목 대부분이 빠졌다(리뷰 FP-1). 종목이 SF2 에 처음 잡힌
#: 뒤의 빈 분기는 "거래 없음 = 0" 으로 채운다. 채운 분기의 공시일은 분기말 + 3일(SF2 집계의
#: datekey 규약)과 `sharesbas`(SF1) 공시일 중 늦은 쪽이다.
INSIDER_NET_BUY = factor(
    "INSIDER_NET_BUY",
    FillZeroAfterFirst(F.insider_net_shares).ttm() / F.sharesbas,
    category="flow_proxy",
    label="내부자 순매수 강도",
    requires=("SF2", "SF1"),
    notes=(
        "개인순매수강도의 대체재이지만 성격이 다르다. KRX 개인 수급은 "
        "역방향 지표(개인이 사면 하락)로 쓰이는 반면, 내부자 매수는 "
        "정방향 신호다. 부호 방향을 IC 로 반드시 확인할 것."
    ),
)

# ------------------------------------------------------- 공매도 (FINRA / FMP)

SHORT_INT_CHG = factor(
    "SHORT_INT_CHG",
    -((F.short_interest / F.sharesbas).pct_change(21)),
    category="flow_proxy",
    label="공매도 잔고 변화 (역부호)",
    requires=("FMP", "SF1"),
    notes="외인순매수강도의 대체가 아니라 독립적인 역방향 수급 신호. "
    "부호를 반전해 '공매도 감소 = 긍정'으로 정렬",
)

# ------------------------------------------------------------------ 합성

INST_SHORT_COMBO = factor(
    "INST_SHORT_COMBO",
    (F.inst_shares / F.sharesbas).qoq().zscore()
    - (F.short_interest / F.sharesbas).pct_change(21).zscore(),
    category="flow_proxy",
    label="기관/공매도 합성 수급",
    requires=("SF3", "FMP", "SF1"),
    notes="기관/외인순매수강도 슬롯의 대체. 두 신호를 z-score 로 표준화 후 결합",
)
