"""
백테스트 티어시트 — 자기완결 HTML 리포트

UX 원칙: **이 리포트의 임무는 자기기만 방지다.**
- 최상단은 수익률이 아니라 판정 게이트 5개 (OOS Sharpe → DSR → 안정성 →
  PBO → 비용 민감도). walk-forward 를 안 거쳤으면 게이트가 '미실행'으로
  비어 있고, 리포트 전체에 '참고용' 배지가 붙는다.
- 모든 실행이 불변 HTML 파일 하나로 남는다 — 외부 의존성 없음(CDN·폰트·
  이미지 전부 인라인), 나중에 열어도 그대로. 연구 증거는 세션이 아니라
  파일이어야 한다.

시각 규격은 dataviz 검증 팔레트를 따른다 (라이트/다크 자동, 색약 안전).
"""

from __future__ import annotations

import html
import json
import math
from dataclasses import dataclass, replace
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from opt_portfolio.factor.backtest.engine import BacktestResult
from opt_portfolio.factor.optimize.search import ParamSpace, ParamSpec
from opt_portfolio.factor.optimize.walkforward import WalkForwardResult
from opt_portfolio.factor.research.overfitting import DSR_GATE_THRESHOLD, PBO_GATE_THRESHOLD

#: 관문 ① — OOS (초과수익) Sharpe 가 이 값을 넘어야 한다 (`05-math-spec.md` 판정 절차).
OOS_SHARPE_GATE = 0.5

#: 관문 ③ — 폴드 간 흔들림이 탐색 공간의 이 비율 이내여야 한다.
STABILITY_GATE = 1 / 3

#: 관문 ⑤ — 비용 2배에서도 Sharpe 가 이 값을 넘어야 한다.
COST_STRESS_SHARPE_GATE = 0.3

# ------------------------------------------------------------------ 팔레트
# dataviz 레퍼런스 팔레트. 글자에 쓰는 색은 배경 대비 WCAG 4.5:1 이상이다 (리뷰 RP-9):
# 라이트 --muted #6b6a65 ≈ 5.2:1, --serious-text #a4461f ≈ 5.8:1, 판정 글자는 --good-text.
# 다크는 상태 글자색(--critical·--serious-text)을 따로 둔다 (라이트 값은 다크 배경에서 3.6:1).

_CSS = """
:root {
  color-scheme: light;
  --surface: #fcfcfb; --page: #f9f9f7;
  --ink: #0b0b0b; --ink-2: #52514e; --muted: #6b6a65;
  --grid: #e1e0d9; --axis: #c3c2b7; --ring: rgba(11,11,11,0.10);
  --s1: #2a78d6; --neg: #d03b3b;
  --good: #0ca30c; --warn: #fab219; --serious: #ec835a; --critical: #d03b3b;
  --good-text: #006300; --serious-text: #a4461f;
}
@media (prefers-color-scheme: dark) {
  :root:where(:not([data-theme="light"])) {
    color-scheme: dark;
    --surface: #1a1a19; --page: #0d0d0d;
    --ink: #ffffff; --ink-2: #c3c2b7; --muted: #898781;
    --grid: #2c2c2a; --axis: #383835; --ring: rgba(255,255,255,0.10);
    --s1: #3987e5; --neg: #e66767; --critical: #e66767;
    --good-text: #0ca30c; --serious-text: #ec835a;
  }
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --surface: #1a1a19; --page: #0d0d0d;
  --ink: #ffffff; --ink-2: #c3c2b7; --muted: #898781;
  --grid: #2c2c2a; --axis: #383835; --ring: rgba(255,255,255,0.10);
  --s1: #3987e5; --neg: #e66767; --critical: #e66767;
  --good-text: #0ca30c; --serious-text: #ec835a;
}
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--page); color: var(--ink);
  font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
  font-size: 14px; line-height: 1.5;
}
main { max-width: 1080px; margin: 0 auto; padding: 24px 20px 48px; }
h1 { font-size: 20px; margin: 0; }
h2 { font-size: 15px; margin: 28px 0 10px; color: var(--ink-2); }
.sub { color: var(--muted); font-size: 12.5px; margin-top: 4px; }
.badge { display: inline-block; padding: 2px 10px; border-radius: 99px;
  font-size: 12px; font-weight: 600; vertical-align: middle; margin-left: 10px; }
.badge.ref { background: var(--warn); color: #0b0b0b; }
.badge.official { background: #006300; color: #fff; }
.card { background: var(--surface); border: 1px solid var(--ring);
  border-radius: 10px; padding: 16px; }
.row { display: grid; gap: 10px; }
.gates { grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); }
.tiles { grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); }
.gate .name { font-size: 12px; color: var(--ink-2); }
.gate .verdict { font-weight: 700; margin-top: 2px; }
.gate .detail { font-size: 11.5px; color: var(--muted); margin-top: 2px; }
.tile .label { font-size: 12px; color: var(--ink-2); }
.tile .value { font-size: 22px; font-weight: 650; margin-top: 2px; }
.pos { color: var(--good-text); }
.negv { color: var(--neg); }
.warning { color: var(--serious-text); font-weight: 600; }
svg text { font-family: inherit; }
table { border-collapse: collapse; width: 100%; font-size: 13px; }
th { text-align: right; color: var(--ink-2); font-weight: 600;
  border-bottom: 1px solid var(--axis); padding: 6px 10px; }
th:first-child, td:first-child { text-align: left; }
td { text-align: right; padding: 5px 10px; border-bottom: 1px solid var(--grid);
  font-variant-numeric: tabular-nums; }
.footer { margin-top: 32px; color: var(--muted); font-size: 12px;
  border-top: 1px solid var(--grid); padding-top: 12px; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 4px; }
.chip { border: 1px solid var(--ring); border-radius: 99px; padding: 3px 10px;
  font-size: 12.5px; background: var(--page); }
.chip b { font-variant-numeric: tabular-nums; }
.chip .w { color: var(--muted); margin-left: 5px;
  font-variant-numeric: tabular-nums; }
.funnel { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap;
  color: var(--ink-2); font-size: 13px; margin: 0 0 12px; }
.funnel b { font-size: 17px; color: var(--ink); font-weight: 650; }
.funnel .arrow { color: var(--muted); }
#tip { position: fixed; pointer-events: none; background: var(--surface);
  border: 1px solid var(--ring); border-radius: 6px; padding: 6px 9px;
  font-size: 12px; display: none; box-shadow: 0 2px 8px rgba(0,0,0,.12); z-index: 9; }
"""

_TOOLTIP_JS = """
const tip = document.getElementById('tip');
document.querySelectorAll('[data-tip]').forEach(el => {
  el.addEventListener('mousemove', e => {
    tip.innerHTML = el.dataset.tip; tip.style.display = 'block';
    tip.style.left = Math.min(e.clientX + 14, innerWidth - 180) + 'px';
    tip.style.top = (e.clientY + 14) + 'px';
  });
  el.addEventListener('mouseleave', () => tip.style.display = 'none');
});
document.querySelectorAll('svg.hoverline').forEach(svg => {
  const pts = JSON.parse(svg.dataset.points);
  const cross = svg.querySelector('.cross');
  svg.addEventListener('mousemove', e => {
    const r = svg.getBoundingClientRect();
    const x = (e.clientX - r.left) / r.width * svg.viewBox.baseVal.width;
    let best = 0, bd = 1e18;
    for (let i = 0; i < pts.length; i++) {
      const d = Math.abs(pts[i][0] - x);
      if (d < bd) { bd = d; best = i; }
    }
    const p = pts[best];
    cross.setAttribute('transform', `translate(${p[0]},0)`);
    cross.style.display = 'block';
    cross.querySelector('circle').setAttribute('cy', p[1]);
    tip.innerHTML = p[2]; tip.style.display = 'block';
    tip.style.left = Math.min(e.clientX + 14, innerWidth - 180) + 'px';
    tip.style.top = (e.clientY + 14) + 'px';
  });
  svg.addEventListener('mouseleave', () => {
    cross.style.display = 'none'; tip.style.display = 'none';
  });
});
"""


@dataclass(frozen=True)
class Gate:
    """판정 게이트 하나 — 05-math-spec.md 의 5단계.

    Attributes:
        name: 게이트 이름 (예: "① OOS Sharpe > 0.5").
        verdict: "통과" | "실패" | "미실행".
        detail: 판정 근거 한 줄 (측정값 또는 미실행 사유).
        color: 판정 색 — good | critical | muted (`_VERDICT_COLOR` 가 CSS 로 바꾼다).
    """

    name: str
    verdict: str  # "통과" | "실패" | "미실행"
    detail: str
    color: str  # good | critical | muted


#: 판정 글자색 — 글자에는 대비 4.5:1 을 넘는 `--good-text` 를 쓴다 (`--good` 은 3.3:1).
_VERDICT_COLOR = {
    "good": "var(--good-text)",
    "critical": "var(--critical)",
    "muted": "var(--muted)",
}


def _pass_fail(name: str, passed: bool, detail: str) -> Gate:
    """통과/실패 게이트를 만든다.

    Args:
        name: 게이트 이름.
        passed: 통과 여부.
        detail: 판정 근거.

    Returns:
        색까지 정해진 `Gate`.
    """
    return Gate(name, "통과" if passed else "실패", detail, "good" if passed else "critical")


def _axis_instability(values: pd.Series, spec: ParamSpec) -> float | None:
    """한 탐색 축의 폴드 간 흔들림을 공간 대비 비율로 잰다.

    - 수치 축(`int`·`float`): 폴드 값의 IQR / 탐색 구간 폭(hi − lo).
    - 범주 축(`cat`): 최빈값 밖 폴드의 비율 (모든 폴드가 같은 값이면 0).

    Args:
        values: 폴드별 선택값.
        spec: 탐색 공간의 축 정의 (예: `("int", 10, 50)`).

    Returns:
        0 이상 비율. 폭이 0 인 고정 축·모르는 유형·값이 없으면 None (판정에서 뺀다).
    """
    kind = spec[0]
    if kind in ("int", "float"):
        lo, hi = float(spec[1]), float(spec[2])
        numeric = pd.to_numeric(values, errors="coerce").dropna()
        if hi <= lo or numeric.empty:
            return None
        return float(numeric.quantile(0.75) - numeric.quantile(0.25)) / (hi - lo)
    if kind == "cat":
        counts = values.dropna().astype(str).value_counts(normalize=True)
        return None if counts.empty else 1.0 - float(counts.iloc[0])
    return None


def _stability_gate(wf: WalkForwardResult, space: ParamSpace | None) -> Gate:
    """관문 ③ — 폴드 간 선택 파라미터의 흔들림이 탐색 공간의 1/3 이내인가.

    분모는 관측된 폴드 값의 범위가 아니라 **탐색 공간**이다 (리뷰 RP-1). 관측 범위로
    나누면 값이 둘만 달라도 IQR/범위 ≈ 0.5 라 거의 항상 실패하고, 모두 같으면
    통과하는 이진 판정이 된다. 범주 축도 본다. 폴드가 하나면 흔들림을 잴 수 없어
    '미실행'이다.

    Args:
        wf: walk-forward 결과.
        space: 탐색 공간. None 이면 분모가 없어 '미실행'.

    Returns:
        관문 ③ 게이트.
    """
    name = "③ 파라미터 안정성"
    params = wf.param_stability()
    if len(params) < 2:
        return Gate(name, "미실행", f"폴드 {len(params)}개 — 폴드 간 흔들림을 잴 수 없다", "muted")
    if not space:
        return Gate(name, "미실행", "탐색 공간 필요 — 흔들림을 공간 폭과 비교한다", "muted")
    ratios: dict[str, float] = {}
    for key, spec in space.items():
        if key not in params.columns:
            continue
        ratio = _axis_instability(params[key], spec)
        if ratio is not None:
            ratios[key] = ratio
    if not ratios:
        return Gate(name, "통과", "흔들릴 수 있는 탐색 축 없음", "good")
    worst = max(ratios, key=ratios.__getitem__)
    detail = f"최대 흔들림 {worst} {ratios[worst]:.2f} (공간 대비, 문턱 1/3)"
    return _pass_fail(name, ratios[worst] <= STABILITY_GATE, detail)


def _judgment_gates(
    wf: WalkForwardResult | None,
    *,
    space: ParamSpace | None = None,
    pbo: float | None = None,
    cost_stress_sharpe: float | None = None,
) -> list[Gate]:
    """판정 게이트 5개를 매긴다 — 문턱은 `05-math-spec.md` 판정 절차와 같은 상수다.

    ①~③ 은 walk-forward 결과로, ④ 는 `opt-factor pbo` 결과로, ⑤ 는 비용 2배
    재실행의 OOS Sharpe 로 판정한다 (리뷰 RP-7). 입력이 없는 관문은 '미실행'이다.

    Args:
        wf: walk-forward 결과. None 이면 ①~③ 이 '미실행'.
        space: 탐색 공간 — 관문 ③ 의 분모.
        pbo: PBO 값 (`opt-factor pbo --out`). None 이면 ④ '미실행'.
        cost_stress_sharpe: 비용 2배 walk-forward 의 OOS Sharpe. None 이면 ⑤ '미실행'.

    Returns:
        ①~⑤ 순서의 게이트 5개.
    """
    names = (
        f"① OOS Sharpe > {OOS_SHARPE_GATE:g}",
        f"② Deflated Sharpe ≥ {DSR_GATE_THRESHOLD:g}",
        "③ 파라미터 안정성",
        f"④ PBO < {PBO_GATE_THRESHOLD:g}",
        f"⑤ 비용 2배 Sharpe > {COST_STRESS_SHARPE_GATE:g}",
    )
    skip = "walk-forward(optimize) 실행 필요"
    if wf is None:
        gates = [Gate(n, "미실행", skip, "muted") for n in names[:3]]
    else:
        oos_sharpe = wf.sharpe()
        dsr = wf.deflated_sharpe()
        gates = [
            _pass_fail(names[0], oos_sharpe > OOS_SHARPE_GATE, f"OOS Sharpe {oos_sharpe:.2f}"),
            _pass_fail(
                names[1],
                dsr >= DSR_GATE_THRESHOLD,
                f"DSR {dsr:.3f} (시도 {wf.n_trials_total}회 반영)",
            ),
            _stability_gate(wf, space),
        ]
    if pbo is None:
        gates.append(Gate(names[3], "미실행", "opt-factor pbo --out 결과 필요", "muted"))
    else:
        gates.append(_pass_fail(names[3], pbo < PBO_GATE_THRESHOLD, f"PBO {pbo:.3f}"))
    if cost_stress_sharpe is None:
        gates.append(Gate(names[4], "미실행", "비용 2배 walk-forward 재실행 필요", "muted"))
    else:
        gates.append(
            _pass_fail(
                names[4],
                cost_stress_sharpe > COST_STRESS_SHARPE_GATE,
                f"비용 2배 OOS Sharpe {cost_stress_sharpe:.2f}",
            )
        )
    return gates


# ------------------------------------------------------------------ SVG 조각


def _scale(v: float, lo: float, hi: float, a: float, b: float) -> float:
    """값 구간 [lo, hi] 를 좌표 구간 [a, b] 로 선형 사상한다.

    Args:
        v: 사상할 값.
        lo: 값 구간 하한 (`a` 에 대응).
        hi: 값 구간 상한 (`b` 에 대응).
        a: 좌표 구간 시작.
        b: 좌표 구간 끝. `a > b` 면 축이 뒤집힌다 (SVG 의 y 축).

    Returns:
        사상된 좌표. 구간이 퇴화(`hi <= lo`)하면 `a`·`b` 의 중점.
    """
    if hi <= lo:
        return (a + b) / 2
    return a + (v - lo) / (hi - lo) * (b - a)


#: 에쿼티 눈금 가수 — 촘촘한 것부터 시도해 눈금이 `_MAX_TICKS` 개 이하인 첫 묶음을 쓴다.
_TICK_MANTISSAS: tuple[tuple[float, ...], ...] = (
    (1.0, 1.25, 1.5, 2.0, 3.0, 5.0, 7.5),
    (1.0, 2.0, 3.0, 5.0),
    (1.0, 2.0, 5.0),
    (1.0, 3.0),
    (1.0,),
)
_MAX_TICKS = 7


def _equity_ticks(lo: float, hi: float, max_ticks: int = _MAX_TICKS) -> list[float]:
    """에쿼티 배수 범위 [lo, hi] 안의 '보기 좋은' 눈금 (리뷰 RP-13).

    옛 구현은 1~5배 고정이라 손실 구간(1 미만)과 5배 초과에 눈금이 없었다.
    10의 거듭제곱 × 가수(1·2·5 등)에서 범위 안의 값을 고른다.

    Args:
        lo: 범위 하한 배수 (양수).
        hi: 범위 상한 배수.
        max_ticks: 눈금 최대 개수.

    Returns:
        오름차순 배수 목록. 가장 성긴 묶음도 많으면 고르게 솎는다.
    """
    ticks: list[float] = []
    for mantissas in _TICK_MANTISSAS:
        ticks = [
            m * 10.0**k
            for k in range(-4, 7)
            for m in mantissas
            if lo * (1 - 1e-9) <= m * 10.0**k <= hi * (1 + 1e-9)
        ]
        if len(ticks) <= max_ticks:
            return ticks
    step = -(-len(ticks) // max_ticks)
    return ticks[::step]


def _no_data(text: str = "데이터 없음") -> str:
    """차트 자리에 넣는 안내 문단.

    Args:
        text: 안내 문구.

    Returns:
        `<p class='sub'>` HTML.
    """
    return f"<p class='sub'>{html.escape(text)}</p>"


def _equity_svg(equity: pd.Series, width: int = 1040, height: int = 260) -> str:
    """로그 스케일 에쿼티 곡선 + 크로스헤어 툴팁.

    범위에 맞춘 배수 수준선(`_equity_ticks`)과 연초마다 연도 눈금을 그린다.
    툴팁 데이터는 `len // 400` 간격(최소 1)으로 솎는다. 자산이 0 이하가 되면
    (전손) 로그 축에 그릴 수 없으므로 그 앞까지만 그리고 알린다 — 좌표에
    `nan`·`-inf` 가 들어가면 브라우저가 선 전체를 버린다 (리뷰 RP-13).

    Args:
        equity: 날짜 인덱스 에쿼티 곡선 (배수). NaN·비유한값은 버린다.
        width: SVG viewBox 너비 (px).
        height: SVG viewBox 높이 (px).

    Returns:
        `svg.hoverline` 요소 HTML 문자열. 그릴 점이 없으면 안내 문단.
    """
    eq = equity[np.isfinite(equity.to_numpy(dtype=float))]
    dead = np.flatnonzero(eq.to_numpy(dtype=float) <= 0)
    note = ""
    if dead.size:
        eq = eq.iloc[: int(dead[0])]
        note = _no_data("자산이 0 이하로 떨어진 뒤(전손)는 로그 축에 그릴 수 없어 생략했다.")
    if eq.empty:
        return _no_data("그릴 자산 곡선이 없다") + note
    log_eq = np.log(eq.to_numpy(dtype=float))
    lo, hi = float(log_eq.min()), float(log_eq.max())
    pad_l, pad_r, pad_t, pad_b = 46, 14, 10, 22

    xs = np.linspace(pad_l, width - pad_r, len(eq))
    ys = np.array([_scale(v, lo, hi, height - pad_b, pad_t) for v in log_eq])
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys, strict=True))

    # 그리드: 범위에 맞춘 배수 수준선
    grid_rows = []
    for mult in _equity_ticks(math.exp(lo), math.exp(hi)):
        y = _scale(math.log(mult), lo, hi, height - pad_b, pad_t)
        grid_rows.append(
            f'<line x1="{pad_l}" y1="{y:.1f}" x2="{width - pad_r}" y2="{y:.1f}"'
            f' stroke="var(--grid)" stroke-width="1"/>'
            f'<text x="{pad_l - 6}" y="{y + 4:.1f}" text-anchor="end"'
            f' fill="var(--muted)" font-size="11">{mult:.3g}×</text>'
        )
    # x축: 연도 눈금
    years = pd.Series(range(len(eq)), index=eq.index).resample("YS").first().dropna()
    for pos_idx in years:
        x = xs[int(pos_idx)]
        label = eq.index[int(pos_idx)].year
        grid_rows.append(
            f'<text x="{x:.1f}" y="{height - 6}" text-anchor="middle"'
            f' fill="var(--muted)" font-size="11">{label}</text>'
        )

    points = [
        [round(float(x), 1), round(float(y), 1), f"{d.date()}<br><b>{v:.3f}×</b>"]
        for x, y, d, v in zip(xs, ys, eq.index, eq.to_numpy(), strict=True)
    ]
    step = max(1, len(points) // 400)  # 툴팁 데이터 경량화
    # 속성값은 이스케이프한다 — 툴팁 JS 가 이 문자열을 innerHTML 로 넣는다 (A 3-7)
    data_points = html.escape(json.dumps(points[::step]))
    return f"""
<svg class="hoverline" viewBox="0 0 {width} {height}" data-points="{data_points}"
     style="width:100%;height:auto;display:block">
  {"".join(grid_rows)}
  <line x1="{pad_l}" y1="{height - pad_b}" x2="{width - pad_r}" y2="{height - pad_b}"
        stroke="var(--axis)" stroke-width="1"/>
  <polyline points="{line}" fill="none" stroke="var(--s1)" stroke-width="2"
            stroke-linejoin="round"/>
  <g class="cross" style="display:none">
    <line y1="{pad_t}" y2="{height - pad_b}" stroke="var(--axis)" stroke-width="1"
          stroke-dasharray="3,3"/>
    <circle r="4" fill="var(--s1)" stroke="var(--surface)" stroke-width="2"/>
  </g>
</svg>{note}"""


def _drawdowns(equity: pd.Series) -> np.ndarray:
    """원금 시점 E₀ = 1 을 앞에 붙인 낙폭 경로 (`05-math-spec.md` 지표 규약, RP-14).

    엔진 에쿼티는 `cumprod(1 + r)` 라 첫 값이 1 + r₀ 이다. 그대로 쓰면 첫날 손실이
    자기 자신의 고점이 되어 낙폭에서 빠진다. 자산이 0 이하가 되면 그 뒤는 전손
    (낙폭 −1)이다 — −100% 아래 낙폭을 만들지 않는다.

    Args:
        equity: 에쿼티 곡선 (배수). NaN 은 버린다.

    Returns:
        길이 `len(equity) + 1` 의 낙폭 배열 (첫 값은 원금 시점의 0). 0 이하, −1 이상.
    """
    values = np.concatenate(([1.0], equity.dropna().to_numpy(dtype=float)))
    dead = np.flatnonzero(values <= 0)
    if dead.size:
        values[int(dead[0]) :] = 0.0
    dd: np.ndarray = values / np.maximum.accumulate(values) - 1.0
    return dd


def _drawdown_svg(equity: pd.Series, width: int = 1040, height: int = 130) -> str:
    """에쿼티 곡선의 고점 대비 낙폭을 0 기준선 아래 면적으로 그린다.

    낙폭은 원금 시점 1.0 부터 잰다 (`_drawdowns` — 성과 타일의 최대 낙폭과 같은 규약).

    Args:
        equity: 날짜 인덱스 에쿼티 곡선. NaN 은 버린다.
        width: SVG viewBox 너비 (px).
        height: SVG viewBox 높이 (px).

    Returns:
        최대 낙폭 라벨이 붙은 SVG HTML 문자열. 에쿼티가 비면 안내 문단.
    """
    if equity.dropna().empty:
        return _no_data()
    dd = _drawdowns(equity)
    lo = float(dd.min())
    pad_l, pad_r, pad_t, pad_b = 46, 14, 6, 8

    xs = np.linspace(pad_l, width - pad_r, len(dd))
    ys = np.array([_scale(v, lo, 0.0, height - pad_b, pad_t) for v in dd])
    top = _scale(0.0, lo, 0.0, height - pad_b, pad_t)
    area = (
        f"M {xs[0]:.1f},{top:.1f} "
        + " ".join(f"L {x:.1f},{y:.1f}" for x, y in zip(xs, ys, strict=True))
        + f" L {xs[-1]:.1f},{top:.1f} Z"
    )
    label_y = _scale(lo, lo, 0.0, height - pad_b, pad_t)
    return f"""
<svg viewBox="0 0 {width} {height}" style="width:100%;height:auto;display:block">
  <line x1="{pad_l}" y1="{top:.1f}" x2="{width - pad_r}" y2="{top:.1f}"
        stroke="var(--axis)" stroke-width="1"/>
  <path d="{area}" fill="var(--neg)" opacity="0.28"/>
  <text x="{pad_l - 6}" y="{label_y + 4:.1f}" text-anchor="end" fill="var(--muted)"
        font-size="11">{lo:.1%}</text>
</svg>"""


def _hbar_path(x0: float, x1: float, y: float, h: float, r: float = 4.0) -> str:
    """가로 막대 — 기준선 쪽은 각지고 데이터 끝만 라운드 (마크 규격).

    Args:
        x0: 막대 시작 x (기준선).
        x1: 막대 끝 x (데이터 값).
        y: 막대 윗변 y.
        h: 막대 높이.
        r: 끝 모서리 반지름. 막대 길이와 `h / 2` 를 넘지 않게 줄인다.

    Returns:
        SVG path `d` 문자열. 반지름이 0 이하면 직사각형.
    """
    r = min(r, max(x1 - x0, 0.0), h / 2)
    if r <= 0:
        return f"M {x0},{y} H {x1} V {y + h} H {x0} Z"
    return (
        f"M {x0},{y} H {x1 - r} A {r},{r} 0 0 1 {x1},{y + r} "
        f"V {y + h - r} A {r},{r} 0 0 1 {x1 - r},{y + h} H {x0} Z"
    )


def _holding_freq_svg(holdings: pd.DataFrame, width: int = 1040) -> str:
    """종목별 보유 기간 비중 — 전략이 실제로 무엇을 붙들고 있었는지.

    Args:
        holdings: 비중 패널 (date × ticker). 0 이 아니면 그 날 보유로 센다.
        width: SVG viewBox 너비 (px). 높이는 종목 수로 정한다.

    Returns:
        보유 비중 내림차순 가로 막대 SVG HTML. 보유 기록이 없으면 안내 문단.
    """
    freq = (holdings != 0).mean()
    freq = freq[freq > 0].sort_values(ascending=False)
    if freq.empty:
        return "<p class='sub'>보유 기록 없음</p>"

    row_h, gap, pad_l, pad_r, pad_t = 15.0, 7.0, 52.0, 52.0, 4.0
    height = pad_t + len(freq) * (row_h + gap)
    x_max = width - pad_r

    rows = []
    for i, (ticker, share) in enumerate(freq.items()):
        y = pad_t + i * (row_h + gap)
        x1 = pad_l + (x_max - pad_l) * float(share)
        name = html.escape(str(ticker))
        # 툴팁 문자열은 innerHTML 로 들어가는 HTML 이고, 그 HTML 을 다시 속성값으로
        # 이스케이프한다 — 티커의 특수문자가 마크업이 되지 않는다 (A 3-7).
        tip = html.escape(f"{name}<br><b>{share:.0%}</b> 기간 보유")
        rows.append(
            f'<g data-tip="{tip}">'
            f'<text x="{pad_l - 8}" y="{y + row_h - 3:.1f}" text-anchor="end"'
            f' fill="var(--ink-2)" font-size="12">{name}</text>'
            f'<rect x="{pad_l}" y="{y:.1f}" width="{x_max - pad_l:.1f}"'
            f' height="{row_h}" fill="var(--grid)" opacity="0.5"/>'
            f'<path d="{_hbar_path(pad_l, x1, y, row_h)}" fill="var(--s1)"/>'
            f'<text x="{x_max + 6}" y="{y + row_h - 3:.1f}" fill="var(--muted)"'
            f' font-size="11.5">{share:.0%}</text></g>'
        )
    return (
        f'<svg viewBox="0 0 {width} {height:.0f}" style="width:100%;height:auto;'
        f'display:block">{"".join(rows)}</svg>'
    )


def _holdings_section(
    holdings: pd.DataFrame,
    n_target: int | None,
    universe_avg: float | None,
    n_candidates: int | None = None,
    note: str = "",
) -> str:
    """'포트폴리오 구성' 섹션 — 깔때기, 최근 보유 칩, 보유 기간 비중 막대.

    Args:
        holdings: 비중 패널 (date × ticker).
        n_target: 매 리밸런싱 목표 보유 종목 수. None 이면 실제 최대 보유 수.
        universe_avg: 필터 통과 종목 수의 일평균. None 이나 0 이면 깔때기에서 뺀다.
        n_candidates: 후보(패널) 종목 수. None 이면 깔때기에서 뺀다 — 옛 구현은
            보유 패널의 열 수(= 전 기간 등장 수)를 "후보"로 적었다 (리뷰 RP-6).
        note: 섹션 아래에 붙일 안내 문구 (일반 텍스트).

    Returns:
        섹션 HTML 문자열. `holdings` 가 비면 빈 문자열.
    """
    if holdings.empty:
        return ""
    latest = holdings.iloc[-1]
    latest = latest[latest > 0].sort_values(ascending=False)
    n_unique = int((holdings != 0).any().sum())
    if n_target is None:
        n_target = int((holdings != 0).sum(axis=1).max())

    chips = "".join(
        f'<span class="chip"><b>{html.escape(str(t))}</b><span class="w">{w:.1%}</span></span>'
        for t, w in latest.items()
    )
    funnel: list[str] = []
    if n_candidates:
        funnel += [f"<b>{n_candidates}</b> 후보", '<span class="arrow">→</span>']
    if universe_avg:
        funnel += [f"필터 통과 평균 <b>{universe_avg:.0f}</b>", '<span class="arrow">→</span>']
    funnel += [
        f"매 리밸런싱 <b>{n_target}</b>종목 보유",
        '<span class="arrow">·</span>',
        f"전 기간 등장 <b>{n_unique}</b>종목",
    ]
    note_html = f"<p class='sub'>{html.escape(note)}</p>" if note else ""
    return f"""
  <h2>포트폴리오 구성</h2>
  <div class="card">{note_html}
    <p class="funnel">{" ".join(funnel)}</p>
    <div style="font-size:12px;color:var(--ink-2)">최근 리밸런싱 보유
      ({holdings.index[-1].date()})</div>
    <div class="chips">{chips}</div>
    <div style="font-size:12px;color:var(--ink-2);margin:18px 0 2px">
      종목별 보유 기간 비중</div>
    {_holding_freq_svg(holdings)}
    <p class="sub">100% = 전 구간 보유. 낮을수록 팩터 신호에 따라 교체된 종목.</p>
  </div>"""


def _diverging_rgb(v: float, vmax: float) -> tuple[int, int, int] | None:
    """월수익 → blue(+) / red(−), 회색 중립점. 팔레트 diverging 규약.

    Args:
        v: 월수익률 (소수, 0.05 = 5%).
        vmax: 색이 끝까지 진해지는 절댓값. 이 이상은 같은 색.

    Returns:
        (r, g, b). `v` 가 유한하지 않거나 `vmax <= 0` 이면 None.
    """
    if not np.isfinite(v) or vmax <= 0:
        return None
    t = min(abs(v) / vmax, 1.0)
    # 중립 #f0efec ↔ 파랑 #2a78d6 / 빨강 #d03b3b 선형 보간 (라이트 기준 —
    # 다크에서도 판독 가능하도록 알파 없이 고정 헥스 사용)
    neutral = (240, 239, 236)
    pole = (42, 120, 214) if v >= 0 else (208, 59, 59)
    r, g, b = (round(n + (p - n) * t) for n, p in zip(neutral, pole, strict=True))
    return r, g, b


def _diverging_color(v: float, vmax: float) -> str:
    """월수익 → CSS 배경색 (`_diverging_rgb`).

    Args:
        v: 월수익률 (소수).
        vmax: 색이 끝까지 진해지는 절댓값.

    Returns:
        `rgb(...)` 문자열. 색이 없으면 `var(--grid)`.
    """
    rgb = _diverging_rgb(v, vmax)
    return "var(--grid)" if rgb is None else f"rgb({rgb[0]},{rgb[1]},{rgb[2]})"


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    """sRGB 색의 상대 휘도 (WCAG 2.x).

    Args:
        rgb: (r, g, b) 0..255.

    Returns:
        0(검정)..1(흰색).
    """

    def channel(c: int) -> float:
        """감마를 푼 선형 채널값.

        Args:
            c: 0..255 채널값.

        Returns:
            0..1 선형값.
        """
        s = c / 255.0
        return s / 12.92 if s <= 0.04045 else float(((s + 0.055) / 1.055) ** 2.4)

    r, g, b = (channel(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _text_on(rgb: tuple[int, int, int]) -> str:
    """배경색 위에서 대비가 더 큰 글자색 — 검정 또는 흰색 (리뷰 RP-9).

    검정(#000)과 흰색 중 나은 쪽은 어떤 배경에서도 4.5:1 이상이다 (최악 ≈ 4.58:1).
    옛 구현은 #0b0b0b 고정이라 가장 진한 빨강 셀에서 약 4.1:1 이었다.

    Args:
        rgb: 배경 (r, g, b).

    Returns:
        "#000" 또는 "#fff".
    """
    lum = _relative_luminance(rgb)
    on_black = (lum + 0.05) / 0.05
    on_white = 1.05 / (lum + 0.05)
    return "#000" if on_black >= on_white else "#fff"


def _monthly_heatmap(returns: pd.Series) -> str:
    """일간 수익률을 월별로 복리 합산해 연 × 월 히트맵 표를 만든다.

    색의 상한은 |월수익| 의 95% 분위수(0 이면 5%)이고, 끝 열은 연간 복리수익이다.

    Args:
        returns: 날짜 인덱스 일간 수익률. NaN 은 버린다.

    Returns:
        표 HTML 문자열. 월 데이터가 없으면 안내 문단.
    """
    monthly = (1.0 + returns.dropna()).resample("ME").prod() - 1.0
    if monthly.empty:
        return "<p class='sub'>데이터 없음</p>"
    frame = monthly.to_frame("r")
    frame["y"], frame["m"] = frame.index.year, frame.index.month
    pivot = frame.pivot_table(index="y", columns="m", values="r")
    vmax = float(np.nanquantile(np.abs(pivot.to_numpy()), 0.95)) or 0.05

    head = "".join(f"<th>{m}월</th>" for m in range(1, 13)) + "<th>연간</th>"
    body = []
    for year, row in pivot.iterrows():
        cells = []
        for m in range(1, 13):
            v = row.get(m, np.nan)
            rgb = _diverging_rgb(v, vmax)
            if rgb is not None:
                tip = html.escape(f"{year}-{m:02d}<br><b>{v:+.2%}</b>")
                cells.append(
                    f'<td data-tip="{tip}"'
                    f' style="background:{_diverging_color(v, vmax)};'
                    f'color:{_text_on(rgb)}">{v * 100:+.1f}</td>'
                )
            else:
                cells.append("<td></td>")
        annual = float((1 + row.dropna()).prod() - 1)
        cls = "pos" if annual >= 0 else "negv"
        cells.append(f'<td style="font-weight:650" class="{cls}">{annual:+.1%}</td>')
        body.append(f"<tr><td>{year}</td>{''.join(cells)}</tr>")
    return (
        "<table><thead><tr><th></th>" + head + "</tr></thead>"
        "<tbody>" + "".join(body) + "</tbody></table>"
        "<p class='sub'>단위 %. 파랑 = 상승, 빨강 = 하락 (셀에 마우스를 올리면 정확한 값)</p>"
    )


# ------------------------------------------------------------------ 렌더링


def _fmt(v: float, kind: str) -> str:
    """성과 타일 값을 종류에 맞게 서식화한다.

    Args:
        v: 값.
        kind: "pct"(부호 붙은 %) · "ratio"(소수 둘째 자리) · 그 밖(천 단위 정수).

    Returns:
        서식화된 문자열. 값이 유한하지 않으면 "—".
    """
    if not np.isfinite(v):
        return "—"
    if kind == "pct":
        return f"{v:+.1%}"
    if kind == "ratio":
        return f"{v:.2f}"
    return f"{v:,.0f}"


def render_tearsheet(
    result: BacktestResult,
    *,
    title: str,
    config_summary: dict[str, str],
    ic_table: pd.DataFrame | None = None,
    walk_forward: WalkForwardResult | None = None,
    space: ParamSpace | None = None,
    coverage: pd.DataFrame | None = None,
    universe_avg: float | None = None,
    n_target: int | None = None,
    n_candidates: int | None = None,
    pbo: float | None = None,
    cost_stress_sharpe: float | None = None,
    data_warnings: list[str] | None = None,
) -> str:
    """티어시트 HTML 문자열을 만든다 — 파일 저장은 호출 측.

    `walk_forward` 가 없으면 '참고용' 배지와 경고 문단이 붙고 ①~③ 게이트는
    '미실행'으로 남는다. 있으면 '공식' 배지와 함께 성과 타일·차트·히트맵을
    **walk-forward OOS 수익률**로 만든다 — 배지는 공식인데 숫자는 단일 백테스트인
    화면을 만들지 않는다 (리뷰 RP-2). 보유 구성 섹션만 단일 백테스트 기준이다.
    사용자 입력 문자열(제목·설정·IC 표·커버리지·티커)은 모두 HTML 이스케이프한다
    (A 3-7).

    Args:
        result: 백테스트 결과 (수익률·에쿼티·보유·통계).
        title: 페이지 제목.
        config_summary: 부제에 `키 값` 으로 이어 붙일 설정 요약.
        ic_table: 팩터별 IC 표. None 이거나 비면 IC 섹션을 뺀다.
        walk_forward: walk-forward 결과. 있으면 '공식' 배지와 게이트 판정.
        space: walk-forward 탐색 공간 — 관문 ③ 의 분모.
        coverage: 스토어 커버리지 (`table`·`rows` 열). 푸터에 행 수로 보인다.
        universe_avg: 필터 통과 종목 수의 일평균 (포트폴리오 구성 깔때기).
        n_target: 매 리밸런싱 목표 보유 종목 수. None 이면 실제 최대 보유 수.
        n_candidates: 후보(패널) 종목 수 (깔때기 첫 칸).
        pbo: `opt-factor pbo` 의 PBO — 관문 ④.
        cost_stress_sharpe: 비용 2배 walk-forward 의 OOS Sharpe — 관문 ⑤.
        data_warnings: 스토어가 단 데이터 경고 (`PITStore.data_warnings()` — 생존편향 등).
            제목 바로 아래 경고 문단으로 보인다.

    Returns:
        외부 의존성 없는 자기완결 HTML 문서 문자열 (`<!DOCTYPE html>` 로 시작).
    """
    official = walk_forward is not None
    perf = result
    if walk_forward is not None:
        oos = walk_forward.oos_returns
        perf = replace(
            result,
            returns=oos,
            equity=(1.0 + oos.fillna(0.0)).cumprod(),
            turnover=pd.Series(dtype=float),
            exposure=pd.Series(dtype=float),
        )
    stats = perf.stats()
    badge = (
        '<span class="badge official">공식 — walk-forward OOS</span>'
        if official
        else '<span class="badge ref">참고용 — 단일 백테스트</span>'
    )

    gates = _judgment_gates(
        walk_forward, space=space, pbo=pbo, cost_stress_sharpe=cost_stress_sharpe
    )
    gates_html = "".join(
        f"""<div class="card gate">
  <div class="name">{html.escape(g.name)}</div>
  <div class="verdict" style="color:{_VERDICT_COLOR[g.color]}">{html.escape(g.verdict)}</div>
  <div class="detail">{html.escape(g.detail)}</div>
</div>"""
        for g in gates
    )

    if official:
        # 회전율·리밸런싱 수는 폴드마다 다른 파라미터의 이어 붙인 OOS 에는 정의되지 않는다
        stats = {**stats, "avg_turnover": np.nan, "n_rebalances": np.nan}
    tile_defs = [
        ("CAGR", stats.get("cagr", np.nan), "pct"),
        ("Sharpe", stats.get("sharpe", np.nan), "ratio"),
        ("Sortino", stats.get("sortino", np.nan), "ratio"),
        ("최대 낙폭", stats.get("max_drawdown", np.nan), "pct"),
        ("Calmar", stats.get("calmar", np.nan), "ratio"),
        ("평균 회전율", stats.get("avg_turnover", np.nan), "ratio"),
        ("리밸런싱", stats.get("n_rebalances", np.nan), "int"),
    ]
    tiles_html = "".join(
        f"""<div class="card tile"><div class="label">{label}</div>
<div class="value {("negv" if kind == "pct" and v < 0 else "")}">{_fmt(v, kind)}</div></div>"""
        for label, v, kind in tile_defs
    )

    config_html = html.escape(" · ".join(f"{k} {v}" for k, v in config_summary.items()))

    ic_html = ""
    if ic_table is not None and not ic_table.empty:
        rows = "".join(
            "<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in row) + "</tr>"
            for row in ic_table.itertuples(index=False)
        )
        heads = "".join(f"<th>{html.escape(str(c))}</th>" for c in ic_table.columns)
        ic_html = (
            "<h2>팩터 예측력 (Rank IC, 월간)</h2><div class='card'>"
            f"<table><thead><tr>{heads}</tr></thead><tbody>{rows}</tbody></table>"
            "<p class='sub'>t ≥ 2 가 유의 기준. 소표본에서는 과신 금지.</p></div>"
        )

    coverage_html = ""
    if coverage is not None:
        coverage_html = " · ".join(
            f"{html.escape(str(r.table))} {r.rows:,}행" for r in coverage.itertuples() if r.rows
        )

    warning = (
        ""
        if official
        else """<p class="sub warning">
⚠️ 이 결과는 파라미터 선택 과정을 검증하지 않았다. 전략 승인 판단에 사용 금지 —
공식 성과는 opt-factor optimize (walk-forward + DSR) 로만 만든다.</p>"""
    )

    # 데이터 경고는 공식·참고용과 무관하게 붙는다 — 생존편향은 walk-forward 로도 안 사라진다
    warning += "".join(
        f'\n<p class="sub warning data-warning">⚠️ {html.escape(w)}</p>'
        for w in (data_warnings or [])
    )

    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    returns = perf.returns.dropna()
    span = f"{returns.index[0].date()} ~ {returns.index[-1].date()}" if len(returns) else "—"
    holdings_note = ""
    if official:
        holdings_note = "보유 구성은 단일 백테스트 기준이다 (폴드마다 파라미터가 다르다)."
    holdings_html = _holdings_section(
        result.holdings, n_target, universe_avg, n_candidates, note=holdings_note
    )
    safe_title = html.escape(title)

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{safe_title}</title>
<style>{_CSS}</style>
</head>
<body>
<main>
  <h1>{safe_title}{badge}</h1>
  <div class="sub">{span} · {config_html}</div>
  {warning}

  <h2>판정 게이트 — 이 5개를 통과해야 전략이다</h2>
  <div class="row gates">{gates_html}</div>

  <h2>성과 요약</h2>
  <div class="row tiles">{tiles_html}</div>

  {holdings_html}

  <h2>누적 수익 (로그 스케일)</h2>
  <div class="card">{_equity_svg(perf.equity)}</div>

  <h2>드로다운</h2>
  <div class="card">{_drawdown_svg(perf.equity)}</div>

  <h2>월별 수익률</h2>
  <div class="card" style="overflow-x:auto">{_monthly_heatmap(perf.returns)}</div>

  {ic_html}

  <div class="footer">
    생성 {generated} · 데이터 {coverage_html or "—"} ·
    opt_portfolio factor engine
  </div>
</main>
<div id="tip"></div>
<script>{_TOOLTIP_JS}</script>
</body>
</html>
"""
