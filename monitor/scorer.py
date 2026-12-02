#!/usr/bin/env python3
"""R1 news scorer (SHADOW mode): labels the monitor's filings and headlines with Claude Haiku 5.5.

Reads the events the monitor already records (8-K/6-K filings, Alpaca headlines, Finnhub earnings
detections), so it adds no polling of its own except reading each new filing's documents on EDGAR
(primary document plus EX-99 exhibits, where a 6-K's content usually is).

Per item it asks Haiku for a rubric-v5 label in the engine's news.json shape (catalyst_type,
direction, tier, conflicting, ambiguous, same_report, event_date, rationale). The engine derives
confidence from the tier, so the model is never asked for it. Per name, code then picks one label
for the engine's 4-day lookback (see `aggregate`).

Writes, under $MONITOR_DATA/scores/ (the monitor publishes that folder to monitor-data):
  scores.json               per-name labels, coverage, earnings detections, budget, heartbeat
  labels/YYYY-MM-DD.jsonl   every decision with its source text (local-classifier phase 1)

Shadow mode: nothing reads scores.json until R2 (12-08 at the earliest, scorer-switchover-rule.md).
Budget: $10/month (user decision 2026-11-15), enforced here before every call. Items skipped by
the guard are recorded NEWS_UNAVAILABLE (reason BUDGET_GUARD) and never retried.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html.parser
import json
import logging
import os
import pathlib
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

VERSION = "r1-scorer-v1.5"             # v1.1 (2026-11-24 PM audit, ACN): listing-URL filter + ambiguous-headline rule;
                                       # v1.2: company-specific items outrank MACRO_SECTOR_ONLY in `aggregate`
                                       # v1.3 (R3): watchlist + coverage start from the monitor's watchlist.json
                                       # v1.4 (2026-12-01 PM audit, MMM): the ambiguous-headline rule covers any
                                       #   direction (analyst actions exempt)
                                       # v1.5 (2026-12-02 AM audit, MSI/V; history 52/425 headlines without the
                                       #   company's name): company name in the prompt, about_company field,
                                       #   name check on material headlines (company_names.json + SEC titles)
PROMPT_VERSION = "r1-p3 (rubric v5)"   # p1 = pre-launch run 2026-11-24, discarded; p2 = v1.0-v1.4; p3 = v1.5
MODEL = "claude-haiku-5-5"
PRICE_IN, PRICE_OUT = 0.10, 0.50          # USD per million tokens, Haiku 5.5, prompts up to 100K
BUDGET_USD = 10.0                         # per calendar month (UTC)
MAX_TOKENS = 2000                         # thinking counts as output; labels are short
LOOKBACK_DAYS = 4                         # engine/config.py: today plus the 3 days before
HEADLINE_DAY_CAP = 400
MAX_ATTEMPTS = 3
DOC_CHARS, TOTAL_CHARS = 12000, 24000     # per document and per filing sent to the model
DUP_JACCARD, DUP_HOURS = 0.8, 24
ET = ZoneInfo("America/New_York")

DATA = pathlib.Path(os.environ.get("MONITOR_DATA", "/var/lib/llm-monitor"))
HERE = pathlib.Path(__file__).resolve().parent

CATALYSTS = [
    "EARNINGS_BEAT", "EARNINGS_MISS", "EARNINGS_INLINE", "GUIDANCE_RAISE", "GUIDANCE_CUT",
    "MA_ANNOUNCEMENT", "BUYBACK_ANNOUNCEMENT", "ANALYST_UPGRADE", "ANALYST_DOWNGRADE",
    "REGULATORY_LEGAL", "MACRO_SECTOR_ONLY", "NO_MATERIAL_NEWS", "NEWS_UNAVAILABLE",
    "OTHER_COMPANY_SPECIFIC",
]
ZERO_DIRECTION = {"MACRO_SECTOR_ONLY", "NO_MATERIAL_NEWS", "NEWS_UNAVAILABLE", "EARNINGS_INLINE"}
TIER3_ONLY = {"ANALYST_UPGRADE", "ANALYST_DOWNGRADE"}
EARNINGS = {"EARNINGS_BEAT", "EARNINGS_MISS", "EARNINGS_INLINE"}
UNRESOLVED = {"ERROR", "UNREADABLE", "SKIPPED_BUDGET", "TRUNCATED"}

RECAP = re.compile(
    r"\b(shares?|stock|stocks)\b.{0,40}\b(rise|rises|rising|rose|fall|falls|falling|fell|jump|jumps|jumped|"
    r"drop|drops|dropped|slide|slides|slid|surge|surges|surged|soar|soars|soared|tumble|tumbles|tumbled|"
    r"sink|sinks|sank|climb|climbs|climbed|gain|gains|gained|slip|slips|slipped|plunge|plunges|plunged|"
    r"rall(y|ies|ied)|trading (higher|lower)|(is|are) (up|down)|moves?|moving)\b"
    r"|\bwhy\b.{0,60}\bstock\b|\bwhat'?s going on with\b|\bhere'?s why\b|\bshould you (buy|sell)\b"
    r"|\bis\b.{0,40}\ba (buy|sell)\b|\bstocks? to (buy|watch|sell|own)\b|\btop \d+\b|\b\d+ (best|top) \w+"
    r"|how much .* invested|invested in .* years ago|would be worth|if you invested"
    r"|\b(premarket|pre-market|midday|after-hours) (movers|mover)\b|\bunusual options\b",
    re.I)
# A headline whose URL is a section, listing or company-quote page carries no story the model can check
# (11-24 PM audit: "Accenture Plans Workforce Reduction in Portugal" -> .../portugal-business-news-latest).
LISTING_WORDS = {"news", "latest", "all", "index", "home", "archive", "archives", "category", "categories",
                 "tag", "tags", "topic", "topics", "section", "sections", "newsroom", "headlines", "industry"}
STOP = set("a an the of to in on for and or at by with from as is are be its it this that new inc corp co ltd plc".split())

SYSTEM_PROMPT = """You are a disciplined equity news analyst labelling ONE item (an SEC filing or a news headline) about ONE company for a systematic long-only portfolio. You classify whether the item is a material, company-specific catalyst and which way it points. You do not predict prices and you do not give scores; a rules engine turns your label into a score.

Rules, in order:
0. The item names the company it is meant to be about ("Company: ..."). The news feed tags items by ticker and often tags the wrong firm: a different company that uses the same ticker on another exchange (a London, Paris, Frankfurt, Toronto or Asian listing), a firm with a similar name, or a partner, customer, supplier or competitor that merely mentions the company. Set about_company = true only when the item is about that company itself, including its own brands, products, subsidiaries and business units. Otherwise set about_company = false, label NO_MATERIAL_NEWS with direction 0, and name in the rationale the company the item is actually about.
1. catalyst_type: the single most material catalyst in THIS item, from the fixed list in the schema.
   - EARNINGS_BEAT/MISS/INLINE only when the item IS the company's quarterly results release; the engine re-derives earnings from official figures anyway.
   - GUIDANCE_RAISE/CUT only for a company-issued change to its own outlook. same_report = true only when that change is announced in the same release as the quarter's results.
   - MA_ANNOUNCEMENT, BUYBACK_ANNOUNCEMENT, REGULATORY_LEGAL: signed/announced deals, authorized buybacks, rulings, settlements, investigations, approvals.
   - ANALYST_UPGRADE/DOWNGRADE: rating changes, price-target changes and initiations by analysts.
   - MACRO_SECTOR_ONLY: macro, commodity, rates or sector news that is not specific to this company, even if the company is named in passing.
   - OTHER_COMPANY_SPECIFIC: a material company event that fits no other type (major leadership change, large contract, product approval, outage, cyberattack). Never use it without an identified company event.
   - NO_MATERIAL_NEWS: the item is readable and routine or immaterial: conference presentations, routine dividend declarations, routine administrative officer changes, director share dealings, buyback transaction notices, AGM logistics, recaps of earlier news, price-move commentary. A price move alone is never a catalyst.
   - NEWS_UNAVAILABLE: you cannot tell what the item says (empty, unreadable, cover page only with no content). Set readable = false.
2. direction: exactly -1, 0 or +1 (sign only). It MUST be 0 for MACRO_SECTOR_ONLY, NO_MATERIAL_NEWS, NEWS_UNAVAILABLE and EARNINGS_INLINE. Use 0 when a material event has no clear direction.
3. tier, by the evidence in this item: 1 = a fact confirmed by the company or an official body (the company's own filing or press release, a court or regulator); 2 = a specific company event reported by a major financial outlet but not confirmed by the company; 3 = opinion or derived commentary (analyst actions, price targets, newsletters, speculation, price-move explainers). Analyst actions are always tier 3.
4. ambiguous = true when a tier-1 fact is ambiguous in direction or materiality. conflicting = true when the item itself points both ways (for example a beat alongside a guidance cut).
5. event_date: the date the event happened or was announced, YYYY-MM-DD, taken from the item. If the item gives none, use the filing or publication date you were given.
6. Headlines: compare the headline with its URL. If the URL shows a different or broader story (a roundup of several companies, another company, an older event being recapped), trust the URL: label NO_MATERIAL_NEWS (or MACRO_SECTOR_ONLY) and say so. A headline restating an event the company announced earlier is a recap, not a new catalyst.
7. Write rationale first: 1-2 plain sentences naming the specific fact that drove the label. Do not invent facts that are not in the item. If the item is only a headline, label only what the headline states.
Report what the item says, not what the stock may do."""

LABEL_SCHEMA = {
    "type": "object",
    "properties": {
        "rationale": {"type": "string"},
        "about_company": {"type": "boolean"},
        "readable": {"type": "boolean"},
        "catalyst_type": {"type": "string", "enum": CATALYSTS},
        "direction": {"type": "integer", "enum": [-1, 0, 1]},
        "tier": {"type": "integer", "enum": [1, 2, 3]},
        "conflicting": {"type": "boolean"},
        "ambiguous": {"type": "boolean"},
        "same_report": {"type": "boolean"},
        "event_date": {"type": "string"},
    },
    "required": ["rationale", "about_company", "readable", "catalyst_type", "direction", "tier", "conflicting",
                 "ambiguous", "same_report", "event_date"],
    "additionalProperties": False,
}

log = logging.getLogger("scorer")

# ---------------------------------------------------------------- company names (v1.5)
SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_TICKERS_MAX_AGE_DAYS = 7
SUFFIXES = set("inc incorporated corp corporation co company ltd limited plc p l c sa s a ag nv n v se asa "
               "ab spa s p a llc lp holdings holding group the de adr ads class cl new".split())
GENERIC_FIRST = set("american general united first international global national bank energy financial "
                    "royal canadian british china new great north south western eastern pacific atlantic "
                    "public mutual capital digital".split())
CURATED = {}        # ticker -> {"name", "aliases", "exclude"} from company_names.json (loaded lazily)
SEC_TITLES = {}     # ticker -> SEC company title, filled by load_sec_titles() for names CURATED lacks


def _norm(s):
    s = unicodedata.normalize("NFKD", urllib.parse.unquote(s or ""))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return " " + " ".join(re.sub(r"[^a-z0-9&]+", " ", s).split()) + " "


def _variants(alias):
    a = " ".join(_norm(alias).split())
    out = {a, a.replace("&", " and "), a.replace("&", " "), a.replace("&", "")}
    if " " in a:
        out.add(a.replace(" ", ""))          # URL/domain forms: royalcaribbean, simonproperty
    return {" ".join(v.split()) for v in out if v.strip()}


def curated():
    if not CURATED:
        raw = json.loads((HERE / "company_names.json").read_text(encoding="utf-8"))
        CURATED.update({k: v for k, v in raw.items() if not k.startswith("_")})
    return CURATED


def clean_title(title):
    words = [w for w in _norm(title).split() if w not in SUFFIXES]
    return " ".join(words)


def company(sym):
    """{"name", "aliases", "exclude", "source"} for a US ticker, or None if unknown."""
    c = curated().get(sym)
    if c:
        return dict(c, exclude=c.get("exclude", []), source="CURATED")
    title = SEC_TITLES.get(sym)
    if title:
        full = clean_title(title)
        aliases = [full] if full else []
        first = full.split()[0] if full else ""
        if len(first) >= 5 and first not in GENERIC_FIRST:
            aliases.append(first)
        return {"name": title.title(), "aliases": aliases, "exclude": [], "source": "SEC"}
    return None


def names_company(c, title, url):
    """True when the headline's title or URL contains the company's name or one of its aliases."""
    hay = _norm(title) + _norm(url)
    for x in c.get("exclude", []):
        hay = hay.replace(" " + " ".join(_norm(x).split()) + " ", " ")
    return any(f" {v} " in hay for a in c["aliases"] for v in _variants(a))


def demote_name_absent(item, sym):
    """v1.5: a headline labelled with a material catalyst must name the company it is scored for.

    The feed tags headlines by ticker and regularly tags same-ticker companies on other exchanges
    (history to 12-02: Schneider Electric -> SU, Eco Atlantic -> EOG, Springer Nature / SP Group -> SPG,
    MS International -> MSI). A material label (any type but MACRO_SECTOR_ONLY, NO_MATERIAL_NEWS,
    NEWS_UNAVAILABLE, EARNINGS_INLINE) on a headline whose title and URL never name the company
    becomes NO_MATERIAL_NEWS dir 0: even at direction 0 a material type makes a non-held name a
    challenger (v1.1). Analyst actions are not exempt. Applied per symbol at read time, so it also
    covers items labelled before v1.5. Filings are never demoted (EDGAR files them by CIK).
    Unknown company (no curated entry, no SEC title): not demoted; listed in scores.json instead.
    """
    lab = item.get("label")
    if item.get("kind") != "headline" or not lab or lab.get("catalyst_type") in ZERO_DIRECTION:
        return item
    c = company(sym)
    if c is None or names_company(c, item.get("title"), item.get("url")):
        return item
    new = dict(lab, catalyst_type="NO_MATERIAL_NEWS", direction=0, ambiguous=False, conflicting=False)
    new["rationale"] = (f"[demoted: headline does not name {c['name']}, was {lab['catalyst_type']} "
                        f"{lab.get('direction', 0):+d}] {lab.get('rationale', '')}")
    return dict(item, label=new)


def view(item, sym):
    """Every read-time rule, in version order: v1.1/v1.4 (v11_view), then the v1.5 name check."""
    return demote_name_absent(v11_view(item), sym)


def load_sec_titles(watch, fetch=None):
    """Fill SEC_TITLES for watched names CURATED lacks, from a cached SEC company_tickers.json (refreshed
    weekly; a failed refresh keeps the old cache). Returns the names still unknown."""
    missing = [s for s in watch if s not in curated()]
    if not missing:
        return []
    cache = DATA / "company_tickers.json"
    raw = None
    fresh = cache.exists() and (time.time() - cache.stat().st_mtime) < SEC_TICKERS_MAX_AGE_DAYS * 86400
    if not fresh and os.environ.get("SEC_CONTACT"):
        try:
            raw = (fetch or sec_get)(SEC_TICKERS_URL)
            json.loads(raw)
            tmp = cache.with_suffix(".tmp")
            tmp.write_text(raw, encoding="utf-8")
            tmp.replace(cache)
        except Exception as err:   # network, HTTP or a bad body: keep the old cache
            log.warning("SEC company_tickers refresh failed: %s", err)
            raw = None
    if raw is None and cache.exists():
        raw = cache.read_text(encoding="utf-8")
    if raw:
        try:
            for row in json.loads(raw).values():
                tk = str(row.get("ticker", "")).upper()
                if tk in missing and row.get("title"):
                    SEC_TITLES[tk] = row["title"]
        except (ValueError, AttributeError):
            pass
    return [s for s in missing if s not in SEC_TITLES]


def company_line(sym):
    c = company(sym)
    return f"Company: {c['name']} (US ticker {sym})." if c else f"Company: unknown name (US ticker {sym})."


# ---------------------------------------------------------------- small helpers
def now():
    return dt.datetime.now(dt.timezone.utc)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(s):
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(dt.timezone.utc)
    except ValueError:
        return None


def et_date(t):
    return t.astimezone(ET).date().isoformat()


def valid_date(s):
    try:
        return dt.date.fromisoformat(s).isoformat()
    except (TypeError, ValueError):
        return None


def window(today):
    """The engine's lookback: today (UTC date at the pass) plus the 3 days before."""
    return (today - dt.timedelta(days=LOOKBACK_DAYS - 1)).isoformat(), today.isoformat()


def call_cost(usage):
    return (usage.get("input_tokens", 0) * PRICE_IN + usage.get("output_tokens", 0) * PRICE_OUT) / 1e6


def worst_case_cost(text):
    """Upper bound used by the budget guard before a call: ~3 chars a token, plus full max_tokens."""
    return ((len(SYSTEM_PROMPT) + len(text)) / 3 * PRICE_IN + MAX_TOKENS * PRICE_OUT) / 1e6


def title_tokens(t):
    return {w for w in re.sub(r"[^a-z0-9 ]", " ", (t or "").lower()).split() if w not in STOP}


def jaccard(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


class TextOnly(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in ("p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "table"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_text(raw):
    p = TextOnly()
    p.feed(raw)
    text = "".join(p.parts).replace("\xa0", " ")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()


# ---------------------------------------------------------------- EDGAR documents
def sec_get(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": "llm-portfolio-monitor " + os.environ["SEC_CONTACT"]})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def filing_documents(primary_url, fetch=sec_get):
    """Primary document plus EX-99 exhibits, as [(name, text)]. Raises on network failure."""
    base = primary_url.rsplit("/", 1)[0]
    primary = primary_url.rsplit("/", 1)[1]
    names = [primary]
    try:
        items = json.loads(fetch(base + "/index.json"))["directory"]["item"]
        # Every other document in the filing (exhibit names vary: ex99-1.htm, exh_991.htm, dex991.htm),
        # but not the index pages or the full-submission .txt, which repeats everything.
        acc = base.rsplit("/", 1)[1]
        names += [i["name"] for i in items
                  if i["name"].lower().endswith((".htm", ".html", ".txt")) and i["name"] != primary
                  and "index" not in i["name"].lower() and i["name"].replace("-", "") != acc + ".txt"]
    except (KeyError, ValueError) as e:
        log.warning("index for %s unreadable: %s", base, e)
    docs = []
    for name in names[:4]:
        raw = fetch(f"{base}/{name}")
        docs.append((name, html_text(raw) if name.lower().endswith((".htm", ".html")) else raw.strip()))
        time.sleep(0.15)
    return docs


def filing_text(event, fetch=sec_get):
    d = event["data"]
    head = (f"{company_line(event['symbols'][0])}\n"
            f"SEC filing: form {d['form']}, filed {d['filing_date']}, items {d.get('items') or 'n/a'}, "
            f"company ticker {event['symbols'][0]}.\nURL: {d['url']}\n")
    docs = filing_documents(d["url"], fetch)
    out, truncated = [head], False
    budget = TOTAL_CHARS
    for name, text in docs:
        part = text[:DOC_CHARS]
        truncated |= len(text) > DOC_CHARS
        part = part[:budget]
        truncated |= len(part) < min(len(text), DOC_CHARS)
        out.append(f"\n--- document {name} ---\n{part}")
        budget -= len(part)
        if budget <= 0:
            truncated = True
            break
    body = sum(len(t.strip()) for _, t in docs)
    return "".join(out), truncated, body


# ---------------------------------------------------------------- model call
def make_client():
    import anthropic  # imported lazily so the tests and --dry-run need no SDK
    return anthropic.Anthropic(max_retries=2, timeout=60.0)


def label_item(client, text):
    """One Haiku call. Returns (label dict or None, usage dict, stop_reason)."""
    try:
        import anthropic
        status_err, conn_err = anthropic.APIStatusError, anthropic.APIConnectionError
    except ImportError:          # tests run with a fake client and no SDK
        status_err = conn_err = ()
    try:
        r = client.messages.create(
            model=MODEL, max_tokens=MAX_TOKENS, system=SYSTEM_PROMPT,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": LABEL_SCHEMA}},
            messages=[{"role": "user", "content": text}],
        )
    except status_err as e:      # 4xx/5xx after the SDK's own retries (429 and 5xx are retried twice)
        raise RuntimeError(f"API {e.status_code}: {str(e.message)[:150]}") from None
    except conn_err as e:
        raise RuntimeError(f"connection: {type(e).__name__}") from None
    usage = {"input_tokens": r.usage.input_tokens, "output_tokens": r.usage.output_tokens}
    if r.stop_reason != "end_turn":
        return None, usage, r.stop_reason
    body = next((b.text for b in r.content if b.type == "text"), "")
    return json.loads(body), usage, r.stop_reason


def enforce(label, kind, fallback_date):
    """Rubric rules the scorer applies itself; the engine applies them again (and the confidence caps)."""
    out = dict(label)
    ct = out["catalyst_type"]
    if not out.get("readable", True):
        ct = out["catalyst_type"] = "NEWS_UNAVAILABLE"
    if ct in ZERO_DIRECTION:
        out["direction"] = 0
    if ct in TIER3_ONLY:
        out["tier"] = 3
    if kind == "headline" and out["tier"] == 1:
        out["tier"] = 2          # a headline alone is a report about the company, not its own release
    out["event_date"] = valid_date(out.get("event_date")) or fallback_date
    out["source"] = "PRIMARY" if kind == "filing" else "WEB"
    if kind == "headline" and out.get("about_company") is False and out["catalyst_type"] != "NO_MATERIAL_NEWS":
        # v1.5: the model says the headline is about another company (rubric rule 0)
        out["rationale"] = f"[demoted: not about the named company, was {out['catalyst_type']} " \
                           f"{out['direction']:+d}] {out.get('rationale', '')}"
        out.update(catalyst_type="NO_MATERIAL_NEWS", direction=0, ambiguous=False, conflicting=False)
        return out
    return demote_ambiguous_headline(out, kind)


# ---------------------------------------------------------------- state and items
class State:
    def __init__(self, path):
        self.path = path
        self.s = json.loads(path.read_text()) if path.exists() else {}
        self.s.setdefault("items", {})          # id -> decision record (without source text)
        self.s.setdefault("spend", {})          # "YYYY-MM" -> {"usd", "calls", "tripped"}
        self.s.setdefault("headline_days", {})  # "YYYY-MM-DD" (UTC) -> headlines sent to the model
        self.s.setdefault("coverage_since", {})  # symbol -> first ET date the scorer covers it

    def save(self):
        cutoff = (now() - dt.timedelta(days=40)).date().isoformat()
        self.s["items"] = {k: v for k, v in self.s["items"].items() if v.get("event_date", "9") >= cutoff}
        self.s["headline_days"] = {k: v for k, v in self.s["headline_days"].items() if k >= cutoff}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.s, sort_keys=True))
        tmp.replace(self.path)

    def month(self, t):
        return self.s["spend"].setdefault(t.strftime("%Y-%m"), {"usd": 0.0, "calls": 0, "tripped": False})


def read_events(days):
    out = []
    for day in days:
        f = DATA / "events" / f"{day}.jsonl"
        if f.exists():
            for line in f.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    out.append(json.loads(line))
    return out


def listing_url(url):
    """True when the URL is a listing/section page rather than one story.

    A query string (an item id such as ?idxno= or ?chain_id=) or a digit anywhere in the path (dates,
    article numbers) marks a specific item. Otherwise the last path segment decides: at most 2 words,
    or at most 4 words including a listing word (news, latest, all, ...). Unknown or empty URLs are kept.
    """
    try:
        p = urllib.parse.urlparse(url or "")
    except ValueError:
        return False
    if not p.scheme or not p.netloc or p.query:
        return False
    segs = [x for x in p.path.split("/") if x]
    if not segs:
        return True
    if any(re.search(r"\d", x) for x in segs):
        return False
    last = re.sub(r"\.(s?html?|php|aspx?)$", "", segs[-1].lower())
    words = [w for w in re.split(r"[-_.+]", last) if w]
    return len(words) <= 2 or (len(words) <= 4 and bool(LISTING_WORDS & set(words)))


def demote_ambiguous_headline(label, kind):
    """A headline-only item labelled ambiguous is not a catalyst: NO_MATERIAL_NEWS, whatever its direction.

    Rubric rule 4 reserves `ambiguous` for tier-1 facts; on a headline it means the model could not tell
    whether anything material happened. Left as e.g. OTHER_COMPANY_SPECIFIC dir 0 it makes a non-held name
    a challenger in the engine (11-24 PM audit, ACN; v1.1). v1.4: the same holds for direction +-1 (12-01 PM
    audit, MMM: an undated restatement of an October deal figure, labelled +1 ambiguous, made MMM a
    challenger). Analyst rating/price-target actions are exempt (they count as news, user 2026-11-24).
    Filings are never demoted.
    """
    if (kind == "headline" and label and label.get("ambiguous")
            and label.get("catalyst_type") not in ZERO_DIRECTION | TIER3_ONLY):
        out = dict(label, catalyst_type="NO_MATERIAL_NEWS", ambiguous=False)
        out["rationale"] = f"[demoted: ambiguous headline, was {label['catalyst_type']}] {label.get('rationale', '')}"
        return out
    return label


def v11_view(item):
    """Apply the v1.1 rules to an item decision stored by v1.0 (idempotent; the stored record is unchanged)."""
    if item["kind"] == "headline" and item["status"] == "LABELLED" and listing_url(item.get("url")):
        return dict(item, status="FILTERED", reason="LISTING URL (no single story)")
    if item.get("label"):
        return dict(item, label=demote_ambiguous_headline(item["label"], item["kind"]))
    return item


def headline_filter(event, kept):
    """Return a FILTERED reason, or None to score it. `kept` = earlier kept headlines (same run order)."""
    d = event["data"]
    title = d.get("headline") or ""
    if not d.get("focused", True):
        return "UNFOCUSED (tagged to more than 3 symbols)"
    if RECAP.search(title):
        return "RECAP/OPINION pattern"
    if listing_url(d.get("url")):
        return "LISTING URL (no single story)"
    t, toks = parse_time(event.get("source_time")) or parse_time(event["detected_at"]), title_tokens(title)
    for k in kept:
        if set(k["symbols"]) & set(event["symbols"]) and abs((k["t"] - t).total_seconds()) <= DUP_HOURS * 3600 \
                and jaccard(k["toks"], toks) >= DUP_JACCARD:
            return f"DUPLICATE of {k['id']}"
    kept.append({"id": event["id"], "symbols": event["symbols"], "t": t, "toks": toks})
    return None


def append_log(record):
    day = record["logged_at"][:10]
    d = DATA / "scores" / "labels"
    d.mkdir(parents=True, exist_ok=True)
    with open(d / f"{day}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(record, sort_keys=True) + "\n")


def process(state, client, events, t_now, fetch=sec_get, dry_run=False):
    """Label every new filing/headline event. Returns counts by status."""
    counts = {}
    kept = []
    for e in sorted(events, key=lambda e: e["detected_at"]):
        if e["type"] not in ("filing", "news") or not e.get("symbols"):
            continue
        rec = state.s["items"].get(e["id"])
        if rec and rec["status"] not in ("ERROR",):
            if e["type"] == "news" and rec["status"] != "FILTERED":
                d = e["data"]
                kept.append({"id": e["id"], "symbols": e["symbols"], "toks": title_tokens(d.get("headline")),
                             "t": parse_time(e.get("source_time")) or parse_time(e["detected_at"])})
            continue
        if rec and rec.get("attempts", 0) >= MAX_ATTEMPTS:
            continue
        kind = "filing" if e["type"] == "filing" else "headline"
        src_t = parse_time(e.get("source_time")) or parse_time(e["detected_at"])
        ev_date = e["data"]["filing_date"] if kind == "filing" else et_date(src_t)
        base = {"id": e["id"], "symbols": e["symbols"], "kind": kind, "event_date": ev_date,
                "url": e["data"].get("url"), "title": e["data"].get("headline") or
                f"{e['data']['form']} items {e['data'].get('items') or 'n/a'}",
                "attempts": (rec or {}).get("attempts", 0)}
        record = dict(base, logged_at=iso(t_now), model=MODEL, prompt_version=PROMPT_VERSION, scorer=VERSION)
        if kind == "headline":
            why = headline_filter(e, kept)
            if why:
                state.s["items"][e["id"]] = dict(base, status="FILTERED", reason=why)
                append_log(dict(record, status="FILTERED", reason=why, source_text=base["title"]))
                counts["FILTERED"] = counts.get("FILTERED", 0) + 1
                continue
            day = t_now.date().isoformat()
            if state.s["headline_days"].get(day, 0) >= HEADLINE_DAY_CAP:
                state.s["items"][e["id"]] = dict(base, status="TRUNCATED", reason="HEADLINES_TRUNCATED")
                append_log(dict(record, status="TRUNCATED", reason="HEADLINES_TRUNCATED", source_text=base["title"]))
                counts["TRUNCATED"] = counts.get("TRUNCATED", 0) + 1
                continue
            d = e["data"]
            text = (f"{company_line(e['symbols'][0])}\n"
                    f"News headline tagged to ticker {e['symbols'][0]} by the news feed, published {iso(src_t)} "
                    f"(US/Eastern date {ev_date}) by {d.get('source') or 'unknown'}.\n"
                    f"Headline: {d.get('headline')}\nURL: {d.get('url')}\n(Only the headline is available.)")
            truncated, body = False, len(d.get("headline") or "")
        else:
            try:
                text, truncated, body = filing_text(e, fetch)
            except (urllib.error.URLError, TimeoutError, OSError) as err:
                n = base["attempts"] + 1
                status = "ERROR" if n < MAX_ATTEMPTS else "UNREADABLE"
                state.s["items"][e["id"]] = dict(base, attempts=n, status=status, reason=f"EDGAR fetch: {err}"[:200])
                counts[status] = counts.get(status, 0) + 1
                if status == "UNREADABLE":
                    append_log(dict(record, status=status, reason=f"EDGAR fetch failed {n}x: {err}"[:200], source_text=""))
                continue
        if dry_run:
            counts["WOULD_LABEL"] = counts.get("WOULD_LABEL", 0) + 1
            continue
        month = state.month(t_now)
        if month["usd"] + worst_case_cost(text) > BUDGET_USD:
            month["tripped"] = True
            state.s["items"][e["id"]] = dict(base, status="SKIPPED_BUDGET", reason="BUDGET_GUARD")
            append_log(dict(record, status="SKIPPED_BUDGET", reason="BUDGET_GUARD", source_text=text,
                            text_truncated=truncated))
            counts["SKIPPED_BUDGET"] = counts.get("SKIPPED_BUDGET", 0) + 1
            continue
        try:
            raw, usage, stop = label_item(client, text)
        except (RuntimeError, ValueError) as err:   # ValueError: unparsable JSON
            n = base["attempts"] + 1
            status = "ERROR" if n < MAX_ATTEMPTS else "UNREADABLE"
            state.s["items"][e["id"]] = dict(base, attempts=n, status=status, reason=str(err)[:200])
            counts[status] = counts.get(status, 0) + 1
            if status == "UNREADABLE":
                append_log(dict(record, status=status, reason=f"model call failed {n}x: {err}"[:200], source_text=text))
            continue
        cost = call_cost(usage)
        month["usd"] = round(month["usd"] + cost, 6)
        month["calls"] += 1
        if kind == "headline":
            state.s["headline_days"][day] = state.s["headline_days"].get(day, 0) + 1
        if raw is None:
            status, label, reason = "UNREADABLE", None, f"stop_reason {stop}"
        else:
            label = enforce(raw, kind, ev_date)
            status = "LABELLED"
            reason = None
            if kind == "filing" and (label["catalyst_type"] == "NEWS_UNAVAILABLE" or body < 200):
                status, reason = "UNREADABLE", "filing text not readable or empty"
        out = dict(base, status=status, reason=reason, label=label, cost_usd=round(cost, 6))
        if label:
            out["event_date"] = label["event_date"]
        state.s["items"][e["id"]] = out
        append_log(dict(record, status=status, reason=reason, label=label, raw_label=raw, usage=usage,
                        cost_usd=round(cost, 6), stop_reason=stop, source_text=text,
                        text_truncated=truncated))
        counts[status] = counts.get(status, 0) + 1
    return counts


# ---------------------------------------------------------------- per-name aggregate
def aggregate(sym, items, earnings, start, end, covered_from, feeds_ok):
    """One engine-shaped label for the window, from the name's item decisions.

    The most material labelled item wins (see `rank`), unless it is neutral and an item is still
    unresolved (unreadable filing, API error, budget skip, truncated headlines): then
    NEWS_UNAVAILABLE, as is incomplete coverage with nothing found. Else NO_MATERIAL_NEWS. Earnings
    labels never come from here: the engine derives them from Robinhood figures (`earnings` lists
    the monitor's detections for R4 instead).
    """
    inside = [view(i, sym) for i in items if start <= i["event_date"] <= end]
    labelled = [i for i in inside if i["status"] == "LABELLED" and i["label"]["catalyst_type"] not in EARNINGS]
    unresolved = [i for i in inside if i["status"] in UNRESOLVED]
    # Most material first (rubric rule 1): any company-specific item before a MACRO_SECTOR_ONLY one
    # (v1.2: a tier-2 macro headline used to hide tier-3 analyst +-1 items, META 11-24), then the source
    # tier, then a directional item before a neutral one, then filings before headlines, then the newest.
    # A confirmed company fact therefore outranks a tier-3 price-target change; an opposite-signed
    # directional item marks the label conflicting. A macro item wins only when nothing else is material.
    rank = lambda i: (i["label"]["catalyst_type"] == "MACRO_SECTOR_ONLY", i["label"]["tier"],
                      i["label"]["direction"] == 0, 0 if i["kind"] == "filing" else 1,
                      -int(i["event_date"].replace("-", "")))
    material = sorted((i for i in labelled if i["label"]["catalyst_type"] != "NO_MATERIAL_NEWS"), key=rank)
    if material and (material[0]["label"]["direction"] != 0 or not unresolved):
        best = material[0]
        lab = dict(best["label"])
        if lab["direction"] and any(i["label"]["direction"] == -lab["direction"] for i in material):
            lab["conflicting"] = True
        lab["rationale"] = f"[{best['id']}] {lab['rationale']}"
        return _engine_shape(lab)
    if unresolved:
        u = sorted(unresolved, key=lambda i: (0 if i["kind"] == "filing" else 1, i["event_date"]))[0]
        return _engine_shape(dict(catalyst_type="NEWS_UNAVAILABLE", direction=0, tier=3, conflicting=False,
                                  ambiguous=False, same_report=False,
                                  source="PRIMARY" if u["kind"] == "filing" else "NONE",
                                  event_date=u["event_date"],
                                  rationale=f"[{u['id']}] {u['kind']} {u['title']!r} {u['status']}: {u.get('reason')}"))
    if not feeds_ok or covered_from > start:
        why = "monitor feeds unhealthy" if not feeds_ok else f"scorer coverage starts {covered_from}, after {start}"
        return _engine_shape(dict(catalyst_type="NEWS_UNAVAILABLE", direction=0, tier=3, conflicting=False,
                                  ambiguous=False, same_report=False, source="NONE", event_date=None,
                                  rationale=f"coverage not verified for the window: {why}"))
    n_f = sum(1 for i in inside if i["kind"] == "filing")
    n_h = sum(1 for i in inside if i["kind"] == "headline")
    return _engine_shape(dict(catalyst_type="NO_MATERIAL_NEWS", direction=0, tier=3, conflicting=False,
                              ambiguous=False, same_report=False, source="PRIMARY" if n_f else "NONE",
                              event_date=None,
                              rationale=f"{n_f} filing(s) and {n_h} headline(s) dated {start}..{end}, none material"
                              + (f"; earnings detected: {', '.join(x['report_date'] for x in earnings)}" if earnings else "")))


def _engine_shape(lab):
    keys = ("catalyst_type", "direction", "tier", "conflicting", "ambiguous", "same_report", "source",
            "event_date", "rationale")
    return {k: lab.get(k) for k in keys}


def feeds_healthy():
    try:
        hb = json.loads((DATA / "heartbeat.json").read_text())
    except (OSError, ValueError):
        return False, None
    at = parse_time(hb.get("at"))
    fresh = bool(at) and (now() - at).total_seconds() < 1800
    ok = fresh and all(hb.get("sources", {}).get(s, {}).get("consecutive_errors", 0) < 5 for s in ("sec", "news"))
    return ok, hb.get("at")


def build_scores(state, events, watch, t_now, feeds_ok, monitor_at):
    start, end = window(t_now.date())
    items_by = {s: [] for s in watch}
    for it in state.s["items"].values():
        for s in it["symbols"]:
            if s in items_by:
                items_by[s].append(it)
    earn_by = {s: [] for s in watch}
    for e in events:
        if e["type"] == "earnings" and e["symbols"] and e["symbols"][0] in earn_by:
            d = e["data"]
            if d.get("report_date") and start <= d["report_date"] <= end:
                earn_by[e["symbols"][0]].append({k: d.get(k) for k in (
                    "report_date", "hour", "raw_label", "eps_actual", "eps_estimate", "eps_surprise_pct",
                    "finnhub_symbol", "needs_confirmation")})
    names = {}
    for s in watch:
        its = [view(i, s) for i in items_by[s]]
        inside = [i for i in its if start <= i["event_date"] <= end]
        cov = state.s["coverage_since"].get(s, end)
        names[s] = {
            "label": aggregate(s, its, earn_by[s], start, end, cov, feeds_ok),
            "coverage": {
                "since": cov,
                "filings": sum(1 for i in inside if i["kind"] == "filing"),
                "headlines": sum(1 for i in inside if i["kind"] == "headline"),
                "headlines_labelled": sum(1 for i in inside if i["kind"] == "headline" and i["status"] == "LABELLED"),
                "filtered": sum(1 for i in inside if i["status"] == "FILTERED"),
                "unresolved": sum(1 for i in inside if i["status"] in UNRESOLVED),
            },
            "items": [{k: i.get(k) for k in ("id", "kind", "event_date", "status", "title", "url")}
                      | ({"catalyst_type": i["label"]["catalyst_type"], "direction": i["label"]["direction"],
                          "tier": i["label"]["tier"]} if i.get("label") else {})
                      for i in sorted(inside, key=lambda i: i["event_date"], reverse=True)],
            "earnings": earn_by[s],
        }
    month = state.month(t_now)
    day = t_now.date().isoformat()
    return {
        "schema": "r1-scores-v1", "mode": "SHADOW", "as_of": iso(t_now), "scorer_version": VERSION,
        "model": MODEL, "prompt_version": PROMPT_VERSION, "rubric": "v5",
        "lookback": {"days": LOOKBACK_DAYS, "start": start, "end": end, "basis": "UTC date at as_of"},
        "budget": {"month": t_now.strftime("%Y-%m"), "spent_usd": round(month["usd"], 4), "calls": month["calls"],
                   "cap_usd": BUDGET_USD, "tripped": month["tripped"]},
        "headlines": {"day": day, "sent_to_model": state.s["headline_days"].get(day, 0), "cap": HEADLINE_DAY_CAP,
                      "truncated_today": sum(1 for i in state.s["items"].values()
                                             if i["status"] == "TRUNCATED" and i["event_date"] == day)},
        "feeds": {"ok": feeds_ok, "monitor_heartbeat_at": monitor_at},
        "company_names": {
            "curated": sorted(s for s in watch if s in curated()),
            "sec": sorted(s for s in watch if s not in curated() and s in SEC_TITLES),
            "unknown": sorted(s for s in watch if company(s) is None),
        },
        "names": names,
    }


def watchlist():
    """v1.3 (R3): the monitor's synced list (DATA/watchlist.json: watchlist.txt + ledger-data names);
    watchlist.txt alone if the monitor has not written one."""
    try:
        syms = json.loads((DATA / "watchlist.json").read_text())["symbols"]
        if syms:
            return sorted({x.upper() for x in syms})
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return sorted({s.strip().upper() for s in (HERE / "watchlist.txt").read_text().split() if s.strip()})


def backfilled_from():
    """{symbol: first ET date the monitor backfilled} for names the watchlist sync added."""
    try:
        added = json.loads((DATA / "watchlist.json").read_text()).get("added", {})
    except (OSError, ValueError, AttributeError):
        return {}
    return {s: b["backfill_from"] for s, b in added.items() if isinstance(b, dict) and valid_date(b.get("backfill_from"))}


def run(client=None, dry_run=False, t_now=None, fetch=sec_get):
    t_now = t_now or now()
    state = State(DATA / "scorer_state.json")
    watch = watchlist()
    first = not state.s["coverage_since"]
    files = sorted(p.stem for p in (DATA / "events").glob("*.jsonl"))
    for s in watch:
        if s not in state.s["coverage_since"]:
            # First run: the monitor's own history counts (it has recorded these names since its log began).
            # A name added later is covered from today on, so an older window reads NEWS_UNAVAILABLE.
            state.s["coverage_since"][s] = files[0] if first and files else et_date(t_now)
    for s, since in backfilled_from().items():
        # R3: the monitor recorded this added name's filings and headlines back to `since`, so the scorer
        # covers it from there (only ever moves the start earlier).
        if s in state.s["coverage_since"] and since < state.s["coverage_since"][s]:
            state.s["coverage_since"][s] = since
    unknown = load_sec_titles(watch, fetch=fetch)
    if unknown:
        log.warning("company name unknown for %s: name check off for these", ", ".join(unknown))
    start, _ = window(t_now.date())
    days = [d for d in files if d >= (dt.date.fromisoformat(start) - dt.timedelta(days=2)).isoformat()]
    events = read_events(days)
    if client is None and not dry_run:
        client = make_client()
    counts = process(state, client, events, t_now, fetch=fetch, dry_run=dry_run)
    feeds_ok, monitor_at = feeds_healthy()
    scores = build_scores(state, events, watch, t_now, feeds_ok, monitor_at)
    if not dry_run:
        out = DATA / "scores"
        out.mkdir(exist_ok=True)
        tmp = out / "scores.tmp"
        tmp.write_text(json.dumps(scores, indent=1, sort_keys=True))
        tmp.replace(out / "scores.json")
        state.save()
    return counts, scores


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="read events and fetch filings, call no model, write nothing")
    args = ap.parse_args()
    import fcntl  # POSIX only (the droplet); imported here so the module loads on Windows for tests
    DATA.mkdir(parents=True, exist_ok=True)
    with open(DATA / "scorer.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        counts, scores = run(dry_run=args.dry_run)
    print(json.dumps({"counts": counts, "budget": scores["budget"], "headlines": scores["headlines"],
                      "feeds": scores["feeds"]}, sort_keys=True))


if __name__ == "__main__":
    main()
