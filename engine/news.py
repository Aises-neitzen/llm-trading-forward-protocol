"""Stage 2 in code: the model supplies labels and raw figures, the engine applies rubric v5.

What stays with the model: reading headlines/filings, choosing a catalyst_type for non-earnings
news, the source tier, the rationale and the price-move judgment.
What the engine decides: every earnings label (from Robinhood figures), every direction that the
rubric fixes, every confidence cap, the conflicting-signal downgrade and NEWS_UNAVAILABLE fallbacks.
Each override is logged so a reviewer can see where the model's label was corrected.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from . import config as C


def eps_band(actual: float, estimate: float) -> int:
    """+1 beat, 0 in line, -1 miss, per the +/-2% rule (equal at 2 decimals = in line)."""
    if round(actual, 2) == round(estimate, 2):
        return 0
    if estimate == 0:
        return 1 if actual > 0 else -1 if actual < 0 else 0
    s = (actual - estimate) / abs(estimate)
    return 1 if s > C.INLINE_BAND else -1 if s < -C.INLINE_BAND else 0


BAND_TYPE = {1: "EARNINGS_BEAT", 0: "EARNINGS_INLINE", -1: "EARNINGS_MISS"}


def downgrade(conf: str) -> str:
    return C.CONF_ORDER[max(0, C.CONF_ORDER.index(conf) - 1)]


def cap(conf: str, ceiling: str) -> str:
    return C.CONF_ORDER[min(C.CONF_ORDER.index(conf), C.CONF_ORDER.index(ceiling))]


def report_released(rep: dict, now: datetime) -> bool:
    d = date.fromisoformat(rep["report_date"])
    hour = C.REPORT_HOUR_UTC.get((rep.get("timing") or "pm").lower(), 21)
    return datetime(d.year, d.month, d.day, hour, tzinfo=timezone.utc) <= now


def in_lookback(day: str, today: date) -> bool:
    d = date.fromisoformat(day)
    return today - timedelta(days=C.LOOKBACK_DAYS - 1) <= d <= today


def earnings_label(sym: str, rep: dict, label: dict, now: datetime, log: list) -> dict | None:
    """2.1(a)/(c) + ADJUSTED-VS-RH CHECK. Returns the scored label, or None if no in-window report."""
    if not rep or not in_lookback(rep["report_date"], now.date()) or not report_released(rep, now):
        return None
    est = rep.get("eps_estimate")
    act = rep.get("eps_actual")
    adj = rep.get("adjusted_eps")              # per US share, USD, from release/8-K/6-K/Tier-2 report
    adj_tier = rep.get("adjusted_tier", 2)
    if est is None:
        return dict(catalyst_type="NEWS_UNAVAILABLE", direction=0, confidence="LOW", conflicting=False,
                    source="PRIMARY", reason="in-window report but no Robinhood estimate")
    if act is None:                            # 2.1(c): Robinhood has not loaded the result yet
        if adj is None:
            return dict(catalyst_type="NEWS_UNAVAILABLE", direction=0, confidence="LOW", conflicting=False,
                        source="PRIMARY", reason=f"report {rep['report_date']} {rep.get('timing')} passed, "
                        "Robinhood actual null, no per-ADR USD figure found")
        b = eps_band(adj, est)
        conf = C.TIER_CAP[adj_tier]
        conflicting = bool(rep.get("reported_eps") is not None and eps_band(rep["reported_eps"], est) != b)
        if conflicting:
            conf = downgrade(conf)
        return _with_guidance(dict(catalyst_type=BAND_TYPE[b], direction=b, confidence=conf,
                                   conflicting=conflicting, source="PRIMARY" if adj_tier == 1 else "WEB",
                                   reason=f"2.1(c) adjusted {adj} vs est {est}"), label)
    b = eps_band(act, est)
    conf = "HIGH" if rep.get("verified") else "MEDIUM"
    out = dict(catalyst_type=BAND_TYPE[b], direction=b, confidence=conf, conflicting=False,
               source="PRIMARY", reason=f"RH actual {act} vs est {est}")
    if adj is not None and eps_band(adj, est) != b:
        a = eps_band(adj, est)
        out = dict(catalyst_type=BAND_TYPE[a], direction=a, confidence="LOW", conflicting=True,
                   source="PRIMARY", reason=f"ADJUSTED-VS-RH: adjusted {adj} vs RH actual {act}, est {est}")
        log.append(f"{sym}: adjusted EPS {adj} and RH actual {act} fall in different bands vs {est}; "
                   f"scored {out['catalyst_type']} LOW, conflicting")
    return _with_guidance(out, label)


def _with_guidance(out: dict, label: dict) -> dict:
    """An in-line print, or a mixed print (adjusted and reported EPS in different bands), yields to a
    guidance catalyst from the same report (user decision 2026-11-13)."""
    mixed = out["catalyst_type"] == "EARNINGS_INLINE" or out.get("conflicting")
    if mixed and label and label.get("catalyst_type") in C.GUIDANCE and label.get("same_report") \
            and int(label.get("direction", 0)) != 0:
        conf = C.TIER_CAP[int(label.get("tier", 2))]
        if label.get("conflicting"):
            conf = downgrade(conf)
        why = "in-line" if out["catalyst_type"] == "EARNINGS_INLINE" else "mixed (adjusted vs reported)"
        return dict(catalyst_type=label["catalyst_type"], direction=int(label["direction"]),
                    confidence=conf, conflicting=bool(label.get("conflicting")), source="PRIMARY",
                    reason=f"{why} print; guidance from the same report scored instead ({out['reason']})")
    return out


def normalize(sym: str, label: dict | None, rep: dict | None, now: datetime, news_layer: str,
              log: list) -> dict:
    """Return the scored label for one name, with every rubric rule applied."""
    e = earnings_label(sym, rep, label or {}, now, log)
    if e is not None:
        if label and label.get("catalyst_type") not in (None, e["catalyst_type"]):
            log.append(f"{sym}: model label {label.get('catalyst_type')} replaced by in-window earnings "
                       f"{e['catalyst_type']} (earnings override other catalysts)")
        res = e
    elif not label:
        res = dict(catalyst_type="NEWS_UNAVAILABLE", direction=0, confidence="LOW", conflicting=False,
                   source="NONE", reason="no label supplied")
        log.append(f"{sym}: no news label supplied -> NEWS_UNAVAILABLE")
    else:
        ct = label["catalyst_type"]
        if ct not in C.CATALYSTS:
            raise ValueError(f"{sym}: unknown catalyst_type {ct!r}")
        if ct.startswith("EARNINGS_"):
            log.append(f"{sym}: model scored {ct} but no in-window report in Robinhood data -> treated as "
                       "NEWS_UNAVAILABLE (earnings labels come only from Robinhood figures)")
            ct, label = "NEWS_UNAVAILABLE", dict(label, direction=0)
        d = int(label.get("direction", 0))
        if d not in (-1, 0, 1):
            raise ValueError(f"{sym}: direction must be -1, 0 or +1")
        # Lookback (bug fix 2026-11-16, D1 #1): a non-earnings catalyst counts only if its event
        # falls inside the rolling 4-day lookback. Before this the window was enforced for earnings
        # only, so an 11-11 8-K was scored on 11-16 (window 11-13..11-16).
        if ct not in C.NO_CATALYST:
            ev = label.get("event_date")
            try:
                inside = bool(ev) and in_lookback(ev, now.date())
            except ValueError:
                log.append(f"{sym}: event_date {ev!r} is not YYYY-MM-DD")
                inside, ev = False, None
            if not ev:
                log.append(f"{sym}: {ct} has no usable event_date, so it cannot be placed in the lookback "
                           "-> NEWS_UNAVAILABLE")
                ct, d = "NEWS_UNAVAILABLE", 0
                label = dict(label, tier=3, ambiguous=False)   # no catalyst left: confidence LOW
            elif not inside:
                start = now.date() - timedelta(days=C.LOOKBACK_DAYS - 1)
                log.append(f"{sym}: {ct} event_date {ev} is outside the lookback {start}..{now.date()} "
                           "-> NO_MATERIAL_NEWS")
                ct, d = "NO_MATERIAL_NEWS", 0
                label = dict(label, tier=3, ambiguous=False)   # no catalyst left: confidence LOW
        if ct in C.ZERO_DIRECTION and d != 0:
            log.append(f"{sym}: {ct} carries direction 0 by rule; model's {d:+d} reset to 0")
            d = 0
        # Undirected, unconfirmed news (user decision 2026-11-24, after the R1 scorer's ACN error and the
        # V "representative office in Cameroon" label): a direction-0 company label that is not a Tier-1
        # fact confirmed by the company or an official body is no catalyst -> NO_MATERIAL_NEWS. Its score
        # is 0 either way; the point is that it no longer makes a non-held name a challenger. A Tier-1
        # direction-0 event (a company filing or release, e.g. RCL 11-12) still counts.
        if d == 0 and ct not in C.ZERO_DIRECTION and ct not in C.NO_CATALYST:
            tier = 3 if ct in C.TIER3_ONLY else int(label.get("tier", 3))
            if tier != 1:
                log.append(f"{sym}: {ct} with direction 0 from a Tier-{tier} source is not a catalyst "
                           "-> NO_MATERIAL_NEWS")
                ct = "NO_MATERIAL_NEWS"
                label = dict(label, tier=3, ambiguous=False)   # no catalyst left: confidence LOW
        if ct == "NO_MATERIAL_NEWS" and news_layer != "OK":
            log.append(f"{sym}: NO_MATERIAL_NEWS while news_layer={news_layer} -> NEWS_UNAVAILABLE")
            ct = "NEWS_UNAVAILABLE"
        tier = int(label.get("tier", 3))
        if tier not in C.TIER_CAP:
            raise ValueError(f"{sym}: tier must be 1, 2 or 3")
        if ct in C.TIER3_ONLY and tier < 3:
            log.append(f"{sym}: analyst action is Tier 3 by rule (model said Tier {tier})")
            tier = 3
        # Confidence is derived, never taken from the model: tier ceiling, minus one level if the
        # model marks the Tier-1 fact ambiguous, minus one more if headlines conflict.
        c2 = C.TIER_CAP[tier]
        if label.get("ambiguous"):
            c2 = downgrade(c2)
        if label.get("conflicting"):
            c2 = downgrade(c2)
        if label.get("confidence") and label["confidence"] != c2 and d != 0:
            log.append(f"{sym}: model confidence {label['confidence']} -> {c2} (Tier {tier} rule)")
        res = dict(catalyst_type=ct, direction=d, confidence=c2, conflicting=bool(label.get("conflicting")),
                   source=label.get("source", "WEB"), reason=label.get("rationale", ""))
    res["news_scaled"] = res["direction"] * C.CONF_WEIGHT[res["confidence"]]
    return res
