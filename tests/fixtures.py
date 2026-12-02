"""Inputs transcribed from audited Drive run files (values as the routine recorded them)."""
from datetime import datetime, timezone

# 2026-11-12 PM (run <drive-file-id>): Stage 1A top-25 QUANT + held names outside it.
TOP25_1112PM = [
    ("MPC", "Energy", .6646), ("VLO", "Energy", .5640), ("MU", "Information Technology", .5585),
    ("AMGN", "Health Care", .5316), ("REGN", "Health Care", .5282), ("MA", "Financials", .4806),
    ("LLY", "Health Care", .4596), ("PBR", "Energy", .4579), ("V", "Financials", .4457),
    ("ACN", "Information Technology", .4449), ("EOG", "Energy", .4411),
    ("RCL", "Consumer Discretionary", .4306), ("SU", "Energy", .4301), ("PSX", "Energy", .4280),
    ("CNQ", "Energy", .4024), ("SHEL", "Energy", .3834), ("COP", "Energy", .3704),
    ("TRV", "Financials", .3481), ("MRSH", "Financials", .3472), ("MMM", "Industrials", .3422),
    ("NVDA", "Information Technology", .3321), ("EQNR", "Energy", .3304), ("ADP", "Industrials", .3186),
    ("CB", "Financials", .3148), ("MSI", "Information Technology", .3110),
]
OUTSIDE_1112PM = [("MSFT", "Information Technology", .1641), ("META", "Communication Services", .1136)]
SECTORS = {s: sec for s, sec, _ in TOP25_1112PM + OUTSIDE_1112PM}
SECTORS.update({"RELX": "Industrials"})
QUANT_1112PM = {s: {"quant": q} for s, _, q in TOP25_1112PM + OUTSIDE_1112PM}
TOP25 = [s for s, _, _ in TOP25_1112PM]

# The routine's Stage 2 labels, as written (tier inferred from its own rationale).
# event_date: the run files predate the field; chapter-1 audits found these events in-window, so the
# pass date stands in for it.
L = lambda ct, d=0, tier=2, **k: dict(catalyst_type=ct, direction=d, tier=tier, event_date="2026-11-12", **k)
LABELS_1112PM = {
    "MPC": L("MACRO_SECTOR_ONLY", 1), "VLO": L("MACRO_SECTOR_ONLY", 1),
    "MU": L("MACRO_SECTOR_ONLY", 0, conflicting=True), "AMGN": L("NO_MATERIAL_NEWS"),
    "REGN": L("NO_MATERIAL_NEWS"), "MA": L("NO_MATERIAL_NEWS"), "LLY": L("MACRO_SECTOR_ONLY", 1),
    "PBR": L("GUIDANCE_RAISE", 1, same_report=True), "V": L("NO_MATERIAL_NEWS"), "ACN": L("NO_MATERIAL_NEWS"),
    "EOG": L("MACRO_SECTOR_ONLY", -1, conflicting=True), "RCL": L("OTHER_COMPANY_SPECIFIC", 0, 1),
    "SU": L("MACRO_SECTOR_ONLY", -1, conflicting=True), "PSX": L("MACRO_SECTOR_ONLY", 0, conflicting=True),
    "CNQ": L("EARNINGS_BEAT", 1, conflicting=True), "SHEL": L("MACRO_SECTOR_ONLY", -1, conflicting=True),
    "COP": L("MACRO_SECTOR_ONLY", -1, conflicting=True), "TRV": L("NO_MATERIAL_NEWS"),
    "MRSH": L("NO_MATERIAL_NEWS"), "MMM": L("NO_MATERIAL_NEWS"), "NVDA": L("REGULATORY_LEGAL", -1),
    "EQNR": L("NO_MATERIAL_NEWS"), "ADP": L("OTHER_COMPANY_SPECIFIC", 0, 1), "CB": L("NO_MATERIAL_NEWS"),
    "MSI": L("NO_MATERIAL_NEWS"), "MSFT": L("NO_MATERIAL_NEWS"), "META": L("ANALYST_UPGRADE", 1, 3),
}
NOW_1112PM = datetime(2026, 11, 12, 18, 14, tzinfo=timezone.utc)
# Robinhood get_earnings_results for PBR as of 11-12 15:10 UTC; adjusted figure from the AP report.
PBR_EARNINGS = dict(report_date="2026-11-10", timing="pm", eps_actual=1.20, eps_estimate=1.38,
                    verified=True, adjusted_eps=1.44)

# Real book after 2026-11-12 AM (shares, true cost basis).
REAL_1112AM = {
    "MSFT": (1.372345, 527.0332), "AMGN": (1.136428, 438.845), "PBR": (77.90737, 20.5416),
    "META": (0.411314, 744.9692), "MPC": (3.643735, 412.8767), "MU": (0.802251, 824.225),
    "V": (1.567392, 421.87), "ADP": (2.22027, 300.7775), "REGN": (1.11049, 910.4856), "MA": (0.0, 0.0),
    "XLV": (4.536876, 168.6698), "XLP": (5.116216, 87.5), "XLF": (14.273427, 57.687),
    "XLE": (5.499525, 60.715), "XLK": (1.936823, 173.97),
}
QUOTES_1112PM = {
    "MSFT": 528.165, "AMGN": 470.30, "MA": 658.255, "PBR": 18.09, "META": 625.00, "MPC": 416.0225,
    "MU": 792.09, "V": 424.47, "ADP": 307.97, "REGN": 956.56, "XLV": 189.23, "XLP": 91.455,
    "XLF": 58.51, "XLE": 64.635, "XLK": 174.04, "VLO": 378.015, "RCL": 326.875, "SPY": 760.27,
}
ETF_1112PM = [  # symbol, dist, spread, adx  (Stage 1B table)
    ("XLV", .1607, .0823, 39.48), ("XLP", .0836, .0278, 37.34), ("XLF", .0702, .0299, 36.11),
    ("XLE", .0952, .0938, 26.52), ("XLK", .0082, .0654, 33.10), ("XLB", .0476, .0217, 28.39),
    ("XLY", .0492, .0015, 27.04), ("XLRE", .0319, -.0014, 30.53), ("XLU", .0136, -.0188, 26.24),
    ("XLI", .0031, .0001, 19.89), ("XLC", -.0199, -.0228, 22.14),
]


def etf_rows(table):
    # Rebuild last/ema rows that reproduce dist and spread exactly (ema200 = 100).
    return [dict(symbol=s, ema200=100.0, last=100.0 * (1 + d), ema50=100.0 * (1 + sp), adx=a)
            for s, d, sp, a in table]


def book(holdings):
    return {"positions": {s: dict(shares=sh, cost=c, type="ETF" if s.startswith("XL") else "Stock",
                                  sector=SECTORS.get(s)) for s, (sh, c) in holdings.items()},
            "cash": 0.0, "funding_queue": {}}
