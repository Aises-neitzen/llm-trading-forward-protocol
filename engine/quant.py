"""Stage 1A (stock quant screen), Stage 1B (ETF trend) and quant_scaled."""
from __future__ import annotations

import json
from . import config as C

SCAN_COLS = {
    "last": "Last", "ema50": "EMA", "ema200": "EMA (200)", "adx": "Average directional index (14)",
    "fpe": "Forward P/E", "roe": "Return on equity", "npm": "Net profit margin",
    "mcap": "Market cap", "volume": "Average volume", "name": "Name",
}


def load_scan(path: str) -> dict:
    """Read a run_scan result exactly as the connector returned it (raw tool output file)."""
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    r = d["data"]["result"] if "data" in d else d
    rows = []
    for x in r["results"]:
        c = x["columns"]
        row = {"symbol": x["ticker"]}
        for k, col in SCAN_COLS.items():
            v = c.get(col)
            row[k] = v if k == "name" else (float(v) if v not in (None, "") else None)
        rows.append(row)
    return {"scan_id": r["scan_id"], "total_items": int(r["total_items"]), "rows": rows}


def avg_ranks(values: dict[str, float], higher_better: bool = True) -> dict[str, float]:
    """1 = best; ties get the average of their ranks."""
    items = sorted(values.items(), key=lambda kv: -kv[1] if higher_better else kv[1])
    out, i = {}, 0
    while i < len(items):
        j = i
        while j + 1 < len(items) and items[j + 1][1] == items[i][1]:
            j += 1
        r = (i + j) / 2 + 1
        for k in range(i, j + 1):
            out[items[k][0]] = r
        i = j + 1
    return out


def pct_scaled(values: dict[str, float], higher_better: bool = True) -> dict[str, float]:
    """Percentile rank scaled to -1..+1: best = +1, worst = -1, ties averaged."""
    n = len(values)
    if n == 1:
        return {k: 0.0 for k in values}
    ranks = avg_ranks(values, higher_better)
    return {k: 1 - 2 * (r - 1) / (n - 1) for k, r in ranks.items()}


def dedup(rows: list[dict]) -> tuple[list[dict], list[str]]:
    """Drop exact duplicate symbols, then the lower-volume share class of one company."""
    seen, out, notes = set(), [], []
    for r in rows:
        if r["symbol"] in seen:
            notes.append(f"duplicate row {r['symbol']} dropped")
            continue
        seen.add(r["symbol"])
        out.append(r)
    by = {r["symbol"]: r for r in out}
    drop = set()
    for group in C.SHARE_CLASS_GROUPS:
        present = [s for s in group if s in by]
        if len(present) > 1:
            keep = max(present, key=lambda s: (by[s]["volume"] or 0, s == group[0]))
            for s in present:
                if s != keep:
                    drop.add(s)
                    notes.append(f"share class {s} dropped (kept {keep}, higher volume)")
    return [r for r in out if r["symbol"] not in drop], notes


def trend_scores(rows: list[dict]) -> dict[str, dict]:
    dist = {r["symbol"]: (r["last"] - r["ema200"]) / r["ema200"] for r in rows}
    spread = {r["symbol"]: (r["ema50"] - r["ema200"]) / r["ema200"] for r in rows}
    adx = {r["symbol"]: r["adx"] for r in rows}
    sd, ss, sa = pct_scaled(dist), pct_scaled(spread), pct_scaled(adx)
    return {s: {"dist": dist[s], "spread": spread[s], "adx": adx[s],
                "trend": (sd[s] + ss[s] + sa[s]) / 3} for s in dist}


def stage1a(rows: list[dict]) -> dict[str, dict]:
    """QUANT for every row. Rows missing a required metric are reported, not scored."""
    need = ("last", "ema50", "ema200", "adx", "fpe", "roe", "npm")
    good = [r for r in rows if all(r.get(k) is not None for k in need) and r["ema200"]]
    t = trend_scores(good)
    value = pct_scaled({r["symbol"]: r["fpe"] for r in good}, higher_better=False)
    roe = pct_scaled({r["symbol"]: r["roe"] for r in good})
    npm = pct_scaled({r["symbol"]: r["npm"] for r in good})
    out = {}
    for r in good:
        s = r["symbol"]
        q = (roe[s] + npm[s]) / 2
        out[s] = dict(r, **t[s], value=value[s], quality=q,
                      quant=C.QUANT_W["trend"] * t[s]["trend"] + C.QUANT_W["value"] * value[s]
                      + C.QUANT_W["quality"] * q)
    return out


def ranked(scores: dict[str, float], tiebreak: dict[str, float] | None = None) -> list[str]:
    """Deterministic order: score desc, then tiebreak desc, then symbol."""
    tb = tiebreak or {}
    return sorted(scores, key=lambda s: (-scores[s], -tb.get(s, 0.0), s))


def top_n(quant: dict[str, dict], n: int = C.TOP_N) -> list[str]:
    return ranked({s: v["quant"] for s, v in quant.items()})[:n]


def quant_scaled(quant: dict[str, dict], pool: list[str]) -> dict[str, float]:
    """quant-pool v1: 1 - 2(r-1)/(N-1) over the pool, ties averaged."""
    return pct_scaled({s: quant[s]["quant"] for s in pool})


def etf_sleeve(etfs: list[dict], held: set[str]) -> tuple[list[str], dict[str, dict]]:
    """Top 5 by trend. Exact ties at the cut keep a held ETF, then alphabetical (spec gap, logged)."""
    t = trend_scores(etfs)
    order = sorted(t, key=lambda s: (-round(t[s]["trend"], 12), s not in held, s))
    return order[:C.ETF_SLEEVE], t
