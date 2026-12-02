"""Capital & trade execution rule v5 (Steps A-F incl. D2) and the shadow book's A/B/D.

Positions keep full float precision in the ledger; rounding happens only in reports.
"""
from __future__ import annotations

from . import config as C


def _pos(book, s):
    return book["positions"][s]


def turnover(before, after, quotes):
    """Gross dollars traded in one pass: sum of |change in shares| x price. Every trade happens at the
    pass's quote, and no symbol is bought and sold in the same pass, so this is exact."""
    syms = set(before) | set(after)
    return sum(abs(after.get(s, {}).get("shares", 0.0) - before.get(s, {}).get("shares", 0.0)) * quotes[s]
               for s in syms)


def mark(book, quotes):
    rows = {}
    for s, p in book["positions"].items():
        if s not in quotes:
            raise ValueError(f"no quote for held {s}")
        v = p["shares"] * quotes[s]
        rows[s] = dict(price=quotes[s], value=v, cost_total=p["shares"] * p["cost"],
                       ratio=(quotes[s] / p["cost"]) if p["cost"] else None)
    capital = sum(r["value"] for r in rows.values()) + book["cash"]
    return rows, capital


def _buy(book, s, dollars, price, typ=None, sector=None):
    if dollars <= 0:
        return 0.0
    sh = dollars / price
    p = book["positions"].get(s)
    if p is None or p["shares"] == 0:
        book["positions"][s] = dict(shares=sh, cost=price, type=typ or (p or {}).get("type", "Stock"),
                                    sector=sector or (p or {}).get("sector"))
    else:
        p["cost"] = (p["shares"] * p["cost"] + dollars) / (p["shares"] + sh)
        p["shares"] += sh
    book["cash"] -= dollars
    return sh


def _tag(tags, s, t):
    tags.setdefault(s, [])
    if t not in tags[s]:
        tags[s].append(t)


def execute_real(book, quotes, plan, locks=None):
    """plan: {"actions": {sym: RETAINED|TURNOVER-IN|TURNOVER-OUT}, "tier_units": {sym: t},
    "composite": {sym: c}, "trend": {etf: t}, "types": {sym: Stock|ETF}, "sectors": {sym: s}}"""
    locks = locks or {"in": set(), "out": set()}
    log, tags = [], {}
    rows, capital = mark(book, quotes)
    a = plan["actions"]
    tiers = plan["tier_units"]
    tier_sum = sum(tiers[s] for s in a if a[s] != "TURNOVER-OUT")
    comp = plan.get("composite", {})

    # B: turnover sells
    for s in [s for s in a if a[s] == "TURNOVER-OUT"]:
        p = book["positions"].pop(s)
        book["cash"] += p["shares"] * quotes[s]
        log.append(f"B sell {s} {p['shares']:.6f} sh @ {quotes[s]:.4f} = {p['shares'] * quotes[s]:.2f}")

    # C: profit-take on RETAINED
    for s, p in book["positions"].items():
        if a.get(s) != "RETAINED" or p["shares"] <= 0:
            continue
        price = quotes[s]
        ratio = price / p["cost"]
        if ratio >= C.PROFIT_TAKE:
            profit = p["shares"] * (price - p["cost"])
            sold = profit / price
            p["shares"] -= sold
            p["cost"] = price
            book["cash"] += profit
            _tag(tags, s, "PROFIT-TRIMMED")
            log.append(f"C trim {s} at {ratio:.4f}x: sold {sold:.6f} sh = {profit:.2f}, "
                       f"cost re-based to {price:.4f}")

    # D: turnover buys, priority: tier desc, composite/trend desc, stocks before ETFs
    ins = [s for s in a if a[s] == "TURNOVER-IN"]
    score = lambda s: comp.get(s, plan.get("trend", {}).get(s, 0.0))
    ins.sort(key=lambda s: (-tiers[s], -score(s), plan["types"][s] != "Stock", s))
    for s in ins:
        target = capital * tiers[s] / tier_sum
        spend = min(target, book["cash"])
        if spend < target - 1e-9:
            log.append(f"D shortfall {s}: target {target:.2f}, bought {spend:.2f}")
        sh = _buy(book, s, spend, quotes[s], plan["types"][s], plan["sectors"].get(s))
        log.append(f"D buy {s} {sh:.6f} sh @ {quotes[s]:.4f} = {spend:.2f} (tier {tiers[s]})")

    # D2: funding queue
    q = book.setdefault("funding_queue", {})
    for s in [s for s in list(q) if a.get(s) == "TURNOVER-OUT"]:
        del q[s]
    for s, p in book["positions"].items():
        if a.get(s) == "RETAINED" and p["shares"] == 0 and s not in q:
            q[s] = dict(target=capital * tiers[s] / tier_sum, funded=0.0)
            log.append(f"D2 queue {s}: target {q[s]['target']:.2f}")
    for s in [s for s in list(q) if q[s]["target"] - q[s]["funded"] <= C.FUNDING_QUEUE_MIN]:
        del q[s]
    recips = [s for s in q if a.get(s) == "RETAINED"
              and (plan["types"].get(s) == "ETF" or comp.get(s, 0) > 0)]
    paused = [s for s in q if s not in recips]
    recips.sort(key=lambda s: (-comp.get(s, 0), s))
    gap = sum(q[s]["target"] - q[s]["funded"] for s in recips)
    if recips and gap > 0:
        pool = min(book["cash"], gap)
        need = gap - pool
        if need > 1e-9:
            donors = []
            for s, p in book["positions"].items():
                if (a.get(s) == "RETAINED" and p["shares"] > 0 and s not in recips
                        and "PROFIT-TRIMMED" not in tags.get(s, []) and s not in locks["in"] | locks["out"]):
                    g = quotes[s] / p["cost"] - 1
                    if g > 0:
                        donors.append((g, s))
            donors.sort(key=lambda x: (-x[0], x[1]))
            if not donors:
                log.append("D2: no donors")
            for g, s in donors[:C.FUNDING_DONORS]:
                if need <= 1e-9:
                    break
                pct = 0.02 if g < 0.05 else 0.03 if g < 0.10 else 0.04
                p = book["positions"][s]
                raise_ = min(p["shares"] * quotes[s] * pct, need)
                p["shares"] -= raise_ / quotes[s]
                book["cash"] += raise_
                need -= raise_
                pool += raise_
                _tag(tags, s, "FUNDING-TRIMMED")
                log.append(f"D2 donor {s} gain {g:.2%} trim {pct:.0%} -> raised {raise_:.2f}")
        for s in recips:
            amt = min(q[s]["target"] - q[s]["funded"], pool)
            if amt <= 0:
                break
            _buy(book, s, amt, quotes[s])
            q[s]["funded"] += amt
            pool -= amt
            _tag(tags, s, "FUNDING-ADDED")
            log.append(f"D2 fund {s} {amt:.2f}, remaining {q[s]['target'] - q[s]['funded']:.2f}")
        for s in [s for s in list(q) if q[s]["target"] - q[s]["funded"] <= C.FUNDING_QUEUE_MIN]:
            del q[s]
    for s in paused:
        log.append(f"D2 {s} paused (composite <= 0)")

    # E: DCA
    elig = [s for s, p in book["positions"].items()
            if a.get(s) == "RETAINED" and p["shares"] > 0 and s not in q
            and plan["types"].get(s) == "Stock" and p["shares"] * quotes[s] < p["shares"] * p["cost"]
            and comp.get(s, 0) > 0]
    if elig and book["cash"] > 1e-9:
        each = book["cash"] / len(elig)
        for s in sorted(elig):
            sh = _buy(book, s, each, quotes[s])
            _tag(tags, s, "DCA-ADDED")
            log.append(f"E DCA {s} {each:.4f} -> +{sh:.6f} sh")
        book["cash"] = 0.0 if abs(book["cash"]) < 1e-9 else book["cash"]

    # F: reconcile
    after = sum(p["shares"] * quotes[s] for s, p in book["positions"].items()) + book["cash"]
    if abs(after - capital) > 0.005:
        raise AssertionError(f"Step F mismatch: {after:.4f} vs {capital:.4f}")
    for s in book["positions"]:
        _tag(tags, s, a.get(s, "RETAINED"))
    return dict(capital=capital, marks=rows, log=log, tags=tags)


def execute_shadow(book, quotes, plan):
    """Shadow: mark, sell TURNOVER-OUT, buy TURNOVER-IN at capital/15 (quant then trend order)."""
    log, tags = [], {}
    rows, capital = mark(book, quotes)
    a = plan["actions"]
    for s in [s for s in a if a[s] == "TURNOVER-OUT"]:
        p = book["positions"].pop(s)
        book["cash"] += p["shares"] * quotes[s]
        log.append(f"B sell {s} {p['shares']:.6f} sh @ {quotes[s]:.4f}")
    ins = [s for s in a if a[s] == "TURNOVER-IN"]
    ins.sort(key=lambda s: (plan["types"][s] != "Stock", -plan["score"].get(s, 0.0), s))
    for s in ins:
        target = capital / 15
        spend = min(target, book["cash"])
        if spend < target - 1e-9:
            log.append(f"D shortfall {s}: target {target:.2f}, bought {spend:.2f}")
        _buy(book, s, spend, quotes[s], plan["types"][s], plan["sectors"].get(s))
        log.append(f"D buy {s} {spend:.2f}")
    after = sum(p["shares"] * quotes[s] for s, p in book["positions"].items()) + book["cash"]
    if abs(after - capital) > 0.005:
        raise AssertionError(f"shadow Step F mismatch: {after:.4f} vs {capital:.4f}")
    for s in book["positions"]:
        _tag(tags, s, a.get(s, "RETAINED"))
    return dict(capital=capital, marks=rows, log=log, tags=tags)
