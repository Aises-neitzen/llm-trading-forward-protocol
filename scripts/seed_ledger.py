"""Seed ledger/state.json from an audited Drive run (default: 2026-11-12 PM CORRECTED).

Usage: python scripts/seed_ledger.py [--root .]
Run once at cutover from the last audited pass; afterwards the engine owns the ledger.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import ledger as L  # noqa: E402

SOURCE = "llm-portfolio-run-2026-11-12-PM-CORRECTED.md (Drive <drive-file-id>)"
SECTOR = {
    "PBR": "Energy", "MPC": "Energy", "VLO": "Energy", "REGN": "Health Care", "AMGN": "Health Care",
    "MU": "Information Technology", "ACN": "Information Technology", "ADP": "Industrials",
    "RELX": "Industrials", "V": "Financials", "MA": "Financials", "RCL": "Consumer Discretionary",
    "META": "Communication Services",
}
REAL = {  # symbol: (shares, true cost basis)
    "PBR": (88.412498, 20.2503), "MPC": (3.643735, 412.8767), "REGN": (1.110490, 910.4856),
    "MU": (1.042170, 816.8272), "ADP": (2.220270, 300.7775), "V": (1.567392, 421.87),
    "AMGN": (1.136428, 438.845), "RCL": (1.054682, 326.875), "META": (0.411314, 744.9692), "MA": (0.0, 0.0),
    "XLV": (4.536876, 168.6698), "XLF": (14.273427, 57.687), "XLP": (5.116216, 87.5),
    "XLE": (5.499525, 60.715), "XLK": (1.936823, 173.97),
}
SHADOW = {
    "RELX": (13.682993, 40.2216), "RCL": (1.933061, 321.01), "MPC": (1.636845, 376.1799),
    "MU": (0.884816, 695.905), "REGN": (0.687219, 896.0), "AMGN": (1.367205, 450.37),
    "ACN": (2.379655, 258.7551), "MA": (0.94913, 648.75), "V": (1.467402, 423.19), "VLO": (1.782112, 353.0),
    "XLF": (11.616424, 57.3984), "XLV": (3.831418, 174.0352), "XLP": (7.038244, 87.5316),
    "XLE": (9.040864, 60.715), "XLK": (3.349687, 173.97),
}


def book(h):
    return {"cash": 0.0, "funding_queue": {}, "universe": {},
            "positions": {s: {"shares": sh, "cost": c, "type": "ETF" if s.startswith("XL") else "Stock",
                              "sector": SECTOR.get(s)} for s, (sh, c) in h.items()}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    a = ap.parse_args()
    st = {"pass_id": "2026-11-12-PM", "prev_sha256": None, "seeded_from": SOURCE,
          "books": {"real": book(REAL), "shadow": book(SHADOW)},
          "marks": {"real": 10342.472013, "shadow": 9602.0761}, "spy": 760.27,
          "same_day": {"date": "2026-11-12", "real": {"in": ["RCL"], "out": ["MSFT"]},
                       "shadow": {"in": [], "out": []}}}
    path = os.path.join(a.root, "ledger", "state.json")
    if os.path.exists(path):
        sys.exit(f"{path} exists; refusing to overwrite a live ledger")
    print("seeded", L.save(path, st, os.path.join(a.root, "ledger", "history")))


if __name__ == "__main__":
    main()
