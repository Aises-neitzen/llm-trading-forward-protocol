"""R1 scorer: filing/headline labelling, filters, budget guard, aggregation, engine compatibility.

No network and no API: a fake EDGAR fetch and a fake Anthropic client stand in for both.
"""
import datetime as dt
import importlib.util
import json
import pathlib
from types import SimpleNamespace

import pytest

from engine import news as N

HERE = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("scorer", HERE / "monitor" / "scorer.py")
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 11, 24, 12, 0, tzinfo=UTC)      # window 11-21..11-24
WATCH = ["SU", "NVDA", "MPC", "EQNR"]

SU_FILING = {
    "id": "sec:0001104659-26-131149", "type": "filing", "symbols": ["SU"],
    "detected_at": "2026-11-23T12:05:00Z", "source_time": "2026-11-23T12:01:00.000Z",
    "data": {"form": "6-K", "items": "", "filing_date": "2026-11-23",
             "url": "https://www.sec.gov/Archives/edgar/data/311337/000110465926131149/tm2630499d1_6k.htm"},
}
COVER = "<html><body><p>FORM 6-K</p><p>Exhibit 99.1 News release dated November 23, 2026</p></body></html>"
EX99 = ("<html><body><p>Suncor Energy names Max Chan Chief Financial Officer</p>"
        "<p>Calgary, November 23, 2026 - Suncor today announced the appointment of Max Chan as CFO, "
        "effective January 4, 2027, after a comprehensive search.</p>" + "<p>filler text</p>" * 30 + "</body></html>")
INDEX = {"directory": {"item": [
    {"name": "0001104659-26-131149-index.html"}, {"name": "tm2630499d1_6k.htm"},
    {"name": "tm2630499d1_ex99-1.htm"}, {"name": "tm2630499d1_ex99-1img001.jpg"}]}}


def fake_fetch(url):
    if url.endswith("index.json"):
        return json.dumps(INDEX)
    if url.endswith("_6k.htm"):
        return COVER
    if url.endswith("ex99-1.htm"):
        return EX99
    raise AssertionError(url)


def news(eid, sym, headline, t, focused=True):
    return {"id": eid, "type": "news", "symbols": [sym], "detected_at": t, "source_time": t,
            "data": {"headline": headline, "source": "fiscal.ai", "url": "https://x/" + eid, "focused": focused,
                     "tagged_symbol_count": 1 if focused else 9}}


def label(ct="OTHER_COMPANY_SPECIFIC", d=1, tier=1, ev="2026-11-23", readable=True, **kw):
    out = dict(rationale="r", readable=readable, catalyst_type=ct, direction=d, tier=tier, conflicting=False,
               ambiguous=False, same_report=False, event_date=ev)
    out.update(kw)
    return out


class FakeClient:
    """Answers with queued labels; records every request."""
    def __init__(self, labels=(), stop="end_turn", fail=None):
        self.labels, self.stop, self.fail, self.calls = list(labels), stop, fail, []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        if self.fail:
            raise self.fail
        body = json.dumps(self.labels.pop(0)) if self.labels else "{}"
        return SimpleNamespace(stop_reason=self.stop, usage=SimpleNamespace(input_tokens=2000, output_tokens=300),
                               content=[SimpleNamespace(type="text", text=body)])


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "DATA", tmp_path)
    monkeypatch.setattr(S, "watchlist", lambda: WATCH)
    monkeypatch.setattr(S, "now", lambda: NOW)
    monkeypatch.setattr(S.time, "sleep", lambda s: None)
    (tmp_path / "events").mkdir()
    (tmp_path / "heartbeat.json").write_text(json.dumps({"at": "2026-11-24T11:58:00Z", "sources": {
        "sec": {"consecutive_errors": 0}, "news": {"consecutive_errors": 0}}}))
    (tmp_path / "events" / "2026-11-10.jsonl").write_text("")   # monitor history starts 11-10
    return tmp_path


def write_events(data, events, day="2026-11-23"):
    with open(data / "events" / f"{day}.jsonl", "a") as f:
        for e in events:
            f.write(json.dumps(e) + "\n")


def run(client, **kw):
    return S.run(client=client, t_now=NOW, fetch=fake_fetch, **kw)


def test_6k_exhibit_is_read_and_labelled(data):
    """The 11-24 SU miss: the 6-K cover says nothing; the CFO news is in EX-99.1."""
    write_events(data, [SU_FILING])
    c = FakeClient([label()])
    counts, scores = run(c)
    assert counts == {"LABELLED": 1}
    sent = c.calls[0]["messages"][0]["content"]
    assert "Max Chan" in sent and "tm2630499d1_ex99-1.htm" in sent and ".jpg" not in sent
    assert c.calls[0]["model"] == "claude-haiku-5-5"
    assert c.calls[0]["output_config"]["format"]["type"] == "json_schema"
    lab = scores["names"]["SU"]["label"]
    assert (lab["catalyst_type"], lab["direction"], lab["tier"], lab["source"]) == ("OTHER_COMPANY_SPECIFIC", 1, 1, "PRIMARY")
    assert lab["event_date"] == "2026-11-23"
    # the label log keeps the source text for the local classifier
    rec = json.loads((data / "scores" / "labels" / "2026-11-24.jsonl").read_text().splitlines()[0])
    assert "Max Chan" in rec["source_text"] and rec["model"] == "claude-haiku-5-5" and rec["prompt_version"]
    assert rec["cost_usd"] == pytest.approx((2000 * 0.10 + 300 * 0.50) / 1e6)


def test_label_feeds_the_engine_unchanged(data):
    write_events(data, [SU_FILING])
    _, scores = run(FakeClient([label()]))
    lab = scores["names"]["SU"]["label"]
    res = N.normalize("SU", lab, None, NOW, "OK", [])
    assert (res["catalyst_type"], res["direction"], res["confidence"]) == ("OTHER_COMPANY_SPECIFIC", 1, "HIGH")
    for s in WATCH:   # every name's label must be accepted by the engine as it stands
        N.normalize(s, scores["names"][s]["label"], None, NOW, "OK", [])


def test_second_run_makes_no_calls_and_keeps_labels(data):
    write_events(data, [SU_FILING])
    run(FakeClient([label()]))
    c = FakeClient()
    counts, scores = run(c)
    assert c.calls == [] and counts == {}
    assert scores["names"]["SU"]["label"]["direction"] == 1


def test_headline_filters(data):
    write_events(data, [
        news("news:1", "NVDA", "Nvidia shares jump 5% after reinstatement", "2026-11-23T14:10:00Z"),
        news("news:2", "NVDA", "Why Nvidia stock is soaring today", "2026-11-23T14:20:00Z"),
        news("news:3", "NVDA", "Nvidia board reinstates Jensen Huang as CEO", "2026-11-23T14:00:00Z"),
        news("news:4", "NVDA", "NVIDIA board reinstates Jensen Huang as CEO.", "2026-11-23T15:00:00Z"),
        news("news:5", "NVDA", "Chip stocks and the AI trade: a roundup", "2026-11-23T15:30:00Z", focused=False),
    ])
    c = FakeClient([label(tier=2)])
    counts, scores = run(c)
    assert counts == {"FILTERED": 4, "LABELLED": 1}
    assert len(c.calls) == 1 and "reinstates Jensen Huang" in c.calls[0]["messages"][0]["content"]
    st = {i["id"]: i for i in scores["names"]["NVDA"]["items"]}
    assert st["news:4"]["status"] == "FILTERED"
    log = [json.loads(l) for l in (data / "scores" / "labels" / "2026-11-24.jsonl").read_text().splitlines()]
    assert {r["reason"].split(" ")[0] for r in log if r["status"] == "FILTERED"} == {"RECAP/OPINION", "DUPLICATE", "UNFOCUSED"}


def test_rubric_rules_enforced_in_code(data):
    write_events(data, [
        news("news:10", "MPC", "Oil prices climb as OPEC holds output", "2026-11-23T13:00:00Z"),
        news("news:11", "EQNR", "Equinor raised to Buy at Example Bank", "2026-11-23T13:00:00Z"),
        news("news:12", "NVDA", "Nvidia confirms CEO return", "2026-11-23T13:00:00Z"),
    ])
    c = FakeClient([label("MACRO_SECTOR_ONLY", 1, 2), label("ANALYST_UPGRADE", 1, 1), label(tier=1)])
    _, scores = run(c)
    n = scores["names"]
    assert n["MPC"]["label"]["catalyst_type"] == "MACRO_SECTOR_ONLY" and n["MPC"]["label"]["direction"] == 0
    assert n["EQNR"]["label"]["tier"] == 3
    assert n["NVDA"]["label"]["tier"] == 2 and n["NVDA"]["label"]["source"] == "WEB"   # a headline is never tier 1


def test_budget_guard_skips_and_marks_unavailable(data):
    write_events(data, [SU_FILING])
    st = S.State(data / "scorer_state.json")
    st.month(NOW)["usd"] = 9.9999
    st.save()
    c = FakeClient([label()])
    counts, scores = run(c)
    assert c.calls == [] and counts == {"SKIPPED_BUDGET": 1}
    assert scores["budget"]["tripped"] is True
    lab = scores["names"]["SU"]["label"]
    assert lab["catalyst_type"] == "NEWS_UNAVAILABLE" and lab["source"] == "PRIMARY" and lab["event_date"] == "2026-11-23"
    counts, _ = run(FakeClient([label()]))   # never retried
    assert counts == {}


def test_headline_day_cap_marks_truncated(data):
    write_events(data, [news("news:20", "MPC", "Marathon Petroleum agrees to sell refinery", "2026-11-23T13:00:00Z")])
    st = S.State(data / "scorer_state.json")
    st.s["headline_days"]["2026-11-24"] = 400
    st.save()
    c = FakeClient([label()])
    counts, scores = run(c)
    assert c.calls == [] and counts == {"TRUNCATED": 1}
    assert scores["names"]["MPC"]["label"]["catalyst_type"] == "NEWS_UNAVAILABLE"


def test_api_errors_retry_then_unreadable(data):
    write_events(data, [SU_FILING])
    for n in (1, 2):
        counts, scores = run(FakeClient(fail=RuntimeError("API 529: overloaded")))
        assert counts == {"ERROR": 1}
        assert scores["names"]["SU"]["label"]["catalyst_type"] == "NEWS_UNAVAILABLE"
    counts, scores = run(FakeClient(fail=RuntimeError("API 529: overloaded")))
    assert counts == {"UNREADABLE": 1}
    c = FakeClient([label()])
    assert run(c)[0] == {} and c.calls == []


def test_edgar_down_is_retried(data, monkeypatch):
    write_events(data, [SU_FILING])

    def down(url):
        raise S.urllib.error.URLError("timed out")
    counts, _ = S.run(client=FakeClient([label()]), t_now=NOW, fetch=down)
    assert counts == {"ERROR": 1}
    counts, scores = run(FakeClient([label()]))
    assert counts == {"LABELLED": 1} and scores["names"]["SU"]["label"]["direction"] == 1


def test_refusal_or_unreadable_filing(data):
    write_events(data, [SU_FILING])
    counts, scores = run(FakeClient([label("NEWS_UNAVAILABLE", 0, 1, readable=False)]))
    assert counts == {"UNREADABLE": 1}
    assert scores["names"]["SU"]["label"]["catalyst_type"] == "NEWS_UNAVAILABLE"


def test_stop_reason_not_end_turn(data):
    write_events(data, [news("news:30", "MPC", "Marathon Petroleum agrees to sell refinery", "2026-11-23T13:00:00Z")])
    counts, _ = run(FakeClient([label()], stop="refusal"))
    assert counts == {"UNREADABLE": 1}


def test_conflicting_and_best_item(data):
    write_events(data, [
        news("news:40", "NVDA", "Nvidia faces antitrust probe, report says", "2026-11-22T13:00:00Z"),
        dict(SU_FILING, id="sec:nvda", symbols=["NVDA"]),
    ])
    c = FakeClient([label("REGULATORY_LEGAL", -1, 2, ev="2026-11-22"), label(ev="2026-11-23")])
    _, scores = run(c)
    lab = scores["names"]["NVDA"]["label"]
    assert lab["direction"] == 1 and lab["tier"] == 1 and lab["conflicting"] is True and lab["rationale"].startswith("[sec:nvda]")
    assert N.normalize("NVDA", lab, None, NOW, "OK", [])["confidence"] == "MEDIUM"   # downgraded once


def test_quiet_name_and_coverage_rules(data):
    _, scores = run(FakeClient())
    assert scores["names"]["MPC"]["label"]["catalyst_type"] == "NO_MATERIAL_NEWS"
    hb = json.loads((data / "heartbeat.json").read_text())
    hb["sources"]["sec"]["consecutive_errors"] = 7
    (data / "heartbeat.json").write_text(json.dumps(hb))
    _, scores = run(FakeClient())
    assert scores["names"]["MPC"]["label"]["catalyst_type"] == "NEWS_UNAVAILABLE"
    assert scores["feeds"]["ok"] is False


def test_name_added_later_reads_unavailable_until_covered(data, monkeypatch):
    run(FakeClient())
    monkeypatch.setattr(S, "watchlist", lambda: WATCH + ["IBN"])
    _, scores = run(FakeClient())
    assert scores["names"]["IBN"]["coverage"]["since"] == "2026-11-24"
    assert scores["names"]["IBN"]["label"]["catalyst_type"] == "NEWS_UNAVAILABLE"
    assert scores["names"]["MPC"]["label"]["catalyst_type"] == "NO_MATERIAL_NEWS"


def test_out_of_window_and_routine_items(data):
    write_events(data, [news("news:50", "MPC", "Marathon Petroleum to present at conference", "2026-11-23T13:00:00Z"),
                        news("news:51", "EQNR", "Equinor signs gas deal", "2026-11-19T13:00:00Z")], day="2026-11-23")
    c = FakeClient([label(ev="2026-11-19"), label("NO_MATERIAL_NEWS", 0, 1)])   # processed oldest first
    _, scores = run(c)
    assert scores["names"]["MPC"]["label"]["catalyst_type"] == "NO_MATERIAL_NEWS"
    assert scores["names"]["MPC"]["coverage"]["headlines_labelled"] == 1
    assert scores["names"]["EQNR"]["label"]["catalyst_type"] == "NO_MATERIAL_NEWS"   # 11-19 is outside 11-21..11-24
    assert scores["names"]["EQNR"]["items"] == []


def test_earnings_detections_listed_not_labelled(data):
    write_events(data, [
        {"id": "earn:MPC:2026-11-23", "type": "earnings", "symbols": ["MPC"], "detected_at": "2026-11-23T21:30:00Z",
         "source_time": None, "data": {"report_date": "2026-11-23", "hour": "amc", "raw_label": "BEAT",
                                        "eps_actual": 4.1, "eps_estimate": 3.5, "eps_surprise_pct": 17.1,
                                        "needs_confirmation": True}},
        news("news:60", "MPC", "Marathon Petroleum reports third-quarter results", "2026-11-23T21:00:00Z"),
    ])
    _, scores = run(FakeClient([label("EARNINGS_BEAT", 1, 1)]))
    n = scores["names"]["MPC"]
    assert n["earnings"][0]["raw_label"] == "BEAT"
    assert n["label"]["catalyst_type"] == "NO_MATERIAL_NEWS" and "earnings detected: 2026-11-23" in n["label"]["rationale"]


def test_worst_case_cost_bounds_a_real_call():
    text = "x" * 30000
    assert S.worst_case_cost(text) > S.call_cost({"input_tokens": 30000 // 3, "output_tokens": S.MAX_TOKENS})
    assert S.call_cost({"input_tokens": 1_000_000, "output_tokens": 1_000_000}) == pytest.approx(0.60)


def test_html_text_drops_scripts():
    assert S.html_text("<p>A&nbsp;B</p><script>x()</script><div>C</div>") == "A B\nC"


def test_confirmed_fact_outranks_tier3_analyst_action(data):
    write_events(data, [SU_FILING, news("news:70", "SU", "Goldman Sachs cuts Suncor price target", "2026-11-24T03:00:00Z")])
    _, scores = run(FakeClient([label(d=0), label("ANALYST_DOWNGRADE", -1, 3, ev="2026-11-24")]))
    lab = scores["names"]["SU"]["label"]
    assert (lab["catalyst_type"], lab["direction"], lab["tier"]) == ("OTHER_COMPANY_SPECIFIC", 0, 1)


def test_any_exhibit_name_is_read_but_not_index_or_full_submission(data, monkeypatch):
    seen = []
    index = {"directory": {"item": [{"name": "0001171843-26-007614-index.html"}, {"name": "0001171843-26-007614.txt"},
                                    {"name": "exh_991.htm"}, {"name": "f6k_112026.htm"}]}}

    def fetch(url):
        seen.append(url.rsplit("/", 1)[1])
        if url.endswith("index.json"):
            return json.dumps(index)
        return "<p>Equinor press release: production update</p>" + "<p>x</p>" * 100
    ev = dict(SU_FILING, id="sec:eqnr", symbols=["EQNR"],
              data=dict(SU_FILING["data"], url="https://www.sec.gov/Archives/edgar/data/1140625/000117184326007614/f6k_112026.htm"))
    write_events(data, [ev])
    S.run(client=FakeClient([label()]), t_now=NOW, fetch=fetch)
    assert seen == ["index.json", "f6k_112026.htm", "exh_991.htm"]


# ---- v1.1 (2026-11-24 PM audit, ACN decision-changing error) ----
def news_url(eid, sym, headline, t, url):
    e = news(eid, sym, headline, t)
    e["data"]["url"] = url
    return e


@pytest.mark.parametrize("url,listing", [
    ("https://www.portugalbusinessesnews.com/portugal-business-news-latest", True),   # the ACN case
    ("https://glenbrook.com/payments-news/all-payments-news/", True),
    ("https://www.businesswire.com/newsroom/industry/health/pharmaceutical", True),
    ("https://www.globenewswire.com/news/heathcare/pharmaceuticals", True),
    ("https://www.finanznachrichten.de/nachrichten-aktien/chubb-limited.htm", True),
    ("https://www.caribbeannewsdigital.com/prnewswire", True),
    ("https://example.com/", True),
    # stories: digits in the path, an item id in the query, or a real slug
    ("https://www.moomoo.com/stock/MPC-US?chain_id=Name1K9-3FXPhg.1lg96q0", False),   # analyst PT news, kept
    ("https://www.kipost.net/news/articleViewAmp.html?idxno=343487", False),
    ("https://www.globenewswire.com/news-release/2026/11/19/3406359/0/en/transaction-in-own-shares.html", False),
    ("https://www.marketscreener.com/news/conocophillips-agrees-to-4-43-billion-sale-of-norwegian-assets", False),
    ("https://sustainabilitymag.com/news/cdp-businesses-need-consistency-clarity-and-confidence", False),
    ("https://energydigital.com/company-reports/how-schneider-electric-is-electrifying-europes-future", False),
    ("https://example.com/news/meta-drops-goal", False),          # short story slug without a listing word
    ("https://x/news:1", False), (None, False), ("", False), ("not a url", False),
])
def test_listing_url(url, listing):
    assert S.listing_url(url) is listing


def test_listing_url_headline_is_filtered_not_sent(data):
    write_events(data, [news_url("news:60", "MPC", "Marathon Petroleum Plans Workforce Reduction in Ohio",
                                 "2026-11-23T13:00:00Z", "https://www.ohiobiz.com/ohio-business-news-latest")])
    c = FakeClient([label(tier=2)])
    counts, scores = run(c)
    assert counts == {"FILTERED": 1} and c.calls == []
    assert scores["names"]["MPC"]["label"]["catalyst_type"] == "NO_MATERIAL_NEWS"
    rec = json.loads((data / "scores" / "labels" / "2026-11-24.jsonl").read_text().splitlines()[0])
    assert rec["status"] == "FILTERED" and rec["reason"].startswith("LISTING URL")


def test_ambiguous_dir0_headline_is_demoted_but_filing_is_not(data):
    write_events(data, [
        news("news:61", "MPC", "Marathon Petroleum Plans Workforce Reduction", "2026-11-23T13:00:00Z"),
        dict(SU_FILING, id="sec:nvda2", symbols=["NVDA"]),
        news("news:62", "EQNR", "Equinor signs 18-year gas deal", "2026-11-23T14:00:00Z"),
    ])
    c = FakeClient([label(tier=2, d=0, ambiguous=True), label(d=0, ambiguous=True),
                    label(tier=2, d=1, ambiguous=False)])
    _, scores = run(c)
    n = scores["names"]
    assert n["MPC"]["label"]["catalyst_type"] == "NO_MATERIAL_NEWS"          # headline, dir 0, ambiguous
    assert n["MPC"]["items"][0]["catalyst_type"] == "NO_MATERIAL_NEWS"
    assert (n["NVDA"]["label"]["catalyst_type"], n["NVDA"]["label"]["ambiguous"]) == ("OTHER_COMPANY_SPECIFIC", True)
    assert (n["EQNR"]["label"]["catalyst_type"], n["EQNR"]["label"]["direction"]) == ("OTHER_COMPANY_SPECIFIC", 1)
    log = [json.loads(l) for l in (data / "scores" / "labels" / "2026-11-24.jsonl").read_text().splitlines()]
    mpc = next(r for r in log if r["id"] == "news:61")
    assert mpc["raw_label"]["catalyst_type"] == "OTHER_COMPANY_SPECIFIC"     # the model's answer is kept
    assert mpc["label"]["rationale"].startswith("[demoted: ambiguous headline")


def test_ambiguous_directional_headline_is_demoted_v14(data):
    """v1.4, 12-01 PM audit (MMM): an ambiguous +1 headline made MMM a challenger. Analyst actions and filings keep theirs."""
    write_events(data, [
        news("news:81", "MPC", "Marathon Executive Highlights $6 Billion Revenue Opportunity", "2026-11-23T13:00:00Z"),
        news("news:82", "EQNR", "Equinor Executive Outlines Lower North Sea Output Target", "2026-11-23T13:30:00Z"),
        news("news:83", "SU", "JPMorgan Adjusts Price Target on Suncor", "2026-11-23T14:00:00Z"),
        dict(SU_FILING, id="sec:nvda3", symbols=["NVDA"]),
    ])
    c = FakeClient([label(d=1, ambiguous=True),                        # filings are labelled first
                    label(tier=3, d=1, ambiguous=True), label(tier=2, d=-1, ambiguous=True),
                    label(ct="ANALYST_UPGRADE", tier=3, d=1, ambiguous=True)])
    _, scores = run(c)
    n = scores["names"]
    assert (n["MPC"]["label"]["catalyst_type"], n["MPC"]["label"]["direction"]) == ("NO_MATERIAL_NEWS", 0)
    assert (n["EQNR"]["label"]["catalyst_type"], n["EQNR"]["label"]["direction"]) == ("NO_MATERIAL_NEWS", 0)
    assert (n["SU"]["label"]["catalyst_type"], n["SU"]["label"]["direction"]) == ("ANALYST_UPGRADE", 1)
    assert (n["NVDA"]["label"]["catalyst_type"], n["NVDA"]["label"]["direction"]) == ("OTHER_COMPANY_SPECIFIC", 1)
    log = [json.loads(l) for l in (data / "scores" / "labels" / "2026-11-24.jsonl").read_text().splitlines()]
    demoted = [r for r in log if r["id"] in ("news:81", "news:82")]
    assert sorted(r["raw_label"]["direction"] for r in demoted) == [-1, 1]   # the model's answers are kept
    assert all(r["label"]["rationale"].startswith("[demoted: ambiguous headline") for r in demoted)


def test_v11_rules_apply_to_items_stored_by_v10(data):
    """The live state holds the 11-24 ACN item labelled by v1.0; v1.1 must not let it through."""
    state = {"items": {"news:128700225": {
        "id": "news:128700225", "symbols": ["MPC"], "kind": "headline", "event_date": "2026-11-22",
        "url": "https://www.portugalbusinessesnews.com/portugal-business-news-latest",
        "title": "Accenture Plans Workforce Reduction in Portugal", "attempts": 0, "status": "LABELLED",
        "label": dict(label(tier=2, d=0, ambiguous=True, ev="2026-11-22"), source="WEB")},
        "news:old2": {
        "id": "news:old2", "symbols": ["EQNR"], "kind": "headline", "event_date": "2026-11-23",
        "url": "https://www.marketscreener.com/news/equinor-secures-power-deal-ce7851",
        "title": "Equinor secures power deal", "attempts": 0, "status": "LABELLED",
        "label": dict(label(tier=2, d=0, ambiguous=True), source="WEB")}},
        "coverage_since": {s: "2026-11-10" for s in WATCH}}
    (data / "scorer_state.json").write_text(json.dumps(state))
    c = FakeClient()
    _, scores = run(c)
    assert c.calls == []
    assert scores["names"]["MPC"]["label"]["catalyst_type"] == "NO_MATERIAL_NEWS"
    assert [(i["id"], i["status"]) for i in scores["names"]["MPC"]["items"]] == [("news:128700225", "FILTERED")]
    assert scores["names"]["MPC"]["coverage"]["filtered"] == 1
    assert scores["names"]["EQNR"]["label"]["catalyst_type"] == "NO_MATERIAL_NEWS"   # demoted
    assert scores["scorer_version"] == S.VERSION


def test_company_specific_items_outrank_macro(data):
    """v1.2, META 11-24: a tier-2 MACRO_SECTOR_ONLY headline hid two tier-3 price-target cuts."""
    write_events(data, [
        news("news:70", "NVDA", "Fifth Avenue reclaims top luxury rent spot as Nvidia signs lease", "2026-11-23T13:00:00Z"),
        news("news:71", "NVDA", "Example Bank cuts Nvidia price target to $150", "2026-11-23T14:00:00Z"),
        news("news:72", "MPC", "Oil prices fall as OPEC raises output", "2026-11-23T13:00:00Z"),
    ])
    c = FakeClient([label("MACRO_SECTOR_ONLY", 0, 2), label("MACRO_SECTOR_ONLY", 0, 2),   # oldest first
                    label("ANALYST_DOWNGRADE", -1, 3)])
    _, scores = run(c)
    n = scores["names"]
    assert (n["NVDA"]["label"]["catalyst_type"], n["NVDA"]["label"]["direction"]) == ("ANALYST_DOWNGRADE", -1)
    assert n["NVDA"]["label"]["rationale"].startswith("[news:71]")
    assert (n["MPC"]["label"]["catalyst_type"], n["MPC"]["label"]["direction"]) == ("MACRO_SECTOR_ONLY", 0)   # macro only


# ---------------------------------------------------------------- v1.5: company-name matching
def test_prompt_names_the_company_and_schema_requires_about_company(data):
    """v1.5, 12-02 AM audit (MSI): the model saw only the ticker, so rule 0 could not work."""
    write_events(data, [SU_FILING, news("news:90", "NVDA", "Nvidia confirms CEO return", "2026-11-23T13:00:00Z")])
    c = FakeClient([label(about_company=True), label(tier=2, about_company=True)])
    run(c)
    texts = [x["messages"][0]["content"] for x in c.calls]
    assert texts[0].startswith("Company: Suncor Energy Inc. (US ticker SU).")
    assert texts[1].startswith("Company: NVIDIA Corporation (US ticker NVDA).")
    schema = c.calls[0]["output_config"]["format"]["schema"]
    assert "about_company" in schema["required"] and schema["properties"]["about_company"]["type"] == "boolean"
    assert "same ticker on another exchange" in c.calls[0]["system"]
    assert S.VERSION == "r1-scorer-v1.5" and S.PROMPT_VERSION.startswith("r1-p3")


def test_about_company_false_demotes_a_headline_not_a_filing(data):
    write_events(data, [
        news("news:91", "NVDA", "Nvidia partner Example Corp wins contract", "2026-11-23T13:00:00Z"),
        dict(SU_FILING, id="sec:mpc9", symbols=["MPC"]),
    ])
    c = FakeClient([label(about_company=False),                       # filing first
                    label(tier=2, d=1, about_company=False)])
    _, scores = run(c)
    n = scores["names"]
    assert (n["NVDA"]["label"]["catalyst_type"], n["NVDA"]["label"]["direction"]) == ("NO_MATERIAL_NEWS", 0)
    assert (n["MPC"]["label"]["catalyst_type"], n["MPC"]["label"]["direction"]) == ("OTHER_COMPANY_SPECIFIC", 1)
    rec = [json.loads(l) for l in (data / "scores" / "labels" / "2026-11-24.jsonl").read_text().splitlines()]
    r = next(x for x in rec if x["id"] == "news:91")
    assert r["label"]["rationale"].startswith("[demoted: not about the named company, was OTHER_COMPANY_SPECIFIC +1]")
    assert r["raw_label"]["direction"] == 1


def test_material_headline_that_does_not_name_the_company_is_demoted(data):
    """History to 12-02: Schneider Electric (Euronext: SU) tagged to Suncor; SP Group 'EARNINGS_BEAT +1'
    tagged to SPG. Even with the model saying about_company=true, a material label needs the name."""
    write_events(data, [
        news("news:92", "SU", "Schneider Electric wins large data-center contract", "2026-11-23T13:00:00Z"),
        news("news:93", "SU", "Suncor wins large oil-sands contract", "2026-11-23T13:10:00Z"),
        news("news:94", "MPC", "Oil prices fall as OPEC raises output", "2026-11-23T13:20:00Z"),
        news("news:95", "EQNR", "Example Bank upgrades the stock to Buy", "2026-11-23T13:30:00Z"),
    ])
    c = FakeClient([label(tier=2, d=1, about_company=True), label(tier=2, d=1, about_company=True),
                    label("MACRO_SECTOR_ONLY", 0, 2, about_company=True),
                    label("ANALYST_UPGRADE", 1, 3, about_company=True)])
    _, scores = run(c)
    n = scores["names"]
    su_items = {i["id"]: (i["catalyst_type"], i["direction"]) for i in n["SU"]["items"]}
    assert su_items == {"news:92": ("NO_MATERIAL_NEWS", 0), "news:93": ("OTHER_COMPANY_SPECIFIC", 1)}
    assert (n["SU"]["label"]["catalyst_type"], n["SU"]["label"]["direction"]) == ("OTHER_COMPANY_SPECIFIC", 1)
    assert n["MPC"]["label"]["catalyst_type"] == "MACRO_SECTOR_ONLY"          # macro needs no name
    assert (n["EQNR"]["label"]["catalyst_type"], n["EQNR"]["label"]["direction"]) == ("NO_MATERIAL_NEWS", 0)  # analyst not exempt


@pytest.mark.parametrize("sym,title,url,named", [
    ("MSI", "MS International Completes Sale of Petrol Station Superstructures and Branding Division",
     "https://shareprophets.com/news/89557/ms-international-msi-sale-of-petrol-station", False),
    ("MSI", "Motorola Solutions Raises Dividend", "https://x/1", True),
    ("XOM", "ExxonMobil Announces 2027 Production Guidance", "https://newsfilter.io/a/1", True),
    ("SPGI", "Index changes", "https://www.prnewswire.com/news-releases/s-p-global-reports-1.html", True),
    ("SPGI", "Index changes", "https://www.example.com/sp-global-reports-1", True),
    ("SPGI", "S&P Dow Jones Indices Announces Rebalancing", "https://x/2", True),
    ("ITUB", "Itaú Unibanco reports results", "https://x/3", True),
    ("RCL", "New ship order", "https://www.royalcaribbean.com/press/2026/ship", True),
    ("RCL", "Silversea Expands Riviera Pool to Silver Dawn", "https://x/4", True),
    ("TGT", "Example Bank raises price target on retailers", "https://x/5", False),
    ("TGT", "Target reports third-quarter sales", "https://x/6", True),
    # 12-02 PM: Aeroports de Paris (Euronext: ADP) analyst upgrade tagged to ADP
    ("ADP", "Jefferies Upgrades Groupe ADP to 'Buy'",
     "https://www.abcbourse.com/marches/groupe-adp-releve-de-conserver-a-acheter-par-jefferies_706994", False),
    ("ADP", "ADP Raises Full-Year Guidance and Confirms Dividend Increase", "https://x/7", True),
    ("SPG", "SP Group Reports 2025/26 Financial Results", "https://www.globenewswire.com/news-release/2026/11/25/1/0/en/the-sp-group", False),
    ("SPG", "Simon Property Group Announces Expansion of Desert Hills Premium Outlets", "https://x/7", True),
    ("MPC", "Marathon Digital buys bitcoin miners", "https://x/8", False),
    ("PG", "P&G names new CFO", "https://x/9", True),
    ("V", "Verdera Energy Corp. Enters Amendment Agreement with EnCore Energy Corp.",
     "https://www.moomoo.com/stock/EU-US?chain_id=Name1K9", False),
])
def test_names_company(sym, title, url, named):
    assert S.names_company(S.company(sym), title, url) is named


def test_name_check_applies_to_items_stored_before_v15_and_per_symbol(data):
    """The live state holds the 12-02 MSI item (MA_ANNOUNCEMENT 0, v1.4, no about_company). One item tagged to
    two symbols is checked against each symbol's own name."""
    lab = lambda ct, d: dict(label(ct, d, 2), source="WEB")
    state = {"items": {
        "news:134793198": {"id": "news:134793198", "symbols": ["NVDA"], "kind": "headline", "event_date": "2026-11-23",
                           "url": "https://shareprophets.com/news/89557/ms-international-msi-sale-of-petrol-station",
                           "title": "MS International Completes Sale of Petrol Station Division", "attempts": 0,
                           "status": "LABELLED", "label": lab("MA_ANNOUNCEMENT", 0)},
        "news:two": {"id": "news:two", "symbols": ["MPC", "EQNR"], "kind": "headline", "event_date": "2026-11-23",
                     "url": "https://x/news/2", "title": "Equinor signs supply deal with a refiner", "attempts": 0,
                     "status": "LABELLED", "label": lab("OTHER_COMPANY_SPECIFIC", 1)}},
        "coverage_since": {s: "2026-11-10" for s in WATCH}}
    (data / "scorer_state.json").write_text(json.dumps(state))
    c = FakeClient()
    _, scores = run(c)
    n = scores["names"]
    assert c.calls == []
    assert n["NVDA"]["label"]["catalyst_type"] == "NO_MATERIAL_NEWS"     # MA_ANNOUNCEMENT 0 would make a challenger
    assert (n["EQNR"]["label"]["catalyst_type"], n["EQNR"]["label"]["direction"]) == ("OTHER_COMPANY_SPECIFIC", 1)
    assert (n["MPC"]["label"]["catalyst_type"], n["MPC"]["label"]["direction"]) == ("NO_MATERIAL_NEWS", 0)
    for s in WATCH:
        N.normalize(s, n[s]["label"], None, NOW, "OK", [])


def test_sec_titles_fill_uncurated_names_cache_and_unknown(data, monkeypatch):
    monkeypatch.setattr(S, "watchlist", lambda: WATCH + ["ABCD", "ZZZZ"])
    monkeypatch.setattr(S, "SEC_TITLES", {})
    monkeypatch.setenv("SEC_CONTACT", "test@example.com")
    body = json.dumps({"0": {"cik_str": 1, "ticker": "ABCD", "title": "ABCDEFG WIDGETS INC"},
                       "1": {"cik_str": 2, "ticker": "NVDA", "title": "NVIDIA CORP"}})
    calls = []

    def fetch(url):
        calls.append(url)
        if url == S.SEC_TICKERS_URL:
            return body
        return fake_fetch(url)
    _, scores = S.run(client=FakeClient(), t_now=NOW, fetch=fetch)
    # run() passes no fetch to load_sec_titles: it uses sec_get, so call it directly with ours
    S.SEC_TITLES.clear()
    assert S.load_sec_titles(WATCH + ["ABCD", "ZZZZ"], fetch=fetch) == ["ZZZZ"]
    assert calls.count(S.SEC_TICKERS_URL) == 1 and (data / "company_tickers.json").exists()
    c = S.company("ABCD")
    assert c["source"] == "SEC" and c["aliases"] == ["abcdefg widgets", "abcdefg"]
    assert S.names_company(c, "Abcdefg Widgets wins order", "https://x/1")
    # cache is fresh: no second fetch; a failing fetch would not matter
    S.SEC_TITLES.clear()
    assert S.load_sec_titles(["ABCD", "ZZZZ"], fetch=lambda u: (_ for _ in ()).throw(OSError("down"))) == ["ZZZZ"]
    assert S.company("ZZZZ") is None
    # unknown name: not demoted, and listed
    item = {"kind": "headline", "title": "Anything", "url": "https://x", "label": label(tier=2)}
    assert S.demote_name_absent(item, "ZZZZ") is item
    _, scores = S.run(client=FakeClient(), t_now=NOW, fetch=fetch)
    assert scores["company_names"]["unknown"] == ["ZZZZ"] and "NVDA" in scores["company_names"]["curated"]


def test_stale_cache_refresh_failure_keeps_old_cache(data, monkeypatch):
    import os, time as _t
    monkeypatch.setattr(S, "SEC_TITLES", {})
    monkeypatch.setenv("SEC_CONTACT", "test@example.com")
    cache = data / "company_tickers.json"
    cache.write_text(json.dumps({"0": {"ticker": "ABCD", "title": "ABCDEFG WIDGETS INC"}}))
    old = _t.time() - 30 * 86400
    os.utime(cache, (old, old))
    assert S.load_sec_titles(["ABCD"], fetch=lambda u: (_ for _ in ()).throw(OSError("down"))) == []
    assert S.SEC_TITLES["ABCD"] == "ABCDEFG WIDGETS INC"


def test_company_names_file_covers_the_live_watchlist():
    names = json.loads((HERE / "monitor" / "company_names.json").read_text(encoding="utf-8"))
    live = ("ACN ADP AJG AMGN AMX AON APP BAM BMY BNS BP BTI CB CL CMCSA CNQ COP CRM CVX DIS EOG EQNR GILD HD IBN "
            "ICE ITUB KO LLY MA MDT META MMM MPC MRSH MSI MU MUFG NEM NVDA PBR PDD PFE PG PSX RCL REGN RELX SHEL "
            "SONY SPG SPGI SU TAK TGT TRV UNP UPS V VLO XOM").split()
    assert [s for s in live if s not in names] == []
    for s, v in names.items():
        if not s.startswith("_"):
            assert v["name"] and v["aliases"] and all(a == a.lower() for a in v["aliases"]), s
