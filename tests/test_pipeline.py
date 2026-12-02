"""End-to-end: raw Robinhood scan + model-written inputs -> decision -> new ledger -> report."""
import json
import re
import os
import shutil
import subprocess
import sys

import pytest

from engine import __main__ as M, ledger as L

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUNDLE = os.path.join(REPO, "tests", "data", "bundle_1112pm")


@pytest.fixture
def root(tmp_path):
    subprocess.run([sys.executable, os.path.join(REPO, "scripts", "seed_ledger.py"), "--root", str(tmp_path)],
                   check=True, capture_output=True)
    return tmp_path


def bundle(tmp_path, **override):
    d = tmp_path / "bundle"
    shutil.copytree(BUNDLE, d)
    for name, obj in override.items():
        (d / f"{name}.json").write_text(json.dumps(obj))
    return str(d)


def test_full_pass_end_to_end(root, tmp_path):
    seed = L.load(str(root / "ledger" / "state.json"))
    assert M.main(["full", "--bundle", bundle(tmp_path), "--root", str(root)]) == 0
    st = L.load(str(root / "ledger" / "state.json"))
    assert st["prev_sha256"] == seed["sha256"]
    real = st["books"]["real"]["positions"]
    assert "VLO" not in real and real["PBR"]["shares"] == pytest.approx(88.412498, abs=1e-6)
    # No sale -> no spare cash: MA is funded only by the 3 donor trims (XLV 4%, AMGN 3%, XLE 3%).
    assert real["MA"]["shares"] * 655.835 == pytest.approx(60.79, abs=0.01)
    assert st["books"]["real"]["funding_queue"]["MA"]["target"] == pytest.approx(687.86, abs=0.01)
    assert st["books"]["real"]["cash"] == pytest.approx(0.0, abs=1e-9)
    assert st["books"]["shadow"]["universe"] == {"RELX": 1}
    assert st["same_day"]["real"]["out"] == ["MSFT"]
    md = (root / "reports" / "llmv2-run-2026-11-12-PM.md").read_text(encoding="utf-8")
    assert "VLO: MACRO_SECTOR_ONLY carries direction 0" in md
    assert "| PBR | VLO |" not in md      # MACRO_SECTOR_ONLY is not a challenger (user decision 2026-11-24)
    assert "guidance from the same report scored instead" in md


def test_research_then_entry_next_day(root, tmp_path):
    meta = {"now": "2026-11-13T12:10:00Z", "session": "research"}
    b = bundle(tmp_path, meta=meta)
    assert M.main(["research", "--bundle", b, "--root", str(root)]) == 0
    before = L.load(str(root / "ledger" / "state.json"))
    assert before["pass_id"] == "2026-11-12-PM"                     # research never touches the ledger
    plan = json.loads((root / "ledger" / "plans" / "2026-11-13-AM.json").read_text())
    assert plan["plan_real"]["actions"]["PBR"] == "RETAINED"
    assert plan["news"]["PBR"]["catalyst_type"] == "GUIDANCE_RAISE"
    (tmp_path / "bundle" / "meta.json").write_text(json.dumps({"now": "2026-11-13T14:32:00Z"}))
    assert M.main(["entry", "--bundle", b, "--root", str(root)]) == 0
    st = L.load(str(root / "ledger" / "state.json"))
    assert st["pass_id"] == "2026-11-13-AM" and st["same_day"]["date"] == "2026-11-13"
    # A second entry on the same plan must refuse: the ledger moved on since the plan was made.
    assert M.main(["entry", "--bundle", b, "--root", str(root)]) == 2


def test_quote_typo_stops_the_pass(root, tmp_path):
    q = json.load(open(os.path.join(BUNDLE, "quotes.json")))
    q["MPC"] = 41.4155                                               # dropped digit
    assert M.main(["full", "--bundle", bundle(tmp_path, quotes=q), "--root", str(root)]) == 2
    assert L.load(str(root / "ledger" / "state.json"))["pass_id"] == "2026-11-12-PM"
    assert (root / "reports" / "llmv2-FAILURE-2026-11-12-PM.md").exists()


def test_large_rise_is_accepted_with_a_warning(root, tmp_path):
    """2026-11-23: NVDA opened +20% above its research-pass price on real news. Rises never stop the pass."""
    q = json.load(open(os.path.join(BUNDLE, "quotes.json")))
    q["MPC"] = round(q["MPC"] * 1.20, 4)
    assert M.main(["full", "--bundle", bundle(tmp_path, quotes=q), "--root", str(root)]) == 0
    md = (root / "reports" / "llmv2-run-2026-11-12-PM.md").read_text(encoding="utf-8")
    assert re.search(r"MPC quote \+(19|20|21)\.\d% above research-pass price .*accepted", md)


def test_extra_digit_rise_still_stops_the_pass(root, tmp_path):
    q = json.load(open(os.path.join(BUNDLE, "quotes.json")))
    q["MPC"] = round(q["MPC"] * 10, 4)                              # extra digit
    assert M.main(["full", "--bundle", bundle(tmp_path, quotes=q), "--root", str(root)]) == 2
    assert L.load(str(root / "ledger" / "state.json"))["pass_id"] == "2026-11-12-PM"


def test_tampered_ledger_is_rejected(root, tmp_path):
    p = root / "ledger" / "state.json"
    st = json.loads(p.read_text())
    st["books"]["real"]["cash"] = 1000.0
    p.write_text(json.dumps(st))
    assert M.main(["full", "--bundle", bundle(tmp_path), "--root", str(root)]) == 2
    with pytest.raises(ValueError):
        L.load(str(p))


def test_prepare_lists_the_work(root, tmp_path):
    b = bundle(tmp_path)
    assert M.main(["prepare", "--bundle", b, "--root", str(root)]) == 0
    w = json.loads((tmp_path / "bundle" / "worklist.json").read_text())
    assert len(w["news_and_earnings"]) == 26 and "META" in w["news_and_earnings"]
    assert w["fundamentals_for_universe_exit"] == ["RELX"]


def test_rows_lost_in_transfer_stop_the_pass(root, tmp_path):
    b = bundle(tmp_path)
    p = os.path.join(b, "scans", "band_all.json")
    raw = json.load(open(p))
    raw["data"]["result"]["results"] = raw["data"]["result"]["results"][:150]
    json.dump(raw, open(p, "w"))
    assert M.main(["full", "--bundle", b, "--root", str(root)]) == 2


def test_missing_etf_stops_the_pass(root, tmp_path):
    etfs = [e for e in json.load(open(os.path.join(BUNDLE, "etfs.json"))) if e["symbol"] != "XLC"]
    assert M.main(["full", "--bundle", bundle(tmp_path, etfs=etfs), "--root", str(root)]) == 2


def test_full_scan_plus_band_covers_truncation(root, tmp_path):
    """Full scan (200 of 208, capped) + band 1 (all 148 names $70B-$200B) = all 208 names."""
    sectors = json.load(open(os.path.join(BUNDLE, "sectors.json")))
    b = bundle(tmp_path, sectors=dict(sectors, IBN="Financials"))   # band 1 (11-13) brings IBN into the top 25
    shutil.copy(os.path.join(REPO, "tests", "data", "band1_1113.json"), os.path.join(b, "scans", "band1.json"))
    assert M.main(["full", "--bundle", b, "--root", str(root)]) == 0
    md = (root / "reports" / "llmv2-run-2026-11-12-PM.md").read_text(encoding="utf-8")
    assert "SCAN-TRUNCATED" not in md
    assert "truncation covered: the scans together return all 208 matching names" in md


def test_full_scan_alone_still_flags_truncation(root, tmp_path):
    assert M.main(["full", "--bundle", bundle(tmp_path), "--root", str(root)]) == 0
    md = (root / "reports" / "llmv2-run-2026-11-12-PM.md").read_text(encoding="utf-8")
    assert "SCAN-TRUNCATED" in md


def test_entry_worklist_lists_quotes_from_plan(root, tmp_path):
    b = bundle(tmp_path, meta={"now": "2026-11-13T12:10:00Z"})
    assert M.main(["research", "--bundle", b, "--root", str(root)]) == 0
    (tmp_path / "bundle" / "meta.json").write_text(json.dumps({"now": "2026-11-13T14:31:00Z"}))
    assert M.main(["entry-worklist", "--bundle", b, "--root", str(root)]) == 0
    w = json.loads((tmp_path / "bundle" / "worklist.json").read_text())["quotes_for_execution"]
    assert "SPY" in w and "PBR" in w and "RELX" in w and "MA" in w
    (tmp_path / "bundle" / "meta.json").write_text(json.dumps({"now": "2026-11-16T14:31:00Z"}))
    assert M.main(["entry-worklist", "--bundle", b, "--root", str(root)]) == 2   # no plan for that day


def test_trading_cost_estimate_is_recorded_and_reported(root, tmp_path):
    """11-12 PM bundle: MA funded $60.79 from three donor trims -> $121.58 traded, 5bp/side = $0.0608."""
    assert M.main(["full", "--bundle", bundle(tmp_path), "--root", str(root)]) == 0
    st = L.load(str(root / "ledger" / "state.json"))
    real = st["costs"]["real"]
    assert real["turnover"] == pytest.approx(121.58, abs=0.02) and real["passes"] == 1
    assert real["cost"] == pytest.approx(real["turnover"] * 5 / 1e4)
    assert st["costs"]["shadow"]["turnover"] == pytest.approx(0.0, abs=1e-9)      # shadow had no trades
    md = (root / "reports" / "llmv2-run-2026-11-12-PM.md").read_text(encoding="utf-8")
    assert "## Trading costs (estimate at 5bp per side" in md and "After estimated costs this pass" in md
    # the books themselves are not charged: Step F still reconciles to the mark-to-market capital
    assert sum(p["shares"] for p in st["books"]["real"]["positions"].values()) > 0


def test_costs_accumulate_across_passes(root, tmp_path):
    b = bundle(tmp_path, meta={"now": "2026-11-13T12:10:00Z"})
    assert M.main(["research", "--bundle", b, "--root", str(root)]) == 0
    (tmp_path / "bundle" / "meta.json").write_text(json.dumps({"now": "2026-11-13T14:32:00Z"}))
    assert M.main(["entry", "--bundle", b, "--root", str(root)]) == 0
    st = L.load(str(root / "ledger" / "state.json"))
    assert st["costs"]["real"]["passes"] == 1 and st["costs"]["real"]["turnover"] > 0


def _day_through_pm(root, tmp_path):
    """Seed (11-12 PM) -> 11-13 PM full pass: the ledger now holds an engine-applied pass."""
    b = bundle(tmp_path, meta={"now": "2026-11-13T18:05:00Z"})
    assert M.main(["full", "--bundle", b, "--root", str(root)]) == 0
    assert L.load(str(root / "ledger" / "state.json"))["prev_sha256"] is not None
    return b


def test_duplicate_pm_fire_is_refused_and_ledger_unchanged(root, tmp_path):
    """11-13 had a duplicate scheduler fire. Before the guard a second `full` re-ran the funding trim."""
    b = _day_through_pm(root, tmp_path)
    p = root / "ledger" / "state.json"
    before = p.read_bytes()
    hist = (root / "ledger" / "history" / "2026-11-13-PM.json").read_bytes()
    assert M.main(["full", "--bundle", b, "--root", str(root)]) == 2
    assert p.read_bytes() == before
    assert (root / "ledger" / "history" / "2026-11-13-PM.json").read_bytes() == hist
    note = (root / "reports" / "llmv2-FAILURE-2026-11-13-PM.md").read_text(encoding="utf-8")
    assert "duplicate pass: the ledger already holds 2026-11-13-PM" in note


def test_late_research_and_entry_after_pm_are_refused(root, tmp_path):
    """A late or duplicate AM research fire after the PM must not make a new plan that an entry then executes."""
    b = _day_through_pm(root, tmp_path)
    before = (root / "ledger" / "state.json").read_bytes()
    (tmp_path / "bundle" / "meta.json").write_text(json.dumps({"now": "2026-11-13T12:10:00Z"}))
    assert M.main(["research", "--bundle", b, "--root", str(root)]) == 2
    assert not (root / "ledger" / "plans" / "2026-11-13-AM.json").exists()
    (tmp_path / "bundle" / "meta.json").write_text(json.dumps({"now": "2026-11-13T14:32:00Z"}))
    assert M.main(["entry-worklist", "--bundle", b, "--root", str(root)]) == 2
    assert M.main(["entry", "--bundle", b, "--root", str(root)]) == 2
    assert (root / "ledger" / "state.json").read_bytes() == before


def test_retry_after_failure_still_runs_and_next_day_is_not_blocked(root, tmp_path):
    """A failed attempt never writes the ledger, so the retry runs; the next day's passes are unaffected."""
    q = json.load(open(os.path.join(BUNDLE, "quotes.json")))
    bad = dict(q, MPC=41.4155)
    b = bundle(tmp_path, meta={"now": "2026-11-13T18:05:00Z"}, quotes=bad)
    assert M.main(["full", "--bundle", b, "--root", str(root)]) == 2             # quote typo
    (tmp_path / "bundle" / "quotes.json").write_text(json.dumps(q))
    assert M.main(["full", "--bundle", b, "--root", str(root)]) == 0             # retry succeeds
    assert L.load(str(root / "ledger" / "state.json"))["pass_id"] == "2026-11-13-PM"
    (tmp_path / "bundle" / "meta.json").write_text(json.dumps({"now": "2026-11-16T12:05:00Z"}))
    assert M.main(["research", "--bundle", b, "--root", str(root)]) == 0         # Monday is not blocked
