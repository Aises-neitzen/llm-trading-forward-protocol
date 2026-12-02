"""R4 earnings-catch reconciliation (monitor/r4.py): merge of sources, window/release rules, scorer timing, S1."""
import datetime as dt
import importlib.util
import json
import os
import pathlib
import subprocess

import pytest

HERE = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("r4", HERE / "monitor" / "r4.py")
R4 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R4)
TODAY = dt.date(2026, 11, 26)


def git(r, *a, when=None):
    env = dict(os.environ)
    if when:
        env.update(GIT_COMMITTER_DATE=when, GIT_AUTHOR_DATE=when)
    subprocess.run(["git", "-C", str(r), *a], check=True, capture_output=True, env=env)


def write(r, rel, obj):
    p = r / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(obj if isinstance(obj, str) else json.dumps(obj))


def commit(r, when):
    git(r, "add", "-A")
    git(r, "commit", "-q", "--allow-empty", "-m", "x", when=when)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q")
    git(r, "config", "user.email", "t@t")
    git(r, "config", "user.name", "t")
    git(r, "checkout", "-q", "-b", "ledger-data")
    return r


def add_pass(r, pid, now, pool, earnings):
    base = f"passes/{pid}/inputs"
    write(r, f"{base}/meta.json", {"now": now})
    write(r, f"{base}/worklist.json", {"news_and_earnings": pool})
    write(r, f"{base}/earnings.json", earnings)
    write(r, f"{base}/news.json", {"labels": {}})
    write(r, f"passes/{pid}/entry-inputs/meta.json", {"now": now})       # entry dirs are not news passes
    commit(r, now)


def monitor_branch(r, commits):
    """commits: [(when, scores_names or None, events list)] on an orphan monitor-data branch."""
    git(r, "checkout", "-q", "--orphan", "monitor-data")
    git(r, "rm", "-rq", "--cached", ".")
    for p in list(r.iterdir()):
        if p.name != ".git":
            subprocess.run(["rm", "-rf", str(p)])
    for when, names, events in commits:
        if names is not None:
            write(r, "scores/scores.json", {"as_of": when, "names": names})
        write(r, "events/2026-11-24.jsonl", "".join(json.dumps(e) + "\n" for e in events))
        commit(r, when)
    git(r, "checkout", "-q", "ledger-data")


def earn_event(sym, d, hour="amc"):
    return {"type": "earnings", "symbols": [sym], "detected_at": f"{d}T22:00:00Z",
            "data": {"report_date": d, "hour": hour, "raw_label": "BEAT"}}


def run(r, fin=None, start="2026-11-23"):
    fetch = (lambda sym, frm, to: fin.get(sym, [])) if fin is not None else None
    return R4.reconcile(r, "ledger-data", "monitor-data", fetch, start, TODAY)


def test_book_b_and_scorer_both_catch(repo):
    add_pass(repo, "2026-11-25-AM", "2026-11-25T12:04:00Z", ["ABC", "XYZ"],
             {"ABC": {"report_date": "2026-11-24", "timing": "pm", "eps_actual": 1.1, "eps_estimate": 1.0},
              "XYZ": {"report_date": "2026-10-20", "timing": "am", "eps_actual": 2.0, "eps_estimate": 2.0}})
    monitor_branch(repo, [("2026-11-25T11:58:00Z", {"ABC": {"earnings": [{"report_date": "2026-11-24"}]}, "XYZ": {}},
                           [earn_event("ABC", "2026-11-24")])])
    out = run(repo)
    evs = out["passes"][0]["events"]
    assert [(e["sym"], e["sources"], e["b_caught"], e["b_scored"], e["scorer_caught"]) for e in evs] == \
        [("ABC", ["monitor", "robinhood"], True, True, True)]                # XYZ is out of window
    assert out["summary"]["s1"] == "HOLDS" and out["summary"]["o6_book_b_95pct"] is True


def test_unreleased_and_schedule_only_are_not_counted(repo):
    add_pass(repo, "2026-11-25-PM", "2026-11-25T18:03:00Z", ["LATE", "SCHED"],
             {"LATE": {"report_date": "2026-11-25", "timing": "pm", "eps_actual": None, "eps_estimate": 1.0}})
    monitor_branch(repo, [("2026-11-25T18:00:00Z", {}, [])])
    out = run(repo, fin={"SCHED": [{"date": "2026-11-24", "hour": "bmo", "epsActual": None, "revenueActual": None}],
                         "LATE": [{"date": "2026-11-25", "hour": "amc", "epsActual": 1.2}]})
    assert out["passes"][0]["events"] == []                                 # LATE releases 21:00Z, after the pass
    assert [u["sym"] for u in out["unconfirmed"]] == ["SCHED"]
    assert out["summary"]["s1"].startswith("NO EVENTS YET")


def test_misses_are_listed_and_s1_fails(repo):
    add_pass(repo, "2026-11-25-AM", "2026-11-25T12:04:00Z", ["MISS"], {})
    monitor_branch(repo, [("2026-11-25T11:58:00Z", {"MISS": {"earnings": []}}, [])])
    out = run(repo, fin={"MISS": [{"date": "2026-11-24", "hour": "amc", "epsActual": 0.5}]})
    e = out["passes"][0]["events"][0]
    assert e["sources"] == ["finnhub"] and e["b_caught"] is False and e["scorer_caught"] is False
    assert out["summary"]["misses"] == [{"pass": "2026-11-25-AM", "sym": "MISS", "report_date": "2026-11-24",
                                         "missed_by": ["book_b", "scorer"]}]
    assert out["summary"]["s1"] == "FAILS"


def test_home_listing_date_one_day_apart_is_one_event(repo):
    add_pass(repo, "2026-11-25-PM", "2026-11-25T18:03:00Z", ["SU"],
             {"SU": {"report_date": "2026-11-24", "timing": "am", "eps_actual": None, "eps_estimate": 0.9}})
    monitor_branch(repo, [("2026-11-25T18:00:00Z", {"SU": {"earnings": [{"report_date": "2026-11-25"}]}},
                           [earn_event("SU", "2026-11-25", "bmo")])])
    evs = run(repo)["passes"][0]["events"]
    assert len(evs) == 1 and evs[0]["sources"] == ["monitor", "robinhood"]
    assert evs[0]["b_caught"] is True and evs[0]["b_scored"] is False and evs[0]["scorer_caught"] is True


def test_scores_published_after_the_bundle_do_not_count(repo):
    add_pass(repo, "2026-11-25-AM", "2026-11-25T12:04:00Z", ["ABC"],
             {"ABC": {"report_date": "2026-11-24", "timing": "pm", "eps_actual": 1.1, "eps_estimate": 1.0}})
    monitor_branch(repo, [("2026-11-25T11:58:00Z", {"ABC": {"earnings": []}}, []),
                          ("2026-11-25T12:10:00Z", {"ABC": {"earnings": [{"report_date": "2026-11-24"}]}}, [])])
    out = run(repo)
    assert out["passes"][0]["scores"]["as_of"] == "2026-11-25T11:58:00Z"
    assert out["passes"][0]["events"][0]["scorer_caught"] is False
    assert out["summary"]["s1"] == "FAILS"                                 # 0% < 95%, and below book B's 100%


def test_before_scorer_start_and_coverage_gap(repo):
    add_pass(repo, "2026-11-23-PM", "2026-11-23T18:03:00Z", ["ABC"],
             {"ABC": {"report_date": "2026-11-23", "timing": "am", "eps_actual": 1.0, "eps_estimate": 1.0}})
    add_pass(repo, "2026-11-24-PM", "2026-11-24T18:03:00Z", ["ABC"],
             {"ABC": {"report_date": "2026-11-23", "timing": "am", "eps_actual": 1.0, "eps_estimate": 1.0}})
    monitor_branch(repo, [("2026-11-24T18:00:00Z", {"OTHER": {}}, [])])
    out = run(repo)
    first, second = (r["events"][0] for r in out["passes"])
    assert first["scorer_caught"] is None and out["passes"][0]["scores"] is None
    assert second["scorer_caught"] is False and "coverage gap" in second["note"]
    sw = out["summary"]["scorer_window"]
    assert sw["pass_events"] == 1 and out["summary"]["book_b"]["caught"] == 2


def test_finnhub_errors_are_recorded_not_fatal(repo):
    add_pass(repo, "2026-11-25-AM", "2026-11-25T12:04:00Z", ["ABC"], {})
    monitor_branch(repo, [("2026-11-25T11:58:00Z", {}, [])])

    def boom(sym, frm, to):
        raise OSError("timeout")
    out = R4.reconcile(repo, "ledger-data", "monitor-data", boom, "2026-11-23", TODAY)
    assert out["sources"]["finnhub"] == "partial" and "ABC: OSError" in out["sources"]["finnhub_errors"][0]


def test_upcoming_lists_next_reports_for_latest_pool(repo):
    add_pass(repo, "2026-11-25-PM", "2026-11-25T18:03:00Z", ["MU"], {})
    monitor_branch(repo, [("2026-11-25T18:00:00Z", {}, [])])
    out = run(repo, fin={"MU": [{"date": "2026-12-03", "hour": "amc", "epsActual": None},
                                {"date": "2027-01-20", "hour": "amc", "epsActual": None}]})
    assert out["upcoming"] == [{"sym": "MU", "report_date": "2026-12-03", "hour": "amc"}]
