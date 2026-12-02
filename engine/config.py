"""Spec constants for the v2 decision engine.

Every number the prompts used to state in prose lives here, so a rule change is a
one-line diff with a test, not a prompt edit.
"""

SPEC_VERSIONS = (
    "engine v2.0, screen v2, rubric v5 (code-enforced), news-health v2, quant-pool v1, "
    "pairing v2, screen-guard v1, weights v2-tiered, capital v5-funding-trim, "
    "turnover-guard v1-anti-reversal, challenger-guard v1, universe-exit v1"
)

# Stage 1A / 1B
TOP_N = 25
ETF_UNIVERSE = ("XLK", "XLF", "XLE", "XLV", "XLY", "XLP", "XLI", "XLB", "XLU", "XLRE", "XLC")
ETF_SLEEVE = 5
STOCK_SLOTS = 10
SECTOR_CAP = 2
QUANT_W = {"trend": 0.5, "value": 0.25, "quality": 0.25}

# Stage 2 / 3
LOOKBACK_DAYS = 4                      # rolling calendar days, today inclusive
INLINE_BAND = 0.02                     # +/-2% of the EPS estimate
CONF_WEIGHT = {"LOW": 0.3, "MEDIUM": 0.6, "HIGH": 1.0}
CONF_ORDER = ("LOW", "MEDIUM", "HIGH")
TIER_CAP = {1: "HIGH", 2: "MEDIUM", 3: "LOW"}
W_QUANT, W_NEWS = 0.6, 0.4
MARGIN = 0.15
MARGIN_NEG_NEWS = 0.30
CATALYSTS = (
    "EARNINGS_BEAT", "EARNINGS_MISS", "EARNINGS_INLINE", "GUIDANCE_RAISE", "GUIDANCE_CUT",
    "MA_ANNOUNCEMENT", "BUYBACK_ANNOUNCEMENT", "ANALYST_UPGRADE", "ANALYST_DOWNGRADE",
    "REGULATORY_LEGAL", "MACRO_SECTOR_ONLY", "NO_MATERIAL_NEWS", "NEWS_UNAVAILABLE",
    "OTHER_COMPANY_SPECIFIC",
)
ZERO_DIRECTION = ("MACRO_SECTOR_ONLY", "NO_MATERIAL_NEWS", "NEWS_UNAVAILABLE", "EARNINGS_INLINE")
NO_CATALYST = ("NO_MATERIAL_NEWS", "NEWS_UNAVAILABLE")   # labels that assert no in-window event
TIER3_ONLY = ("ANALYST_UPGRADE", "ANALYST_DOWNGRADE")
# MACRO_SECTOR_ONLY added 2026-11-24 (user decision, after the ACN scorer error): macro/sector news is not a
# company-specific catalyst, so like NO_MATERIAL_NEWS it does not make a non-held name a challenger.
NOT_A_CHALLENGER = ("NO_MATERIAL_NEWS", "EARNINGS_INLINE", "MACRO_SECTOR_ONLY")
GUIDANCE = ("GUIDANCE_RAISE", "GUIDANCE_CUT")

# R2: the R1 scorer's scores file as book B's news source (engine/scores.py,
# proposals/scorer-switchover-rule.md). Each stage is a dated flag: on for every pass whose date is on or
# after it. Both OFF (None) until a dated user decision, logged in audits/chapter-2/LOG.md with the pass
# it took effect. A rollback sets the flag back to None.
SCORER_STAGE_E_FROM = None     # earnings: the scorer's detections replace the routine's earnings rows
SCORER_STAGE_F_FROM = None     # filings + headlines: scorer labels, news health from scorer coverage
# Freshness for gate S3 (fixed at the R2 build, 2026-11-28): the scorer runs every 10 min and the watchdog
# alerts when the published copy is older than 35 min, so a pass accepts scores up to 35 min old.
SCORES_MAX_AGE_MIN = 35
SCORES_MAX_AHEAD_MIN = 15      # as_of after the pass time beyond this = a file from a later run: FALLBACK
# Earnings timing -> UTC hour after which the report counts as released.
REPORT_HOUR_UTC = {"am": 12, "pm": 21}

# Tier units: stocks ranked by composite, ETFs by trend.
STOCK_TIERS = (1.5,) * 3 + (1.0,) * 4 + (0.5,) * 3
ETF_TIERS = (1.5, 1.0, 1.0, 1.0, 0.5)

# Execution
COST_BPS_PER_SIDE = 5.0        # trading-cost ESTIMATE for reporting only (commission-free broker: spread + slippage)
PROFIT_TAKE = 1.15
FUNDING_DONORS = 3
FUNDING_QUEUE_MIN = 1.0

# Share classes of one company: the higher-volume row is kept (spec), these are the known pairs.
SHARE_CLASS_GROUPS = (
    ("PBR", "PBR.A"), ("GOOGL", "GOOG"), ("BRK.B", "BRK.A"), ("FOXA", "FOX"),
    ("NWSA", "NWS"), ("UHAL", "UHAL.B"), ("BF.B", "BF.A"), ("LEN", "LEN.B"),
)
FOREIGN_ADR = ("PBR", "ITUB", "RELX", "SHEL", "SU")
