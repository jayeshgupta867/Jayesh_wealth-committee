"""The method page: the rules in plain words, read from the policy files so it never drifts."""
import json
from pathlib import Path

import streamlit as st

POLICY = Path(__file__).resolve().parents[1] / "wealth" / "policy"


def render():
    st.markdown("## How the committee works")
    india = json.loads((POLICY / "india.json").read_text())
    us = json.loads((POLICY / "us.json").read_text())
    s = india["screen"]
    st.markdown(f"""
A cheap multiple is a clue, not a reason. The idea is to buy good businesses during a temporary
de-rating, and to trust the de-rating only where the company has a long, clean record.

**The screen (code, every quarter)**

| Step | Rule | Why |
|---|---|---|
| 0 · Data | at least {s['min_history_years']} years of reported results and 2 years of P/E history | a dip only means something against a long record |
| 1 · Valuation dip | P/E below its own 52-week average; not above {s['pe_vs_5y_median_max']}× its 5-year median or {s['pe_vs_sector_median_max']}× its sector median; P/E between {s['pe_min']} and {s['pe_max']} | cheap against itself *and* against history, not just against last year |
| 2 · Earnings quality | trailing EPS not down more than {abs(s['eps_growth_min']):.0%}; 3-year free cash flow ≥ {s['fcf_conversion_min']:.0%} of profit (banks and insurers: ROE ≥ {s['financials_roe_min']:.0%}) | profits backed by cash, not accounting |
| 3 · Balance sheet | debt/equity ≤ {s['de_max']}, interest cover ≥ {s['interest_cover_min']}× (not applied to financials) | survives a bad cycle without raising capital |
| + · Estimates (live) | not bought if analysts cut this year's EPS estimate by more than {abs(india['estimates']['max_cut_90d']):.0%} in 90 days (Yahoo consensus, or your own export in `wealth/sources/`) | cheap while estimates fall is the classic value trap |
| 4 · Thesis test | the analyst writes why the market is discounting it and what would prove the thesis wrong; it can veto a buy, never add one | the "two-sentence test" |

**The committee (quarterly, after results season)**

Rebalancing is not automatic. A review trades only when a rule gives a reason:

- *Forced, always:* a holding fails quality or balance sheet at {india['exit']['quality_strikes_to_sell']} reviews in a row; a PM instruction; replacing a forced sale.
- *Discretionary, at most {india['rebalance']['max_rebalances_per_year']} times a year:* fill empty slots; sell a holding whose P/E reached the top {1 - india['exit']['pe_5y_percentile_full']:.0%} of its 5-year range; swap for a candidate that scores {india['rebalance']['swap_hurdle']} higher; resize a weight that drifted more than {india['rebalance']['drift_band']:.0%}.
- Discretionary sales wait until a holding is {india['rebalance']['min_holding_days_for_discretionary_sale']} days old (long-term capital gains in both countries).

**The two portfolios**

| | India | United States |
|---|---|---|
| Universe | Nifty 100 | S&P 500 (REITs excluded) |
| Holdings | up to {india['max_holdings']}, max {india['max_weight']:.0%} each, sector ≤ {india['sector_cap']:.0%} | up to {us['max_holdings']}, max {us['max_weight']:.0%} each, sector ≤ {us['sector_cap']:.0%} |
| Paper capital | ₹{india['capital']:,} | ${us['capital']:,} |
| Cost per side | {india['costs']['bps_per_side']} bps | {us['costs']['bps_per_side']} bps |
| Results data | Yahoo Finance, dates from SEBI deadlines | SEC filings, exact filing dates |
| Benchmark | {india['benchmark_name']} | {us['benchmark_name']} |

All limits live in `wealth/policy/`, which the engine only reads.
""")
