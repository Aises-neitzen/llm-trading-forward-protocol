# LLM Portfolio — PLAN ONLY (AM research) — execution at the open by AM Entry — 2026-11-27 (engine v2)

Spec: engine v2.0, screen v2, rubric v5 (code-enforced), news-health v2, quant-pool v1, pairing v2, screen-guard v1, weights v2-tiered, capital v5-funding-trim, turnover-guard v1-anti-reversal, challenger-guard v1, universe-exit v1
Decision inputs ledger sha256: `56dfb95a2a5bf71d…`

## Scans
| scan | rows | total | truncated |
|:--|-:|-:|:-:|
| 00000000 | 141 | 141 | no |
| 00000000 | 196 | 196 | no |

## Stage 1A top 25 + held (pool N=26)
| # | Symbol | QUANT | quant_scaled | news | composite |
|-:|:-:|-:|-:|:--|-:|
| 1 | REGN | +0.5851 | +1.0000 | NEWS_UNAVAILABLE +0 LOW | +0.6000 |
| 2 | MPC | +0.5391 | +0.9200 | NEWS_UNAVAILABLE +0 LOW | +0.5520 |
| 3 | AMGN | +0.4485 | +0.8400 | NEWS_UNAVAILABLE +0 LOW | +0.5040 |
| 4 | VLO | +0.4467 | +0.7600 | NEWS_UNAVAILABLE +0 LOW | +0.4560 |
| 5 | SU | +0.4317 | +0.6800 | NEWS_UNAVAILABLE +0 LOW | +0.4080 |
| 6 | RCL | +0.4180 | +0.6000 | NEWS_UNAVAILABLE +0 LOW | +0.3600 |
| 7 | LLY | +0.4098 | +0.5200 | NEWS_UNAVAILABLE +0 LOW | +0.3120 |
| 8 | CNQ | +0.3862 | +0.4400 | NEWS_UNAVAILABLE +0 LOW | +0.2640 |
| 9 | MU | +0.3827 | +0.3600 | NEWS_UNAVAILABLE +0 LOW | +0.2160 |
| 10 | IBN | +0.3823 | +0.2800 | NEWS_UNAVAILABLE +0 LOW | +0.1680 |
| 11 | PSX | +0.3780 | +0.2000 | NEWS_UNAVAILABLE +0 LOW | +0.1200 |
| 12 | SHEL | +0.3737 | +0.1200 | NEWS_UNAVAILABLE +0 LOW | +0.0720 |
| 13 | EOG | +0.3720 | +0.0400 | NEWS_UNAVAILABLE +0 LOW | +0.0240 |
| 14 | MA | +0.3686 | -0.0400 | NEWS_UNAVAILABLE +0 LOW | -0.0240 |
| 15 | CB | +0.3638 | -0.1200 | NEWS_UNAVAILABLE +0 LOW | -0.0720 |
| 16 | ACN | +0.3565 | -0.2000 | NEWS_UNAVAILABLE +0 LOW | -0.1200 |
| 17 | MSI | +0.3398 | -0.2800 | NEWS_UNAVAILABLE +0 LOW | -0.1680 |
| 18 | V | +0.3351 | -0.3600 | NEWS_UNAVAILABLE +0 LOW | -0.2160 |
| 19 | MRSH | +0.3342 | -0.4400 | NEWS_UNAVAILABLE +0 LOW | -0.2640 |
| 20 | MMM | +0.3222 | -0.5200 | NEWS_UNAVAILABLE +0 LOW | -0.3120 |
| 21 | NVDA | +0.3114 | -0.6000 | NEWS_UNAVAILABLE +0 LOW | -0.3600 |
| 22 | SPG | +0.3063 | -0.6800 | NEWS_UNAVAILABLE +0 LOW | -0.4080 |
| 23 | TAK | +0.2981 | -0.7600 | NEWS_UNAVAILABLE +0 LOW | -0.4560 |
| 24 | EQNR | +0.2917 | -0.8400 | NEWS_UNAVAILABLE +0 HIGH | -0.5040 |
| 25 | DIS | +0.2792 | -0.9200 | NEWS_UNAVAILABLE +0 HIGH | -0.5520 |
| 26 | ADP | +0.2461 | -1.0000 | NEWS_UNAVAILABLE +0 LOW | -0.6000 |

## Stage 2: news_layer = DEGRADED, NEWS_UNAVAILABLE 26/26 → stock turnover FROZEN
Canary: Wall Street stocks today November 2026 → Wall Street wobbles as Nvidia, other AI stocks swing sharply (2026-11-18)

| Symbol | catalyst | dir | conf | conflicting | source | reason |
|:-:|:--|-:|:-:|:-:|:-:|:--|
| REGN | NEWS_UNAVAILABLE | +0 | LOW |  | WEB | No 8-K/6-K filed 2026-11-23 to 2026-11-27 per SEC index; WebSearch found only 'Libtayo approved in EU for extended dosing' (Nov 17) and 'Livsayis (cemdisiran) a |
| MPC | NEWS_UNAVAILABLE | +0 | LOW |  | WEB | No 8-K filed 2026-11-23 to 2026-11-27; the Q3 earnings release and refinery-divestiture news ('Marathon Petroleum Corp. Reports Third-Quarter 2026 Results') are |
| AMGN | NEWS_UNAVAILABLE | +0 | LOW |  | PRIMARY | 8-K filed 2026-11-24 has_content=false; could not identify its subject via Amgen newsroom search or wire searches dated in the window, and no other in-window ca |
| VLO | NEWS_UNAVAILABLE | +0 | LOW |  | WEB | No 8-K filed 2026-11-23 to 2026-11-27; Trefis' 'What Sent Valero Energy Stock Lower?' (Nov 18/19) explicitly states there was no announcement, earnings report o |
| SU | NEWS_UNAVAILABLE | +0 | LOW |  | PRIMARY | 6-K filed 2026-11-23 (has_content=false); SEC.gov filing text identifies Exhibit 99.1 as a company news release dated Nov 23, 2026 announcing a new Chief Financ |
| RCL | NEWS_UNAVAILABLE | +0 | LOW |  | WEB | No 8-K filed 2026-11-23 to 2026-11-27; the Q3 earnings beat/guidance raise (Oct 27) and the Sandals Resorts stake announcement both predate the 4-day window. |
| LLY | NEWS_UNAVAILABLE | +0 | LOW |  | WEB | No 8-K filed 2026-11-23 to 2026-11-27; Q3 earnings/guidance raise (Oct 29) and analyst price-target increases (Nov 2) all predate the 4-day window. |
| CNQ | NEWS_UNAVAILABLE | +0 | LOW |  | WEB | No 8-K/6-K filed 2026-11-23 to 2026-11-27 (most recent 6-K was 2026-11-16); web coverage found only the Nov 5 Q3 earnings and an ongoing Nov buyback programme,  |
| MU | NEWS_UNAVAILABLE | +0 | LOW |  | WEB | DEF 14A/ARS filed 2026-11-24 are routine, no 8-K/6-K in window; web results (Fool 'Is Micron Undervalued?' Nov 18, investor-event notice Nov 12) predate the 4-d |
| IBN | NEWS_UNAVAILABLE | +0 | LOW |  | WEB | Most recent 6-K was 2026-11-20, outside the 2026-11-23 to 2026-11-27 window; no web coverage dated in-window found. |
| PSX | NEWS_UNAVAILABLE | +0 | LOW |  | WEB | No 8-K/6-K filed in window (most recent 8-K/10-Q was 2026-10-28); web results only cover price moves through Nov 18, no identified catalyst in the 4-day window. |
| SHEL | NEWS_UNAVAILABLE | +0 | LOW |  | WEB | No 8-K/6-K in window (most recent 6-K 2026-11-16); web search found only routine 'Transaction in Own Shares' buyback notices through Nov 18, none dated in the 4 |
| EOG | NEWS_UNAVAILABLE | +0 | LOW |  | WEB | No 8-K/6-K in window (most recent Form 4 2026-11-19, 8-K 2026-11-05); all web coverage (dividend raise, JKM gas deal) tied to the Nov 5 earnings release, outsid |
| MA | NEWS_UNAVAILABLE | +0 | LOW |  | WEB | No 8-K/6-K in window (most recent Form 4 2026-11-03, 8-K 2026-10-29); web mentions of BVNK acquisition and investor conferences are undated/older, none confirme |
| CB | NEWS_UNAVAILABLE | +0 | LOW |  | NONE | No 8-K/6-K filed in the 4-day window (2026-11-23 to 2026-11-27); last 8-K was 2026-10-20 (Q3 earnings, outside window). WebSearch for 'Chubb CB November 2026' a |
| ACN | NEWS_UNAVAILABLE | +0 | LOW |  | NONE | No filings at all in the 4-day window (most recent Form 4s dated 2026-11-17, before window). WebSearches found only older items (FY26 results Oct 1, dividend ra |
| MSI | NEWS_UNAVAILABLE | +0 | LOW |  | NONE | Only Form 4 insider filings fell in the 4-day window (2026-11-23); no 8-K/6-K. WebSearches surfaced only the Nov 4 Q3 earnings/guidance-raise and D-Fend acquisi |
| V | NEWS_UNAVAILABLE | +0 | LOW |  | PRIMARY | An 8-K ('Current report') was filed 2026-11-23, within the 4-day window, but has_content is false and no company press release or dated WebSearch item (general  |
| MRSH | NEWS_UNAVAILABLE | +0 | LOW |  | NONE | No filings in the 4-day window (nearest Form 4s dated 2026-11-17, before window). WebSearches found only the Oct 15 Q3 results/buyback update, outside the windo |
| MMM | NEWS_UNAVAILABLE | +0 | LOW |  | NONE | No filings in the 4-day window (nearest 8-K 2026-11-03, Form 4 2026-11-02, both before window). WebSearches found only the Nov 3 PFAS settlement and Nov 12 Wolf |
| NVDA | NEWS_UNAVAILABLE | +0 | LOW |  | PRIMARY | 8-K filed 2026-11-23 (Item 5.02), read directly: 'On November 22, 2026, the Board of Directors of NVIDIA Corporation reinstated Jen-Hsun Huang as NVIDIA's Presi |
| SPG | NEWS_UNAVAILABLE | +0 | LOW |  | NONE | No 8-K/6-K filed 2026-11-23 to 2026-11-27 (filing index empty) and no dated news item found in that window via WebSearch; most recent coverage (Q3 earnings miss |
| TAK | NEWS_UNAVAILABLE | +0 | LOW |  | NONE | Filing index empty. Headlines found ('SAKIGAKE designation' Nov 16, 'ORZEYFUL U.S. launch' Nov 12, Zuellig Pharma partnership Nov 16, Jefferies conference summa |
| EQNR | NEWS_UNAVAILABLE | +0 | HIGH |  | PRIMARY | Two 6-K filings ('Current report of foreign issuer') filed 2026-11-24 and 2026-11-25, both has_content false. No company release or dated news item in the windo |
| DIS | NEWS_UNAVAILABLE | +0 | HIGH |  | PRIMARY | 8-K filed 2026-11-23 (Item 5.02), read in full: discloses planned retirement of principal accounting officer Brent Woodford effective Feb 2027 with David Hasket |
| ADP | NEWS_UNAVAILABLE | +0 | LOW |  | NONE | Filing index empty. Items found (annual meeting Nov 11, stock snapshot Nov 9, dividend-increase report likely misdated to 2025 per search caveat) are outside or |

## Stage 3 turnover tests (pairing v2)
| held | challenger | margin | needed | result |
|:-:|:-:|-:|-:|:--|
| — | — | — | — | no challengers in the natural top 10 |

Challenger guard: PASS (0 challengers: none)

## Stage 1C shadow tests (quant_scaled only)
| held | challenger | margin | result |
|:-:|:-:|-:|:--|
| — | — | — | no challengers in the natural top 10 |

## Decision — real book
| Symbol | Action | tier_units |
|:-:|:--|-:|
| ADP | RETAINED | 0.5 |
| AMGN | RETAINED | 1.5 |
| MA | RETAINED | 1.0 |
| MPC | RETAINED | 1.5 |
| MU | RETAINED | 1.0 |
| NVDA | RETAINED | 0.5 |
| PBR | RETAINED | 0.5 |
| RCL | RETAINED | 1.0 |
| REGN | RETAINED | 1.5 |
| V | RETAINED | 1.0 |
| XLE | RETAINED | 1.0 |
| XLF | RETAINED | 1.0 |
| XLK | RETAINED | 0.5 |
| XLP | RETAINED | 1.0 |
| XLV | RETAINED | 1.5 |

## Decision — shadow book
| Symbol | Action | tier_units |
|:-:|:--|-:|
| ACN | RETAINED | 0.5 |
| AMGN | RETAINED | 1.5 |
| IBN | RETAINED | 1.0 |
| MA | RETAINED | 0.5 |
| MMM | RETAINED | 0.5 |
| MPC | RETAINED | 1.5 |
| MU | RETAINED | 1.0 |
| RCL | RETAINED | 1.0 |
| REGN | RETAINED | 1.5 |
| VLO | RETAINED | 1.0 |
| XLE | RETAINED | 1.0 |
| XLF | RETAINED | 1.0 |
| XLK | RETAINED | 0.5 |
| XLP | RETAINED | 1.0 |
| XLV | RETAINED | 1.5 |

## ETF sleeve (trend)
| ETF | trend |
|:-:|-:|
| XLV | +0.8000 |
| XLE | +0.7333 |
| XLP | +0.6667 |
| XLF | +0.2667 |
| XLK | +0.1333 |
| XLB | +0.0000 |
| XLY | -0.2000 |
| XLRE | -0.3333 |
| XLI | -0.4667 |
| XLU | -0.7333 |
| XLC | -0.8667 |

## Universe status
| book | symbol | tag | filter | count |
|:--|:-:|:--|:--|-:|
| real | PBR | SCAN-GAP (unverified) | unavailable: fpe,ema50,ema200,adx | 0 |

## Regime filter (SHADOW — no trades)
Rule: regime-shadow v1 (SMA200 half out, band 0.98/1.01, SGOV sleeve; no trades)
Status OK: inside or beyond the band: unchanged
SPY close 716.70 on 2026-11-25 vs SMA200 733.16 = 0.9775 (RISK-OFF below 0.98, RISK-ON above 1.01)
**State: RISK-OFF** → would hold 50% in the book, 50% in SGOV
Valuation tilt (log only): T-bills 4.20% vs SPY trailing earnings yield 4.33%

## Rule enforcement and judgment log
- share class GOOG dropped (kept GOOGL, higher volume)
- 141 symbols appeared in more than one scan; first occurrence kept
- REGN: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- MPC: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- VLO: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- SU: OTHER_COMPANY_SPECIFIC event_date 2026-11-23 is outside the lookback 2026-11-24..2026-11-27 -> NO_MATERIAL_NEWS
- SU: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- RCL: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- LLY: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- CNQ: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- MU: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- IBN: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- PSX: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- SHEL: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- EOG: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- MA: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- CB: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- ACN: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- MSI: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- MRSH: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- MMM: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- NVDA: OTHER_COMPANY_SPECIFIC event_date 2026-11-22 is outside the lookback 2026-11-24..2026-11-27 -> NO_MATERIAL_NEWS
- NVDA: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- SPG: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- TAK: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- DIS: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- ADP: NO_MATERIAL_NEWS while news_layer=DEGRADED -> NEWS_UNAVAILABLE
- more than half the pool is NEWS_UNAVAILABLE: zero stock turnover this pass
