"""Build wealth/universe/us_membership.csv: who was in the S&P 500, and when.

Source: github.com/fja05680/sp500 (MIT licence), "sp500_ticker_start_end.csv", a ticker-level
record of S&P 500 membership since 1996 derived from historical component lists.

Ticker changes: the source records a rename as one ticker leaving and another joining on the
same day (FB out, META in, 9 June 2022). Yahoo keeps the price history only under the new
symbol, so a renamed company's earlier membership is moved onto its current ticker. Only plain
renames of the same legal company are mapped; mergers that created a new entity are not.

Run:  python tools/build_us_membership.py
"""
import pandas as pd
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "tools" / "fja05680_sp500_ticker_start_end.csv"
OUT = ROOT / "wealth" / "universe" / "us_membership.csv"
SINCE = "2008-01-01"

# old ticker -> new ticker, same company (each checked against the date it changed)
RENAMES = {
    "BHGE": "BKR", "TMK": "GL", "JEC": "J", "HRS": "LHX", "SYMC": "NLOK", "NLOK": "GEN",
    "HCP": "PEAK", "PEAK": "DOC", "CBS": "VIAC", "VIAC": "PARA", "BBT": "TFC", "UTX": "RTX",
    "ARNC": "HWM", "DWDP": "DD", "CTL": "LUMN", "LB": "BBWI", "COG": "CTRA", "WLTW": "WTW",
    "BLL": "BALL", "FB": "META", "ANTM": "ELV", "PKI": "RVTY", "FI": "FISV",
    "RE": "EG", "ABC": "COR", "CDAY": "DAY", "FLT": "CPAY", "BK": "BNY", "DISCA": "WBD",
    "MMC": "MRSH", "SATS": "ECHO",
}
# Fiserv traded as FISV, then FI (2023), then FISV again (Nov 2025): both map to today's FISV.


def final(t: str, seen=None) -> str:
    """Follow a chain of renames (SYMC -> NLOK -> GEN)."""
    seen = seen or set()
    if t not in RENAMES or t in seen:
        return t
    seen.add(t)
    return final(RENAMES[t], seen)


def main():
    d = pd.read_csv(SRC, parse_dates=["start_date", "end_date"])
    d = d[d["end_date"].isna() | (d["end_date"] > SINCE)].copy()
    d["ticker"] = d["ticker"].map(final)
    d["ticker"] = d["ticker"].str.replace(".", "-", regex=False)     # Yahoo spelling: BRK-B
    # merge back-to-back intervals of the same (renamed) company
    rows = []
    for t, g in d.sort_values("start_date").groupby("ticker"):
        cur = None
        for _, r in g.iterrows():
            if cur and (pd.isna(cur["end"]) or r["start_date"] <= cur["end"] + pd.Timedelta(days=7)):
                cur["end"] = pd.NaT if pd.isna(r["end_date"]) or pd.isna(cur["end"]) else max(cur["end"], r["end_date"])
            else:
                if cur:
                    rows.append(cur)
                cur = {"ticker": t, "start": r["start_date"], "end": r["end_date"]}
        rows.append(cur)
    out = pd.DataFrame(rows).sort_values(["ticker", "start"])
    out["start"] = out["start"].dt.strftime("%Y-%m-%d")
    out["end"] = pd.to_datetime(out["end"]).dt.strftime("%Y-%m-%d").fillna("")
    out.to_csv(OUT, index=False)
    print(f"{len(out)} membership spells, {out.ticker.nunique()} companies since {SINCE} -> {OUT}")


if __name__ == "__main__":
    main()
