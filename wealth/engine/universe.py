"""Refresh the stock lists from their official or maintained sources (run in GitHub Actions).

India: Nifty 100 constituents from NSE Indices (niftyindices.com).
US:    S&P 500 constituents with SEC CIK numbers (github.com/datasets/s-and-p-500-companies).
If a download fails, the committed list stays as it is.
"""
from __future__ import annotations

import io
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1] / "universe"
NIFTY = "https://www.niftyindices.com/IndexConstituent/ind_nifty100list.csv"
SP500 = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"
UA = {"User-Agent": "Mozilla/5.0 (wealth-committee universe refresh)"}


def refresh_india() -> int:
    import requests

    r = requests.get(NIFTY, headers=UA, timeout=30)
    r.raise_for_status()
    df = pd.read_csv(io.StringIO(r.text))
    df.columns = [c.strip() for c in df.columns]
    out = pd.DataFrame({"ticker": df["Symbol"].str.strip() + ".NS", "name": df["Company Name"].str.strip(),
                        "sector": df["Industry"].str.strip(), "cik": ""})
    if len(out) < 90:
        raise ValueError(f"only {len(out)} names in the Nifty 100 file")
    out.sort_values("ticker").to_csv(ROOT / "india.csv", index=False)
    return len(out)


def refresh_us() -> int:
    import requests

    r = requests.get(SP500, timeout=30)
    r.raise_for_status()
    df = pd.read_csv(io.StringIO(r.text), dtype={"CIK": str})
    out = pd.DataFrame({"ticker": df["Symbol"].str.replace(".", "-", regex=False), "name": df["Security"],
                        "sector": df["GICS Sector"], "cik": df["CIK"]})
    if len(out) < 450:
        raise ValueError(f"only {len(out)} names in the S&P 500 file")
    out.sort_values("ticker").to_csv(ROOT / "us.csv", index=False)
    return len(out)


def refresh(market: str) -> str:
    try:
        n = refresh_india() if market == "india" else refresh_us()
        return f"{market}: {n} names"
    except Exception as exc:  # noqa: BLE001
        return f"{market}: refresh failed ({type(exc).__name__}: {str(exc)[:80]}), kept the committed list"
