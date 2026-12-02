"""S4 replay tool (scripts/s4_replay.py): label and earnings substitution, decision comparison."""
import importlib.util
import pathlib

HERE = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("s4_replay", HERE / "scripts" / "s4_replay.py")
S4 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S4)
NOW = "2026-11-25T18:03:34Z"


def lab(ct="NO_MATERIAL_NEWS", d=0, tier=3, **kw):
    return dict(catalyst_type=ct, direction=d, tier=tier, conflicting=False, ambiguous=False, same_report=False,
                source="NONE", event_date=None, rationale="b", **kw)


def test_swap_news_covers_only_scored_names():
    news = {"health": {"layer": "OK"}, "labels": {"EQNR": lab("NEWS_UNAVAILABLE", tier=1), "TAK": lab()}}
    names = {"EQNR": {"label": lab("GUIDANCE_CUT", -1, 1, )}}
    out, diffs = S4.swap_news(news, names)
    assert out["labels"]["EQNR"]["catalyst_type"] == "GUIDANCE_CUT" and out["labels"]["EQNR"]["direction"] == -1
    assert out["labels"]["TAK"] == news["labels"]["TAK"]                    # not covered: keeps book B's
    assert diffs == ["EQNR: NEWS_UNAVAILABLE +0 -> GUIDANCE_CUT -1 (tier 1)"]
    assert news["labels"]["EQNR"]["catalyst_type"] == "NEWS_UNAVAILABLE"    # input not mutated


def test_swap_earnings_detection_replaces_row():
    earn = {"MU": {"report_date": "2026-09-23", "timing": "pm", "eps_actual": 3.0, "eps_estimate": 2.9, "verified": True}}
    names = {"MU": {"earnings": [{"report_date": "2026-11-24", "hour": "amc", "eps_actual": 4.1, "eps_estimate": 4.0}]}}
    out, diffs = S4.swap_earnings(earn, names, NOW)
    assert out["MU"] == {"report_date": "2026-11-24", "timing": "pm", "eps_actual": 4.1, "eps_estimate": 4.0, "verified": False}
    assert diffs and "scorer detection 2026-11-24 pm" in diffs[0]


def test_swap_earnings_home_listing_has_no_figures():
    names = {"PBR": {"earnings": [{"report_date": "2026-11-24", "hour": "bmo", "eps_actual": 8.04, "eps_estimate": 3.58,
                                   "finnhub_symbol": "PETR4.SA"}]}}
    out, _ = S4.swap_earnings({}, names, NOW)
    assert out["PBR"]["eps_actual"] is None and out["PBR"]["timing"] == "am"


def test_swap_earnings_missed_print_drops_robinhood_row():
    earn = {"NVDA": {"report_date": "2026-11-24", "timing": "pm", "eps_actual": 2.7, "eps_estimate": 2.5},
            "REGN": {"report_date": "2026-10-30", "timing": "am", "eps_actual": 20.0, "eps_estimate": 15.0},
            "TAK": {"report_date": "2026-11-24", "timing": "pm", "eps_actual": 1.0, "eps_estimate": 1.0}}
    names = {"NVDA": {"earnings": []}, "REGN": {"earnings": []}}            # TAK not covered
    out, diffs = S4.swap_earnings(earn, names, NOW)
    assert "NVDA" not in out                                               # covered, in window, not detected
    assert out["REGN"] == earn["REGN"] and out["TAK"] == earn["TAK"]       # out of window / not covered
    assert diffs == ["NVDA: in-window Robinhood report 2026-11-24 dropped (no scorer detection)"]


def test_plan_and_state_changes():
    a = {"plan_real": {"actions": {"NVDA": "RETAINED"}, "tier_units": {"NVDA": 1.0}}, "plan_shadow": {"actions": {}}}
    b = {"plan_real": {"actions": {"NVDA": "TURNOVER-OUT", "ACN": "TURNOVER-IN"}, "tier_units": {"NVDA": 0.5}},
         "plan_shadow": {"actions": {}}}
    ch, info = S4.plan_changes(a, b)
    assert ch == ["real ACN: not held -> TURNOVER-IN", "real NVDA: RETAINED -> TURNOVER-OUT"]
    assert info == ["real tier_units NVDA: 1.0 -> 0.5"]
    s1 = {"books": {"real": {"cash": 0.0, "funding_queue": {}, "positions": {"NVDA": {"shares": 1.5}}}}}
    s2 = {"books": {"real": {"cash": 0.0, "funding_queue": {}, "positions": {"NVDA": {"shares": 1.5 * (1 + 1e-9)}}}}}
    assert S4.state_changes(s1, s2) == []                                  # float noise is not a change
    s3 = {"books": {"real": {"cash": 3.0, "funding_queue": {"MA": {"target": 5}}, "positions": {"ACN": {"shares": 1.0}}}}}
    assert S4.state_changes(s1, s3) == ["real ACN: shares 0.000000 -> 1.000000", "real NVDA: shares 1.500000 -> 0.000000",
                                        "real cash: 0.00 -> 3.00",
                                        'real funding_queue: {} -> {"MA": {"target": 5}}']
