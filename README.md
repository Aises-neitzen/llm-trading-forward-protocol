# llm-trading-forward-protocol

Code and specifications accompanying the working paper

> Sayid Lebongwo (2026). *Judge the Process Before the Profit: A Pre-Registered, Forward-Only Protocol for Evaluating LLM Trading Systems.* Working paper, version 1.2 (methodology). SSRN abstract 7778498, posted December 2026: [papers.ssrn.com/sol3/papers.cfm?abstract_id=7778498](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7778498). Free to read. Results will appear in a separate paper after the pre-registered verdict (2027-01-11).

The paper describes a paper-trading system in which a large language model only *reads* (filings, headlines, earnings) and deterministic code makes every decision, evaluated forward-only against pre-registered gates. This repository holds the decision engine, the news scorer, the audit and replay tools, the gate specifications, and test fixtures built from two real passes.

**Paper trading only. Nothing here is investment advice, and nothing in this code can place an order.**

## Layout

| Path | What it is | Paper section |
|---|---|---|
| `engine/` | Book B's decision engine: quant screen, rubric-v5 news rules, turnover, sizing, execution, hash-chained ledger, regime shadow, scorer input (R2) | 3.2, 3.5 |
| `engine/config.py` | Every rule constant in one place | 3.2 |
| `monitor/scorer.py` | The R1 news scorer (labels filings and headlines with an LLM; company-name check, v1.5) | 3.4, 7.4 |
| `monitor/company_names.json` | Curated company names and aliases for the name check | 7.4 |
| `monitor/r4.py` | Earnings-catch reconciliation (gate O6 / S1 evidence) | 5.1, 5.3 |
| `routines/` | The two prompts Book B's LLM sessions run (data gathering and labelling only) | 3.3 |
| `scripts/audit_pass.py` | Re-runs a committed pass from its inputs and compares the result | 4 |
| `scripts/s4_replay.py` | Counterfactual replay with the scorer's labels (gate S4) | 5.3 |
| `scripts/seed_ledger.py` | Seeds the ledger from the Chapter 1 holdings | 3 |
| `docs/` | The pre-registered criteria (book adoption, scorer switchover) with their dated amendments, and the scorer v1.5 scope and validation | 5, 7.4 |
| `tests/` | Unit and end-to-end tests; `tests/data/` holds the input bundles of the 2026-11-12 PM and 2026-11-27 AM passes | — |

## Running the tests

Python 3.11+.

```
pip install pytest
python -m pytest -q
```

The scorer tests import `monitor/scorer.py`, which needs the `anthropic` package (`monitor/requirements-scorer.txt`) only when it actually calls the API; the tests do not.

## What is not here, and what was changed

- **Not included:** the always-on watcher and watchdog (infrastructure-specific), Book A's prompts, the live ledger, the audit log, and the private repository's history. The audit log and divergence log will be published with the results paper after the pre-registered verdict (2027-01-11).
- **Redacted:** brokerage scan and instrument identifiers in the fixtures were replaced with deterministic placeholders (`00000000-0000-4000-8000-…`), and file-storage identifiers with `<drive-file-id>`. Because the ledger is hash-chained, the 2026-11-27 AM fixture's state checksum and the hashes that quote it were re-sealed after redaction; decisions are unchanged.
- **Wording:** in `docs/`, "the user" means the author, who made and dated every decision recorded there.
- **Branch names** (`ledger-data`, `monitor-data`) refer to branches of the private repository where pass bundles and scorer output are committed; the scripts expect that layout.

## Changes since the initial release

The code as first released with the paper is commit `801e226`.

- **2026-12-08, swap margin at the exact threshold (`engine/decide.py`).** The rule is that a challenger must beat a holding by *more than* 0.15 (0.30 if its news is negative). The code compared raw floating-point numbers, so some exact ties passed (0.15 stored as 0.15000000000000002). The margin is now rounded to 9 decimals before the comparison, with two new tests. The slip was found in a counterfactual replay during the routine audit. No live decision was affected: every Book B pass from 2026-11-16 to 2026-12-08 was replayed with the old and the fixed engine, with the same result. The rule itself is unchanged.

Other engine changes made since the release are not included here.

## Licence

MIT. See `LICENSE`.
