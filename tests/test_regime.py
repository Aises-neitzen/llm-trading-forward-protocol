"""Regime filter SHADOW (built 2026-11-25): band hysteresis, boundaries, carried state, closed days,
stale/missing input, pro-rata scaling, the counterfactual mark, and the pipeline wiring (no trades)."""
import csv
import json
import os
from datetime import date, timedelta

import pytest

from engine import __main__ as E, ledger as L, regime as RG
from tests.test_pipeline import REPO, bundle, root  # noqa: F401  (root is a fixture)

CSV = os.path.join(REPO, "tests", "data", "spy_daily_20251226_20261124.csv")
REAL = [(r["date"], float(r["close"])) for r in csv.DictReader(open(CSV))]


def raw(series):
    """Shape of a Robinhood get_equity_historicals response."""
    return {"data": {"results": [{"symbol": "SPY", "interval": "day", "bars": [
        {"begins_at": f"{d}T00:00:00Z", "close_price": f"{c:.6f}", "session": "reg"} for d, c in series]}]}}


def trading_days(end, n):
    out, d = [], date.fromisoformat(end)
    while len(out) < n:
        if d.weekday() < 5 and d.isoformat() not in RG.M.HOLIDAYS:
            out.append(d.isoformat())
        d -= timedelta(days=1)
    return out[::-1]


def flat_then(last_close, end="2026-11-24", n=210, level=100.0):
    """n-1 flat closes at `level`, then one close: the SMA is (199*level + last)/200."""
    days = trading_days(end, n)
    return [(d, level) for d in days[:-1]] + [(days[-1], last_close)]


# ------------------------------------------------------------------ hand calculation on real data
def test_real_spy_matches_hand_calculation():
    closes = [c for _, c in REAL]
    assert len(REAL) == 230
    assert RG.sma(closes[:REAL.index(("2026-11-20", 689.81)) + 1]) == pytest.approx(732.76, abs=0.01)
    r = RG.evaluate(raw(REAL), None, "2026-11-25", None)
    assert r["status"] == "OK" and r["asof_bar"] == "2026-11-24"
    assert r["sma200"] == pytest.approx(733.04, abs=0.01) and r["ratio"] == pytest.approx(0.9805, abs=1e-4)
    assert r["state"] == "RISK-OFF" and r["exposure"] == 0.5      # entered 11-19 (0.977), still inside the band


def test_real_spy_state_path():
    """Walk day by day: RISK-ON through 11-18 (0.9968 is inside the band), RISK-OFF from 11-19."""
    st = RG.replay([c for _, c in REAL[:REAL.index(("2026-11-18", 730.20)) + 1]])
    assert st == "RISK-ON"
    st = RG.replay([c for _, c in REAL[:REAL.index(("2026-11-19", 715.87)) + 1]])
    assert st == "RISK-OFF"


# ------------------------------------------------------------------ band and boundaries
@pytest.mark.parametrize("prev,ratio,expect", [
    ("RISK-ON", 0.9799, "RISK-OFF"), ("RISK-ON", 0.98, "RISK-ON"), ("RISK-ON", 0.99, "RISK-ON"),
    ("RISK-OFF", 1.0, "RISK-OFF"), ("RISK-OFF", 1.01, "RISK-OFF"), ("RISK-OFF", 1.0101, "RISK-ON"),
    ("RISK-ON", 1.2, "RISK-ON"), ("RISK-OFF", 0.5, "RISK-OFF"),
])
def test_band_hysteresis_and_exact_boundaries(prev, ratio, expect):
    assert RG.step(prev, ratio * 700.0, 700.0) == expect


def test_signal_switches_only_on_a_new_bar_and_state_is_carried():
    off = RG.evaluate(raw(flat_then(97.0)), None, "2026-11-25", None)
    assert off["state"] == "RISK-OFF"
    # Same last bar again (the PM pass): unchanged even though the data would be read the same way.
    pm = RG.evaluate(raw(flat_then(97.0)), None, "2026-11-25", off)
    assert pm["state"] == "RISK-OFF" and "no new daily bar" in pm["note"]
    # Next day, inside the band (ratio ~1.0): the carried RISK-OFF holds.
    nxt = RG.evaluate(raw(flat_then(100.5, end="2026-11-25")), None, "2026-11-27", off)
    assert nxt["status"] == "OK" and nxt["state"] == "RISK-OFF"
    # Above 1.01 x SMA: back to RISK-ON.
    on = RG.evaluate(raw(flat_then(103.0, end="2026-11-25")), None, "2026-11-27", off)
    assert on["state"] == "RISK-ON" and on["note"].startswith("SWITCH RISK-OFF -> RISK-ON")


def test_closed_day_previous_trading_day_skips_thanksgiving_and_weekends():
    assert RG.previous_trading_day("2026-11-27") == "2026-11-25"     # Thanksgiving 11-26 skipped
    assert RG.previous_trading_day("2026-11-30") == "2026-11-27"     # weekend
    assert RG.previous_trading_day("2026-11-25") == "2026-11-24"
    # Fri 11-27 research with the last bar 11-25 is fresh, not stale.
    r = RG.evaluate(raw(flat_then(97.0, end="2026-11-25")), None, "2026-11-27", None)
    assert r["status"] == "OK"


def test_stale_short_and_missing_inputs_carry_the_state():
    prev = RG.evaluate(raw(flat_then(97.0)), None, "2026-11-25", None)
    stale = RG.evaluate(raw(flat_then(103.0, end="2026-11-23")), None, "2026-11-25", prev)
    assert stale["status"] == "STALE" and stale["state"] == "RISK-OFF"
    short = RG.evaluate(raw(flat_then(103.0, n=150)), None, "2026-11-25", prev)
    assert short["status"] == "SHORT" and short["state"] == "RISK-OFF"
    missing = RG.evaluate({}, None, "2026-11-25", prev)
    assert missing["status"] == "NO_INPUT" and missing["state"] == "RISK-OFF"
    assert RG.evaluate({}, None, "2026-11-25", None) is None         # before the shadow starts: nothing
    first_stale = RG.evaluate(raw(flat_then(97.0, end="2026-11-20")), None, "2026-11-25", None)
    assert first_stale["status"] == "STALE" and first_stale["state"] is None


def test_interpolated_bars_are_ignored():
    series = flat_then(97.0)
    r = raw(series)
    r["data"]["results"][0]["bars"].append({"begins_at": "2026-11-25T00:00:00Z", "close_price": "50",
                                             "interpolated": True})
    assert RG.parse_bars(r)[-1] == ("2026-11-24", 97.0)


# ------------------------------------------------------------------ valuation tilt (log only)
def test_valuation_tilt_is_log_only():
    fund = {"data": {"results": [{"symbol": "SPY", "pe_ratio": "30.0"}]}}     # earnings yield 3.33% < 4.2%
    r = RG.evaluate(raw(flat_then(97.0)), fund, "2026-11-25", None)
    assert r["tilt"]["active"] and r["tilt"]["would_exposure"] == 0.25 and r["exposure"] == 0.5
    on = RG.evaluate(raw(flat_then(103.0)), fund, "2026-11-25", None)
    assert not on["tilt"]["active"]                                  # never acts in RISK-ON
    cheap = RG.evaluate(raw(flat_then(97.0)), {"data": {"results": [{"symbol": "SPY", "pe_ratio": "22.05"}]}},
                        "2026-11-25", None)
    assert not cheap["tilt"]["active"]                               # 4.53% > 4.2%


# ------------------------------------------------------------------ pro-rata scaling and the mark
def test_pro_rata_scaling_preserves_total_and_weights():
    vals = {"MPC": 1259.71, "XLV": 530.45, "NVDA": 224.64, "_cash": 10.0}
    sb = RG.scaled_book(vals, 0.5)
    assert sum(sb.values()) == pytest.approx(sum(vals.values()), abs=1e-9)
    assert sb["SGOV"] == pytest.approx(sum(vals.values()) / 2)
    assert sb["MPC"] / sb["XLV"] == pytest.approx(vals["MPC"] / vals["XLV"])
    assert RG.scaled_book(vals, 1.0)["SGOV"] == pytest.approx(0.0, abs=1e-9)


def test_counterfactual_mark_legs_and_switch_cost():
    off = dict(state="RISK-OFF", exposure=0.5, asof_bar="2026-11-24", close=1, sma200=1, ratio=1, tilt={},
               status="OK")
    start = RG.advance(None, off, None, 9484.03, "2026-11-24-PM", "2026-11-25-AM")
    assert start["filtered_mark"] == 9484.03 and start["filtered_start"] == "2026-11-25-AM"
    # Same-day leg AM -> PM: book -1%, 0 days of T-bill accrual, half exposure -> -0.5%.
    pm = RG.advance(start, off, 9484.03, 9484.03 * 0.99, "2026-11-25-AM", "2026-11-25-PM")
    assert pm["filtered_mark"] == pytest.approx(9484.03 * 0.995)
    # Overnight leg (2 calendar days over Thanksgiving) and a switch to RISK-ON at this pass.
    on = dict(off, state="RISK-ON", exposure=1.0)
    nxt = RG.advance(pm, on, 9484.03 * 0.99, 9484.03 * 0.99 * 1.02, "2026-11-25-PM", "2026-11-27-AM")
    acc = (1.042) ** (2 / 365) - 1
    pre = pm["filtered_mark"] * (1 + 0.5 * 0.02 + 0.5 * acc)
    cost = pre * 0.5 * 2 * 5 / 1e4
    assert nxt["leg"]["exposure"] == 0.5 and nxt["leg"]["days"] == 2
    assert nxt["filtered_mark"] == pytest.approx(pre - cost) and nxt["filtered_cost"] == pytest.approx(cost)
    assert nxt["exposure"] == 1.0
    assert RG.advance(None, None, 1, 1, "a", "b") is None


# ------------------------------------------------------------------ pipeline wiring
def _real_raw_for(day_close_end="2026-11-12"):
    """Real SPY closes up to 11-12 (the fixture bundle's pass date is 11-12; previous trading day 11-11)."""
    upto = [x for x in REAL if x[0] <= "2026-11-11"]
    return raw(upto)


def test_pipeline_full_pass_records_regime_without_trading(root, tmp_path):
    plain_root = tmp_path / "plain"
    import shutil
    shutil.copytree(root, plain_root)
    # Same pass without the regime inputs: decisions and positions must be identical.
    assert E.main(["full", "--bundle", bundle(tmp_path / "a"), "--root", str(plain_root)]) == 0
    b = bundle(tmp_path / "b", spy_daily=_real_raw_for(), spy_fundamentals={"data": {"results": [
        {"symbol": "SPY", "pe_ratio": "22.05"}]}})
    assert E.main(["full", "--bundle", b, "--root", str(root)]) == 0
    st = L.load(str(root / "ledger" / "state.json"))
    plain = L.load(str(plain_root / "ledger" / "state.json"))
    assert st["books"] == plain["books"]                                   # shadow: no trades, no change
    reg = st["regime"]
    assert reg["state"] == "RISK-ON" and reg["asof_bar"] == "2026-11-11"   # 11-11: 759.81, well above SMA
    assert reg["filtered_mark"] == pytest.approx(st["marks"]["real"])
    assert "regime" not in plain                                          # no input, no prior: key omitted
    md = (root / "reports" / "llmv2-run-2026-11-12-PM.md").read_text(encoding="utf-8")
    assert "## Regime filter (SHADOW — no trades)" in md and "counterfactual mark" in md
    assert "Regime filter" not in (plain_root / "reports" / "llmv2-run-2026-11-12-PM.md").read_text(encoding="utf-8")


def test_pipeline_bad_regime_input_never_fails_the_pass(root, tmp_path):
    b = bundle(tmp_path, spy_daily={"data": {"results": [{"symbol": "SPY", "bars": [
        {"begins_at": "2026-11-11T00:00:00Z", "close_price": "-1"}]}]}})
    assert E.main(["full", "--bundle", b, "--root", str(root)]) == 0
    st = L.load(str(root / "ledger" / "state.json"))
    assert "regime" not in st                                              # ERROR with no prior: no state
