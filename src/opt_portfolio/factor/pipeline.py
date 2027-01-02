"""
전략 파이프라인 — 스토어부터 walk-forward PO 까지의 조립부

    PITStore.build_context()
        → FactorPipeline(ctx)
            → .run(config)                 # 단일 백테스트 (탐색 아님)
            → .evaluator(config)           # run_walk_forward 에 꽂는 클로저

퀀트 관점:
- 팩터 패널은 파라미터와 무관하므로 **한 번만** 계산해 캐시한다.
  PO 한 번에 수백 회 백테스트가 돌므로 여기가 성능의 전부다.
- 합성 스코어는 신호일(월말) 그리드로 샘플링한다 — 일별 전체 횡단면
  랭킹은 6,000종목 기준 수십 GB 연산인데, 엔진은 리밸런싱일 신호만 쓴다.
- evaluator 가 받는 파라미터 이름이 곧 PO 공간의 키다:
  `BACKTEST_PARAM_KEYS`(n_stocks / rebalance / weighting / max_weight /
  cov_window / ir_scale / view_confidence) 와 w_<팩터명> (팩터 가중치)
"""

from __future__ import annotations

import logging
import math
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, field, replace

import numpy as np
import pandas as pd

from opt_portfolio.constants import TRADING_DAYS_PER_MONTH
from opt_portfolio.factor.backtest.engine import (
    BacktestConfig,
    BacktestResult,
    close_to_close_returns,
    run_backtest,
)
from opt_portfolio.factor.backtest.timing import (
    combine_exposures,
    momentum_exposure,
    volatility_target_exposure,
)
from opt_portfolio.factor.dsl.context import MissingDataError, PanelContext
from opt_portfolio.factor.dsl.registry import REGISTRY, FactorSpec
from opt_portfolio.factor.optimize.search import Params
from opt_portfolio.factor.optimize.walkforward import Evaluator
from opt_portfolio.factor.portfolio.score import (
    DEFAULT_MIN_COVERAGE,
    composite_score,
    time_varying_composite,
)
from opt_portfolio.factor.research.ic import forward_returns_at, rank_ic
from opt_portfolio.factor.research.regime import (
    MIN_REGIME_IC_OBS,
    Regime,
    classify,
    ic_proportional_weights,
)
from opt_portfolio.factor.research.selection import SELECTORS, validate_select_method
from opt_portfolio.factor.universe.filters import (
    ADV_MIN_PERIODS,
    ADV_WINDOW_DAYS,
    UniverseConfig,
    build_universe,
)

logger = logging.getLogger(__name__)

#: BacktestConfig 로 그대로 전달되는 PO 파라미터 키 (space.json 검사도 이 집합을 쓴다)
BACKTEST_PARAM_KEYS = frozenset(
    {
        "n_stocks",
        "rebalance",
        "weighting",
        "max_weight",
        "cov_window",
        "ir_scale",
        "view_confidence",
    }
)

#: 팩터 가중치 PO 파라미터의 접두 — "w_<팩터명>"
_WEIGHT_PREFIX = "w_"

#: evaluator 가 유니버스·ADV·팩터 패널을 다 만든 뒤 ctx.daily 에서 놓는 일별 필드(감사 B-8).
#: 탐색 루프의 엔진은 close·mcap·수익률만 읽는다. 풀 폭에서 둘이 ≈2.5GB 다.
RELEASED_DAILY_FIELDS = ("closeunadj", "volume")

#: 합성 스코어 LRU 크기. 프레임 하나가 신호일 × 종목(풀 폭 ≈60MB)이다.
_SCORE_CACHE_SIZE = 4

#: 투자 가능 종목을 정하는 것 — (유니버스 설정, 제외할 벤치마크). 횡단면 계산의 캐시 키에 든다.
_EligibleKey = tuple[UniverseConfig, str]
#: 캐시 키 — (팩터명, 신호일 전체의 datetime64[ns] 바이트, 횡단면 범위 또는 None=패널 전체)
_PanelKey = tuple[str, bytes, _EligibleKey | None]
#: 캐시 키 — (팩터명들, signal_freq, (팩터명, 가중치) 쌍들 또는 None=균등, 횡단면 범위)
_ScoreKey = tuple[tuple[str, ...], str, tuple[tuple[str, float], ...] | None, _EligibleKey]
#: 캐시 키 — (해석된 팩터명들, 횡단면 범위, signal_freq, min_months, horizon)
_RegimeKey = tuple[tuple[str, ...], _EligibleKey, str, int, int]
#: 캐시 키 — (해석된 팩터명들, signal_freq, horizon, select_top_k, select_method, train_end,
#: 횡단면 범위)
_SelectionKey = tuple[tuple[str, ...], str, int, int, str, pd.Timestamp, _EligibleKey]

#: resolved_factors 가 이미 경고한 (팩터 목록, 구독) — 탐색 시도마다 같은 경고를 찍지 않는다.
_WARNED_UNSUBSCRIBED: set[tuple[tuple[str, ...], tuple[str, ...]]] = set()


#: 벤치마크 가격이 종목 가격보다 늦어도 되는 거래일 수. 넘으면 타이밍 판정을 하지 않는다.
BENCHMARK_MAX_LAG_DAYS = 5


def _ic_lag_rows(horizon: int) -> int:
    """IC 확정 지연을 월간 이상 그리드의 행 수로 — 순방향 수익 개월 수(올림) + 여유 1행.

    horizon 이 한 달(21거래일)이면 2 — `selection.DEFAULT_LAG` 와 같다.

    Args:
        horizon: 순방향 수익 보유기간(거래일). 1 이상.

    Returns:
        IC 를 쓰기 전에 잘라낼 그리드 행 수.

    Raises:
        ValueError: horizon 이 1 미만일 때.
    """
    if horizon < 1:
        raise ValueError(f"horizon 은 1 이상이어야 합니다 (받은 값 {horizon})")
    return -(-horizon // TRADING_DAYS_PER_MONTH) + 1


def _is_sub_monthly(freq: str) -> bool:
    """`freq` 그리드가 한 달에 날짜를 둘 이상 내는지 (주간·일별 등).

    Args:
        freq: pandas offset 문자열 (예: "ME", "W-FRI").

    Returns:
        월간보다 촘촘하면 True.

    Raises:
        ValueError: pandas 가 모르는 주기일 때.
    """
    probe = pd.date_range("2000-01-01", "2001-12-31", freq=freq)
    return bool(probe.to_period("M").has_duplicates)


def _check_factor_weights(factors: tuple[str, ...], weights: Mapping[str, float]) -> None:
    """설정의 factor_weights 가 factors 를 정확히 덮는지 확인한다(감사 A 1-9).

    Args:
        factors: 설정의 팩터 이름들.
        weights: {팩터명: 가중치}.

    Raises:
        ValueError: factors 에 없는 키(오타), 가중치가 빠진 팩터, 유한하지 않은 값,
            |합| 0 일 때. 옛 구현은 빠진 팩터를 조용히 가중 0 으로 돌렸다.
    """
    unknown = sorted(set(weights) - set(factors))
    missing = [n for n in factors if n not in weights]
    if unknown or missing:
        raise ValueError(
            f"factor_weights 키가 factors 와 다릅니다 — 모르는 키 {unknown}, "
            f"가중치가 빠진 팩터 {missing}"
        )
    bad = sorted(k for k, v in weights.items() if not math.isfinite(v))
    if bad:
        raise ValueError(f"factor_weights 값이 유한하지 않습니다: {bad}")
    if not any(v != 0 for v in weights.values()):
        raise ValueError("factor_weights 의 |합| 이 0 입니다")


def _read_only(frame: pd.DataFrame) -> pd.DataFrame:
    """캐시해 여러 호출자에게 돌려줄 프레임을 쓰기 금지 배열 위에 만든다(리뷰 PL-19).

    소비자 하나의 제자리 변경이 이후 모든 시도를 오염시키지 못하게 한다 — 쓰려고 하면
    numpy 가 "read-only" 오류를 낸다. 값·인덱스·열은 그대로다.

    Args:
        frame: float 프레임.

    Returns:
        같은 값의 쓰기 금지 프레임.
    """
    values = frame.to_numpy(dtype=float, copy=True)
    values.flags.writeable = False
    return pd.DataFrame(values, index=frame.index, columns=frame.columns, copy=False)


@dataclass(frozen=True)
class StrategyConfig:
    """전략 한 개의 완전한 선언 — JSON 직렬화 가능.

    생성할 때(설정 로드 포함) 조합을 검사한다 — 탐색이 몇 시간 돈 뒤에야 드러나는
    설정 오류를 시작 전에 막는다.

    Attributes:
        factors: 사용할 팩터 이름.
        factor_weights: {팩터명: 가중치}. None(또는 빈 dict)이면 균등. 주면 factors 를
            빠짐없이 덮어야 한다.
        universe: 유니버스 필터 설정.
        backtest: 백테스트 엔진 설정.
        timing_ma_days: 벤치마크 이평 타이밍 기간(거래일). None 이면 마켓타이밍 없음.
        timing_reentry_days: 이평 타이밍의 재진입 확인 일수.
        target_vol: 변동성 타게팅 목표 (연율). None 이면 미사용.
            이평 타이밍과 함께 켜면 두 익스포저를 곱한다(`combine_exposures`).
        vol_window: 변동성 타게팅의 실현변동성 윈도(거래일).
        vol_min_exposure: 변동성 타게팅 익스포저 하한.
        vol_max_exposure: 변동성 타게팅 익스포저 상한.
        benchmark: 벤치마크 티커 (타이밍·레짐 판정용).
        signal_freq: 스코어 샘플링 그리드 (pandas offset, 기본 "ME" 월말).
        regime_conditional: True 면 레짐별 팩터 가중 (research/regime.py).
            select_top_k 와 함께 켤 수 없다.
        select_top_k: >0 이면 학습 구간 안에서 팩터 풀 중 상위 k개를 고른다.
        select_method: 선별 기준 — "ic" 또는 "residual" (`research.selection.SELECTORS`).
        subscribed: 구독 중인 데이터셋.
    """

    factors: tuple[str, ...]  # 사용할 팩터 이름
    factor_weights: dict[str, float] | None = None  # None = 균등
    universe: UniverseConfig = field(default_factory=UniverseConfig)
    backtest: BacktestConfig = field(default_factory=BacktestConfig)
    timing_ma_days: int | None = None  # None = 마켓타이밍 없음
    timing_reentry_days: int = 5
    #: 변동성 타게팅 목표 (연율). None 이면 미사용.
    #: 이평 타이밍과 함께 켜면 두 익스포저를 곱한다 — 이진 차단 위에
    #: 연속 조절을 얹는 형태다.
    target_vol: float | None = None
    vol_window: int = 63
    vol_min_exposure: float = 0.0
    vol_max_exposure: float = 1.0
    benchmark: str = "SPY"
    signal_freq: str = "ME"  # 스코어 샘플링 그리드
    regime_conditional: bool = False  # 레짐별 팩터 가중 (research/regime.py)
    #: >0 이면 **학습 구간 안에서** 팩터 풀 중 상위 k개를 고른다.
    #: 사후에 사람이 고르면 그 선택은 DSR 시도 횟수에 안 들어가는
    #: 미정산 부채가 된다 — 선택을 학습 안으로 넣어 OOS 로 검증한다.
    select_top_k: int = 0
    #: 선별 기준. "ic" 는 개별 IC 상위 k개, "residual" 은 이미 고른 팩터에
    #: 회귀하고 남은 잔차의 IC 로 고르는 전진 선택이다. 전자는 겹치는 팩터가
    #: 자리를 다 차지한다 — 실측에서 성장 팩터가 19폴드 내내 0번 뽑혔다.
    select_method: str = "ic"
    subscribed: tuple[str, ...] = ("SF1", "SEP")  # 구독 중인 데이터셋

    def __post_init__(self) -> None:
        """설정 조합을 검사한다.

        Raises:
            ValueError: select_method 오타(SEL-3), select_top_k 음수,
                select_top_k 와 regime_conditional 을 함께 켬(PL-15 — `run` 과 `evaluator`
                가 서로 다른 쪽을 골랐다), pandas 가 모르는 signal_freq, 월간보다 촘촘한
                signal_freq 에서 선택·레짐 사용(PL-10 — IC 지연이 행 수라 미래 수익이
                섞인다), factor_weights 오타·부분 지정(A 1-9).
        """
        validate_select_method(self.select_method)
        if self.select_top_k < 0:
            raise ValueError(f"select_top_k 는 0 이상이어야 합니다 ({self.select_top_k})")
        if self.select_top_k > 0 and self.regime_conditional:
            raise ValueError(
                "select_top_k 와 regime_conditional 은 함께 켤 수 없습니다 — "
                "단일 백테스트와 walk-forward 가 서로 다른 스코어로 돕니다"
            )
        try:
            sub_monthly = _is_sub_monthly(self.signal_freq)
        except ValueError as exc:
            raise ValueError(
                f"signal_freq {self.signal_freq!r} 를 해석할 수 없습니다: {exc}"
            ) from exc
        if sub_monthly and (self.select_top_k > 0 or self.regime_conditional):
            raise ValueError(
                f"signal_freq {self.signal_freq!r} 는 월간보다 촘촘합니다 — 팩터 선택·레짐 "
                "가중의 IC 지연은 그리드 행 수라 미래 수익이 섞입니다. 'ME' 이상을 쓰세요"
            )
        if self.factor_weights:
            _check_factor_weights(tuple(self.factors), self.factor_weights)

    def resolved_factors(self) -> list[FactorSpec]:
        """구독 데이터셋으로 계산 가능한 팩터만 — 나머지는 경고 후 제외.

        제외 경고는 같은 (팩터 목록, 구독) 조합에 프로세스당 한 번 남긴다(리뷰 PL-8,
        CLAUDE.md §1 — 설정보다 적은 팩터로 도는 사실이 기록에 남아야 한다).

        Returns:
            `factors` 순서대로, `requires` 가 `subscribed` 안에 드는 FactorSpec 리스트.

        Raises:
            ValueError: 계산 가능한 팩터가 하나도 없을 때.
        """
        have = frozenset(self.subscribed)
        specs: list[FactorSpec] = []
        dropped: list[FactorSpec] = []
        for name in self.factors:
            spec = REGISTRY.get(name)
            (specs if spec.requires <= have else dropped).append(spec)
        if not specs:
            raise ValueError(
                f"구독 데이터셋 {sorted(have)} 으로 계산 가능한 팩터가 없습니다: "
                f"{list(self.factors)}"
            )
        warn_key = (tuple(self.factors), tuple(self.subscribed))
        if dropped and warn_key not in _WARNED_UNSUBSCRIBED:
            _WARNED_UNSUBSCRIBED.add(warn_key)
            logger.warning(
                "구독 %s 밖 데이터셋이 필요한 팩터 %d/%d개를 제외합니다: %s",
                sorted(have),
                len(dropped),
                len(self.factors),
                ", ".join(f"{s.name}({'+'.join(sorted(s.requires - have))})" for s in dropped),
            )
        return specs


class FactorPipeline:
    """컨텍스트 1개 위에서 여러 전략/파라미터를 평가하는 실행기."""

    def __init__(self, ctx: PanelContext) -> None:
        """컨텍스트를 받아 빈 캐시들을 준비한다.

        Args:
            ctx: 평가 컨텍스트. daily 에 "close" 가 있어야 한다.

        Raises:
            ValueError: ctx.daily 에 close 가 없을 때.
        """
        self.ctx = ctx
        if "close" not in ctx.daily:
            raise ValueError("파이프라인에는 daily close 가 필요합니다")
        self.close = ctx.daily["close"]
        self._panel_cache: dict[_PanelKey, pd.DataFrame] = {}
        self._universe_cache: dict[UniverseConfig, pd.DataFrame] = {}
        self._eligible_cache: dict[_EligibleKey, pd.DataFrame] = {}
        self._regime_cache: dict[_RegimeKey, pd.DataFrame] = {}
        self._selection_cache: dict[_SelectionKey, list[str]] = {}
        #: 합성 스코어 — 탐색 공간에 w_ 키가 없으면 모든 시도가 같은 프레임을 쓴다.
        #: w_ 연속 파라미터면 시도마다 키가 달라지므로 작은 LRU 로 묶는다.
        #: 돌려준 프레임은 쓰기 금지 배열이라 호출자끼리 안전하게 공유한다(PL-19).
        self._score_cache: OrderedDict[_ScoreKey, pd.DataFrame] = OrderedDict()
        #: 신호일 그리드의 순방향 수익 — (signal_freq, horizon) 키. 폴드마다 다시 만들면
        #: D×N 프레임 세 장을 할당했다가 신호일 행만 남긴다.
        self._fwd_cache: dict[tuple[str, int], pd.DataFrame] = {}
        #: √충격 비용용 트레일링 거래대금 (date × ticker). 처음 필요할 때 한 번 만든다.
        self._adv: pd.DataFrame | None = None

    # ------------------------------------------------------------ 팩터 패널
    def factor_panel(
        self,
        spec: FactorSpec,
        signal_dates: pd.DatetimeIndex,
        config: StrategyConfig | None = None,
    ) -> pd.DataFrame:
        """스코어링 표현식(방향·역수·중립화 처리 완료)의 신호일 그리드 패널.

        **신호일 그리드만 캐시한다.** 엔진은 리밸런싱 신호만 쓰는데 일별
        패널(종목 × 전 거래일)을 들고 있으면 메모리가 21배 커진다 —
        6,895종목 실적재에서 이 낭비가 OOM 을 두 번 냈다 (RSS 11.8GB).
        일별 원본은 계산 직후 버린다.

        계산은 `FactorSpec.score_panel` 이 한다. 스코어링 꼬리(역수 → 윈저 → 중립화 →
        부호)는 전부 행(날짜) 단위라 — 출력의 각 행은 같은 날짜의 행과 정적 데이터(섹터
        라벨)만 읽는다(중립화의 size·beta 통제변수도 같은 날짜 행을 reindex 로 읽는다) —
        기본 표현식을 신호일 행으로 먼저 줄인 뒤 꼬리를 걸어도 전 거래일에서 건 결과와
        비트 단위로 같다. 일별 D행 대신 신호일 행만 계산하므로 중립화 더미를 D×N 으로
        타일링하지 않는다.
        - 일별 그리드: 신호일이 인덱스에 빠져 있으면(예: 전부 NaN 인 날을 버린 mcap 피벗)
          전체에서 계산한 뒤 ffill 한다 — 그 날의 통제변수를 다른 날에서 읽지 않도록.
        - 분기 그리드: 신호일에서 공시일 기준으로 먼저 승격한 뒤 꼬리를 건다. 꼬리를 분기
          그리드(calendardate 행)에서 걸면 늦게 공시한 종목의 같은 분기 값이 먼저 공시한
          종목의 윈저 분위수·섹터 평균에 들어간다(CLAUDE.md §3, 리뷰 QL-1).

        Args:
            spec: 평가할 팩터 정의.
            signal_dates: 신호일 그리드. 비어 있으면 안 된다.
            config: 주면 그 전략이 그날 살 수 있는 종목(`eligible`)만으로 횡단면을 계산한다 —
                전략 경로는 항상 넘긴다. None 이면 패널 전 종목.

        Returns:
            (신호일 × ticker) 스코어 패널. (팩터명, 신호일 전체, 횡단면 범위) 로 캐시되며 호출자끼리
            같은 프레임을 공유한다. 옛 키 (개수, 첫·끝 날짜) 는 다른 그리드끼리 겹칠 수
            있었다(리뷰 PL-18).

        Raises:
            ValueError: signal_dates 가 비었을 때.
        """
        if len(signal_dates) == 0:
            raise ValueError(f"{spec.name}: 신호일이 비어 있습니다 — close 에 거래일이 없다")
        stamps = pd.DatetimeIndex(signal_dates).to_numpy(dtype="datetime64[ns]")
        scope = None if config is None else (config.universe, config.benchmark)
        key: _PanelKey = (spec.name, stamps.tobytes(), scope)
        if key not in self._panel_cache:
            mask = None if config is None else self.eligible(config)
            self._panel_cache[key] = spec.score_panel(self.ctx, signal_dates, mask)
        return self._panel_cache[key]

    def signal_dates(self, freq: str) -> pd.DatetimeIndex:
        """주기마다 마지막 거래일을 신호일로 뽑는다.

        Args:
            freq: 리샘플 주기 (pandas offset, 예: "ME").

        Returns:
            각 주기에서 close 인덱스상 마지막 거래일들.
        """
        cal = pd.DatetimeIndex(self.close.index)
        s = pd.Series(cal, index=cal)
        return pd.DatetimeIndex(s.resample(freq).last().dropna().to_numpy())

    def scores(
        self,
        config: StrategyConfig,
        factor_weights: Mapping[str, float] | None = None,
    ) -> pd.DataFrame:
        """전략의 팩터들을 합성한 신호일 스코어.

        Args:
            config: 전략 설정. 팩터 목록과 signal_freq 를 쓴다.
            factor_weights: {팩터명: 가중치}. 비었거나 None 이면 config.factor_weights.
                구독 밖이라 제외된 팩터의 키는 버린다(제외 경고는 resolved_factors 몫).
                나머지 키는 해석된 팩터와 정확히 같아야 한다(`composite_score`).

        Returns:
            (신호일 × ticker) 합성 스코어 (LRU 캐시 공유 프레임, 쓰기 금지).
        """
        specs = config.resolved_factors()
        weights = factor_weights or config.factor_weights or None
        if weights is not None:
            dropped = set(config.factors) - {s.name for s in specs}
            weights = {k: v for k, v in weights.items() if k not in dropped}
        return self._composite(specs, config, weights)

    def _composite(
        self,
        specs: list[FactorSpec],
        config: StrategyConfig,
        weights: Mapping[str, float] | None,
    ) -> pd.DataFrame:
        """`composite_score(신호일 패널들, weights)` 를 LRU 로 캐시한다.

        키는 팩터 순서와 가중치 순서를 **그대로** 담는다 — composite_score 는 dict 순서대로
        패널을 더하고 가중치 합을 구하므로, 순서가 다르면 부동소수점 결과가 ulp 단위로
        달라질 수 있다. 정렬해서 합치면 다른 계산을 같은 키로 돌려주게 된다.
        패널 캐시는 지우지 않으므로 같은 키는 언제나 같은 입력이다.

        Args:
            specs: 합성할 팩터 정의들 (순서가 키에 들어간다).
            config: 전략 설정. signal_freq 와 횡단면 범위(universe·benchmark)를 쓴다.
            weights: {팩터명: 가중치}. None 이면 균등.

        Returns:
            (신호일 × ticker) 합성 스코어. 쓰기 금지 프레임을 호출자끼리 공유한다.
        """
        key: _ScoreKey = (
            tuple(s.name for s in specs),
            config.signal_freq,
            None if weights is None else tuple(weights.items()),
            (config.universe, config.benchmark),
        )
        cached = self._score_cache.get(key)
        if cached is not None:
            self._score_cache.move_to_end(key)
            return cached
        dates = self.signal_dates(config.signal_freq)
        panels = {s.name: self.factor_panel(s, dates, config) for s in specs}
        out = _read_only(composite_score(panels, weights))
        self._score_cache[key] = out
        while len(self._score_cache) > _SCORE_CACHE_SIZE:
            self._score_cache.popitem(last=False)
        return out

    def _forward_returns(self, freq: str, horizon: int) -> pd.DataFrame:
        """신호일 그리드의 순방향 수익 — `forward_returns(close, horizon).reindex(dates)` 와 같다.

        (freq, horizon) 으로 캐시한다. close 는 파이프라인 수명 내내 그대로다.

        Args:
            freq: 신호일 주기.
            horizon: 보유기간(거래일).

        Returns:
            (신호일 × ticker) 순방향 수익률 (t+1 진입 → t+1+horizon 청산).
        """
        key = (freq, horizon)
        if key not in self._fwd_cache:
            dates = self.signal_dates(freq)
            self._fwd_cache[key] = forward_returns_at(self.close, dates, horizon)
        return self._fwd_cache[key]

    def regime_scores(
        self,
        config: StrategyConfig,
        *,
        min_months: int = 60,
        horizon: int = TRADING_DAYS_PER_MONTH,
    ) -> pd.DataFrame:
        """레짐 조건부 합성 스코어 — "지금과 비슷했던 때 통한 팩터"에 가중한다.

        각 신호일 t 의 가중치는 **t 시점까지 관측 가능한 IC** 로만 정한다.
        IC 는 순방향 수익을 쓰므로 t 에서 계산된 IC 는 t+horizon 이 지나야
        알 수 있다 — 그래서 한 달치를 더 잘라낸다(`_ic_lag_rows`). 이 두 겹의 지연이
        없으면 레짐 조건부 백테스트는 조용히 미래를 본다. 지연이 그리드 행 수이므로
        월간보다 촘촘한 signal_freq 는 `StrategyConfig` 가 거부한다(PL-10).

        가중치 규칙은 `research.regime.ic_proportional_weights` 하나다(D-3) — 같은 레짐의
        평균 IC 가 양수인 팩터에 IC 비례, 없으면 1/N. 관측이 `min_months` 에 못 미치거나
        현재 레짐의 표본이 `MIN_REGIME_IC_OBS` 보다 적어도 **균등 가중으로 후퇴한다.**
        조건부 판단이 근거를 잃었을 때 돌아갈 곳은 1/N 이다 (DeMiguel et al. 2009).

        합성은 `composite_score` 와 같은 커버리지 규칙(관측 가중 평균, |가중치| 합의
        `DEFAULT_MIN_COVERAGE` 이상)을 쓴다 — 가중 팩터 하나만 NaN 이어도 종목을 버리던
        옛 합(PL-9)과 다르다.

        Args:
            config: 전략 설정. 팩터 목록·벤치마크·signal_freq 를 쓴다.
            min_months: 가중을 시작하기 전에 필요한 사용 가능 IC 관측(신호일) 수.
            horizon: 순방향 수익 보유기간(거래일).

        Returns:
            (신호일 × ticker) 스코어 (쓰기 금지). (해석된 팩터들, 벤치마크, freq,
            min_months, horizon) 으로 캐시한다 — 해석된 팩터가 구독 차이를 담는다(PL-17).

        Raises:
            ValueError: close 에 벤치마크 가격이 없을 때.
        """
        # 레짐 가중은 탐색 파라미터(n_stocks 등)와 무관하다. 캐시하지 않으면
        # 폴드×시도마다 전 구간을 다시 계산해 walk-forward 가 사실상 멈춘다.
        specs = config.resolved_factors()
        names = tuple(s.name for s in specs)
        scope: _EligibleKey = (config.universe, config.benchmark)
        key: _RegimeKey = (names, scope, config.signal_freq, min_months, horizon)
        cached = self._regime_cache.get(key)
        if cached is not None:
            return cached

        dates = self.signal_dates(config.signal_freq)
        panels = {s.name: self.factor_panel(s, dates, config) for s in specs}

        benchmark = self.close.get(config.benchmark)
        if benchmark is None:
            raise ValueError(f"레짐 판정에 벤치마크 '{config.benchmark}' 가격이 필요합니다")
        regimes = classify(benchmark).reindex(dates, method="ffill").to_numpy()

        fwd = self._forward_returns(config.signal_freq, horizon)
        ic = pd.DataFrame({name: rank_ic(panel, fwd) for name, panel in panels.items()})
        lag = _ic_lag_rows(horizon)

        weights = np.full((len(dates), len(names)), 1.0 / len(names))
        n_conditional = 0
        for i in range(len(dates)):
            usable = ic.iloc[: max(0, i - lag)]
            regime_now = regimes[i]
            # 히스토리 부족("unknown")은 레짐이 아니다 — 그 달들끼리 묶어 가중하지 않는다
            if (
                len(usable) < min_months
                or pd.isna(regime_now)
                or regime_now == Regime.UNKNOWN.value
            ):
                continue
            same = usable[regimes[: len(usable)] == regime_now]
            # 날짜 수가 아니라 팩터별 유효 IC 수로 센다 (`factor_ic_by_regime` 과 같은 규칙, RG-4)
            enough = same.notna().sum() >= MIN_REGIME_IC_OBS
            if not enough.any():
                continue
            row = ic_proportional_weights(same.mean().where(enough))
            weights[i] = [row.get(n, 0.0) for n in names]
            n_conditional += 1
        logger.info(
            "레짐 가중: 신호일 %d개 중 %d개가 조건부, 나머지는 1/N",
            len(dates),
            n_conditional,
        )

        out = time_varying_composite(
            panels,
            pd.DataFrame(weights, index=dates, columns=list(names)),
            min_coverage=DEFAULT_MIN_COVERAGE,
        ).reindex(columns=self.close.columns)
        frozen = _read_only(out)
        self._regime_cache[key] = frozen
        return frozen

    def selected_scores(
        self,
        config: StrategyConfig,
        train_end: pd.Timestamp,
        *,
        horizon: int = TRADING_DAYS_PER_MONTH,
    ) -> pd.DataFrame:
        """`train_end` 까지의 정보로만 팩터를 고른 뒤 합성한 스코어.

        선택 결과는 (해석된 팩터들, freq, horizon, k, 기준, train_end) 로 캐시한다 —
        같은 폴드의 여러 시도가 같은 선택을 공유하므로 재계산할 이유가 없다. IC 확정
        지연은 horizon 에서 정한다(`_ic_lag_rows` — 21거래일이면 선택기 기본값 2).

        Args:
            config: 전략 설정. select_top_k·select_method 로 선별한다.
            train_end: 학습 구간의 끝 — 선택은 이 시점까지의 IC 만 본다.
            horizon: 순방향 수익 보유기간(거래일).

        Returns:
            고른 팩터들의 균등 가중 합성 스코어 (신호일 × ticker, 쓰기 금지).
        """
        specs = config.resolved_factors()
        end = pd.Timestamp(train_end)
        key: _SelectionKey = (
            tuple(s.name for s in specs),
            config.signal_freq,
            horizon,
            config.select_top_k,
            config.select_method,
            end,
            (config.universe, config.benchmark),
        )
        if key in self._selection_cache:
            names = self._selection_cache[key]
        else:
            select = SELECTORS[config.select_method]
            dates = self.signal_dates(config.signal_freq)
            panels = {s.name: self.factor_panel(s, dates, config) for s in specs}
            fwd = self._forward_returns(config.signal_freq, horizon)
            lag = _ic_lag_rows(horizon)
            names = select(panels, fwd, end=end, k=config.select_top_k, lag=lag)
            self._selection_cache[key] = names
            logger.info(
                "폴드 팩터 선택 (%s, ≤%s): %s",
                config.select_method,
                end.date(),
                names,
            )

        # 같은 폴드의 시도들은 같은 선택을 쓴다 — 합성도 (고른 팩터 순서, freq) 로 캐시한다.
        chosen = [s for s in specs if s.name in names]
        return self._composite(chosen, config, None)

    def universe(self, config: UniverseConfig) -> pd.DataFrame:
        """유니버스 마스크를 만들고 설정별로 캐시한다.

        처음 만들 때 승격 캐시를 비운다 (컨텍스트 상태를 바꾼다).

        Args:
            config: 유니버스 필터 설정.

        Returns:
            `build_universe` 의 (date × ticker) 마스크.
        """
        if config not in self._universe_cache:
            self._universe_cache[config] = build_universe(self.ctx, config)
            # 마스크가 완성되면 거기 쓴 승격 프레임(Altman Z 등)은 다시 읽지 않는다.
            self.ctx.clear_promote_cache()
        return self._universe_cache[config]

    def eligible(self, config: StrategyConfig) -> pd.DataFrame:
        """그날 전략이 살 수 있는 종목 — 유니버스 마스크에서 벤치마크를 뺀 것.

        벤치마크는 타이밍·베타용으로 유니버스 밖이라도 패널에 싣는다. 지수 편입 조건도 시총
        밴드도 없는 설정에서는 ETF 가 필터를 통과해 종목처럼 담겼다. 엔진의 종목 선정과 팩터의
        횡단면 계산(윈저·중립화·순위·IC)이 이 마스크 하나를 같이 쓴다. 횡단면에 살 수 없는
        종목을 넣으면 나중에 편입될 종목이 지금 구성종목의 순위를 바꾼다.

        Args:
            config: 전략 설정. universe 와 benchmark 를 쓴다.

        Returns:
            (date × ticker) 불리언 마스크. (universe, benchmark) 로 캐시한다.
        """
        key: _EligibleKey = (config.universe, config.benchmark)
        if key not in self._eligible_cache:
            mask = self.universe(config.universe)
            if config.benchmark in mask.columns:
                mask = mask.copy()
                mask[config.benchmark] = False
            self._eligible_cache[key] = mask
        return self._eligible_cache[key]

    def _benchmark_close(self, benchmark: str) -> pd.Series:
        """타이밍·변동성 타게팅에 쓸 벤치마크 가격 시계열.

        close 의 벤치마크 열을 그대로 쓴다 — 가격 공백은 NaN 으로 남아 `momentum_exposure`
        가 직전 판정을 잇고, 수익률은 `close_to_close_returns` 가 재개일에 공백 전체를 잰다.
        옛 구현은 meta 의 수익률로 `(1 + r.fillna(0)).cumprod()` 지수를 다시 만들어 공백 다음
        날의 수익을 버렸다(리뷰 PL-16, 감사 A 1-13 계열). close 에 열이 없을 때만 meta 의
        "benchmark_return" 으로 지수를 만든다 — 그 경로는 공백 다음 날 수익을 잃는다.

        Args:
            benchmark: 벤치마크 티커.

        Returns:
            일별 벤치마크 가격(또는 지수).

        Raises:
            ValueError: 벤치마크 가격도 수익률도 없을 때.
        """
        close_b = self.close.get(benchmark)
        if close_b is not None:
            self._check_benchmark_fresh(benchmark, close_b)
            return close_b
        bench = self.ctx.meta.get("benchmark_return")
        if bench is None:
            raise ValueError(f"벤치마크 '{benchmark}' 가격이 없어 타이밍을 계산할 수 없습니다")
        logger.warning(
            "벤치마크 '%s' 가 close 에 없어 meta 수익률로 지수를 만든다 — 가격 공백 다음 날 "
            "수익은 0 으로 사라진다",
            benchmark,
        )
        return (1.0 + bench.fillna(0.0)).cumprod()

    def _check_benchmark_fresh(self, benchmark: str, close_b: pd.Series) -> None:
        """벤치마크가 종목 가격보다 일찍 끝나면 멈춘다.

        `momentum_exposure` 는 관측이 없는 날에 직전 판정을 잇는다. 벤치마크만 갱신이 끊기면
        (SPY 는 종목과 다른 벌크에서 온다) 몇 달 전 판정이 오늘 노출로 나오는데, 옛 구현은
        중간 공백만 경고했다.

        Args:
            benchmark: 벤치마크 티커.
            close_b: 벤치마크 종가 (close 와 같은 인덱스).

        Raises:
            ValueError: 마지막 관측 뒤로 거래일이 `BENCHMARK_MAX_LAG_DAYS` 보다 많이 지났을 때.
        """
        last = close_b.last_valid_index()
        if last is None:
            raise ValueError(f"벤치마크 '{benchmark}' 가격이 전부 비어 있습니다")
        lag = int((self.close.index > last).sum())
        if lag > BENCHMARK_MAX_LAG_DAYS:
            raise ValueError(
                f"벤치마크 '{benchmark}' 가격이 {last.date()} 에서 끝났습니다 — 종목 가격은 "
                f"{self.close.index[-1].date()} 까지 {lag}거래일 더 있습니다. 옛 판정을 오늘 "
                "노출로 쓰지 않습니다. 벤치마크를 다시 적재하세요"
            )
        if lag:
            logger.warning(
                "벤치마크 '%s' 가격이 종목보다 %d거래일 일찍 끝난다 — 직전 판정을 잇는다",
                benchmark,
                lag,
            )

    def exposure(self, config: StrategyConfig) -> pd.Series | None:
        """마켓타이밍·변동성 타게팅 익스포저 시계열.

        둘 다 켜면 `backtest.timing.combine_exposures` 로 곱한다(D-3 — 결합 규칙은 그
        함수 하나다. 한쪽에 없는 날·NaN 은 1.0, 클립 없음).

        Args:
            config: 전략 설정.

        Returns:
            일자별 익스포저(비중 배수, 판정일 기준). 타이밍·타게팅 모두 꺼져 있으면 None.

        Raises:
            ValueError: 벤치마크 가격도 수익률도 없을 때.
        """
        if config.timing_ma_days is None and config.target_vol is None:
            return None
        bench_close = self._benchmark_close(config.benchmark)
        parts: list[pd.Series] = []
        if config.timing_ma_days is not None:
            parts.append(
                momentum_exposure(bench_close, config.timing_ma_days, config.timing_reentry_days)
            )
        if config.target_vol is not None:
            bench_returns = close_to_close_returns(bench_close.to_frame()).iloc[:, 0]
            parts.append(
                volatility_target_exposure(
                    bench_returns,
                    target_vol=config.target_vol,
                    window=config.vol_window,
                    min_exposure=config.vol_min_exposure,
                    max_exposure=config.vol_max_exposure,
                )
            )
        return combine_exposures(*parts)

    def _adv_dollars(self, backtest: BacktestConfig) -> pd.DataFrame | None:
        """√충격 비용이 켜져 있으면 엔진에 넘길 트레일링 평균 거래대금.

        유니버스 ADV 필터와 같은 정의다 — `(volume × close)` 의 `ADV_WINDOW_DAYS` 거래일
        평균(최소 `ADV_MIN_PERIODS` 일). 한 번 만들어 캐시한다.

        Args:
            backtest: 백테스트 설정. `cost.impact_enabled` 를 본다.

        Returns:
            (date × ticker) 평균 거래대금(USD). √충격 비용이 꺼져 있으면 None.

        Raises:
            MissingDataError: √충격 비용이 켜져 있는데 ctx.daily 에 volume 이 없을 때.
        """
        if not backtest.cost.impact_enabled:
            return None
        if self._adv is None:
            volume = self.ctx.daily.get("volume")
            if volume is None:
                raise MissingDataError(
                    "√충격 비용(impact_coeff·portfolio_value > 0)에 일별 'volume' 패널이 "
                    f"필요합니다 (보유: {sorted(self.ctx.daily)}) — 비용을 조용히 끄지 않습니다"
                )
            dollar_volume = volume * self.close
            self._adv = dollar_volume.rolling(ADV_WINDOW_DAYS, min_periods=ADV_MIN_PERIODS).mean()
        return self._adv

    # ------------------------------------------------------------ 실행
    def run(
        self,
        config: StrategyConfig,
        start: pd.Timestamp | str | None = None,
        end: pd.Timestamp | str | None = None,
    ) -> BacktestResult:
        """단일 백테스트. PO 가 아니라 확정 전략의 성과 확인용.

        스코어를 만든 뒤 승격 캐시를 비운다. `select_top_k` 는 폴드별 학습 끝이 있어야
        하는 walk-forward 전용이라 여기서는 쓰지 않는다 — 켜져 있으면 경고하고 전체 팩터
        합성으로 돈다.

        Args:
            config: 전략 설정. regime_conditional 이면 레짐 조건부 스코어를 쓴다.
            start: 백테스트 시작일. None 이면 엔진 기본.
            end: 백테스트 종료일. None 이면 엔진 기본.

        Returns:
            `run_backtest` 의 결과.
        """
        if config.select_top_k > 0:
            logger.warning(
                "run: select_top_k=%d 는 walk-forward(evaluator) 전용이다 — 단일 백테스트는 "
                "팩터 선택 없이 전체 %d개 합성으로 돈다",
                config.select_top_k,
                len(config.factors),
            )
        scores = self.regime_scores(config) if config.regime_conditional else self.scores(config)
        self.ctx.clear_promote_cache()  # 패널을 다 만들었다 — 승격 프레임은 더 안 읽는다
        return run_backtest(
            self.close,
            scores,
            config.backtest,
            universe=self.eligible(config),
            market_caps=self.ctx.daily.get("mcap"),
            exposure=self.exposure(config),
            sectors=self.ctx.meta.get("sector"),
            start=pd.Timestamp(start) if start else None,
            end=pd.Timestamp(end) if end else None,
            adv_dollars=self._adv_dollars(config.backtest),
        )

    def _release_unused_daily(self) -> None:
        """탐색 루프가 읽지 않는 일별 필드(`RELEASED_DAILY_FIELDS`)를 ctx 에서 놓는다(B-8)."""
        released = [f for f in RELEASED_DAILY_FIELDS if self.ctx.daily.pop(f, None) is not None]
        if released:
            logger.info(
                "evaluator: 유니버스·ADV·팩터 패널을 다 만들었다 — 일별 %s 패널을 놓는다",
                released,
            )

    def evaluator(self, base: StrategyConfig) -> Evaluator:
        """run_walk_forward 용 클로저.

        파라미터 해석:
        - `BACKTEST_PARAM_KEYS` 에 있는 키 → BacktestConfig 필드 교체
        - "w_<팩터명>" → 그 팩터의 가중치 교체 (스코어 재합성 — 캐시된 패널 재사용).
          지정하지 않은 팩터는 기준 가중치(설정값, 없으면 균등 1.0)를 유지한다.
        나머지 키, 해석된 팩터에 없는 "w_" 키, 선택·레짐 전략의 "w_" 키는 에러 —
        조용한 오타 무시는 PO 를 무의미하게 만든다(감사 A 1-9).

        만들 때 유니버스·익스포저·ADV·팩터 패널을 전부 미리 계산하고 승격 캐시를 비운
        뒤, **`ctx.daily` 에서 `RELEASED_DAILY_FIELDS`(closeunadj·volume)를 지운다**
        (감사 B-8). `ctx` 상태를 바꾸는 부작용이다 — 이 파이프라인(또는 같은 ctx)에서
        다른 유니버스 설정이나 그 필드가 필요한 새 팩터를 계산하면 `MissingDataError` 가
        난다. 첫 evaluate 에서 하던 계산을 앞당길 뿐 같은 신호일·같은 키라 값은 같다.

        Args:
            base: 기준 전략 설정. 파라미터가 이 위에 덮어쓰인다.

        Returns:
            `evaluate(params, start, end, train_end=None) -> 일별 수익률` 클로저.
        """
        universe_mask = self.eligible(base)
        exposure = self.exposure(base)
        mcap = self.ctx.daily.get("mcap")
        # √충격 비용은 cost 가 탐색 키가 아니므로 기준 설정에서 한 번 정해진다
        adv = self._adv_dollars(base.backtest)
        # 수익률은 파라미터와 무관하다. 폴드 19개 × 시도 3개 = 백 번 넘게
        # 호출되는데 그때마다 다시 만들면 500MB 짜리 프레임을 백 번 할당하고
        # 버린다 — 해제된 아레나가 OS 로 돌아가지 않아 RSS 가 계단식으로 올랐다.
        # 엔진 기본 경로와 같은 함수라 재개일 갭 수익을 버리지 않는다(감사 A 1-13).
        daily_returns = close_to_close_returns(self.close)
        # 승격 캐시는 패널을 **다 만든 뒤** 한 번 비운다. 패널마다 비우면 필드 리프
        # (F.fcf 등)의 승격을 팩터끼리 나눠 쓰지 못한다. 비우지 않으면 일별 프레임 최대
        # 4장(풀 폭 ≈5GB)이 폴드 루프 내내 남는다. select_top_k·regime 경로도
        # resolved_factors() 전체 패널을 같은 신호일로 쓰므로 대상이 같다.
        dates = self.signal_dates(base.signal_freq)
        specs = base.resolved_factors()
        for spec in specs:
            self.factor_panel(spec, dates, base)
        self.ctx.clear_promote_cache()
        self._release_unused_daily()

        factor_names = [s.name for s in specs]
        configured = base.factor_weights or dict.fromkeys(factor_names, 1.0)
        base_weights = {n: float(configured[n]) for n in factor_names}
        warned_train_end = False

        def evaluate(
            params: Params,
            start: pd.Timestamp,
            end: pd.Timestamp,
            train_end: pd.Timestamp | None = None,
        ) -> pd.Series:
            """파라미터 한 조합으로 [start, end] 구간을 백테스트한다.

            Args:
                params: PO 파라미터. `BACKTEST_PARAM_KEYS` 키와 "w_<팩터명>" 키만 허용한다.
                start: 평가 구간 시작일.
                end: 평가 구간 종료일.
                train_end: 그 폴드의 학습 끝. select_top_k > 0 일 때 팩터 선택 기준일이다.
                    None 이면 start 를 쓰고 한 번 경고한다 — 관측이 모자라 선택기가
                    전체 팩터(1/N)로 후퇴하므로 선택 전략이 아니라 균등 합성을 잰다(PL-11).

            Returns:
                `run_backtest` 의 일별 수익률 시계열.

            Raises:
                KeyError: 알 수 없는 파라미터 키나 해석된 팩터에 없는 "w_" 키가 있을 때.
                ValueError: 선택·레짐 전략에 "w_" 키를 줄 때 — 그 경로는 가중치를 쓰지 않는다.
            """
            nonlocal warned_train_end
            bt_kwargs = {k: v for k, v in params.items() if k in BACKTEST_PARAM_KEYS}
            weight_keys = [k for k in params if k.startswith(_WEIGHT_PREFIX)]
            unknown = set(params) - BACKTEST_PARAM_KEYS - set(weight_keys)
            unknown |= {k for k in weight_keys if k[len(_WEIGHT_PREFIX) :] not in base_weights}
            if unknown:
                raise KeyError(
                    f"알 수 없는 PO 파라미터: {sorted(unknown)} "
                    f"(가중치 키는 {_WEIGHT_PREFIX}<{'|'.join(factor_names)}>)"
                )
            if weight_keys and (base.select_top_k > 0 or base.regime_conditional):
                raise ValueError(
                    f"{sorted(weight_keys)}: select_top_k·regime_conditional 전략은 팩터 "
                    "가중치를 쓰지 않습니다 — 효과 없는 탐색 축이 시도 수만 늘립니다"
                )

            bt_config = replace(base.backtest, **bt_kwargs)
            if base.select_top_k > 0:
                # 학습 구간 끝 기준으로 고른다. search() 는 train 구간으로,
                # 최종 평가는 test 구간으로 호출되므로 두 경우 모두
                # **그 폴드의 학습 끝**을 넘겨야 한다 (walkforward 의 train_end).
                if train_end is None:
                    if not warned_train_end:
                        warned_train_end = True
                        logger.warning(
                            "evaluate: select_top_k=%d 인데 train_end 가 없어 start(%s)로 "
                            "고른다 — 관측 부족이면 전체 팩터(1/N) 합성을 잰다",
                            base.select_top_k,
                            pd.Timestamp(start).date(),
                        )
                    train_end = start
                scores = self.selected_scores(base, train_end=train_end)
            elif base.regime_conditional:
                scores = self.regime_scores(base)
            else:
                weights: dict[str, float] | None = None
                if weight_keys:
                    weights = dict(base_weights)
                    for k in weight_keys:
                        weights[k[len(_WEIGHT_PREFIX) :]] = float(params[k])
                scores = self.scores(base, factor_weights=weights)
            result = run_backtest(
                self.close,
                scores,
                bt_config,
                universe=universe_mask,
                market_caps=mcap,
                exposure=exposure,
                sectors=self.ctx.meta.get("sector"),
                start=start,
                end=end,
                returns=daily_returns,
                adv_dollars=adv,
            )
            return result.returns

        return evaluate
