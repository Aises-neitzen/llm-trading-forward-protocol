# R1 scorer: headline scope and the switchover rule (APPROVED 2026-11-15)

**Status:** approved by the user on 2026-11-15, as written. Both choices were the recommended options.

These rules are frozen once shadow data starts (~11-23). After that they change only by an explicit, dated user decision, recorded here **before** the switch is judged.

Already decided the same day: the model is Haiku 5.5 (`claude-haiku-5-5`), with a $10/month cap (see `cutover-criteria.md`). A local classifier is proposed for later (see `local-classifier-fallback.md`).

## 1. Headline scoring: YES, filtered
- **Names covered:** only the books' held and candidate names, taken from R3's synced watchlist (about 27–40 names). No market-wide feed.
- **Filtered by rules before Haiku sees anything:**
  - exact and near-duplicate headlines, matched across sources by normalized title and a ±24h window;
  - price-move recaps ("shares rise/fall X%", "stock moves"), listicles and opinion columns;
  - anything older than the pass window.
- **Labels:** the same labels as rubric v5 Stage 2.
  - A macro- or sector-only headline gets **MACRO_SECTOR_ONLY**, direction 0. This is the chapter-1 PBR→VLO error class, so it gets its own audit check.
  - Every label keeps its source text, URL, source, model ID and prompt version, so the local classifier can train on it later.
- **Limits:**
  - At most about **400 headline items a day**. Anything beyond that is marked HEADLINES_TRUNCATED, never silently dropped.
  - Headlines and filings together stay under the **$10/month** cap and its month-to-date guard.
  - Expected spend for headlines is about $1–2/month at Haiku 5.5 list price.

## 2. Switchover rule: staged and gated
"Switchover" means book B's engine reads the scorer's scores file in place of the routine's own Stage 2.

### When
- **Re-planned 2026-12-01 (user decision; see `cutover-criteria.md`):** scorer v1.4 S2 window 12-02 → 12-15, **stage E 12-16, stage F 12-23**, go-live 2027-02-01. The original dates below are kept for the record.
- **Re-plan 2026-12-02 (user decision: "Later tonight is ok and reset the stage e date"):** scorer v1.5 (company-name matching) deploys tonight, before the 12-03 AM pass, so the S2 window restarts: **12-03 → 12-16** (10 trading days, day 10 judged after the 12-16 PM pass). **Stage E moves to 12-17** so S2 is complete before E. **Stage F follows the rule (5 trading days after E): 12-24** (an early-close day: F's first pass is the 12-24 AM research; PM is CLOSED). Run-in to 12-31, the O6 extension 2027-01-04 → 01-08, the verdict 2027-01-11 and go-live 2027-02-01 are unchanged.
- **Not before the cutover verdict** (12-07, or 12-14 if the window is extended).
- **The switch window is 12-08 → 12-15.** The 12-31 go-live gate judges the final 20 passes, and those must run on settled inputs.
- If the gates are not met by 12-15, the switch **waits until after go-live** (around mid-January), judged the same way.

### Gates (every one must hold)
They are measured on shadow data from the start of shadow mode (~11-23) to the switch: at least **10 trading days**, all audited.

| # | Gate |
|---|---|
| S1 | **Earnings catch:** at least 95% of in-window earnings on held and candidate names (from R4's reconciliation), and **at least** book B routine's own catch rate over the same passes. |
| S2 | **Label accuracy:** on audited items, the scorer's direction accuracy is **at least** that of book B's routine Stage 2 on the same items. **Zero** decision-changing scorer errors in the last 10 trading days. A decision-changing error is a wrong label that would have changed a swap, trim, funding or DCA decision. |
| S3 | **Operations:** the scores file was fresh before at least **98%** of passes ("fresh" means the heartbeat is inside the staleness limit the engine will enforce, fixed when R2 is built), and spend stayed under the cap with no guard trips. |
| S4 | **Counterfactual replay:** the engine re-runs the shadow window's committed bundles with the scorer's labels in place of Stage 2. Every decision that changes is classified, in the D1 style, and **none** comes from a scorer error. |

### Stages
1. **Stage E (earnings):** this layer is detected in code. It switches first, as soon as S1, S3 and S4 hold for earnings.
2. **Stage F (filings and headlines):** switches **one week later** (5 trading days), and only if all four gates still hold over the extended data.
- Each stage is a **dated config flag in the engine**: off by default, logged in `audits/chapter-2/LOG.md` (or its successor) together with the pass it took effect.

### Fallback and rollback
- **Per-pass fallback:**
  - If the scores file is stale, missing or malformed, or the budget guard has tripped, that pass uses the routine's own Stage 2.
  - The pass records `scorer: FALLBACK (<reason>)`.
  - This is automatic and is not counted as an error.
- **Rollback:**
  - Any decision-changing scorer error after the switch flips **that layer's** flag back to the routine Stage 2 at once.
  - The error is logged and fixed. The layer then requalifies on its gates over **5 trading days** before switching again.
- **Two rollbacks** of the same layer before go-live mean it stays on the routine until after go-live.

## 3. News health after the switch (USER DECISION 2026-11-27)
Recorded before any switch is judged, per the freeze rule at the top.
- **Decision:** once Stage F is on, the engine takes news health **per name from the scorer's coverage**, not from the routine's market-wide web-search canary. A name whose feeds were healthy and whose coverage started on or before the window start keeps its scorer label (NO_MATERIAL_NEWS included). A name without verified coverage is NEWS_UNAVAILABLE (the scorer already writes this).
- **The routine canary** applies only on a FALLBACK pass, where the routine's own Stage 2 is used.
- **Unchanged:** the >50% NEWS_UNAVAILABLE freeze, the confidence caps and every other `normalize` rule.
- **Why:** on 2026-11-27 AM both books went DEGRADED on a stale canary (newest 11-18) while real in-window news existed (NVDA ASEAN shipment halt 11-26, DIS FCC injunction 11-25), and the scorer had both. Swapping labels alone would still freeze (S4 replay: 15/26 NEWS_UNAVAILABLE → frozen); with the layer OK the scorer's labels swap NVDA out / DIS in. The user counted that pass as a false DEGRADED (O6, now at its limit). Removing the web-search dependency was R1's original purpose (open item 2, 11-16).
- **Effect on the gates:** S4 replays run the real R2 rule with `s4_replay.py --r2` (built 2026-11-28; `--layer-ok` was the approximation before it).
- **Two refinements (USER DECISIONS 2026-11-28, made while building R2, before any switch is judged):**
  1. **A pool name absent from the scores file** (not on the scorer's watchlist at all) keeps the routine's own Stage 2 label, judged on the routine canary: a per-name FALLBACK, listed in the report. Why: on 11-24 PM a watchlist gap left MSI, SPG, APP and PG uncovered; as NEWS_UNAVAILABLE, MSI and SPG became quant-only challengers (+0.192 vs the 0.15 bar) and replaced NVDA and ADP, where book B's own NO_MATERIAL_NEWS cannot challenge. A name the scorer covers but whose coverage is not verified for the window is still NEWS_UNAVAILABLE, as above.
  2. **Unhealthy feeds** (`feeds.ok` false in the scores file) make the whole pass FALLBACK, like a stale file. Why: the scorer then writes NEWS_UNAVAILABLE for every name, and a Stage F pass would freeze on a scorer outage, the same failure as the 11-27 AM false DEGRADED.

## What R1/R2 have to provide for this
- **R1:** the shadow scores file, the headline pipeline above, a full label log, and the R4 reconciliation.
- **R2:** the engine reads the scores file behind the two stage flags, has the fallback path, takes news health from scorer coverage (§3), and records which source was used in each pass's report.
- **The replay tool for S4:** an engine option that swaps the Stage 2 inputs for scorer labels on a committed bundle. Its output is a dry run only and is never committed to `ledger-data`.
