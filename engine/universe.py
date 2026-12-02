"""universe-exit v1: classify held names that are absent from the scan rows."""
from __future__ import annotations

# Track A scan filters (get_scans, 2026-11-12). Band split per change #4: 70-200B and >200B.
FILTERS = {
    "mcap": (">", 70e9), "volume": (">", 5e5), "last": (">", 5.0), "fpe": ("between", (0.0, 40.0)),
    "ema50": (">", 0.0), "ema200": (">", 0.0), "adx": (">=", 0.0),
}


def check(field, value):
    op, ref = FILTERS[field]
    if value is None:
        return None
    if op == ">":
        return value > ref
    if op == ">=":
        return value >= ref
    lo, hi = ref
    return lo <= value <= hi


def classify(sym, fundamentals, scans, prior_count):
    """fundamentals: {field: value} from get_equity_fundamentals/technicals (None if unavailable).
    scans: [{"truncated": bool, "last_mcap": float}] for this pass."""
    fails, unknown = [], []
    for f in FILTERS:
        ok = check(f, fundamentals.get(f))
        if ok is None:
            unknown.append(f)
        elif not ok:
            fails.append((f, fundamentals.get(f)))
    if fails:
        tag, count = "UNIVERSE-OUT", prior_count + 1
        if count >= 2:
            tag = "UNIVERSE-EXIT"
        return dict(tag=tag, count=count, filter=f"{fails[0][0]}={fails[0][1]}")
    mcap = fundamentals.get("mcap")
    if not unknown and mcap is not None and any(s["truncated"] and mcap < s["last_mcap"] for s in scans):
        return dict(tag="SCAN-TRUNCATED", count=0, filter="none")
    if unknown:
        return dict(tag="SCAN-GAP (unverified)", count=0, filter="unavailable: " + ",".join(unknown))
    return dict(tag="SCAN-GAP", count=0, filter="none")
