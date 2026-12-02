"""R2: the R1 scorer's scores file as book B's news source (proposals/scorer-switchover-rule.md).

The routine copies `scores/scores.json` from the monitor-data branch into the bundle as `scores.json`.
Whether the engine uses it is decided by two dated stage flags in config (both OFF until a dated
user decision switches them):
  Stage E (earnings)            the scorer's earnings detections replace the routine's earnings rows
  Stage F (filings + headlines) the scorer's per-name labels replace the routine's Stage 2 labels, and
                                news health is judged per name from the scorer's coverage (section 3)
A scores file that is missing, malformed, stale, from another lookback window, or written after its
budget guard tripped makes the pass FALLBACK: the routine's own Stage 2 and its web-search canary,
exactly as before R2. FALLBACK is automatic and is not an error.

A bundle without scores.json and with both stages off produces the same plan as before R2 (no
`scorer` key), so every committed pass still replays to MATCH.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from . import config as C

SCHEMA = "r1-scores-v1"
STAGES = ("E", "F")


def _utc(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)


def stages_on(day: str, forced=None) -> tuple:
    """Stages in force for a pass day. `forced` (replay only) overrides the dated flags."""
    if forced is not None:
        return tuple(s for s in STAGES if s in forced)
    out = []
    for s, frm in (("E", C.SCORER_STAGE_E_FROM), ("F", C.SCORER_STAGE_F_FROM)):
        if frm and day >= frm:
            out.append(s)
    return tuple(out)


def usable(scores, now: datetime):
    """(True, None) when the scores file may be used for a pass at `now`, else (False, reason)."""
    if scores is None:
        return False, "scores.json missing from the bundle"
    try:
        if scores.get("schema") != SCHEMA:
            return False, f"malformed: schema {scores.get('schema')!r}, expected {SCHEMA}"
        if not isinstance(scores.get("names"), dict) or not scores["names"]:
            return False, "malformed: no names"
        at = _utc(scores["as_of"])
        lb = scores["lookback"]
        budget = scores["budget"]
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        return False, f"malformed: {e!r}"
    age = (now - at).total_seconds() / 60
    if age > C.SCORES_MAX_AGE_MIN:
        return False, f"stale: as_of {scores['as_of']} is {age:.0f} min before the pass (limit {C.SCORES_MAX_AGE_MIN})"
    if age < -C.SCORES_MAX_AHEAD_MIN:
        return False, f"as_of {scores['as_of']} is {-age:.0f} min after the pass time"
    # User decision 2026-11-28: unhealthy feeds make the scorer write NEWS_UNAVAILABLE for every name,
    # which would freeze the pass on a scorer outage; the pass falls back to the routine instead.
    if not (scores.get("feeds") or {}).get("ok"):
        return False, f"feeds unhealthy (monitor heartbeat {(scores.get('feeds') or {}).get('monitor_heartbeat_at')})"
    if budget.get("tripped"):
        return False, f"budget guard tripped ({budget.get('month')}: ${budget.get('spent_usd')} of ${budget.get('cap_usd')})"
    start = (now.date() - timedelta(days=C.LOOKBACK_DAYS - 1)).isoformat()
    if lb.get("days") != C.LOOKBACK_DAYS or lb.get("start") != start or lb.get("end") != now.date().isoformat():
        return False, f"lookback {lb.get('start')}..{lb.get('end')} does not match the pass window {start}..{now.date()}"
    return True, None


# ---------------------------------------------------------------- earnings (Stage E)
_HOUR = {"am": 12, "bmo": 12, "dmh": 16, "pm": 21, "amc": 21}     # same table as monitor/r4.py


def _released(report_date, timing, now):
    d = date.fromisoformat(report_date)
    h = _HOUR.get((timing or "").lower(), 21)
    return datetime(d.year, d.month, d.day, h, tzinfo=timezone.utc) <= now


def _in_window(report_date, now):
    d = date.fromisoformat(report_date)
    return now.date() - timedelta(days=C.LOOKBACK_DAYS - 1) <= d <= now.date()


def earnings_from_scores(earnings: dict, names: dict, now: datetime, log: list) -> dict:
    """Stage E: for every name the scorer covers, its in-window, released detection becomes the earnings
    row (a home-listing detection carries no usable figures, so its actual is left empty and the rubric
    scores NEWS_UNAVAILABLE per 2.1(c)); a covered name whose routine row is in the window but has no
    detection loses the row. Names the scorer does not cover keep the routine's row. Same rule as the
    S4 replay's earnings layer (scripts/s4_replay.py swap_earnings)."""
    out = {k: (dict(v) if v else v) for k, v in earnings.items()}
    for sym in sorted(set(out) | {s for s in names if (names[s] or {}).get("earnings")}):
        if sym not in names:
            continue
        rh = out.get(sym)
        rh_in = bool(rh and rh.get("report_date") and _in_window(rh["report_date"], now)
                     and _released(rh["report_date"], rh.get("timing"), now))
        det = [d for d in (names[sym] or {}).get("earnings") or []
               if d.get("report_date") and _in_window(d["report_date"], now)
               and _released(d["report_date"], d.get("hour"), now)]
        if det:
            d = sorted(det, key=lambda x: x["report_date"])[-1]
            home = bool(d.get("finnhub_symbol"))
            row = {"report_date": d["report_date"],
                   "timing": "am" if (d.get("hour") or "").lower() in ("bmo", "am") else "pm",
                   "eps_actual": None if home else d.get("eps_actual"), "eps_estimate": d.get("eps_estimate"),
                   "verified": False}
            if rh_in or sym in out:
                log.append(f"{sym}: earnings row from the scorer's detection {row['report_date']} {row['timing']}"
                           + (" (home listing: no figures)" if home else ""))
            out[sym] = row
        elif rh_in:
            log.append(f"{sym}: routine's in-window report {rh['report_date']} dropped: the scorer covers {sym} "
                       "and detected no report")
            del out[sym]
    return out


# ---------------------------------------------------------------- labels (Stage F)
LABEL_KEYS = ("catalyst_type", "direction", "tier", "conflicting", "ambiguous", "same_report", "source",
              "event_date", "rationale")


def labels_from_scores(pool, names: dict, routine: dict, log: list):
    """Stage F: the scorer's label for every pool name it covers (its own coverage check already wrote
    NEWS_UNAVAILABLE where coverage is not verified). A pool name absent from the scores file keeps the
    routine's Stage 2 label, judged on the routine canary (user decision 2026-11-28: on 11-24 PM a
    watchlist gap made MSI and SPG NEWS_UNAVAILABLE, which may challenge on quant alone, and they
    replaced NVDA and ADP). Returns (labels, names that fell back to the routine)."""
    out, fell_back = {}, []
    for s in pool:
        lab = (names.get(s) or {}).get("label")
        if lab:
            out[s] = {k: lab.get(k) for k in LABEL_KEYS if k in lab}
        else:
            fell_back.append(s)
            if s in routine:
                out[s] = routine[s]
            log.append(f"{s}: not covered by the scorer -> routine label, routine canary (per-name FALLBACK)")
    return out, fell_back
