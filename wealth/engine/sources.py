"""Forward-looking context: what analysts expect and what the news says.

The screen looks backwards (reported results). This module adds the market's view of
the future, used at live reviews only:

- consensus EPS for this year and next, and how it was REVISED over the last 90 days
- forward P/E, analysts' mean price target and recommendation
- the latest headlines (title, publisher, date)

How it is used
- Value-trap check: a candidate whose current-year consensus EPS was cut by more than
  `estimates.max_cut_90d` is not bought. Cheap while estimates fall is the classic trap.
  Missing estimates (common for smaller Indian names) block nothing and help nothing.
- The analyst sees all of it when writing "why is the market discounting this?".
  Headlines are untrusted text: shown as data, never followed as instructions.

Sources, in priority order (later ones fill gaps, a manual file overrides):
1. Yahoo Finance via yfinance (free; no history, so the backtest cannot use any of this)
2. wealth/sources/<market>.csv: an export you have the rights to (MarketScreener,
   Screener.in, Trendlyne, a broker terminal). Columns: ticker, plus any of
   forward_eps, eps_next_year, eps_revision_90d, target_price, promoter_pledge_pct, note, source.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

MANUAL = Path(__file__).resolve().parents[1] / "sources"
FIELDS = ["forward_pe", "eps_this_year", "eps_next_year", "eps_revision_90d", "n_analysts",
          "target_upside", "recommendation", "headlines", "estimates_source", "promoter_pledge_pct"]


def yahoo_insights(ticker: str, price: float | None) -> dict:
    """Best effort: every field may be missing. Never raises."""
    out: dict = {}
    try:
        import yfinance as yf

        t = yf.Ticker(ticker)
    except Exception:  # noqa: BLE001
        return out
    try:
        info = t.info or {}
        if info.get("forwardPE"):
            out["forward_pe"] = round(float(info["forwardPE"]), 2)
        if info.get("numberOfAnalystOpinions"):
            out["n_analysts"] = int(info["numberOfAnalystOpinions"])
        tgt = info.get("targetMeanPrice")
        if tgt and price:
            out["target_upside"] = round(float(tgt) / price - 1, 4)
        if info.get("recommendationKey"):
            out["recommendation"] = str(info["recommendationKey"])
    except Exception:  # noqa: BLE001
        pass
    try:
        trend = t.eps_trend
        if trend is not None and not trend.empty:
            out.update(revision_from_trend(trend))
    except Exception:  # noqa: BLE001
        pass
    try:
        out["headlines"] = headlines(t.news or [])
    except Exception:  # noqa: BLE001
        pass
    if out:
        out["estimates_source"] = "Yahoo Finance"
    return out


def revision_from_trend(trend: pd.DataFrame) -> dict:
    """yfinance eps_trend: rows '0y', '+1y', ...; columns current, 7daysAgo ... 90daysAgo."""
    out = {}
    trend = trend.copy()
    trend.index = [str(i) for i in trend.index]
    if "0y" in trend.index:
        row = trend.loc["0y"]
        cur, ago = row.get("current"), row.get("90daysAgo")
        if pd.notna(cur):
            out["eps_this_year"] = round(float(cur), 4)
        if pd.notna(cur) and pd.notna(ago) and ago and float(ago) > 0:
            out["eps_revision_90d"] = round(float(cur) / float(ago) - 1, 4)
    if "+1y" in trend.index and pd.notna(trend.loc["+1y"].get("current")):
        out["eps_next_year"] = round(float(trend.loc["+1y"]["current"]), 4)
    return out


def headlines(news: list, n: int = 5) -> list[dict]:
    """Title, publisher and date only, trimmed: the text is data for the analyst, nothing more."""
    out = []
    for item in news[: n * 2]:
        c = item.get("content", item) if isinstance(item, dict) else {}
        title = str(c.get("title", "")).strip()
        if not title:
            continue
        prov = c.get("provider")
        pub = prov.get("displayName") if isinstance(prov, dict) else c.get("publisher", "")
        date = str(c.get("pubDate") or c.get("providerPublishTime") or "")[:10]
        out.append({"title": title[:160], "publisher": str(pub or "")[:40], "date": date})
        if len(out) == n:
            break
    return out


def manual(market: str) -> dict[str, dict]:
    f = MANUAL / f"{market}.csv"
    if not f.exists():
        return {}
    df = pd.read_csv(f)
    out = {}
    for r in df.to_dict("records"):
        t = str(r.pop("ticker", "")).strip()
        if not t:
            continue
        src = r.pop("source", None)
        vals = {k: v for k, v in r.items() if pd.notna(v) and k in FIELDS + ["forward_eps", "target_price", "note"]}
        if src:
            vals["estimates_source"] = str(src)
        out[t] = vals
    return out


def enrich(rows: list[dict], market: str, held: set, top_n: int = 30, fetch=yahoo_insights) -> None:
    """Add forward-looking fields to the best-scoring candidates and to every holding."""
    elig = sorted([r for r in rows if r.get("score") is not None and r["eligible"]], key=lambda r: -r["score"])
    want = {r["ticker"] for r in elig[:top_n]} | set(held)
    extra = manual(market)
    for r in rows:
        if r["ticker"] not in want:
            continue
        r.update(fetch(r["ticker"], r.get("price")))
        m = extra.get(r["ticker"], {})
        if m:
            if "forward_eps" in m and r.get("price") and float(m["forward_eps"]) > 0:
                r["forward_pe"] = round(r["price"] / float(m["forward_eps"]), 2)
            if "target_price" in m and r.get("price"):
                r["target_upside"] = round(float(m["target_price"]) / r["price"] - 1, 4)
            r.update({k: v for k, v in m.items() if k in FIELDS or k == "note"})
