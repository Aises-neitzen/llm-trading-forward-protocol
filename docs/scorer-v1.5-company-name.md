# Scorer v1.5: company-name matching (scope, 2026-12-02)

**Status:** DEPLOYED 2026-12-02 18:14Z (`24bba72`; ADP exclude fix `860e9c9`, 18:27Z; see LOG Bug fixes and the section at the end). **User decisions 2026-12-02:** deploy later tonight (before the 12-03 AM pass); stage E moves to **12-17**, stage F to **12-24** (see `scorer-switchover-rule.md`). User request 2026-12-02 ("scope a v1.5 for matching company name"), after the 12-02 AM audit found two wrong-company items (MSI, V).

## Problem
The news feed tags headlines by ticker, and it regularly tags **other companies that use the same ticker on another exchange**. The scorer passes the model only the ticker ("News headline tagged to ticker MSI …"). Rubric rule 0 already says "if the item is not about the named company itself, label NO_MATERIAL_NEWS, direction 0", but the company is never named, so the model cannot apply it reliably. MS International plc (LSE: MSI) was labelled MA_ANNOUNCEMENT for Motorola Solutions.

## Evidence (all scorer history, 2026-11-24 → 2026-12-02 AM)
192 hourly snapshots of `monitor-data:scores/scores.json`, **425 unique headline items, 58 symbols**. A headline whose title and URL path contain no name or alias of the tagged company: **52 (12%)**.

| Class | ~Count | Examples |
|---|---|---|
| Different company, same ticker elsewhere | ~33 | Schneider Electric → SU (~15; Euronext SU), Eco Atlantic Oil & Gas / Europa Oil & Gas → EOG (7; AIM), Springer Nature / SP Group → SPG (5; Xetra), Amex Gold → AMX (2), Verdera Energy → V (2), MS International → MSI, Nemetschek → NEM, Adelphi Metals → ADP |
| Sector item or a third party's news | ~9 | Australian gas reservation law → SHEL (2), Sharara outage → EQNR, Pathways CCS opposition → SU/COP, Hetero generic → GILD, Fresenius biosimilar → AMGN, SocGen + ICE Clear Credit → ICE |
| **Right company**, named by brand / unit / variant | ~10 | Disneyland (DIS), Threads (META), Old Spice (PG), Silversea (RCL), ICIS (RELX), Innocent (KO), Depo-Provera (PFE), S&P Dow Jones Indices (SPGI ×5), "ExxonMobil" (XOM, one token) |

**Directional wrong-company items: 2.** SP Group "EARNINGS_BEAT +1" on SPG (11-25) and SocGen/ICE Clear "+1" on ICE. Neither reached a name label (headline earnings labels do not drive `aggregate`; ICE never in a pool), so **no past decision effect**. That was the label type, not a safeguard: any other catalyst type would have passed through.

Conclusion: a code-only name filter would drop ~10 correct items (brands, units), and a prompt-only fix still trusts the model. Use both, in layers.

## Design
1. **Name in the prompt (primary fix).** Every item text names the company: `Company: Motorola Solutions, Inc. (ticker MSI, US listing). The news feed tagged this headline to that ticker.` Rule 0 is reworded to refer to that name and to call out same-ticker companies on other exchanges, subsidiaries and brands (a brand or unit of the company counts as the company).
2. **Schema field `about_company` (boolean, required).** Code enforces it: `false` → NO_MATERIAL_NEWS, direction 0, rationale prefixed `[demoted: not about <name>]`. Same pattern as the v1.4 ambiguous-headline demotion (`demote_ambiguous_headline`).
3. **Code fail-safe: a directional headline must name the company.** If a headline is labelled with direction ≠ 0 and neither its title nor its URL path contains the company name or an alias, demote it to NO_MATERIAL_NEWS dir 0 (`[demoted: company name absent]`). Analyst actions are **not** exempt (the SP Group case shows a wrong company can look like any type). On history this removes the 2 wrong directional items and **0** right-company directional items.
4. **Name source.** `monitor/company_names.json` in the repo: ticker → `name` (from SEC `company_tickers.json` titles, cleaned: drop Inc/Corp/plc/ASA/ADR/SE) + `aliases` (brands, units, spelling variants: ExxonMobil, Disneyland/Disney+, S&P Dow Jones Indices, Threads/Instagram/WhatsApp, Silversea/Celebrity, Old Spice, ICIS/LexisNexis/Elsevier, Innocent …). A name added to the watchlist with no entry falls back to the SEC title (fetched with the monitor's existing generic SEC User-Agent) and is listed in the scorer log as `NAME_FROM_SEC_ONLY` so aliases can be added. **Filings are out of scope:** they come from EDGAR by CIK, so they are always the right company.
5. **No change** to `aggregate`, R2, the engine or the routines. `VERSION = "r1-scorer-v1.5"`, `PROMPT_VERSION = "r1-p3 (rubric v5)"`.

## Validation before deploy
- Unit tests: name injection in item text; `about_company=false` demotion; name-absent demotion (title-only match, URL-only match, alias match, one-token variants such as "ExxonMobil", case/diacritics "Itaú"); analyst action without the name is demoted; filings untouched; fallback to SEC title.
- **Offline replay of the 52 name-absent items** through layer 3 (deterministic): expect the 2 directional wrong items demoted and nothing else changed.
- **Live re-label sample on Haiku 5.5** (dry run on the droplet as the monitor user, no publish): the 52 items + ~40 random right-company items with the new prompt. Pass bar: every wrong-company item `about_company=false`; every right-company item `true` (brands included). Cost ~$0.10.
- `s4_replay --r2` over every pass since 11-24 with v1.5 labels substituted where they differ: any decision change classified (expected: none).
- Full test suite (221 today) green; dry run on a copy of the live state; deploy with the usual backup, live == committed sha256, first publish checked.

## Schedule and gates
- Build + validation: ~half a day. **Deploy target: before the 12-03 AM pass (12:00Z)**, i.e. tonight or early tomorrow.
- **S2 restarts with v1.5** (same principle as v1.4: the deployed scorer must show 10 clean trading days on its own). From 12-03, day 10 = **12-16** (12-03, 04, 07, 08, 09, 10, 11, 14, 15, 16), judged after the 12-16 PM pass. Each day the deploy slips moves day 10 by one trading day.
- Stage E (12-16): the switchover rule gates E on S1, S3 and S4 only; the 12-01 re-plan sequenced S2's day 10 (12-15) before E. With v1.5 from 12-03, S2 day 10 falls on E's own date. **User decision needed:** keep E on 12-16 (S2 completes the same day) or move E to 12-17.
- Stage F (12-23) needs all four gates; unaffected if v1.5 is live by 12-09.

## Open questions for the user
1. Deploy tonight (S2 restarts 12-03) or let v1.4 run to 12-15 and ship v1.5 with stage E? (Recommended: tonight. Waiting means S2 is judged on a scorer known to mislabel ~8% of its headlines' company.)
2. Stage E on 12-16 as planned, or 12-17 so S2 day 10 is complete before E?

## Build and validation (2026-12-02, branch `scorer-v1.5`)
- **Code:** `monitor/scorer.py` v1.5 (prompt r1-p3): `Company: <name> (US ticker X).` line on every headline and filing; schema field `about_company` (required), enforced for headlines in `enforce` (false + any type but NO_MATERIAL_NEWS → NO_MATERIAL_NEWS dir 0); read-time per-symbol name check `demote_name_absent` (after the v1.1/v1.4 view, so items stored by v1.4 are covered); `monitor/company_names.json` (61 names, aliases, TGT excludes 'price target'); SEC `company_tickers.json` fallback for uncurated names (weekly cache, failure keeps the old cache); scores.json gains `company_names` {curated, sec, unknown}.
- **Tests:** 244/244 (221 + 23 new: prompt/schema, about_company demotion headline-only, name check incl. analyst actions and macro exemption, 16 name-matching cases, items stored before v1.5, per-symbol check on multi-tagged items, SEC fallback, cache, unknown names).
- **Offline replay (all 425 historic headlines):** of 125 material labels the name check demotes **2**, both other companies (MS International → MSI MA_ANNOUNCEMENT 0; SP Group → SPG EARNINGS_BEAT +1); 0 right-company items demoted.
- **Live prompt check (Haiku 5.5 on the droplet, 91 headlines, $0.032):** other companies with the same ticker **30/30** about_company=false; sector/third-party 7/8 false (ICE/SocGen true, labelled NO_MATERIAL_NEWS); right company 42/53 true. The 11 'false' are third-party subjects (S&P Global Ratings rating another issuer, index changes about the added companies, a partner's release, a roundup URL) and were all NO_MATERIAL_NEWS before the field applied: **no material label lost**. The literal bar 'every right item true' is not met; the substantive bar (no wrong-company material label, no right-company material label lost) is. Side finding: the same headlines re-labelled differently from their stored v1.4 labels in ~14/53 cases (test text lacked publish time and source; also model variance), outside v1.5's scope.
- **Decision replay:** `s4_replay --r2` on 12-02 AM with v1.5-checked scores (only MSI changes): decisions identical to v1.4 (ADP→ACN, NVDA→SPG). Across history the check changes no other name label.
- **Dry run on a copy of the live droplet state (15:58Z):** 61/61 names curated, 0 SEC, 0 unknown; only label difference vs live scores.json: MSI MA_ANNOUNCEMENT 0 → NO_MATERIAL_NEWS 0.
- **Deploy plan:** after the 12-02 PM pass (so today's PM runs on v1.4), merge to main, back up, install, live == committed, first publish checked; 12-03 AM is the first pass on v1.5 and S2 day 1.
- **Deployed 2026-12-02 18:14Z** after the PM pass: backup of the replaced version on the server, live == committed (scorer.py `33187597…`, names `23e33cf1…`); first publish monitor-data `86d2278e`: r1-scorer-v1.5, 61/0/0, MSI NO_MATERIAL_NEWS. **Gap found the same evening:** 'Jefferies Upgrades Groupe ADP to Buy' (Aéroports de Paris) carried ADP's +1 label (labelled by v1.4); the bare alias 'adp' passed the name check, and the offline replay above counted it as naming the company. Fixed with an ADP exclude list (`860e9c9`, live 18:27Z, names `aebf5aaf…`). Lesson: a short alias that another listed company shares defeats layer 3; layer 2 (`about_company`) is the guard for such items from v1.5 on.
