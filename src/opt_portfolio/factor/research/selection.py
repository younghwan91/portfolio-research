"""
학습 구간 내 팩터 선택 — 조합 탐색을 정직하게 만드는 장치.

팩터 152개 중 5개를 고르는 조합은 약 6.7억 가지다. 사후에 최고를 고르면
백테스트는 반드시 좋아지고, DSR 은 그 시도 횟수를 벌해 결과를 0 으로
만든다. 실제로 이 저장소에서 시도 228회(DSR 0.402)를 57회(0.910)로
줄이자 성과가 올랐다 — **시도를 줄이는 것이 성과를 올리는 길이었다.**

해법은 선택을 학습 구간 안으로 옮기는 것이다. walk-forward 의 각 폴드에서
학습 데이터로만 팩터를 고르고 그 조합으로 검증 구간을 한 번 실행하면,
조합 탐색 자체가 OOS 로 검증된다. 폴드마다 선택이 달라지는 것 자체도
정보다 — 안정적으로 같은 팩터가 뽑히면 그것이 진짜 신호라는 증거다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

#: IC 가 확정되기까지의 지연(그리드 행 = 월간 그리드에서 개월). 순방향 수익 21일 ≈
#: 1개월 + 여유 1개월.
DEFAULT_LAG = 2

#: 횡단면 회귀에 필요한 최소 종목 수. 이보다 적으면 잔차가 표본 잡음이다.
MIN_CROSS_SECTION_FOR_REGRESSION = 30


def _usable_dates(forward_returns: pd.DataFrame, end: pd.Timestamp, lag: int) -> pd.Index:
    """`end` 까지의 그리드에서 IC 가 확정된 날짜만 남긴다.

    `lag`·`min_months` 는 **그리드 행 수**로 동작한다. 월간보다 촘촘한 그리드(주간·
    일별)면 lag=2 행이 2주·2일이 되어 21거래일 순방향 수익이 아직 끝나지 않은 IC 를
    쓰게 된다 — 미래 수익 유입이다(PL-10·SEL-2). 그래서 한 달에 날짜가 둘 이상인
    그리드는 거부한다. 분기 그리드는 지연이 길어지는(안전한) 쪽이라 허용한다.

    Args:
        forward_returns: 신호일 그리드의 순방향 수익. 인덱스가 그리드다.
        end: 학습 구간의 끝.
        lag: 끝에서 잘라낼 그리드 행 수.

    Returns:
        IC 계산에 쓸 날짜.

    Raises:
        ValueError: 그리드가 월간보다 촘촘할 때.
    """
    grid = pd.DatetimeIndex(forward_returns.index)
    if grid.to_period("M").has_duplicates:
        raise ValueError(
            "팩터 선택의 IC 지연(lag)·최소 이력(min_months)은 그리드 행 수입니다 — "
            "월간보다 촘촘한 그리드에서는 미래 수익이 섞입니다. signal_freq 를 'ME' 이상으로"
        )
    usable = forward_returns.index[forward_returns.index <= end]
    if lag > 0:
        usable = usable[:-lag] if len(usable) > lag else usable[:0]
    return usable


def _mean_with_enough_obs(ic: pd.Series, min_obs: int) -> float:
    """유효(NaN 아닌) IC 가 `min_obs` 개 이상일 때만 평균을 낸다.

    `.mean()` 은 NaN 을 건너뛰므로 그리드 행 수만 확인하면 한 달짜리 우연한 IC 가 수십 달의
    평균을 이긴다 (`regime.factor_ic_by_regime` 의 RG-4 와 같은 문제).

    Args:
        ic: 날짜별 IC. 횡단면이 얇은 날은 NaN.
        min_obs: 필요한 최소 유효 관측 수.

    Returns:
        평균 IC. 관측이 모자라면 NaN.
    """
    return float(ic.mean()) if ic.notna().sum() >= min_obs else float("nan")


def select_factors(
    panels: dict[str, pd.DataFrame],
    forward_returns: pd.DataFrame,
    end: pd.Timestamp,
    *,
    k: int = 5,
    min_ic: float = 0.0,
    min_months: int = 36,
    lag: int = DEFAULT_LAG,
) -> list[str]:
    """`end` 시점까지 관측 가능한 정보만으로 상위 k개 팩터를 고른다.

    Args:
        panels: {팩터명: (date × ticker) 스코어 패널}
        forward_returns: 같은 그리드의 순방향 수익. 월간 이상 그리드만 받는다.
        end: 학습 구간의 끝 — 이 이후 데이터는 보지 않는다
        k: 고를 팩터 수
        min_ic: 이 값 이하의 평균 IC 는 담지 않는다 (기본 0 = 양수만)
        min_months: 그리드 행이 이보다 적으면 선택하지 않고 전체를 쓴다. 팩터별로도 유효
            (NaN 아닌) IC 가 이보다 적으면 근거 없음으로 보고 고르지 않는다.
        lag: IC 확정 지연(그리드 행 = 월간 그리드에서 개월). 순방향 수익을 쓰므로
            최근 구간의 IC 는 아직 알 수 없다 — 그만큼 잘라낸다.

    Returns:
        팩터명 리스트. 근거가 부족하면 **전체 목록**(= 1/N 후퇴, 사유를 경고로 남긴다).
        panels 가 비었으면 빈 리스트.

    Raises:
        ValueError: 그리드가 월간보다 촘촘할 때(`_usable_dates`).
    """
    from opt_portfolio.factor.research.ic import rank_ic

    if not panels:
        return []

    usable = _usable_dates(forward_returns, end, lag)
    if len(usable) < min_months:
        logger.warning(
            "팩터 선택(ic, ≤%s): 확정 IC %d개 < min_months %d — 전체 %d개로 후퇴",
            pd.Timestamp(end).date(),
            len(usable),
            min_months,
            len(panels),
        )
        return list(panels)  # 근거 부족 → 전체 사용

    fwd = forward_returns.loc[usable]
    scores: dict[str, float] = {}
    for name, panel in panels.items():
        ic = rank_ic(panel.reindex(usable), fwd)
        mean_ic = _mean_with_enough_obs(ic, min_months)
        if pd.notna(mean_ic):
            scores[name] = mean_ic

    # 문턱을 먼저 걸고 자른다(SEL-4). 내림차순이라 결과는 "자르고 문턱"과 같지만,
    # 의도가 "문턱을 넘는 것 중 상위 k" 임을 코드가 그대로 말하게 한다.
    passed = sorted(
        ((name, ic) for name, ic in scores.items() if ic > min_ic),
        key=lambda kv: kv[1],
        reverse=True,
    )
    picked = [name for name, _ in passed[:k]]
    if not picked:
        logger.warning(
            "팩터 선택(ic, ≤%s): 평균 IC > %g 인 팩터 없음(유효 %d/%d) — 전체로 후퇴",
            pd.Timestamp(end).date(),
            min_ic,
            len(scores),
            len(panels),
        )
    return picked or list(panels)  # 아무것도 통과 못하면 전체 사용


def _residualize(candidates: np.ndarray, selected: np.ndarray) -> np.ndarray:
    """같은 날짜의 횡단면에서 `candidates` 를 `selected` 에 회귀하고 잔차를 돌려준다.

    두 배열 모두 (종목 × 팩터) 이며, 후보마다 **고른 팩터 전부와 그 후보가 함께 관측된
    종목**만 쓴다. 한쪽만 있는 종목을 0 으로 채우면 없는 정보를 만들어내는 것이다.
    예전 DataFrame 판(날짜마다 concat·레이블 setitem, B-12)과 같은 행을 같은 순서로
    회귀하므로 값이 같다.

    Args:
        candidates: (종목 × 후보 팩터) 한 날짜의 정규화 스코어.
        selected: (종목 × 이미 고른 팩터) 같은 날짜의 정규화 스코어. 절편과 함께 설명변수.

    Returns:
        candidates 와 같은 모양의 OLS 잔차. 회귀에 쓸 종목이
        `MIN_CROSS_SECTION_FOR_REGRESSION` 미만인 열은 NaN.
    """
    out = np.full(candidates.shape, np.nan)
    sel_ok = ~np.isnan(selected).any(axis=1)
    if sel_ok.sum() < MIN_CROSS_SECTION_FOR_REGRESSION:
        return out

    rows = np.flatnonzero(sel_ok)
    # 절편 — 평균 차이는 중복이 아니다
    x = np.column_stack([np.ones(len(rows)), selected[rows]])
    for col in range(candidates.shape[1]):
        y = candidates[rows, col]
        ok = ~np.isnan(y)
        if ok.sum() < MIN_CROSS_SECTION_FOR_REGRESSION:
            continue
        beta, *_ = np.linalg.lstsq(x[ok], y[ok], rcond=None)
        out[rows[ok], col] = y[ok] - x[ok] @ beta
    return out


def select_factors_residual(
    panels: dict[str, pd.DataFrame],
    forward_returns: pd.DataFrame,
    end: pd.Timestamp,
    *,
    k: int = 5,
    min_ic: float = 0.0,
    min_months: int = 36,
    lag: int = DEFAULT_LAG,
) -> list[str]:
    """**잔차 기여도**로 고르는 전진 선택 — 중복을 빼고 남는 정보만 센다.

    왜 필요한가 (실측): 개별 IC 상위 6개를 고르는 방식(`select_factors`)은
    19개 폴드 전부에서 가치·품질 팩터만 뽑았고, 성장 팩터 4종은 **한 번도**
    선택되지 않았다. 그런데 성장을 포함한 고정 조합이 더 좋았다
    (CAGR 16.90% vs 15.83%).

    개별 IC 는 팩터를 하나씩 세워놓고 재는 자다. 가치·품질 팩터는 서로 비슷한
    종목을 고르므로 IC 가 높아도 **새로 더하는 정보는 적다.** IC 순으로 자르면
    겹치는 것들이 자리를 다 차지하고 다른 축이 통째로 사라진다.

    그래서 한 개씩 고르되, 매번 **이미 고른 것들에 회귀하고 남은 잔차**의 IC 로
    다음을 정한다. 첫 팩터는 개별 IC 최대, 그 다음부터는 기여도 최대다.
    기여도가 NaN 인 후보는 비교에서 뺀다(SEL-1 — 예전에는 첫 후보가 NaN 이면 그것이
    `max` 로 뽑혀 다른 후보에 양의 기여도가 있어도 멈췄다). 남은 최대 기여도가
    `min_ic` 이하이거나 유효한 후보가 없으면 그 자리에서 멈춘다.

    Args:
        panels: {팩터명: (date × ticker) 스코어 패널}. 날짜별 랭크 정규화 후 회귀한다.
        forward_returns: 같은 그리드의 순방향 수익. 월간 이상 그리드만 받는다.
        end: 학습 구간의 끝 — 이 이후 데이터는 보지 않는다.
        k: 고를 팩터 수 상한.
        min_ic: 기여도(잔차 IC 평균)가 이 값 이하면 선택을 멈춘다.
        min_months: 그리드 행이 이보다 적으면 선택하지 않고 전체를 쓴다. 후보별로도 유효
            (NaN 아닌) IC 가 이보다 적으면 근거 없음으로 보고 고르지 않는다.
        lag: IC 확정 지연(그리드 행). 최근 lag 개 날짜를 잘라낸다.

    Returns:
        팩터명 리스트. 근거가 부족하면 **전체 목록**(= 1/N 후퇴, 사유를 경고로 남긴다).
        panels 가 비었으면 빈 리스트.

    Raises:
        ValueError: 그리드가 월간보다 촘촘할 때(`_usable_dates`).
    """
    from opt_portfolio.factor.portfolio.score import rank_normalize
    from opt_portfolio.factor.research.ic import rank_ic

    if not panels:
        return []

    usable = _usable_dates(forward_returns, end, lag)
    if len(usable) < min_months:
        logger.warning(
            "팩터 선택(residual, ≤%s): 확정 IC %d개 < min_months %d — 전체 %d개로 후퇴",
            pd.Timestamp(end).date(),
            len(usable),
            min_months,
            len(panels),
        )
        return list(panels)

    fwd = forward_returns.loc[usable]
    # 잔차를 재려면 스케일이 같아야 한다 — 회귀계수가 단위 차이를 흡수해버리면
    # "겹친다"와 "크다"를 구분할 수 없다.
    normalized = {name: rank_normalize(p.reindex(usable)) for name, p in panels.items()}

    # 잔차 회귀는 numpy 배열로 한다(B-12). 종목 축은 전 패널의 합집합.
    tickers = pd.Index([])
    for p in normalized.values():
        tickers = p.columns if tickers.empty else tickers.union(p.columns, sort=False)
    arrays = {
        n: (p if p.columns.equals(tickers) else p.reindex(columns=tickers)).to_numpy(dtype=float)
        for n, p in normalized.items()
    }

    chosen: list[str] = []
    remaining = list(normalized)
    while remaining and len(chosen) < k:
        contribution: dict[str, float] = {}
        if not chosen:
            for n in remaining:
                contribution[n] = _mean_with_enough_obs(rank_ic(normalized[n], fwd), min_months)
        else:
            resid = np.full((len(remaining), len(usable), len(tickers)), np.nan)
            for i in range(len(usable)):
                sel = np.column_stack([arrays[n][i] for n in chosen])
                cand = np.column_stack([arrays[n][i] for n in remaining])
                resid[:, i, :] = _residualize(cand, sel).T
            for j, n in enumerate(remaining):
                frame = pd.DataFrame(resid[j], index=usable, columns=tickers)
                contribution[n] = _mean_with_enough_obs(rank_ic(frame, fwd), min_months)

        valid = {n: v for n, v in contribution.items() if pd.notna(v)}
        if not valid:
            break
        best = max(valid, key=lambda n: valid[n])
        if valid[best] <= min_ic:
            break
        chosen.append(best)
        remaining.remove(best)

    if not chosen:
        logger.warning(
            "팩터 선택(residual, ≤%s): 기여도 > %g 인 팩터 없음 — 전체 %d개로 후퇴",
            pd.Timestamp(end).date(),
            min_ic,
            len(panels),
        )
    return chosen or list(panels)


#: 선별 함수 시그니처 — (panels, forward_returns, end, *, k, …) → 고른 팩터명.
Selector = Callable[..., list[str]]

#: 설정 파일의 `select_method` 값 → 선별 함수. 조용히 기본값으로 후퇴하면 어느
#: 기준으로 돈 실험인지 알 수 없게 되므로 모르는 값은 거부한다 — 설정 로드 시점에
#: `validate_select_method` 로 검사한다(SEL-3). walk-forward 안에서 처음 터지면
#: 탐색기가 예외를 −inf 로 기록할 뿐 실험이 멈추지 않는다.
SELECTORS: dict[str, Selector] = {
    "ic": select_factors,
    "residual": select_factors_residual,
}


def validate_select_method(name: str) -> None:
    """`select_method` 설정값이 등록된 선별기인지 확인한다(SEL-3).

    설정을 읽는 쪽(`StrategyConfig` 로드)이 부른다 — 오타를 탐색 시작 전에 잡는다.

    Args:
        name: 설정 파일의 `select_method` 값.

    Raises:
        ValueError: `SELECTORS` 에 없는 이름일 때. 메시지에 가능한 값을 적는다.
    """
    if name not in SELECTORS:
        raise ValueError(
            f"알 수 없는 select_method {name!r} — 가능한 값: {', '.join(sorted(SELECTORS))}"
        )
