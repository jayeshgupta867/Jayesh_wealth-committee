"""Screener.in exports -> the standard fundamentals table (India, 10+ years, consolidated).

Screener's "Export to Excel" file has a "Data Sheet" tab laid out in sections
(PROFIT & LOSS, Quarters, BALANCE SHEET, CASH FLOW, DERIVED), each starting with a
"Report Date" row. Figures are in Rs crore; they are converted to rupees here so they can sit
in one table with Yahoo's figures.

Derived fields
- EPS      = net profit / adjusted equity shares (Screener adjusts the share count for splits
             and bonus issues, so EPS is already on today's share basis)
- capex    = change in net block + change in capital work in progress + depreciation
- EBIT     = profit before tax + interest
- equity   = equity share capital + reserves;  debt = borrowings
Quarterly cash flow is not published in India, so quarters carry profit only; cash
conversion is measured on fiscal years, as everywhere else in the model.

Publication dates are estimated with the SEBI deadlines, exactly as for Yahoo data.
Files go in wealth/sources/screener/, named by NSE symbol (RELIANCE.xlsx) or left with
Screener's own file name: the company name inside the file is matched to the universe.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

CRORE = 1e7
SECTIONS = {"profit & loss": "pl", "quarters": "q", "balance sheet": "bs", "cash flow": "cf",
            "derived": "derived", "price": "price", "meta": "meta"}
FOLDER = Path(__file__).resolve().parents[1] / "sources" / "screener"


def read_sections(path: Path) -> tuple[dict, str]:
    raw = pd.read_excel(path, sheet_name="Data Sheet", header=None)
    sections: dict = {}
    current, dates, name = None, None, ""
    for _, row in raw.iterrows():
        label = str(row.iloc[0]).strip() if pd.notna(row.iloc[0]) else ""
        low = label.lower().rstrip(":")
        if low == "company name" and pd.notna(row.iloc[1]):
            name = str(row.iloc[1]).strip()
            continue
        if low in SECTIONS:
            # a section without its own "Report Date" row (DERIVED) uses the dates above it
            current = SECTIONS[low]
            sections.setdefault(current, {})
            continue
        if current is None or not label:
            continue
        if low == "report date":
            dates = [pd.to_datetime(v, errors="coerce") for v in row.iloc[1:]]
            continue
        if dates is None:
            continue
        vals = pd.to_numeric(row.iloc[1:1 + len(dates)], errors="coerce").values
        s = pd.Series(vals, index=pd.DatetimeIndex(dates[:len(vals)]))
        s = s[s.index.notna()].astype(float)
        sections[current][low] = s
    return sections, name


def _get(sec: dict, *names) -> pd.Series:
    for n in names:
        for k, v in sec.items():
            if k == n or k.startswith(n):
                return v
    return pd.Series(dtype=float, index=pd.DatetimeIndex([]))


def screener_table(path: Path, lag_q: int = 45, lag_a: int = 60) -> pd.DataFrame:
    from .fundamentals import tidy

    sec, _ = read_sections(path)
    pl, bs, cf, dv, q = (sec.get(k, {}) for k in ("pl", "bs", "cf", "derived", "q"))
    shares = _get(dv, "adjusted equity shares")              # crore shares
    rows = []
    if pl:
        ni, pbt, intr, dep = (_get(pl, "net profit"), _get(pl, "profit before tax"),
                              _get(pl, "interest"), _get(pl, "depreciation"))
        eq = _get(bs, "equity share capital").add(_get(bs, "reserves"), fill_value=0)
        debt = _get(bs, "borrowings")
        block = _get(bs, "net block").add(_get(bs, "capital work in progress"), fill_value=0)
        capex = (block.diff() + dep.reindex(block.index)).clip(lower=0)
        cfo = _get(cf, "cash from operating activity")
        for d in ni.index:
            sh = shares.get(d)
            rows.append({"period_end": d, "available": d + pd.Timedelta(days=lag_a), "freq": "A",
                         "eps": ni[d] / sh if sh and sh > 0 else np.nan, "net_income": ni[d] * CRORE,
                         "cfo": cfo.get(d, np.nan) * CRORE, "capex": capex.get(d, np.nan) * CRORE,
                         "interest": intr.get(d, np.nan) * CRORE,
                         "ebit": (pbt.get(d, np.nan) + intr.get(d, 0)) * CRORE,
                         "equity": eq.get(d, np.nan) * CRORE, "debt": debt.get(d, np.nan) * CRORE})
    if q:
        ni, pbt, intr = _get(q, "net profit"), _get(q, "profit before tax"), _get(q, "interest")
        for d in ni.index:
            # share count of the fiscal year the quarter falls in (the next report date on or after it)
            later = shares[shares.index >= d]
            sh = later.iloc[0] if len(later) else (shares.iloc[-1] if len(shares) else np.nan)
            rows.append({"period_end": d, "available": d + pd.Timedelta(days=lag_q), "freq": "Q",
                         "eps": ni[d] / sh if pd.notna(sh) and sh > 0 else np.nan, "net_income": ni[d] * CRORE,
                         "interest": intr.get(d, np.nan) * CRORE,
                         "ebit": (pbt.get(d, np.nan) + intr.get(d, 0)) * CRORE})
    return tidy(pd.DataFrame(rows)) if rows else tidy(None)


def _norm(s: str) -> str:
    s = re.sub(r"\b(ltd|limited|the|india|industries|inds?)\b\.?", "", str(s).lower())
    return re.sub(r"[^a-z0-9]", "", s)


def index_files(universe: pd.DataFrame, folder: Path = FOLDER) -> dict[str, Path]:
    """ticker -> export file, by NSE symbol in the file name or by the company name inside it."""
    if not folder.exists():
        return {}
    files = sorted(folder.glob("*.xls*"))
    out = {}
    by_symbol = {f.stem.upper(): f for f in files}
    names = {_norm(n)[:10]: t for t, n in zip(universe["ticker"], universe["name"])}
    for t in universe["ticker"]:
        f = by_symbol.get(t.replace(".NS", "").upper())
        if f:
            out[t] = f
    for f in files:
        if f in out.values():
            continue
        try:
            _, name = read_sections(f)
        except Exception:  # noqa: BLE001
            continue
        t = names.get(_norm(name)[:10])
        if t and t not in out:
            out[t] = f
    return out


def merge(primary: pd.DataFrame, extra: pd.DataFrame) -> pd.DataFrame:
    """Screener history first; Yahoo adds only periods Screener does not have (the newest)."""
    from .fundamentals import tidy

    if primary is None or primary.empty:
        return tidy(extra)
    if extra is None or extra.empty:
        return tidy(primary)
    have = set(zip(primary["freq"], primary["period_end"]))
    add = extra[[(f, p) not in have for f, p in zip(extra["freq"], extra["period_end"])]]
    return tidy(pd.concat([primary, add], ignore_index=True))
