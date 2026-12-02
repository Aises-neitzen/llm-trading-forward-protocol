"""CLI: python -m engine {research|entry|full} --bundle DIR [--root REPO_ROOT]
     python -m engine market-check --for {research|entry|full} --bundle DIR [--root REPO_ROOT]

Exit 0 = success (market-check: market open), 2 = PassFailure (failure note written, books unchanged),
3 = MARKET CLOSED (change #5: closed note reports/llmv2-CLOSED-<name>.md written, books unchanged,
expected no-trade). Every session checks the NYSE calendar first; entry and full also check the
quotes' last-trade times (quote_times.json).
Files (relative to --root): ledger/state.json, ledger/history/, ledger/plans/, ledger/screen.json,
universe/sectors.json, reports/<pass_id>.md
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import ledger as L, market as M, pipeline as P, report as R

# Which calendar rule a session follows. prepare runs in AM research and PM full passes alike, so it
# only stops on a full closure; the PM's early-close stop comes from market-check and from `full`.
KIND = {"prepare": "research", "research": "research", "entry-worklist": "entry", "entry": "entry",
        "full": "full"}


def _dump(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, sort_keys=True, default=sorted)


def _refuse_duplicate(session, pass_id, state):
    """Duplicate-pass guard (added 2026-11-15). Pass ids sort in time order (YYYY-MM-DD-AM < YYYY-MM-DD-PM).
    A pass that changes the books (entry, full), or makes the plan for one (research, entry-worklist), stops
    when the ledger already holds this pass or a later one: a duplicate or late scheduler fire must never
    re-apply trades. A failed attempt never writes the ledger, so a retry after a failure still runs.
    The seed state (prev_sha256 None) was written from book A's pass, not by the engine, so its own pass id
    may still be replayed for verification."""
    if session == "prepare" or state.get("prev_sha256") is None:
        return
    if state["pass_id"] >= pass_id:
        raise P.PassFailure(f"duplicate pass: the ledger already holds {state['pass_id']} "
                            f"(sha {state['sha256'][:12]}), so {session} for {pass_id} would re-apply it")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="engine")
    ap.add_argument("session", choices=("prepare", "entry-worklist", "research", "entry", "full", "market-check"))
    ap.add_argument("--for", dest="kind", choices=("research", "entry", "full"),
                    help="market-check only: the pass the routine is about to run")
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--root", default=".")
    ap.add_argument("--replay-scorer-stages", default=None, metavar="E,F",
                    help="REPLAY ONLY (S4 dry runs, never a routine): force the R2 scorer stages, e.g. E,F or "
                         "'none', in place of the dated flags in config")
    a = ap.parse_args(argv)
    forced = None
    if a.replay_scorer_stages is not None:
        forced = tuple(x.strip().upper() for x in a.replay_scorer_stages.split(",")
                       if x.strip() and x.strip().lower() != "none")
        if not set(forced) <= {"E", "F"}:
            ap.error("--replay-scorer-stages takes E, F, E,F or none")
    root = a.root
    paths = dict(state=os.path.join(root, "ledger", "state.json"), hist=os.path.join(root, "ledger", "history"),
                 plans=os.path.join(root, "ledger", "plans"), screen=os.path.join(root, "ledger", "screen.json"),
                 sectors=os.path.join(root, "universe", "sectors.json"), reports=os.path.join(root, "reports"))
    meta = json.load(open(os.path.join(a.bundle, "meta.json"), encoding="utf-8"))
    day = meta["now"][:10]
    if a.session == "market-check" and not a.kind:
        ap.error("market-check needs --for research|entry|full")
    kind = a.kind if a.session == "market-check" else KIND[a.session]
    pass_id = f"{day}-{'PM' if kind == 'full' else 'AM'}"
    label = {"research": "plan", "entry": "run", "full": "run"}.get(a.session, a.session)
    try:
        state = L.load(paths["state"])
        is_open, why = M.status(meta["now"], kind)
        if not is_open:
            raise M.MarketClosed(why)
        if a.session == "market-check":
            print(f"OPEN {why}")
            return 0
        _refuse_duplicate(a.session, pass_id, state)
        if a.session == "prepare":
            work = P.prepare(a.bundle, state)
            known = json.load(open(paths["sectors"], encoding="utf-8")) if os.path.exists(paths["sectors"]) else {}
            work["sectors_needed"] = [s for s in work["sectors_needed"] if s not in known]
            _dump(os.path.join(a.bundle, "worklist.json"), work)
            print(json.dumps(work, indent=1))
            return 0
        if a.session == "entry-worklist":
            pf = os.path.join(paths["plans"], f"{day}-AM.json")
            if not os.path.exists(pf):
                raise P.PassFailure(f"no plan for {day}: the AM research pass did not complete")
            plan = json.load(open(pf, encoding="utf-8"))
            if plan["base_sha"] != state["sha256"]:
                raise P.PassFailure("ledger changed since the plan was made (plan base_sha != ledger sha256)")
            need = set(state["books"]["real"]["positions"]) | set(state["books"]["shadow"]["positions"]) | {"SPY"}
            for k in ("plan_real", "plan_shadow"):
                need |= {s for s, act in plan[k]["actions"].items() if act == "TURNOVER-IN"}
            work = {"quotes_for_execution": sorted(need)}
            _dump(os.path.join(a.bundle, "worklist.json"), work)
            print(json.dumps(work, indent=1))
            return 0
        if a.session in ("research", "full"):
            b = P.load_bundle(a.bundle)
            sectors = json.load(open(paths["sectors"], encoding="utf-8")) if os.path.exists(paths["sectors"]) else {}
            prior_q = json.load(open(paths["screen"], encoding="utf-8")) if os.path.exists(paths["screen"]) else None
            plan = P.research(b, state, sectors, prior_q, P.locks_for(state, day), forced)
            sectors.update(b["sectors"])
            _dump(paths["sectors"], sectors)
            _dump(paths["screen"], {s: v["quality"] for s, v in plan["quant"].items()})
        if a.session == "research":
            _dump(os.path.join(paths["plans"], f"{day}-AM.json"), plan)
            md = R.plan_md(plan, "PLAN ONLY (AM research) — execution at the open by AM Entry")
        else:
            if a.session == "entry":
                pf = os.path.join(paths["plans"], f"{day}-AM.json")
                if not os.path.exists(pf):
                    raise P.PassFailure(f"no plan for {day}")
                plan = json.load(open(pf, encoding="utf-8"))
            quotes = json.load(open(os.path.join(a.bundle, "quotes.json"), encoding="utf-8"))
            qt = os.path.join(a.bundle, "quote_times.json")
            qtimes = json.load(open(qt, encoding="utf-8")) if os.path.exists(qt) else None
            new, res = P.execute(plan, state, quotes, pass_id, qtimes)
            digest = L.save(paths["state"], new, paths["hist"])
            new["sha256"] = digest
            md = R.run_md(plan, state, new, res, quotes, "AM Entry" if a.session == "entry" else "PM full pass")
        out = os.path.join(paths["reports"], f"llmv2-{label}-{pass_id}.md")
        os.makedirs(paths["reports"], exist_ok=True)
        open(out, "w", encoding="utf-8").write(md)
        print(f"OK {a.session} {pass_id} -> {out}")
        return 0
    except M.MarketClosed as e:
        # Not a failure: the market is shut for this pass. Ledger untouched; the routine commits this note.
        name = M.closed_name(day, kind)
        out = os.path.join(paths["reports"], f"llmv2-CLOSED-{name}.md")
        os.makedirs(paths["reports"], exist_ok=True)
        open(out, "w", encoding="utf-8").write(
            M.closed_note(name, str(e), state.get("sha256") if "state" in locals() else None))
        print(f"MARKET CLOSED {name}: {e} -> {out}")
        return 3
    except (P.PassFailure, M.CalendarExpired, ValueError, KeyError, AssertionError) as e:
        # Any input or invariant problem stops the pass before the ledger is written.
        out = os.path.join(paths["reports"], f"llmv2-FAILURE-{pass_id}.md")
        os.makedirs(paths["reports"], exist_ok=True)
        open(out, "w", encoding="utf-8").write(
            f"# LLM Portfolio — FAILURE — {pass_id}\n\nStopped: {e}\n\nBoth books unchanged from ledger "
            f"`{state['sha256'][:16] if 'state' in locals() else '?'}`. No trades.\n")
        print(f"FAILURE {pass_id}: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
