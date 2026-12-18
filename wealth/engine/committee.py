"""The investment committee: one review, four roles.

    Screener (code)        screen.py ran steps 0-3 on every company
    Analyst (AI, drafts)   writes the thesis test for each buy; can escalate, never add
    Risk officer (code)    position cap, sector cap, cash buffer, minimum trade size
    Committee chair (code, PM-owned policy file)
                           decides whether this review trades at all

Reviews happen every quarter, after results season. Rebalancing is NOT automatic:
a review trades only when a rule gives a reason, and costs and taxes argue for patience.

Forced (always allowed):
  - a holding fails earnings quality or balance sheet at `quality_strikes_to_sell`
    reviews in a row (one bad quarter is a strike, not a sale)
  - a PM instruction in overrides.json
  - replacing a forced sale, so its cash is not left idle
Discretionary (only while the yearly rebalance budget lasts, default 2 a year):
  - fill empty slots with the best-scoring eligible names
  - sell a holding whose P/E has re-rated to the top of its 5-year range (thesis played out)
  - swap a holding for a candidate whose score is higher by `swap_hurdle`
  A candidate is never bought while analysts are cutting its estimates (sources.py), and
  never if the analyst escalates it.
  - resize a holding whose weight drifted more than `drift_band` from its target
  Discretionary sales also need the holding to be at least `min_holding_days` old
  (long-term capital gains treatment in India and the US starts after 12 months).
If nothing triggers, the review records "no trade needed" and the budget is not used.
A company with missing data is never bought, and never sold on the missing data alone.
"""
from __future__ import annotations

import math

import pandas as pd

from .screen import score


def target_weight(n: int, policy: dict) -> float:
    if n <= 0:
        return 0.0
    return min((1 - policy["cash_buffer"]) / n, policy["max_weight"])


def review(d, ledger, rows: list[dict], policy: dict, overrides: dict, analyst, initial: bool = False) -> dict:
    d = pd.Timestamp(d)
    R, E = policy["rebalance"], policy["exit"]
    by = {r["ticker"]: r for r in rows}
    held = dict(ledger.positions)
    year = str(d.year)
    used = int(ledger.meta.get("rebalances", {}).get(year, 0))
    budget_left = initial or used < R["max_rebalances_per_year"]
    veto = set(overrides.get("veto", []))
    log = {"date": d.strftime("%Y-%m-%d"), "initial": initial, "holdings": [], "candidates": [],
           "skipped": [], "orders": [], "memos": {}, "budget": {"used_before": used,
           "max": R["max_rebalances_per_year"], "available": budget_left}}

    # scores for eligible names and for current holdings (to compare swaps like for like)
    for r in rows:
        r["held"] = r["ticker"] in held
    score([r for r in rows if r["eligible"] or (r["held"] and r.get("pe") and r.get("pe_5y_median")
                                               and r.get("pe_52w_avg") and r.get("roe") is not None)])

    def days_held(t):
        return (d - pd.Timestamp(held[t]["entry_date"])).days

    # ------------------------------------------------------------ 1. holdings: forced exits
    forced, full = {}, []
    for t in overrides.get("sell", []):
        if t in held:
            forced[t] = "PM instruction (overrides.json)"
    for t, p in held.items():
        r = by.get(t)
        status = {"ticker": t, "days_held": days_held(t), "strikes_before": int(p.get("strikes", 0))}
        if r is None or not r.get("quality_assessed"):
            status["quality"] = "not assessed (data missing): no strike, no trade"
        elif not r["quality_ok"]:
            p["strikes"] = int(p.get("strikes", 0)) + 1
            why = "; ".join(r["reasons"]["quality"] + r["reasons"]["balance_sheet"])
            status["quality"] = f"FAIL ({why}), strike {p['strikes']} of {E['quality_strikes_to_sell']}"
            if p["strikes"] >= E["quality_strikes_to_sell"] and t not in forced:
                forced[t] = f"quality failed {p['strikes']} reviews in a row: {why}"
        else:
            p["strikes"] = 0
            status["quality"] = "pass"
        if r is not None and r.get("pe_5y_pct") is not None and r["pe_5y_pct"] >= E["pe_5y_percentile_full"]:
            status["valuation"] = f"P/E at the {r['pe_5y_pct']:.0%} point of its 5-year range: thesis played out"
            if t not in forced:
                full.append(t)
        elif r is not None and r.get("pe"):
            status["valuation"] = f"P/E {r['pe']:.1f}" + (f" vs 5-year median {r['pe_5y_median']:.1f}"
                                                         if r.get("pe_5y_median") else "")
        status["score"] = r.get("score") if r else None
        log["holdings"].append(status)

    # ------------------------------------------------------------ 2. candidates
    max_n = policy["max_holdings"]
    per_sector = max(1, math.floor(policy["sector_cap"] * max_n + 1e-9))
    cands = sorted([r for r in rows if r["eligible"] and r["ticker"] not in held and r["ticker"] not in veto],
                   key=lambda r: -r["score"])
    log["candidates"] = [{"ticker": r["ticker"], "sector": r["sector"], "score": r["score"], "pe": r["pe"],
                          "pe_52w_avg": r["pe_52w_avg"], "pe_5y_median": r["pe_5y_median"],
                          "forward_pe": r.get("forward_pe"), "eps_revision_90d": r.get("eps_revision_90d")}
                         for r in cands[:20]]
    keep = [t for t in held if t not in forced]
    sector_count: dict = {}
    for t in keep:
        sector_count[held[t]["sector"]] = sector_count.get(held[t]["sector"], 0) + 1

    def take(n_slots: int, why: str) -> list[tuple[str, str]]:
        picked = []
        while cands and len(picked) < n_slots:
            r = cands.pop(0)
            if sector_count.get(r["sector"], 0) >= per_sector:
                log["skipped"].append({"ticker": r["ticker"], "why": f"sector cap ({r['sector']})"})
                continue
            if overrides.get("freeze_buys"):
                log["skipped"].append({"ticker": r["ticker"], "why": "buys frozen by the PM"})
                continue
            rev = r.get("eps_revision_90d")
            cut = policy.get("estimates", {}).get("max_cut_90d")
            if rev is not None and cut is not None and rev < cut:
                log["skipped"].append({"ticker": r["ticker"], "why": f"analysts cut this year's EPS estimate "
                                       f"{rev:.0%} in 90 days ({r.get('estimates_source', 'consensus')}): "
                                       f"likely a value trap"})
                continue
            pledge, cap = r.get("promoter_pledge_pct"), policy.get("max_promoter_pledge")
            if pledge is not None and cap is not None and float(pledge) > cap:
                log["skipped"].append({"ticker": r["ticker"], "why": f"{float(pledge):.0%} of promoter holding is "
                                       f"pledged (limit {cap:.0%}): forced selling risk"})
                continue
            ch = analyst.challenge(r)
            if any(c["action"] == "escalate" for c in ch):
                log["skipped"].append({"ticker": r["ticker"], "why": "analyst escalated: " +
                                       "; ".join(c["issue"] for c in ch if c["action"] == "escalate")})
                continue
            memo = analyst.memo(r)
            memo["challenges"] = ch
            log["memos"][r["ticker"]] = memo
            sector_count[r["sector"]] = sector_count.get(r["sector"], 0) + 1
            picked.append((r["ticker"], why))
        return picked

    sells = {t: ("forced", why) for t, why in forced.items()}
    buys: list[tuple[str, str]] = []
    if R.get("replace_forced_sales_without_using_budget", True) and forced:
        buys += take(len(forced), "replaces a forced sale")

    discretionary = []
    if budget_left:
        for t in full:
            if days_held(t) >= R["min_holding_days_for_discretionary_sale"]:
                sells[t] = ("discretionary", "valuation full: P/E near the top of its 5-year range")
                keep.remove(t)
                sector_count[held[t]["sector"]] -= 1
                discretionary.append(f"sell {t} (valuation full)")
            else:
                log["skipped"].append({"ticker": t, "why": f"valuation full, but held {days_held(t)} days "
                                                           f"(< {R['min_holding_days_for_discretionary_sale']}): kept"})
        empty = max_n - len(keep) - len(buys)
        if empty > 0:
            new = take(empty, "fills an empty slot")
            buys += new
            discretionary += [f"buy {t} (empty slot)" for t, _ in new]
        # swaps: best remaining candidate vs weakest holding old enough to sell
        swaps = 0
        weak = sorted([t for t in keep if by.get(t, {}).get("score") is not None
                       and days_held(t) >= R["min_holding_days_for_discretionary_sale"]],
                      key=lambda t: by[t]["score"])
        while weak and cands and swaps < R["max_swaps_per_review"]:
            t = weak[0]
            best = next((c for c in cands if sector_count.get(c["sector"], 0) - (c["sector"] == held[t]["sector"]) < per_sector), None)
            if best is None or best["score"] - by[t]["score"] < R["swap_hurdle"]:
                break
            weak.pop(0)
            keep.remove(t)
            sector_count[held[t]["sector"]] -= 1
            got = take(1, f"swap for {t}")
            if not got:
                keep.append(t)
                sector_count[held[t]["sector"]] += 1
                continue
            sells[t] = ("discretionary", f"swapped for {got[0][0]} (score {by[t]['score']:.2f} vs "
                                         f"{by[got[0][0]]['score']:.2f}, hurdle {R['swap_hurdle']})")
            buys += got
            swaps += 1
            discretionary.append(f"swap {t} -> {got[0][0]}")

    # ------------------------------------------------------------ 3. weights and orders
    nav = ledger.nav_value()
    final = keep + [t for t, _ in buys]
    tw = target_weight(len(final), policy)
    w = ledger.weights()
    min_trade = policy["min_trade_pct"]
    orders = []
    for t, (kind, why) in sells.items():
        orders.append({"ticker": t, "action": "SELL", "value": held[t]["market_value"], "kind": kind, "reason": why})
    resized = []
    if budget_left:
        for t in keep:
            drift = (w[t] - tw) / tw if tw else 0
            if abs(drift) > R["drift_band"] and abs(w[t] - tw) >= min_trade:
                act = "SELL" if drift > 0 else "BUY"
                orders.append({"ticker": t, "action": act, "value": abs(w[t] - tw) * nav, "kind": "discretionary",
                               "reason": f"weight {w[t]:.1%} drifted {drift:+.0%} from target {tw:.1%}"})
                resized.append(f"resize {t}")
    discretionary += resized
    for t, why in buys:
        orders.append({"ticker": t, "action": "BUY", "value": tw * nav,
                       "kind": "forced" if why.startswith("replaces") else "discretionary", "reason": why})
    orders = [o for o in orders if o["action"] == "SELL" and o["ticker"] in sells or o["value"] >= min_trade * nav]

    used_now = bool(discretionary) and not initial
    if used_now:
        ledger.meta.setdefault("rebalances", {})[year] = used + 1
    log["orders"] = orders
    log["budget"]["used_by_this_review"] = used_now
    if not orders:
        log["outcome"] = "no trade needed" if budget_left else \
            "no forced trades; discretionary changes wait (rebalance budget for the year is used)"
    else:
        log["outcome"] = (f"{len(orders)} orders: " + ", ".join(sorted({o['kind'] for o in orders})))
    log["target_weight"] = tw
    log["analyst"] = getattr(analyst, "name", "template")
    log["analyst_log"] = list(getattr(analyst, "log", []))
    return log


def execute(d, ledger, log: dict, close: pd.DataFrame, policy: dict, sectors: dict) -> None:
    """Fill the orders at the close of day d: sells first, then buys from the cash raised."""
    d = pd.Timestamp(d)
    bps = policy["costs"]["bps_per_side"]
    for o in [o for o in log["orders"] if o["action"] == "SELL"]:
        t = o["ticker"]
        if t in ledger.positions:
            px = float(close.at[d, t]) if t in close and pd.notna(close.at[d, t]) else float(ledger.positions[t]["last_price"])
            ledger.sell(d, t, o["value"], px, bps, o["reason"])
    buys = [o for o in log["orders"] if o["action"] == "BUY"]
    spendable = (ledger.cash - policy["cash_buffer"] * ledger.nav_value()) / (1 + bps / 1e4)  # costs come out of cash too
    want = sum(o["value"] for o in buys)
    scale = min(1.0, spendable / want) if want > 0 else 0
    for o in buys:
        t = o["ticker"]
        if t not in close or pd.isna(close.at[d, t]):
            o["filled"] = False
            continue
        ledger.buy(d, t, sectors.get(t, ""), o["value"] * scale, float(close.at[d, t]), bps, o["reason"])
        o["filled"] = True
    if scale < 1:
        log["note"] = f"buys scaled to {scale:.0%} of target: not enough cash above the buffer"
