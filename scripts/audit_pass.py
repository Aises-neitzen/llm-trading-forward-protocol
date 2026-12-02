"""Audit one book B pass on ledger-data: replay it and compare with what the routine committed.

Usage:
  python scripts/audit_pass.py 2026-11-16-AM          # AM research pass (plan only)
  python scripts/audit_pass.py 2026-11-16-AM-entry    # AM Entry (executes the plan)
  python scripts/audit_pass.py 2026-11-16-PM          # PM full pass
Options: --ref origin/ledger-data (default), --repo . (git repo holding the ref), --no-fetch, --keep,
         --commit SHA (audit that commit when a pass has several, e.g. the real pass before a refused duplicate)

What it checks (cutover gates, proposals/cutover-criteria.md):
  O1  exactly one commit for the pass on the branch (duplicates and misses are reported)
  O2  a FAILURE commit is reported with the engine's own note, so it can be classed as a fail-safe or a bug
  O3  determinism: the pass's committed inputs, replayed with the current engine on the ledger as it
      stood before the commit, give the same plan / state / report (floats compared to 1e-9 relative)
  O4  the commit touches only the files a pass writes (anything else is flagged as a manual edit)
It also prints the dashboard rows for book B (ch2_passes b_real + spy, ch2_holdings/B).
A MARKET CLOSED pass (change #5: commit with reports/llmv2-CLOSED-<name>.md) passes when the ledger state is
unchanged and the replay also exits 3 with the same note: "expected no-trade" for O1, not a miss.

Exit 0 = replay matches; 1 = mismatch or problem found; 2 = usage error / pass not found.
Read-only: it never writes to any branch. Scratch copies go to a temp directory (removed unless --keep).
"""
from __future__ import annotations

import argparse
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})-(AM|PM)(-entry)?$")
# Paths a pass is allowed to change (anything else in the commit is flagged under O4).
ALLOWED = re.compile(r"^(ledger/(state\.json|history/.*|plans/.*|screen\.json)|universe/sectors\.json"
                     r"|reports/llmv2-.*\.md|passes/.*)$")


def git(repo, *args, binary=False):
    out = subprocess.run(["git", "-C", repo, *args], capture_output=True, check=True)
    return out.stdout if binary else out.stdout.decode("utf-8", "replace")


def extract(repo, commit, dest):
    """Write the tree of `commit` into `dest` (no worktree, nothing checked out in the repo)."""
    data = git(repo, "archive", "--format=tar", commit, binary=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as t:
        t.extractall(dest, filter="data") if sys.version_info >= (3, 12) else t.extractall(dest)


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def diff(a, b, path="", out=None, limit=25):
    """Structural diff; numbers equal within 1e-9 relative (the dry run showed last-digit repr noise)."""
    out = [] if out is None else out
    if len(out) >= limit:
        return out
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b), key=str):
            if k not in a or k not in b:
                out.append(f"{path}/{k}: only in {'committed' if k in a else 'replay'}")
            else:
                diff(a[k], b[k], f"{path}/{k}", out, limit)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append(f"{path}: length {len(a)} vs {len(b)}")
        for i, (x, y) in enumerate(zip(a, b)):
            diff(x, y, f"{path}[{i}]", out, limit)
    elif isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        if not math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9):
            out.append(f"{path}: {a!r} vs {b!r}")
    elif a != b:
        out.append(f"{path}: {str(a)[:80]!r} vs {str(b)[:80]!r}")
    return out


def strip_sha(st):
    """The state sha depends on float repr across environments; compare the content instead."""
    return {k: v for k, v in st.items() if k not in ("sha256", "prev_sha256")}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("pass_id")
    ap.add_argument("--ref", default="origin/ledger-data")
    ap.add_argument("--repo", default=ROOT)
    ap.add_argument("--no-fetch", action="store_true")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--commit", help="audit this commit of the pass (default: the newest)")
    a = ap.parse_args(argv)
    m = PASS_RE.match(a.pass_id)
    if not m:
        print("pass id must look like 2026-11-16-AM, 2026-11-16-AM-entry or 2026-11-16-PM", file=sys.stderr)
        return 2
    day, half, entry = m.group(1), m.group(2), bool(m.group(3))
    if entry and half != "AM":
        print("only the AM pass has an entry step", file=sys.stderr)
        return 2
    session = "entry" if entry else ("research" if half == "AM" else "full")
    ledger_pass = f"{day}-{half}"
    subject = f"{day}-AM entry" if entry else ledger_pass
    inputs_rel = f"passes/{ledger_pass}/{'entry-inputs' if entry else 'inputs'}"
    problems = []

    if not a.no_fetch and a.ref.startswith("origin/"):
        git(a.repo, "fetch", "-q", "origin", a.ref.split("/", 1)[1])

    # ---- O1: exactly one commit for this pass -------------------------------------------------
    log = git(a.repo, "log", "--format=%H %s", a.ref).splitlines()
    pat = re.compile(rf"^{re.escape(subject)}( |$)") if entry else re.compile(rf"^{re.escape(subject)}( |$)(?!entry)")
    hits = [ln.split(" ", 1) for ln in log if pat.match(ln.split(" ", 1)[1] if " " in ln else "")]
    print(f"== {a.pass_id}  ({session})  ref {a.ref} @ {git(a.repo, 'rev-parse', '--short', a.ref).strip()}")
    if not hits:
        # Fallback: find the pass by the files it wrote, in case the routine mis-wrote the
        # commit subject (11-16 PM was committed as a literal 'PASS <sha>').
        by_path = git(a.repo, "log", "--format=%H %s", a.ref, "--", f"{inputs_rel}/meta.json").splitlines()
        hits = [ln.split(" ", 1) for ln in by_path if " " in ln]
        if hits:
            problems.append(f"O1: commit subject does not start with '{subject}' "
                            f"(found by path {inputs_rel}/meta.json): " + "; ".join(s for _, s in hits))
    print(f"O1 commits for this pass: {len(hits)}" + "".join(f"\n     {h[:12]} {s}" for h, s in hits))
    if not hits:
        print("   pass not found on the branch (missed pass, or not pushed yet)")
        return 2
    if len(hits) > 1:
        problems.append(f"O1: {len(hits)} commits for one pass (duplicate fire?) — auditing "
                        f"{'the one given by --commit' if a.commit else 'the newest'}; run again with "
                        f"--commit <sha> for each of the others")
    commit = hits[0][0]
    if a.commit:
        pick = [h for h, _ in hits if h.startswith(a.commit)]
        if len(pick) != 1:
            print(f"--commit {a.commit} matches {len(pick)} of this pass's commits", file=sys.stderr)
            return 2
        commit = pick[0]
    parent = git(a.repo, "rev-parse", f"{commit}^").strip()

    # ---- O4: files touched -------------------------------------------------------------------
    touched = [p for p in git(a.repo, "diff", "--name-only", parent, commit).splitlines() if p]
    odd = [p for p in touched if not ALLOWED.match(p)]
    print(f"O4 files changed: {len(touched)}" + (f"; OUTSIDE a pass's normal files: {odd}" if odd else " (all normal)"))
    if odd:
        problems.append(f"O4: unexpected paths changed: {odd}")

    tmp = tempfile.mkdtemp(prefix=f"audit-{a.pass_id}-")
    try:
        before, after = os.path.join(tmp, "before"), os.path.join(tmp, "after")
        extract(a.repo, parent, before)
        extract(a.repo, commit, after)
        bundle_src = os.path.join(after, *inputs_rel.split("/"))
        if not os.path.isdir(bundle_src):
            problems.append(f"inputs missing at {inputs_rel}")
            print("\n".join("!! " + p for p in problems))
            return 1

        # ---- O2: failure commit -----------------------------------------------------------------
        fail_note = os.path.join(after, "reports", f"llmv2-FAILURE-{ledger_pass}.md")
        fail_note_entry = os.path.join(after, "reports", f"llmv2-FAILURE-{day}-AM-entry.md")
        committed_failed = [p for p in (fail_note, fail_note_entry) if os.path.exists(p)
                            and not os.path.exists(os.path.join(before, os.path.relpath(p, after)))]
        if committed_failed:
            note = open(committed_failed[0], encoding="utf-8").read().strip()
            print("O2 FAILURE commit. Engine note:\n   " + note.replace("\n", "\n   "))
            if "duplicate pass:" in note:
                print("   -> refused duplicate fire: count it under O1 as a platform duplicate, NOT as an O2 "
                      "engine failure (the ledger was not changed)")

        # ---- market closed (change #5) ----------------------------------------------------------
        closed_rel = "reports/llmv2-CLOSED-" + {"research": f"{day}-AM-research", "entry": f"{day}-AM-entry",
                                                "full": f"{day}-PM"}[session] + ".md"
        committed_closed = os.path.exists(os.path.join(after, closed_rel))
        if committed_closed:
            st_a = open(os.path.join(after, "ledger", "state.json"), "rb").read()
            st_b = open(os.path.join(before, "ledger", "state.json"), "rb").read()
            print("MARKET CLOSED commit: " + open(os.path.join(after, closed_rel), encoding="utf-8")
                  .read().strip().splitlines()[2][:200])
            print(f"   ledger/state.json {'UNCHANGED' if st_a == st_b else 'CHANGED'} by the commit")
            if st_a != st_b:
                problems.append("CLOSED pass changed ledger/state.json")

        # ---- O3: replay ------------------------------------------------------------------------
        bundle = os.path.join(tmp, "bundle")
        shutil.copytree(bundle_src, bundle)
        replay = os.path.join(tmp, "replay")
        shutil.copytree(before, replay)
        if session == "entry":
            r0 = subprocess.run([sys.executable, "-m", "engine", "entry-worklist", "--bundle", bundle, "--root", replay],
                                cwd=ROOT, capture_output=True, text=True)
            if r0.returncode != 0:
                print(f"   entry-worklist exit {r0.returncode}: {r0.stderr.strip()[:300]}")
        r = subprocess.run([sys.executable, "-m", "engine", session, "--bundle", bundle, "--root", replay],
                           cwd=ROOT, capture_output=True, text=True)
        head = git(ROOT, "rev-parse", "--short", "HEAD").strip()
        print(f"O3 replay with engine @ {head}: exit {r.returncode} ({(r.stdout or r.stderr).strip().splitlines()[-1][:160] if (r.stdout or r.stderr).strip() else ''})")
        replay_closed = r.returncode == 3
        replay_failed = r.returncode not in (0, 3)
        if replay_closed != committed_closed:
            problems.append(f"O3: routine {'reported' if committed_closed else 'did not report'} market closed "
                            f"but the replay {'did' if replay_closed else 'did not'} (exit {r.returncode})")
        if replay_failed != bool(committed_failed):
            problems.append(f"O3: routine {'failed' if committed_failed else 'succeeded'} but the replay "
                            f"{'failed' if replay_failed else 'succeeded'}")

        def compare(rel, kind="json"):
            pa, pb = os.path.join(after, rel), os.path.join(replay, rel)
            if not os.path.exists(pa) and not os.path.exists(pb):
                return None
            if os.path.exists(pa) != os.path.exists(pb):
                problems.append(f"O3: {rel} exists only in {'committed' if os.path.exists(pa) else 'replay'}")
                return False
            if kind == "json":
                A, B = load(pa), load(pb)
                if rel.endswith("state.json"):
                    A, B = strip_sha(A), strip_sha(B)
                d = diff(A, B)
            else:
                ta = open(pa, encoding="utf-8").read().replace("\r\n", "\n").strip()
                tb = open(pb, encoding="utf-8").read().replace("\r\n", "\n").strip()
                d = [] if ta == tb else [f"text differs ({len(ta)} vs {len(tb)} chars)"]
            print(f"   {rel}: {'MATCH' if not d else 'DIFFERS'}" + "".join(f"\n      {x}" for x in d[:12]))
            if d:
                problems.append(f"O3: {rel} differs")
            return not d

        if committed_closed and replay_closed:
            compare(closed_rel, "text")
            print("   -> expected no-trade (market closed): count it under O1 as a scheduled no-trade pass, not a miss")
        elif not replay_failed and not replay_closed:
            if session == "research":
                compare(f"ledger/plans/{day}-AM.json")
                compare("ledger/screen.json")
                compare(f"reports/llmv2-plan-{ledger_pass}.md", "text")
            else:
                compare("ledger/state.json")
                compare(f"reports/llmv2-run-{ledger_pass}.md", "text")
                if session == "full":
                    compare("ledger/screen.json")

        # ---- dashboard rows (book B) ------------------------------------------------------------
        if session in ("entry", "full") and not committed_failed and not committed_closed:
            st = load(os.path.join(after, "ledger", "state.json"))
            quotes = load(os.path.join(bundle_src, "quotes.json"))
            pos = st["books"]["real"]["positions"]
            hold = []
            for s, p in sorted(pos.items(), key=lambda kv: -kv[1]["shares"] * quotes.get(kv[0], 0)):
                if s not in quotes:
                    problems.append(f"no quote for held {s} in the pass inputs")
                    continue
                hold.append({"sym": s, "type": p.get("type", ""), "value": round(p["shares"] * quotes[s], 2)})
            total = sum(h["value"] for h in hold) + st["books"]["real"].get("cash", 0.0)
            print("DASHBOARD (book B):")
            print(f"   ch2_passes/{ledger_pass}: b_real={st['marks']['real']:.6f}  spy={st['spy']}")
            print(f"   positions sum + cash = {total:.2f} (marks.real {st['marks']['real']:.2f})")
            print("   ch2_holdings/B: " + json.dumps({"as_of": f"{day[5:].replace('-', '/')} {half}", "positions": hold}))
            if abs(total - st["marks"]["real"]) > 0.05:
                problems.append(f"positions at pass quotes sum to {total:.2f}, marks.real is {st['marks']['real']:.2f}")
    finally:
        if a.keep:
            print(f"(kept scratch copies in {tmp})")
        else:
            shutil.rmtree(tmp, ignore_errors=True)

    print("RESULT: " + ("PASS (replay matches, no problems)" if not problems else "PROBLEMS"))
    if not problems and committed_closed:
        print("        (market closed: expected no-trade)")
    for p in problems:
        print("!! " + p)
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
