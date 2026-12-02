"""R2: the scorer's scores file as book B's news source (engine/scores.py, build-list item 5).

The fixture is the real 2026-11-27 AM research pass (ledger-data c55f297): its committed inputs, the
ledger before it, its committed plan and report, and the scores.json published on monitor-data just
before the bundle time (as_of 11:56:24Z, bundle 12:03:20Z). That pass went DEGRADED on a stale
web-search canary (O6, counted false by the user) while the scorer held NVDA and DIS news.
"""
import importlib.util
import json
import math
import os
import pathlib
import shutil
from datetime import datetime, timezone

import pytest

from engine import __main__ as M, config as C, news as N, scores as SC

REPO = pathlib.Path(__file__).resolve().parent.parent
DATA = REPO / "tests" / "data" / "bundle_1127am"
NOW = datetime(2026, 11, 27, 12, 3, 20, tzinfo=timezone.utc)

_spec = importlib.util.spec_from_file_location("s4_replay", REPO / "scripts" / "s4_replay.py")
S4 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(S4)


def scores():
    return json.loads((DATA / "scores.json").read_text(encoding="utf-8"))


def run(tmp_path, stages=None, scores_obj="keep", raw=None):
    """Run the 11-27 AM research pass; returns (exit code, plan, report text)."""
    root, b = tmp_path / "root", tmp_path / "bundle"
    (root / "ledger").mkdir(parents=True)
    (root / "universe").mkdir()
    shutil.copy(DATA / "ledger" / "state.json", root / "ledger" / "state.json")
    shutil.copy(DATA / "ledger" / "screen.json", root / "ledger" / "screen.json")
    shutil.copy(DATA / "ledger" / "sectors.json", root / "universe" / "sectors.json")
    shutil.copytree(DATA, b, ignore=shutil.ignore_patterns("ledger"))
    if scores_obj is None:
        (b / "scores.json").unlink()
    elif scores_obj != "keep":
        (b / "scores.json").write_text(json.dumps(scores_obj))
    if raw is not None:
        (b / "scores.json").write_text(raw)
    args = ["research", "--bundle", str(b), "--root", str(root)]
    if stages is not None:
        args += ["--replay-scorer-stages", stages]
    rc = M.main(args)
    plan = json.loads((root / "ledger" / "plans" / "2026-11-27-AM.json").read_text(encoding="utf-8"))
    md = (root / "reports" / "llmv2-plan-2026-11-27-AM.md").read_text(encoding="utf-8")
    return rc, plan, md


def turnover(plan):
    return {s: a for s, a in plan["plan_real"]["actions"].items() if a.startswith("TURNOVER")}


def committed_plan():
    return json.loads((DATA / "ledger" / "plan_committed.json").read_text(encoding="utf-8"))


def same_as_committed(plan):
    """Equal to the committed plan, allowing only the regime floats' last-digit repr (PC vs routine)."""
    c = committed_plan()
    a, b = dict(plan), dict(c)
    ra, rb = a.pop("regime", {}), b.pop("regime", {})
    assert a == b
    assert set(ra) == set(rb)
    for k in ra:
        if isinstance(ra[k], float):
            assert math.isclose(ra[k], rb[k], rel_tol=1e-12)
        else:
            assert ra[k] == rb[k]
    return True


# ---- flags off: no behaviour change -------------------------------------------------------------
def test_dated_flags_are_off_at_merge():
    assert C.SCORER_STAGE_E_FROM is None and C.SCORER_STAGE_F_FROM is None


def test_without_scores_the_pass_replays_to_the_committed_plan_and_report(tmp_path):
    rc, plan, md = run(tmp_path, scores_obj=None)
    assert rc == 0 and "scorer" not in plan and same_as_committed(plan)
    assert md == (DATA / "ledger" / "report_committed.md").read_text(encoding="utf-8")


def test_scores_with_flags_off_is_shadow_only(tmp_path):
    rc, plan, md = run(tmp_path)
    sc = plan.pop("scorer")
    assert sc["status"] == "SHADOW (stages off)" and sc["news_health"] == "routine canary" and sc["usable"]
    assert len(sc["covered"]) == 26 and sc["as_of"] == "2026-11-27T11:56:24Z"
    assert same_as_committed(plan)                         # decisions untouched: still frozen, no turnover
    assert plan["frozen"] and turnover(plan) == {}
    assert "scorer: SHADOW (stages off)" in md and "news_health: routine canary" in md


# ---- the 11-27 AM case (build-list item 5 tests) --------------------------------------------------
def test_1127am_on_scorer_labels_does_not_freeze(tmp_path):
    rc, plan, md = run(tmp_path, "E,F")
    assert rc == 0 and plan["scorer"]["status"] == "ON (stage E, F)"
    assert plan["scorer"]["news_health"] == "scorer coverage"
    assert plan["news_layer"] == "DEGRADED"                # the routine canary is recorded but not used
    assert not plan["frozen"] and plan["n_unavailable"] == 0
    assert turnover(plan) == {"NVDA": "TURNOVER-OUT", "DIS": "TURNOVER-IN"}
    assert "news_health: scorer coverage" in md and "(not used: news health comes from scorer coverage)" in md


def test_stage_f_alone_gives_the_same_decision(tmp_path):
    _, plan, _ = run(tmp_path, "F")
    assert not plan["frozen"] and turnover(plan) == {"NVDA": "TURNOVER-OUT", "DIS": "TURNOVER-IN"}


def test_stage_e_alone_keeps_the_routine_canary(tmp_path):
    _, plan, md = run(tmp_path, "E")
    assert plan["scorer"]["status"] == "ON (stage E)" and plan["scorer"]["news_health"] == "routine canary"
    assert plan["frozen"] and turnover(plan) == {}


# ---- FALLBACK: routine Stage 2 and its canary -----------------------------------------------------
@pytest.mark.parametrize("mutate,reason", [
    (lambda s: s.update(as_of="2026-11-27T11:20:00Z"), "stale"),
    (lambda s: s.update(as_of="2026-11-27T12:30:00Z"), "after the pass time"),
    (lambda s: s["budget"].update(tripped=True), "budget guard tripped"),
    (lambda s: s["feeds"].update(ok=False), "feeds unhealthy"),          # user decision 2026-11-28
    (lambda s: s.update(schema="r1-scores-v0"), "malformed: schema"),
    (lambda s: s.update(names={}), "malformed: no names"),
    (lambda s: s.pop("lookback"), "malformed"),
    (lambda s: s["lookback"].update(start="2026-11-25", end="2026-11-28"), "does not match the pass window"),
])
def test_unusable_scores_fall_back_and_keep_the_canary(tmp_path, mutate, reason):
    s = scores()
    mutate(s)
    rc, plan, md = run(tmp_path, "E,F", s)
    sc = plan.pop("scorer")
    assert rc == 0 and sc["status"].startswith("FALLBACK (") and reason in sc["status"]
    assert sc["news_health"] == "routine canary (FALLBACK)" and not sc["usable"]
    assert same_as_committed(plan)                         # exactly the routine's pass: frozen on the canary
    assert "scorer: FALLBACK (" in md and "news_health: routine canary (FALLBACK)" in md


def test_missing_scores_with_a_stage_on_falls_back(tmp_path):
    rc, plan, _ = run(tmp_path, "F", scores_obj=None)
    assert plan["scorer"]["status"] == "FALLBACK (scores.json missing from the bundle)"
    plan.pop("scorer")
    assert same_as_committed(plan)


def test_unreadable_scores_file_falls_back(tmp_path):
    rc, plan, _ = run(tmp_path, "F", raw="{not json")
    assert rc == 0 and plan["scorer"]["status"].startswith("FALLBACK (malformed: schema 'unreadable")


def test_fresh_edge_is_accepted():
    s = scores()
    s["as_of"] = "2026-11-27T11:28:20Z"                   # exactly SCORES_MAX_AGE_MIN before the pass
    assert SC.usable(s, NOW) == (True, None)


# ---- coverage gaps still give NEWS_UNAVAILABLE ----------------------------------------------------
def test_scorer_coverage_gap_label_stays_news_unavailable(tmp_path):
    s = scores()
    gap = dict(catalyst_type="NEWS_UNAVAILABLE", direction=0, tier=3, conflicting=False, ambiguous=False,
               same_report=False, source="NONE", event_date=None,
               rationale="coverage not verified for the window: scorer coverage starts 2026-11-26, after 2026-11-24")
    s["names"]["ACN"]["label"] = gap
    _, plan, _ = run(tmp_path, "F", s)
    assert plan["news"]["ACN"]["catalyst_type"] == "NEWS_UNAVAILABLE"
    assert plan["n_unavailable"] == 1


def test_pool_name_the_scorer_does_not_cover_keeps_the_routine_label_and_canary(tmp_path):
    """User decision 2026-11-28 (11-24 PM: uncovered MSI/SPG became NEWS_UNAVAILABLE challengers)."""
    s = scores()
    del s["names"]["ACN"]
    _, plan, md = run(tmp_path, "F", s)
    assert plan["news"]["ACN"] == committed_plan()["news"]["ACN"]        # exactly the routine's result
    assert plan["scorer"]["routine_names"] == ["ACN"] and len(plan["scorer"]["covered"]) == 25
    assert any("ACN: not covered by the scorer -> routine label, routine canary" in x for x in plan["log"])
    assert "not covered, routine label + canary: ACN" in md


def test_uncovered_name_on_an_ok_canary_keeps_no_material_news():
    log = []
    routine = {"MSI": {"catalyst_type": "NO_MATERIAL_NEWS", "direction": 0, "tier": 3}}
    labels, fell = SC.labels_from_scores(["MSI", "NVDA"], {"NVDA": {"label": {"catalyst_type": "NO_MATERIAL_NEWS"}}},
                                         routine, log)
    assert fell == ["MSI"] and labels["MSI"] is routine["MSI"]
    assert N.normalize("MSI", labels["MSI"], None, NOW, "OK", log)["catalyst_type"] == "NO_MATERIAL_NEWS"


def test_uncovered_name_without_a_routine_label_is_news_unavailable():
    labels, fell = SC.labels_from_scores(["MSI"], {}, {}, [])
    assert fell == ["MSI"] and "MSI" not in labels


def test_more_than_half_unavailable_still_freezes(tmp_path):
    s = scores()
    for sym in list(s["names"])[:]:
        s["names"][sym]["label"] = dict(s["names"][sym]["label"], catalyst_type="NEWS_UNAVAILABLE", direction=0,
                                        event_date=None)
    _, plan, _ = run(tmp_path, "F", s)
    assert plan["frozen"] and turnover(plan) == {}


def test_no_material_news_from_the_scorer_survives_a_degraded_canary():
    log = []
    lab = scores()["names"]["ACN"]["label"]
    assert lab["catalyst_type"] == "NO_MATERIAL_NEWS"
    assert N.normalize("ACN", lab, None, NOW, "OK", log)["catalyst_type"] == "NO_MATERIAL_NEWS"
    assert N.normalize("ACN", lab, None, NOW, "DEGRADED", log)["catalyst_type"] == "NEWS_UNAVAILABLE"


# ---- dated flags ----------------------------------------------------------------------------------
def test_dated_flags(monkeypatch):
    monkeypatch.setattr(C, "SCORER_STAGE_E_FROM", "2026-12-08")
    monkeypatch.setattr(C, "SCORER_STAGE_F_FROM", "2026-12-15")
    assert SC.stages_on("2026-12-07") == ()
    assert SC.stages_on("2026-12-08") == ("E",)
    assert SC.stages_on("2026-12-15") == ("E", "F")
    assert SC.stages_on("2026-12-15", forced=()) == ()     # replay override wins
    assert SC.stages_on("2026-12-01", forced=("F",)) == ("F",)


def test_dated_flag_turns_the_pass_on_without_the_replay_option(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "SCORER_STAGE_F_FROM", "2026-11-27")
    _, plan, _ = run(tmp_path)
    assert plan["scorer"]["status"] == "ON (stage F)" and not plan["frozen"]


def test_replay_option_rejects_unknown_stages(tmp_path):
    with pytest.raises(SystemExit):
        run(tmp_path, "E,X")


# ---- Stage E matches the S4 replay rule ------------------------------------------------------------
def test_earnings_from_scores_matches_s4_replay():
    t = "2026-11-25T18:03:34Z"
    now = datetime(2026, 11, 25, 18, 3, 34, tzinfo=timezone.utc)
    earn = {"MU": {"report_date": "2026-09-23", "timing": "pm", "eps_actual": 3.0, "eps_estimate": 2.9, "verified": True},
            "NVDA": {"report_date": "2026-11-24", "timing": "pm", "eps_actual": 2.7, "eps_estimate": 2.5},
            "REGN": {"report_date": "2026-10-30", "timing": "am", "eps_actual": 20.0, "eps_estimate": 15.0},
            "TAK": {"report_date": "2026-11-24", "timing": "pm", "eps_actual": 1.0, "eps_estimate": 1.0}}
    names = {"MU": {"earnings": [{"report_date": "2026-11-24", "hour": "amc", "eps_actual": 4.1, "eps_estimate": 4.0}]},
             "NVDA": {"earnings": []}, "REGN": {"earnings": []},
             "PBR": {"earnings": [{"report_date": "2026-11-24", "hour": "bmo", "eps_actual": 8.04,
                                   "eps_estimate": 3.58, "finnhub_symbol": "PETR4.SA"}]},
             "ACN": {"earnings": [{"report_date": "2026-11-26", "hour": "bmo"}]}}      # not yet released
    log = []
    ours = SC.earnings_from_scores(earn, names, now, log)
    theirs, _ = S4.swap_earnings(earn, names, t)
    assert ours == theirs
    assert "NVDA" not in ours and ours["PBR"]["eps_actual"] is None and ours["TAK"] == earn["TAK"]
    assert "ACN" not in ours
    assert any("NVDA: routine's in-window report 2026-11-24 dropped" in x for x in log)
    assert earn["NVDA"]["eps_actual"] == 2.7                  # input not mutated
