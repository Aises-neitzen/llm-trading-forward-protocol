"""Regime filter, SHADOW mode (approved 2026-11-22, `proposals/regime-filter-and-benchmark.md`; built 2026-11-25).

Book B only, NO TRADES. Each pass records what the filter would do, and the ledger carries a
counterfactual "filtered" mark of book B's real book, so the shadow review (>= 12-08) can compare
the filtered and unfiltered book on the same passes.

Rule ("SMA200 half out, with band"):
- From the last completed SPY daily close: go RISK-OFF when close < 0.98 x SMA200, back to RISK-ON
  when close > 1.01 x SMA200, otherwise keep the current state (hysteresis).
- RISK-ON = 100% in the normal book. RISK-OFF = 50% in the normal book, 50% in the T-bill sleeve (SGOV).
- The signal only moves when a NEW daily bar appears, so a PM pass (same last bar as the AM) and a
  closed day (no pass runs) never change it.

Inputs (bundle, both optional: a missing file never fails the pass, the state is carried):
- spy_daily.json: raw Robinhood get_equity_historicals output, SPY, interval day, >= 210 bars. The last
  bar must be the previous NYSE trading day, else STALE (state carried, no new signal).
- spy_fundamentals.json: raw get_equity_fundamentals output for SPY; its pe_ratio (trailing P/E) feeds
  the valuation-tilt SHADOW LOG only (T-bill yield > SPY earnings yield -> would be 75% T-bills).

Counterfactual mark (per execute pass): each leg the filtered book earns
    w x (book B real return) + (1 - w) x (T-bill accrual)
where w is the exposure in force at the start of the leg (the stock and ETF sleeves scale pro rata,
so the equity part earns exactly book B's real return). A change of exposure is applied at the
pass that executes it (AM Entry or PM), after the leg, and costs |dw| x 2 sides x 5bp. The T-bill
sleeve accrues TBILL_YIELD per calendar day between pass dates (SGOV tracks 0-3 month bills; its
price and monthly distributions are approximated by that accrual). Constant-mix rebalancing each
leg is a simplification, stated here and in the report.
"""
from __future__ import annotations

from datetime import date, timedelta

from . import config as C, market as M

SMA_N = 200
MIN_BARS = 210
ENTER_OFF = 0.98          # close below this x SMA200 -> RISK-OFF
EXIT_OFF = 1.01           # close above this x SMA200 -> RISK-ON
EXPOSURE = {"RISK-ON": 1.0, "RISK-OFF": 0.5}
TILT_EXPOSURE = 0.25      # shadow log only: RISK-OFF with T-bills yielding more than SPY's earnings yield
# 3-month T-bill yield, approximate (FRED DGS3MO 4.21% on 2026-11-02; the proposal's 4.2%). Update by hand.
TBILL_YIELD = 0.042
RULE = "regime-shadow v1 (SMA200 half out, band 0.98/1.01, SGOV sleeve; no trades)"


# ------------------------------------------------------------------ inputs
def parse_bars(raw):
    """Raw get_equity_historicals output (or a plain [{date, close}] list) -> sorted [(date, close)]."""
    if not raw:
        return []
    if isinstance(raw, dict):
        res = raw["data"]["results"] if "data" in raw else raw.get("results", raw.get("bars"))
        if isinstance(res, list) and res and isinstance(res[0], dict) and "bars" in res[0]:
            spy = [r for r in res if r.get("symbol", "SPY") == "SPY"]
            if not spy:
                raise ValueError("spy_daily.json holds no SPY series")
            bars = spy[0]["bars"]
        else:
            bars = res
    else:
        bars = raw
    out = {}
    for b in bars:
        if b.get("interpolated"):
            continue
        d = (b.get("date") or b["begins_at"])[:10]
        c = float(b.get("close") if b.get("close") is not None else b["close_price"])
        if c <= 0:
            raise ValueError(f"spy_daily.json: non-positive close on {d}")
        out[d] = c
    return sorted(out.items())


def parse_pe(raw):
    if not raw:
        return None
    res = raw["data"]["results"] if "data" in raw else raw.get("results", [raw])
    for r in res:
        if r.get("symbol", "SPY") == "SPY" and r.get("pe_ratio") not in (None, ""):
            pe = float(r["pe_ratio"])
            return pe if pe > 0 else None
    return None


def previous_trading_day(day):
    """The last NYSE session strictly before `day` (YYYY-MM-DD)."""
    d = date.fromisoformat(day) - timedelta(days=1)
    while d.weekday() >= 5 or d.isoformat() in M.HOLIDAYS:
        d -= timedelta(days=1)
    return d.isoformat()


# ------------------------------------------------------------------ signal
def sma(closes, n=SMA_N):
    if len(closes) < n:
        raise ValueError(f"need {n} closes for the SMA, have {len(closes)}")
    return sum(closes[-n:]) / n


def step(state, close, avg):
    """One daily update with hysteresis. Exactly on a boundary keeps the state."""
    if close < ENTER_OFF * avg:
        return "RISK-OFF"
    if close > EXIT_OFF * avg:
        return "RISK-ON"
    return state


def replay(closes, start="RISK-ON"):
    """State after walking the band over every day that has a full SMA window (used once, to seed)."""
    st = start
    for i in range(SMA_N - 1, len(closes)):
        st = step(st, closes[i], sum(closes[i - SMA_N + 1:i + 1]) / SMA_N)
    return st


def evaluate(spy_daily, spy_fund, day, prev):
    """The regime record for a research/full pass on `day`. Returns None when there is neither input
    nor a prior state (keeps replays of passes before the shadow started byte-identical)."""
    prev = prev or None
    bars = parse_bars(spy_daily)
    pe = parse_pe(spy_fund)
    want = previous_trading_day(day)
    carried = dict(state=prev["state"], asof_bar=prev["asof_bar"], close=prev["close"], sma200=prev["sma200"],
                   ratio=prev["ratio"]) if prev else None
    if not bars:
        if not prev:
            return None
        rec = dict(carried, status="NO_INPUT", note="spy_daily.json missing: state carried")
    elif len(bars) < MIN_BARS:
        if not prev:
            return dict(status="SHORT", note=f"{len(bars)} daily bars, need {MIN_BARS}: no state yet",
                        state=None, asof_bar=bars[-1][0], close=None, sma200=None, ratio=None)
        rec = dict(carried, status="SHORT", note=f"{len(bars)} daily bars, need {MIN_BARS}: state carried")
    elif bars[-1][0] != want:
        stale = f"last daily bar {bars[-1][0]}, expected {want}"
        if not prev:
            return dict(status="STALE", note=stale + ": no state yet", state=None, asof_bar=bars[-1][0],
                        close=None, sma200=None, ratio=None)
        rec = dict(carried, status="STALE", note=stale + ": state carried")
    else:
        closes = [c for _, c in bars]
        avg = sma(closes)
        close = closes[-1]
        if prev and prev.get("state") and prev.get("asof_bar") == bars[-1][0]:
            st, note = prev["state"], "no new daily bar since the last signal: state unchanged"
        elif prev and prev.get("state"):
            st = step(prev["state"], close, avg)
            note = ("SWITCH " + prev["state"] + " -> " + st) if st != prev["state"] else "inside or beyond the band: unchanged"
        else:
            st, note = replay(closes), f"first signal: state seeded by replaying the band over {len(closes)} closes"
        rec = dict(status="OK", note=note, state=st, asof_bar=bars[-1][0], close=close, sma200=avg,
                   ratio=close / avg)
    if rec.get("state"):
        rec["exposure"] = EXPOSURE[rec["state"]]
        rec["tilt"] = tilt(rec["state"], pe)
    return rec


def tilt(state, pe, tbill=TBILL_YIELD):
    """Valuation tilt, SHADOW LOG ONLY: never switches, only deepens a RISK-OFF the trend already made."""
    if pe is None:
        return dict(active=False, note="no SPY P/E in the bundle", tbill=tbill, earnings_yield=None,
                    would_exposure=EXPOSURE[state])
    ey = 1.0 / pe
    active = state == "RISK-OFF" and tbill > ey
    return dict(active=active, tbill=tbill, earnings_yield=ey, pe=pe,
                would_exposure=TILT_EXPOSURE if active else EXPOSURE[state],
                note=(f"T-bills {tbill:.2%} vs SPY trailing earnings yield {ey:.2%}"
                      + (" -> would hold 75% T-bills" if active else "")))


# ------------------------------------------------------------------ counterfactual mark
def scaled_book(values, exposure):
    """Pro-rata scaling of the real book's position values (cash included as '_cash') to `exposure`,
    with the rest in the T-bill sleeve. Totals are preserved exactly."""
    total = sum(values.values())
    out = {s: v * exposure for s, v in values.items()}
    out["SGOV"] = total - sum(out.values())
    return out


def advance(prev, plan_reg, prev_real, new_real, prev_pass, new_pass):
    """The ledger's regime record after an executing pass. None while the shadow has not started."""
    if not plan_reg and not prev:
        return None
    sig = plan_reg if plan_reg and plan_reg.get("state") else None
    if sig is None and not (prev and prev.get("state")):
        return None                                             # no usable signal yet (STALE/SHORT at start)
    base = sig or prev
    rec = {k: base.get(k) for k in ("state", "asof_bar", "close", "sma200", "ratio", "tilt")}
    rec["exposure"] = EXPOSURE[rec["state"]]
    rec["status"] = (plan_reg or {}).get("status", "NO_INPUT")
    rec["last_pass"] = new_pass
    if not prev or prev.get("filtered_mark") is None or not prev_real:
        rec.update(filtered_mark=new_real, filtered_start=new_pass, filtered_cost=0.0, leg=None)
        return rec
    w = prev["exposure"]
    days = (date.fromisoformat(new_pass[:10]) - date.fromisoformat(prev_pass[:10])).days
    r_b = new_real / prev_real - 1
    r_t = (1 + TBILL_YIELD) ** (days / 365.0) - 1
    mark = prev["filtered_mark"] * (1 + w * r_b + (1 - w) * r_t)
    cost = 0.0
    if rec["exposure"] != w:
        cost = mark * abs(rec["exposure"] - w) * 2 * C.COST_BPS_PER_SIDE / 1e4
        mark -= cost
    rec.update(filtered_mark=mark, filtered_start=prev["filtered_start"],
               filtered_cost=prev.get("filtered_cost", 0.0) + cost,
               leg=dict(exposure=w, book_return=r_b, tbill_return=r_t, days=days, switch_cost=cost))
    return rec


# ------------------------------------------------------------------ report
def plan_lines(r):
    if not r:
        return []
    o = ["## Regime filter (SHADOW — no trades)", f"Rule: {RULE}"]
    if r.get("state") is None:
        return o + [f"Status {r['status']}: {r['note']}"]
    o += [f"Status {r['status']}: {r['note']}",
          f"SPY close {r['close']:.2f} on {r['asof_bar']} vs SMA200 {r['sma200']:.2f} = {r['ratio']:.4f} "
          f"(RISK-OFF below {ENTER_OFF}, RISK-ON above {EXIT_OFF})",
          f"**State: {r['state']}** → would hold {r['exposure']:.0%} in the book, {1 - r['exposure']:.0%} in SGOV",
          f"Valuation tilt (log only): {r['tilt']['note']}"]
    return o


def run_lines(r, values):
    if not r:
        return []
    o = ["## Regime filter — counterfactual mark (SHADOW — no trades)",
         f"State {r['state']} (status {r['status']}), exposure {r['exposure']:.0%}; filtered book since "
         f"{r['filtered_start']}: **${r['filtered_mark']:,.2f}** (switch costs ${r['filtered_cost']:.2f})"]
    leg = r.get("leg")
    if leg:
        o.append(f"Leg: exposure {leg['exposure']:.0%} × book {leg['book_return']:+.4%} + "
                 f"{1 - leg['exposure']:.0%} × T-bills {leg['tbill_return']:+.4%} ({leg['days']} d at "
                 f"{TBILL_YIELD:.1%}); switch cost ${leg['switch_cost']:.2f}")
    sb = scaled_book(values, r["exposure"])
    o += ["", "| Symbol | real $ | filtered $ |", "|:-:|-:|-:|"]
    for s in sorted(values, key=lambda s: -values[s]):
        o.append(f"| {s} | {values[s]:,.2f} | {sb[s]:,.2f} |")
    o.append(f"| SGOV | — | {sb['SGOV']:,.2f} |")
    o.append("(Filtered holdings are real holdings scaled pro rata; constant mix each leg, approximation.)")
    return o
