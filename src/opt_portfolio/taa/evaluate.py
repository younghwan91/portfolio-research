"""9개 구성 평가와 채택 판정.

**PBO 가 주 관문이다.** 여기서의 탐색은 파라미터 적합이 아니라 *9개 구성 중
하나 고르기* 이고, CSCV 가 정확히 그 상황을 다룬다 — 인샘플 1등이 아웃샘플에서
중앙값 아래로 떨어질 확률.

DSR 은 보조다. **월별 수익률을 그대로 넘긴다 — 연율화 금지** (docstring 요구).
이 저장소는 연율화 주기를 이미 두 번 틀렸다.

**Sharpe·DSR 은 초과수익 기준이다.** 기간당 무위험수익률
`constants.RISK_FREE_RATE / 12`(연 5% 상수)를 뺀다 — 팩터 엔진(`WalkForwardResult`)·
`analysis/metrics.py` 와 같은 규약이다. 예전에는 원수익률로 재서 같은 이름의 지표가
서브시스템마다 다른 정의였고, rf 만큼 SR 이 부풀어 DSR 이 낙관 쪽으로 기울었다
(AUDIT A 1-1 의 TAA 호출부, CLAUDE.md §1-b). **PBO 도 같은 초과수익 Sharpe 로 순위를
매긴다**(`taa_pbo`, 2026-12-20 결정, #120). 원수익률 Sharpe 는 변동성이 다른 구성 사이에서
IS 최적을 바꿔, 실제 선택 규칙(초과수익 Sharpe)이 아닌 다른 규칙의 과적합을 잰다
(`05-math-spec.md` §6 OF-2). 원수익률로 쟀던 게시값 0.897 은 초과수익으로 0.778 이 된다.

**아홉 개가 같은 구간을 보지 않으면 비교 자체가 성립하지 않는다.** BAA 계열은
BIL 상장(2007-05) 이후 12개월 모멘텀 워밍업이 끝나야 시작하지만 spy·
static_60_40·vaa_g4 는 더 일찍 시작한다. 절단 없이 지표를 계산하면 "60/40 을
이겼다"는 채택 기준이 BAA 에게는 2008년 폭락 일부를 뺀 구간에서, 60/40 에게는
포함한 구간에서 매겨지는 꼴이 된다. `evaluate_all` 은 아홉 개 수익률 인덱스의
교집합으로 **먼저** 자른 뒤에만 지표를 계산한다 (실측 공통 구간 2008-07-31 ~
2026-08-31, 218개월 — `docs/taa/01-results.md` §0).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from types import MappingProxyType

import numpy as np
import pandas as pd

from ..constants import MONTHS_PER_YEAR, RISK_FREE_RATE
from ..factor.research.overfitting import (
    deflated_sharpe_ratio,
    probability_of_backtest_overfitting,
)
from .backtest import run_spec
from .registry import N_TRIALS, REGISTERED

logger = logging.getLogger(__name__)

#: 설계 문서 §6 의 채택 기준. 결과를 보고 바꾸지 않는다 — 그래서 읽기 전용이다.
#: PBO 문턱 0.5 는 설계 문서 §5 의 "중앙값 아래로 떨어질 확률" 정의를 그대로 쓴 값이고,
#: 팩터 엔진 관문 ④(`05-math-spec.md`, PBO < 0.3)보다 느슨하다. 두 서브시스템의 PBO
#: 판정은 같은 문턱이 아니다 — 비교할 때 주의한다.
ADOPTION: Mapping[str, float] = MappingProxyType(
    {
        "mdd_limit": -0.20,
        "dsr_gate": 0.95,
        "pbo_limit": 0.5,
    }
)


def summarize(
    name: str, returns: pd.Series, risk_free_rate: float = RISK_FREE_RATE
) -> dict[str, float | str]:
    """월별 수익률 → 지표. 연율화는 12 로 한다.

    MDD 는 원금(진입 시점, 값 1.0)을 equity 곡선 맨 앞에 붙인 뒤 잰다. 안
    붙이면 첫 달 손실이 자기 자신의 cummax 가 되어 그 낙폭이 통째로 빠진다
    — `backtest.py` 의 `_equity_from_returns` 가 같은 이유로 원금을 붙이는
    것과 같은 규약이다. `BacktestOutput.equity` 는 그 규약을 이미 지키지만
    이 함수는 공통 구간으로 자른 `returns`(`evaluate_all` 의 `matrix`)만
    받으므로 여기서 다시 붙여야 한다. 실측: `baa_bal_tranche` 는 이 누락으로
    MDD 가 −9.72%로 보고됐으나 실제는 −11.31%다 (Calmar 0.835 → 0.717,
    `docs/taa/01-results.md` §0 — 2026-08-17 측정, 이후 수정 전 값).

    Sharpe·DSR 은 기간당 `risk_free_rate / 12` 를 뺀 초과수익으로 잰다(모듈 docstring).
    CAGR·MDD·Calmar·변동성은 원수익률 그대로다.

    Args:
        name: 구성 이름 (결과의 `name` 값).
        returns: 월별 수익률 시리즈 (소수, 연율화하지 않은 값).
        risk_free_rate: 연 무위험 이자율 (소수, 기본 `constants.RISK_FREE_RATE`).
            0 이면 예전의 원수익률 Sharpe·DSR 이다.

    Returns:
        `name`·`cagr`·`mdd`(음수)·`vol`(연율)·`calmar`·`sharpe`(연율, 초과수익)·
        `dsr`(초과수익)·`months`(기간 수) 사전. 변동성이나 MDD 가 0 이면 해당 비율은 NaN.
    """
    rf_per_period = risk_free_rate / MONTHS_PER_YEAR
    equity = pd.concat([pd.Series([1.0]), (1 + returns).cumprod()], ignore_index=True)
    years = len(returns) / MONTHS_PER_YEAR
    cagr = float(equity.iloc[-1] ** (1 / years) - 1)
    mdd = float((equity / equity.cummax() - 1).min())
    vol = float(returns.std() * np.sqrt(MONTHS_PER_YEAR))
    excess_mean = float(returns.mean()) - rf_per_period
    # DSR 은 기간(월별) 수익률을 그대로 받는다 — 연율화한 값을 넘기면 공식의
    # 왜도/첨도 보정이 기간 단위 SR 을 전제한다는 가정이 깨진다.
    dsr = float(deflated_sharpe_ratio(returns, N_TRIALS, risk_free_rate_per_period=rf_per_period))
    return {
        "name": name,
        "cagr": cagr,
        "mdd": mdd,
        "vol": vol,
        "calmar": cagr / abs(mdd) if mdd else float("nan"),
        "sharpe": excess_mean * MONTHS_PER_YEAR / vol if vol else float("nan"),
        "dsr": dsr,
        "months": float(len(returns)),
    }


def common_window(returns: dict[str, pd.Series]) -> pd.DatetimeIndex:
    """모든 구성 수익률 인덱스의 교집합.

    지표를 계산하기 **전에** 이걸로 자른다. 그렇지 않으면 늦게 시작하는
    구성(BAA 계열)과 일찍 시작하는 구성(spy·60/40·vaa_g4)이 서로 다른 길이의
    구간에서 비교되고, 그중 하나가 2008년 폭락처럼 결과를 지배하는 구간을
    빼먹은 채 "이겼다"고 판정될 수 있다.

    자르기 전에 시리즈마다 **중간 구멍**(첫 달과 마지막 달 사이에 빠진 월말)을
    검사해 예외를 던진다 — 교집합은 구멍 난 달을 모든 구성에서 조용히 지우고,
    뒤따르는 `matrix.isna()` 검사는 정의상 그걸 못 잡는다(CLAUDE.md §1). 앞뒤
    가장자리에서 잘린 행 수(워밍업 차이)는 구성별로 로그한다.

    Args:
        returns: 구성 이름 → 월별 수익률 시리즈 (월말 인덱스).

    Returns:
        모든 시리즈에 공통인 날짜 인덱스 (오름차순). 겹치지 않으면 빈 인덱스.

    Raises:
        ValueError: `returns` 가 비었거나, 어느 시리즈든 중간에 빠진 월말이 있으면.
    """
    if not returns:
        raise ValueError("공통 구간을 계산할 수익률이 없다")
    for name, r in returns.items():
        if len(r) == 0:
            continue
        expected = pd.date_range(r.index.min(), r.index.max(), freq="ME")
        holes = expected.difference(r.index)
        if len(holes):
            raise ValueError(
                f"[{name}] 수익률 중간에 빠진 월말 {len(holes)}개 — 예: "
                f"{[str(d.date()) for d in holes[:5]]} (조용한 절단 금지)"
            )

    idx: pd.DatetimeIndex | None = None
    for r in returns.values():
        idx = r.index if idx is None else idx.intersection(r.index)
    assert idx is not None
    idx = idx.sort_values()

    if len(idx):
        for name, r in returns.items():
            lead = int((r.index < idx[0]).sum())
            trail = int((r.index > idx[-1]).sum())
            if lead or trail:
                logger.info(
                    "[%s] 공통 구간으로 앞 %d개월·뒤 %d개월을 잘랐다 (%d → %d개월)",
                    name,
                    lead,
                    trail,
                    len(r),
                    len(idx),
                )
    return idx


def evaluate_all(
    daily: pd.DataFrame,
    start: pd.Timestamp | None,
    end: pd.Timestamp | None,
    cost_bps: float,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """등록된 9개 구성을 모두 돌리고, 공통 구간으로 자른 뒤 지표를 계산한다.

    구성마다 `backtest.run_spec` 이 스펙의 `ma_overlay`·`n_tranches` 필드대로
    진입점을 고른다.

    Args:
        daily: 일별 배당조정 가격 패널 (거래일 × 티커).
        start: 검증 구간 시작 (None 이면 데이터 처음부터).
        end: 검증 구간 끝 (None 이면 데이터 끝까지).
        cost_bps: 편도 거래비용 (bp). 드리프트 후 실제 비중 대비 회전에 적용된다.

    Returns:
        (지표표, 수익률 행렬) — 행렬은 공통 구간 × 9개 구성, PBO 입력용.
        지표표는 구성 이름 인덱스에 `summarize` 열과 `defensive`(방어 비율) 열.
        `defensive` 도 다른 열과 같은 공통 구간에서 잰다(이평 오버레이 현금 달 포함).

    Raises:
        ValueError: 공통 구간이 비었거나, 공통 구간 안에 결측이 남았으면.
    """
    rets: dict[str, pd.Series] = {}
    defensive: dict[str, pd.Series] = {}
    for name, spec in REGISTERED.items():
        out = run_spec(spec, daily, start=start, end=end, cost_bps=cost_bps)
        rets[name] = out.returns
        defensive[name] = out.defensive_by_month

    window = common_window(rets)
    if len(window) == 0:
        raise ValueError("9개 구성의 공통 구간이 비었다 — 데이터 구간을 확인하라")

    matrix = pd.DataFrame({name: r.reindex(window) for name, r in rets.items()})
    if matrix.isna().any().any():
        # window 는 정의상 모든 인덱스의 교집합이므로 이 자리에 결측이 남으면
        # reindex 대상이 아니라 원본 시리즈 자체에 구멍(조용한 절단)이 있다는
        # 뜻이다 — 여기서 잡아내야지 지표 계산에 흘려보내면 안 된다.
        raise ValueError("공통 구간인데 결측이 남았다 — 원본 수익률 시리즈를 의심하라")

    rows = []
    for name in REGISTERED:
        ratio = float(defensive[name].reindex(window).mean())
        rows.append({**summarize(name, matrix[name]), "defensive": ratio})
    metrics = pd.DataFrame(rows).set_index("name")
    return metrics, matrix


def taa_pbo(matrix: pd.DataFrame, risk_free_rate: float = RISK_FREE_RATE) -> float:
    """수익률 행렬의 PBO — 초과수익 Sharpe 로 순위를 매긴다(Sharpe·DSR 과 같은 규약).

    기간당 무위험수익률 `risk_free_rate / 12` 를 `probability_of_backtest_overfitting` 에
    넘긴다. 블록 10개·조합 상한 252(전수)는 기본값 그대로다.

    Args:
        matrix: 공통 구간 × 구성 월별 수익률 행렬(`evaluate_all` 의 두 번째 반환값).
        risk_free_rate: 연 무위험수익률(기본 `constants.RISK_FREE_RATE`). 0 이면 원수익률 순위.

    Returns:
        PBO (0~1).
    """
    rf = risk_free_rate / MONTHS_PER_YEAR
    return probability_of_backtest_overfitting(matrix, risk_free_rate_per_period=rf).pbo


def _finite(value: float) -> bool:
    """값이 유한한 실수인지.

    Args:
        value: 검사할 값 (지표표의 칸 — 실수가 아닐 수도 있다).

    Returns:
        실수로 바꿀 수 있고 NaN·inf 가 아니면 True.
    """
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def verdict(
    metrics: pd.DataFrame,
    pbo: float,
    baseline_calmar: float,
    baseline_name: str | None = None,
) -> pd.DataFrame:
    """채택 기준 적용. 하나라도 못 넘으면 기각하고 이유를 적는다.

    `baseline_name` 을 넘기면 그 행(보통 60/40)에는 Calmar-vs-베이스라인
    관문을 적용하지 않는다. 베이스라인은 후보가 비교당하는 **기준선**이지
    그 자신과 비교될 후보가 아니다 — `calmar <= baseline_calmar` 는
    베이스라인 자신에게 늘 참이라(자기 자신과 "초과"가 성립할 수 없다)
    이 예외가 없으면 static_60_40 은 다른 성적과 무관하게 항상 기각된다.
    지정하지 않으면(`None`) 전 행에 동일하게 적용되고 사유에는 "기준선"이라 적는다.

    지표가 NaN 이면 그 관문은 통과가 아니라 **기각 사유**("계산 불가")다. 예전에는
    NaN 과의 비교가 늘 False 라 계산 못 한 지표가 관문을 조용히 통과했다.

    Args:
        metrics: `evaluate_all` 의 지표표 (구성 이름 인덱스, `mdd`·`dsr`·`calmar` 열).
        pbo: 9개 구성 전체의 PBO (0~1). 모든 행에 같은 값으로 적용된다.
        baseline_calmar: 비교 기준선(보통 60/40)의 Calmar.
        baseline_name: 기준선 행 이름. 이 행은 Calmar 관문을 건너뛰고, 다른 행의
            사유에 이 이름이 기준선으로 적힌다.

    Returns:
        구성 이름 인덱스에 `adopted`(bool)·`reason`(기각 사유, 없으면 "—") 열.
    """
    label = baseline_name or "기준선"
    rows = []
    for name, row in metrics.iterrows():
        reasons: list[str] = []
        if not _finite(pbo):
            reasons.append("PBO 계산 불가")
        elif pbo > ADOPTION["pbo_limit"]:
            reasons.append(f"PBO {pbo:.2f} > {ADOPTION['pbo_limit']}")
        if not _finite(row["mdd"]):
            reasons.append("MDD 계산 불가")
        elif row["mdd"] < ADOPTION["mdd_limit"]:
            reasons.append(f"MDD {row['mdd']:.1%} 가 한도 초과")
        if not _finite(row["dsr"]):
            reasons.append("DSR 계산 불가")
        elif row["dsr"] < ADOPTION["dsr_gate"]:
            reasons.append(f"DSR {row['dsr']:.3f} < {ADOPTION['dsr_gate']}")
        if name != baseline_name:
            if not _finite(row["calmar"]) or not _finite(baseline_calmar):
                reasons.append(f"Calmar 비교 불가 ({label} 대비)")
            elif row["calmar"] <= baseline_calmar:
                reasons.append(f"Calmar {row['calmar']:.2f} 가 {label}({baseline_calmar:.2f}) 이하")
        rows.append({"name": name, "adopted": not reasons, "reason": " · ".join(reasons) or "—"})
    return pd.DataFrame(rows).set_index("name")
