"""Market-closed guard (change #5, built 2026-11-18). Bug fix under the chapter-2 window rules.

Two independent checks, so a pass never trades on a day the market is shut:

1. CALENDAR (status): the official NYSE holiday and early-close calendar (NYSE Group release,
   2025-12-23, covering 2026-2028). A full closure stops every session. On an early-close day
   (1:00 pm ET) a session whose start time is at or after the close stops; the AM research and
   AM Entry still run, the 18:00 UTC PM pass does not. Weekends stop everything. A date past the
   end of the table is a FAILURE, never a silent "open", so the table cannot quietly expire.

2. QUOTES (check_quote_times): the backstop for closures the table cannot know (an unscheduled
   closure, a national day of mourning). The routine records each quote's venue_last_trade_time.
   If SPY, or more than half of the execution symbols, last traded before the pass date, the
   market is treated as closed. A few stale names on an open day only produce warnings.

A closed market is not a failure: the engine writes a CLOSED note, leaves the ledger untouched and
exits 3 ("expected no-trade" for O1).
"""
from __future__ import annotations

from datetime import datetime, timezone

# NYSE full-day closures (NYSE Group 2026-2028 calendar).
HOLIDAYS = frozenset({
    # 2026
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19",
    "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25",
    # 2027
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18",
    "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
    # 2028 (no New Year's Day holiday observed: Jan 1 is a Saturday)
    "2028-01-17", "2028-02-21", "2028-04-14", "2028-05-29", "2028-06-19", "2028-07-04",
    "2028-09-04", "2028-11-23", "2028-12-25",
})
# Early closes at 1:00 pm ET, written in UTC (18:00 in winter/EST, 17:00 in summer/EDT).
EARLY_CLOSE_UTC = {
    "2026-11-27": "18:00", "2026-12-24": "18:00",
    "2027-11-26": "18:00",
    "2028-07-03": "17:00", "2028-11-24": "18:00",
}
COVERED_FROM, COVERED_THROUGH = "2026-01-01", "2028-12-31"

# Sessions whose start must be before the close (they price trades); research only needs an open day.
EXECUTING = ("entry", "full")
# Passes on or after this date must carry quote_times.json (the routines write it from 2026-11-19).
# Earlier passes have none, so their replays are unaffected.
QUOTE_TIMES_FROM = "2026-11-19"
STALE_SHARE_CLOSED = 0.5          # more than this share of execution quotes dated before the pass day


class MarketClosed(Exception):
    """The market is closed for this pass: no trades, ledger untouched, exit 3."""


class CalendarExpired(Exception):
    """The pass date is outside the holiday table: extend HOLIDAYS / EARLY_CLOSE_UTC."""


def _utc(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)


def status(now, kind):
    """(open?, reason) for a pass of `kind` (research | entry | full) starting at `now` (ISO UTC)."""
    t = _utc(now)
    d = t.date().isoformat()
    if not COVERED_FROM <= d <= COVERED_THROUGH:
        raise CalendarExpired(f"market calendar covers {COVERED_FROM}..{COVERED_THROUGH}, not {d}: "
                              "extend engine/market.py from the NYSE holiday calendar")
    if t.weekday() >= 5:
        return False, f"{d} is a {t.strftime('%A')}: the market is closed"
    if d in HOLIDAYS:
        return False, f"{d} is an NYSE holiday: the market is closed all day"
    close = EARLY_CLOSE_UTC.get(d)
    if close and kind in EXECUTING and t.strftime("%H:%M") >= close:
        return False, (f"{d} is an NYSE early-close day (1:00 pm ET = {close} UTC) and this {kind} pass "
                       f"starts at {t.strftime('%H:%M')} UTC, after the close")
    return True, f"{d} open" + (f" (early close {close} UTC)" if close else "")


def check_quote_times(times, day, symbols):
    """Backstop against an unlisted closure. Returns warnings; raises MarketClosed or ValueError."""
    missing = sorted(s for s in symbols if not times.get(s))
    if missing:
        raise ValueError(f"quote_times.json has no venue_last_trade_time for: {', '.join(missing)}")
    stale = sorted(s for s in symbols if _utc(times[s]).date().isoformat() < day)
    if "SPY" in stale:
        raise MarketClosed(f"SPY last traded at {times['SPY']}, before {day}: the market appears closed "
                           "(no session today). Quotes are from an earlier day; no trades.")
    if len(stale) > STALE_SHARE_CLOSED * len(symbols):
        raise MarketClosed(f"{len(stale)} of {len(symbols)} execution quotes last traded before {day}: "
                           "the market appears closed. No trades.")
    return [f"{s} last traded {times[s]}, before {day}: priced at that stale trade (observe only)" for s in stale]


def closed_note(name, reason, sha):
    return (f"# LLM Portfolio — MARKET CLOSED — {name}\n\n{reason}\n\n"
            f"Expected no-trade (change #5 market-closed guard). Both books unchanged from ledger "
            f"`{(sha or '?')[:16]}`. No trades, no plan.\n")


def closed_name(day, kind):
    return {"research": f"{day}-AM-research", "entry": f"{day}-AM-entry", "full": f"{day}-PM"}[kind]
