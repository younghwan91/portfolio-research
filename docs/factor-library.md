# Factor library — 155 factors

[← README](../README.md) · [한국어](factor-library.ko.md)


Factors are not written as 155 functions. A **declarative expression DSL** generates TTM / QoQ / YoY / acceleration variants automatically.

```python
from opt_portfolio.factor.dsl.expr import F
from opt_portfolio.factor.dsl.registry import factor

# Cash-based gross profitability — an approximation of Ball, Gerakos, Linnainmaa & Nikolaev (2016)
_CASH_GP = F.gp.ttm() - _delta(F.receivables) - _delta(F.inventory) + _delta(F.liabilitiesc)

CBOP = factor(
    "CBOP",
    _CASH_GP / F.assets,
    category="quality",
    label="현금기반 총이익성 (근사)",
)
```

`_delta(x)` is the change from four quarters earlier. Cross-sectional tails are declared the same
way — e.g. `neutralize=("sector",)` on `CAPEX_INTENSITY` — and applied at scoring time.

| Category | Count | Examples |
|---|---|---|
| quality | 56 | GP/A, ROIC, F-Score, accruals, net operating assets |
| growth | 24 | Revenue / earnings YoY & QoQ |
| price | 23 | Momentum 1/3/6/12M, 12-1, Sharpe/Sortino, RSI, beta |
| value_price | 24 | P/E, P/B, P/S, P/FCF, P/GP |
| acceleration | 14 | Second derivative of growth |
| value_ev | 9 | EV/EBITDA, EV/GP |
| flow_proxy | 5 | 13F institutional change, insider net buying |

Only factors with a documented rationale are included — Novy-Marx (2013), Sloan (1996), Hirshleifer et al. (2004), Pontiff & Woodgate (2008), Ball et al. (2016), plus replications from the Chen & Zimmermann open-source asset pricing library. Where the available fields only allow an approximation of the cited definition, the factor's comment says so.


Definitions live in `src/opt_portfolio/factor/library/`; the full specification is in
[`factor-system/01-factor-spec.md`](factor-system/01-factor-spec.md) (Korean).
