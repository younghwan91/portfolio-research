# Roadmap

What happens next in this repository, in what order, and what each step waits for.
Last updated 2026-12-07. Finding-level detail is in the
[findings ledger](docs/superpowers/plans/2026-12-07-findings-ledger.md) (Korean) and
[`AUDIT_MASTER.md`](AUDIT_MASTER.md) (Korean). Work is tracked in the
[issues](https://github.com/younghwan91/portfolio-research/issues) listed below.

<!-- toc -->
- [Where the project stands](#where-the-project-stands)
- [Near term: remaining audit and review fixes](#near-term-remaining-audit-and-review-fixes)
- [Blocked, and what unblocks it](#blocked-and-what-unblocks-it)
- [Architecture direction](#architecture-direction)
- [Not planned](#not-planned)
<!-- /toc -->

## Where the project stands

A static audit and 47 per-file reviews (December 2026) produced 318 distinct findings.
Every Critical and High finding has a fix: #86 fixed the audit's, #88 removed dead code, and #89
fixes the two the reviews added (the PIT leak in scoring tails, and Altman Z on TTM flows). Two
High items were fixed only in part and their remainders stay open in #91 (the search still runs
the test fold when no trial has a finite score) and #95 (full-size forward returns in
`validate`/`report`). #90 made the CI test matrix real
and added a build gate. The code was not run during the audit, so every fix is verified only statically and by CI
on a synthetic store, never end to end on the real data. The published E-plan numbers in the README were
measured before the fixes and are marked **re-measurement pending** until [#100](https://github.com/younghwan91/portfolio-research/issues/100)
re-runs the walk-forward. The vendor feed was cancelled on 2026-09-14, so the local store is frozen at
2026-09-10.

## Near term: remaining audit and review fixes

Open findings are 265 (57 Medium, 208 Low); 22 more are blocked and 11 are `wontfix`.
The ledger assigns every open finding to a fix group that owns a set of files, so that PRs never
overlap. The groups are merged into these issues:

| Priority | Issue | Fix groups | Medium | Low | Waits for |
|---|---|---|---|---|---|
| high | [#92](https://github.com/younghwan91/portfolio-research/issues/92) Research statistics: IC, PBO, selection, regime | G-research | 5 | 15 | — |
| high | [#91](https://github.com/younghwan91/portfolio-research/issues/91) Backtest engine, portfolio weights, walk-forward search | G-portfolio → G-engine → G-optimize | 12 | 33 | — (the Sortino and MDD rows wait for #92) |
| high | [#93](https://github.com/younghwan91/portfolio-research/issues/93) PIT follow-ups in DSL, pipeline and universe | G-after-PIT a, b, c | 10 | 26 | #89; part b also #91, #92 |
| high | [#100](https://github.com/younghwan91/portfolio-research/issues/100) Re-measure published E-plan numbers | — | — | — | #89, #91, #92, #93 (ideally #96) |
| medium | [#94](https://github.com/younghwan91/portfolio-research/issues/94) Data layer: ingest adapters and PIT store | G-ingest, G-store | 9 | 30 | — |
| medium | [#95](https://github.com/younghwan91/portfolio-research/issues/95) CLI, holdings, tear sheet, TUI | G-cli | 5 | 30 | #94, #92 |
| medium | [#96](https://github.com/younghwan91/portfolio-research/issues/96) Factor library definitions vs spec | G-lib-b → G-lib-a | 6 | 29 | — |
| medium | [#97](https://github.com/younghwan91/portfolio-research/issues/97) TAA, shared metrics, legacy VAA | G-taa, G-shared → G-legacy | 9 | 42 | #92 (shared metrics) |
| medium | [#98](https://github.com/younghwan91/portfolio-research/issues/98) Run without an API key: demo, then a free data provider | — | — | — | P2 waits for #94 (PV-4) |
| low | [#99](https://github.com/younghwan91/portfolio-research/issues/99) PyPI release, repo hygiene, CI follow-ups | G-repo | 1 | 3 | — |

The high-priority correctness issues all touch the E-plan's numbers or the official walk-forward
measurement. That is why they come first.

The fix groups run in three waves:

```text
Wave 1 (independent): G-ingest, G-store, G-portfolio, G-research, G-lib-b, G-taa, G-repo
Wave 2:               G-engine (after G-portfolio), G-cli (after G-store, G-research),
                      G-lib-a (after G-lib-b), G-shared (after G-research)
Wave 3:               G-optimize (after G-engine), G-legacy (after G-shared),
                      G-after-PIT a and c (after #89),
                      G-after-PIT b (after #89, G-engine, G-research)
```

Every fix follows the same rules:

- A regression test that fails on the old code.
- Fixes that keep values the same (most performance items) are proven by an equivalence test against the old path.
- Fixes that change numbers are recorded in `CHANGELOG.md` and in the README's re-measurement note.
- The ledger row moves to `fixed (#PR)` when the PR merges, and the PR merges only with CI green.

## Blocked, and what unblocks it

Of the 22 blocked findings, 9 are Medium and 13 are Low; the ledger gives each one's reason.
Each needs one of three things, and code alone provides none of them.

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
- Deleting unreferenced legacy symbols (D-4, D-5).
- A `vaa` dependency extra.

**A sequential walk-forward run.** EN-3 (carry holdings across folds) and CM-4 (Altman Z'' for
non-manufacturers) are design choices that need measured results. They are decided as part of
[#100](https://github.com/younghwan91/portfolio-research/issues/100). That run is
local and memory-heavy (5 to 12 GB RSS per walk-forward), so walk-forwards run one at a time and never on shared CI.

## Architecture direction

**Keyless use and a free data provider**
([#98](https://github.com/younghwan91/portfolio-research/issues/98),
[plan](docs/superpowers/plans/2026-12-06-accessibility-roadmap.md)).
The first step is `opt-factor demo` on a synthetic store, checked by a first-user CI job on three OSes.
The second is a free provider, SEC EDGAR Financial Statement Data Sets for fundamentals, behind the
existing `DataProvider` protocol in `factor/data/provider.py`. [#94](https://github.com/younghwan91/portfolio-research/issues/94)
first updates that protocol to the interface the adapters actually expose (PV-4). Coverage is measured
before any code is written. If the price side misses delisted names, the store is flagged as survivorship-biased
and every report and walk-forward result prints a warning. The free path keeps the list-price cost assumptions.

**PyPI packaging** ([#99](https://github.com/younghwan91/portfolio-research/issues/99)). The package is published as
`portfolio-research` through trusted publishing. The import path `opt_portfolio` and the `opt-factor` CLI stay
the same. The build gate from #90 already installs the wheel and starts every console script.
Making the package-root imports lazy (B-10) is a prerequisite for a lean install.

**Typed configuration.** The coming `refactor/typed-configs-and-schemas` PR adds central typed settings
and environment handling, named constants, strict schemas for config files and I/O schemas.
Several config-validation findings may close by reference when it lands: CLI-16, REG-3, TST-3, PL-15 and UF-7.

**CI hardening follow-ups** ([#99](https://github.com/younghwan91/portfolio-research/issues/99)).
Wider ruff rule families and stricter mypy, one step at a time. A flag is turned on only when CI shows zero violations,
which #90 could not prove without running the tools.

**Performance.** The audit's B-items are estimates from reading the code. Each fix has to be proven
in two ways. First, an equivalence test shows the new path gives the same frames or objective values as
the old one. Second, the peak RSS that `opt-factor optimize` already logs is recorded during the
re-measurement run.

| Item | What it addresses | Issue |
|---|---|---|
| B-5 | Price load: object tickers and four pivots, 6 to 8 GB peak | [#94](https://github.com/younghwan91/portfolio-research/issues/94) |
| B-6 | Engine copies all-ticker return rows per segment | [#91](https://github.com/younghwan91/portfolio-research/issues/91) |
| B-7 | `to_daily` fragments the frame per ticker | [#93](https://github.com/younghwan91/portfolio-research/issues/93) |
| B-8 | Daily `closeunadj` / `volume` panels held during the search | [#93](https://github.com/younghwan91/portfolio-research/issues/93) |
| B-9 | Quarterly tables read with `SELECT *`, all fields pivoted | [#94](https://github.com/younghwan91/portfolio-research/issues/94) |
| B-10 | Package root imports the legacy VAA, yfinance and pyplot | [#97](https://github.com/younghwan91/portfolio-research/issues/97) |
| B-11 | Bayesian search re-evaluates identical parameters | [#91](https://github.com/younghwan91/portfolio-research/issues/91) |
| B-12 | Small Python loops in pipeline, filters, timing, walk-forward, selection | #93, #91, #92 |

B-1 to B-4 are already fixed (#86).

## Not planned

These come from the accessibility plan:

- **Docker images.** `uv` already gives a one-line install.
- **Redistributing vendor data.** The licence forbids it; the demo uses synthetic data only.
- **Relaxing cost assumptions.** Commission stays at list price.
- **A web dashboard server.** A notebook and the GitHub Pages site are enough until there is demand.
