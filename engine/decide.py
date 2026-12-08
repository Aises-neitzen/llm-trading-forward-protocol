"""Stage 3 (real book) and Stage 1C (shadow book) turnover decisions.

Same inputs always give the same decision: every sort has an explicit tiebreak
(score, then quant, then symbol), and nothing is re-ranked inside a sub-pool.
"""
from __future__ import annotations

from . import config as C
from .quant import quant_scaled, ranked


def _sector_counts(names, sectors):
    out = {}
    for s in names:
        out[sectors[s]] = out.get(sectors[s], 0) + 1
    return out


def natural_top(cands, score, sectors, slots, fixed=()):
    """Walk candidates by score with the 2-per-sector cap; `fixed` names already use slots."""
    counts = _sector_counts(fixed, sectors)
    out = []
    for s in ranked({c: score[c] for c in cands}):
        if len(out) + len(fixed) >= slots:
            break
        if counts.get(sectors[s], 0) < C.SECTOR_CAP:
            out.append(s)
            counts[sectors[s]] = counts.get(sectors[s], 0) + 1
    return out


def margin_clears(margin, need):
    """A swap needs a margin of MORE than `need`. Rounded first, so float noise cannot pass an exact tie
    (0.15000000000000002 is 0.15)."""
    return round(margin, 9) > need


def decide_book(*, quant, top25, held_stocks, sectors, news=None, locks=None, universe=None,
                frozen=False):
    """One book's stock decision. news=None means the quant-only shadow book.

    held_stocks: symbols this book holds (0-share positions included).
    locks: {"in": symbols turned IN earlier today, "out": symbols turned OUT earlier today}.
    universe: {symbol: {"tag": ..., "count": n}} for held names absent from the scan rows.
    """
    locks = locks or {"in": set(), "out": set()}
    universe = universe or {}
    log = []
    held = list(held_stocks)
    scored_held = [s for s in held if s in quant]
    missing = [s for s in held if s not in quant]
    exits = [s for s in missing if universe.get(s, {}).get("tag") == "UNIVERSE-EXIT"]
    forced = [s for s in missing if s not in exits]
    for s in missing:
        if s not in universe:
            raise ValueError(f"held {s} is absent from the scan rows and has no universe-exit diagnosis")

    pool = list(top25) + [s for s in scored_held if s not in top25]
    qs = quant_scaled(quant, pool)
    for s in exits:
        qs[s] = -1.0
    use_news = news is not None
    ns = {s: (news[s]["news_scaled"] if use_news else 0.0) for s in pool}
    comp = {s: (C.W_QUANT * qs[s] + C.W_NEWS * ns[s]) if use_news else qs[s] for s in pool}
    for s in exits:
        comp[s] = C.W_QUANT * -1.0 if use_news else -1.0

    for s in pool + exits:
        if s not in sectors:
            raise ValueError(f"no GICS sector for {s}")

    held_set = set(held)
    if use_news:
        challengers = [s for s in top25 if s not in held_set
                       and news[s]["catalyst_type"] not in C.NOT_A_CHALLENGER]
    else:
        challengers = [s for s in top25 if s not in held_set]
    locked_out = [s for s in challengers if s in locks["out"]]
    challengers = [s for s in challengers if s not in locks["out"]]
    if locked_out:
        log.append(f"anti-reversal: {', '.join(locked_out)} turned OUT earlier today, excluded as challengers")
    if frozen:
        log.append("more than half the pool is NEWS_UNAVAILABLE: zero stock turnover this pass")
        challengers = []

    current = list(held)
    actions = {s: "RETAINED" for s in held}
    out_names, in_names, tests = [], [], []
    used = set()

    # Universe exits first: no margin, best fitting challenger.
    for s in sorted(exits):
        if s in locks["in"]:
            log.append(f"UNIVERSE-EXIT {s} is locked (turned IN earlier today); stays held")
            continue
        rest = [x for x in current if x != s]
        counts = _sector_counts(rest, sectors)
        pick = next((c for c in ranked({c: comp[c] for c in challengers}, {c: qs[c] for c in challengers})
                     if c not in used and counts.get(sectors[c], 0) < C.SECTOR_CAP), None)
        if pick is None:
            log.append(f"UNIVERSE-EXIT (no challenger): {s} stays held")
            continue
        current = rest + [pick]
        used.add(pick)
        actions[s] = "TURNOVER-OUT"
        actions[pick] = "TURNOVER-IN"
        out_names.append(s)
        in_names.append(pick)
        tests.append(dict(held=s, challenger=pick, margin=None, need=None, result="UNIVERSE-EXIT"))

    # Margin-test swaps (pairing v2).
    scored_current = [s for s in current if s in comp and s not in forced and s not in exits]
    natural = natural_top(scored_current + [c for c in challengers if c not in used], comp, sectors,
                          C.STOCK_SLOTS, fixed=[s for s in current if s in forced])
    entrants = [s for s in ranked({c: comp[c] for c in natural}, {c: qs[c] for c in natural})
                if s in challengers and s not in used]
    replaced = set()
    for ch in entrants:
        sec = sectors[ch]
        counts = _sector_counts(current, sectors)
        targets = [s for s in current if s in held_set and s not in replaced and s not in forced
                   and s not in exits and s not in locks["in"] and actions[s] == "RETAINED"]
        if counts.get(sec, 0) >= C.SECTOR_CAP:
            targets = [s for s in targets if sectors[s] == sec]
        if not targets:
            tests.append(dict(held=None, challenger=ch, margin=None, need=None, result="no eligible target"))
            continue
        tgt = min(targets, key=lambda s: (comp[s], qs[s], s))
        need = C.MARGIN_NEG_NEWS if ns.get(ch, 0) < 0 else C.MARGIN
        m = comp[ch] - comp[tgt]
        ok = margin_clears(m, need)
        tests.append(dict(held=tgt, challenger=ch, margin=m, need=need, result="REPLACE" if ok else "RETAIN"))
        if ok:
            current = [s for s in current if s != tgt] + [ch]
            replaced.add(tgt)
            actions[tgt] = "TURNOVER-OUT"
            actions[ch] = "TURNOVER-IN"
            out_names.append(tgt)
            in_names.append(ch)
    for s in sorted(locks["in"]):
        if s in held_set and s in comp:
            log.append(f"anti-reversal: {s} turned IN earlier today, cannot be turned OUT this pass")

    # tier_units: stocks by composite, unscored (forced) names last.
    stock_order = ranked({s: comp[s] for s in current if s in comp and s not in forced},
                         {s: qs[s] for s in current if s in qs}) + sorted(s for s in current if s in forced)
    tiers = {s: C.STOCK_TIERS[i] for i, s in enumerate(stock_order[:len(C.STOCK_TIERS)])}
    return dict(pool=pool, quant_scaled=qs, news_scaled=ns, composite=comp, challengers=challengers,
                natural=natural, tests=tests, actions=actions, final=stock_order, tier_units=tiers,
                turnover_out=out_names, turnover_in=in_names, forced=forced, exits=exits, log=log)


def decide_etfs(sleeve, trend, held_etfs, locks=None):
    """ETF sleeve: top-5 by trend replaces any held ETF that fell out (no news step).

    A same-day lock keeps a held ETF that turned IN this morning and blocks re-entry of one turned OUT.
    """
    locks = locks or {"in": set(), "out": set()}
    held = set(held_etfs)
    target = list(sleeve)
    log = []
    for s in sorted(held):
        if s not in target and s in locks["in"]:
            log.append(f"anti-reversal: ETF {s} turned IN earlier today, kept")
    order = sorted(trend, key=lambda s: (-round(trend[s]["trend"], 12), s not in held, s))
    final = [s for s in order if (s in held and s in locks["in"]) or s in target][:C.ETF_SLEEVE]
    final = [s for s in final if not (s not in held and s in locks["out"])]
    for s in order:
        if len(final) >= C.ETF_SLEEVE:
            break
        if s not in final and not (s not in held and s in locks["out"]):
            final.append(s)
    actions = {s: ("RETAINED" if s in held else "TURNOVER-IN") for s in final}
    for s in held:
        if s not in final:
            actions[s] = "TURNOVER-OUT"
    final = sorted(final, key=lambda s: (-trend[s]["trend"], s))
    tiers = {s: C.ETF_TIERS[i] for i, s in enumerate(final)}
    return dict(final=final, actions=actions, tier_units=tiers, log=log)
