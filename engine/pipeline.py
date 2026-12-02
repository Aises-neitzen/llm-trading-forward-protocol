"""One pass, end to end: validated inputs in, decision + new ledger + readable report out.

Sessions:
  research  AM, before the open: decide only, write a plan (no prices, no ledger change)
  entry     AM Entry at the open: execute today's plan against the ledger at open quotes
  full      PM: decide and execute with live quotes
"""
from __future__ import annotations

import glob
import json
import os
from datetime import date, datetime

from . import config as C, decide as D, execute as X, ledger as L, market as M, news as N, quant as Q, \
    regime as RG, scores as SC, universe as U


RH_ROW_CAP = 200          # run_scan returns at most 200 rows


def prepare(bundle_dir, state):
    """Step 1 of a pass: from the raw scans alone, list exactly what the model must fetch next."""
    scans = [Q.load_scan(p) for p in sorted(glob.glob(os.path.join(bundle_dir, "scans", "*.json")))]
    if not scans:
        raise PassFailure("no scan results in bundle/scans")
    rows, _ = Q.dedup([r for s in scans for r in s["rows"]])
    quant = Q.stage1a(rows)
    top25 = Q.top_n(quant)
    real_held = L.held(state["books"]["real"], "Stock")
    shadow_held = L.held(state["books"]["shadow"], "Stock")
    pool = top25 + [s for s in real_held if s in quant and s not in top25]
    held_all = sorted(set(L.held(state["books"]["real"], "Stock")) | set(shadow_held))
    return {
        "news_and_earnings": pool,
        "fundamentals_for_universe_exit": sorted(s for s in held_all if s not in quant),
        "sectors_needed": sorted(set(pool) | set(held_all)),
        "quotes_for_execution": sorted(set(state["books"]["real"]["positions"])
                                       | set(state["books"]["shadow"]["positions"]) | set(top25)
                                       | set(C.ETF_UNIVERSE) | {"SPY"}),
        "etfs": list(C.ETF_UNIVERSE),
        "scans": [dict(scan_id=s["scan_id"], rows=len(s["rows"]), total=s["total_items"]) for s in scans],
    }


class PassFailure(Exception):
    """Stop the pass, write a failure note, leave both books unchanged."""


def _read(path, default=None):
    if not os.path.exists(path):
        if default is None:
            raise PassFailure(f"missing input {os.path.basename(path)}")
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_bundle(d):
    scans = [Q.load_scan(p) for p in sorted(glob.glob(os.path.join(d, "scans", "*.json")))]
    if not scans:
        raise PassFailure("no scan results in bundle")
    earnings = {}
    cal = os.path.join(d, "earnings_calendar.json")
    if os.path.exists(cal):
        earnings = calendar_to_earnings(_read(cal))
    for s, v in _read(os.path.join(d, "earnings.json"), {}).items():
        earnings[s] = dict(earnings.get(s) or {}, **v) if v else earnings.get(s)
    return dict(
        meta=_read(os.path.join(d, "meta.json")),
        earnings_swept=os.path.exists(cal),
        scans=scans,
        etfs=_read(os.path.join(d, "etfs.json"), []),
        quotes=_read(os.path.join(d, "quotes.json"), {}),
        news=_read(os.path.join(d, "news.json"), {}),
        earnings=earnings,
        sectors=_read(os.path.join(d, "sectors.json"), {}),
        universe=_read(os.path.join(d, "universe.json"), {}),
        # Regime shadow inputs (2026-11-25): optional, a missing file only carries the regime state.
        spy_daily=_read(os.path.join(d, "spy_daily.json"), {}),
        spy_fund=_read(os.path.join(d, "spy_fundamentals.json"), {}),
        # R2 (2026-11-28): the scorer's scores file, copied by the routine from monitor-data. Optional:
        # without it the pass runs on the routine's Stage 2 (FALLBACK when a stage flag is on).
        scores=_read_optional(os.path.join(d, "scores.json")),
    )


def _read_optional(path):
    """JSON file or None if absent; an unreadable file is returned as a marker that `scores.usable` rejects."""
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except ValueError as e:
        return {"schema": f"unreadable ({e})"}


def calendar_to_earnings(raw):
    """Raw get_earnings_calendar output (look-back window) -> {symbol: report}. A symbol absent
    from the calendar has no report in the window; that absence is itself the sweep result."""
    res = raw["data"]["results"] if "data" in raw else raw["results"]
    out = {}
    for e in res:
        rep = dict(report_date=e["report"]["date"], timing=e["report"].get("timing"),
                   eps_estimate=None if e["eps"]["estimate"] is None else float(e["eps"]["estimate"]),
                   eps_actual=None if e["eps"]["actual"] is None else float(e["eps"]["actual"]),
                   verified=bool(e["report"].get("verified")))
        prev = out.get(e["symbol"])
        if prev is None or rep["report_date"] >= prev["report_date"]:
            out[e["symbol"]] = rep
    return out


# ------------------------------------------------------------------ research
def research(b, state, sectors_master, prior_quality=None, locks=None, scorer_stages=None):
    log, warn = [], []
    now = datetime.fromisoformat(b["meta"]["now"].replace("Z", "+00:00"))
    # ---- scans
    rows, scan_info = [], []
    for s in b["scans"]:
        n = len(s["rows"])
        if n == 0:
            raise PassFailure(f"scan {s['scan_id']} returned 0 rows")
        if n < min(s["total_items"], RH_ROW_CAP):
            raise PassFailure(f"scan {s['scan_id']} has {n} rows but Robinhood returns "
                              f"{min(s['total_items'], RH_ROW_CAP)}: rows were lost in transfer")
        trunc = s["total_items"] > n
        mc = [r["mcap"] for r in s["rows"] if r.get("mcap")]
        scan_info.append(dict(scan_id=s["scan_id"], rows=n, total=s["total_items"], truncated=trunc,
                              last_mcap=min(mc) if mc else 0.0))
        if trunc:
            warn.append(f"SCAN-TRUNCATED ({s['scan_id']}, {s['total_items'] - n} missing)")
        rows += s["rows"]
    rows, notes = Q.dedup(rows)
    dup = [n for n in notes if n.startswith("duplicate row")]
    log += [n for n in notes if not n.startswith("duplicate row")]
    if dup:
        log.append(f"{len(dup)} symbols appeared in more than one scan; first occurrence kept")
    # Coverage: the full scan is capped at 200 rows, so it is paired with a band scan of the smaller
    # names. If the union of the scans reaches the largest total_items, nothing is missing.
    need = max(s["total"] for s in scan_info)
    if any(s["truncated"] for s in scan_info) and len({r["symbol"] for s in b["scans"] for r in s["rows"]}) >= need:
        warn = [w for w in warn if not w.startswith("SCAN-TRUNCATED")]
        log.append(f"truncation covered: the scans together return all {need} matching names")
        for s in scan_info:
            s["truncated"] = False
    quant = Q.stage1a(rows)
    unscored = sorted(r["symbol"] for r in rows if r["symbol"] not in quant)
    if unscored:
        warn.append(f"rows missing a metric, not scored: {', '.join(unscored)}")
    top25 = Q.top_n(quant)

    # ---- screen guard (check B; check A holds by construction and is asserted)
    by_pe = sorted(quant, key=lambda s: quant[s]["fpe"])
    for a, bb in zip(by_pe, by_pe[1:]):
        if quant[bb]["fpe"] > quant[a]["fpe"] and quant[bb]["value"] > quant[a]["value"] + 1e-12:
            raise PassFailure(f"screen guard A: value rises with P/E ({a}, {bb})")
    if prior_quality:
        moved = [s for s in quant if s in prior_quality and abs(quant[s]["quality"] - prior_quality[s]) > 0.30]
        if len(moved) >= 2:
            raise PassFailure(f"screen guard B: quality moved > 0.30 for {', '.join(moved)}")

    # ---- sectors
    sectors = dict(sectors_master)
    for s, sec in b["sectors"].items():
        if s in sectors and sectors[s] != sec:
            warn.append(f"sector for {s} changed {sectors[s]} -> {sec} (model-supplied)")
        sectors[s] = sec

    # ---- universe exit (each book separately)
    def uni(book_name):
        book = state["books"][book_name]
        out = {}
        for s in L.held(book, "Stock"):
            if s in quant:
                continue
            f = b["universe"].get(s)
            if f is None:
                raise PassFailure(f"{book_name}: held {s} absent from scan and no fundamentals supplied")
            out[s] = U.classify(s, f, scan_info, book.get("universe", {}).get(s, 0))
        return out
    uni_real, uni_shadow = uni("real"), uni("shadow")

    # ---- news (real book pool)
    real_held = L.held(state["books"]["real"], "Stock")
    pool = top25 + [s for s in real_held if s in quant and s not in top25]
    health = b["news"].get("health", {})
    layer = health.get("layer", "DEGRADED")
    labels = b["news"].get("labels", {})
    earnings = b["earnings"]
    nlog, scored = [], {}
    # ---- R2 news source: the scorer behind the dated stage flags, else the routine's Stage 2
    stages = SC.stages_on(now.date().isoformat(), scorer_stages)
    scores = b.get("scores")
    scorer = None
    norm_layer, covered, fell_back = {}, set(), []
    if scores is not None or stages:
        ok, why = SC.usable(scores, now)
        names = scores["names"] if ok else {}
        if not stages:
            status, src = "SHADOW (stages off)", "routine canary"
        elif not ok:
            status, src = f"FALLBACK ({why})", "routine canary (FALLBACK)"
        else:
            status = "ON (stage " + ", ".join(stages) + ")"
            src = "scorer coverage" if "F" in stages else "routine canary"
            if "E" in stages:
                earnings = SC.earnings_from_scores(earnings, names, now, nlog)
                covered = set(names)
            if "F" in stages:
                labels, fell_back = SC.labels_from_scores(pool, names, labels, nlog)
                # Health per name from scorer coverage (switchover rule, section 3); names the scorer does
                # not cover keep the routine's label and canary.
                norm_layer = {s: ("OK" if s in names else layer) for s in pool}
        scorer = dict(status=status, news_health=src, stages=list(stages), usable=ok, reason=why,
                      as_of=(scores or {}).get("as_of") if isinstance(scores, dict) else None,
                      version=(scores or {}).get("scorer_version") if isinstance(scores, dict) else None,
                      covered=sorted(s for s in pool if s in names), routine_names=fell_back)
    for s in pool:
        lab = labels.get(s)
        if s not in earnings and not b.get("earnings_swept") and s not in covered:
            nlog.append(f"{s}: earnings sweep missing")
            if lab and lab.get("catalyst_type") == "NO_MATERIAL_NEWS":
                lab = dict(lab, catalyst_type="NEWS_UNAVAILABLE")
        scored[s] = N.normalize(s, lab, earnings.get(s), now, norm_layer.get(s, layer), nlog)
    n_unavail = sum(1 for s in pool if scored[s]["catalyst_type"] == "NEWS_UNAVAILABLE")
    frozen = n_unavail * 2 > len(pool)

    locks = locks or {"real": {"in": set(), "out": set()}, "shadow": {"in": set(), "out": set()}}
    real = D.decide_book(quant=quant, top25=top25, held_stocks=real_held, sectors=sectors, news=scored,
                         locks=locks["real"], universe=uni_real, frozen=frozen)
    shadow = D.decide_book(quant=quant, top25=top25, held_stocks=L.held(state["books"]["shadow"], "Stock"),
                           sectors=sectors, news=None, locks=locks["shadow"], universe=uni_shadow)

    # ---- ETFs
    etf_rows = [r for r in b["etfs"] if r["symbol"] in C.ETF_UNIVERSE]
    if sorted(r["symbol"] for r in etf_rows) != sorted(C.ETF_UNIVERSE):
        raise PassFailure("ETF technicals incomplete: need all 11 SPDR sector ETFs")
    trend = Q.trend_scores(etf_rows)
    sleeve_real = D.decide_etfs(Q.etf_sleeve(etf_rows, set(L.held(state["books"]["real"], "ETF")))[0],
                                trend, L.held(state["books"]["real"], "ETF"), locks["real"])
    sleeve_shadow = D.decide_etfs(Q.etf_sleeve(etf_rows, set(L.held(state["books"]["shadow"], "ETF")))[0],
                                  trend, L.held(state["books"]["shadow"], "ETF"), locks["shadow"])

    def book_plan(dec, etf, kind):
        actions = dict(dec["actions"], **etf["actions"])
        tiers = dict(dec["tier_units"], **etf["tier_units"])
        types = {s: ("ETF" if s in C.ETF_UNIVERSE else "Stock") for s in actions}
        return dict(actions=actions, tier_units=tiers, types=types,
                    composite={s: v for s, v in dec["composite"].items()} if kind == "real" else {},
                    score=dec["composite"], trend={s: trend[s]["trend"] for s in trend},
                    sectors={s: sectors.get(s) for s in actions})

    # ---- regime filter, SHADOW (no trades). It must never stop a pass: any problem is recorded instead.
    try:
        reg = RG.evaluate(b.get("spy_daily"), b.get("spy_fund"), now.date().isoformat(), state.get("regime"))
    except Exception as e:                                       # noqa: BLE001 (shadow must not fail the pass)
        prev = state.get("regime")
        reg = (dict(prev, status="ERROR", note=f"regime input unusable ({e}): state carried") if prev
               else dict(status="ERROR", note=f"regime input unusable ({e})", state=None))
    out = dict(
        now=b["meta"]["now"], date=now.date().isoformat(), base_sha=state["sha256"], scans=scan_info,
        warnings=warn, log=log + nlog + real["log"] + shadow["log"] + sleeve_real["log"] + sleeve_shadow["log"],
        news_layer=layer, health=health, n_unavailable=n_unavail, frozen=frozen,
        quant={s: {k: quant[s][k] for k in ("quant", "trend", "value", "quality", "fpe", "last")} for s in quant},
        top25=top25, pool=pool, news=scored, decision_real=real, decision_shadow=shadow,
        universe={"real": uni_real, "shadow": uni_shadow},
        etf_trend={r["symbol"]: dict(trend[r["symbol"]], last=r["last"]) for r in etf_rows}, etf_real=sleeve_real, etf_shadow=sleeve_shadow,
        plan_real=book_plan(real, sleeve_real, "real"), plan_shadow=book_plan(shadow, sleeve_shadow, "shadow"),
    )
    if reg:                                    # omitted before the shadow starts: old replays stay identical
        out["regime"] = reg
    if scorer:                                 # omitted without scores.json and flags: old replays stay identical
        out["scorer"] = scorer
    return out


# ------------------------------------------------------------------ execution
def execution_symbols(plan, state):
    """Every symbol a pass prices: both books' holdings, today's TURNOVER-IN names and SPY."""
    need = set(state["books"]["real"]["positions"]) | set(state["books"]["shadow"]["positions"])
    need |= {s for p in (plan["plan_real"], plan["plan_shadow"]) for s, a in p["actions"].items()
             if a == "TURNOVER-IN"}
    need.add("SPY")
    return need


def check_quotes(plan, state, quotes):
    need = execution_symbols(plan, state)
    miss = sorted(s for s in need if not quotes.get(s) or quotes[s] <= 0)
    if miss:
        raise PassFailure(f"missing or non-positive quotes: {', '.join(miss)}")
    warn = []
    for s in need:
        ref = plan["quant"].get(s, {}).get("last") or plan["etf_trend"].get(s, {}).get("last")
        if ref:
            dev = quotes[s] / ref - 1
            # Asymmetric (user decision 2026-11-23): a drop of more than 15% below the research-pass
            # price stops the pass as a likely typo (dropped digit). A rise is accepted and only logged,
            # because news between the research pass and the open can lift a name (NVDA +20% on 11-23),
            # up to a 2x backstop: a rise above +100% is almost always an extra digit, so it still stops.
            if dev < -0.15 or dev > 1.0:
                raise PassFailure(f"quote for {s} {quotes[s]} is {dev:+.1%} from its scan price {ref}: likely a typo")
            if dev > 0.15:
                warn.append(f"{s} quote {dev:+.1%} above research-pass price {ref}: accepted (rise up to +100%)")
            elif abs(dev) > 0.08:
                warn.append(f"{s} quote {dev:+.1%} vs research-pass price (observe only)")
    return warn


def execute(plan, state, quotes, pass_id, quote_times=None):
    if plan["base_sha"] != state["sha256"]:
        raise PassFailure("ledger changed since the plan was made (plan base_sha != ledger sha256)")
    day = pass_id[:10]
    if quote_times is None and day >= M.QUOTE_TIMES_FROM:
        raise PassFailure("missing input quote_times.json (required from "
                          f"{M.QUOTE_TIMES_FROM}: the market-closed guard needs each quote's last-trade time)")
    # The closed-market check comes first: on a closed day stale quotes are expected, not an error.
    stale = M.check_quote_times(quote_times, day, sorted(execution_symbols(plan, state))) if quote_times else []
    warn = check_quotes(plan, state, quotes) + stale
    new = L.next_state(state, pass_id)
    locks = _locks(state, plan["date"])
    before = {b: {s: dict(p) for s, p in new["books"][b]["positions"].items()} for b in ("real", "shadow")}
    real = X.execute_real(new["books"]["real"], quotes, plan["plan_real"], locks["real"])
    shadow = X.execute_shadow(new["books"]["shadow"], quotes, plan["plan_shadow"])
    # Trading-cost ESTIMATE (report only; the books are not charged). Cumulative from the ledger seed.
    costs = new.setdefault("costs", {})
    for name, res in (("real", real), ("shadow", shadow)):
        t = X.turnover(before[name], new["books"][name]["positions"], quotes)
        c = t * C.COST_BPS_PER_SIDE / 1e4
        acc = costs.setdefault(name, {"turnover": 0.0, "cost": 0.0, "passes": 0})
        acc["turnover"] += t
        acc["cost"] += c
        acc["passes"] += 1
        res["turnover"], res["cost"] = t, c
        res["cost_total"], res["turnover_total"] = acc["cost"], acc["turnover"]
    costs["bps_per_side"] = C.COST_BPS_PER_SIDE
    for name, dec in (("real", plan["universe"]["real"]), ("shadow", plan["universe"]["shadow"])):
        new["books"][name]["universe"] = {s: v["count"] for s, v in dec.items() if v["count"]}
    sd = new.get("same_day") if new.get("same_day", {}).get("date") == plan["date"] else None
    sd = sd or {"date": plan["date"], "real": {"in": [], "out": []}, "shadow": {"in": [], "out": []}}
    for name, p in (("real", plan["plan_real"]), ("shadow", plan["plan_shadow"])):
        sd[name]["in"] = sorted(set(sd[name]["in"]) | {s for s, a in p["actions"].items() if a == "TURNOVER-IN"})
        sd[name]["out"] = sorted(set(sd[name]["out"]) | {s for s, a in p["actions"].items() if a == "TURNOVER-OUT"})
    new["same_day"] = sd
    new["spy"] = quotes["SPY"]
    new["marks"] = {"real": real["capital"], "shadow": shadow["capital"]}
    reg = RG.advance(state.get("regime"), plan.get("regime"), (state.get("marks") or {}).get("real"),
                     real["capital"], state["pass_id"], pass_id)
    if reg:
        new["regime"] = reg
    return new, dict(real=real, shadow=shadow, warnings=warn)


def _locks(state, day):
    sd = state.get("same_day") or {}
    if sd.get("date") != day:
        return {"real": {"in": set(), "out": set()}, "shadow": {"in": set(), "out": set()}}
    return {b: {"in": set(sd[b]["in"]), "out": set(sd[b]["out"])} for b in ("real", "shadow")}


def locks_for(state, day):
    return _locks(state, day)
