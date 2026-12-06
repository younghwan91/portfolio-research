# Roadmap

What happens next in this repository, in what order, and what each step waits for.
Last updated 2026-12-07. Finding-level detail is in the
[findings ledger](docs/superpowers/plans/2026-12-07-findings-ledger.md) (Korean) and
[`AUDIT_MASTER.md`](AUDIT_MASTER.md) (Korean). Work is tracked in the
[issues](https://github.com/younghwan91/portfolio-research/issues) listed below.

<!-- toc -->
- [Where the project stands](#where-the-project-stands)
- [Next](#next)
- [Findings resolution (done, December 2026)](#findings-resolution-done-december-2026)
- [Blocked, and what unblocks it](#blocked-and-what-unblocks-it)
- [Architecture direction](#architecture-direction)
- [Not planned](#not-planned)
<!-- /toc -->

## Where the project stands

A static audit and 47 per-file reviews (December 2026) produced 318 distinct findings. All of them are
now closed in the [findings ledger](docs/superpowers/plans/2026-12-07-findings-ledger.md):
280 fixed, 3 no longer applied by the time their group started, 12 `wontfix` with a reason, and
23 blocked on something code alone cannot provide (below). #86, #88 and #89 fixed every Critical and
High finding; sixteen fix-group PRs closed the rest. #90 made the CI test matrix real and added a build
gate.

Nothing was run locally during this work, so every fix is verified statically and by CI on a synthetic
store, never end to end on the real data. The published E-plan and TAA numbers in the README were
measured on data through 2026-08-14, before the fixes, and are marked **re-measurement pending** until
[#100](https://github.com/younghwan91/portfolio-research/issues/100) re-runs the walk-forward. The
vendor feed was cancelled on 2026-09-14, so the local store is frozen at 2026-09-10.

## Next

| Priority | Issue | Waits for |
|---|---|---|
| high | [#100](https://github.com/younghwan91/portfolio-research/issues/100) Re-measure published E-plan and TAA numbers | local compute (sequential walk-forward) |
| medium | [#98](https://github.com/younghwan91/portfolio-research/issues/98) Run without an API key: demo, then a free data provider | — (PV-4 protocol is done) |
| low | [#99](https://github.com/younghwan91/portfolio-research/issues/99) PyPI release and CI follow-ups | first release after #100 |
| low | [#120](https://github.com/younghwan91/portfolio-research/issues/120) Follow-ups found while closing the ledger (DSL quarter shift, SC-4 leftover, partial fixes) | — |

#100 is also the first end-to-end check of the fixed code on real data. Before it runs, call
`PITStore.assert_unique_keys()` on the store copy: `build_context` now stops on duplicate
(ticker, date) price rows instead of silently taking the first.

## Findings resolution (done, December 2026)

Each fix group owned a set of files, so the PRs never overlapped. Every fix carries a regression test
that fails on the old code; fixes that keep values the same carry an equivalence test against the old
path; fixes that change numbers are listed in `CHANGELOG.md` and in the README's re-measurement note.

| Issue | Fix groups | PRs |
|---|---|---|
| [#91](https://github.com/younghwan91/portfolio-research/issues/91) Backtest engine, portfolio weights, walk-forward search | G-portfolio → G-engine → G-optimize | #105, #113, #116 |
| [#92](https://github.com/younghwan91/portfolio-research/issues/92) Research statistics: IC, PBO, selection, regime | G-research | #110 |
| [#93](https://github.com/younghwan91/portfolio-research/issues/93) PIT follow-ups in DSL, pipeline and universe | G-after-PIT a, b, c | #108, #119, #104 |
| [#94](https://github.com/younghwan91/portfolio-research/issues/94) Data layer: ingest adapters and PIT store | G-ingest, G-store | #106, #111 |
| [#95](https://github.com/younghwan91/portfolio-research/issues/95) CLI, holdings, tear sheet, TUI | G-cli | #118 |
| [#96](https://github.com/younghwan91/portfolio-research/issues/96) Factor library definitions vs spec | G-lib-b → G-lib-a | #107, #115 |
| [#97](https://github.com/younghwan91/portfolio-research/issues/97) TAA, shared metrics, legacy VAA | G-taa, G-shared → G-legacy | #109, #114, #117 |
| [#99](https://github.com/younghwan91/portfolio-research/issues/99) Repo hygiene (the G-repo part) | G-repo | #103 |

Left over from those PRs, small and tracked in the ledger: the quarterly field list is not yet passed
to `PITStore.build_context` (B-9, so the memory saving is not realised), and the store's
first-print ordering rule is in the module docstring but not yet in `04-data-contract.md` (ST-13).

## Blocked, and what unblocks it

Of the 23 blocked findings, 9 are Medium and 14 are Low; the ledger gives each one's reason.
Each needs one of four things, and code alone provides none of them.

**A live vendor account.** `CLAUDE.md` §4 forbids fixing vendor semantics on a guess. A few
findings depend on questions only the vendor can answer, and the Sharadar subscription has ended:

- Which fields are in USD for non-USD reporters (VP-5).
- Whether share counts are split-adjusted (EX-1, CM-2).
- Whether prices and volume are split-adjusted (SC-8, and through it PR-1 / UF-3, the ADV filter).
- Filter semantics (SH-10).
- Reloading the SF2 insider table (A 1-4 residue).
- The meaning of FMP's short-interest date (FMP-4).

A renewed subscription or a short trial account unblocks them. The free-data spike in
[#98](https://github.com/younghwan91/portfolio-research/issues/98) may answer some of these independently.

**A maintainer decision.**

- The two OU defects in the legacy VAA (`strategies/ou_process.py`). Tests pin the current behaviour; see
  `CHANGELOG.md` Known issues.
- Delete or wire up the orphan FMP module (D-1 and the six findings that follow from it).
- Group-mean neutralization (EXP-2), which changes results at the ulp level.
- Deleting unreferenced legacy symbols (D-4, D-5). `utils/visualization.py` stays untouched until then.
- A `vaa` dependency extra. Its prerequisite, lazy package-root imports (B-10), is done (#117).

**A sequential walk-forward run.** EN-3 (carry holdings across folds) and CM-4 (Altman Z'' for
non-manufacturers) are design choices that need measured results. They are decided as part of
[#100](https://github.com/younghwan91/portfolio-research/issues/100). That run is
local and memory-heavy (5 to 12 GB RSS per walk-forward), so walk-forwards run one at a time and never on shared CI.

**A query on the real store.** SEC-1 (the WICS-to-sector mapping) needs the industry distribution of
the local store. Until then the suspect mappings are listed in `02-universe-spec.md` §3, and a selection
that matches no ticker logs a warning.

## Architecture direction

**Keyless use and a free data provider**
([#98](https://github.com/younghwan91/portfolio-research/issues/98),
[plan](docs/superpowers/plans/2026-12-06-accessibility-roadmap.md)).
The first step is `opt-factor demo` on a synthetic store, checked by a first-user CI job on three OSes.
The second is a free provider, SEC EDGAR Financial Statement Data Sets for fundamentals, behind the
existing `DataProvider` protocol in `factor/data/provider.py`, which now matches the interface the
adapters actually expose (PV-4, #106). Coverage is measured
before any code is written. If the price side misses delisted names, the store is flagged as survivorship-biased
and every report and walk-forward result prints a warning. The free path keeps the list-price cost assumptions.

**PyPI packaging** ([#99](https://github.com/younghwan91/portfolio-research/issues/99)). The package is published as
`portfolio-research` through trusted publishing. The import path `opt_portfolio` and the `opt-factor` CLI stay
the same. The build gate from #90 already installs the wheel and starts every console script, and the
package root no longer imports the legacy VAA (B-10, #117).

**CI hardening follow-ups** ([#99](https://github.com/younghwan91/portfolio-research/issues/99)).
Wider ruff rule families and stricter mypy, one step at a time. A flag is turned on only when CI shows zero violations,
which #90 could not prove without running the tools.

**Performance.** The audit's B-items were estimates from reading the code. All are fixed except two small
B-12 loops kept as `wontfix` (quantiles, group labels); value-preserving ones carry an equivalence test
against the old path in CI. The memory saving is measured during the #100 run, from
the peak RSS that `opt-factor optimize` already logs.

| Item | What it addressed | PR |
|---|---|---|
| B-1 to B-4 | Promotion cache, daily tails, composite and forward-return caches | #86 |
| B-5 | Price load: object tickers and four pivots, 6 to 8 GB peak | #111 |
| B-6 | Engine copied all-ticker return rows per segment | #113 |
| B-7 | `to_daily` fragmented the frame per ticker | #108 |
| B-8 | Daily `closeunadj` / `volume` panels held during the search | #119 |
| B-9 | Quarterly tables read with `SELECT *` (store side only; callers not wired yet) | #111 |
| B-10 | Package root imported the legacy VAA, yfinance and pyplot | #117 |
| B-11 | Bayesian search re-evaluated identical parameters | #116 |
| B-12 | Small Python loops in pipeline, filters, timing, walk-forward, selection | #119, #104, #113, #116, #110 |

## Not planned

These come from the accessibility plan:

- **Docker images.** `uv` already gives a one-line install.
- **Redistributing vendor data.** The licence forbids it; the demo uses synthetic data only.
- **Relaxing cost assumptions.** Commission stays at list price.
- **A web dashboard server.** A notebook and the GitHub Pages site are enough until there is demand.
