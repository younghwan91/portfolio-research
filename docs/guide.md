# Project Guide

New here? Start with the [README](../README.md) · [한국어](guide.ko.md).

<!-- toc -->
- [Rejection history](#rejection-history)
- [Architecture](#architecture)
  - [Project layout](#project-layout)
- [Usage](#usage)
- [Configuration](#configuration)
- [Develop](#develop)
<!-- /toc -->

## Rejection history

### What was retired, and what it cost

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/guards-dark.png">
  <img alt="Cumulative growth of the micro-cap strategy: 153x with the guards off, 0.040x with them on — a 96% loss of principal. Log vertical axis." src="images/guards-light.png" width="100%">
</picture>

*Same strategy, same window; the only difference is slippage, minimum price and
minimum dollar volume. The blue line was this README's headline until 2026-08-16.*

A **micro-cap, 8-factor strategy** at CAGR 23.78% stood here until the three guards
the design document calls mandatory were switched on. They collapse it — **Sharpe
1.047 → −0.224** — because 98% of the universe disappears with them on. The headline
moved to the large-cap strategy, which had always been measured with its guards on and
so had never been compared on equal terms.

Over twenty candidates were rejected at the Deflated Sharpe gate, and the PBO number
was published wrong twice before it was measured properly. **The whole trail is
written down:** [`docs/journal/`](journal/README.md).

### Tactical asset allocation — nine pre-registered, nine rejected

Monthly rotation across 18 ETFs. **Nine pre-registered configurations, all nine
rejected: PBO = 0.778** (re-measured 2026-12-20). The gate was not relaxed.

That does not mean nothing works. All six BAA variants (Keller 2022) beat 60/40 on
Calmar without exception, 0.540–0.809 against 0.351 — but PBO across just those six is
0.877, so **which one is best cannot be determined from this data.** Both sentences
have to stand together.

The nine configurations, the eight defects caught along the way, and why VAA measured
6.06% here against the papers' 16–17% are in
[`docs/taa/01-results.md`](taa/01-results.md) (Korean) and
[`docs/journal/`](journal/README.md).

## Architecture

```mermaid
flowchart LR
    subgraph Factor engine
        SH[(Sharadar<br/>sf1 · sep · daily · actions)] -->|"opt-factor ingest"| STORE[(PITStore<br/>us.duckdb)]
        STORE --> CTX["PanelContext<br/>(datekey-aligned, no look-ahead)"]
        CTX --> DSL["Factor DSL<br/>152 factors, factor/library"]
        DSL --> UNIV["Universe filters<br/>price · dollar-volume · sector"]
        UNIV --> PIPE["FactorPipeline.run<br/>factor/pipeline.py"]
        PIPE --> BT["Backtest engine<br/>factor/backtest"]
        BT --> WF["walk-forward optimize<br/>opt-factor optimize"]
        WF --> DSRF["DSR + PBO gate<br/>factor/research/overfitting.py"]
        DSRF -->|"passes"| HOLD["opt-factor holdings<br/>trade plan"]
    end

    subgraph TAA allocation
        FUNDS[(Sharadar funds bulk<br/>closeadj, 18 ETFs)] -->|"taa/data.py"| SIG["Signals<br/>13612w · sma13"]
        SIG --> STRAT["StrategySpec registry<br/>9 pre-registered configs"]
        STRAT --> TBT["Monthly backtest<br/>taa/backtest.py"]
        TBT --> EVAL["evaluate_all + verdict<br/>taa/evaluate.py"]
        EVAL --> DSRF
    end

    subgraph Original VAA
        YF[(yfinance<br/>daily closes)] --> VAA["VAAStrategy<br/>strategies/vaa.py"]
        VAA --> RUNPY["run.py / make run<br/>backtest + report"]
    end
```

### Project layout

```text
src/opt_portfolio/
├── factor/            # factor engine — the main subsystem
│   ├── data/          #   vendor adapters (Sharadar, SEC), PIT validation, DuckDB PITStore
│   ├── dsl/           #   factor expression language and PanelContext (no look-ahead)
│   ├── library/       #   152 factor definitions
│   ├── universe/      #   price / dollar-volume / sector / market-cap filters
│   ├── portfolio/     #   scoring and weighting schemes
│   ├── backtest/      #   backtest engine, cost model, 200-day timing overlay
│   ├── optimize/      #   walk-forward search
│   ├── research/      #   IC, quantiles, regimes, Deflated Sharpe + PBO
│   ├── pipeline.py    #   StrategyConfig → scores → backtest
│   └── cli.py · tui.py · holdings.py · report.py
├── taa/               # ETF tactical allocation (imports only factor.research.overfitting)
├── strategies/ · analysis/ · core/ · ui/   # original VAA system, kept as a record
└── config.py · utils/
configs/    # one JSON per strategy (adopted, rejected, retired) + search spaces
results/    # published walk-forward returns and IC tables
scripts/    # research and reproduction scripts
tests/      # offline test suite (tests/factor/ for the engine)
docs/       # guide, factor library, specs, journal
```

Module dependencies, data flow and the store schema are in [ARCHITECTURE.md](../ARCHITECTURE.md).

## Usage

> Everything reported in the README was measured on data through 2026-08-14 and ships
> in [`results/`](../results/). Reproducing the ingest/optimize commands below needs a
> [Sharadar](https://sharadar.com) subscription — the only retail-priced source with
> point-in-time fundamentals *and* delisted coverage. The adapter sits behind a neutral
> `Provider` protocol, so swapping sources means rewriting one file.

```bash
# Ingest data (Sharadar subscription required). Load the TICKERS bulk CSV first: with
# --universe store the delisted names come along; without it only live tickers are found.
export SHARADAR_API_KEY=...
uv run opt-factor ingest --store us.duckdb --provider csv --kind tickers --csv tickers.csv
uv run opt-factor ingest --store us.duckdb --provider sharadar --universe store \
  --tables sf1,sep,daily,actions,sp500
# SPY is a fund, so it is not in SEP. Timing needs it: load it from the funds bulk file.
uv run python scripts/ensure_benchmark.py --store us.duckdb --funds-zip funds.csv.zip

# Screen factor predictive power — decile spread, IC, turnover
uv run python scripts/factor_lab.py --store us.duckdb --factors GP_A,PER,SIZE

# Official performance (walk-forward + Deflated Sharpe)
uv run opt-factor optimize --store us.duckdb --config configs/strategy_lean_timed.json \
  --space configs/space.json --objective calmar

# What to buy today (pass current holdings to get a trade plan)
uv run opt-factor holdings --store us.duckdb \
  --config configs/strategy_lean_timed.json --current my_holdings.csv

# TAA: 9 configurations · PBO · verdict table
uv run python scripts/run_taa.py
```

A full-history `optimize` uses 5–12 GB of RAM; run walk-forwards one at a time.

## Configuration

A strategy is one JSON file read by `opt-factor` (unknown keys abort). The fields most likely to matter:

| Key | Default | Meaning |
|---|---|---|
| `factors` / `factor_weights` | — / equal | Factor names from `opt-factor factors` |
| `timing_ma_days` | `null` | e.g. `200`: hold cash when the benchmark is below its moving average |
| `universe.index_membership` | **`"sp500"`** | Only names that were in the index on that date (needs the `sp500` table). `null` opens the whole store, which a market-cap band study needs |
| `universe.min_price_usd` | **5.0** | Guard — minimum unadjusted price |
| `universe.min_adv_usd` | **1,000,000** | Guard — minimum 20-day average dollar volume |
| `universe.min_mcap_usd` / `max_mcap_usd` | `null` | Market-cap band |
| `backtest.n_stocks` · `rebalance` · `weighting` · `max_weight` | 20 · `ME` · `equal` · 0.10 | Portfolio construction |
| `backtest.cost.commission_bps` | **5.0** | Per side, list price |
| `backtest.cost.slippage_bps` | **10.0** | Guard |

Turning a guard off (setting it to `0`/`null`) must be justified in the config or the commit: a micro-cap headline once stood on guards that were silently off. `space.json` defines the walk-forward search space as `["int"|"float", lo, hi]` or `["cat", [...]]`. The full schema is in [ARCHITECTURE.md §6](../ARCHITECTURE.md#6-strategy-and-search-space-config).

| Environment variable | Needed for |
|---|---|
| `SHARADAR_API_KEY` | `opt-factor ingest --provider sharadar` (falls back to `NASDAQ_DATA_LINK_API_KEY`) |

`OPT_FACTOR_CONFIG_DIR` changes the folder where `opt-factor-tui` looks for configs. No other environment variables are read; tests and every read-only command run without them.

## Develop

```bash
make lint       # ruff check + format --check
make typecheck  # mypy src/ scripts/, then mypy run.py
```

Dependencies are managed with **uv** (`uv.lock`). Do not use `pip install`. Code lives
in `src/opt_portfolio/`: the factor engine in `factor/`, TAA in `taa/`, and the original
VAA system in `strategies/`, `analysis/`, `core/` and `ui/`. The subsystems share only
`analysis/metrics.py`, `analysis/risk.py`, `utils/visualization.py`, `constants.py` and
`settings.py`; see [`ARCHITECTURE.md`](../ARCHITECTURE.md).
