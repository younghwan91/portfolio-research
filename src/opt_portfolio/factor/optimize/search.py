"""
파라미터 탐색 — 그리드 / 랜덤 / 베이지안 (GP-EI)

퀀트 관점:
- 탐색 알고리즘보다 중요한 것은 **모든 시도의 기록**이다. n_trials 를
  모르면 Deflated Sharpe 를 계산할 수 없고, 시도별 수익률 행렬이 없으면
  PBO 를 계산할 수 없다. 그래서 탐색기는 결과와 함께 전체 시도 로그를
  반드시 반환한다 — 최고값만 돌려주는 인터페이스는 의도적으로 없다.
- 베이지안(GP-EI)은 평가 1회가 비싼 walk-forward 안에서 그리드보다
  적은 시도로 같은 품질에 도달하기 위한 것이지, '더 좋은 최적값'을
  찾기 위한 것이 아니다. 시도가 적을수록 SR₀ 가 낮아져 DSR 이 유리해진다
  — 효율적 탐색은 통계적 정직성과 같은 방향이다.
- 같은 파라미터가 다시 뽑히면(범주형 3값 공간에서 24회 등) 평가하지 않고 탐색 안의
  캐시 값을 쓴다 — 평가 구간이 탐색 한 번 동안 고정이라 결과가 같다(B-11). 시도
  수(DSR 의 n_trials)는 반복도 그대로 센다 — 보수 쪽이다.
- 유한한 목적값을 낸 시도가 하나도 없으면 RuntimeError 다. 예외든 정상 −inf 든
  '최적'이 없는데 첫 시도를 최적으로 내놓으면 검증 구간이 임의 파라미터로 돈다
  (CLAUDE.md §1, A 1-6 잔여).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import product
from typing import Any

import numpy as np
from scipy import stats

# 파라미터 공간 정의:
#   {"n_stocks": ("int", 10, 50), "ir_scale": ("float", 0.01, 0.10),
#    "weighting": ("cat", ["equal", "hrp", "black_litterman"])}
ParamSpec = tuple[Any, ...]
ParamSpace = dict[str, ParamSpec]
Params = dict[str, Any]

logger = logging.getLogger(__name__)

#: 파라미터 유형. 이 밖의 kind 는 모든 함수가 ValueError 로 거절한다 (SR-7).
_KINDS = ("float", "int", "cat")

#: grid 격자점 수 상한. 격자점마다 백테스트를 한 번(walk-forward 면 폴드마다 한 번)
#: 돌리므로, 연속 축이 늘면 steps^d 로 폭발하는 격자를 조용히 돌리지 않는다 (SR-4).
MAX_GRID_POINTS = 4096

#: random·bayesian 의 기본 시도 수.
DEFAULT_N_TRIALS = 32

#: 캐시 키 — (파라미터명, 값의 repr) 를 이름순으로. 값이 리스트여도 해시된다.
ParamsKey = tuple[tuple[str, str], ...]


@dataclass
class _Failures:
    """탐색 한 번의 시도 집계 — 예외 실패와 캐시 재사용.

    목적함수가 정상적으로 돌려준 -inf(예: 관측 60일 미만의 `annualized_sharpe`)는
    예외로 세지 않는다 — 그건 '나쁜 시도'이고, 예외는 '평가 자체가 안 된 시도'다.
    둘 다 유한한 목적값을 내지 못한 것은 같으므로, 유한한 시도가 하나도 없으면
    `_finish` 가 구분해 세어 멈춘다 (CLAUDE.md §1).

    Attributes:
        count: 예외로 실패한 시도 수 (캐시에서 다시 꺼낸 예외 결과도 센다).
        first: 첫 예외의 repr. 실패가 없으면 None.
        repeats: 이미 평가한 파라미터가 다시 나와 캐시 값을 쓴 횟수 (B-11).
    """

    count: int = 0
    first: str | None = None
    repeats: int = 0


@dataclass
class Trial:
    """탐색 시도 1회의 기록.

    Attributes:
        params: 평가한 파라미터.
        objective: 목적값 (클수록 좋음). 예외·비유한값은 -inf.
    """

    params: Params
    objective: float


@dataclass
class SearchResult:
    """탐색 결과 — 최적값과 전체 시도 로그 (DSR·PBO 정산용).

    Attributes:
        best_params: 목적값이 가장 큰 시도의 파라미터.
        best_objective: 그 목적값.
        trials: 평가 순서대로의 전체 시도 기록.
    """

    best_params: Params
    best_objective: float
    trials: list[Trial] = field(default_factory=list)

    @property
    def n_trials(self) -> int:
        """시도 횟수 — DSR 의 n_trials 로 쓴다.

        Returns:
            trials 의 길이.
        """
        return len(self.trials)

    def objectives(self) -> np.ndarray:
        """시도별 목적값 배열.

        Returns:
            trials 순서의 1차원 배열 (-inf 포함).
        """
        return np.asarray([t.objective for t in self.trials])


# ------------------------------------------------------------------ 인코딩


def _encode(params: Params, space: ParamSpace) -> np.ndarray:
    """파라미터 → [0,1]^d. GP 커널 거리 계산용.

    수치 축은 (v − lo)/(hi − lo) 로(구간 폭이 0 이면 0.5), 범주 축은
    선택지 인덱스 / (선택지 수 − 1) 로 바꾼다.

    Args:
        params: 인코딩할 파라미터. space 의 모든 키가 있어야 한다.
        space: 파라미터 공간 정의.

    Returns:
        space 키 순서의 길이 d 배열.

    Raises:
        ValueError: space 에 알 수 없는 파라미터 유형이 있을 때.
    """
    x = []
    for name, spec in space.items():
        kind, *rest = spec
        v = params[name]
        if kind in ("float", "int"):
            lo, hi = rest
            x.append((v - lo) / (hi - lo) if hi > lo else 0.5)
        elif kind == "cat":
            choices = rest[0]
            # 범주는 인덱스 매핑 — 거리 의미는 없지만 GP 가 같은 값끼리
            # 묶는 데는 충분하다 (엄밀한 처리는 원-핫이지만 차원 낭비)
            x.append(choices.index(v) / max(len(choices) - 1, 1))
        else:
            raise ValueError(f"알 수 없는 파라미터 유형: {kind}")
    return np.asarray(x)


def sample_params(space: ParamSpace, rng: np.random.Generator) -> Params:
    """파라미터 공간에서 균등 무작위로 하나를 뽑는다.

    Args:
        space: 파라미터 공간 정의. float 는 [lo, hi) 균등, int 는 [lo, hi] 정수 균등,
            cat 은 선택지 중 균등.
        rng: 난수 생성기.

    Returns:
        {파라미터명: 값}.

    Raises:
        ValueError: space 에 알 수 없는 파라미터 유형이 있을 때.
    """
    out: Params = {}
    for name, spec in space.items():
        kind, *rest = spec
        if kind == "float":
            lo, hi = rest
            out[name] = float(rng.uniform(lo, hi))
        elif kind == "int":
            lo, hi = rest
            out[name] = int(rng.integers(lo, hi + 1))
        elif kind == "cat":
            out[name] = rest[0][int(rng.integers(len(rest[0])))]
        else:
            raise ValueError(f"알 수 없는 파라미터 유형: {kind}")
    return out


def params_key(params: Params) -> ParamsKey:
    """파라미터의 해시 가능한 정규형 — 탐색 캐시·중복 판정용.

    numpy 스칼라는 파이썬 값으로 바꾼 뒤 repr 을 쓴다 (`np.int64(20)` 과 `20` 이
    같은 키가 된다). 리스트 같은 해시 불가 값도 repr 로 키가 된다.

    Args:
        params: 파라미터.

    Returns:
        (이름, 값의 repr) 쌍을 이름순으로 담은 튜플.
    """
    return tuple(
        (name, repr(v.item() if isinstance(v, np.generic) else v))
        for name, v in sorted(params.items())
    )


def grid_params(
    space: ParamSpace, steps: int = 4, *, max_points: int = MAX_GRID_POINTS
) -> list[Params]:
    """각 축을 steps 개로 이산화한 전체 격자.

    float 축은 lo~hi 등간격 steps 개, int 축은 그것을 반올림해 중복을 뺀 값,
    cat 축은 선택지 목록 전체를 쓴다. 값은 파이썬 float·int 다 (numpy 스칼라가
    설정·JSON 으로 새지 않게 — SR-7).

    Args:
        space: 파라미터 공간 정의.
        steps: 수치 축당 격자점 수 (1 이상).
        max_points: 격자점 수 상한. 넘으면 만들지 않고 멈춘다 (SR-4).

    Returns:
        모든 축 조합의 파라미터 목록 (데카르트 곱).

    Raises:
        ValueError: steps 가 1 미만이거나, 알 수 없는 파라미터 유형이 있거나,
            격자점 수가 max_points 를 넘을 때.
    """
    if steps < 1:
        raise ValueError(f"grid_steps 는 1 이상이어야 합니다: {steps}")
    axes: list[list[Any]] = []
    for name, spec in space.items():
        kind, *rest = spec
        if kind == "float":
            lo, hi = rest
            axes.append([float(v) for v in np.linspace(lo, hi, steps)])
        elif kind == "int":
            lo, hi = rest
            vals = np.unique(np.linspace(lo, hi, steps).round().astype(int))
            axes.append([int(v) for v in vals])
        elif kind == "cat":
            axes.append(list(rest[0]))
        else:
            # 오타 kind 를 cat 으로 읽으면 lo 값을 선택지 목록으로 쓴다 (SR-7)
            raise ValueError(f"알 수 없는 파라미터 유형: {name}={kind!r} (허용: {_KINDS})")
    size = int(np.prod([len(a) for a in axes], dtype=np.int64)) if axes else 1
    if size > max_points:
        raise ValueError(
            f"grid 격자점이 {size}개로 상한 {max_points}개를 넘습니다 — grid_steps 를 줄이거나 "
            "축을 고정하거나 method='bayesian'/'random' 을 쓰십시오"
        )
    names = list(space.keys())
    return [dict(zip(names, combo, strict=True)) for combo in product(*axes)]


# ------------------------------------------------------------------ 탐색기


def search(
    evaluate: Callable[[Params], float],
    space: ParamSpace,
    *,
    method: str = "bayesian",
    n_trials: int | None = None,
    grid_steps: int = 4,
    seed: int = 0,
) -> SearchResult:
    """목적함수를 최대화하는 파라미터 탐색.

    Args:
        evaluate: params → 목적값 (클수록 좋음). 실패 시 예외를 던지면
            해당 시도는 -inf 로 기록되고 경고 로그를 남긴 뒤 탐색은 계속된다.
            단 MemoryError 는 그대로 전파한다. 같은 파라미터는 탐색 한 번 안에서
            한 번만 평가한다 (B-11 — 평가 구간이 고정이라는 전제).
        space: 파라미터 공간 정의.
        method: "grid" | "random" | "bayesian"
        n_trials: random·bayesian 의 시도 횟수 (None 이면 `DEFAULT_N_TRIALS`).
            grid 는 격자 크기가 시도 수를 정한다 — 값을 주었는데 격자 크기와
            다르면 경고를 남긴다 (SR-4).
        grid_steps: grid 의 수치 축당 격자점 수.
        seed: 난수 시드.

    Returns:
        최적 파라미터와 전체 시도 로그를 담은 SearchResult.

    Raises:
        ValueError: method 가 셋 중 하나가 아니거나, random·bayesian 의 n_trials 가
            1 미만이거나(SR-6), grid 격자를 만들 수 없을 때(`grid_params`).
        RuntimeError: 유한한 목적값을 낸 시도가 하나도 없을 때 — 모든 시도가
            예외로 실패했거나, 예외와 정상 −inf/NaN 이 섞였거나, 전부 정상 −inf 일 때.
            임의 파라미터로 검증 구간을 돌리지 않는다 (A 1-6 잔여).
    """
    rng = np.random.default_rng(seed)

    if method == "grid":
        candidates = grid_params(space, grid_steps)
        if n_trials is not None and n_trials != len(candidates):
            logger.warning(
                "grid 탐색은 n_trials=%d 를 쓰지 않는다 — 실제 시도 수는 격자 크기 %d 다 "
                "(grid_steps=%d)",
                n_trials,
                len(candidates),
                grid_steps,
            )
        return _evaluate_all(evaluate, candidates)
    if method not in ("random", "bayesian"):
        raise ValueError(f"알 수 없는 탐색 방법: {method}")
    n = DEFAULT_N_TRIALS if n_trials is None else n_trials
    if n < 1:
        # max([]) 의 뜻 없는 ValueError 대신 입력에서 막는다 (SR-6)
        raise ValueError(f"{method} 탐색의 n_trials 는 1 이상이어야 합니다: {n}")
    if method == "random":
        candidates = [sample_params(space, rng) for _ in range(n)]
        return _evaluate_all(evaluate, candidates)
    return _bayesian(evaluate, space, n, rng)


def _evaluate_all(evaluate: Callable[[Params], float], candidates: list[Params]) -> SearchResult:
    """후보를 모두 평가하고 최적값을 고른다 (grid·random 공용).

    Args:
        evaluate: params → 목적값 (클수록 좋음).
        candidates: 평가할 파라미터 목록.

    Returns:
        최적 파라미터와 전체 시도 로그를 담은 SearchResult.

    Raises:
        RuntimeError: 유한한 목적값을 낸 시도가 없을 때 (`_finish`).
    """
    failures = _Failures()
    cache: dict[ParamsKey, tuple[float, bool]] = {}
    trials = [Trial(p, _cached_eval(evaluate, p, failures, cache)) for p in candidates]
    return _finish(trials, failures)


def _cached_eval(
    evaluate: Callable[[Params], float],
    params: Params,
    failures: _Failures,
    cache: dict[ParamsKey, tuple[float, bool]],
) -> float:
    """같은 파라미터는 한 번만 평가한다 (B-11).

    탐색 한 번 안에서 평가 구간은 고정이므로 같은 파라미터의 목적값은 같다.
    다시 나온 파라미터는 캐시 값을 돌려주되 시도로는 그대로 기록된다 — DSR 의
    시도 수를 줄이지 않는다(보수 쪽). 캐시된 결과가 예외였으면 예외 실패로 다시
    센다 — '모든 시도가 예외' 판정이 재제안 때문에 어긋나지 않게.

    Args:
        evaluate: params → 목적값.
        params: 평가할 파라미터.
        failures: 시도 집계. 제자리에서 갱신한다.
        cache: 파라미터 키 → (목적값, 예외였는가). 제자리에서 갱신한다.

    Returns:
        목적값. 예외·비유한값이면 -inf.

    Raises:
        MemoryError: evaluate 가 MemoryError 를 던지면 그대로 다시 던진다.
    """
    key = params_key(params)
    if key in cache:
        failures.repeats += 1
        value, raised = cache[key]
        if raised:
            failures.count += 1
        return value
    before = failures.count
    value = _safe_eval(evaluate, params, failures)
    cache[key] = (value, failures.count > before)
    return value


def _safe_eval(evaluate: Callable[[Params], float], params: Params, failures: _Failures) -> float:
    """시도 1회 평가. 예외는 -inf 로 기록하되 **흔적을 남긴다**.

    - MemoryError 는 '나쁜 파라미터'가 아니다 — 삼키면 다음 시도가 또 죽는다. 전파한다.
    - 그 밖의 예외(LinAlgError·KeyError·엔진 버그)는 경고 로그 + 집계. 트레이스백은
      탐색당 첫 실패에만 붙인다 (같은 버그가 시도마다 수십 줄씩 쌓이지 않도록).
    - 정상 반환된 비유한값은 -inf 로 바꾸지만 예외로 세지 않는다 (개수 요약과 '유한
      시도 없음' 판정은 `_finish` 가 한다).

    Args:
        evaluate: params → 목적값.
        params: 평가할 파라미터.
        failures: 예외 집계. 예외가 나면 제자리에서 갱신한다.

    Returns:
        목적값. 예외·비유한값이면 -inf.

    Raises:
        MemoryError: evaluate 가 MemoryError 를 던지면 그대로 다시 던진다.
    """
    try:
        v = float(evaluate(params))
    except MemoryError:
        raise
    except Exception as exc:
        failures.count += 1
        is_first = failures.first is None
        if is_first:
            failures.first = repr(exc)
        logger.warning(
            "시도가 예외로 실패 → -inf 로 기록: params=%s, %r", params, exc, exc_info=is_first
        )
        return -np.inf
    return v if np.isfinite(v) else -np.inf


def _finish(trials: list[Trial], failures: _Failures) -> SearchResult:
    """시도 기록을 판정하고 최적값을 고른다.

    - 모든 시도가 예외로 실패했으면 멈춘다.
    - 예외 실패·비유한 반환이 일부면 각각 요약 경고를 남긴다.
    - 유한한 시도가 하나도 없으면(예외 + 정상 −inf 혼합, 전부 정상 −inf) 멈춘다.
      예전에는 예외 수만 보고 통과시켜, 전부 −inf 인 탐색이 첫 시도를 '최적'으로
      내놓고 그 파라미터로 검증 구간이 돌았다 (A 1-6 잔여 · SR-2 · WF-2).

    Args:
        trials: 평가 순서대로의 전체 시도 기록. 비어 있지 않아야 한다.
        failures: 시도 집계.

    Returns:
        최적 파라미터와 전체 시도 로그를 담은 SearchResult.

    Raises:
        RuntimeError: 모든 시도가 예외로 실패했거나, 유한한 목적값이 하나도 없을 때.
    """
    n = len(trials)
    if failures.count >= n:
        raise RuntimeError(
            f"모든 시도가 예외로 실패했습니다 ({failures.count}/{n}) — "
            f"임의 파라미터로 진행하지 않는다. 첫 예외: {failures.first}"
        )
    if failures.count:
        logger.warning(
            "탐색 시도 %d/%d 개가 예외로 실패해 -inf 로 기록됐다 (첫 예외: %s)",
            failures.count,
            n,
            failures.first,
        )
    n_finite = sum(1 for t in trials if np.isfinite(t.objective))
    non_finite = n - n_finite - failures.count  # 예외 없이 −inf/NaN 을 돌려준 시도
    if n_finite == 0:
        raise RuntimeError(
            f"유한한 목적값을 낸 시도가 없습니다 ({n}개 중 예외 {failures.count}, "
            f"비유한 반환 {non_finite}) — 임의 파라미터로 검증 구간을 돌리지 않는다. "
            f"관측 부족(목적함수 최소 관측 수) 또는 평가기 버그를 확인하십시오. "
            f"첫 예외: {failures.first}"
        )
    if non_finite:
        logger.warning(
            "탐색 시도 %d/%d 개가 비유한 목적값(관측 부족 등)을 돌려줘 -inf 로 기록됐다",
            non_finite,
            n,
        )
    if failures.repeats:
        logger.info(
            "같은 파라미터가 %d번 다시 나와 캐시 값을 썼다 (서로 다른 조합 %d개) — "
            "시도 수 %d 는 그대로 센다",
            failures.repeats,
            n - failures.repeats,
            n,
        )
    best = max(trials, key=lambda t: t.objective)
    return SearchResult(best.params, best.objective, trials)


def _bayesian(
    evaluate: Callable[[Params], float],
    space: ParamSpace,
    n_trials: int,
    rng: np.random.Generator,
) -> SearchResult:
    """GP + Expected Improvement.

    - 초기 max(4, n/4) 회는 랜덤 (GP 워밍업)
    - 커널: RBF, 길이척도 0.25 (정규화 공간 기준), 관측 노이즈 1e-4
    - 획득함수 최적화: 256개 랜덤 후보 중 EI 최대 선택
      (연속 최적화보다 단순하지만 범주형 혼합 공간에서 더 강건)
    - 유한한 목적값이 아직 하나도 없으면 워밍업 뒤에도 랜덤으로 뽑는다.
    - GP 제안이 수치 오류로 실패하면 그 시도는 랜덤 표본으로 대신한다 (SR-5).
    - 이미 평가한 파라미터가 다시 뽑히면 캐시 값을 쓴다 (B-11).

    Args:
        evaluate: params → 목적값 (클수록 좋음).
        space: 파라미터 공간 정의.
        n_trials: 전체 시도 횟수 (워밍업 포함, 1 이상).
        rng: 난수 생성기.

    Returns:
        최적 파라미터와 전체 시도 로그를 담은 SearchResult.

    Raises:
        RuntimeError: 유한한 목적값을 낸 시도가 없을 때 (`_finish`).
    """
    n_init = max(4, n_trials // 4)
    trials: list[Trial] = []
    failures = _Failures()
    cache: dict[ParamsKey, tuple[float, bool]] = {}

    for i in range(n_trials):
        if i < n_init or not _has_finite(trials):
            params = sample_params(space, rng)
        else:
            params = _propose_or_sample(trials, space, rng)
        trials.append(Trial(params, _cached_eval(evaluate, params, failures, cache)))

    return _finish(trials, failures)


def _propose_or_sample(trials: list[Trial], space: ParamSpace, rng: np.random.Generator) -> Params:
    """GP-EI 제안. 제안 단계가 수치 오류로 실패하면 랜덤 표본으로 대신한다.

    제안 단계는 `_safe_eval` 밖이라, 예전에는 여기서 난 `LinAlgError` 하나가
    walk-forward 전체를 멈췄다 (SR-5). 평가가 아니라 '다음 점 고르기'의 실패이므로
    랜덤 표본이 정직한 대안이다. 흔적은 경고로 남긴다.

    Args:
        trials: 지금까지의 시도 기록. 유한한 목적값이 최소 하나 있어야 한다.
        space: 파라미터 공간 정의.
        rng: 난수 생성기.

    Returns:
        다음에 평가할 파라미터.
    """
    try:
        return _propose_ei(trials, space, rng)
    except (np.linalg.LinAlgError, ValueError, FloatingPointError, ZeroDivisionError) as exc:
        logger.warning("GP 제안 실패 → 이번 시도는 랜덤 표본으로 대신한다: %r", exc, exc_info=True)
        return sample_params(space, rng)


def _has_finite(trials: list[Trial]) -> bool:
    """유한한 목적값을 가진 시도가 하나라도 있는지.

    Args:
        trials: 지금까지의 시도 기록.

    Returns:
        하나라도 있으면 True.
    """
    return any(np.isfinite(t.objective) for t in trials)


def _propose_ei(trials: list[Trial], space: ParamSpace, rng: np.random.Generator) -> Params:
    """시도 기록으로 GP 를 적합하고 EI 가 가장 큰 후보를 고른다.

    목적값은 평균 0·표준편차 1 로 정규화한 뒤 쓴다. 후보는 256개 무작위 표본.

    - 같은 파라미터의 관측은 첫 하나만 쓴다 (커널 행렬에 중복 행을 넣지 않는다).
    - −inf 시도(예외·관측 부족)는 '관측된 최악값'으로 GP 에 넣는다. 빼면 GP 가
      실패 영역을 모르는 채 같은 곳을 다시 제안한다 (SR-5).
    - 이미 평가한 파라미터와 같은 후보는 빼고 고른다 (B-11). 후보가 전부 이미
      평가한 것이면(작은 범주형 공간이 소진됨) 그중에서 고르고, 평가는 캐시가 맡는다.

    Args:
        trials: 지금까지의 시도 기록. 유한한 목적값이 최소 하나 있어야 한다.
        space: 파라미터 공간 정의.
        rng: 난수 생성기.

    Returns:
        다음에 평가할 파라미터.
    """
    unique: dict[ParamsKey, Trial] = {}
    for t in trials:
        unique.setdefault(params_key(t.params), t)
    done = list(unique.values())
    finite = np.asarray([t.objective for t in done if np.isfinite(t.objective)])
    worst = float(finite.min())
    x_obs = np.stack([_encode(t.params, space) for t in done])
    y_obs = np.asarray([t.objective if np.isfinite(t.objective) else worst for t in done])

    y_mean, y_std = y_obs.mean(), y_obs.std()
    y_norm = (y_obs - y_mean) / y_std if y_std > 0 else y_obs * 0.0

    length_scale, noise = 0.25, 1e-4
    k_xx = _rbf(x_obs, x_obs, length_scale) + noise * np.eye(len(x_obs))
    k_inv_y = np.linalg.solve(k_xx, y_norm)
    k_inv = np.linalg.inv(k_xx)

    sampled = [sample_params(space, rng) for _ in range(256)]
    candidates = [p for p in sampled if params_key(p) not in unique] or sampled
    x_cand = np.stack([_encode(p, space) for p in candidates])
    k_star = _rbf(x_cand, x_obs, length_scale)

    mu = k_star @ k_inv_y
    var = np.clip(1.0 - np.einsum("ij,jk,ik->i", k_star, k_inv, k_star), 1e-12, None)
    sigma = np.sqrt(var)

    best_y = y_norm.max()
    z = (mu - best_y) / sigma
    ei = sigma * (z * stats.norm.cdf(z) + stats.norm.pdf(z))
    return candidates[int(np.argmax(ei))]


def _rbf(a: np.ndarray, b: np.ndarray, length_scale: float) -> np.ndarray:
    """RBF 커널 행렬 exp(−‖a_i − b_j‖² / (2ℓ²)).

    Args:
        a: (m × d) 점 배열.
        b: (n × d) 점 배열.
        length_scale: 길이척도 ℓ.

    Returns:
        (m × n) 커널 행렬.
    """
    d2 = ((a[:, None, :] - b[None, :, :]) ** 2).sum(axis=-1)
    return np.asarray(np.exp(-0.5 * d2 / length_scale**2))
