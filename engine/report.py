"""Readable markdown for Drive. Drive is a copy for people; the engine never reads it back."""
from __future__ import annotations

from . import config as C, regime as RG


def _f(x, n=4):
    return "—" if x is None else f"{x:+.{n}f}"


def plan_md(p, session):
    o = [f"# LLM Portfolio — {session} — {p['date']} (engine v2)", "",
         f"Spec: {C.SPEC_VERSIONS}", f"Decision inputs ledger sha256: `{p['base_sha'][:16]}…`", ""]
    if p["warnings"]:
        o += ["## ⚠ Warnings", *[f"- {w}" for w in p["warnings"]], ""]
    o += ["## Scans", "| scan | rows | total | truncated |", "|:--|-:|-:|:-:|"]
    o += [f"| {s['scan_id'][:8]} | {s['rows']} | {s['total']} | {'YES' if s['truncated'] else 'no'} |" for s in p["scans"]]
    d = p["decision_real"]
    o += ["", f"## Stage 1A top 25 + held (pool N={len(p['pool'])})",
          "| # | Symbol | QUANT | quant_scaled | news | composite |", "|-:|:-:|-:|-:|:--|-:|"]
    for i, s in enumerate(p["pool"], 1):
        n = p["news"][s]
        o.append(f"| {i} | {s} | {p['quant'][s]['quant']:+.4f} | {d['quant_scaled'][s]:+.4f} | "
                 f"{n['catalyst_type']} {n['direction']:+d} {n['confidence']} | {d['composite'][s]:+.4f} |")
    sc = p.get("scorer")
    o += ["", f"## Stage 2: news_layer = {p['news_layer']}, NEWS_UNAVAILABLE {p['n_unavailable']}/{len(p['pool'])}"
          + (" → stock turnover FROZEN" if p["frozen"] else ""),
          f"Canary: {p['health'].get('canary_query', '—')} → {p['health'].get('newest_title', '—')} "
          f"({p['health'].get('newest_date', '—')})"
          + (" (not used: news health comes from scorer coverage)" if sc and sc["news_health"] == "scorer coverage" else "")]
    if sc:                                     # R2; absent on pre-R2 plans, so their reports stay identical
        o += [f"scorer: {sc['status']}", f"news_health: {sc['news_health']}",
              f"scores: {sc.get('version') or '—'} as_of {sc.get('as_of') or '—'}, covers "
              f"{len(sc['covered'])}/{len(p['pool'])} pool names"
              + (f"; not usable: {sc['reason']}" if not sc["usable"] else "")
              + (f"; not covered, routine label + canary: {', '.join(sc['routine_names'])}"
                 if sc.get("routine_names") else "")]
    o += ["", "| Symbol | catalyst | dir | conf | conflicting | source | reason |",
          "|:-:|:--|-:|:-:|:-:|:-:|:--|"]
    for s in p["pool"]:
        n = p["news"][s]
        o.append(f"| {s} | {n['catalyst_type']} | {n['direction']:+d} | {n['confidence']} | "
                 f"{'yes' if n['conflicting'] else ''} | {n['source']} | {n['reason'][:160]} |")
    o += ["", "## Stage 3 turnover tests (pairing v2)", "| held | challenger | margin | needed | result |",
          "|:-:|:-:|-:|-:|:--|"]
    o += [f"| {t['held'] or '—'} | {t['challenger']} | {_f(t['margin'])} | {t['need'] or '—'} | {t['result']} |"
          for t in d["tests"]] or ["| — | — | — | — | no challengers in the natural top 10 |"]
    o += ["", f"Challenger guard: PASS ({len(d['challengers'])} challengers: {', '.join(d['challengers']) or 'none'})"]
    sh = p["decision_shadow"]
    o += ["", "## Stage 1C shadow tests (quant_scaled only)", "| held | challenger | margin | result |", "|:-:|:-:|-:|:--|"]
    o += [f"| {t['held'] or '—'} | {t['challenger']} | {_f(t['margin'])} | {t['result']} |" for t in sh["tests"]] \
        or ["| — | — | — | no challengers in the natural top 10 |"]
    for name in ("real", "shadow"):
        pl = p[f"plan_{name}"]
        o += ["", f"## Decision — {name} book", "| Symbol | Action | tier_units |", "|:-:|:--|-:|"]
        for s in sorted(pl["actions"], key=lambda s: (pl["actions"][s] == "TURNOVER-OUT", s)):
            o.append(f"| {s} | {pl['actions'][s]} | {pl['tier_units'].get(s, '—')} |")
    o += ["", "## ETF sleeve (trend)", "| ETF | trend |", "|:-:|-:|"]
    o += [f"| {s} | {v['trend']:+.4f} |" for s, v in sorted(p["etf_trend"].items(), key=lambda kv: -kv[1]["trend"])]
    o += ["", "## Universe status"]
    rows = [(b, s, v) for b in ("real", "shadow") for s, v in p["universe"][b].items()]
    o += (["| book | symbol | tag | filter | count |", "|:--|:-:|:--|:--|-:|"] +
          [f"| {b} | {s} | {v['tag']} | {v['filter']} | {v['count']} |" for b, s, v in rows]) if rows \
        else ["Universe status: all held names in scan"]
    if p.get("regime"):
        o += ["", *RG.plan_lines(p["regime"])]
    if p["log"]:
        o += ["", "## Rule enforcement and judgment log", *[f"- {x}" for x in p["log"]]]
    return "\n".join(o) + "\n"


def book_table(book, quotes, tags, title):
    o = [f"## {title}", "| Symbol | Type | TRUE Cost-Basis Entry Price | Shares | Current Price | Value | Action |",
         "|:-:|:-:|-:|-:|-:|-:|:--|"]
    items = sorted(book["positions"].items(), key=lambda kv: -kv[1]["shares"] * quotes[kv[0]])
    total = 0.0
    for s, p in items:
        v = p["shares"] * quotes[s]
        total += v
        o.append(f"| {s} | {p['type']} | ${p['cost']:.4f} | {p['shares']:.6f} | ${quotes[s]:.4f} | "
                 f"${v:,.2f} | {', '.join(tags.get(s, ['RETAINED']))} |")
    o += ["", f"**Cash pool: ${book['cash']:,.2f}** · **Total: ${total + book['cash']:,.2f}**"]
    return o


def run_md(plan, prev, new, res, quotes, session):
    o = [plan_md(plan, session).rstrip(), ""]
    if res["warnings"]:
        o += ["## Execution warnings (observe only)", *[f"- {w}" for w in res["warnings"]], ""]
    for name in ("real", "shadow"):
        r = res[name]
        steps = [f"- {x}" for x in r["log"]] or ["- no trades"]
        o += [f"## Steps — {name} book (CURRENT_CAPITAL ${r['capital']:,.2f})", *steps, ""]
        o += book_table(new["books"][name], quotes, r["tags"],
                        "Final Portfolio" if name == "real" else "Shadow Final Portfolio")
        o.append("")
    q = new["books"]["real"].get("funding_queue", {})
    o += ["## Funding Queue"] + (["| symbol | target $ | funded $ | remaining $ |", "|:-:|-:|-:|-:|"] +
                                 [f"| {s} | {v['target']:.2f} | {v['funded']:.2f} | {v['target'] - v['funded']:.2f} |"
                                  for s, v in q.items()] if q else ["Funding Queue: empty"])
    bps = new.get("costs", {}).get("bps_per_side", 0)
    o += ["", f"## Trading costs (estimate at {bps:g}bp per side; report only, the books are not charged)",
          "| Book | Traded this pass | Est. cost this pass | Traded since seed | Est. cost since seed | Value after est. costs |",
          "|:--|-:|-:|-:|-:|-:|"]
    for name in ("real", "shadow"):
        r = res[name]
        o.append(f"| {name} | ${r['turnover']:,.2f} | ${r['cost']:,.2f} | ${r['turnover_total']:,.2f} | "
                 f"${r['cost_total']:,.2f} | ${r['capital'] - r['cost_total']:,.2f} |")
    pr, ps = prev.get("marks", {}), prev.get("spy")
    o += ["", "## Benchmark"]
    if pr and ps:
        rr = res["real"]["capital"] / pr["real"] - 1
        sr = res["shadow"]["capital"] / pr["shadow"] - 1
        spy = quotes["SPY"] / ps - 1
        rc = (res["real"]["capital"] - res["real"]["cost"]) / pr["real"] - 1
        sc = (res["shadow"]["capital"] - res["shadow"]["cost"]) / pr["shadow"] - 1
        o += [f"Real {rr:+.4%}, shadow {sr:+.4%}, SPY {spy:+.4%} (${ps:.2f} → ${quotes['SPY']:.2f}); "
              f"real vs SPY {100 * (rr - spy):+.4f}pp",
              f"After estimated costs this pass: real {rc:+.4%} ({100 * (rc - spy):+.4f}pp vs SPY), shadow {sc:+.4%}"]
    if new.get("regime"):
        vals = {s: p["shares"] * quotes[s] for s, p in new["books"]["real"]["positions"].items()}
        if new["books"]["real"]["cash"]:
            vals["_cash"] = new["books"]["real"]["cash"]
        o += ["", *RG.run_lines(new["regime"], vals)]
    o += ["", f"Ledger: prev `{new['prev_sha256'][:16]}…` → this pass `{new.get('sha256', 'pending')[:16]}…`"]
    return "\n".join(o) + "\n"
