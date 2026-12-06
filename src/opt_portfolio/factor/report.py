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

import json
from dataclasses import dataclass
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from opt_portfolio.factor.backtest.engine import BacktestResult
from opt_portfolio.factor.optimize.walkforward import WalkForwardResult

# ------------------------------------------------------------------ 팔레트
# dataviz 레퍼런스 팔레트 (검증 완료: CVD ΔE·대비 게이트 통과)

_CSS = """
:root {
  color-scheme: light;
  --surface: #fcfcfb; --page: #f9f9f7;
  --ink: #0b0b0b; --ink-2: #52514e; --muted: #898781;
  --grid: #e1e0d9; --axis: #c3c2b7; --ring: rgba(11,11,11,0.10);
  --s1: #2a78d6; --neg: #d03b3b;
  --good: #0ca30c; --warn: #fab219; --serious: #ec835a; --critical: #d03b3b;
  --good-text: #006300;
}
@media (prefers-color-scheme: dark) {
  :root:where(:not([data-theme="light"])) {
    color-scheme: dark;
    --surface: #1a1a19; --page: #0d0d0d;
    --ink: #ffffff; --ink-2: #c3c2b7; --muted: #898781;
    --grid: #2c2c2a; --axis: #383835; --ring: rgba(255,255,255,0.10);
    --s1: #3987e5; --neg: #e66767;
    --good-text: #0ca30c;
  }
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --surface: #1a1a19; --page: #0d0d0d;
  --ink: #ffffff; --ink-2: #c3c2b7; --muted: #898781;
  --grid: #2c2c2a; --axis: #383835; --ring: rgba(255,255,255,0.10);
  --s1: #3987e5; --neg: #e66767;
  --good-text: #0ca30c;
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
.badge.official { background: var(--good); color: #fff; }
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
.tile .value.pos { color: var(--good-text); }
.tile .value.negv { color: var(--neg); }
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
        color: CSS 색 변수 이름 — good | critical | muted.
    """

    name: str
    verdict: str  # "통과" | "실패" | "미실행"
    detail: str
    color: str  # good | critical | muted


def _judgment_gates(wf: WalkForwardResult | None) -> list[Gate]:
    """walk-forward 결과로 판정 게이트 5개를 매긴다.

    ①~③ 만 여기서 판정한다. ③ 안정성은 수치형 파라미터의 폴드 간
    IQR / 전체 범위의 최댓값이 1/3 이하인지 본다. ④ PBO·⑤ 비용 민감도는
    별도 실행이 필요해 언제나 '미실행'이다.

    Args:
        wf: walk-forward 결과. None 이면 다섯 게이트 모두 '미실행'.

    Returns:
        ①~⑤ 순서의 게이트 5개.
    """
    if wf is None:
        skip = "walk-forward(optimize) 실행 필요"
        return [
            Gate("① OOS Sharpe > 0.5", "미실행", skip, "muted"),
            Gate("② Deflated Sharpe > 0.95", "미실행", skip, "muted"),
            Gate("③ 파라미터 안정성", "미실행", skip, "muted"),
            Gate("④ PBO < 0.3", "미실행", skip, "muted"),
            Gate("⑤ 비용 2배 민감도", "미실행", skip, "muted"),
        ]
    oos_sharpe = wf.sharpe()
    dsr = wf.deflated_sharpe()
    stability = wf.param_stability()
    # 안정성: 수치형 파라미터의 폴드 간 IQR / 전체 범위 ≤ 1/3
    numeric = stability.select_dtypes("number")
    if len(numeric.columns) and len(numeric) > 1:
        spread = (
            (numeric.quantile(0.75) - numeric.quantile(0.25))
            / (numeric.max() - numeric.min()).replace(0, np.nan)
        ).max()
        stable = bool(spread <= 1 / 3) if np.isfinite(spread) else True
        stab_detail = f"최대 IQR 비율 {spread:.2f}" if np.isfinite(spread) else "단일값"
    else:
        stable, stab_detail = True, "수치 파라미터 없음"
    return [
        Gate(
            "① OOS Sharpe > 0.5",
            "통과" if oos_sharpe > 0.5 else "실패",
            f"OOS Sharpe {oos_sharpe:.2f}",
            "good" if oos_sharpe > 0.5 else "critical",
        ),
        Gate(
            "② Deflated Sharpe > 0.95",
            "통과" if dsr > 0.95 else "실패",
            f"DSR {dsr:.3f} (시도 {wf.n_trials_total}회 반영)",
            "good" if dsr > 0.95 else "critical",
        ),
        Gate(
            "③ 파라미터 안정성",
            "통과" if stable else "실패",
            stab_detail,
            "good" if stable else "critical",
        ),
        Gate("④ PBO < 0.3", "미실행", "시도 로그로 별도 계산", "muted"),
        Gate("⑤ 비용 2배 민감도", "미실행", "비용 2배 재실행으로 확인", "muted"),
    ]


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


def _equity_svg(equity: pd.Series, width: int = 1040, height: int = 260) -> str:
    """로그 스케일 에쿼티 곡선 + 크로스헤어 툴팁.

    배수 수준선(1×·1.25×·1.5×·2×·3×·5× 중 범위 안)과 연초마다 연도 눈금을
    그린다. 툴팁 데이터는 `len // 400` 간격(최소 1)으로 솎는다.

    Args:
        equity: 날짜 인덱스 에쿼티 곡선 (배수, 양수). NaN 은 버린다.
        width: SVG viewBox 너비 (px).
        height: SVG viewBox 높이 (px).

    Returns:
        `svg.hoverline` 요소 HTML 문자열.
    """
    eq = equity.dropna()
    log_eq = np.log(eq.to_numpy())
    lo, hi = float(log_eq.min()), float(log_eq.max())
    pad_l, pad_r, pad_t, pad_b = 46, 14, 10, 22

    xs = np.linspace(pad_l, width - pad_r, len(eq))
    ys = np.array([_scale(v, lo, hi, height - pad_b, pad_t) for v in log_eq])
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys, strict=True))

    # 그리드: 25/50/100% 수익 수준선
    grid_rows = []
    for mult in (1.0, 1.25, 1.5, 2.0, 3.0, 5.0):
        lv = np.log(mult)
        if lo - 1e-9 <= lv <= hi + 1e-9:
            y = _scale(lv, lo, hi, height - pad_b, pad_t)
            grid_rows.append(
                f'<line x1="{pad_l}" y1="{y:.1f}" x2="{width - pad_r}" y2="{y:.1f}"'
                f' stroke="var(--grid)" stroke-width="1"/>'
                f'<text x="{pad_l - 6}" y="{y + 4:.1f}" text-anchor="end"'
                f' fill="var(--muted)" font-size="11">{mult:.2g}×</text>'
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
    return f"""
<svg class="hoverline" viewBox="0 0 {width} {height}" data-points='{json.dumps(points[::step])}'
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
</svg>"""


def _drawdown_svg(equity: pd.Series, width: int = 1040, height: int = 130) -> str:
    """에쿼티 곡선의 고점 대비 낙폭을 0 기준선 아래 면적으로 그린다.

    Args:
        equity: 날짜 인덱스 에쿼티 곡선. NaN 은 버린다.
        width: SVG viewBox 너비 (px).
        height: SVG viewBox 높이 (px).

    Returns:
        최대 낙폭 라벨이 붙은 SVG HTML 문자열.
    """
    eq = equity.dropna()
    dd = (eq / eq.cummax() - 1.0).to_numpy()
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
        font-size="11">{lo:.0%}</text>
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
        tip = f"{ticker}<br><b>{share:.0%}</b> 기간 보유"
        rows.append(
            f'<g data-tip="{tip}">'
            f'<text x="{pad_l - 8}" y="{y + row_h - 3:.1f}" text-anchor="end"'
            f' fill="var(--ink-2)" font-size="12">{ticker}</text>'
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


def _holdings_section(holdings: pd.DataFrame, n_target: int, universe_avg: float | None) -> str:
    """'포트폴리오 구성' 섹션 — 깔때기, 최근 보유 칩, 보유 기간 비중 막대.

    Args:
        holdings: 비중 패널 (date × ticker). 열 수를 후보 수로 쓴다.
        n_target: 매 리밸런싱 목표 보유 종목 수.
        universe_avg: 필터 통과 종목 수의 일평균. None 이나 0 이면 깔때기에서 뺀다.

    Returns:
        섹션 HTML 문자열. `holdings` 가 비면 빈 문자열.
    """
    if holdings.empty:
        return ""
    latest = holdings.iloc[-1]
    latest = latest[latest > 0].sort_values(ascending=False)
    n_unique = int((holdings != 0).any().sum())

    chips = "".join(
        f'<span class="chip"><b>{t}</b><span class="w">{w:.1%}</span></span>'
        for t, w in latest.items()
    )
    funnel = [f"<b>{holdings.shape[1]}</b> 후보"]
    if universe_avg:
        funnel.append('<span class="arrow">→</span>')
        funnel.append(f"필터 통과 평균 <b>{universe_avg:.0f}</b>")
    funnel += [
        '<span class="arrow">→</span>',
        f"매 리밸런싱 <b>{n_target}</b>종목 보유",
        '<span class="arrow">·</span>',
        f"전 기간 등장 <b>{n_unique}</b>종목",
    ]
    return f"""
  <h2>포트폴리오 구성</h2>
  <div class="card">
    <p class="funnel">{" ".join(funnel)}</p>
    <div style="font-size:12px;color:var(--ink-2)">최근 리밸런싱 보유
      ({holdings.index[-1].date()})</div>
    <div class="chips">{chips}</div>
    <div style="font-size:12px;color:var(--ink-2);margin:18px 0 2px">
      종목별 보유 기간 비중</div>
    {_holding_freq_svg(holdings)}
    <p class="sub">100% = 전 구간 보유. 낮을수록 팩터 신호에 따라 교체된 종목.</p>
  </div>"""


def _diverging_color(v: float, vmax: float) -> str:
    """월수익 → blue(+) / red(−), 회색 중립점. 팔레트 diverging 규약.

    Args:
        v: 월수익률 (소수, 0.05 = 5%).
        vmax: 색이 끝까지 진해지는 절댓값. 이 이상은 같은 색.

    Returns:
        CSS 색. `v` 가 유한하지 않거나 `vmax <= 0` 이면 `var(--grid)`.
    """
    if not np.isfinite(v) or vmax <= 0:
        return "var(--grid)"
    t = min(abs(v) / vmax, 1.0)
    # 중립 #f0efec ↔ 파랑 #2a78d6 / 빨강 #d03b3b 선형 보간 (라이트 기준 —
    # 다크에서도 판독 가능하도록 알파 없이 고정 헥스 사용)
    neutral = (240, 239, 236)
    pole = (42, 120, 214) if v >= 0 else (208, 59, 59)
    rgb = tuple(round(n + (p - n) * t) for n, p in zip(neutral, pole, strict=True))
    return f"rgb({rgb[0]},{rgb[1]},{rgb[2]})"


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
            if np.isfinite(v):
                cells.append(
                    f'<td data-tip="{year}-{m:02d}<br><b>{v:+.2%}</b>"'
                    f' style="background:{_diverging_color(v, vmax)};'
                    f'color:#0b0b0b">{v * 100:+.1f}</td>'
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
    coverage: pd.DataFrame | None = None,
    universe_avg: float | None = None,
) -> str:
    """티어시트 HTML 문자열을 만든다 — 파일 저장은 호출 측.

    `walk_forward` 가 없으면 '참고용' 배지와 경고 문단이 붙고 게이트는
    '미실행'으로 남는다.

    Args:
        result: 백테스트 결과 (수익률·에쿼티·보유·통계).
        title: 페이지 제목.
        config_summary: 부제에 `키 값` 으로 이어 붙일 설정 요약.
        ic_table: 팩터별 IC 표. None 이거나 비면 IC 섹션을 뺀다.
        walk_forward: walk-forward 결과. 있으면 '공식' 배지와 게이트 판정.
        coverage: 스토어 커버리지 (`table`·`rows` 열). 푸터에 행 수로 보인다.
        universe_avg: 필터 통과 종목 수의 일평균 (포트폴리오 구성 깔때기).

    Returns:
        외부 의존성 없는 자기완결 HTML 문자열.
    """
    stats = result.stats()
    official = walk_forward is not None
    badge = (
        '<span class="badge official">공식 — walk-forward OOS</span>'
        if official
        else '<span class="badge ref">참고용 — 단일 백테스트</span>'
    )

    gates_html = "".join(
        f"""<div class="card gate">
  <div class="name">{g.name}</div>
  <div class="verdict" style="color:var(--{g.color})">{g.verdict}</div>
  <div class="detail">{g.detail}</div>
</div>"""
        for g in _judgment_gates(walk_forward)
    )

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

    config_html = " · ".join(f"{k} {v}" for k, v in config_summary.items())

    ic_html = ""
    if ic_table is not None and not ic_table.empty:
        rows = "".join(
            "<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>"
            for row in ic_table.itertuples(index=False)
        )
        heads = "".join(f"<th>{c}</th>" for c in ic_table.columns)
        ic_html = (
            "<h2>팩터 예측력 (Rank IC, 월간)</h2><div class='card'>"
            f"<table><thead><tr>{heads}</tr></thead><tbody>{rows}</tbody></table>"
            "<p class='sub'>t ≥ 2 가 유의 기준. 소표본에서는 과신 금지.</p></div>"
        )

    coverage_html = ""
    if coverage is not None:
        coverage_html = " · ".join(
            f"{r.table} {r.rows:,}행" for r in coverage.itertuples() if r.rows
        )

    warning = (
        ""
        if official
        else """<p class="sub" style="color:var(--serious);font-weight:600">
⚠️ 이 결과는 파라미터 선택 과정을 검증하지 않았다. 전략 승인 판단에 사용 금지 —
공식 성과는 opt-factor optimize (walk-forward + DSR) 로만 만든다.</p>"""
    )

    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    span = f"{result.returns.index[0].date()} ~ {result.returns.index[-1].date()}"

    return f"""<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>{_CSS}</style>
<main>
  <h1>{title}{badge}</h1>
  <div class="sub">{span} · {config_html}</div>
  {warning}

  <h2>판정 게이트 — 이 5개를 통과해야 전략이다</h2>
  <div class="row gates">{gates_html}</div>

  <h2>성과 요약</h2>
  <div class="row tiles">{tiles_html}</div>

  {
        _holdings_section(
            result.holdings,
            int(stats.get("n_stocks_target", 0))
            or int((result.holdings != 0).sum(axis=1).max() or 0),
            universe_avg,
        )
    }

  <h2>누적 수익 (로그 스케일)</h2>
  <div class="card">{_equity_svg(result.equity)}</div>

  <h2>드로다운</h2>
  <div class="card">{_drawdown_svg(result.equity)}</div>

  <h2>월별 수익률</h2>
  <div class="card" style="overflow-x:auto">{_monthly_heatmap(result.returns)}</div>

  {ic_html}

  <div class="footer">
    생성 {generated} · 데이터 {coverage_html or "—"} ·
    opt_portfolio factor engine
  </div>
</main>
<div id="tip"></div>
<script>{_TOOLTIP_JS}</script>
"""
