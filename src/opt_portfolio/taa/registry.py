"""사전 등록 9개 구성 — 이 목록이 곧 DSR 의 `n_trials` 다.

**늘리지 않는다.** 늘리면 DSR 에 정산되지 않는 탐색이 되고, 그것이 이 저장소가
이미 지고 있는 부채다 (`07-experiment-log.md` §6 — 124개를 훑어 고른 행위 자체가
정산되지 않았다).

개선안을 둘로 제한한 근거:
- 200일 이평 — 팩터 엔진에서 MDD −63.8% → −23.7%. 이 저장소 최대의 실측 개선
- 리밸런싱 트랜치 — timing luck 은 문서화된 약점이고, 분산을 줄이는 장치라
  수익을 좇는 파라미터가 아니다

카나리아 구성 변경·모멘텀 가중치 조정·보유 수 탐색은 근거가 없어 뺐다.

**시도 수에 패시브 기준선 2개(`spy`·`static_60_40`)도 들어간다.** 기준선은 탐색의
산물이 아니지만 사전등록 목록 그대로 `N_TRIALS = 9` 로 센다 — 기준선의 DSR 도
n=9 로 디플레이트된다. 빼면(n=7) 모든 DSR 이 올라가는 낙관 방향이라 그대로 둔다
(`docs/taa/01-results.md` §4-4).

변형(이평 오버레이·트랜치)은 이름 집합이 아니라 스펙 필드(`ma_overlay`·`n_tranches`)
에 둔다. 예전에는 `MA_OVERLAY`·`TRANCHE` 이름 집합과 `evaluate.py` 의 `if` 순서가
결합 규칙을 정해, 구성 9 가 구성 8 의 복제본이 되는 결함이 났다(`01-results.md`
§4-3). 두 집합은 이제 스펙에서 유도한 읽기 전용 요약이다.
"""

from __future__ import annotations

from .strategy import StrategySpec

#: 트랜치 구성의 슬리브 수.
_TRANCHES = 4

# BAA(Keller 2022) 원 논문의 VWO·VEA·BND 대신 같은 자산군의 EEM·EFA·AGG 를 쓴다
# (카나리아·공격군·방어군 모두). 벌크 실측 시작일(설계 문서 §2 커버리지 표)로
# EFA 2001-08-27·EEM 2003-04-14·AGG 2003-09-29 가 VWO 2005-03-10·BND 2007-04 보다
# 이르다(VEA 는 벌크에서 확인하지 않았다). 공통 구간은 어차피 BIL(2007-05-30)이
# 제약하므로 이 대체로 구간이 늘지는 않는다. 효과는 둘이다 — BAA 카나리아가 VAA
# 공격 유니버스와 같아졌고(`01-results.md` §2 예상 1 의 해석이 여기 기댄다), 논문
# 수치와 직접 비교할 수 없다.
_BAA_CANARY = ("SPY", "EFA", "EEM", "AGG")
_BAA_DEFENSIVE = ("TIP", "DBC", "BIL", "IEF", "TLT", "LQD", "AGG")
_BAA_AGG_OFFENSIVE = ("QQQ", "EEM", "EFA", "AGG")
_BAA_BAL_OFFENSIVE = (
    "SPY",
    "QQQ",
    "IWM",
    "VGK",
    "EWJ",
    "EEM",
    "VNQ",
    "DBC",
    "GLD",
    "TLT",
    "HYG",
    "LQD",
)


def _spy() -> StrategySpec:
    """SPY 100% 보유 기준선.

    Returns:
        시그널을 쓰지 않는 정적 비중 스펙.
    """
    return StrategySpec(
        name="spy",
        canary=(),
        offensive=(),
        defensive=(),
        top_n_offensive=0,
        top_n_defensive=0,
        static_weights={"SPY": 1.0},
    )


def _static_60_40() -> StrategySpec:
    """SPY 60% · IEF 40% 정적 배분 기준선 (채택 판정의 Calmar 비교 대상).

    매달 60/40 으로 되돌린다(드리프트 복원 매매 비용을 문다 — `backtest.py` 비용 규약).

    Returns:
        시그널을 쓰지 않는 정적 비중 스펙.
    """
    return StrategySpec(
        name="static_60_40",
        canary=(),
        offensive=(),
        defensive=(),
        top_n_offensive=0,
        top_n_defensive=0,
        static_weights={"SPY": 0.6, "IEF": 0.4},
    )


def _vaa_g4() -> StrategySpec:
    """VAA-G4 — 카나리아와 공격 후보가 같은 4자산, 13612W 로 1개 선택.

    Returns:
        현금 대체 없는 VAA 스펙.
    """
    # 경보기와 투자 대상이 같다 — 이것이 VAA 의 병이다.
    return StrategySpec(
        name="vaa_g4",
        canary=("SPY", "EFA", "EEM", "AGG"),
        offensive=("SPY", "EFA", "EEM", "AGG"),
        defensive=("LQD", "IEF", "SHY"),
        top_n_offensive=1,
        top_n_defensive=1,
        selection="13612w",
        cash_ticker=None,
    )


def _baa(
    name: str,
    offensive: tuple[str, ...],
    top_off: int,
    top_def: int,
    *,
    ma_overlay: bool = False,
    n_tranches: int = 1,
) -> StrategySpec:
    """BAA 계열 스펙 — 공통 카나리아·방어 후보, SMA13 선택, BIL 현금 대체.

    Args:
        name: 구성 이름.
        offensive: 공격 후보 티커.
        top_off: 공격 국면에 고를 자산 수.
        top_def: 방어 국면에 고를 자산 수.
        ma_overlay: True 면 200일 이평 오버레이를 얹는다.
        n_tranches: 리밸런싱 트랜치 슬리브 수 (1 이면 트랜치 없음).

    Returns:
        BAA 스펙.
    """
    return StrategySpec(
        name=name,
        canary=_BAA_CANARY,
        offensive=offensive,
        defensive=_BAA_DEFENSIVE,
        top_n_offensive=top_off,
        top_n_defensive=top_def,
        selection="sma13",
        cash_ticker="BIL",
        ma_overlay=ma_overlay,
        n_tranches=n_tranches,
    )


REGISTERED: dict[str, StrategySpec] = {
    "spy": _spy(),
    "static_60_40": _static_60_40(),
    "vaa_g4": _vaa_g4(),
    "baa_agg": _baa("baa_agg", _BAA_AGG_OFFENSIVE, 1, 3),
    "baa_bal": _baa("baa_bal", _BAA_BAL_OFFENSIVE, 6, 3),
    # 변형은 같은 스펙에 오버레이·트랜치 필드만 다르다 — `backtest.run_spec` 이 읽는다.
    "baa_agg_ma": _baa("baa_agg_ma", _BAA_AGG_OFFENSIVE, 1, 3, ma_overlay=True),
    "baa_bal_ma": _baa("baa_bal_ma", _BAA_BAL_OFFENSIVE, 6, 3, ma_overlay=True),
    "baa_bal_tranche": _baa("baa_bal_tranche", _BAA_BAL_OFFENSIVE, 6, 3, n_tranches=_TRANCHES),
    "baa_bal_ma_tranche": _baa(
        "baa_bal_ma_tranche", _BAA_BAL_OFFENSIVE, 6, 3, ma_overlay=True, n_tranches=_TRANCHES
    ),
}

#: 200일 이평 오버레이를 적용하는 구성 (스펙 필드에서 유도한 요약).
MA_OVERLAY: frozenset[str] = frozenset(n for n, s in REGISTERED.items() if s.ma_overlay)

#: 리밸런싱 트랜치를 적용하는 구성 (스펙 필드에서 유도한 요약).
TRANCHE: frozenset[str] = frozenset(n for n, s in REGISTERED.items() if s.n_tranches > 1)

#: DSR 에 넘길 시도 횟수. 이 저장소의 주요 구조적 약점은 탐색 횟수 미정산
#: (`07-experiment-log.md` §6). 이 목록을 늘리면 정산되지 않은 탐색이 되므로,
#: 이 값은 `len(REGISTERED)` 로 유도되고 수동 수정으로부터 보호된다.
#: 패시브 기준선 2개도 포함한다(모듈 docstring).
N_TRIALS: int = len(REGISTERED)
