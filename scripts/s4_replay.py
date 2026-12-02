"""S4 replay tool: re-run book B's committed passes with the R1 scorer's labels in place of Stage 2. Dry run.

Usage:
  python scripts/s4_replay.py                              # every news pass from the scorer's start to the newest
  python scripts/s4_replay.py --from 2026-11-24-PM --to 2026-11-25-PM --layers news,earnings
Options: --layers news|earnings|news,earnings (default both), --layer-ok (also force news_layer OK: an
         extra counterfactual, not part of gate S4), --r2 (the real R2 rule instead of substitution: the
         scores.json goes into the bundle as is and the engine runs with --replay-scorer-stages, news -> F,
         earnings -> E, so freshness, FALLBACK and per-name scorer-coverage health all apply; needs an
         engine with R2), --engine-root DIR (run the engine from another checkout,
         e.g. a worktree of an older commit; default this repo), --ref / --scores-ref, --no-fetch, --keep,
         --json FILE

For each pass (proposals/scorer-switchover-rule.md, gate S4):
  1. The ledger as it stood before the pass commit and the pass's committed inputs (same as audit_pass.py).
  2. The scores.json committed on monitor-data at or before the bundle time (`meta.json` now).
  3. Substitution, by layer:
     news      news.json labels -> scores names[SYM].label for every covered name (others keep book B's)
     earnings  earnings.json -> the scorer's earnings detections: an in-window detection becomes the row
               (report date, am/pm timing; a home-listing detection has no usable figures, so its actual
               is left empty and the engine scores NEWS_UNAVAILABLE per 2.1(c)); a covered name with an
               in-window Robinhood row but no detection loses the row (the scorer missed that print)
  4. The engine runs the same session (AM research, PM full); an AM research is followed by its AM Entry
     on the replayed plan, with the committed entry inputs.
  5. Every decision that differs from the committed pass is listed: plan actions (real, shadow, ETF),
     and after a book-changing session, each book's positions (shares), cash and funding queue.
     tier_units differences are listed as information (they only size TURNOVER-IN buys and $0 targets).
Classifying each change (D1 style: scorer error or not) stays with the auditor.
It never writes to any branch; scratch copies go to a temp directory (removed unless --keep).
Exit 0 = ran (changes or not); 1 = a replay errored; 2 = usage.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import audit_pass as AP  # noqa: E402

_spec = importlib.util.spec_from_file_location("r4", os.path.join(ROOT, "monitor", "r4.py"))
R4 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(R4)

PASS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-(AM|PM)$")
LABEL_KEYS = ("catalyst_type", "direction", "tier", "conflicting", "ambiguous", "same_report", "source",
              "event_date", "rationale")


# ---- substitution -----------------------------------------------------------------------------------
def swap_news(news, names):
    """Replace book B's labels with the scorer's for covered names. Returns (news, diffs)."""
    out = json.loads(json.dumps(news))
    diffs = []
    for sym, lab in list(out.get("labels", {}).items()):
        s = (names.get(sym) or {}).get("label")
        if not s:
            continue
        new = {k: s.get(k, lab.get(k)) for k in set(LABEL_KEYS) | set(lab)}
        if (lab.get("catalyst_type"), int(lab.get("direction", 0))) != (new.get("catalyst_type"), int(new.get("direction", 0))):
            diffs.append(f"{sym}: {lab.get('catalyst_type')} {int(lab.get('direction', 0)):+d} -> "
                         f"{new.get('catalyst_type')} {int(new.get('direction', 0)):+d} (tier {new.get('tier')})")
        out["labels"][sym] = new
    return out, diffs


def swap_earnings(earn, names, now):
    """Replace book B's Robinhood rows with the scorer's detections for covered names. Returns (earn, diffs)."""
    t = R4.utc(now)
    out = json.loads(json.dumps(earn))
    diffs = []
    for sym in sorted(set(out) | {s for s in names if (names[s] or {}).get("earnings")}):
        if sym not in names:
            continue                                            # not covered: R2 falls back to the routine
        rh = out.get(sym)
        rh_in = bool(rh and rh.get("report_date") and R4.in_window(rh["report_date"], t)
                     and R4.released(rh["report_date"], rh.get("timing"), t))
        det = [d for d in (names[sym] or {}).get("earnings") or []
               if d.get("report_date") and R4.in_window(d["report_date"], t) and R4.released(d["report_date"], d.get("hour"), t)]
        if det:
            d = sorted(det, key=lambda x: x["report_date"])[-1]
            home = bool(d.get("finnhub_symbol"))
            row = {"report_date": d["report_date"], "timing": "am" if (d.get("hour") or "").lower() in ("bmo", "am") else "pm",
                   "eps_actual": None if home else d.get("eps_actual"), "eps_estimate": d.get("eps_estimate"),
                   "verified": False}
            if sym in out or rh_in:
                diffs.append(f"{sym}: earnings row -> scorer detection {d['report_date']} {row['timing']}"
                             + (" (home listing: no figures)" if home else f" act {row['eps_actual']} est {row['eps_estimate']}"))
            out[sym] = row
        elif rh_in:
            diffs.append(f"{sym}: in-window Robinhood report {rh['report_date']} dropped (no scorer detection)")
            del out[sym]
    return out, diffs


# ---- comparison -------------------------------------------------------------------------------------
def plan_changes(committed, replay):
    ch, info = [], []
    for key in ("plan_real", "plan_shadow"):
        a, b = (committed.get(key) or {}).get("actions", {}), (replay.get(key) or {}).get("actions", {})
        for s in sorted(set(a) | set(b)):
            if a.get(s) != b.get(s):
                ch.append(f"{key.split('_')[1]} {s}: {a.get(s, 'not held')} -> {b.get(s, 'not held')}")
        ta, tb = (committed.get(key) or {}).get("tier_units", {}), (replay.get(key) or {}).get("tier_units", {})
        for s in sorted(set(ta) | set(tb)):
            if ta.get(s) != tb.get(s):
                info.append(f"{key.split('_')[1]} tier_units {s}: {ta.get(s)} -> {tb.get(s)}")
    return ch, info


def state_changes(committed, replay):
    ch = []
    for book in sorted(set(committed.get("books", {})) | set(replay.get("books", {}))):
        a, b = committed["books"].get(book, {}), replay["books"].get(book, {})
        pa, pb = a.get("positions", {}), b.get("positions", {})
        for s in sorted(set(pa) | set(pb)):
            x, y = (pa.get(s) or {}).get("shares", 0.0), (pb.get(s) or {}).get("shares", 0.0)
            if s not in pa or s not in pb or not math.isclose(x, y, rel_tol=1e-6, abs_tol=1e-9):
                ch.append(f"{book} {s}: shares {x:.6f} -> {y:.6f}")
        if not math.isclose(a.get("cash", 0.0), b.get("cash", 0.0), abs_tol=0.005):
            ch.append(f"{book} cash: {a.get('cash', 0.0):.2f} -> {b.get('cash', 0.0):.2f}")
        if AP.diff(a.get("funding_queue", {}), b.get("funding_queue", {})):
            ch.append(f"{book} funding_queue: {json.dumps(a.get('funding_queue'))[:80]} -> {json.dumps(b.get('funding_queue'))[:80]}")
    return ch


# ---- one pass ---------------------------------------------------------------------------------------
def pass_commit(repo, ref, subject, entry=False):
    log = AP.git(repo, "log", "--format=%H %s", ref).splitlines()
    pat = re.compile(rf"^{re.escape(subject)}( |$)") if entry else re.compile(rf"^{re.escape(subject)}( |$)(?!entry)")
    hits = [ln.split(" ", 1)[0] for ln in log if " " in ln and pat.match(ln.split(" ", 1)[1])]
    return hits[0] if hits else None                           # newest


def read_tree_json(repo, commit, path):
    try:
        return json.loads(AP.git(repo, "show", f"{commit}:{path}"))
    except subprocess.CalledProcessError:
        return None


ENGINE_ROOT = ROOT


def run_engine(session, bundle, root, extra=()):
    r = subprocess.run([sys.executable, "-m", "engine", session, "--bundle", bundle, "--root", root, *extra],
                       cwd=ENGINE_ROOT, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip().splitlines()[-1:] or [""]


def copy_inputs(repo, commit, rel, dest):
    tmp = dest + ".tree"
    AP.extract(repo, commit, tmp)
    shutil.copytree(os.path.join(tmp, rel), dest)
    shutil.rmtree(tmp, ignore_errors=True)


def replay_pass(repo, ref, scores_ref, pid, layers, layer_ok, work, r2=False):
    day, half = pid[:10], pid[11:]
    res = {"pass": pid, "label_diffs": [], "changes": [], "info": [], "status": "OK"}
    commit = pass_commit(repo, ref, pid)
    if not commit:
        res["status"] = "NOT FOUND"
        return res
    root, bundle = os.path.join(work, pid, "root"), os.path.join(work, pid, "bundle")
    os.makedirs(os.path.dirname(root), exist_ok=True)
    AP.extract(repo, commit + "^", root)
    copy_inputs(repo, commit, f"passes/{pid}/inputs", bundle)
    now = AP.load(os.path.join(bundle, "meta.json"))["now"]
    sc = R4.scores_before(repo, scores_ref, R4.utc(now))
    if not sc:
        res["status"] = "NO SCORES"
        return res
    res["scores"] = {"commit": sc["commit"], "as_of": sc["as_of"]}
    names = sc["names"]
    res["coverage"] = f"{sum(1 for s in AP.load(os.path.join(bundle, 'news.json'))['labels'] if s in names)}/" \
                      f"{len(AP.load(os.path.join(bundle, 'news.json'))['labels'])}"
    extra = ()
    if r2:
        # The real R2 rule: the engine reads the scores file itself (labels, Stage E rows, FALLBACK, health).
        full = R4.show_json(repo, sc["commit"], "scores/scores.json")
        json.dump(full, open(os.path.join(bundle, "scores.json"), "w"), indent=1)
        stages = ",".join(x for x, layer in (("E", "earnings"), ("F", "news")) if layer in layers)
        extra = ("--replay-scorer-stages", stages)
        _, d = swap_news(AP.load(os.path.join(bundle, "news.json")), names)          # label diffs, for reading
        res["label_diffs"] += d if "news" in layers else []
        if "earnings" in layers:
            res["label_diffs"] += swap_earnings(AP.load(os.path.join(bundle, "earnings.json")), names, now)[1]
    elif "news" in layers:
        news, d = swap_news(AP.load(os.path.join(bundle, "news.json")), names)
        if layer_ok:
            news.setdefault("health", {})["layer"] = "OK"
        json.dump(news, open(os.path.join(bundle, "news.json"), "w"), indent=1)
        res["label_diffs"] += d
    elif layer_ok and not r2:
        news = AP.load(os.path.join(bundle, "news.json"))
        news.setdefault("health", {})["layer"] = "OK"
        json.dump(news, open(os.path.join(bundle, "news.json"), "w"), indent=1)
    if "earnings" in layers and not r2:
        earn, d = swap_earnings(AP.load(os.path.join(bundle, "earnings.json")), names, now)
        json.dump(earn, open(os.path.join(bundle, "earnings.json"), "w"), indent=1)
        res["label_diffs"] += d
    session = "research" if half == "AM" else "full"
    rc, tail = run_engine(session, bundle, root, extra)
    if r2 and rc == 0:
        p = AP.load(os.path.join(root, "ledger", "plans", f"{pid}.json")) if session == "research" else None
        if p is None:
            res["scorer"] = "(PM: see report)"
            rp = os.path.join(root, "reports", f"llmv2-run-{pid}.md")
            if os.path.exists(rp):
                res["scorer"] = " / ".join(ln for ln in open(rp, encoding="utf-8").read().splitlines()
                                           if ln.startswith(("scorer:", "news_health:")))
        else:
            sc2 = p.get("scorer") or {}
            res["scorer"] = f"{sc2.get('status')} / news_health {sc2.get('news_health')}, frozen {p.get('frozen')}"
    if rc != 0:
        res["status"] = f"ENGINE EXIT {rc}: {tail[0][:160]}"
        return res
    if session == "research":
        ch, info = plan_changes(read_tree_json(repo, commit, f"ledger/plans/{pid}.json") or {},
                                AP.load(os.path.join(root, "ledger", "plans", f"{pid}.json")))
        res["changes"] += [f"plan {c}" for c in ch]
        res["info"] += info
        ecommit = pass_commit(repo, ref, f"{day}-AM entry", entry=True)
        if ecommit:
            ebundle = os.path.join(work, pid, "entry-bundle")
            copy_inputs(repo, ecommit, f"passes/{pid}/entry-inputs", ebundle)
            rc, tail = run_engine("entry", ebundle, root)
            if rc != 0:
                res["status"] = f"ENTRY EXIT {rc}: {tail[0][:160]}" + (
                    " (expected when the replayed plan buys a name the committed entry inputs have no quote for)"
                    if res["changes"] else "")
            else:
                res["changes"] += [f"entry {c}" for c in state_changes(
                    read_tree_json(repo, ecommit, "ledger/state.json"), AP.load(os.path.join(root, "ledger", "state.json")))]
    else:
        res["changes"] += [f"pm {c}" for c in state_changes(
            read_tree_json(repo, commit, "ledger/state.json"), AP.load(os.path.join(root, "ledger", "state.json")))]
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--from", dest="frm", default=R4.SCORER_START)
    ap.add_argument("--to", default=None)
    ap.add_argument("--layers", default="news,earnings")
    ap.add_argument("--layer-ok", action="store_true")
    ap.add_argument("--r2", action="store_true")
    ap.add_argument("--ref", default="origin/ledger-data")
    ap.add_argument("--scores-ref", default="origin/monitor-data")
    ap.add_argument("--repo", default=ROOT)
    ap.add_argument("--no-fetch", action="store_true")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--json", help="also write the results to this file")
    ap.add_argument("--engine-root", default=ROOT)
    a = ap.parse_args(argv)
    global ENGINE_ROOT
    ENGINE_ROOT = os.path.abspath(a.engine_root)
    layers = {x.strip() for x in a.layers.split(",") if x.strip()}
    if not layers <= {"news", "earnings"} or not layers:
        print("--layers takes news, earnings or news,earnings", file=sys.stderr)
        return 2
    if not a.no_fetch:
        AP.git(a.repo, "fetch", "-q", "origin", "ledger-data", "monitor-data")
    pids = [p for p in R4.news_passes(a.repo, a.ref, a.frm[:10]) if p >= a.frm and (not a.to or p <= a.to)]
    work = tempfile.mkdtemp(prefix="s4-replay-")
    results, errors = [], 0
    head = AP.git(ENGINE_ROOT, "rev-parse", "--short", "HEAD").strip()
    if a.r2 and a.layer_ok:
        print("--r2 judges news health itself; drop --layer-ok", file=sys.stderr)
        return 2
    print(f"== S4 replay{' (R2 rule)' if a.r2 else ''}, layers {','.join(sorted(layers))}{' + layer forced OK' if a.layer_ok else ''}, "
          f"{len(pids)} passes, ledger {a.ref}, scores {a.scores_ref}, engine {head}")
    for pid in pids:
        r = replay_pass(a.repo, a.ref, a.scores_ref, pid, layers, a.layer_ok, work, a.r2)
        results.append(r)
        errors += r["status"] not in ("OK", "NO SCORES") and not r["status"].startswith("ENTRY EXIT")
        verdict = "CHANGED" if r["changes"] else "no decision change"
        sc = r.get("scores") or {}
        print(f"\n-- {pid}: {r['status']}; scores {sc.get('commit', '-')} ({sc.get('as_of', '-')}), "
              f"coverage {r.get('coverage', '-')}: {verdict}")
        if r.get("scorer"):
            print(f"   r2     {r['scorer']}")
        for d in r["label_diffs"]:
            print(f"   label  {d}")
        for c in r["changes"]:
            print(f"   CHANGE {c}")
        for i in r["info"]:
            print(f"   info   {i}")
    changed = [r["pass"] for r in results if r["changes"]]
    print(f"\nSUMMARY: {len(results)} passes replayed, {len(changed)} with decision changes"
          + (f" ({', '.join(changed)}): classify each in the LOG (scorer error or not)" if changed else ""))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump({"layers": sorted(layers), "layer_ok": a.layer_ok, "r2": a.r2, "results": results}, f, indent=1)
    if a.keep:
        print(f"(scratch kept in {work})")
    else:
        shutil.rmtree(work, ignore_errors=True)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
