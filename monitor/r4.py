#!/usr/bin/env python3
"""R4 earnings-catch reconciliation (shadow; gate S1 and the O6 number). Never trades, never writes a branch.

For every book B pass that scores news (AM research, PM full) since SHADOW_START, it builds the set of
in-window earnings reports for that pass's pool (held + candidate names, worklist `news_and_earnings`):
a report counts when its date is inside the engine's 4-day lookback (today inclusive) and it was released
before the pass time. Three independent sources are merged by (symbol, date within 1 day):
  robinhood  book B's own bundle row (passes/<PASS>/inputs/earnings.json)
  finnhub    per-symbol Finnhub calendar, with a published actual (a row with no actual is only a schedule:
             listed under `unconfirmed`, never counted)
  monitor    the monitor's earnings events (events/*.jsonl on monitor-data)
Then, per event:
  b_caught       book B's engine labels it, i.e. its Robinhood row is in window and released
                 (the exact condition of engine.news.earnings_label); b_scored = that row has an actual
  scorer_caught  the scores.json committed on monitor-data before the pass's bundle time lists it under
                 names[SYM].earnings (None before the scorer existed)
S1 (scorer-switchover-rule.md): scorer catch >= 95% AND >= book B's catch over the same pass-events.
Output: $MONITOR_DATA/r4/reconciliation.json (the monitor publishes it to monitor-data r4/).
Usage: r4.py [--repo DIR] [--ledger-ref REF] [--monitor-ref REF] [--no-finnhub] [--stdout]
Standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.parse
import urllib.request

VERSION = "r4-v1.0"
DATA = pathlib.Path(os.environ.get("MONITOR_DATA", "/var/lib/llm-monitor"))
SHADOW_START = "2026-11-23"          # first pass day reconciled (shadow start, build-list item 4)
SCORER_START = "2026-11-24"          # scores.json exists from 2026-11-24 ~15:40Z
LOOKBACK_DAYS = 4                    # engine/config.py LOOKBACK_DAYS (today inclusive)
HOUR_UTC = {"am": 12, "bmo": 12, "dmh": 16, "pm": 21, "amc": 21}   # release hour by timing; unknown = 21
DATE_SLACK = 1                       # home-listing dates can differ by a day
UPCOMING_DAYS = 14
FINNHUB = "https://finnhub.io/api/v1"
FINNHUB_GAP_SEC = 1.2                # stay far below the free 60 calls/min (the monitor shares the key)


def git(repo, *args):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=120)
    if r.returncode:
        raise RuntimeError(f"git {args[0]} failed: {r.stderr.strip()[:200]}")
    return r.stdout


def show_json(repo, ref, path):
    try:
        return json.loads(git(repo, "show", f"{ref}:{path}"))
    except (RuntimeError, ValueError):
        return None


def day(s):
    return dt.date.fromisoformat(s[:10])


def utc(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(dt.timezone.utc)


def released(report_date, timing, t):
    d = day(report_date)
    hour = HOUR_UTC.get((timing or "pm").lower(), 21)
    return dt.datetime(d.year, d.month, d.day, hour, tzinfo=dt.timezone.utc) <= t


def in_window(report_date, t):
    d = day(report_date)
    return t.date() - dt.timedelta(days=LOOKBACK_DAYS - 1) <= d <= t.date()


def close(a, b):
    return abs((day(a) - day(b)).days) <= DATE_SLACK


# ---- inputs ---------------------------------------------------------------------------------------
def news_passes(repo, ref, start=SHADOW_START):
    """Pass ids (YYYY-MM-DD-AM|PM) on ledger-data that scored news (inputs/news.json), oldest first."""
    out = []
    for p in git(repo, "ls-tree", "-d", "--name-only", ref, "passes/").split():
        pid = p.rsplit("/", 1)[-1]
        if pid[:10] >= start and git(repo, "ls-tree", "--name-only", ref, f"passes/{pid}/inputs/news.json").strip():
            out.append(pid)
    return sorted(out)


def load_pass(repo, ref, pid):
    base = f"passes/{pid}/inputs"
    meta = show_json(repo, ref, f"{base}/meta.json") or {}
    work = show_json(repo, ref, f"{base}/worklist.json") or {}
    return {"id": pid, "now": meta.get("now"), "pool": sorted({s.upper() for s in work.get("news_and_earnings", [])}),
            "earnings": {k.upper(): v for k, v in (show_json(repo, ref, f"{base}/earnings.json") or {}).items()}}


def monitor_earnings(repo, ref):
    """{SYM: [{report_date, hour, detected_at, raw_label}]} from the monitor's event files."""
    out = {}
    for f in git(repo, "ls-tree", "--name-only", ref, "events/").split():
        if not f.endswith(".jsonl"):
            continue
        for line in git(repo, "show", f"{ref}:{f}").splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("type") != "earnings" or not e.get("symbols"):
                continue
            d = e.get("data") or {}
            if d.get("report_date"):
                out.setdefault(e["symbols"][0].upper(), []).append(
                    {"report_date": d["report_date"], "hour": d.get("hour"), "detected_at": e.get("detected_at"),
                     "raw_label": d.get("raw_label")})
    return out


def scores_before(repo, ref, t):
    """(commit, as_of, names) of the newest scores.json committed at or before t, or None."""
    line = git(repo, "log", "-1", f"--before={t.strftime('%Y-%m-%dT%H:%M:%SZ')}", "--format=%H",
               ref, "--", "scores/scores.json").strip()
    if not line:
        return None
    s = show_json(repo, line, "scores/scores.json")
    if not s:
        return None
    return {"commit": line[:7], "as_of": s.get("as_of"), "names": s.get("names", {})}


def finnhub_fetcher(token, gap=FINNHUB_GAP_SEC):
    last = [0.0]

    def fetch(sym, frm, to):
        wait = gap - (time.monotonic() - last[0])
        if wait > 0:
            time.sleep(wait)
        last[0] = time.monotonic()
        q = urllib.parse.urlencode({"from": frm, "to": to, "symbol": sym})
        req = urllib.request.Request(f"{FINNHUB}/calendar/earnings?{q}", headers={"X-Finnhub-Token": token})
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.loads(r.read().decode("utf-8")).get("earningsCalendar", [])
    return fetch


# ---- reconciliation -------------------------------------------------------------------------------
def pass_events(p, fin, mon, scores):
    """Merged in-window events for one pass. Returns (events, unconfirmed)."""
    t = utc(p["now"])
    events, unconfirmed = [], []
    for sym in p["pool"]:
        cands = []
        r = p["earnings"].get(sym)
        if r and r.get("report_date") and in_window(r["report_date"], t) and released(r["report_date"], r.get("timing"), t):
            cands.append(("robinhood", r["report_date"], r.get("timing"), r.get("eps_actual") is not None))
        for row in fin.get(sym, []):
            d = row.get("date")
            if d and in_window(d, t) and released(d, row.get("hour"), t):
                has = row.get("epsActual") is not None or row.get("revenueActual") is not None
                cands.append(("finnhub" if has else "finnhub_schedule", d, row.get("hour"), has))
        for m in mon.get(sym, []):
            if in_window(m["report_date"], t) and released(m["report_date"], m.get("hour"), t):
                cands.append(("monitor", m["report_date"], m.get("hour"), True))
        merged = []
        for src, d, timing, has in cands:
            for ev in merged:
                if close(ev["report_date"], d):
                    ev["sources"].append(src)
                    break
            else:
                merged.append({"sym": sym, "report_date": d, "timing": timing, "sources": [src]})
        for ev in merged:
            ev["sources"] = sorted(set(ev["sources"]))
            if ev["sources"] == ["finnhub_schedule"]:
                unconfirmed.append(dict(ev, note="Finnhub schedule only, no published actual"))
                continue
            rh = p["earnings"].get(sym) or {}
            ev["b_caught"] = "robinhood" in ev["sources"]
            ev["b_scored"] = ev["b_caught"] and rh.get("eps_actual") is not None
            if scores is None:
                ev["scorer_caught"] = None
            else:
                listed = (scores["names"].get(sym) or {}).get("earnings") or []
                ev["scorer_caught"] = any(close(x.get("report_date", "1900-01-01"), ev["report_date"]) for x in listed)
                if sym not in scores["names"]:
                    ev["note"] = "name not in scores.json (coverage gap)"
            events.append(ev)
    return events, unconfirmed


def rate(n, d):
    return round(n / d, 4) if d else None


def summarize(rows):
    evs = [e for r in rows for e in r["events"]]
    scored = [e for e in evs if e["scorer_caught"] is not None]
    b_all = sum(e["b_caught"] for e in evs)
    b_same = sum(e["b_caught"] for e in scored)
    s_n = sum(e["scorer_caught"] for e in scored)
    s_rate, b_rate = rate(s_n, len(scored)), rate(b_same, len(scored))
    if not scored:
        s1 = "NO EVENTS YET (vacuous; S1 needs in-window prints to be judged)"
    elif s_rate >= 0.95 and s_rate >= b_rate:
        s1 = "HOLDS"
    else:
        s1 = "FAILS"
    uniq = {(e["sym"], e["report_date"]) for e in evs}
    return {
        "pass_events": len(evs), "unique_events": len(uniq),
        "book_b": {"caught": b_all, "rate": rate(b_all, len(evs))},
        "scorer_window": {"pass_events": len(scored), "scorer_caught": s_n, "scorer_rate": s_rate,
                          "book_b_caught": b_same, "book_b_rate": b_rate},
        "o6_book_b_95pct": None if not evs else rate(b_all, len(evs)) >= 0.95,
        "s1": s1,
        "misses": [{"pass": r["pass"], "sym": e["sym"], "report_date": e["report_date"],
                    "missed_by": [who for who, k in (("book_b", "b_caught"), ("scorer", "scorer_caught")) if e[k] is False]}
                   for r in rows for e in r["events"] if e["b_caught"] is False or e["scorer_caught"] is False],
    }


def reconcile(repo, ledger_ref, monitor_ref, fetch=None, start=SHADOW_START, today=None):
    today = today or dt.datetime.now(dt.timezone.utc).date()
    pids = news_passes(repo, ledger_ref, start)
    passes = [load_pass(repo, ledger_ref, pid) for pid in pids]
    passes = [p for p in passes if p["now"]]
    syms = sorted({s for p in passes for s in p["pool"]})
    fin, fin_errors = {}, []
    if fetch:
        frm = (day(start) - dt.timedelta(days=LOOKBACK_DAYS + 3)).isoformat()
        to = (today + dt.timedelta(days=UPCOMING_DAYS)).isoformat()
        for sym in syms:
            try:
                fin[sym] = fetch(sym, frm, to)
            except Exception as e:  # noqa: BLE001  any feed problem is recorded, never fatal
                fin_errors.append(f"{sym}: {type(e).__name__}: {str(e)[:80]}")
    mon = monitor_earnings(repo, monitor_ref)
    rows, unconfirmed = [], []
    for p in passes:
        t = utc(p["now"])
        sc = scores_before(repo, monitor_ref, t) if p["id"][:10] >= SCORER_START else None
        evs, unc = pass_events(p, fin, mon, sc)
        rows.append({"pass": p["id"], "bundle_time": p["now"], "pool_n": len(p["pool"]),
                     "scores": None if sc is None else {"commit": sc["commit"], "as_of": sc["as_of"]},
                     "events": evs})
        unconfirmed += [dict(u, pass_=p["id"]) for u in unc]
    latest_pool = passes[-1]["pool"] if passes else []
    upcoming = sorted(
        ({"sym": s, "report_date": r["date"], "hour": r.get("hour")} for s in latest_pool for r in fin.get(s, [])
         if r.get("date") and today < day(r["date"]) <= today + dt.timedelta(days=UPCOMING_DAYS)),
        key=lambda x: (x["report_date"], x["sym"]))
    return {
        "schema": "r4-reconciliation-v1", "version": VERSION,
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window": {"from_pass": pids[0] if pids else None, "to_pass": pids[-1] if pids else None,
                   "lookback_days": LOOKBACK_DAYS, "scorer_from": SCORER_START},
        "sources": {"finnhub": "ok" if fetch and not fin_errors else ("off" if not fetch else "partial"),
                    "finnhub_errors": fin_errors, "symbols": len(syms)},
        "summary": summarize(rows), "passes": rows, "unconfirmed": unconfirmed,
        "upcoming": upcoming,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=str(DATA / "repo"))
    ap.add_argument("--ledger-ref", default="refs/remotes/origin/ledger-data")
    ap.add_argument("--monitor-ref", default="HEAD")
    ap.add_argument("--start", default=SHADOW_START)
    ap.add_argument("--no-finnhub", action="store_true")
    ap.add_argument("--stdout", action="store_true", help="print the JSON instead of writing r4/")
    a = ap.parse_args(argv)
    fetch = None if a.no_finnhub or not os.environ.get("FINNHUB_API_KEY") else finnhub_fetcher(os.environ["FINNHUB_API_KEY"])
    out = reconcile(a.repo, a.ledger_ref, a.monitor_ref, fetch, a.start)
    text = json.dumps(out, indent=1, sort_keys=True)
    if a.stdout:
        print(text)
    else:
        d = DATA / "r4"
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / "reconciliation.json.tmp"
        tmp.write_text(text + "\n")
        tmp.replace(d / "reconciliation.json")
    s = out["summary"]
    print(f"R4 {out['window']['from_pass']}..{out['window']['to_pass']}: {s['pass_events']} pass-events "
          f"({s['unique_events']} unique); book B {s['book_b']['caught']}; scorer window "
          f"{s['scorer_window']['scorer_caught']}/{s['scorer_window']['pass_events']}; S1 {s['s1']}; "
          f"finnhub {out['sources']['finnhub']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
