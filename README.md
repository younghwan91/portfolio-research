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
  <img alt="Cumulative growth over the walk-forward validation window, 2002-12 to 2026-08. With S&P 500 membership as of each date, the large-cap 5-factor strategy with 200-day timing reaches 7x at 15bps slippage and 4x at 50bps, against 14x for SPY buy-and-hold. The dashed grey line at 68x is the same strategy on the fixed ever-member list, which looks ahead and is void. Log vertical axis." src="docs/images/performance-light.png" width="100%">
</picture>

<p align="center"><sub>Log scale — equal slopes mean equal returns. Flat stretches, such as 2008 and 2022, are the 200-day overlay holding cash. The dashed line is the void look-ahead run, kept to show what changed. (Chart labels are Korean; the alt text carries the reading.)</sub></p>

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
uv sync --extra dev --extra vaa                      # = make install
uv run pytest                                        # offline test suite, no key needed
uv run python scripts/strategy_search_cost.py        # reproduce DSR/PBO from results/oos/ (~6s)
```

Once the first PyPI release is out (tracked in [#99](https://github.com/younghwan91/portfolio-research/issues/99) — not published yet), the CLI installs without a clone: `uv tool install portfolio-research`, or one-off `uvx --from portfolio-research opt-factor --help`. Until then, install from the repo: `uv tool install git+https://github.com/younghwan91/portfolio-research`.

The original VAA interactive menu (`opt-portfolio`, free yfinance data) needs the optional `vaa` extra, which a plain install leaves out to stay light: `uv tool install "portfolio-research[vaa] @ git+https://github.com/younghwan91/portfolio-research"`, or `make run` in a clone. Full-history Sharadar `ingest`, `optimize` (5–12 GB RAM, run one at a time), and `holdings` commands — plus JSON fields and environment variables — are in [Usage](docs/guide.md#usage) and [Configuration](docs/guide.md#configuration).

## Results

> **No strategy currently clears the gates.** The December 2026 re-measurement ([#100](https://github.com/younghwan91/portfolio-research/issues/100)) found that the operating candidate's universe looked ahead. The fixed list `universe_sp500_ever.txt` holds every name that was *ever* an S&P 500 member, so a stock was eligible years before it joined the index. With membership taken as of each date, the large-cap E-plan trails SPY and fails both gates. Nothing was tuned in response. The config is unchanged and is kept as the record.

<!-- PERFORMANCE:START -->

*Walk-forward validation window · 2002-12-31 – 2026-08-14 (23.6y) · re-measured 2026-12-20 with the audit fixes*

**Large-cap, 5 factors + 200-day moving-average timing overlay** (`configs/strategy_lean_timed.json`)

| Metric | Point-in-time membership, 15bps | Point-in-time, 50bps | SPY (same window) | *Fixed "ever" list, 15bps (look-ahead, void)* |
|---|---|---|---|---|
| CAGR | **8.84%** | 6.27% | 11.68% | *19.56%* |
| Max drawdown | −25.8% | −28.2% | −55.2% | *−22.3%* |
| Volatility | 13.3% | 13.5% | 18.6% | *16.1%* |
| Sharpe (excess of 5% rf) | **0.327** | 0.147 | 0.419 | *0.881* |
| Calmar | 0.34 | 0.22 | 0.21 | *0.88* |
| Deflated Sharpe (72 parameter trials, gate 0.95) | **0.206** ✗ | 0.045 ✗ | — | *0.968* |
| Deflated Sharpe (35 strategy trials) | **0.305** ✗ | 0.078 ✗ | — | *0.908* ✗ |
| PBO (CSCV over 35 configs · monthly · S=16) | not decidable | — | — | *0.283 (0.115–0.66)* |

**Every guard is on:** a $5 minimum price, a $1M minimum dollar volume, and slippage. The point-in-time runs AND the universe with the latest quarterly `sp500` snapshot on or before each day. Nothing else changes. They were made with a stopgap script; the outputs are in `results/remeasure-2026-12/`. Point-in-time membership is now the engine default (`universe.index_membership: "sp500"`, which also applies the add/remove events between snapshots); the same E-plan run that way gives Sharpe 0.347 and DSR 0.234, still below the gates. Only 32% of the fixed-list run's holdings were index members on the day they were bought. The SIZE factor picked the small names in the list, which are mostly stocks that had not joined yet.

Raising slippage from 15 to 50bps costs 2.6pp of return a year.

The PBO row is not decidable. The 35 configs mix this re-measured run with 34 outputs from before the audit, 29 of which carry the folds-start-in-cash artefact fixed in #86. The value also moves from 0.115 to 0.66 depending on ranking, block count and frequency. `uv run python scripts/strategy_search_cost.py` prints every variant from `results/oos/` alone.

<!-- PERFORMANCE:END -->

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/younghwan91/portfolio-research/blob/main/notebooks/explore_results.ipynb) Plot growth, drawdown and DSR/PBO from `results/oos/` in the browser: [`notebooks/explore_results.ipynb`](notebooks/explore_results.ipynb) (no install, no key). It reads the 35 search outputs, so its E-plan is the void fixed-list run.

- **What the audit fixes did on their own:** on the same store copy and the fixed list, the code fixes moved the E-plan from 15.85% to 19.56% CAGR. Of that, +3.5pp came from #86: in years where Dec 31 falls on a weekend, the old code sat in cash for the whole first quarter of a fold. The universe look-ahead is a separate, larger effect. Details are in [07-experiment-log §5.8](docs/factor-system/07-experiment-log.md).
- **TAA: 9 pre-registered, 9 rejected** (`PBO 0.778`) — [`docs/taa/01-results.md`](docs/taa/01-results.md) and [guide](docs/guide.md#tactical-asset-allocation--nine-pre-registered-nine-rejected).
- **Micro-cap headline retracted** — an 8-factor micro-cap strategy (CAGR 23.78%) collapsed from Sharpe `1.047` to `−0.224` once mandatory guards were enabled ([guide](docs/guide.md#what-was-retired-and-what-it-cost)).

## What is inside

Three isolated subsystems answer separate questions against the same overfitting gate (Deflated Sharpe + PBO). None imports another, except `taa/` → `factor.research.overfitting`.

| | **Factor engine** (`factor/`) | **TAA allocation** (`taa/`) | **Original VAA** (`strategies/`) |
|---|---|---|---|
| Question | Which stocks to buy | Which asset class to rotate into | (same — first attempt) |
| Scope | US single stocks (20,931 tickers, 1997–2026) | 18 ETFs | 7–11 ETFs |
| Data | Sharadar direct (point-in-time, delisted included) | Sharadar funds bulk (`closeadj`) | yfinance daily closes |
| Entry point | `opt-factor` · `opt-factor-tui` | `scripts/run_taa.py` | `make run` · `run.py` |
| Outcome | **0 adopted** — the large-cap candidate fails once index membership is point-in-time | **0 adopted** — all 9 failed the PBO gate | Kept as the record of why it failed |

- **152 factors via declarative DSL.** Generates TTM / QoQ / YoY / acceleration variants from documented academic signals (Novy-Marx 2013, Sloan 1996, Ball et al. 2016, Chen & Zimmermann) — [`docs/factor-library.md`](docs/factor-library.md).
- **One JSON file per strategy.** Adopted, rejected, and retired configs live in [`configs/`](configs/README.md); layout and key reference in [Project layout](docs/guide.md#project-layout) and [Configuration](docs/guide.md#configuration).
- **Point-in-time store.** `PITStore` (DuckDB) enforces first-print-wins fundamentals and retains delisted tickers ([ARCHITECTURE.md](ARCHITECTURE.md)).

For Korean listed companies, financial statements are handled by [fin-checkup](https://github.com/younghwan91/fin-checkup) — an MCP server that reads 17 financial ratios with their formulas, no DART API key needed.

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
- **Index membership must be point-in-time.** A fixed list of every name that was ever an S&P 500 member is look-ahead. Point-in-time S&P 500 membership is now the default universe, and candidates come from the store instead of a fixed file ([#145](https://github.com/younghwan91/portfolio-research/issues/145)). The old list is only available as the warned `"sp500_ever"` option. The other configs have not been re-measured on it yet.
- **Factor set screening is uncharged** — 124 factors were screened to reach the 5 in use. The outer search over 35 strategies is charged, but its PBO mixes pre- and post-audit outputs and is not decidable.
- **Published figures predate two engine fixes** and have not been re-measured. Factor ranks are now computed only among stocks eligible that day; before, stocks that joined the index later also moved the ranks. And the engine now trades the 200-day overlay at the next close, like stock signals. Trading on the close it decided on was optimistic (one more day of lag cost Sharpe 0.02 point-in-time).
- **No separate delisting return.** A delisted holding exits at its last recorded price; no extra loss is added.
- **Data stops at 2026-08-14** — the Sharadar feed was discontinued on 2026-09-14, so live `ingest` no longer rebuilds the local store; checked-in `results/` remain reproducible.
- **No adopted TAA config** — `strategies/` (original VAA) is in-sample on yfinance; use `taa/` for fair comparison.

> ⚠️ All backtests are historical and do not guarantee future returns.

## Docs

| Doc | What's inside |
|---|---|
| [Project Guide](docs/guide.md) | Architecture diagram, project layout, CLI usage, configuration, retired micro-cap & TAA details |
| [Architecture](ARCHITECTURE.md) | Data flow, module dependency graph, store schema, external APIs, config schema |
| [Factor Library](docs/factor-library.md) | 152-factor catalog and academic rationales |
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
