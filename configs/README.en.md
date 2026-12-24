# configs/ — strategy configs

[한국어](README.md)

## Start here

There are more than 30 files, but three are enough to begin with.

| File | Why look at it first |
|---|---|
| [`strategy_lean_timed.json`](strategy_lean_timed.json) | **E-plan, the former operating candidate; failed the gates on 2026-12-20 (#100).** Large-cap, 5 factors plus a 200-day moving-average timing overlay, measured with every guard switched on. It was first measured on a list of every name that was ever an S&P 500 member, which is look-ahead. Run today it uses the default point-in-time membership (`index_membership: "sp500"`), and scores Sharpe 0.327 and DSR 0.206. The performance table in the README is this config. |
| [`strategy.json`](strategy.json) | **Schema example.** Every field appears once. Copy it to start a new config. |
| [`strategy_quantus.json`](strategy_quantus.json) | **Rejected example.** Micro-cap, 8 factors. It looked good with minimum price, minimum dollar volume and slippage set to 0; with them on, Sharpe fell from 1.05 to −0.22 (`docs/factor-system/07-experiment-log.md` §5.5). |

To see the config format and the pipeline before you have any data, run `opt-factor demo`.
It builds a synthetic store and a demo `strategy.json`, then runs backtest → optimize →
report. The data is synthetic, so the numbers mean nothing.

## Full list

**Everything is public**: the formerly adopted strategy, rejected candidates and validation
experiments. Repeating an old result takes more than the JSON, though. You also need the
`optimize` options of the time (`scripts/run_backtests.sh`: `space_small.json`,
`--method grid --trials 3 --objective calmar`) and the ticker list. Instead of the list, set
`universe.index_membership` to `"sp500_ever"` for the large-cap family or `null` for the
market-cap bands; the default `"sp500"` dates from December 2026. The engine has been fixed
since (`CHANGELOG.md`), so numbers differ slightly.

| Files | What they are |
|---|---|
| `strategy.json` · `space.json` | Basic example showing every schema field (mid/large-cap band) |
| `strategy_quantus*.json` | Former adopted family (G-plan): micro-cap, 8 factors; `_timed` adds 200-day timing. Rejected: collapses once guards are on |
| `strategy_lean*.json` | Large-cap (historical S&P 500), 5 factors; `_timed` is the E-plan |
| `strategy_mid*.json` · `strategy_micro.json` · `strategy_small_agg.json` | Universe ladder experiments |
| `strategy_band_*.json` | Market-cap band ladder (`07-experiment-log.md` §3.4) |
| `strategy_cost_*.json` | Realistic cost checks (§5.5) |
| `strategy_v2_*.json` | Band candidates with guards on (§5.7) |
| `strategy_select*.json` | Factor selection inside the training window |

```bash
opt-factor optimize --store us.duckdb \
  --config configs/strategy_lean_timed.json \
  --space configs/space.json --objective calmar
```

## Schema and comments

The loader (`src/opt_portfolio/factor/config_schema.py`) is strict. An unknown key or a
wrong type stops it with an error that names the file and the key path
(`backtest.cost.slipage_bps`). Fields and defaults are listed in `ARCHITECTURE.md` §6.

Keys starting with `_` are comments and are skipped at any depth. A config that turns a
guard off (slippage, minimum price, minimum dollar volume) records the reason there
(`CLAUDE.md` §1-b).

```json
{
  "universe": {"_why": "reproduce the §5.5 micro-cap band, guards off", "min_price_usd": 0.0},
  "backtest": {"cost": {"_why": "zero slippage is never realised", "slippage_bps": 0.0}}
}
```

## Why nothing is hidden

On 2026-08-15 these configs were hidden. The micro-cap strategy has **very little
capacity**: when more people buy the same names, their own fills move the price. Hiding the
tickers alone is not enough, because **the market-cap band and the factor mix decide the
names, so anyone with the recipe gets the same stocks.** That argument still holds.

**What was wrong was the premise that it was worth protecting.**

The 2026-08-16 validation showed two things:

1. **The adopted strategy collapses once guards are on** (§5.5). With minimum price and
   minimum dollar volume enabled, 98% of the universe disappears: Sharpe −0.22, DSR 0.002.
   The market-cap band and the liquidity filters exclude each other.
2. **Capacity tops out around 100 million won.** The median daily dollar volume of actual
   holdings was about $45k, and two of them traded nothing at all.

So the hidden recipe **was not something anyone could actually run.** The large-cap strategy
that looked usable then (`strategy_lean_timed.json`) has no capacity problem, so **others buying the
same names does not move the fills.** (It failed the gates on 2026-12-20 too. No strategy is
adopted now.)

> Hiding it protected nothing worth using, and what is worth using had no reason to hide.

## Do not take the numbers at face value

Each config was measured with **different guards turned off**. The former adopted family
(`strategy_quantus*`) runs with slippage 0, minimum price 0 and minimum dollar volume 0,
and performance in that state is not achievable.

Which config turned off what, and how that changed the result, is all in
`docs/factor-system/07-experiment-log.md`: no strategy is adopted now, and
the reason for each rejection is there.
