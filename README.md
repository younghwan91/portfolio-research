<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/brand/wordmark-dark.svg">
  <img alt="portfolio-research" src="docs/images/brand/wordmark-light.svg" width="306" height="52">
</picture>

# portfolio-research

**US equity factor research that charges for its own search — walk-forward only, Deflated Sharpe and PBO at the gate, and the rejections ship too.**

Point-in-time fundamentals with delisted names retained, zero silent truncation, and full rejection logs.

[![CI](https://github.com/younghwan91/portfolio-research/actions/workflows/ci.yml/badge.svg)](https://github.com/younghwan91/portfolio-research/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/younghwan91/portfolio-research/blob/main/notebooks/explore_results.ipynb)

[Docs](docs/guide.md) · [Factor Library](docs/factor-library.md) · [Journal](docs/journal/README.md) · [한국어](README.ko.md)

</div>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/performance-dark.png">
  <img alt="Cumulative growth over the walk-forward validation window, 2002-12 to 2026-08: large-cap 5-factor with 200-day timing reaches 36x at 15bps slippage and 27x at 50bps, against 14x for SPY buy-and-hold. Log vertical axis." src="docs/images/performance-light.png" width="100%">
</picture>

<p align="center"><sub>Log scale — equal slopes mean equal returns. The flat stretches in 2008, 2012, and 2022 are the 200-day overlay holding cash. (Chart labels are Korean; the alt text carries the reading.)</sub></p>

## Quick start

Requires only [uv](https://docs.astral.sh/uv/) (it fetches Python itself). No clone, no API key; works the same on Windows, macOS and Linux.

<!-- QUICKSTART:START -->
```bash
uvx --from git+https://github.com/younghwan91/portfolio-research opt-factor demo
```
<!-- QUICKSTART:END -->

`demo` builds a synthetic point-in-time store and runs backtest → short walk-forward optimize → HTML report (`opt-factor-demo/tearsheet.html`) in under a minute. **The data is synthetic, so the numbers mean nothing**; it shows the pipeline, not a result. CI runs this exact block on Ubuntu, Windows and macOS.

### Develop

To work on the code or reproduce the published numbers, clone it. `make` is optional — each target is one `uv` command.

```bash
git clone https://github.com/younghwan91/portfolio-research
cd portfolio-research
uv sync --extra dev                                  # = make install
uv run pytest                                        # offline test suite, no key needed
uv run python scripts/strategy_search_cost.py        # reproduce DSR/PBO from results/oos/ (~6s)
```

Once the first PyPI release is out (tracked in [#99](https://github.com/younghwan91/portfolio-research/issues/99) — not published yet), the CLI installs without a clone: `uv tool install portfolio-research`, or one-off `uvx --from portfolio-research opt-factor --help`. Until then, install from the repo: `uv tool install git+https://github.com/younghwan91/portfolio-research`.

For the original VAA interactive menu on free yfinance data, run `make run`. Full-history Sharadar `ingest`, `optimize` (5–12 GB RAM, run one at a time), and `holdings` commands — plus JSON fields and environment variables — are in [Usage](docs/guide.md#usage) and [Configuration](docs/guide.md#configuration).

## Results

> **Re-measurement pending.** The figures on this page were measured on data through 2026-08-14, before the December 2026 audit and code-review fixes, and have not been re-run yet ([#100](https://github.com/younghwan91/portfolio-research/issues/100)). Fixes that can move them: Deflated Sharpe on excess returns, costs on 200-day overlay switches, folds no longer starting in cash (#86); no peer look-ahead in quarterly winsorizing and neutralizing, Altman Z on trailing-twelve-month flows (#89); in the walk-forward, returns on the day trading resumes after a halt (A 1-13), holding through rebalances with no candidates (A 1-14), drawdown and the Calmar search objective measured from initial capital (WF-11), and the denominator guards behind `REVENUE_GROWTH_YOY` and `PFCR` (EXP-7, VP-4); PBO counting a median-rank in-sample winner as overfit (OF-3); TAA switching costs, turnover on drifted weights and excess-return Sharpe/DSR (A 1-12, TB-5, EVA-1); the IC tables in `results/analysis/` (F_SCORE on TTM flows and other factor-library fixes). Details in [`CHANGELOG.md`](CHANGELOG.md).

<!-- PERFORMANCE:START -->

*Operating candidate · walk-forward validation window · 2002-12 – 2026-08 (23.6y)*

**Large-cap, 5 factors + 200-day moving-average timing overlay** (`configs/strategy_lean_timed.json`)

| Metric | Slippage 15bps | Slippage 50bps | SPY (same window) |
|---|---|---|---|
| CAGR | **16.34%** | 14.91% | 11.66% |
| Max drawdown | −24.3% | −24.3% | −55.2% |
| Volatility | 15.7% | 15.7% | 18.6% |
| Sharpe | **0.727** | 0.648 | 0.418 |
| Calmar | **0.67** | 0.61 | 0.21 |
| Deflated Sharpe (72 parameter trials) | **0.996** ✓ | 0.988 ✓ | — |
| Deflated Sharpe (**35 strategy trials**) | **0.982** ✓ | 0.957 ✓ | — |
| PBO (CSCV over 35 configs · monthly · S=16) | **0.303** ✓ | — | — |

**Measured with all guards switched on** — $5 minimum price, $1M minimum dollar volume, and slippage across the historical S&P 500 universe (no capacity limit). Raising slippage to 50bps leaves drawdown and volatility unchanged and costs 1.4pp of return.

The last two rows charge for the search **outside** the walk-forward ("35 strategies were tried and one was picked"). Reproduce with `uv run python scripts/strategy_search_cost.py` using only `results/oos/`.

<!-- PERFORMANCE:END -->

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/younghwan91/portfolio-research/blob/main/notebooks/explore_results.ipynb) Plot growth, drawdown and DSR/PBO from `results/oos/` in the browser: [`notebooks/explore_results.ipynb`](notebooks/explore_results.ipynb) (no install, no key).

- **Daily PBO fails** (0.52–0.66 across block counts); only the monthly cadence passes, and `scripts/strategy_search_cost.py` prints both.
- **TAA: 9 pre-registered, 9 rejected** (`PBO 0.897`) — [`docs/taa/01-results.md`](docs/taa/01-results.md) and [guide](docs/guide.md#tactical-asset-allocation--nine-pre-registered-nine-rejected).
- **Micro-cap headline retracted** — an 8-factor micro-cap strategy (CAGR 23.78%) collapsed from Sharpe `1.047` to `−0.224` once mandatory guards were enabled ([guide](docs/guide.md#what-was-retired-and-what-it-cost)).

## What is inside

Three isolated subsystems answer separate questions against the same overfitting gate (Deflated Sharpe + PBO). None imports another, except `taa/` → `factor.research.overfitting`.

| | **Factor engine** (`factor/`) | **TAA allocation** (`taa/`) | **Original VAA** (`strategies/`) |
|---|---|---|---|
| Question | Which stocks to buy | Which asset class to rotate into | (same — first attempt) |
| Scope | US single stocks (20,931 tickers, 1997–2026) | 18 ETFs | 7–11 ETFs |
| Data | Sharadar direct (point-in-time, delisted included) | Sharadar funds bulk (`closeadj`) | yfinance daily closes |
| Entry point | `opt-factor` · `opt-factor-tui` | `scripts/run_taa.py` | `make run` · `run.py` |
| Outcome | **1 adopted** (large-cap) | **0 adopted** — all 9 failed the PBO gate | Kept as the record of why it failed |

- **155 factors via declarative DSL.** Generates TTM / QoQ / YoY / acceleration variants from documented academic signals (Novy-Marx 2013, Sloan 1996, Ball et al. 2016, Chen & Zimmermann) — [`docs/factor-library.md`](docs/factor-library.md).
- **One JSON file per strategy.** Adopted, rejected, and retired configs live in [`configs/`](configs/README.md); layout and key reference in [Project layout](docs/guide.md#project-layout) and [Configuration](docs/guide.md#configuration).
- **Point-in-time store.** `PITStore` (DuckDB) enforces first-print-wins fundamentals and retains delisted tickers ([ARCHITECTURE.md](ARCHITECTURE.md)).

## Why it is built this way

Quant backtests fail in well-known ways. Each is blocked structurally under one principle: **never fail silently.**

| Common failure | How it is prevented |
|---|---|
| **Survivorship bias** | Delisted names retained (Enron, old American Airlines, Ambac verified present) |
| **Look-ahead** | Expressions cannot touch raw tables; `PanelContext` enforces `datekey` alignment |
| **Restatement contamination** | **First print wins** — only the number the market originally saw is stored |
| **Silent truncation** | Pagination raises `TruncatedDataError` when the expected range is not reached |
| **Overfitting** | **Deflated Sharpe Ratio** + **PBO** charge for the number of trials |
| **In-sample reporting** | Official performance is **walk-forward only**; single backtests are reference-only |

## Limitations

- **Three major drawdowns only** (2008, 2020, 2022) — drawdown-defence claims rest on three events.
- **Assumed transaction costs** — 15bps and 50bps are both reported, but realized spreads of actual holdings were never measured. Taxes are not modelled.
- **Factor set screening is uncharged** — 124 factors were screened to reach the 5 in use; the outer search over 35 strategies *is* charged (`PBO 0.303`, `DSR 0.982`).
- **Data stops at 2026-08-14** — the Sharadar feed was discontinued on 2026-09-14, so live `ingest` no longer rebuilds the local store; checked-in `results/` remain reproducible.
- **No adopted TAA config** — `strategies/` (original VAA) is in-sample on yfinance; use `taa/` for fair comparison.

> ⚠️ All backtests are historical and do not guarantee future returns.

## Docs

| Doc | What's inside |
|---|---|
| [Project Guide](docs/guide.md) | Architecture diagram, project layout, CLI usage, configuration, retired micro-cap & TAA details |
| [Architecture](ARCHITECTURE.md) | Data flow, module dependency graph, store schema, external APIs, config schema |
| [Factor Library](docs/factor-library.md) | 155-factor catalog and academic rationales |
| [Research Journal](docs/journal/README.md) | Full trail of 20+ rejected candidates and PBO fixes |
| [Factor System Specs](docs/factor-system/) | Design specs, data contract, walk-forward math, experiment log (Korean) |
| [Rules & Constraints](docs/rules.md) | Absolute rules and known constraints (Korean) |
| [Roadmap](ROADMAP.md) | What comes next: remaining audit fixes, blocked items, keyless use and PyPI packaging |

## More from the same author

- [kiwoom-client](https://github.com/younghwan91/kiwoom-client) — unofficial Python client and MCP server for the Kiwoom REST API (Korean brokerage).
- [fin-checkup](https://github.com/younghwan91/fin-checkup) — traffic-light reading of Korean listed-company financials, with formulas and thresholds.
- [swing-it](https://github.com/younghwan91/swing-it) — statistical validation framework that judges Korean-stock alpha hypotheses against random versions of themselves.
- [macro-sector-agent](https://github.com/younghwan91/macro-sector-agent) — top-down US equity pipeline asking which industry is forgotten right now.

## Contributing

- Bug reports and questions: [GitHub Issues](https://github.com/younghwan91/portfolio-research/issues)
- Author: **Younghwan Chae (채영환)** · [GitHub @younghwan91](https://github.com/younghwan91) · [LinkedIn](https://www.linkedin.com/in/younghwan-chae/)

## License

[MIT](LICENSE)
