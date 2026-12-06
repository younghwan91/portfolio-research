"""월별 리밸런싱 엔진.

**신호는 t월말 종가로 정하고 수익은 t+1월에 얻는다.** 같은 달 수익을 쓰면
룩어헤드이고, 그건 이 저장소가 구조로 막기로 한 실패 유형이다.

**비용 규약.** `cost_bps` 는 **편도** 비용이다 — 비중 1 단위를 사거나 팔 때 문다.
회전을 Σ|목표 비중 − 직전 실제 비중| 으로 세므로 A→B 전량 교체는 회전 2, 곧
2 × `cost_bps`(왕복)다. 기본 10bp 는 왕복 20bp 에 해당한다. 설계 문서
(`2026-08-17-taa-strategy-design.md` 비용 민감도 행)의 "왕복 10bps 기본"과 다르며,
코드가 더 보수적이다 — 규약은 이 docstring 이 정한다.

직전 비중은 **한 달 보유 뒤 가격 변동으로 드리프트한 실제 비중**이다. 정적 60/40
처럼 비중이 안 바뀌어 보이는 전략도 매달 60/40 으로 되돌리는 실제 매매가 있으므로
그만큼 문다. 단일 자산 100% 처럼 드리프트가 없으면 진입 뒤 비용은 0 이다.

이평 오버레이로 현금이 되는 달은 보유 전량을 판 것으로, 현금에서 돌아오는 달은
전량을 산 것으로 회전을 센다. 현금 몫에는 이자가 없다(수익 0) — 비관 방향 가정이다.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd

from opt_portfolio.constants import BPS_PER_UNIT

from .signals import momentum_13612w, sma_ratio, to_monthly
from .strategy import StrategySpec, is_defensive, select_weights

logger = logging.getLogger(__name__)

#: 트랜치 슬리브 간 신호 관측일 간격 (영업일). 슬리브 k 는 월말보다
#: `k * _TRANCHE_OFFSET_DAYS` 영업일 이른 시점의 데이터로 신호를 본다.
_TRANCHE_OFFSET_DAYS = 5

#: 이평 오버레이로 현금이 된 달의 `selections` 값.
CASH_LABEL = "CASH"

#: 로그에 예시로 보일 날짜 수.
_EXAMPLES = 5


@dataclass(frozen=True)
class BacktestOutput:
    """백테스트 결과.

    `equity` 는 `returns` 보다 원소가 **하나 많다** — 맨 앞에 진입 시점의
    원금(10,000)이 붙는다. 그래야 `equity[-1] == equity[0] * (1+returns).prod()`
    가 항등식으로 성립한다 (첫 달 수익을 그 시점 자산가치에 두 번 복리로
    반영하지 않기 위함이다). **`len(equity)` 로 기간 수를 세거나 두 시리즈를
    위치로 zip 하면 하나씩 밀린다** — 기간 수는 항상 `len(returns)` 를 쓴다.

    Attributes:
        returns: 월별 순수익률 (비용 차감 후, 인덱스 = 수익이 실현된 월말).
        equity: 자본 곡선 (원금 10,000 으로 시작, `returns` 보다 원소 하나 많음).
        selections: 월별 보유 티커를 쉼표로 이은 문자열 (`returns` 와 같은 인덱스).
            이평 오버레이로 현금이 된 달은 `"CASH"`.
        defensive_ratio: 방어 비율 (0~1) — `defensive_by_month` 의 평균.
        defensive_by_month: 실현 월별 방어 비율 (`returns` 와 같은 인덱스). 카나리아가
            방어 국면이었거나 이평 오버레이로 현금이었던 달이 1, 아니면 0. 트랜치
            결과는 슬리브 평균이라 0~1 사이 값이 나온다. 구간을 잘라 다시 평균내려고
            (`evaluate.evaluate_all` 의 공통 구간) 월별로 남긴다.
    """

    returns: pd.Series
    equity: pd.Series
    selections: pd.Series
    defensive_ratio: float
    defensive_by_month: pd.Series


def _equity_from_returns(returns: pd.Series, entry_date: pd.Timestamp) -> pd.Series:
    """`run_backtest` 와 같은 규약으로 `equity` 를 만든다.

    진입 시점(`entry_date`)의 원금 10,000 을 맨 앞에 붙인다. 이걸 빼먹으면
    `len(equity) == len(returns)` 가 되어 `BacktestOutput` 의 문서화된 불변식이
    깨지고, `equity` 에서 계산하는 MDD 가 **첫 달 손실을 놓친다** — 이 저장소의
    채택 관문(MDD ≤ 20%)을 실제보다 낮게 보이게 만들 수 있다.

    Args:
        returns: 월별 수익률 시리즈 (소수).
        entry_date: 진입 시점 — 원금 원소의 인덱스가 된다.

    Returns:
        `[10,000, 누적 자본...]` 시리즈 (길이 `len(returns) + 1`).
    """
    growth = (1 + returns).cumprod() * 10_000.0
    base = pd.Series([10_000.0], index=pd.DatetimeIndex([entry_date]))
    return pd.concat([base, growth])


def _drift(weights: dict[str, float], realized: pd.Series, gross: float) -> dict[str, float]:
    """한 달 보유 뒤 가격 변동으로 바뀐 실제 비중.

    Args:
        weights: 월초 비중 (합 1, 현금이면 빈 dict).
        realized: 그 달 티커별 실현 수익률 (소수).
        gross: 그 달 포트폴리오 총수익률 (비용 차감 전).

    Returns:
        월말 실제 비중. 포트폴리오가 전액 손실(1+gross ≤ 0)이면 빈 dict.
    """
    growth = 1.0 + gross
    if not weights or growth <= 0:
        return {}
    return {t: w * (1.0 + float(realized[t])) / growth for t, w in weights.items()}


def _signals(monthly: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """월말 가격 패널 → (13612W 모멘텀, SMA13 비율).

    Args:
        monthly: 월말 가격 패널 (월말 × 티커).

    Returns:
        `(mom, sel)` — 둘 다 `monthly` 와 같은 모양.
    """
    return momentum_13612w(monthly), sma_ratio(monthly, window=13)


def _forward_returns(monthly: pd.DataFrame) -> pd.DataFrame:
    """t 행 = t+1 월 실현 수익률 패널.

    Args:
        monthly: 월말 가격 패널 (월말 × 티커).

    Returns:
        다음 달 수익률 패널 (소수). 결측 월말가가 낀 칸은 NaN.
    """
    # fill_method=None — 기본값(pad)은 결측 월말가를 직전 값으로 메워 0% 수익으로
    # 둔갑시킨다. 결측은 NaN 으로 남겨야 아래에서 절단을 잡아낼 수 있다.
    return monthly.pct_change(fill_method=None).shift(-1)


def _decision_dates(
    spec: StrategySpec,
    mom: pd.DataFrame,
    start: pd.Timestamp | None,
    end: pd.Timestamp | None,
) -> pd.DatetimeIndex:
    """평가할 결정 월말 목록 — 워밍업만 앞에서 자르고 중간 달은 지우지 않는다.

    워밍업은 필요한 티커 전부의 13612W 가 처음으로 정의되는 달까지다. 그 뒤로는
    어떤 달도 빼지 않는다. 예전 구현(`mom.dropna(how="any", subset=needed)`)은
    **보유하지도 않는** 티커 하나의 결측 월말가 때문에 그 달과 그 뒤 최대 4개
    결정월(13612W 의 1·3·6·12개월 차분)을 경고 없이 지웠다 — 출력 수익률에 구멍이
    생기고 `evaluate_all` 의 교집합이 9개 구성 전부에서 그 달을 지웠다(CLAUDE.md §1).
    이제 그런 달은 남기고 경고한다. 판정은 결측 티커를 뺀 채 내린다 — 카나리아
    결측은 방어로(`is_defensive`), 후보 결측은 순위 제외로(`select_weights`), 보유
    종목의 실현 수익률 결측은 예외로(`_run_backtest_core`) 처리된다.

    Args:
        spec: 전략 선언.
        mom: 13612W 모멘텀 패널 (월말 × 티커).
        start: 검증 구간 시작 (None 이면 처음부터).
        end: 검증 구간 끝 (None 이면 끝까지).

    Returns:
        결정 월말 인덱스 (오름차순).

    Raises:
        ValueError: 필요한 티커가 한 번도 함께 정의되지 않았거나, 구간 안에 결정월이
            없으면.
    """
    needed = spec.tickers()
    complete = mom[needed].notna().all(axis=1)
    if not bool(complete.any()):
        raise ValueError(f"[{spec.name}] 평가 가능한 시점이 없다 — 데이터 구간을 확인하라")
    first = complete.idxmax()  # 첫 True — 워밍업이 끝나는 달
    dates = mom.index[mom.index >= first]
    if start is not None:
        dates = dates[dates >= start]
    if end is not None:
        dates = dates[dates <= end]
    if len(dates) == 0:
        raise ValueError(f"[{spec.name}] 평가 가능한 시점이 없다 — 데이터 구간을 확인하라")

    gaps = [d for d in dates if not bool(complete.loc[d])]
    if gaps:
        examples = {
            str(d.date()): [t for t in needed if not np.isfinite(mom.loc[d, t])]
            for d in gaps[:_EXAMPLES]
        }
        logger.warning(
            "[%s] 워밍업 이후 결정월 %d개에서 필요 티커의 13612W 가 결측이다 — 결측 티커를 "
            "빼고 판정한다 (예: %s)",
            spec.name,
            len(gaps),
            examples,
        )
    return dates


def _run_backtest_core(
    spec: StrategySpec,
    mom: pd.DataFrame,
    sel: pd.DataFrame,
    fwd: pd.DataFrame,
    month_index: pd.DatetimeIndex,
    start: pd.Timestamp | None,
    end: pd.Timestamp | None,
    cost_bps: float,
    invested: pd.Series | None = None,
) -> BacktestOutput:
    """`run_backtest` 의 실제 루프.

    신호(`mom`/`sel`)와 실현 수익(`fwd`)을 분리된 인자로 받는다 — 이래야
    `run_with_tranches` 가 "실현은 항상 같은 달력월의 실제 가격으로, 신호만
    슬리브마다 다른 관측일로" 라는 요구를 이 루프를 고치지 않고 채울 수
    있다. `run_backtest` 자신은 신호와 실현을 같은 `daily` 에서 뽑아 이
    함수를 호출하는 얇은 래퍼일 뿐이다.

    이평 오버레이(`invested`)도 이 루프 안에서 적용한다. 예전에는 다 계산한 수익을
    나중에 0 으로 덮어써서 현금 전환·복귀 매매 비용이 사라지고, 그 달 이미 뺀 회전
    비용까지 함께 지워졌다(AUDIT A 1-12). 이제 현금 달의 목표 비중은 빈 dict(전량
    현금)이고 회전은 다른 달과 같은 식으로 센다.

    Args:
        spec: 전략 선언.
        mom: 13612W 모멘텀 패널 (월말 × 티커).
        sel: SMA 비율 패널 (월말 × 티커).
        fwd: 다음 달 실현 수익률 패널 (월말 × 티커, 소수). t 행 = t+1월 수익.
        month_index: 실현 월을 찾는 월말 인덱스.
        start: 검증 구간 시작 (None 이면 처음부터).
        end: 검증 구간 끝 (None 이면 끝까지).
        cost_bps: 편도 거래비용 (bp). 드리프트 후 실제 비중 대비 회전에 적용된다.
        invested: 결정 월말 → 이평 판정 (1.0 위, 0.0 아래, NaN 판정 불가).
            0.0 인 달은 다음 달을 현금으로 보낸다. 없거나 NaN 이면 투자한다.

    Returns:
        백테스트 결과.

    Raises:
        ValueError: 평가 가능한 시점이 없거나, 보유 티커의 다음 달 수익률이
            결측이거나, 수익을 매긴 달이 하나도 없으면 (조용한 절단 금지, CLAUDE.md §1).
    """
    dates_in = _decision_dates(spec, mom, start, end)

    holdings: dict[str, float] = {}  # 직전 달 말의 실제(드리프트 후) 비중, 현금은 키 없음
    dates, rets, picks, defensive_flags = [], [], [], []
    entry_date: pd.Timestamp | None = None  # 자본 곡선의 시작점 — 첫 회전 직전 시점

    for date in dates_in:
        pos = month_index.get_loc(date)
        if pos + 1 >= len(month_index):
            continue  # 다음 달이 없는 마지막 시점 — 수익을 매길 대상이 없다
        realization_date = month_index[pos + 1]

        nxt = fwd.loc[date]
        target = select_weights(spec, mom, sel, date)
        to_cash = invested is not None and float(invested.get(date, np.nan)) == 0.0
        weights: dict[str, float] = {} if to_cash else target
        missing = [t for t in weights if not np.isfinite(nxt[t])]
        if missing:
            # 마지막 달(다음 달이 없는 시점)은 위에서 이미 걸러졌다 — 여기 걸리는
            # NaN 은 구간 중간의 가격 공백이다. 조용히 건너뛰면 이 저장소가 반복해
            # 겪은 "성공 로그를 남긴 절단"이 된다. 예외를 던진다.
            raise ValueError(
                f"[{spec.name}] {realization_date.date()} 수익률 결측: {missing} — "
                "가격 데이터 공백을 의심하라 (조용한 절단 금지)"
            )
        gross = float(sum(w * float(nxt[t]) for t, w in weights.items()))

        all_tickers = set(weights) | set(holdings)
        turnover = sum(abs(weights.get(t, 0.0) - holdings.get(t, 0.0)) for t in all_tickers)
        cost = turnover * cost_bps / BPS_PER_UNIT

        if entry_date is None:
            entry_date = date
        dates.append(realization_date)
        rets.append(gross - cost)
        picks.append(CASH_LABEL if to_cash else ",".join(sorted(weights)))
        defensive_flags.append(1.0 if to_cash or is_defensive(spec, mom, date) else 0.0)
        holdings = _drift(weights, nxt, gross)

    if entry_date is None:
        # 구간의 결정월이 마지막 달 하나뿐이면 루프가 아무것도 기록하지 않는다 —
        # 빈 결과를 성공처럼 돌려주지 않는다.
        raise ValueError(
            f"[{spec.name}] 수익을 매길 달이 없다 — 결정월 {len(dates_in)}개가 모두 "
            "다음 달 가격이 없는 마지막 시점이다"
        )
    index = pd.DatetimeIndex(dates)
    returns = pd.Series(rets, index=index, name=spec.name)
    by_month = pd.Series(defensive_flags, index=index, name=spec.name)
    return BacktestOutput(
        returns=returns,
        equity=_equity_from_returns(returns, entry_date),
        selections=pd.Series(picks, index=index),
        defensive_ratio=float(by_month.mean()),
        defensive_by_month=by_month,
    )


def _ma_invested_by_month(signal_daily: pd.DataFrame, benchmark: str, ma_days: int) -> pd.Series:
    """벤치마크의 월말 이평 판정 — 결정 월말 인덱스, 값 1.0(위)·0.0(아래)·NaN(판정 불가).

    판정은 그 달 마지막 **유효** 관측일의 `종가 > ma_days 이평` 이다. 이평은
    벤치마크 자신의 관측만으로 잰다(합집합 달력에서 벤치마크만 빠진 날은 버린다).
    예전 구현은 합집합 달력 위에서 `rolling(min_periods=ma_days)` 를 돌려, 벤치마크
    결측 하루가 그 뒤 약 200 거래일(10개월) 동안 이평을 NaN 으로 만들고 `close > NaN`
    이 False 라 경고 없이 현금으로 판정됐다(TB-4). 판정 불가는 이제 NaN 으로 남고,
    호출부는 "투자"로 읽는다. 첫 판정 이후에 판정 불가 달이 생기면 경고한다.

    Args:
        signal_daily: 이평 판정에 쓰는 일별 가격 패널.
        benchmark: 이평을 볼 티커.
        ma_days: 이평 기간 (벤치마크 관측일 수).

    Returns:
        월말 인덱스의 판정 시리즈 (float).
    """
    px = signal_daily[benchmark].dropna()
    ma = px.rolling(ma_days, min_periods=ma_days).mean()
    above = (px > ma).astype(float).where(ma.notna())
    monthly = above.resample("ME").last()  # 그 달 마지막 유효 판정 (NaN 은 건너뜀)

    valid = monthly.notna()
    if bool(valid.any()):
        undetermined = monthly.index[(monthly.index > valid.idxmax()) & ~valid.to_numpy()]
        if len(undetermined):
            logger.warning(
                "%s 이평 판정 불가 달 %d개를 투자로 처리한다 (벤치마크 가격 공백 의심, 예: %s)",
                benchmark,
                len(undetermined),
                [str(d.date()) for d in undetermined[:_EXAMPLES]],
            )
    return monthly


def run_backtest(
    spec: StrategySpec,
    daily: pd.DataFrame,
    start: pd.Timestamp | None = None,
    end: pd.Timestamp | None = None,
    cost_bps: float = 10.0,
) -> BacktestOutput:
    """월별 리밸런싱 백테스트.

    Args:
        spec: 전략 선언. `ma_overlay`·`n_tranches` 필드는 여기서 읽지 않는다 —
            필드대로 돌리려면 `run_spec` 을 쓴다.
        daily: 일별 배당조정 가격 패널
        start: 검증 구간 시작 (None 이면 데이터 처음부터)
        end: 검증 구간 끝 (None 이면 데이터 끝까지)
        cost_bps: 편도 거래비용 (bp). 드리프트 후 실제 비중 대비 회전에 적용된다.

    Returns:
        백테스트 결과.
    """
    monthly = to_monthly(daily)
    mom, sel = _signals(monthly)
    fwd = _forward_returns(monthly)
    return _run_backtest_core(spec, mom, sel, fwd, monthly.index, start, end, cost_bps)


def run_with_ma_overlay(
    spec: StrategySpec,
    daily: pd.DataFrame,
    benchmark: str = "SPY",
    ma_days: int = 200,
    start: pd.Timestamp | None = None,
    end: pd.Timestamp | None = None,
    cost_bps: float = 10.0,
) -> BacktestOutput:
    """전월말에 벤치마크가 이평 아래면 그 달은 전액 현금 (수익 0, 전환 비용은 문다).

    팩터 엔진에서 이 오버레이가 MDD 를 −63.8% → −23.7% 로 줄였다. 다만 BAA 의
    카나리아가 이미 추세를 판정하므로 **여기서는 효과가 없거나 마이너스일 수
    있다** — 이중 필터가 VAA 의 병(과도한 방어)을 재발시킬 수 있기 때문이다.
    설계 문서 §7 에 그 예상을 적어두었다(결과는 반대로 나왔다 —
    `docs/taa/01-results.md` §2 예상 2).

    현금 전환 달은 보유 전량 매도, 복귀 달은 전량 매수로 회전을 센다. 현금에는
    이자가 없다.

    Args:
        spec: 전략 선언.
        daily: 일별 배당조정 가격 패널 (거래일 × 티커).
        benchmark: 이평을 볼 티커 (기본 SPY).
        ma_days: 이평 기간 (영업일, 기본 200).
        start: 검증 구간 시작 (None 이면 처음부터).
        end: 검증 구간 끝 (None 이면 끝까지).
        cost_bps: 편도 거래비용 (bp).

    Returns:
        오버레이를 적용한 백테스트 결과.
    """
    monthly = to_monthly(daily)
    mom, sel = _signals(monthly)
    fwd = _forward_returns(monthly)
    invested = _ma_invested_by_month(daily, benchmark, ma_days)
    return _run_backtest_core(
        spec, mom, sel, fwd, monthly.index, start, end, cost_bps, invested=invested
    )


def _build_tranche_sleeves(
    spec: StrategySpec,
    daily: pd.DataFrame,
    n_tranches: int,
    ma_overlay: bool,
    benchmark: str,
    ma_days: int,
    start: pd.Timestamp | None,
    end: pd.Timestamp | None,
    cost_bps: float,
) -> list[BacktestOutput]:
    """슬리브 `n_tranches` 개를 개별적으로 만든다 (아직 평균 내지 않음).

    **슬리브가 다른 건 "언제 신호를 관측하는가" 뿐이다.** 슬리브 k 는 월말보다
    `k * _TRANCHE_OFFSET_DAYS` 영업일(패널 행) 이른 시점의 데이터로 모멘텀/SMA 를
    계산한다(`daily.shift(offset)` 는 과거로만 민다 — 미래를 당겨쓰면 룩어헤드가
    된다). **체결과 실현은 모든 슬리브가 같은 월말 종가다** — 수익 실현에 쓰는
    `fwd`(월간 수익률)는 원본 `daily` 하나에서만 뽑아 모든 슬리브가 공유한다. 곧 이
    구현은 "관측 지연이 다른 신호의 앙상블"이고, 체결일 timing luck 은 분산하지
    않는다(체결일을 월중으로 옮기는 측정은 `docs/taa/01-results.md` §6 의 미완 항목).

    예전 구현은 이 둘을 분리하지 않고 가격 패널 전체를 `shift(-offset*5)`
    로 밀어서 썼다 — 그러면 "월말"이라는 라벨은 같아도 그 라벨이 가리키는
    실제 거래일 구간이 슬리브마다 최대 3주까지 어긋난다. 실측: 슬리브
    0↔3 상관계수가 0.076 까지 떨어졌고, 트랜치 평균의 변동성 축소가
    `sqrt((1+3ρ)/4) × 평균 변동성` 공식과 거의 정확히 일치했다 — 이는
    "네 개의 서로 다른 시점을 도는 진짜 포트폴리오"가 아니라 "서로 다른
    구간의 수익률을 산술평균해 스무딩한 것"이라는 뜻이다. 신호 관측일만
    갈라야 실현 수익이 같은 시장 움직임을 공유해, 슬리브 간 상관관계가
    (같은 자산·같은 전략이므로) 높게 유지된다.

    Args:
        spec: 전략 선언.
        daily: 일별 배당조정 가격 패널 (거래일 × 티커).
        n_tranches: 슬리브 수.
        ma_overlay: True 면 슬리브마다 자기 관측일로 이평 오버레이를 적용한다.
        benchmark: 이평을 볼 티커.
        ma_days: 이평 기간 (영업일).
        start: 검증 구간 시작 (None 이면 처음부터).
        end: 검증 구간 끝 (None 이면 끝까지).
        cost_bps: 편도 거래비용 (bp).

    Returns:
        슬리브별 백테스트 결과 목록 (길이 `n_tranches`, 오프셋 0 부터).
    """
    monthly = to_monthly(daily)
    month_index = monthly.index
    fwd = _forward_returns(monthly)

    sleeves = []
    for k in range(n_tranches):
        offset = k * _TRANCHE_OFFSET_DAYS
        # 양의 shift 는 과거 행의 값을 지금 위치로 당겨온다 — 실제보다
        # `offset` 영업일 이전 데이터로 신호를 본다는 뜻이라 룩어헤드가
        # 아니다. k=0 은 오프셋 0 이라 `run_backtest` 와 동일한 신호를 쓴다.
        signal_daily = daily.shift(offset)
        mom_k, sel_k = _signals(to_monthly(signal_daily))
        invested: pd.Series | None = None
        if ma_overlay:
            invested = _ma_invested_by_month(signal_daily, benchmark, ma_days)
        sleeve = _run_backtest_core(
            spec, mom_k, sel_k, fwd, month_index, start, end, cost_bps, invested=invested
        )
        sleeves.append(sleeve)
    return sleeves


def run_with_tranches(
    spec: StrategySpec,
    daily: pd.DataFrame,
    n_tranches: int = 4,
    ma_overlay: bool = False,
    benchmark: str = "SPY",
    ma_days: int = 200,
    start: pd.Timestamp | None = None,
    end: pd.Timestamp | None = None,
    cost_bps: float = 10.0,
) -> BacktestOutput:
    """자본을 `n_tranches` 로 나눠 서로 다른 시점에 신호를 관측한 슬리브의 평균.

    단일 자산 + 월말 리밸런싱은 timing luck 에 취약하다 — 거래일 하루 차이로
    결과가 갈린다. **분산을 줄이는 장치이지 수익을 좇는 파라미터가 아니다.**
    슬리브 구성은 `_build_tranche_sleeves` 를 본다 — 신호 관측일만 슬리브마다
    갈리고, 체결·실현은 모든 슬리브가 같은 달력월 말의 실제 가격을 공유한다.

    **평균의 뜻.** 월마다 슬리브 수익률을 산술평균한다. 이는 매월 말 슬리브 사이
    자본을 비용 없이 1/n 로 다시 맞추는 것과 같다 — 슬리브 자본이 각자 드리프트하는
    진짜 트랜치와 다르다(차이는 작다). 슬리브는 시작 월이 다를 수 있어 공통 구간
    (교집합)으로 자르고, 잘린 행 수를 로그로 남긴다. `defensive_ratio`·
    `defensive_by_month` 도 이 공통 구간의 슬리브 평균이다.

    `ma_overlay=True` 면 이평 오버레이를 **트랜치마다 개별 적용한 뒤 평균**낸다
    (평균부터 낸 뒤 오버레이를 씌우는 순서가 아니다). 두 순서는 동치가 아니다 —
    평균 후 적용은 모든 슬리브를 한 덩어리로 취급해 같은 달에 다 같이 현금으로
    빠지거나 다 같이 투자 상태가 되고, 이는 "네 개의 독립적으로 리밸런싱되는
    슬리브"라는 트랜치의 전제 자체를 무너뜨린다. 슬리브마다 자신의 신호
    관측일(오프셋)로 자신의 이평 판정을 내리게 해야, 서로 다른 시점에 서로
    다른 방어 타이밍을 갖는다는 트랜치의 취지가 오버레이와 결합해도 유지된다.

    Args:
        spec: 전략 선언.
        daily: 일별 배당조정 가격 패널 (거래일 × 티커).
        n_tranches: 슬리브 수 (기본 4).
        ma_overlay: True 면 슬리브마다 이평 오버레이를 적용한 뒤 평균낸다.
        benchmark: 이평을 볼 티커 (기본 SPY).
        ma_days: 이평 기간 (영업일, 기본 200).
        start: 검증 구간 시작 (None 이면 처음부터).
        end: 검증 구간 끝 (None 이면 끝까지).
        cost_bps: 편도 거래비용 (bp). 드리프트 후 실제 비중 대비 회전에 적용된다.

    Returns:
        슬리브들의 공통 구간 수익률을 동일가중 평균한 결과. `selections` 는 오프셋 0
        슬리브의 것이다.

    Raises:
        ValueError: `n_tranches` 가 1 미만이거나 슬리브의 공통 구간이 비었으면.
    """
    if n_tranches < 1:
        raise ValueError(f"[{spec.name}] n_tranches={n_tranches} — 1 이상이어야 한다")
    outs = _build_tranche_sleeves(
        spec, daily, n_tranches, ma_overlay, benchmark, ma_days, start, end, cost_bps
    )

    common = outs[0].returns.index
    for o in outs[1:]:
        common = common.intersection(o.returns.index)
    if len(common) == 0:
        raise ValueError(f"[{spec.name}] 트랜치 슬리브의 공통 구간이 비었다")
    trimmed = {k: len(o.returns) - len(common) for k, o in enumerate(outs)}
    if any(trimmed.values()):
        logger.info(
            "[%s] 슬리브 공통 구간 %s ~ %s (%d개월)으로 잘랐다 — 슬리브별 잘린 행: %s",
            spec.name,
            common[0].date(),
            common[-1].date(),
            len(common),
            trimmed,
        )

    returns = sum(o.returns.reindex(common) for o in outs) / n_tranches
    assert isinstance(returns, pd.Series)
    returns.name = spec.name
    by_month = sum(o.defensive_by_month.reindex(common) for o in outs) / n_tranches
    assert isinstance(by_month, pd.Series)
    # 진입 시점은 공통 구간 첫 실현 월의 직전 월말이다. 슬리브 0 의 진입 시점을
    # 그대로 쓰면 다른 슬리브가 늦게 시작할 때 원금과 첫 수익 사이가 한 달 넘게 벌어진다.
    entry_date = common[0] - pd.offsets.MonthEnd(1)
    return BacktestOutput(
        returns=returns,
        equity=_equity_from_returns(returns, entry_date),
        selections=outs[0].selections.reindex(common),
        defensive_ratio=float(by_month.mean()),
        defensive_by_month=by_month,
    )


def run_spec(
    spec: StrategySpec,
    daily: pd.DataFrame,
    start: pd.Timestamp | None = None,
    end: pd.Timestamp | None = None,
    cost_bps: float = 10.0,
    benchmark: str = "SPY",
    ma_days: int = 200,
) -> BacktestOutput:
    """스펙의 `ma_overlay`·`n_tranches` 필드대로 알맞은 진입점을 고른다.

    변형 여부를 이름 집합이 아니라 스펙이 들고 있으므로, 트랜치와 이평을 함께
    요구하는 구성이 한쪽만 받는 결함(구성 9 가 구성 8 의 복제본이 된 일,
    `docs/taa/01-results.md` §4-3)이 디스패치 순서로 재발하지 않는다.

    Args:
        spec: 전략 선언.
        daily: 일별 배당조정 가격 패널 (거래일 × 티커).
        start: 검증 구간 시작 (None 이면 처음부터).
        end: 검증 구간 끝 (None 이면 끝까지).
        cost_bps: 편도 거래비용 (bp).
        benchmark: 이평을 볼 티커 (기본 SPY).
        ma_days: 이평 기간 (영업일, 기본 200).

    Returns:
        백테스트 결과.
    """
    if spec.n_tranches > 1:
        return run_with_tranches(
            spec,
            daily,
            n_tranches=spec.n_tranches,
            ma_overlay=spec.ma_overlay,
            benchmark=benchmark,
            ma_days=ma_days,
            start=start,
            end=end,
            cost_bps=cost_bps,
        )
    if spec.ma_overlay:
        return run_with_ma_overlay(
            spec,
            daily,
            benchmark=benchmark,
            ma_days=ma_days,
            start=start,
            end=end,
            cost_bps=cost_bps,
        )
    return run_backtest(spec, daily, start=start, end=end, cost_bps=cost_bps)
