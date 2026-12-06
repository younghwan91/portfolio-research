"""
가속 팩터 (14개)

- 재무 성장 가속 12개: derive_acceleration() 으로 자동 생성 (6 × 2)
- 이동평균 모멘텀 가속 2개: 파라미터화된 헬퍼 하나로 생성

퀀트 관점:
- 가속 = 성장률의 차분 = 2차 미분. 노이즈가 두 번 증폭되므로 단독 사용은
  위험하다. 윈저라이즈를 2%로 강하게 걸고, IC 검증에서 대부분 탈락할 것을
  전제로 둔다 — 탈락을 확인하는 것이 검증 레이어의 역할이다.
- 가속 팩터는 base 와 무관하게 전부 direction +1 이다("가속이 클수록 좋다"는 하나의 가설).
  발생액(`ACCRUAL`)도 예외가 아니다. 발생액 **수준**의 −1(Sloan 1996, `quality.AC_A`)은
  이익의 지속성에 관한 근거이고, 발생액 **성장의 가속**에 대한 부호 근거는 문헌에 없다.
  사후에 IC 를 보고 부호를 뒤집으면 데이터 마이닝이므로 +1 로 두고 IC 로 판정한다
  (2026-08 IC 스캔: `ACCRUAL_ACCEL_YOY` −0.0034 — 0 과 구별되지 않아 뒤집을 근거도 없다.
  리뷰 AC-3).
- 예전의 `MA_ACCEL_3_3_10` 은 `MA63 / MA63 ≡ 1` 이라 값이 항상 0 이었다(리뷰 AC-1).
  스펙 §6.1 의 식(`MA₃/MA₃₍₋ₙ₎`)은 n 이 정해져 있지 않아 그대로 옮길 수 없으므로 등록에서
  뺐다 — 카탈로그와 DSR 시도 수가 1 줄어든다. `ma_momentum_accel` 이 같은 기간 쌍을 거부한다.
"""

from __future__ import annotations

from opt_portfolio.factor.dsl.expr import Diff, Expr, F
from opt_portfolio.factor.dsl.registry import derive_acceleration, factor

# --------------------------------------------------- 재무 성장 가속 (12개, 자동 생성)

#: (base 표현식, 팩터명 stem, 한글 라벨). 방향은 전부 +1 — 근거는 모듈 docstring.
_ACCEL_BASES = [
    (F.netinc, "NETINC", "순이익"),
    (F.revenue, "REVENUE", "매출액"),
    (F.gp, "GP", "매출총이익"),
    (F.opinc, "OPINC", "영업이익"),
    (F.ncfo, "NCFO", "영업활동현금흐름"),
    (F.netinc - F.ncfo, "ACCRUAL", "발생액"),
]

ACCEL_FACTORS = {stem: derive_acceleration(expr, stem, label) for expr, stem, label in _ACCEL_BASES}


# ----------------------------------------------- 이동평균 모멘텀 가속 (2개)


def ma_momentum_accel(short: int, long: int, lookback: int) -> Expr:
    """이동평균 비율의 변화량.

    `MA_short / MA_long` 이 추세의 강도라면, 그 lookback 일 변화량은
    추세가 강해지는 중인지 약해지는 중인지를 나타낸다.

    비율은 이름과 무관하게 언제나 `MA(short) / MA(long)` 이다. `short > long` 이면 비율이
    추세 강도의 **역수**가 되어(상승 추세가 강해질수록 작아진다) 변화량의 부호 의미가
    뒤집힌다 — 스펙 §6.1 의 `10/1/5` 가 그 경우다(리뷰 AC-2).

    Args:
        short: 비율 분자 이평 기간 (개월 → 21영업일 환산).
        long: 비율 분모 이평 기간 (개월 → 21영업일 환산). short 와 달라야 한다.
        lookback: 변화량 관측 기간 (영업일).

    Returns:
        일별 그리드 표현식 `ratio_t − ratio_{t−lookback}`
        (`ratio = MA(short·21) / MA(long·21)`, 종가 기준). ratio 는 한 번만 평가한다.

    Raises:
        ValueError: 기간이 1 미만이거나 short == long 일 때 (비율이 항상 1 이라 팩터가
            상수 0 이 된다 — 리뷰 AC-1).

    Note:
        (a/b/c) 파라미터 해석은 (분자개월/분모개월/관측일) 로 **추정**한 것이다.
        실제 정의가 다르면 이 함수 하나만 고치면 모든 MA 가속 팩터가 따라온다.
    """
    if min(short, long, lookback) < 1:
        raise ValueError(f"기간은 1 이상이어야 합니다: ({short}, {long}, {lookback})")
    if short == long:
        raise ValueError(f"short == long ({short}) — MA 비율이 항상 1 이라 팩터가 상수다")
    ratio = F.close.ma(short * 21) / F.close.ma(long * 21)
    return Diff(ratio, periods=lookback, label=f"diff{lookback}")


#: (분자개월, 분모개월, 관측일) → 팩터 노트
_MA_ACCEL_PARAMS: dict[tuple[int, int, int], str] = {
    (3, 12, 5): "[파라미터 해석 추정] MA63/MA252 — 추세가 강해지면 커진다",
    (10, 1, 5): (
        "[파라미터 해석 추정] MA210/MA21 — 추세 강도의 역수라 상승 추세가 강해질수록 작아진다. "
        "direction +1 은 약해지는 추세를 좋게 본다 (스펙 §6.1 의 식 그대로, "
        "MA_ACCEL_3_12_5 와 부호 의미가 반대 — 리뷰 AC-2)"
    ),
}

MA_ACCEL_FACTORS = {
    (s, lng, k): factor(
        f"MA_ACCEL_{s}_{lng}_{k}",
        ma_momentum_accel(s, lng, k),
        category="acceleration",
        label=f"이동평균 모멘텀 가속 ({s}/{lng}/{k})",
        winsor=0.02,
        requires=("SEP",),
        notes=notes,
    )
    for (s, lng, k), notes in _MA_ACCEL_PARAMS.items()
}

__all__ = ["ACCEL_FACTORS", "MA_ACCEL_FACTORS", "ma_momentum_accel"]
