"""Point-in-time index membership: who was actually in the index on each review date.

Screening today's index list over past dates is survivorship bias: the companies that fell out
(often because they did badly) are missing, and those that joined late (often after doing well)
are present too early. The backtest therefore screens, on each date, only the companies that
were members on that date (wealth/universe/<market>_membership.csv, built by tools/).

Former members also need a sector and, in the US, an SEC CIK. resolve_meta() looks them up once
(SEC company tickers file, Yahoo's sector) and caches them in wealth/universe/<market>_meta.csv.

What it cannot fix: companies that were taken over or went bankrupt have no price history on
Yahoo, so they cannot be traded in the backtest. coverage() reports how many members, on each
date, the backtest could actually see.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1] / "universe"

# Yahoo sector names -> GICS names used in the current lists
GICS = {"Technology": "Information Technology", "Financial Services": "Financials", "Healthcare": "Health Care",
        "Consumer Cyclical": "Consumer Discretionary", "Consumer Defensive": "Consumer Staples",
        "Basic Materials": "Materials", "Communication Services": "Communication Services", "Energy": "Energy",
        "Industrials": "Industrials", "Utilities": "Utilities", "Real Estate": "Real Estate"}


def load(market: str) -> pd.DataFrame | None:
    f = ROOT / f"{market}_membership.csv"
    if not f.exists():
        return None
    m = pd.read_csv(f, parse_dates=["start", "end"])
    return m


def members(m: pd.DataFrame, d) -> set[str]:
    d = pd.Timestamp(d)
    return set(m[(m["start"] <= d) & (m["end"].isna() | (m["end"] > d))]["ticker"])


def ever(m: pd.DataFrame, start, end) -> set[str]:
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    return set(m[(m["start"] <= end) & (m["end"].isna() | (m["end"] > start))]["ticker"])


def resolve_meta(market: str, tickers: list[str], known: pd.DataFrame) -> pd.DataFrame:
    """ticker, name, sector, cik for every ticker; current list first, then the cache, then lookups."""
    cache_f = ROOT / f"{market}_meta.csv"
    cache = pd.read_csv(cache_f, dtype={"cik": str}) if cache_f.exists() else pd.DataFrame(columns=["ticker", "name", "sector", "cik"])
    have = pd.concat([known[["ticker", "name", "sector", "cik"]], cache], ignore_index=True).drop_duplicates("ticker")
    missing = [t for t in tickers if t not in set(have["ticker"])]
    if missing:
        ciks = _sec_ciks() if market == "us" else {}
        new = []
        for t in missing:
            name, sector = t, "Unknown"
            try:
                import yfinance as yf

                info = yf.Ticker(t).info or {}
                name = info.get("shortName") or t
                sector = GICS.get(info.get("sector"), info.get("sector") or "Unknown")
            except Exception:  # noqa: BLE001
                pass
            new.append({"ticker": t, "name": name, "sector": sector, "cik": ciks.get(t.replace("-", "."), ciks.get(t, ""))})
        cache = pd.concat([cache, pd.DataFrame(new)], ignore_index=True).drop_duplicates("ticker", keep="last")
        cache.to_csv(cache_f, index=False)
        have = pd.concat([have, pd.DataFrame(new)], ignore_index=True).drop_duplicates("ticker")
    return have[have["ticker"].isin(tickers)].reset_index(drop=True)


def _sec_ciks() -> dict:
    """Ticker -> CIK from the SEC's company tickers file (covers companies still filing)."""
    try:
        import os
        import requests

        ua = os.environ.get("SEC_USER_AGENT", "").strip() or "wealth-committee research"
        r = requests.get("https://www.sec.gov/files/company_tickers.json", headers={"User-Agent": ua}, timeout=60)
        r.raise_for_status()
        return {v["ticker"].upper(): str(v["cik_str"]) for v in r.json().values()}
    except Exception as exc:  # noqa: BLE001
        print(f"[membership] SEC ticker file unavailable ({type(exc).__name__})")
        return {}
