# Book A → book B cutover: pre-committed criteria (APPROVED 2026-11-13)

**Status:** approved by the user on 2026-11-13, as written. These criteria are now frozen for the window. They may only be changed by an explicit, dated user decision that is recorded here *before* the verdict.

**Timeline re-plan (user decision 2026-12-01, recorded before any verdict):** go-live moves from 2027-01-01 to **2027-02-01**, so the scorer switch and the O6 extension get proper testing without a holiday-week rush. Trigger: the 12-01 PM audit found a decision-changing scorer error (MMM, ambiguous +1 headline; user: 12-01 is not S2-clean), fixed by scorer v1.4, which must show 10 clean trading days on its own. Dates: S2 window 12-02 → 12-15; stage E 12-16; stage F 12-23 (12-23 → 12-31 is a run-in: logged, not judged); O6 extension 2027-01-04 → 01-08 PM, judged on those passes alone; **cutover verdict Mon 2027-01-11**, before that day's 12:00 UTC pass; go-live gates judged after the Fri 2027-01-29 PM pass (final 20 passes on settled inputs; primary-book alpha and max drawdown since 11-16); **go-live Mon 2027-02-01**. If a stage slips, the later dates slip with it and the user is told. Both paper books keep running until go-live. Everything else in this file is unchanged.
**Re-plan 2026-12-02 (user decision: "Later tonight is ok and reset the stage e date"):** scorer v1.5 (company-name matching) deploys tonight, before the 12-03 AM pass, so the S2 window restarts: **12-03 → 12-16** (10 trading days, day 10 judged after the 12-16 PM pass). **Stage E moves to 12-17** so S2 is complete before E. **Stage F follows the rule (5 trading days after E): 12-24** (an early-close day: F's first pass is the 12-24 AM research; PM is CLOSED). Run-in to 12-31, the O6 extension 2027-01-04 → 01-08, the verdict 2027-01-11 and go-live 2027-02-01 are unchanged.

## Window
- **Passes:** Mon 11-16 research → Fri 12-04 PM. That is 14 trading days, because 11-26 is a market holiday and 11-27 is an early close.
- **Per book:** about 42 scheduled passes (research, entry and PM on each trading day).
- **Verdict:** Mon 12-07, before that day's 12:00 UTC pass.
- **Rule changes during the window:**
  - Bug fixes are allowed, and each one is logged with the date and pass it took effect.
  - Rule changes that would alter decisions are frozen in both books. Book A has no code, so a book A fix means a prompt edit, logged the same way.

## Why the criteria are mostly operational, not performance
- Both books start from the same seed and follow the same rubric (v5, news-health v2).
- In a correct world they make the same decisions. Every place they differ is therefore a finding (an error in A, an error in B, or a legitimate difference in news judgment), not a "strategy" result.
- Three weeks of P&L is noise: chapter 1 showed alpha swinging ±1.5pp inside a week. So P&L is a guard rail here, not the test.

## Gate O: book B operations (every item must hold)
| # | Criterion | Measured by |
|---|---|---|
| O1 | Every scheduled pass leaves exactly one commit on `ledger-data` (inputs, plan or history). Platform-caused misses (scheduler outage, routine never fired) are tolerated up to **3**, if the watchdog alerted and the next pass ran cleanly. Counting note (added 2026-11-18 with change #5, per the user's 11-13 instruction; the gate itself is unchanged): a pass on a market-closed slot (11-26, and the 11-27 PM after the early close) that commits its `llmv2-CLOSED-*` note is an **expected no-trade**, neither a miss nor a counted pass. | Watchdog log + `ledger-data` history |
| O2 | **Zero engine-caused FAILURE exits.** Correct fail-safe STOPs on bad data (inline scan, stale checkout, missing plan) are fine: they are logged, not counted. | `reports/llmv2-FAILURE-*` and their causes |
| O3 | **100% determinism:** every audited pass re-runs locally from its committed inputs to the same decision. | My per-pass audit |
| O4 | **Zero manual corrections** to `ledger-data` (no hand edits, no re-seeds, no reverts). | Git history |
| O5 | **Input fidelity:** no audited pass has a mistyped, fabricated or missing input that changed a decision. Earnings spot-checks (at least 3 per day) match Robinhood exactly. | Per-pass audit |
| O6 | **News:** at least 95% of in-window earnings on held names and challengers are caught (the 11-09 go-live gate, checked against Finnhub/Robinhood). Zero trades on mis-scored earnings or catalyst-free names. At most 1 false DEGRADED pass after news-health v2. | Per-pass audit |
| O7 | Every pass ran on `HEAD == origin/main` (the stale-checkout guard never failed silently). | Each run's log |

## Gate D: divergence between the books (every item must hold)
| # | Criterion |
|---|---|
| D1 | **Every** difference in decisions between A and B (a swap, trim, funding or DCA in one book and not the other) is classified in the audit as an A error, a B error or a legitimate news-judgment difference. **No unexplained divergences.** |
| D2 | **No unfixed B errors** at the verdict. |
| D3 | B's audited rule violations are **≤** A's over the window. B's target is zero. |

## Guard rail (does not decide cutover by itself)
- If book B's alpha vs SPY trails book A's by more than **2.0pp** at 12-04 PM, hold the cutover until the gap is explained.
- Because both books follow the same rules, a gap that size almost certainly comes from a divergence that D1 should already have classified.

## Outcomes
- **All of O and D pass:** cut over on 12-07.
  - Disable book A's two routines and archive their prompts with `git mv`.
  - Book B continues as the only book.
  - The dashboard switches to book B as the primary series.
- **Any O or D fails:** fix it, then extend the window **once** by 5 trading days (to 12-11 PM, verdict 12-14), judged on the extension alone.
  - A second failure means no cutover: book A stays primary, and go-live on 2027-01-01 is re-planned.

## Interaction with the go-live gates (approved 11-09; judged 12-31, moved to ~2027-01-29 by the 2026-12-01 re-plan)
- "No uncaught bad runs or manual corrections in the final 20 passes" would apply to book B after cutover. 12-07 → 12-31 is about 16 trading days, roughly 48 passes, so 20 is reachable even with the one-week extension.
- **Restated (user decision 2026-11-13):** "book A alpha since 11-16 at least flat" now reads "**the primary book's** alpha since 11-16 at least flat". After cutover the primary book is B; with no cutover it stays A.
- **Added (user decision 2026-11-22):** "**the primary book's max drawdown since 11-16 is no worse than SPY's** over the same period". This sits alongside the alpha gate, which is unchanged. The build's premise is now risk-adjusted: beat SPY on Sharpe and max drawdown over a full cycle. See `regime-filter-and-benchmark.md`.
- Unchanged: the execution, kill switch, loss limit, order size, position cap and wash-sale items. They are scoped in late December.

## Droplet work during the window
The scorer must not change book B's inputs mid-window, or it breaks the comparison. **Shadow mode approved by the user 2026-11-13.**
- **User decision 2026-11-15:** the scorer model is **Claude Haiku 5.5** (`claude-haiku-5-5`), with a **$10/month** budget. The cap is enforced in two places: a spend limit in the Anthropic console, and a guard in the scorer itself. The scorer stops calling the API once its own month-to-date estimate reaches the cap, and marks the items it skipped NEWS_UNAVAILABLE.
- **A local classifier is PROPOSED** as a later fallback or successor, trained on the audited Haiku labels: see `local-classifier-fallback.md`. R1 has to keep every label together with its source text from day one.
- **User decision 2026-11-15:** headlines **are** scored, filtered (held and candidate names only, rule-based dedupe and recap filter, at most about 400 items a day). Switchover is **staged and gated**. Both are specified in `scorer-switchover-rule.md`.
1. **Scorer in shadow mode from ~11-23.** It writes a per-name coverage and scores file to `monitor-data`, but the engine does **not** read it until after cutover.
2. **Compare it with the routines.** The audit compares the scorer's labels with both books' Stage 2. This also gives the measurement for O6 and the go-live 95% gate for free.
3. **Switch the engine over after cutover**, per `scorer-switchover-rule.md`:
   - The switch window is 12-08 → 12-15, and only after gates S1–S4 hold.
   - Earnings switch first; filings and headlines switch 5 trading days later.
   - If the scores file is stale, or the budget guard has tripped, a pass falls back to the routine's Stage 2.
   - Any decision-changing scorer error rolls that layer back.
   - If the gates are not met by 12-15, the switch waits until after go-live.

## Droplet development backlog (separate from cutover)
| # | Item | Needs |
|---|---|---|
| R1 | **Scorer:** earnings detected in code (Finnhub detects, Robinhood confirms; foreign ADRs are "reported" only, never use Finnhub EPS); 8-K/6-K classification by **Haiku 5.5** (decided 11-15; $10/month cap) through the installed Anthropic API key; a per-name coverage and scores file on `monitor-data`; every label kept with its source text, for the local classifier; filtered headline scoring (decided 11-15, `scorer-switchover-rule.md`). | All user decisions made 11-15; ready to build for ~11-23 |
| R2 | **Engine reads the scores file,** with a heartbeat-stale fallback to the routine's own Stage 2. The routine prompt shrinks (fewer web searches, lower credits). Two stage flags (earnings, then filings and headlines) and the S4 replay option, per `scorer-switchover-rule.md`. | After R1 has run in shadow and cutover has happened; the switch window is 12-08 → 12-15 |
| R3 | **Watchlist auto-sync.** The monitor watchlist is a static 27 names, while the books turn over. Sync it each pass from `ledger-data` (holdings and pool), seeding per symbol (the v1.3 lesson) and checking FOREIGN_FILED for any new non-US name. | Before the watchlist goes stale; best done with R1 |
| R4 | **Earnings-catch reconciliation:** a daily job on the droplet that compares in-window earnings (Finnhub calendar + Robinhood) with what each book scored, producing the O6 / go-live 95% number. | Part of R1 shadow mode |
| R5 | **Book A blind spot:** the watchdog can't see book A, because book A writes only to Drive. Accept this until cutover, or have book A also commit a pass marker to the repo (a book A prompt change). | **DECIDED 2026-11-15: accept it until cutover**, with two safeguards that don't touch book A: (1) each audit first checks for exactly one book A run file per pass in its window, and logs any miss, late fire or duplicate as an operational finding, not a D1 divergence; (2) book A missed/late/duplicate counts are tracked in the audit-log scorecard as information only, not as a gate. See `audits/chapter-2/LOG.md`. Moot after cutover. |
| R6 | **Parked:** up to 4 decision passes a day after R2 (user, 11-09). Not to be built until credit use after R2 has been measured; pair it with a minimum-hold rule. | Later |

Known source gaps that R1 must design around:
- The EDGAR latest-filings page is unreachable from the droplet; the per-company feeds work.
- Alpaca news had no PBR headline for its 11-10 results.
- Petrobras filed no 6-K the next morning.
