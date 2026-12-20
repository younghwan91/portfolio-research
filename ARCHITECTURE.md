# Architecture

How the code is laid out, how data moves through it, and what it touches outside the
process. For the design rationale read [`docs/factor-system/00-overview.md`](docs/factor-system/00-overview.md);
for the store contract read [`docs/factor-system/04-data-contract.md`](docs/factor-system/04-data-contract.md).
Every module, class and function named below exists in the tree as of this writing.

<!-- toc -->
- [1. Overview and the isolation rule](#1-overview-and-the-isolation-rule)
- [2. Data flow per subsystem](#2-data-flow-per-subsystem)
- [3. Module dependency graph](#3-module-dependency-graph)
- [4. External interfaces](#4-external-interfaces)
- [5. Entry points](#5-entry-points)
- [6. Strategy and search-space config](#6-strategy-and-search-space-config)
<!-- /toc -->

## 1. Overview and the isolation rule

`opt_portfolio` (one installable package, `src/opt_portfolio/`) holds three
subsystems that share almost nothing. The **factor engine** (`factor/`) builds
point-in-time (PIT) US-equity factor strategies from Sharadar data in a DuckDB store,
and accepts a strategy only through walk-forward optimisation gated by the Deflated
Sharpe Ratio (DSR) and the Probability of Backtest Overfitting (PBO). **TAA** (`taa/`)
backtests nine pre-registered monthly ETF-rotation configurations from a Sharadar funds
bulk file and judges them with the same DSR/PBO code. The **original VAA** system
(`strategies/`, `analysis/`, `core/`, `ui/`, `config.py`) is a yfinance-backed ETF
allocator kept for reference.

**Isolation rule** (`CLAUDE.md`): new factor code goes only under `factor/`; the VAA
modules are preserved as they are. The modules meant to be shared are
`analysis/metrics.py`, `analysis/risk.py` and `utils/visualization.py`, plus two
stdlib-only modules any subsystem may import: `constants.py` (market conventions such as
`TRADING_DAYS_PER_YEAR`, `BPS_PER_UNIT`, `RISK_FREE_RATE`) and `settings.py`
(environment variables and API keys, see §4.4). TAA is the one
exception: `taa/` may import `factor.research.overfitting` (DSR, PBO). No other
cross-subsystem import is allowed, in any direction. Section 3 lists the imports that
actually cross subsystem lines.

**Data status.** The Sharadar subscription was cancelled on 2026-09-14, and the store
stopped at 2026-09-10 data. Published performance numbers were measured on data through
2026-08-14. `opt-factor ingest` will not bring in new data without a new subscription.

## 2. Data flow per subsystem

```mermaid
flowchart LR
    subgraph Factor engine
        SH[("Sharadar API / bulk CSV<br/>sf1 · sep · daily · tickers · actions · sp500")] -->|"SharadarProvider<br/>normalize_columns · validate_pit_frame"| STORE[("PITStore<br/>us.duckdb")]
        SFP[("Sharadar funds bulk<br/>SPY")] -->|"scripts/ensure_benchmark.py"| STORE
        STORE -->|"build_context"| CTX["PanelContext"]
        CTX --> DSL["Factor DSL<br/>REGISTRY · Expr · eval_daily"]
        CTX --> UNIV["build_universe<br/>UniverseConfig"]
        DSL --> PIPE["FactorPipeline<br/>scores · exposure"]
        UNIV --> PIPE
        PIPE --> BT["run_backtest<br/>CostModel · compute_weights"]
        BT --> WF["run_walk_forward<br/>search · folds"]
        WF --> GATE["DSR + PBO<br/>research/overfitting.py"]
        GATE -->|"passes"| OUT["holdings · tearsheet · OOS JSON"]
    end

    subgraph TAA allocation
        FUNDS[("Sharadar funds bulk<br/>closeadj, 18 ETFs")] -->|"load_prices"| SIG["to_monthly · momentum_13612w · sma_ratio"]
        SIG --> SPEC["REGISTERED<br/>9 StrategySpec"]
        SPEC --> TBT["taa run_backtest<br/>MA overlay · tranches"]
        TBT --> EVAL["evaluate_all · verdict"]
        EVAL --> GATE
    end

    subgraph Original VAA
        YF[("yfinance")] -->|"DataCache"| CACHE[(".cache/market_data.duckdb")]
        CACHE --> VAA["MomentumAnalyzer · OUForecaster<br/>VAAStrategy"]
        VAA --> VBT["BacktestEngine · PortfolioOptimizer"]
        VBT --> VUI["ui/cli.py · run.py"]
    end
```

### 2.1 Factor engine (`src/opt_portfolio/factor/`)

1. **Fetch.** `SharadarProvider` (`data/sharadar.py`) yields chunks from
   `.fundamentals`, `.prices`, `.daily_metrics`, `.institutions`, `.insiders`,
   `.actions`, `.sp500`, `.tickers`. It uses the direct API by default (`api="direct"`)
   or Nasdaq Data Link (`api="ndl"`). Bulk CSVs go through `.load_csv(path, kind)`.
   The `DataProvider` protocol lives in `data/provider.py`.
2. **Normalise and validate.** `normalize_columns(df, "sharadar")` renames vendor
   columns to the `schema.FIELDS` names (`data/schema.py`). `validate_pit_frame()`
   (`data/provider.py`) rejects any frame that breaks the PIT contract. It runs on
   fundamentals, institutions and insiders. Both the API and bulk-CSV paths apply one
   rule, `drop_pit_violations()` (`data/provider.py`): rows that break PIT (including a
   missing `datekey`) are dropped with a warning while they stay ≤1% of the whole run,
   and loading stops once they exceed that. DAILY `mcap`/`ev` are
   multiplied by 1e6 (the vendor sends millions of dollars).
3. **Store.** `PITStore` (`data/store.py`) uses `upsert_fundamentals` /
   `upsert_institutions` / `upsert_insiders` / `upsert_estimates` / `upsert_prices` /
   `upsert_tickers` / `upsert_actions` / `upsert_sp500`. During SEP ingest,
   `detect_adjustment_factors` + `rescale_prices` re-base stored `close` when the
   vendor has recomputed adjusted history. Driven by `opt-factor ingest`
   (`cli.py: _ingest_sharadar`, `_ingest_csv`). The benchmark (SPY) is not in SEP;
   `scripts/ensure_benchmark.py` copies it from the funds (SFP) bulk.
4. **Context.** `PITStore.build_context(start, end, tickers, benchmark, price_fields)`
   pivots the tables into a `PanelContext` (`dsl/context.py`). It holds quarterly
   frames, `availability_by_source` (`SF1`/`SF3`/`SF2`/`FMP` datekeys), daily frames
   (the CLI loads only `close`, `closeunadj`, `volume`, `mcap`), ticker meta and
   `meta["benchmark_return"]`.
5. **Factor DSL.** Importing `opt_portfolio.factor.library` registers every factor in
   `REGISTRY` (`dsl/registry.py`, through `@factor`, `derive_growth`,
   `derive_acceleration`). `FactorSpec.scoring_expr()` returns an `Expr` tree
   (`dsl/expr.py`: `Field`, `BinOp`, `TTM`, `Growth`, `Momentum`, `Neutralize`, …;
   fields come from the `F` namespace). `PanelContext.eval_daily` evaluates the tree
   and `to_daily` lifts quarterly values onto the trading calendar at their datekey.
   Mixed-source expressions take the later disclosure date: `Panel.avail` is merged
   by `_merge_avail`, an element-wise max.
6. **Universe.** `build_universe(ctx, UniverseConfig)` (`universe/filters.py`, with
   `universe/sectors.py`) returns a date × ticker boolean mask. It applies the price,
   ADV, market-cap band, financials, distress (Altman Z), China, PTP and sector
   filters.
7. **Scores and timing.** `FactorPipeline` (`pipeline.py`):
   - `factor_panel` caches each factor on the signal-date grid.
   - `scores` combines them with `composite_score` (`portfolio/score.py`).
   - `regime_scores` (uses `research/regime.py`) and `selected_scores` (uses
     `research/selection.py: SELECTORS`) are alternative scoring paths.
   - `exposure` builds the market-timing series with `momentum_exposure` and
     `volatility_target_exposure` (`backtest/timing.py`).
8. **Backtest.** `run_backtest` (`backtest/engine.py`) takes a `BacktestConfig`. It
   computes weights with `compute_weights` / `cap_sector_weights`
   (`portfolio/weights.py`) and charges costs through `CostModel.rebalance_cost`
   (`backtest/costs.py`). The signal is taken at close t and the trade fills at close
   t+1. It returns a `BacktestResult` (`.stats()`). `opt-factor backtest` stops here;
   its output is for reference only.
9. **Walk-forward (official result).** `FactorPipeline.evaluator(config)` builds the
   closure that `run_walk_forward` (`optimize/walkforward.py`) calls. That function
   splits the calendar with `walk_forward_folds`, searches each fold with `search`
   (`optimize/search.py`: grid / random / GP-EI Bayesian) and joins the out-of-sample
   test windows into `WalkForwardResult.oos_returns`.
10. **Overfitting gates.** `deflated_sharpe_ratio` and
    `probability_of_backtest_overfitting` live in `research/overfitting.py`.
    `WalkForwardResult.deflated_sharpe()` counts every trial; the CLI calls DSR ≥ 0.95
    significant. `opt-factor pbo` evaluates the whole `grid_params` space over the full
    period and passes when PBO < 0.3. Factor screening (IC, deciles) uses
    `research/ic.py` and `research/quantiles.py` (`opt-factor validate`,
    `scripts/factor_lab.py`).
11. **Output.**
    - `current_holdings` + `rebalance_plan` (`holdings.py`) give today's weights and a
      trade plan (`opt-factor holdings`). They reuse the engine's `_select`, so live
      picks follow the backtest's rules.
    - `render_tearsheet` (`report.py`) writes a self-contained HTML report.
    - `optimize --out` saves the OOS return series as JSON.

### 2.2 TAA (`src/opt_portfolio/taa/`)

1. **Load.** `load_prices(tickers, zip_path)` (`data.py`) reads `closeadj` (the
   dividend-adjusted close) for the requested ETFs from the Sharadar funds bulk zip.
   It raises if any ticker is missing.
2. **Signals.** `to_monthly`, `momentum_13612w`, `sma_ratio` (`signals.py`).
3. **Strategies.** `StrategySpec`, `is_defensive`, `select_weights` (`strategy.py`).
   The nine fixed configurations are `REGISTERED`, with `MA_OVERLAY`, `TRANCHE` and
   `N_TRIALS` (`registry.py`).
4. **Backtest.** `run_backtest`, `run_with_ma_overlay`, `run_with_tranches`
   (`backtest.py`): monthly rebalancing, with costs passed in as `cost_bps`.
5. **Evaluate.** `evaluate_all` (`evaluate.py`) cuts all nine return series to their
   common window (`common_window`), computes metrics (`summarize`) and DSR from monthly
   returns. `ADOPTION` holds the adoption criteria: MDD > −20%, DSR ≥ 0.95,
   PBO < 0.5.
6. **Verdict.** `scripts/run_taa.py` computes `probability_of_backtest_overfitting`
   over the 9-column return matrix, then `verdict(...)` against `static_60_40`.

### 2.3 Original VAA (`strategies/`, `analysis/`, `core/`, `ui/`)

1. **Fetch and cache.** `DataCache` / `get_cache()` (`core/cache.py`) download
   prices with `yf.download` and keep them in DuckDB under `CacheConfig.DB_PATH`.
   `MomentumAnalyzer` (`strategies/momentum.py`) and `core/portfolio.py` also call
   yfinance directly.
2. **Signals.** `MomentumAnalyzer`, `OUForecaster` (`strategies/ou_process.py`),
   `VAAStrategy.select` (`strategies/vaa.py`). Settings come from `config.py`
   (`ASSETS`, `MOMENTUM`, `OU_PROCESS`, `ALLOCATION`).
3. **Backtest and analysis.** `BacktestEngine` (`analysis/backtest.py`) uses
   `DataFetcher`, `PortfolioOptimizer`, `RiskAnalyzer` and `BacktestReporter`.
   `PerformanceAnalyzer` (`analysis/performance.py`) is a separate helper.
4. **Portfolio and UI.** `Portfolio` (`core/portfolio.py`) produces the rebalancing
   orders. The front ends are `ui/cli.py: main` (menu) and `run.py`.

## 3. Module dependency graph

Internal imports, collected from the `from`/`import` lines under `src/opt_portfolio`.
"Lazy" means the import happens inside a function.

```text
opt_portfolio/__init__.py → analysis.backtest, analysis.risk, core.cache, core.portfolio,
                            strategies.momentum, strategies.vaa
constants.py, settings.py → (none)                            ← shared, stdlib only
config.py                 → constants (re-exports RISK_FREE_RATE)
utils/                    → (none internal)
core/                     → config
strategies/               → config, core.cache                (momentum, vaa, ou_process)
analysis/                 → config, core.cache, strategies.momentum, strategies.ou_process
                            (metrics → constants; risk → config only)
ui/cli.py                 → analysis.backtest, config, core.cache, core.portfolio,
                            strategies.momentum, strategies.vaa
taa/evaluate.py           → factor.research.overfitting         ← the allowed exception
taa/ (rest)               → taa only  (backtest → signals, strategy; registry → strategy)
                            plus constants (backtest: BPS_PER_UNIT)
factor/                   → constants, settings                  ← see note 1
  data/limits.py          → (none)
  data/provider.py        → data.schema
  data/sharadar.py        → data.limits, data.provider, data.schema, settings
  data/fmp.py             → data.limits, settings
  data/store.py           → data.schema, dsl.context
  dsl/context.py          → data.schema, dsl.expr
  dsl/expr.py             → dsl.context (TYPE_CHECKING only)
  dsl/registry.py         → dsl.context, dsl.expr
  library/*               → dsl.expr, dsl.registry, dsl.context, library._quarterly_ops,
                            library._composites
  universe/filters.py     → dsl.context, dsl.expr, library._composites, universe.sectors
  portfolio/score.py      → dsl.registry
  portfolio/weights.py    → portfolio.covariance
  backtest/engine.py      → constants, backtest.costs, portfolio.weights
  optimize/walkforward.py → constants, optimize.search, research.overfitting
  research/quantiles.py   → research.ic;  regime.py → research.ic (lazy)
  research/selection.py   → research.ic, portfolio.score (lazy)
  pipeline.py             → backtest.engine, backtest.timing, dsl.context, dsl.registry,
                            optimize.search, optimize.walkforward, portfolio.score,
                            universe.filters; research.ic/regime/selection (lazy)
  holdings.py             → backtest.engine (MIN_COV_OBS, _select), io_schema,
                            portfolio.weights
  io_schema.py            → (none internal)
  config_schema.py        → pipeline (StrategyConfig, _BT_KEYS), optimize.search
  report.py               → backtest.engine, optimize.walkforward
  cli.py                  → config_schema, data.store, dsl.registry, io_schema, pipeline;
                            lazy: library, data.sharadar, research.ic/quantiles/overfitting,
                            report, holdings, optimize.*
  tui.py                  → cli (cmd_holdings, cmd_backtest, _open_existing; lazy)
scripts/run_taa.py        → taa.data, taa.evaluate, taa.registry, factor.research.overfitting
scripts/strategy_search_cost.py → constants, factor.io_schema, factor.research.overfitting
scripts/make_readme_charts.py   → factor.io_schema
scripts/{factor_lab,regime_ic,update_readme_performance,record_sharadar_fixtures}.py
                                → constants / settings, factor.*
```

**Imports that cross the isolation boundary**

1. `RISK_FREE_RATE` now lives in the shared `constants.py`. `factor/backtest/engine.py`,
   `factor/optimize/walkforward.py` and `analysis/metrics.py` import it from there, and
   `config.RISK_FREE_RATE` re-exports the same value for the VAA modules and old
   callers. The factor engine no longer imports `opt_portfolio.config`.
2. Load-time coupling: `opt_portfolio/__init__.py` eagerly imports the VAA stack
   (`analysis.backtest`, `core.cache` → `yfinance`, `duckdb`). Every
   `import opt_portfolio.factor…` or `opt_portfolio.taa…` runs that first. No factor
   or taa source imports VAA code, but the VAA modules are always loaded.
3. `taa/evaluate.py:24` → `factor.research.overfitting` is the sanctioned exception.
   No other `taa → factor`, `factor → taa`, or `factor/taa → strategies/analysis/core/ui`
   import exists.
4. The shared modules `analysis/metrics.py`, `analysis/risk.py` and
   `utils/visualization.py` are not actually imported by `factor/` or `taa/` today.

## 4. External interfaces

### 4.1 External APIs

| Source | Module | Base URL | Auth | Pagination / limits | Timeout / retry |
|---|---|---|---|---|---|
| Sharadar direct (default) | `factor/data/sharadar.py` | `https://api.sharadar.com/v1.0/data/{slug}` (slugs in `_DIRECT_TABLES`: `fundamentals`, `sep`, `daily`, `sf2`, `sf3a`, `tickers`, `actions`, `sp500`) | `api_key` query param | No cursor. Requests are always split into ticker chunks (`_DIRECT_CHUNK`: SEP/DAILY 5, others 30, hard cap `MAX_TICKERS_PER_REQUEST = 30`). Pages go oldest to newest with `sort=date.asc`, `limit=page_size` (`SHARADAR_PAGE_LIMIT` = 10,000) and `from=<last date>`. Raises `TruncatedDataError` on `MAX_PAGES_PER_QUERY` (500) pages, on a single day that overflows a page, or on a full page for date-less TICKERS. `actions`/`sp500` are unfiltered but always send `from` (default `1990-01-01`). | `requests.get(timeout=HTTP_TIMEOUT_S)` = (10, 60) s connect/read; tenacity retries `TransientAPIError` (HTTP 429/5xx) up to `RETRY_MAX_ATTEMPTS` = 5 attempts, `wait_exponential(multiplier=2, max=60)`. All of these live in `factor/data/limits.py` |
| Nasdaq Data Link (fallback, `--api ndl`) | same | `https://data.nasdaq.com/api/v3/datatables/SHARADAR/{table}.json` | `api_key` query param | Cursor: `qopts.per_page` = page_size, `qopts.cursor_id` ← `meta.next_cursor_id` | same `_fetch` retry |
| FMP (auxiliary) | `factor/data/fmp.py` (`FMPProvider`) | `https://financialmodelingprep.com` — `/api/v4/short-interest`, `/api/v3/analyst-estimates/{ticker}` | `apikey` query param | One request per ticker, no paging. Estimates get `datekey` = snapshot date (no backfill). **No CLI path calls it**, so the `estimates` table stays empty. | same `limits.py` timeout and 5-attempt retry |
| yfinance (VAA only) | `core/cache.py`, `strategies/momentum.py`, `core/portfolio.py` | via `yfinance` library | none | Incremental: only missing date ranges (`DataCache.get_incremental_data`) | `_download_with_retry`: 3 attempts, `wait_exponential(multiplier=2, min=2, max=30)` |

Bulk files (no network): Sharadar bulk CSV zips, loaded with
`opt-factor ingest --provider csv --kind {fundamentals,prices,institutions,insiders,tickers,actions,sp500,daily}`.
The funds (SFP) zip is read by `taa/data.py` and `scripts/ensure_benchmark.py`.

### 4.2 Database: `PITStore` (DuckDB, e.g. `us.duckdb`)

Schema DDL in `PITStore._init_schema`. Field columns come from `schema.FIELDS`; the upsert
keys below are `store.TABLE_KEYS` (the DDL has no PRIMARY KEY). Field columns are all
`DOUBLE`, except `tickers` meta, which is `VARCHAR`.

| Table | Key | Key / PIT columns | Filled by |
|---|---|---|---|
| `fundamentals` | (ticker, calendardate, dimension) | `datekey`, `dimension` default `'ARQ'` | SF1 |
| `institutions` | (ticker, calendardate) | `datekey` = quarter end + 45 days (`FILING_LAG_13F_DAYS`) | SF3A |
| `insiders` | (ticker, calendardate) | `datekey` = quarter end + 3 days | SF2 (aggregated by `_aggregate_insiders`) |
| `estimates` | (ticker, calendardate) | `datekey` = collection snapshot | FMP (empty, see above) |
| `prices` | (ticker, date) | `close` (= closeadj), `closeunadj`, `volume`, `mcap`, … | SEP + DAILY merged (`merge_fields=True`, COALESCE) |
| `tickers` | (ticker) | sector, industry, location, category, `is_delisted`, name | TICKERS |
| `actions` | (ticker, date, action) | `value`, `contraticker` | ACTIONS |
| `sp500` | (date, action, ticker) | `name`, `contraticker` | SP500 |

PIT invariants enforced in code (full text in `04-data-contract.md` §2):

- **`datekey >= reportperiod`.** `validate_pit_frame()` enforces this. When
  `reportperiod` is absent, it allows datekey to fall up to 92 days before
  `calendardate`. The rule is not `datekey >= calendardate`: firms with a
  non-standard fiscal year legitimately file before their calendar quarter end.
- **First print wins.** `_upsert` sorts by key + datekey, keeps the first row, and
  inserts only `WHERE NOT EXISTS`, so restatements are ignored.
- **Per-source availability.** `build_context` keeps the SF1, SF3, SF2 and FMP
  datekeys separate (`availability_by_source`). A mixed-source expression is
  available at the element-wise max of its operands' dates (`Panel.avail`,
  `_merge_avail`).
- **No estimate backfill.** FMP estimates are PIT only from the date collection
  started.
- **No silent row loss.** `_upsert` logs rows dropped for null keys, and
  `_add_missing_columns` logs columns it added to an old store.

The VAA cache (`core/cache.py`) is a separate DuckDB file with tables `price_data`,
`cache_metadata` and `momentum_cache`.

### 4.3 Local filesystem

| Path | Direction | Written / read by |
|---|---|---|
| `configs/strategy*.json`, `configs/space*.json` | in | `factor/cli.py: load_strategy`, `load_space`. `factor/tui.py` lists `configs/strategy*.json` (`CONFIG_DIR`) |
| `--store <file>.duckdb` | in/out | `PITStore`. Gitignored (`*.duckdb`) |
| Sharadar bulk `*.csv.zip` (SF1, SEP, DAILY, TICKERS, ACTIONS, SP500, SFP funds) | in | `SharadarProvider.load_csv`, `taa/data.py` (`DEFAULT_ZIP`, a fixed path under the home directory; override with `zip_path`), `scripts/ensure_benchmark.py --funds-zip`. Gitignored and not redistributable |
| `--tickers-file` (`results/universes/universe_*.txt` or a TICKERS CSV) | in | `cli._read_ticker_file`, which narrows the candidate universe and so the memory the panels need |
| `--current <csv>` (`ticker,weight`) | in | `opt-factor holdings` via `io_schema.read_current_weights` (sum > 1.5 is read as percent) |
| `results/oos/oos_*.json` | out | `opt-factor optimize --out`: OOS daily returns as `{unix seconds: return}`, written by `io_schema.write_oos_returns` and read by `io_schema.read_oos_returns` (`scripts/strategy_search_cost.py`, `make_readme_charts.py`, `update_readme_performance.py`) |
| `results/analysis/holdings_*.csv`, `holdings --out` | out | `io_schema.write_holdings_csv`: header `io_schema.HOLDINGS_CSV_HEADER` = `ticker,weight,score,price,name,sector` |
| `results/analysis/*.csv` | out | IC, correlation, decile and regime tables (`validate --out`, `factor_lab.py`, `regime_ic.py`) |
| `reports/*.html`, `--out tearsheet.html` | out | `render_tearsheet` (`opt-factor report`) |
| `docs/images/*-{light,dark}.png` | out | `scripts/make_readme_charts.py` |
| `.cache/market_data.duckdb` | in/out | VAA `DataCache` (`CacheConfig.DB_PATH`, 400-day buffer, 30-day expiry setting) |
| `tests/factor/fixtures/sharadar/` (created on first recording, gitignored) | out | `scripts/record_sharadar_fixtures.py`, replayed by `tests/factor/test_vendor_contract.py` |

### 4.4 Environment variables

These are the only environment variables read anywhere in `src/`, `scripts/` or `run.py`,
and only one function reads them: `settings.Settings.from_env()`. It returns the keys
wrapped in `settings.Secret`, whose `repr`/`str`/f-string show `**********` instead of the
value, so a `Settings` object or a key can end up in a log or an exception message
without leaking. `settings.redact(text, secret)` scrubs a key out of foreign strings
(used by `scripts/record_sharadar_fixtures.py` before printing request errors). An
explicit `api_key=` argument to a provider still wins over the environment.

| Variable | Read through `Settings.from_env()` by | Required? |
|---|---|---|
| `SHARADAR_API_KEY` | `SharadarProvider.__init__` (`factor/data/sharadar.py`), `scripts/record_sharadar_fixtures.py` | Needed for `opt-factor ingest --provider sharadar` (unless the next one is set). Not needed for `--provider csv` or any read command |
| `NASDAQ_DATA_LINK_API_KEY` | same two places, as a fallback when `SHARADAR_API_KEY` is unset or empty (`SHARADAR_KEY_ORDER`) | Optional. It is meant for `--api ndl`, but the key is picked independently of `--api` |
| `FMP_API_KEY` | `FMPProvider.__init__` (`factor/data/fmp.py`) | Optional. No CLI command uses FMP |

## 5. Entry points

| Command | Target | Purpose |
|---|---|---|
| `opt-factor factors [--category]` | `factor/cli.py: cmd_factors` | List the registered factor catalogue |
| `opt-factor status --store` | `cmd_status` | Rows, tickers and date range per table (`PITStore.coverage`) |
| `opt-factor ingest --store --provider {sharadar,csv}` | `cmd_ingest` | Load API tables (`--tables sf1,sep,daily,sf2,sf3,tickers,actions,sp500`, `--api`, `--since`, `--tickers[-file]`, `--universe`, `--chunk`) or a bulk CSV (`--csv --kind`) |
| `opt-factor validate --store --config` | `cmd_validate` | Per-factor rank IC, IC-IR, t-stat, quintile spread, monotonicity, turnover |
| `opt-factor backtest --store --config` | `cmd_backtest` | Single backtest, reference only |
| `opt-factor report --store --config` | `cmd_report` | HTML tearsheet |
| `opt-factor holdings --store --config [--current] [--as-of]` | `cmd_holdings` | Today's target weights + rebalance plan |
| `opt-factor pbo --store --config --space` | `cmd_pbo` | CSCV PBO over the gridded search space (gate < 0.3) |
| `opt-factor optimize --store --config --space` | `cmd_optimize` | **Official result**: walk-forward + DSR (`--method bayesian`, `--trials 24`, `--min-train-years 5`, `--embargo 21`, `--objective {sharpe,calmar}`, `--train-window`, `--ensemble`) |
| `opt-factor-tui --store --config` | `factor/tui.py: main` | Menu for the monthly routine: holdings, backtest, store status (read-only, never places orders) |
| `opt-portfolio` | `ui/cli.py: main` | VAA interactive menu |
| `python run.py [--cli\|--backtest\|--optimize]` / `make run` | `run.py` | VAA entry. Imports `opt_portfolio.*` (adds `src/` to `sys.path`, so it also runs without installing) |
| `scripts/run_taa.py` | | Nine TAA configurations, metrics, PBO, verdict |
| `scripts/factor_lab.py` | | Factor screen: decile spread, monotonicity, turnover, IC |
| `scripts/regime_ic.py` | | Factor IC split by market regime |
| `scripts/strategy_search_cost.py` | | DSR/PBO cost of the outer strategy search, computed from `results/oos/` only (no store needed) |
| `scripts/ensure_benchmark.py --store [--check-only]` | | Insert or check the SPY benchmark from the funds bulk |
| `scripts/update_readme_performance.py`, `scripts/make_readme_charts.py` | | README tables and charts from OOS JSON |
| `scripts/record_sharadar_fixtures.py` | | Record real API responses as test fixtures |
| `scripts/run_backtests.sh` | | Run walk-forward jobs one after another (never in parallel; `STORE=` overrides the store) |

## 6. Strategy and search-space config

The schema is the dataclasses themselves. `factor/config_schema.py` reads their field
names and type hints (`build_dataclass`, recursing into nested dataclasses) and checks
the JSON against them; `factor/cli.py: load_strategy` / `load_space` call
`load_strategy_file` / `load_space_file` and turn the `ConfigError` into `SystemExit`.

- **Unknown keys abort**, at any depth. The message names the file and the key path
  (`backtest.cost.slipage_bps`).
- **Wrong types abort**, with the same file and key path: a string where a bool goes,
  a float where an int goes, a non-string inside `factors`, `null` for a non-optional
  field. An integer in a float field (`"min_adv_usd": 1000000`) is accepted and kept as is.
- **JSON lists become tuples** for `tuple[...]` fields. `__post_init__` errors (an
  inverted market-cap band, `hold_multiple < 1`) are re-raised with the file name.
- **Keys that start with `_` are comments** and are skipped at any depth. This is where
  a config records why it turns a guard off (`CLAUDE.md` §1-b), e.g.
  `"_note": "slippage 0 reproduces §5.5"`.

Every file in `configs/` loads to exactly the object the previous loader built
(`tests/factor/test_config_schema.py` keeps a copy of the old loader and compares
`repr`). Defaults below are the dataclass defaults; a shipped JSON overrides them.

**`StrategyConfig`** (`factor/pipeline.py`)

| Key | Default | Meaning |
|---|---|---|
| `factors` | `[]` (loader) | Factor names in `REGISTRY`. Factors whose `requires` is not a subset of `subscribed` are dropped |
| `factor_weights` | `null` (equal) | `{name: weight}` |
| `universe` / `backtest` | see below | nested objects |
| `timing_ma_days` | `null` | Benchmark-vs-MA timing (e.g. 200). `timing_reentry_days` = 5 |
| `target_vol` | `null` | Vol targeting (`vol_window` 63, `vol_min_exposure` 0.0, `vol_max_exposure` 1.0); multiplied with MA timing |
| `benchmark` | `"SPY"` | Used for timing, regimes, beta |
| `signal_freq` | `"ME"` | Score sampling grid |
| `regime_conditional` | `false` | Regime-weighted scores |
| `select_top_k` / `select_method` | `0` / `"ic"` | In-fold factor selection (`"ic"` or `"residual"`) |
| `subscribed` | `["SF1","SEP"]` | Datasets available |

**`UniverseConfig`** (`factor/universe/filters.py`). The guards are the first three
rows.

| Key | Default | Note |
|---|---|---|
| `min_price_usd` | **5.0** | On `closeunadj` (falls back to `close`). `0` disables it |
| `min_adv_usd` | **1,000,000** | 20-day mean of `volume × close` (`min_periods=5`). `0` disables it |
| `min_mcap_usd` / `max_mcap_usd` | `null` / `null` | Absolute market-cap band. `min > max` raises |
| `smallcap_bottom_pct` | `null` | Relative bottom-percentile filter |
| `exclude_financials`, `exclude_distressed`, `exclude_china`, `exclude_ptp` | `true` | Distressed = Altman Z below the distress line |
| `exclude_holdings`, `exclude_deficit_quarter`, `exclude_deficit_ttm` | `false` | |
| `extra_ptp_tickers`, `wics_industries`, `sectors` | `()` | `wics_industries` and `sectors` are mutually exclusive |

**`BacktestConfig`** (`factor/backtest/engine.py`) and **`CostModel`**
(`factor/backtest/costs.py`, nested as `backtest.cost`)

| Key | Default | Note |
|---|---|---|
| `n_stocks` | 20 | |
| `rebalance` | `"ME"` | `ME` / `QE` / `W-FRI` |
| `weighting` | `"equal"` | `SCHEMES`: equal, value, inverse_vol, risk_parity, hrp, mvo, black_litterman |
| `max_weight` | 0.10 | |
| `max_sector_weight` | 1.0 | 1.0 = no sector cap |
| `hold_multiple` | 1.0 | Hold band; values below 1.0 raise |
| `cov_window` | 252 | |
| `ir_scale`, `view_confidence` | 0.03, 0.5 | MVO / Black-Litterman only |
| `cost.commission_bps` | **5.0** | Per side, at list price. Rule: fee discounts never go into cost assumptions |
| `cost.slippage_bps` | **10.0** | |
| `cost.impact_coeff`, `cost.portfolio_value` | 0.0, 0.0 | √ impact model, off unless both are > 0 |

`CLAUDE.md` §1-b: turning a guard off (`slippage_bps`, `min_price_usd`, `min_adv_usd`
set to 0/None) must be justified in the config or the commit. The
`configs/strategy.json` template sets `commission_bps: 50.0` and `slippage_bps: 10.0`.
The former operating candidate (failed the gates in the #100 re-measurement), `configs/strategy_lean_timed.json`, uses 5 / 15 bps,
`QE` rebalancing, `max_weight` 0.06 and `timing_ma_days` 200.

**`space.json`** (`load_space`, encoding in `optimize/search.py`). Each key maps to
`["int", lo, hi]`, `["float", lo, hi]` or `["cat", [choices…]]`. Example
(`configs/space.json`): `n_stocks` int 15–50, `rebalance` cat ME/QE, `weighting` cat
equal/inverse_vol, `max_weight` float 0.04–0.15. The evaluator accepts only the
`_BT_KEYS` (`n_stocks`, `rebalance`, `weighting`, `max_weight`, `cov_window`,
`ir_scale`, `view_confidence`) plus `w_<factor>` weight overrides, so `hold_multiple` and
`max_sector_weight` cannot be searched. `config_schema.parse_space` now rejects any other
key when the file is loaded (before, the evaluator raised `KeyError` deep inside the
walk-forward), and checks each axis: `int` bounds are integers, `float` bounds are
numbers, `lo <= hi`, `cat` has a non-empty list. `_`-prefixed keys are comments.
