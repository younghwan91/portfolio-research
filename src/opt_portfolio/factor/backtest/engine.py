"""
횡단면 팩터 백테스트 엔진

체결 규약 (research/ic.py 의 forward_returns 와 동일해야 한다):
    신호: 리밸런싱일 t 의 종가까지의 정보
    체결: t+1 종가
    수익: t+1 → t+2 부터 새 비중으로 귀속

퀀트 관점:
- 세그먼트 사이 비중은 가격에 따라 드리프트한다. 이를 무시하고
  리밸런싱일 비중을 고정 적용하면 (특히 월간 이상 주기에서)
  수익률이 체계적으로 왜곡된다. 세그먼트별 누적곱으로 정확히 계산한다.
- 상장폐지 처리: 세그먼트 도중 가격이 사라진 종목은 마지막 관측가로
  청산했다고 가정하고 그 비중을 현금(수익률 0)으로 옮긴다. 다만 실적 사유 폐지
  (파산·규정 위반·자진 폐지)는 마지막 거래가에 팔 수 없다 — 폐지 다음 거래일에
  `PERFORMANCE_DELISTING_RETURN`(−30%, Shumway 1997)을 넣는다(`apply_delisting_returns`).
  넣지 않으면 폐지 직전 보유가 손실 없이 현금이 되어 낙관 쪽으로 기운다(#145).
  NaN 을 forward-fill 하면 폐지 종목이 '얼어붙은 가격'으로 살아남아
  생존 편향의 잔재가 된다.
- 일시 거래정지(가격 공백 뒤 재개)는 폐지와 다르다. 공백 동안은 수익 0 이지만
  재개일 수익률은 **마지막 관측가 대비**로 잡는다(`close_to_close_returns`). 옛 구현
  (`pct_change(fill_method=None)`)은 재개일 수익률을 NaN 으로 만들어 공백 동안의 가격
  변화를 통째로 버렸다(AUDIT A 1-13).
- 후보가 0 인 리밸런싱일(스코어·가격·유니버스가 비는 날)은 거래하지 않고 직전 보유를
  다음 리밸런싱까지 그대로 들고 간다(AUDIT A 1-14). 옛 구현은 그 기간을 수익 0 으로 두었다.
"""

from __future__ import annotations

import logging
import math
from collections import Counter
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from opt_portfolio.constants import RISK_FREE_RATE, TRADING_DAYS_PER_YEAR
from opt_portfolio.factor.backtest.costs import CostModel
from opt_portfolio.factor.portfolio.covariance import DegenerateCovarianceError
from opt_portfolio.factor.portfolio.weights import (
    DEFAULT_IR_SCALE,
    cap_sector_weights,
    compute_weights,
)

logger = logging.getLogger(__name__)

#: 공분산 기반 비중 스킴이 요구하는 최소 트레일링 관측 일수
MIN_COV_OBS = 60

#: 트레일링 수익률 창(공분산·변동성)을 쓰는 비중 스킴. `equal`·`value` 는 창이 필요 없다.
COVARIANCE_SCHEMES = frozenset({"inverse_vol", "risk_parity", "hrp", "mvo", "black_litterman"})

#: 타이밍 익스포저의 적용 지연(거래일). 판정은 t 종가, 체결은 종목 신호와 같은 t+1 종가, 새 노출의
#: 수익은 t+1 → t+2 부터다 — 그래서 2. 옛 값 1 은 판정한 그날 종가에 체결한 셈이라 종목 신호보다
#: 하루 빨랐다(#100 리뷰 M4, #145). 낙관 쪽 어긋남이다: 이탈 신호가 뜬 날의 하락을 피한다.
EXPOSURE_LAG_DAYS = 2

#: 비중 합계 1 검사의 허용 오차 (`_drift_segment`).
WEIGHT_SUM_TOL = 1e-6


#: 실적 사유 상장폐지의 폐지 수익률 — 마지막 거래가 대비. Shumway(1997)가 CRSP 에서 잰 NYSE·AMEX
#: 실적 사유 폐지의 평균 −30% 를 쓴다(나스닥은 −55% 로 더 나쁘다, Shumway·Warther 1999). 넣지 않으면
#: 폐지 종목이 마지막 거래가에 팔린 것으로 남는다 — 낙관 쪽이다 (#145).
PERFORMANCE_DELISTING_RETURN = -0.30

#: 폐지 이벤트가 마지막 관측가 뒤 이 날짜 수(달력일) 안에 있어야 폐지로 본다. 벤더 실측: 폐지 이벤트
#: 날짜가 마지막 거래일과 같다(18,226건 전부, 2026-12 재측정 스토어). 구간을 --end 로 자른 경우처럼
#: 마지막 관측이 폐지가 아니면 넣지 않는다.
DELISTING_MATCH_DAYS = 14


def apply_delisting_returns(
    returns: pd.DataFrame,
    close: pd.DataFrame,
    delistings: pd.DataFrame,
    rate: float = PERFORMANCE_DELISTING_RETURN,
) -> int:
    """실적 사유 폐지 종목의 폐지 다음 거래일 수익률을 `rate` 로 채운다 (제자리 수정).

    `close_to_close_returns` 는 폐지 뒤를 NaN 으로 두고, 엔진은 NaN 을 수익 0(현금)으로 본다 —
    즉 마지막 거래가에 팔았다고 가정한다. 파산·규정 위반으로 폐지된 종목은 그 값에 팔 수 없다.
    마지막 관측 다음 행(그 종목의 첫 NaN)에 `rate` 를 넣으면 보유 비중이 그만큼 줄어든 채 현금이
    된다. 인수합병 폐지는 마지막 거래가가 인수가에 수렴하므로 넣지 않는다.

    Args:
        returns: `close_to_close_returns(close)` — 제자리에서 고친다.
        close: 같은 모양의 수정 종가.
        delistings: `ticker` 인덱스, `date`(폐지일)·`kind` 열. kind 가 "performance" 인 행만 쓴다.
        rate: 넣을 폐지 수익률.

    Returns:
        수익률을 넣은 종목 수.

    Raises:
        ValueError: returns 와 close 의 모양이 다를 때.
    """
    if returns.shape != close.shape or not returns.columns.equals(close.columns):
        raise ValueError("returns 와 close 의 모양·열이 다르다 — 같은 close 에서 만들 것")
    perf = delistings[delistings["kind"] == "performance"]
    perf = perf[perf.index.isin(close.columns)]
    if perf.empty:
        return 0
    calendar = close.index
    applied = 0
    for ticker, date in pd.to_datetime(perf["date"]).items():
        col = close.columns.get_loc(ticker)
        last = close.iloc[:, col].last_valid_index()
        if last is None or not last <= date <= last + pd.Timedelta(days=DELISTING_MATCH_DAYS):
            continue
        pos = int(calendar.searchsorted(last)) + 1
        if pos >= len(calendar):
            continue
        returns.iat[pos, col] = rate
        applied += 1
    if applied:
        logger.info(
            "실적 사유 상장폐지 %d종목: 폐지 다음 거래일 수익률 %.0f%% 를 넣었다 (후보 %d종목)",
            applied,
            rate * 100,
            len(perf),
        )
    return applied


def close_to_close_returns(close: pd.DataFrame) -> pd.DataFrame:
    """종가 패널의 일별 수익률 — 일시 공백 뒤 재개일은 마지막 관측가 대비로 잰다.

    `r_t = close_t / close_{s} − 1`, s 는 t 이전의 마지막 관측일이다. 공백 당일(가격 NaN)과
    상장 전·폐지 후는 NaN 이다 — 폐지 후 가격을 forward-fill 해 살려 두지 않는다. 재개일의
    수익률은 공백 동안의 가격 변화 전체이고, 재개일 종가가 실현된 그날 귀속되므로 미래 정보가
    아니다. `pct_change(fill_method=None)` 는 재개일을 NaN 으로 만들어 그 갭을 버렸다
    (AUDIT A 1-13). 파이프라인처럼 `run_backtest(returns=...)` 로 수익률을 미리 만들어 넘기는
    호출자도 이 함수를 써야 엔진 기본 경로와 숫자가 같다.

    Args:
        close: (date × ticker) 수정 종가. 결측은 NaN.

    Returns:
        같은 모양의 일별 수익률 프레임.
    """
    return close / close.ffill().shift(1) - 1.0


@dataclass(frozen=True)
class BacktestConfig:
    """전략 정의 — 이 객체의 필드들이 곧 PO 의 탐색 공간이다.

    Attributes:
        n_stocks: 리밸런싱마다 담을 종목 수 (상위 N).
        rebalance: pandas resample 주기 — 'ME' 월말 | 'QE' 분기말 | 'W-FRI' 주간.
        weighting: 비중 스킴 이름 (`portfolio.weights.SCHEMES` 중 하나).
        max_weight: 종목당 비중 상한.
        cov_window: 공분산 추정에 쓰는 트레일링 관측 일수. 공분산 스킴이면
            `MIN_COV_OBS` 이상이어야 한다.
        cost: 거래비용 모델.
        ir_scale: z-score 1 단위당 연간 기대 초과수익 (MVO/BL 전용). 기본값은
            `portfolio.weights.DEFAULT_IR_SCALE` 한 곳에서 온다.
        view_confidence: 팩터 view 신뢰도 (BL 전용).
        max_sector_weight: 섹터 비중 상한. 1.0 이면 제약 없음.
        hold_multiple: 매매 유예구간 배수. 1.0 이면 밴드 없음.
    """

    n_stocks: int = 20
    rebalance: str = "ME"  # 'ME' 월말 | 'QE' 분기말 | 'W-FRI' 주간
    weighting: str = "equal"
    max_weight: float = 0.10
    cov_window: int = TRADING_DAYS_PER_YEAR
    cost: CostModel = field(default_factory=CostModel)
    ir_scale: float = DEFAULT_IR_SCALE  # MVO/BL 전용
    view_confidence: float = 0.5  # BL 전용
    #: 섹터 비중 상한. 1.0 이면 제약 없음. 팩터를 섹터 중립화해도 상위 N
    #: 선정 결과는 한 섹터에 몰릴 수 있고, 그건 의도하지 않은 매크로 베팅이다.
    max_sector_weight: float = 1.0
    #: 매매 유예구간. 상위 n_stocks 안에 들면 사고, n_stocks×hold_multiple
    #: 밖으로 밀려야 판다. 1.0 이면 밴드 없음(매 리밸런싱 상위 N 재선정).
    #: 순위가 문턱 근처에서 진동하는 종목을 반복 매매하는 낭비를 없앤다.
    hold_multiple: float = 1.0

    def __post_init__(self) -> None:
        """필드 값을 검증한다.

        Raises:
            ValueError: hold_multiple 이 1.0 미만일 때 (청산 문턱이 진입보다 좁다),
                또는 공분산 스킴인데 cov_window 가 MIN_COV_OBS 미만일 때.
        """
        if self.hold_multiple < 1.0:
            raise ValueError(
                f"hold_multiple 은 1.0 이상이어야 합니다 (받은 값 {self.hold_multiple}). "
                "청산 문턱이 진입보다 좁으면 밴드가 아니라 잡음이 된다."
            )
        # 리뷰 EN-14: 창이 MIN_COV_OBS 보다 짧으면 공분산 스킴이 매 리밸런싱 조용히
        # 동일가중으로 폴백한다 — 'hrp 로 돌렸다'고 믿은 실험이 실제로는 equal 이 된다.
        if self.weighting in COVARIANCE_SCHEMES and self.cov_window < MIN_COV_OBS:
            raise ValueError(
                f"cov_window={self.cov_window} 는 '{self.weighting}' 스킴의 최소 관측 "
                f"{MIN_COV_OBS} 보다 짧다 — 매 리밸런싱이 동일가중으로 폴백한다."
            )


@dataclass
class BacktestResult:
    """백테스트 한 번의 산출물.

    Attributes:
        returns: 일별 순수익률 (비용 차감 후, 타이밍 익스포저 적용 후). 평가 구간 인덱스.
        equity: 누적 자산 `cumprod(1 + returns)`. 첫 값은 1.0 이 아니라 1+r₀ 이다 —
            낙폭은 `stats()` 가 원금 1.0 을 앞에 붙여 따로 잰다.
        holdings: 리밸런싱(신호)일 × 종목 목표비중. 미보유는 0.
        turnover: 실제로 거래한 리밸런싱(신호)일별 편도 회전율 —
            max(Σ매수, Σ매도) × 체결일 노출. 현금에서 전량 매수하면 1.0, 노출 0 이라
            체결하지 않은 리밸런싱은 0 이다. 노출 전환(타이밍) 거래는 넣지 않는다.
        exposure: 적용된 타이밍 익스포저 (1일 시프트 후). 평가 구간 인덱스.
    """

    returns: pd.Series  # 일별 순수익률 (비용 차감 후)
    equity: pd.Series  # 누적 자산 cumprod(1 + returns)
    holdings: pd.DataFrame  # 리밸런싱일 × 종목 목표비중
    turnover: pd.Series  # 리밸런싱일별 편도 회전율
    exposure: pd.Series  # 적용된 타이밍 익스포저

    def stats(
        self,
        periods_per_year: int = TRADING_DAYS_PER_YEAR,
        risk_free_rate: float = RISK_FREE_RATE,
    ) -> dict[str, float]:
        """성과 요약 — `05-math-spec.md` '지표 규약' 을 따른다.

        Sharpe·Sortino 는 `walkforward.annualized_sharpe` 와 같은
        초과수익 규약(`constants.RISK_FREE_RATE` 차감)을 따른다 — 규약이 갈리면
        `backtest` 와 `optimize` 의 숫자를 나란히 놓을 수 없다.

        - Sortino 하방편차는 반편차 `√(mean(min(r − MAR, 0)²))` 다. MAR = rf/ann, 나누는 수는
          전체 관측 수 T 다(리뷰 EN-11: 옛 구현은 음수 수익만의 표본표준편차라 손실 크기가
          고르면 Sortino 가 부풀고 음수가 하나면 NaN 이었다). 하방편차 0 이면 NaN.
        - MDD 는 원금 E₀ = 1 을 곡선 앞에 붙여 잰다(옛 구현은 1+r₀ 에서 시작해 첫날 손실이
          빠졌다). 0 이하, 음수 부호.
        - 자산이 0 이하로 떨어지면(전손) total_return·CAGR·MDD 를 모두 −1 로 둔다.
        - Calmar 는 MDD = 0 이면 NaN 이다.

        Args:
            periods_per_year: 연율화 계수 (연간 관측 수).
            risk_free_rate: 연 무위험 이자율 (소수). 기간당 rf/periods_per_year 를 뺀다.

        Returns:
            {지표명: 값} — total_return, cagr, ann_vol, sharpe, sortino,
            max_drawdown, calmar, avg_turnover, n_rebalances. 정의되지 않는 지표는 NaN.
            유효 수익률 관측이 2개 미만이면 빈 dict.
        """
        r = self.returns.dropna()
        if len(r) < 2:
            return {}
        ann = periods_per_year
        root_ann = float(np.sqrt(ann))
        values = r.to_numpy(dtype=float)
        excess = values - risk_free_rate / ann

        # 원금 시점 E₀ = 1 을 붙인 자산곡선 (05-math-spec '지표 규약')
        equity = np.concatenate(([1.0], np.cumprod(1.0 + values)))
        if bool((equity <= 0.0).any()):
            # 전손 — 음수 자산의 분수 거듭제곱(복소수)이나 −100% 미만 낙폭을 만들지 않는다
            total_return = cagr = max_dd = -1.0
        else:
            final = float(equity[-1])
            total_return = final - 1.0
            cagr = float(final ** (ann / len(values))) - 1.0
            max_dd = float((equity / np.maximum.accumulate(equity) - 1.0).min())

        sd = float(values.std(ddof=1))
        downside = float(np.sqrt(np.mean(np.minimum(excess, 0.0) ** 2)))
        mean_excess = float(excess.mean())
        return {
            "total_return": total_return,
            "cagr": cagr,
            "ann_vol": sd * root_ann,
            "sharpe": mean_excess / sd * root_ann if sd > 0 else np.nan,
            "sortino": mean_excess / downside * root_ann if downside > 0 else np.nan,
            "max_drawdown": max_dd,
            "calmar": cagr / abs(max_dd) if max_dd < 0 else np.nan,
            "avg_turnover": float(self.turnover.mean()),
            "n_rebalances": int(len(self.turnover)),
        }


def rebalance_dates(calendar: pd.DatetimeIndex, freq: str) -> pd.DatetimeIndex:
    """캘린더에서 주기별 마지막 거래일을 뽑는다.

    Args:
        calendar: 거래일 인덱스.
        freq: pandas resample 주기 문자열 ('ME', 'QE', 'W-FRI' 등).

    Returns:
        주기마다 calendar 안의 마지막 거래일. 거래일이 없는 주기는 빠진다.
    """
    s = pd.Series(calendar, index=calendar)
    return pd.DatetimeIndex(s.resample(freq).last().dropna().to_numpy())


def run_backtest(
    close: pd.DataFrame,
    scores: pd.DataFrame,
    config: BacktestConfig,
    *,
    universe: pd.DataFrame | None = None,
    market_caps: pd.DataFrame | None = None,
    exposure: pd.Series | None = None,
    sectors: pd.Series | None = None,
    start: pd.Timestamp | None = None,
    end: pd.Timestamp | None = None,
    returns: pd.DataFrame | None = None,
    adv_dollars: pd.DataFrame | None = None,
) -> BacktestResult:
    """횡단면 팩터 전략을 백테스트한다.

    리밸런싱 신호일마다 상위 종목을 고르고(유예구간 적용) 비중을 정해 다음 거래일
    종가에 체결한 뒤, 다음 체결일까지 비중 드리프트를 반영해 수익을 귀속한다.
    리밸런싱 비용은 체결일에, 노출 전환 비용은 적용일에 차감한다. 후보가 0 인
    신호일은 거래 없이 직전 보유를 다음 신호일까지 이어 간다(A 1-14). 비중 폴백·
    후보 0 신호일은 호출마다 한 줄 경고로 모아 남긴다.

    Args:
        close: 일별 수정 종가 (date × ticker). 상장폐지 종목은 폐지 이후 NaN.
        scores: 합성 스코어 패널 — composite_score() 결과. 클수록 좋음.
        config: 전략 정의 (종목 수·주기·비중 스킴·비용 등).
        universe: 불리언 마스크 (date × ticker). 없으면 스코어 관측 = 편입 가능.
        market_caps: 시총 패널 (date × ticker). 'value'·BL 스킴이 신호일 행을 쓴다.
        exposure: 타이밍 익스포저 (판정일 기준). 내부에서 `EXPOSURE_LAG_DAYS`(2)일 시프트해
            적용한다 — t 종가 판정, t+1 종가 체결, t+2 수익부터 (종목 신호와 같다).
            첫 체결 이후의 전환은 |Δexposure| × `cost.linear_rate` 를 적용일에 문다.
        sectors: (ticker → 섹터) 시리즈. config.max_sector_weight < 1 일 때 섹터 상한에 쓴다.
        start: 평가 구간 시작. 신호·공분산은 구간 밖 과거를 쓸 수 있다.
            start 가 신호일이 아니면 구간 첫날을 신호일로 넣어 첫날부터 편입한다.
        end: 평가 구간 끝 (포함).
        returns: `close_to_close_returns(close)` 를 미리 계산해 둔 것. 파라미터와 무관하니
            walk-forward 처럼 같은 close 로 수백 번 부르는 쪽에서 넘기면 된다
            (풀 히스토리에서 이 프레임 하나가 500MB 다 — 호출마다 새로 만들면
            그만큼을 매번 할당하고 버린다). 인덱스가 close 와 같아야 한다.
        adv_dollars: (date × ticker) 트레일링 평균 거래대금(USD). `cost` 의 √충격항
            (impact_coeff·portfolio_value > 0)이 켜져 있으면 필수다 — 신호일 이하 가장
            최근 행을 그 리밸런싱의 ADV 로 쓴다. 꺼져 있으면 쓰지 않는다.

    Returns:
        평가 구간의 BacktestResult.

    Raises:
        ValueError: 평가 구간의 거래일이 3일 미만일 때, returns 인덱스가 close 와 다를 때,
            √충격 비용이 켜져 있는데 adv_dollars 가 없을 때.
    """
    calendar = close.index
    if returns is None:
        rets = close_to_close_returns(close)
    else:
        # 세그먼트를 위치로 자르므로(B-6) 날짜 축이 정확히 같아야 한다
        if not returns.index.equals(calendar):
            raise ValueError("returns 인덱스가 close 인덱스와 다르다 — 같은 close 에서 만들 것")
        rets = returns
    # 리뷰 CO-1: 엔진이 ADV 를 넘기지 않아 √충격 비용이 조용히 0 이었다 (CLAUDE.md §1-b)
    if config.cost.impact_enabled and adv_dollars is None:
        raise ValueError(
            "√충격 비용(impact_coeff·portfolio_value > 0)이 켜져 있는데 adv_dollars 가 없다 — "
            "트레일링 거래대금 패널을 넘기거나 impact_coeff=0 으로 끈다."
        )

    span = calendar
    if start is not None:
        span = span[span >= start]
    if end is not None:
        span = span[span <= end]
    if len(span) < 3:
        raise ValueError("평가 구간이 너무 짧습니다")

    rb_dates = rebalance_dates(pd.DatetimeIndex(span), config.rebalance)
    rb_dates = rb_dates[rb_dates < span[-1]]  # 마지막 날 신호는 체결 불가
    # 평가 구간(walk-forward test 폴드)이 신호일이 아닌 날에 시작하면 첫 신호일까지
    # 보유가 없어 수익 0 으로 이어 붙는다 — 공식 OOS 가 데이터 시작일에 따라 달라진다.
    # 구간 첫날을 신호일로 넣어 한 번 편입한다. _select 는 그날 이전의 가장 최근
    # 스코어(searchsorted)만 쓰고 체결은 다음 거래일이므로 미래 정보가 섞이지 않는다.
    if start is not None and (len(rb_dates) == 0 or rb_dates[0] > span[0]):
        rb_dates = pd.DatetimeIndex([span[0], *rb_dates])

    # 익스포저: 판정일 t → 체결 t+1 종가 → 수익 t+2 부터 (종목 신호와 같은 규약, #145)
    exp_applied = (
        exposure.reindex(calendar).ffill().shift(EXPOSURE_LAG_DAYS).fillna(1.0)
        if exposure is not None
        else pd.Series(1.0, index=calendar)
    )

    port_ret = pd.Series(0.0, index=span)
    holdings_log: dict[pd.Timestamp, pd.Series] = {}
    turnover_log: dict[pd.Timestamp, float] = {}
    current_w = pd.Series(dtype=float)  # 직전 세그먼트 종료 시점의 드리프트 비중

    held: pd.Index = pd.Index([])  # 직전 리밸런싱에서 담은 종목 (밴드 판정용)
    first_exec: pd.Timestamp | None = None  # 처음 포지션을 담은 체결일 (노출 전환 비용 기준)
    fallbacks: Counter[str] = Counter()  # 비중 폴백 사유별 횟수 (호출 끝에 한 줄 경고)
    empty_signals: list[pd.Timestamp] = []  # 후보 0 인 신호일

    # 밴드를 적용하려면 후보를 넉넉히 뽑아야 한다 — n 만 뽑으면 밴드 안에
    # 남아 있는 보유 종목이 후보에서 이미 잘려 나간다. 풀 크기와 밴드 폭은 같은
    # 반올림 규칙(`band_rank`)을 쓴다 (리뷰 EN-9: int 내림과 round 가 갈라 밴드 안
    # 경계 종목이 풀에서 잘렸다).
    pool_size = max(config.n_stocks, band_rank(config.n_stocks, config.hold_multiple))

    for i, signal_date in enumerate(rb_dates):
        selected = _select(scores, close, universe, signal_date, pool_size)
        if not selected.empty:
            selected = select_with_band(selected, held, config.n_stocks, config.hold_multiple)
        trade = not selected.empty
        if not trade:
            # 후보 0 (A 1-14): 팔 근거도 살 대상도 없다 — 거래하지 않고 직전 보유를 이어 간다.
            # 옛 구현은 continue 로 이 세그먼트를 통째로 빠뜨려 보유 중인데 수익 0 이었다.
            empty_signals.append(signal_date)
            if current_w.empty:
                continue
            new_w = current_w
        else:
            held = selected.index
            new_w = _weights_for(
                selected, rets, market_caps, signal_date, config, sectors, fallbacks
            )

        # 체결일: 신호 다음 거래일
        pos = calendar.searchsorted(signal_date) + 1
        if pos >= len(calendar):
            break
        exec_date = calendar[pos]

        # 세그먼트: 체결 다음날부터 다음 체결일까지 새 비중으로 수익 귀속.
        # 위치 [pos+1, next_pos] 는 옛 불리언 마스크 (exec, calendar[next_pos]] 와 같다 (B-6).
        next_signal = rb_dates[i + 1] if i + 1 < len(rb_dates) else span[-1]
        next_pos = min(calendar.searchsorted(next_signal) + 1, len(calendar) - 1)

        if trade:
            delta = new_w.sub(current_w, fill_value=0.0)
            traded = delta.abs()
            holdings_log[signal_date] = new_w
            if first_exec is None:
                first_exec = exec_date
            # 비용은 체결일 수익률에서 차감 (비용 계산은 Σ|Δw| 그대로)
            if exec_date in port_ret.index:
                adv_row = _row_asof(adv_dollars, signal_date) if adv_dollars is not None else None
                port_ret.loc[exec_date] -= config.cost.rebalance_cost(traded, adv_row)
            # 보고 회전율 (리뷰 EN-12): 편도 = max(Σ매수, Σ매도) — 현금에서 전량 매수가
            # 0.5 가 아니라 1.0 이다. 체결일 노출을 곱해 노출 0 (체결 없음)이면 0 이다.
            side = max(float(delta.clip(lower=0.0).sum()), float((-delta).clip(lower=0.0).sum()))
            turnover_log[signal_date] = side * float(exp_applied.loc[exec_date])

        if next_pos <= pos:
            current_w = new_w
            continue

        seg_ret, current_w = _drift_segment(new_w, _segment_returns(rets, new_w, pos, next_pos))
        common = seg_ret.index.intersection(port_ret.index)
        port_ret.loc[common] += seg_ret.loc[common]

    if empty_signals:
        logger.warning(
            "후보 0 인 리밸런싱일 %d회 (첫 날 %s) — 거래 없이 직전 보유를 이어 갔다. "
            "스코어·가격·유니버스가 그날 비었는지 확인할 것.",
            len(empty_signals),
            empty_signals[0].date(),
        )
    if fallbacks:
        logger.warning(
            "비중 스킴 '%s' 폴백 %s (리밸런싱 %d회 중) — short_window: 결측 없는 관측 "
            "< %d일 → equal, degenerate_cov: 무변동 종목 → equal, missing_caps: 시총 없음 → "
            "동일가중 사전분포.",
            config.weighting,
            dict(fallbacks),
            len(turnover_log),
            MIN_COV_OBS,
        )

    exp_span = exp_applied.reindex(span)
    net = port_ret * exp_span.to_numpy()
    # 노출 전환(200일 이평 타이밍 1↔0, 변동성 타게팅)은 포트폴리오 전체를 |Δexposure|
    # 만큼 사고판 것이다 — 리밸런싱과 같은 정가 선형 비용을 새 노출이 적용되는 날
    # 차감한다 (CLAUDE.md §1-b: 면제하면 타이밍 전략이 낙관 쪽으로 기운다).
    # 첫 체결일까지는 팔 것도 살 것도 없으므로 그 이후의 전환에만 문다. √충격 모델은
    # 여기에 적용하지 않는다(선형만) — 종목별 ADV 를 노출 단위 거래에 배분하지 않는다.
    # 노출이 일정하면 Δ=0 이라 결과가 이전과 정확히 같다.
    if first_exec is not None:
        exp_turn = exp_span.diff().abs().fillna(0.0)
        exp_turn = exp_turn.where(exp_span.index > first_exec, 0.0)
        net = net - exp_turn.to_numpy() * config.cost.linear_rate
    equity = (1.0 + net).cumprod()

    return BacktestResult(
        returns=net,
        equity=equity,
        holdings=pd.DataFrame(holdings_log).T.fillna(0.0),
        turnover=pd.Series(turnover_log, dtype=float),
        exposure=exp_applied.reindex(span),
    )


# ------------------------------------------------------------------ 내부


def band_rank(n: int, hold_multiple: float) -> int:
    """보유 유지 순위 문턱 — n × hold_multiple 을 반올림(0.5 는 올림)한 값.

    `run_backtest` 의 후보 풀 크기와 `select_with_band` 의 밴드 폭이 이 함수 하나를
    쓴다(리뷰 EN-9). 옛 구현은 풀을 `int()`(내림), 밴드를 `round()`(은행가 반올림)로
    잡아 `n=9, hold_multiple=1.5` 에서 풀 13·밴드 14 가 되어, 밴드 안 14위 보유 종목이
    풀에서 잘려 매도됐다.

    Args:
        n: 담을 종목 수.
        hold_multiple: 보유 유지 순위 배수.

    Returns:
        floor(n × hold_multiple + 0.5).
    """
    return math.floor(n * hold_multiple + 0.5)


def select_with_band(
    row: pd.Series,
    held: list[str] | pd.Index,
    n: int,
    hold_multiple: float = 1.0,
) -> pd.Series:
    """매매 유예구간을 적용한 상위 n 선정.

    보유 종목은 n×hold_multiple 위 안에 있으면 유지하고, 남는 자리를
    상위 신규 종목으로 채운다. `hold_multiple=1.0` 이면 단순 상위 n 이다.

    Args:
        row: (ticker → 스코어) 후보 시리즈. 클수록 좋음.
        held: 직전 리밸런싱에서 보유한 티커.
        n: 담을 종목 수.
        hold_multiple: 보유 유지 순위 배수 (≥ 1).

    Returns:
        선정된 종목의 (ticker → 스코어) 시리즈, 최대 n 개.
    """
    if hold_multiple <= 1.0 or len(held) == 0:
        return row.nlargest(n)

    keep_rank = band_rank(n, hold_multiple)
    incumbents = row.nlargest(keep_rank).index.intersection(pd.Index(held))
    incumbents = incumbents[:n]  # 정원 초과 시 스코어 높은 쪽 우선

    slots = n - len(incumbents)
    if slots <= 0:
        return row.loc[incumbents]
    challengers = row.drop(index=incumbents, errors="ignore").nlargest(slots)
    return row.loc[incumbents.union(challengers.index)].sort_values(ascending=False)


def _select(
    scores: pd.DataFrame,
    close: pd.DataFrame,
    universe: pd.DataFrame | None,
    date: pd.Timestamp,
    n: int,
) -> pd.Series:
    """신호일 기준 상위 n 종목의 스코어. 거래 가능(가격 존재) 종목만.

    신호일에 스코어 행이 없으면 그 이전의 가장 최근 스코어 행을 쓴다.

    Args:
        scores: (date × ticker) 합성 스코어 패널.
        close: (date × ticker) 종가. 신호일에 가격이 있는 종목만 남긴다.
        universe: (date × ticker) 불리언 편입 마스크. 신호일 행이 있어야 한다(일별 격자).
        date: 신호일.
        n: 뽑을 종목 수.

    Returns:
        (ticker → 스코어) 상위 n 시리즈. 쓸 수 있는 스코어가 없으면 빈 시리즈.

    Raises:
        ValueError: universe 가 주어졌는데 신호일 행이 없을 때. 옛 구현은 이때 유니버스
            필터(시총·주가·거래대금 하한)를 조용히 건너뛰었다(리뷰 EN-10).
    """
    if date not in scores.index:
        loc = scores.index.searchsorted(date, side="right") - 1
        if loc < 0:
            return pd.Series(dtype=float)
        date_eff = scores.index[loc]
    else:
        date_eff = date

    row = scores.loc[date_eff].dropna()
    tradeable = close.loc[date].dropna().index
    row = row[row.index.isin(tradeable)]

    if universe is not None:
        if date not in universe.index:
            raise ValueError(
                f"유니버스 마스크에 신호일 {pd.Timestamp(date).date()} 행이 없다 — 필터를 "
                "건너뛰지 않는다. 일별 격자 마스크(build_universe)를 넘기거나 신호일에 맞춰 둘 것."
            )
        allowed = universe.loc[date]
        row = row[row.index.isin(allowed.index[allowed.fillna(False)])]

    return row.nlargest(n)


def _weights_for(
    selected: pd.Series,
    rets: pd.DataFrame,
    market_caps: pd.DataFrame | None,
    date: pd.Timestamp,
    config: BacktestConfig,
    sectors: pd.Series | None = None,
    fallbacks: Counter[str] | None = None,
) -> pd.Series:
    """선정 종목의 목표 비중을 정한다.

    신호일까지의 트레일링 수익률로 비중 스킴을 돌린다. 공분산 스킴(`COVARIANCE_SCHEMES`)에
    결측 없는 공통 관측이 MIN_COV_OBS 미만이거나 무변동 종목 때문에 공분산이 퇴화하면
    (`DegenerateCovarianceError`, AUDIT A 1-10) 동일가중으로 폴백한다 — walk-forward 초기
    구간이나 한 종목 때문에 실험 전체가 무산되지 않게 하되, 사유를 `fallbacks` 에 센다.
    `value` 는 창이 필요 없으므로 창 길이로 폴백하지 않는다(옛 구현은 신규 상장 한 종목만
    있어도 value 를 equal 로 바꿨다 — `holdings.py` 와 같은 조건으로 맞춘다). 섹터 상한은
    마지막에 종목 상한(`max_weight`)과 함께 적용한다.

    Args:
        selected: (ticker → 스코어) 선정 종목.
        rets: (date × ticker) 일별 수익률.
        market_caps: (date × ticker) 시총 패널. 신호일 행이 있으면 쓴다.
        date: 신호일.
        config: 전략 정의 (스킴·상한·창 길이 등).
        sectors: (ticker → 섹터) 시리즈. 섹터 상한에 쓴다.
        fallbacks: 폴백 사유별 횟수를 더할 카운터 (short_window·degenerate_cov·
            missing_caps). None 이면 세지 않는다.

    Returns:
        selected 인덱스의 (ticker → 비중) 시리즈.
    """
    names = selected.index
    counter: Counter[str] = fallbacks if fallbacks is not None else Counter()

    scheme = config.weighting
    complete = rets.loc[:date, names].tail(config.cov_window).dropna(how="any")
    if scheme in COVARIANCE_SCHEMES and len(complete) < MIN_COV_OBS:
        counter["short_window"] += 1
        scheme = "equal"

    caps = None
    if market_caps is not None and date in market_caps.index:
        caps = market_caps.loc[date, market_caps.columns.intersection(names)]
    has_caps = caps is not None and bool((pd.to_numeric(caps, errors="coerce") > 0).any())
    if scheme in ("value", "black_litterman") and not has_caps:
        # 리뷰 EN-14: 시총 행이 없는 날 value 는 조용히 동일가중이 된다
        counter["missing_caps"] += 1

    kwargs = {}
    if scheme in ("mvo", "black_litterman"):
        kwargs["ir_scale"] = config.ir_scale
    if scheme == "black_litterman":
        kwargs["view_confidence"] = config.view_confidence

    try:
        raw = compute_weights(
            scheme,
            complete,
            selected,
            max_weight=config.max_weight,
            market_caps=caps,
            **kwargs,
        )
    except DegenerateCovarianceError as exc:
        logger.warning(
            "%s: '%s' 공분산이 무변동 종목 %s 때문에 정의되지 않는다 — 이 리밸런싱은 "
            "동일가중으로 폴백한다 (AUDIT A 1-10).",
            pd.Timestamp(date).date(),
            scheme,
            list(exc.tickers),
        )
        counter["degenerate_cov"] += 1
        scheme = "equal"
        raw = compute_weights(scheme, complete, selected, max_weight=config.max_weight)
    weights = raw.reindex(names).fillna(1.0 / len(names) if scheme == "equal" else 0.0)
    # 섹터 상한은 비중 스킴과 무관하게 마지막에 적용한다 — 어떤 스킴을 쓰든
    # 쏠림은 같은 방식으로 막아야 한다. 종목 상한을 함께 넘겨야 섹터 재배분이
    # 받는 종목의 max_weight 를 넘지 않는다 (리뷰 WT-1).
    if config.max_sector_weight < 1.0 and sectors is not None:
        weights = cap_sector_weights(
            weights, sectors, config.max_sector_weight, max_weight=config.max_weight
        )
    return weights


def _row_asof(panel: pd.DataFrame, date: pd.Timestamp) -> pd.Series | None:
    """date 이하 가장 최근 행. 그런 행이 없으면 None.

    Args:
        panel: (date × ticker) 정렬된 패널.
        date: 기준일.

    Returns:
        그 행 시리즈, 또는 date 이전 행이 하나도 없으면 None.
    """
    loc = int(panel.index.searchsorted(date, side="right")) - 1
    return panel.iloc[loc] if loc >= 0 else None


def _segment_returns(
    rets: pd.DataFrame,
    w0: pd.Series,
    pos: int,
    next_pos: int,
) -> pd.DataFrame:
    """세그먼트 (pos, next_pos] 행 × 보유 종목 열만 위치로 잘라 낸다.

    옛 구현은 `calendar` 전체에 불리언 마스크(O(D))를 만들고 `rets.loc[seg]` 로 전 종목
    열(N≈2만)을 복사한 뒤 보유 열만 골랐다(AUDIT B-6). 값은 같다.

    Args:
        rets: (date × ticker) 일별 수익률. 인덱스가 엔진 calendar 와 같다.
        w0: 세그먼트 시작 비중 (ticker → 비중). 열 순서가 이 인덱스를 따른다.
        pos: 체결일 위치. 세그먼트는 그 다음 행부터다.
        next_pos: 세그먼트 마지막 행 위치 (포함).

    Returns:
        (세그먼트 날짜 × w0 종목) 수익률.

    Raises:
        KeyError: w0 종목이 rets 열에 없을 때.
    """
    cols = rets.columns.get_indexer(w0.index)
    if (cols < 0).any():
        missing = list(w0.index[cols < 0])
        raise KeyError(f"수익률 패널에 없는 보유 종목 {missing}")
    return rets.iloc[pos + 1 : next_pos + 1, cols]


def _drift_segment(
    w0: pd.Series,
    seg_rets: pd.DataFrame,
) -> tuple[pd.Series, pd.Series]:
    """세그먼트 내 일별 포트폴리오 수익률과 종료 시점 드리프트 비중.

    상장폐지(NaN 수익률) 종목은 그 시점부터 수익률 0 (현금 청산 가정).
    첫날 수익률 `V₀ − 1` 은 Σw0 = 1 을 전제한다 — 합이 1 보다 작으면 첫날에 가짜 손실
    −(1 − Σw0) 이 생기고 이후 1/Σw0 배 레버리지가 걸린다(리뷰 EN-13). 그래서 검사한다.

    Args:
        w0: 세그먼트 시작 비중 (ticker → 비중). 합계 1 (허용 오차 WEIGHT_SUM_TOL).
        seg_rets: 세그먼트 기간 (date × ticker) 일별 수익률.

    Returns:
        (일별 포트폴리오 수익률 시리즈, 세그먼트 종료 시점 드리프트 비중).

    Raises:
        ValueError: w0 의 합이 1 이 아닐 때.
    """
    total = float(w0.sum())
    if not abs(total - 1.0) <= WEIGHT_SUM_TOL:
        raise ValueError(
            f"세그먼트 시작 비중 합이 1 이 아니다 (Σw0 = {total!r}) — 현금 비중을 비중으로 "
            "넘기면 첫날 가짜 손실과 레버리지가 생긴다."
        )
    r = seg_rets[w0.index].fillna(0.0)
    growth = (1.0 + r).cumprod()
    value = growth.mul(w0, axis=1).sum(axis=1)  # 포트폴리오 가치 (시작 1.0)

    port_ret = value.pct_change()
    port_ret.iloc[0] = value.iloc[0] - 1.0

    end_w = growth.iloc[-1] * w0 / value.iloc[-1]
    return port_ret, end_w
