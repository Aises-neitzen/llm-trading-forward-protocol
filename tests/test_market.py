"""Change #5: market-closed guard (NYSE calendar + quote last-trade times). Built 2026-11-18."""
import json
import os
from datetime import date, timedelta

import pytest

from engine import __main__ as E, ledger as L, market as M
from tests.test_pipeline import BUNDLE, bundle, root  # noqa: F401  (root is a fixture)


# ------------------------------------------------------------------ calendar table
def test_calendar_table_is_consistent():
    for d in M.HOLIDAYS | set(M.EARLY_CLOSE_UTC):
        assert date.fromisoformat(d).weekday() < 5, f"{d} falls on a weekend"
    assert not M.HOLIDAYS & set(M.EARLY_CLOSE_UTC)
    per_year = {y: sum(d.startswith(y) for d in M.HOLIDAYS) for y in ("2026", "2027", "2028")}
    assert per_year == {"2026": 10, "2027": 10, "2028": 9}          # 2028: Jan 1 is a Saturday, none observed
    # every early close is 1:00 pm ET: 18:00 UTC under EST (Nov/Dec), 17:00 UTC under EDT (July)
    assert all(v == ("17:00" if d[5:7] == "07" else "18:00") for d, v in M.EARLY_CLOSE_UTC.items())


@pytest.mark.parametrize("now,kind,is_open", [
    # Thanksgiving 2026: every pass stops
    ("2026-11-26T12:04:00Z", "research", False), ("2026-11-26T14:32:00Z", "entry", False),
    ("2026-11-26T18:03:00Z", "full", False),
    # Fri 11-27 early close (1:00 pm ET = 18:00 UTC): AM research and AM Entry run, the 18:00 PM does not
    ("2026-11-27T12:04:00Z", "research", True), ("2026-11-27T14:32:00Z", "entry", True),
    ("2026-11-27T18:00:00Z", "full", False), ("2026-11-27T18:03:00Z", "full", False),
    ("2026-11-27T17:59:00Z", "full", True),
    # Christmas Eve 2026 early close, Christmas Day closed
    ("2026-12-24T18:02:00Z", "full", False), ("2026-12-24T14:32:00Z", "entry", True),
    ("2026-12-25T12:04:00Z", "research", False),
    # ordinary days and weekends
    ("2026-11-18T18:03:00Z", "full", True), ("2026-11-25T18:03:00Z", "full", True),
    ("2026-11-28T12:00:00Z", "research", False),
    # 2028-07-03 early close is 17:00 UTC (EDT): the 18:00 PM stops, the 13:31 AM Entry runs
    ("2028-07-03T18:01:00Z", "full", False), ("2028-07-03T13:32:00Z", "entry", True),
    ("2027-12-24T12:04:00Z", "research", False),                     # Christmas observed on Friday
])
def test_status(now, kind, is_open):
    assert M.status(now, kind)[0] is is_open


def test_calendar_end_is_a_failure_not_a_silent_open():
    with pytest.raises(M.CalendarExpired):
        M.status("2029-01-02T12:00:00Z", "research")


def test_weekdays_in_2026_q4_match_known_sessions():
    """Count NYSE sessions Nov 16 - Dec 31 2026: 34 weekdays minus Thanksgiving and Christmas = 32."""
    d, n = date(2026, 11, 16), 0
    while d <= date(2026, 12, 31):
        n += M.status(f"{d.isoformat()}T12:05:00Z", "research")[0]
        d += timedelta(days=1)
    assert n == 32


# ------------------------------------------------------------------ quote last-trade times
SYMS = ["SPY", "AAA", "BBB", "CCC", "DDD"]


def _times(day, stale=()):
    return {s: (f"2026-11-25T20:59:58Z" if s in stale else f"{day}T14:31:05.12345Z") for s in SYMS}


def test_fresh_quotes_pass():
    assert M.check_quote_times(_times("2026-11-27"), "2026-11-27", SYMS) == []


def test_stale_spy_means_closed():
    with pytest.raises(M.MarketClosed, match="SPY last traded"):
        M.check_quote_times(_times("2026-11-26", stale=["SPY"]), "2026-11-26", SYMS)


def test_mostly_stale_means_closed():
    with pytest.raises(M.MarketClosed, match="3 of 5"):
        M.check_quote_times(_times("2026-11-27", stale=["AAA", "BBB", "CCC"]), "2026-11-27", SYMS)


def test_one_stale_name_is_only_a_warning():
    w = M.check_quote_times(_times("2026-11-27", stale=["DDD"]), "2026-11-27", SYMS)
    assert len(w) == 1 and w[0].startswith("DDD last traded")


def test_missing_time_is_an_input_error():
    t = _times("2026-11-27")
    del t["BBB"]
    with pytest.raises(ValueError, match="BBB"):
        M.check_quote_times(t, "2026-11-27", SYMS)


# ------------------------------------------------------------------ CLI, end to end on the 11-12 PM bundle
def _set_now(tmp_path, now):
    (tmp_path / "bundle" / "meta.json").write_text(json.dumps({"now": now}))


def test_simulated_thanksgiving_every_session_stops_and_ledger_is_untouched(root, tmp_path):  # noqa: F811
    b = bundle(tmp_path, meta={"now": "2026-11-26T12:04:00Z"})
    state = root / "ledger" / "state.json"
    before = state.read_bytes()
    assert E.main(["market-check", "--for", "research", "--bundle", b, "--root", str(root)]) == 3
    assert E.main(["prepare", "--bundle", b, "--root", str(root)]) == 3
    assert E.main(["research", "--bundle", b, "--root", str(root)]) == 3
    _set_now(tmp_path, "2026-11-26T14:32:00Z")
    assert E.main(["entry-worklist", "--bundle", b, "--root", str(root)]) == 3
    assert E.main(["entry", "--bundle", b, "--root", str(root)]) == 3
    _set_now(tmp_path, "2026-11-26T18:03:00Z")
    assert E.main(["full", "--bundle", b, "--root", str(root)]) == 3
    assert state.read_bytes() == before
    assert not (root / "ledger" / "plans" / "2026-11-26-AM.json").exists()
    assert not (root / "ledger" / "history" / "2026-11-26-PM.json").exists()
    notes = sorted(p.name for p in (root / "reports").iterdir())
    assert notes == ["llmv2-CLOSED-2026-11-26-AM-entry.md", "llmv2-CLOSED-2026-11-26-AM-research.md",
                     "llmv2-CLOSED-2026-11-26-PM.md"]                # no FAILURE note: closed is not a failure
    txt = (root / "reports" / "llmv2-CLOSED-2026-11-26-PM.md").read_text(encoding="utf-8")
    assert "NYSE holiday" in txt and L.load(str(state))["sha256"][:16] in txt


def test_early_close_pm_stops_but_market_check_is_open_in_the_morning(root, tmp_path):  # noqa: F811
    b = bundle(tmp_path, meta={"now": "2026-11-27T12:04:00Z"})
    assert E.main(["market-check", "--for", "research", "--bundle", b, "--root", str(root)]) == 0
    _set_now(tmp_path, "2026-11-27T14:32:00Z")
    assert E.main(["market-check", "--for", "entry", "--bundle", b, "--root", str(root)]) == 0
    _set_now(tmp_path, "2026-11-27T18:02:00Z")
    before = (root / "ledger" / "state.json").read_bytes()
    assert E.main(["market-check", "--for", "full", "--bundle", b, "--root", str(root)]) == 3
    assert E.main(["full", "--bundle", b, "--root", str(root)]) == 3
    assert (root / "ledger" / "state.json").read_bytes() == before
    assert "early-close" in (root / "reports" / "llmv2-CLOSED-2026-11-27-PM.md").read_text(encoding="utf-8")


def _research_then_quotes(root, tmp_path, day):
    b = bundle(tmp_path, meta={"now": f"{day}T12:05:00Z"})
    assert E.main(["research", "--bundle", b, "--root", str(root)]) == 0
    _set_now(tmp_path, f"{day}T14:32:00Z")
    quotes = json.load(open(os.path.join(BUNDLE, "quotes.json")))
    return b, {s: f"{day}T14:31:30Z" for s in quotes}


def test_entry_from_11_19_needs_quote_times(root, tmp_path):  # noqa: F811
    b, _ = _research_then_quotes(root, tmp_path, "2026-11-19")
    before = (root / "ledger" / "state.json").read_bytes()
    assert E.main(["entry", "--bundle", b, "--root", str(root)]) == 2
    assert "quote_times.json" in (root / "reports" / "llmv2-FAILURE-2026-11-19-AM.md").read_text(encoding="utf-8")
    assert (root / "ledger" / "state.json").read_bytes() == before


def test_entry_with_fresh_quote_times_runs(root, tmp_path):  # noqa: F811
    b, times = _research_then_quotes(root, tmp_path, "2026-11-19")
    (tmp_path / "bundle" / "quote_times.json").write_text(json.dumps(times))
    assert E.main(["entry", "--bundle", b, "--root", str(root)]) == 0
    assert L.load(str(root / "ledger" / "state.json"))["pass_id"] == "2026-11-19-AM"


def test_unlisted_closure_caught_by_stale_spy(root, tmp_path):  # noqa: F811
    """A closure the table doesn't know (e.g. a day of mourning): SPY's last trade is yesterday's."""
    b, times = _research_then_quotes(root, tmp_path, "2026-11-19")
    times["SPY"] = "2026-11-18T20:59:59Z"
    (tmp_path / "bundle" / "quote_times.json").write_text(json.dumps(times))
    before = (root / "ledger" / "state.json").read_bytes()
    assert E.main(["entry", "--bundle", b, "--root", str(root)]) == 3
    assert (root / "ledger" / "state.json").read_bytes() == before
    assert (root / "reports" / "llmv2-CLOSED-2026-11-19-AM-entry.md").exists()


def test_one_stale_quote_is_reported_not_blocking(root, tmp_path):  # noqa: F811
    b, times = _research_then_quotes(root, tmp_path, "2026-11-19")
    times["RELX"] = "2026-11-18T20:59:59Z"
    (tmp_path / "bundle" / "quote_times.json").write_text(json.dumps(times))
    assert E.main(["entry", "--bundle", b, "--root", str(root)]) == 0
    md = (root / "reports" / "llmv2-run-2026-11-19-AM.md").read_text(encoding="utf-8")
    assert "RELX last traded 2026-11-18T20:59:59Z, before 2026-11-19" in md


def test_passes_before_11_19_replay_without_quote_times(root, tmp_path):  # noqa: F811
    """Every audited pass so far has no quote_times.json; replays must still run unchanged."""
    assert E.main(["full", "--bundle", bundle(tmp_path), "--root", str(root)]) == 0
