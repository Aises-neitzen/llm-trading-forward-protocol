"""Replays of audited passes: the engine must reproduce the audited (correct) outcome."""
import copy
import pytest

from engine import news as N, decide as D, execute as X, quant as Q
from tests import fixtures as F


def scored(labels, earnings=None, now=F.NOW_1112PM):
    log = []
    out = {s: N.normalize(s, labels.get(s), (earnings or {}).get(s), now, "OK", log) for s in labels}
    return out, log


def test_etf_trend_matches_routine_1112pm():
    sleeve, t = Q.etf_sleeve(F.etf_rows(F.ETF_1112PM), held={"XLV", "XLP", "XLF", "XLE", "XLK"})
    assert sleeve == ["XLV", "XLP", "XLE", "XLF", "XLK"]
    want = {"XLV": .9333, "XLP": .5333, "XLF": .4667, "XLE": .4667, "XLK": .1333, "XLB": 0.0, "XLC": -.9333}
    for s, v in want.items():
        assert t[s]["trend"] == pytest.approx(v, abs=1e-4)


def test_etf_exact_tie_keeps_held():
    rows = F.etf_rows([("XLA", .1, .1, 30), ("XLB", .05, .05, 20), ("XLK", .05, .05, 20)])
    sleeve, _ = Q.etf_sleeve(rows, held={"XLK"})
    assert sleeve.index("XLK") < sleeve.index("XLB")


def test_macro_direction_forced_to_zero():
    news, log = scored(F.LABELS_1112PM)
    assert news["VLO"]["direction"] == 0 and news["EOG"]["direction"] == 0
    assert any("VLO: MACRO_SECTOR_ONLY carries direction 0" in x for x in log)
    assert news["META"]["news_scaled"] == pytest.approx(0.3)      # Tier 3 -> LOW
    assert news["PBR"]["news_scaled"] == pytest.approx(0.6)       # Tier 2 -> MEDIUM
    assert news["CNQ"]["catalyst_type"] == "NEWS_UNAVAILABLE"     # earnings label without an RH print


def decide_1112(news):
    return D.decide_book(quant=F.QUANT_1112PM, top25=F.TOP25, sectors=F.SECTORS, news=news,
                         held_stocks=["MSFT", "AMGN", "MA", "PBR", "META", "MPC", "MU", "V", "ADP", "REGN"])


def test_1112pm_corrected_decision_rubric_as_written():
    """The audited correction: PBR stays, MSFT -> RCL. (Audited with VLO as a challenger at margin 0.0369;
    since 2026-11-24 MACRO_SECTOR_ONLY is not a challenger, so VLO is not tested at all: same outcome.)"""
    news, _ = scored(F.LABELS_1112PM)
    r = decide_1112(news)
    assert r["composite"]["VLO"] == pytest.approx(0.5538, abs=1e-4)
    assert r["composite"]["PBR"] == pytest.approx(0.5169, abs=1e-4)
    assert r["turnover_out"] == ["MSFT"] and r["turnover_in"] == ["RCL"]
    t = {x["challenger"]: x for x in r["tests"]}
    assert "VLO" not in r["challengers"] and "VLO" not in t          # MACRO_SECTOR_ONLY (user decision 11-24)
    assert t["RCL"]["held"] == "MSFT" and t["RCL"]["margin"] == pytest.approx(0.6461, abs=1e-4)


def test_1112pm_under_v5_guidance_beats_mixed_print():
    """User decision 11-13: a same-report guidance raise wins over a mixed (adjusted beat / GAAP miss) print.
    PBR stays GUIDANCE_RAISE +1 MEDIUM and is retained (VLO, MACRO_SECTOR_ONLY, is not a challenger since 11-24)."""
    news, log = scored(F.LABELS_1112PM, {"PBR": F.PBR_EARNINGS})
    assert news["PBR"]["catalyst_type"] == "GUIDANCE_RAISE" and news["PBR"]["confidence"] == "MEDIUM"
    assert "mixed (adjusted vs reported)" in news["PBR"]["reason"]
    r = decide_1112(news)
    assert r["turnover_out"] == ["MSFT"] and r["turnover_in"] == ["RCL"]
    assert "PBR" not in r["turnover_out"] and "VLO" not in r["challengers"]


def test_mixed_print_without_guidance_is_beat_low():
    lab = dict(F.LABELS_1112PM["PBR"], same_report=False)
    news, _ = scored(dict(F.LABELS_1112PM, PBR=lab), {"PBR": F.PBR_EARNINGS})
    assert (news["PBR"]["catalyst_type"], news["PBR"]["confidence"]) == ("EARNINGS_BEAT", "LOW")
    r = decide_1112(news)
    # Before 2026-11-24 VLO (MACRO_SECTOR_ONLY only) replaced PBR here at margin 0.1569. Macro/sector news
    # is no longer a challenger catalyst (user decision 11-24), so PBR stays and only MSFT -> RCL happens.
    assert r["turnover_in"] == ["RCL"] and "PBR" not in r["turnover_out"]


def test_1112pm_execution_matches_corrected_file():
    news, _ = scored(F.LABELS_1112PM)
    r = decide_1112(news)
    holdings = {k: v for k, v in F.REAL_1112AM.items() if k != "MA"}   # pre-v5 run: no funding queue
    bk = F.book(holdings)
    actions = {s: r["actions"].get(s, "RETAINED") for s in holdings}
    actions["RCL"] = "TURNOVER-IN"
    tiers = dict(r["tier_units"], XLV=1.5, XLP=1.0, XLF=1.0, XLE=1.0, XLK=0.5)
    tiers.setdefault("MA", 1.0)
    plan = dict(actions=actions, tier_units={**tiers, **{s: tiers.get(s, 1.0) for s in actions}},
                composite=r["composite"], types={s: ("ETF" if s.startswith("XL") else "Stock") for s in actions},
                sectors=F.SECTORS)
    # Spec sums tier_units over all 15 target positions; MA (unfunded, tier 1.0) is one of them.
    plan["tier_units"]["MA"] = 1.0
    plan["actions"]["MA"] = "RETAINED"
    bk["positions"]["MA"] = dict(shares=0.0, cost=0.0, type="Stock", sector="Financials")
    bk["funding_queue"] = {"MA": dict(target=1e-9, funded=0.0)}   # neutralise D2 for the pre-v5 replay
    out = X.execute_real(bk, F.QUOTES_1112PM, plan)
    p = bk["positions"]
    assert out["capital"] == pytest.approx(10342.472013, abs=1e-5)
    assert "PBR" in p and "VLO" not in p and "MSFT" not in p
    assert p["RCL"]["shares"] == pytest.approx(1.054682, abs=1e-6)
    assert p["PBR"]["shares"] == pytest.approx(88.412498, abs=1e-6)
    assert p["PBR"]["cost"] == pytest.approx(20.2503, abs=1e-4)
    assert p["MU"]["shares"] == pytest.approx(1.042170, abs=1e-6)
    assert p["MU"]["cost"] == pytest.approx(816.8272, abs=1e-4)
    assert bk["cash"] == pytest.approx(0.0, abs=1e-9)


def test_1111pm_profit_take_then_dca():
    """11-11 PM: MU trimmed at 1.19x, profit split equally into PBR and MPC."""
    h = {"MSFT": (1.372345, 527.0332), "AMGN": (1.136428, 438.845), "PBR": (74.351891, 20.6615),
         "META": (0.411314, 744.9692), "MPC": (3.481961, 413.6434), "MU": (0.957847, 690.335),
         "V": (1.567392, 421.87), "ADP": (2.22027, 300.7775), "REGN": (1.11049, 910.4856),
         "XLV": (4.536876, 168.6698), "XLP": (5.116216, 87.5), "XLF": (14.273427, 57.687),
         "XLE": (5.499525, 60.715), "XLK": (1.936823, 173.97)}
    q = {"MSFT": 521.64, "AMGN": 463.1951, "PBR": 18.035, "META": 640.65, "MPC": 396.375, "MU": 824.225,
         "V": 423.27, "ADP": 304.55, "REGN": 933.06, "XLV": 187.91, "XLP": 90.7195, "XLF": 58.42,
         "XLE": 63.095, "XLK": 176.12}
    bk = F.book(h)
    comp = {s: 0.3 for s in h}
    comp.update(MSFT=-0.5, META=-0.4)
    plan = dict(actions={s: "RETAINED" for s in h}, tier_units={s: 1.0 for s in h}, composite=comp,
                types={s: ("ETF" if s.startswith("XL") else "Stock") for s in h}, sectors=F.SECTORS)
    X.execute_real(bk, q, plan)
    p = bk["positions"]
    assert p["MU"]["shares"] == pytest.approx(0.802251, abs=1e-6) and p["MU"]["cost"] == 824.225
    assert p["PBR"]["shares"] == pytest.approx(77.90737, abs=1e-6)
    assert p["PBR"]["cost"] == pytest.approx(20.5416, abs=1e-4)
    assert p["MPC"]["shares"] == pytest.approx(3.643735, abs=1e-6)
    assert p["MPC"]["cost"] == pytest.approx(412.8767, abs=1e-4)
