"""Unit tests for individual spec rules."""
from datetime import datetime, timezone
from fractions import Fraction
import pytest

from engine import config as C, news as N, decide as D, execute as X

NOW = datetime(2026, 11, 12, 18, 0, tzinfo=timezone.utc)


def norm(label=None, rep=None, layer="OK"):
    log = []
    if label is not None and "event_date" not in label:
        label = dict(label, event_date="2026-11-12")
    return N.normalize("X", label, rep, NOW, layer, log), log


# ---------- Stage 2 rubric ----------
def test_inline_band_and_two_decimals():
    assert N.eps_band(1.01, 1.00) == 0
    assert N.eps_band(1.03, 1.00) == 1
    assert N.eps_band(0.97, 1.00) == -1
    assert N.eps_band(0.224, 0.215) == 1          # +4.2%
    assert N.eps_band(0.2201, 0.2199) == 0        # equal at 2 decimals


def test_verified_rh_print_is_high_and_overrides_model_label():
    r, log = norm(dict(catalyst_type="ANALYST_UPGRADE", direction=1, tier=3),
                  dict(report_date="2026-11-11", timing="am", eps_actual=2.09, eps_estimate=1.64, verified=True))
    assert (r["catalyst_type"], r["confidence"], r["news_scaled"]) == ("EARNINGS_BEAT", "HIGH", 1.0)
    assert any("replaced by in-window earnings" in x for x in log)


def test_inline_yields_to_same_report_guidance():
    r, _ = norm(dict(catalyst_type="GUIDANCE_RAISE", direction=1, tier=1, same_report=True),
                dict(report_date="2026-11-11", timing="am", eps_actual=1.00, eps_estimate=1.00, verified=True))
    assert r["catalyst_type"] == "GUIDANCE_RAISE" and r["news_scaled"] == 1.0


def test_report_outside_window_or_not_yet_released_is_ignored():
    r, _ = norm(dict(catalyst_type="NO_MATERIAL_NEWS", direction=0, tier=2),
                dict(report_date="2026-11-05", timing="am", eps_actual=2.0, eps_estimate=1.0, verified=True))
    assert r["catalyst_type"] == "NO_MATERIAL_NEWS"
    r, _ = norm(dict(catalyst_type="NO_MATERIAL_NEWS", direction=0, tier=2),
                dict(report_date="2026-11-12", timing="pm", eps_actual=None, eps_estimate=1.0))
    assert r["catalyst_type"] == "NO_MATERIAL_NEWS"   # pm report today, 18:00 UTC: not out yet


def test_rh_actual_missing_falls_back_to_adjusted_or_unavailable():
    rep = dict(report_date="2026-11-10", timing="pm", eps_actual=None, eps_estimate=1.38)
    r, _ = norm(None, rep)
    assert r["catalyst_type"] == "NEWS_UNAVAILABLE"
    r, _ = norm(None, dict(rep, adjusted_eps=1.44, reported_eps=1.20, adjusted_tier=2))
    assert (r["catalyst_type"], r["confidence"], r["conflicting"]) == ("EARNINGS_BEAT", "LOW", True)


def test_tier_caps_and_conflict_downgrade():
    r, _ = norm(dict(catalyst_type="ANALYST_UPGRADE", direction=1, tier=1, confidence="HIGH"))
    assert r["confidence"] == "LOW"
    r, _ = norm(dict(catalyst_type="REGULATORY_LEGAL", direction=-1, tier=2, conflicting=True))
    assert r["confidence"] == "LOW" and r["news_scaled"] == pytest.approx(-0.3)
    r, _ = norm(dict(catalyst_type="MA_ANNOUNCEMENT", direction=1, tier=1, ambiguous=True))
    assert r["confidence"] == "MEDIUM"


def test_no_material_news_needs_healthy_layer():
    r, _ = norm(dict(catalyst_type="NO_MATERIAL_NEWS", direction=0, tier=2), layer="DEGRADED")
    assert r["catalyst_type"] == "NEWS_UNAVAILABLE"


def test_catalyst_outside_lookback_is_not_scored():
    # D1 #1 (2026-11-16): window = today and the 3 days before (11-09..11-12 for NOW).
    r, log = norm(dict(catalyst_type="OTHER_COMPANY_SPECIFIC", direction=-1, tier=1, event_date="2026-11-08"))
    assert (r["catalyst_type"], r["direction"], r["news_scaled"]) == ("NO_MATERIAL_NEWS", 0, 0)
    assert any("outside the lookback 2026-11-09..2026-11-12" in x for x in log)
    r, _ = norm(dict(catalyst_type="OTHER_COMPANY_SPECIFIC", direction=-1, tier=1, event_date="2026-11-08"),
                layer="DEGRADED")
    assert r["catalyst_type"] == "NEWS_UNAVAILABLE"
    r, _ = norm(dict(catalyst_type="REGULATORY_LEGAL", direction=-1, tier=1, event_date="2026-11-09"))
    assert r["catalyst_type"] == "REGULATORY_LEGAL" and r["direction"] == -1     # first day of the window
    r, _ = norm(dict(catalyst_type="REGULATORY_LEGAL", direction=-1, tier=1, event_date="2026-11-13"))
    assert r["catalyst_type"] == "NO_MATERIAL_NEWS"                              # future date


def test_catalyst_without_a_usable_event_date_is_unavailable():
    for ev in (None, "", "Nov 11"):
        r, log = norm(dict(catalyst_type="MA_ANNOUNCEMENT", direction=1, tier=1, event_date=ev))
        assert (r["catalyst_type"], r["direction"]) == ("NEWS_UNAVAILABLE", 0), ev
    r, _ = norm(dict(catalyst_type="NO_MATERIAL_NEWS", direction=0, tier=2, event_date=None))
    assert r["catalyst_type"] == "NO_MATERIAL_NEWS"                              # nothing to date


def test_unknown_catalyst_rejected():
    with pytest.raises(ValueError):
        norm(dict(catalyst_type="PRICE_MOVE", direction=1, tier=2))


# ---------- Stage 3 decisions ----------
SECT = {"A1": "Energy", "A2": "Energy", "C1": "Energy", "B1": "Tech", "B2": "Tech", "H1": "Health",
        "H2": "Health", "F1": "Fin", "F2": "Fin", "I1": "Ind", "I2": "Ind", "U1": "Util", "N1": "Comm",
        "X1": "Disc"}


def news(**dirs):
    out = {}
    for s in SECT:
        d, ct = dirs.get(s, (0, "OTHER_COMPANY_SPECIFIC"))
        out[s] = dict(catalyst_type=ct, direction=d, confidence="MEDIUM", news_scaled=0.6 * d)
    return out


def quant(order):
    return {s: {"quant": 1 - i / 100} for i, s in enumerate(order)}


HELD = ["A1", "A2", "B1", "H1", "H2", "F1", "F2", "I1", "U1", "N1"]


def test_sector_cap_pairs_with_weakest_in_sector():
    q = quant(["C1", "A1", "B1", "H1", "H2", "F1", "F2", "I1", "U1", "N1", "A2", "X1"])
    r = D.decide_book(quant=q, top25=list(q), held_stocks=HELD, sectors=SECT, news=news())
    t = {x["challenger"]: x for x in r["tests"]}
    assert t["C1"]["held"] == "A2"                       # Energy at cap -> weakest Energy name
    assert "C1" in r["turnover_in"] and "A2" in r["turnover_out"]


def test_negative_news_challenger_needs_030():
    q = quant(["X1"] + HELD)
    nw = news(X1=(-1, "REGULATORY_LEGAL"))
    r = D.decide_book(quant=q, top25=list(q), held_stocks=HELD, sectors=SECT, news=nw)
    t = {x["challenger"]: x for x in r["tests"]}
    assert t["X1"]["need"] == 0.30


def test_margin_rule_matches_exact_arithmetic():
    """2026-12-08: an exact 0.15 passed as 0.15000000000000002. Every pair of ranks (half ranks = ties) and news
    values must give the same answer as exact fractions, for both thresholds, real and shadow."""
    news_vals = sorted({d * w for d in (-1, 0, 1) for w in C.CONF_WEIGHT.values()})
    fr = lambda x: Fraction(str(x))
    ties = 0
    for n in (12, 21, 25, 26, 27, 31):
        for d in range(0, 2 * (n - 1) + 1):              # rank distance in half ranks
            hi, lo = 1.0, 1 - d / (n - 1)
            for wq, pairs in ((C.W_QUANT, [(a, b) for a in news_vals for b in news_vals]), (1.0, [(0, 0)])):
                for a, b in pairs:
                    need = C.MARGIN_NEG_NEWS if a < 0 else C.MARGIN
                    exact = fr(wq) * Fraction(d, n - 1) + fr(C.W_NEWS) * (fr(a) - fr(b))
                    m = (wq * hi + C.W_NEWS * a) - (wq * lo + C.W_NEWS * b)
                    ties += exact == fr(need)
                    assert D.margin_clears(m, need) == (exact > fr(need)), (n, d, a, b)
    assert ties > 0


def test_swap_at_exactly_the_threshold_is_retained():
    """Real book, pool of 25, same news: 3 ranks apart is 0.6 * 0.25 = exactly 0.15."""
    for start in range(22):
        names = [f"S{i:02d}" for i in range(25)]
        ch, held = names[start], names[start + 3]
        q = {s: {"quant": 1 - i / 100} for i, s in enumerate(names)}
        nw = {s: dict(catalyst_type="OTHER_COMPANY_SPECIFIC" if s == ch else "NO_MATERIAL_NEWS", direction=0,
                      confidence="MEDIUM", news_scaled=0.0) for s in names}
        others = [s for s in names if s not in (ch, held)][:9]
        r = D.decide_book(quant=q, top25=names, held_stocks=others + [held], sectors={s: s for s in names}, news=nw)
        for t in r["tests"]:
            if t["held"] == held:
                assert t["margin"] == pytest.approx(0.15) and t["result"] == "RETAIN", start


def test_challenger_guard_and_anti_reversal():
    q = quant(["X1", "C1"] + HELD)
    nw = news(X1=(0, "NO_MATERIAL_NEWS"))
    r = D.decide_book(quant=q, top25=list(q), held_stocks=HELD, sectors=SECT, news=nw,
                      locks={"in": {"N1"}, "out": {"C1"}})
    assert "X1" not in r["challengers"] and "C1" not in r["challengers"]
    assert r["turnover_in"] == []


def test_macro_sector_only_is_not_a_challenger():
    """User decision 2026-11-24: MACRO_SECTOR_ONLY excluded like NO_MATERIAL_NEWS; other dir-0 labels still eligible."""
    q = quant(["X1"] + HELD)
    r = D.decide_book(quant=q, top25=list(q), held_stocks=HELD, sectors=SECT, news=news(X1=(0, "MACRO_SECTOR_ONLY")))
    assert "X1" not in r["challengers"]
    r = D.decide_book(quant=q, top25=list(q), held_stocks=HELD, sectors=SECT, news=news(X1=(0, "OTHER_COMPANY_SPECIFIC")))
    assert "X1" in r["challengers"]


@pytest.mark.parametrize("ct,d,tier,want", [
    ("OTHER_COMPANY_SPECIFIC", 0, 2, "NO_MATERIAL_NEWS"),   # V 11-24: "Visa Opens New Representative Office in Cameroon"
    ("OTHER_COMPANY_SPECIFIC", 0, 3, "NO_MATERIAL_NEWS"),
    ("MA_ANNOUNCEMENT", 0, 2, "NO_MATERIAL_NEWS"), ("REGULATORY_LEGAL", 0, 2, "NO_MATERIAL_NEWS"),
    ("ANALYST_UPGRADE", 0, 1, "NO_MATERIAL_NEWS"),            # analyst actions are Tier 3 by rule
    ("OTHER_COMPANY_SPECIFIC", 0, 1, "OTHER_COMPANY_SPECIFIC"),   # a confirmed company fact (RCL 11-12)
    ("MA_ANNOUNCEMENT", 0, 1, "MA_ANNOUNCEMENT"),
    ("OTHER_COMPANY_SPECIFIC", 1, 2, "OTHER_COMPANY_SPECIFIC"),   # directional news is untouched
    ("ANALYST_DOWNGRADE", -1, 3, "ANALYST_DOWNGRADE"),
    ("NEWS_UNAVAILABLE", 0, 2, "NEWS_UNAVAILABLE"), ("MACRO_SECTOR_ONLY", 0, 2, "MACRO_SECTOR_ONLY"),
])
def test_undirected_unconfirmed_news_is_no_catalyst(ct, d, tier, want):
    """User decision 2026-11-24: direction 0 below Tier 1 is NO_MATERIAL_NEWS (so never a challenger)."""
    r, log = norm(dict(catalyst_type=ct, direction=d, tier=tier))
    assert r["catalyst_type"] == want
    assert (want == "NO_MATERIAL_NEWS" and ct != want) == any("is not a catalyst" in x for x in log)


def test_undirected_unconfirmed_news_is_unavailable_when_degraded():
    r, _ = norm(dict(catalyst_type="OTHER_COMPANY_SPECIFIC", direction=0, tier=2), layer="DEGRADED")
    assert r["catalyst_type"] == "NEWS_UNAVAILABLE"           # same treatment as any NMN on a DEGRADED pass


def test_undirected_unconfirmed_news_is_not_a_challenger():
    q = quant(["X1"] + HELD)
    lab, _ = norm(dict(catalyst_type="OTHER_COMPANY_SPECIFIC", direction=0, tier=2))
    nw = news()
    nw["X1"] = lab
    r = D.decide_book(quant=q, top25=list(q), held_stocks=HELD, sectors=SECT, news=nw)
    assert "X1" not in r["challengers"]


def test_more_than_half_unavailable_freezes_turnover():
    q = quant(["X1"] + HELD)
    nw = {s: dict(catalyst_type="NEWS_UNAVAILABLE", direction=0, confidence="LOW", news_scaled=0) for s in SECT}
    r = D.decide_book(quant=q, top25=list(q), held_stocks=HELD, sectors=SECT, news=nw, frozen=True)
    assert r["turnover_in"] == [] and r["challengers"] == []


def test_universe_exit_takes_best_fitting_challenger_without_margin():
    q = quant(["X1", "C1"] + [h for h in HELD if h != "U1"])
    uni = {"U1": {"tag": "UNIVERSE-EXIT", "count": 2}}
    r = D.decide_book(quant=q, top25=list(q), held_stocks=HELD, sectors=SECT, news=news(), universe=uni)
    assert "U1" in r["turnover_out"]
    assert r["tests"][0]["result"] == "UNIVERSE-EXIT" and r["tests"][0]["challenger"] == "X1"


def test_universe_out_first_pass_is_forced_retained():
    q = quant(["X1"] + [h for h in HELD if h != "U1"])
    uni = {"U1": {"tag": "UNIVERSE-OUT", "count": 1}}
    r = D.decide_book(quant=q, top25=list(q), held_stocks=HELD, sectors=SECT, news=news(), universe=uni)
    assert r["actions"]["U1"] == "RETAINED" and r["final"][-1] == "U1" and r["tier_units"]["U1"] == 0.5


def test_held_name_missing_without_diagnosis_is_an_error():
    q = quant([h for h in HELD if h != "U1"])
    with pytest.raises(ValueError):
        D.decide_book(quant=q, top25=list(q), held_stocks=HELD, sectors=SECT, news=news())


# ---------- Step D2 (change #1 dry run, 2026-11-06 PM) ----------
def test_funding_trim_reproduces_change1_dry_run():
    gains = {"XLV": (840.55, .0984), "AMGN": (523.80, .0503), "CVS": (1035.04, .0406)}
    pos = {s: dict(shares=v / (100 * (1 + g)), cost=100.0, type="ETF" if s == "XLV" else "Stock")
           for s, (v, g) in gains.items()}
    pos["MA"] = dict(shares=0.0, cost=0.0, type="Stock")
    q = {s: 100 * (1 + g) for s, (v, g) in gains.items()}
    q["MA"] = 650.0
    book = {"positions": pos, "cash": 0.0, "funding_queue": {}}
    syms = list(pos)
    plan = dict(actions={s: "RETAINED" for s in syms}, tier_units={s: 1.0 for s in syms},
                composite={"MA": 0.4064, "AMGN": 0.2, "CVS": -0.48},
                types={s: pos[s]["type"] for s in syms}, sectors={})
    out = X.execute_real(book, q, plan)
    raised = [x for x in out["log"] if x.startswith("D2 donor")]
    assert [x.split()[2] for x in raised] == ["XLV", "AMGN", "CVS"]
    assert book["positions"]["MA"]["shares"] * 650.0 == pytest.approx(61.63, abs=0.01)
    assert book["funding_queue"]["MA"]["target"] == pytest.approx(out["capital"] / 4)
    assert book["positions"]["MA"]["cost"] == 650.0


_LOCK_ORDER_SNIPPET = r'''
import json
from tests.test_rules import D, quant, news, SECT, HELD
q = quant(HELD)
r = D.decide_book(quant=q, top25=list(q), held_stocks=HELD, sectors=SECT, news=news(),
                  locks={"in": {"N1", "A1", "U1", "F2", "H1"}, "out": set()})
etf = D.decide_etfs(["XLV"], {s: {"trend": 1 - i / 10} for i, s in enumerate(["XLV", "XLP", "XLE", "XLF", "XLK"])},
                    ["XLP", "XLE", "XLF", "XLK", "XLV"], locks={"in": {"XLP", "XLE", "XLF", "XLK"}, "out": set()})
print(json.dumps([x for x in r["log"] + etf["log"] if x.startswith("anti-reversal")]))
'''


def test_anti_reversal_log_order_is_deterministic():
    """Locked names are logged in sorted order, whatever the string-hash seed (11-25 PM audit)."""
    import json, os, subprocess, sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    outs = set()
    for seed in ("0", "1", "2", "3", "42", "1234"):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        p = subprocess.run([sys.executable, "-c", _LOCK_ORDER_SNIPPET], cwd=root, env=env,
                           capture_output=True, text=True, check=True)
        outs.add(p.stdout.strip())
    assert len(outs) == 1
    lines = json.loads(outs.pop())
    stock = [x.split()[1] for x in lines if "cannot be turned OUT" in x]
    etf = [x.split()[2] for x in lines if x.startswith("anti-reversal: ETF")]
    assert stock == sorted(stock) and len(stock) == 5
    assert etf == sorted(etf) and len(etf) >= 2
