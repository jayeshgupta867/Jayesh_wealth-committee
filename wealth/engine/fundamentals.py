"""Fundamentals in one point-in-time format, whatever the source.

Every provider returns a table with one row per reported period:

    period_end  available  freq  eps  net_income  cfo  capex  equity  debt  interest  ebit

- freq is "Q" (a three-month period) or "A" (a fiscal year).
- Flows (eps, net_income, cfo, capex, interest, ebit) cover that period only; capex is positive.
- Balance-sheet items (equity, debt) are as of period_end.
- available is the first date the market could have known the numbers. Every calculation
  "as of" a date only uses rows with available <= that date, so the backtest never sees a
  number before it was published.

Sources
- US: SEC EDGAR company facts (XBRL). The filing date is exact and the first filed value is used,
  so later restatements never leak into the past.
- India: Yahoo Finance. Yahoo gives period ends only, so the date is estimated with the SEBI
  deadline (45 days after a quarter, 60 after a year): a conservative, late estimate.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd

COLS = ["period_end", "available", "freq", "eps", "net_income", "cfo", "capex",
        "equity", "debt", "interest", "ebit"]
FLOWS = ["eps", "net_income", "cfo", "capex", "interest", "ebit"]
STOCKS = ["equity", "debt"]


def empty() -> pd.DataFrame:
    return pd.DataFrame(columns=COLS)


def tidy(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return empty()
    df = df.copy()
    for c in COLS:
        if c not in df:
            df[c] = np.nan
    df["period_end"] = pd.to_datetime(df["period_end"]).dt.normalize()
    df["available"] = pd.to_datetime(df["available"]).dt.normalize()
    for c in FLOWS + STOCKS:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df[COLS].sort_values(["freq", "period_end"]).reset_index(drop=True)


# =============================================================== SEC EDGAR (US)

TAGS = {
    "eps": (["EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted", "EarningsPerShareBasic"], "USD/shares"),
    "net_income": (["NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"], "USD"),
    "cfo": (["NetCashProvidedByUsedInOperatingActivities",
             "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"], "USD"),
    "capex": (["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"], "USD"),
    "interest": (["InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt"], "USD"),
    "ebit": (["OperatingIncomeLoss"], "USD"),
    "equity": (["StockholdersEquity",
                "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"], "USD"),
}
# Debt is a sum of parts; companies tag it in different ways.
DEBT_TOTAL = ["LongTermDebt", "DebtLongtermAndShorttermCombinedAmount"]
DEBT_PARTS = ["LongTermDebtNoncurrent", "LongTermDebtCurrent", "ShortTermBorrowings", "CommercialPaper"]


def _entries(facts: dict, tags: list[str], unit: str) -> list[pd.DataFrame]:
    gaap = facts.get("facts", {}).get("us-gaap", {})
    out = []
    for tag in tags:
        units = gaap.get(tag, {}).get("units", {})
        rows = units.get(unit)
        if not rows:
            continue
        df = pd.DataFrame(rows)
        if df.empty or "end" not in df or "filed" not in df:
            continue
        df = df[df["form"].astype(str).str.startswith(("10-Q", "10-K", "20-F", "40-F"))] if "form" in df else df
        if df.empty:
            continue
        df["end"] = pd.to_datetime(df["end"])
        df["filed"] = pd.to_datetime(df["filed"])
        df["start"] = pd.to_datetime(df["start"]) if "start" in df else pd.NaT
        out.append(df[["start", "end", "val", "filed"]])
    return out


def _first_filed(df: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """Point in time: keep the value as first reported, not later restatements."""
    return df.sort_values("filed").drop_duplicates(keys, keep="first")


def _flow_periods(df: pd.DataFrame) -> tuple[dict, dict]:
    """Quarterly and annual values of one flow, from 3-month and year-to-date entries.

    Cash-flow statements in 10-Qs are year-to-date only, so a quarter is often the
    difference of two YTD figures (9M - 6M), and Q4 is the year minus the first nine months.
    Returns {end: (value, available)} for quarters and for fiscal years.
    """
    df = df.dropna(subset=["start"]).copy()
    if df.empty:
        return {}, {}
    df["days"] = (df["end"] - df["start"]).dt.days
    df = _first_filed(df, ["start", "end"])
    q, a = {}, {}
    for _, r in df[df["days"].between(80, 100)].iterrows():
        q[r["end"]] = (r["val"], r["filed"])
    for _, r in df[df["days"].between(350, 380)].iterrows():
        a[r["end"]] = (r["val"], r["filed"])
    # year-to-date chains that share a start date: 3M, 6M, 9M, 12M
    for start, grp in df[df["days"].between(80, 380)].groupby("start"):
        grp = grp.sort_values("end")
        prev = None
        for _, r in grp.iterrows():
            if prev is not None and r["end"] not in q:
                gap = (r["end"] - prev["end"]).days
                if 80 <= gap <= 100:
                    q[r["end"]] = (r["val"] - prev["val"], max(r["filed"], prev["filed"]))
            prev = r
    # Q4 from the year minus three reported quarters
    for end, (val, filed) in a.items():
        if end in q:
            continue
        inside = sorted(e for e in q if end - pd.Timedelta(days=300) <= e < end - pd.Timedelta(days=60))
        if len(inside) == 3:
            q[end] = (val - sum(q[e][0] for e in inside), max([filed] + [q[e][1] for e in inside]))
    return q, a


def _stock_points(df: pd.DataFrame) -> dict:
    df = df[df["start"].isna()] if "start" in df else df
    df = _first_filed(df, ["end"])
    return {r["end"]: (r["val"], r["filed"]) for _, r in df.iterrows()}


def edgar_table(facts: dict) -> pd.DataFrame:
    """Company facts JSON (from SEC) -> standard point-in-time table."""
    q_rows: dict = {}
    a_rows: dict = {}

    def put(rows, end, field, val, filed):
        r = rows.setdefault(end, {"period_end": end, "available": filed})
        r[field] = val
        r["available"] = max(r["available"], filed)

    for field, (tags, unit) in TAGS.items():
        frames = _entries(facts, tags, unit)
        if not frames:
            continue
        if field in STOCKS:
            # the first tag with data wins for each date
            points = {}
            for f in reversed(frames):
                points.update(_stock_points(f))
            for end, (v, filed) in points.items():
                put(q_rows, end, field, v, filed)
                put(a_rows, end, field, v, filed)
            continue
        q, a = {}, {}
        for f in reversed(frames):
            fq, fa = _flow_periods(f)
            q.update(fq)
            a.update(fa)
        for end, (v, filed) in q.items():
            put(q_rows, end, field, v, filed)
        for end, (v, filed) in a.items():
            put(a_rows, end, field, v, filed)

    debt = _debt_points(facts)
    for rows in (q_rows, a_rows):
        for end, r in rows.items():
            if end in debt:
                r["debt"] = debt[end][0]
    # balance-sheet dates that are not period ends are dropped below (no eps)
    q = pd.DataFrame(q_rows.values()).assign(freq="Q") if q_rows else empty()
    a = pd.DataFrame(a_rows.values()).assign(freq="A") if a_rows else empty()
    out = tidy(pd.concat([q, a], ignore_index=True))
    out = out[out["eps"].notna() | out["net_income"].notna()]
    if debt == {} and not out.empty:
        out["debt"] = 0.0   # never reported any borrowing: treated as debt-free (flagged in metrics)
        out.attrs["debt_free_assumed"] = True
    return out.reset_index(drop=True)


def _debt_points(facts: dict) -> dict:
    total = {}
    for f in reversed(_entries(facts, DEBT_TOTAL, "USD")):
        total.update(_stock_points(f))
    parts: dict = {}
    for tag in DEBT_PARTS:
        for f in _entries(facts, [tag], "USD"):
            for end, (v, filed) in _stock_points(f).items():
                cur = parts.get(end, {})
                cur[tag] = (v, filed)
                parts[end] = cur
    out = {}
    for end, p in parts.items():
        lt = p.get("LongTermDebtNoncurrent", (0, None))[0] + p.get("LongTermDebtCurrent", (0, None))[0]
        st = p.get("ShortTermBorrowings", (0, None))[0] + p.get("CommercialPaper", (0, None))[0]
        out[end] = (lt + st, max(x[1] for x in p.values()))
    for end, (v, filed) in total.items():
        st = 0.0
        if end in parts:
            st = parts[end].get("ShortTermBorrowings", (0, None))[0] + parts[end].get("CommercialPaper", (0, None))[0]
        out[end] = (v + st, filed)
    return out


class EdgarProvider:
    """Downloads SEC company facts; caches the standard table as CSV (small) per company."""
    URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"

    def __init__(self, cache_dir: Path, max_age_days: int = 20):
        self.cache = Path(cache_dir)
        self.cache.mkdir(parents=True, exist_ok=True)
        self.max_age = max_age_days
        ua = os.environ.get("SEC_USER_AGENT", "").strip()
        self.headers = {"User-Agent": ua or "wealth-committee research jayeshgupta867@users.noreply.github.com"}

    def get(self, ticker: str, cik: str | int | None, refresh: bool = True) -> pd.DataFrame:
        f = self.cache / f"{ticker}.csv"
        fresh = f.exists() and (time.time() - f.stat().st_mtime) < self.max_age * 86400
        if f.exists() and (fresh or not refresh):
            return tidy(pd.read_csv(f))
        if not cik or str(cik) in ("", "nan"):
            return empty()
        import requests

        try:
            r = requests.get(self.URL.format(cik=int(float(cik))), headers=self.headers, timeout=60)
            time.sleep(0.12)  # SEC asks for at most 10 requests per second
            r.raise_for_status()
            table = edgar_table(r.json())
        except Exception as exc:  # noqa: BLE001
            code = getattr(getattr(exc, "response", None), "status_code", "")
            print(f"[edgar] {ticker}: {type(exc).__name__} {code}".rstrip())
            return tidy(pd.read_csv(f)) if f.exists() else empty()
        table.to_csv(f, index=False)
        return table


# =============================================================== Yahoo (India)

YROWS = {
    "eps": ["Diluted EPS", "Basic EPS"],
    "net_income": ["Net Income Common Stockholders", "Net Income", "Net Income From Continuing Operation Net Minority Interest"],
    "ebit": ["EBIT", "Operating Income"],
    "interest": ["Interest Expense", "Interest Expense Non Operating"],
    "cfo": ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"],
    "capex": ["Capital Expenditure"],
    "equity": ["Stockholders Equity", "Common Stock Equity"],
    "debt": ["Total Debt"],
}


def _yrow(frames: list[pd.DataFrame], names: list[str]) -> pd.Series:
    for df in frames:
        if df is None or df.empty:
            continue
        for n in names:
            if n in df.index:
                return pd.to_numeric(df.loc[n], errors="coerce")
    return pd.Series(dtype=float)


def yahoo_table(statements: dict, lag_q: int, lag_a: int) -> pd.DataFrame:
    """statements: {"q_inc", "q_cf", "q_bs", "a_inc", "a_cf", "a_bs"} -> yfinance DataFrames
    (rows = line items, columns = period ends)."""
    out = []
    for freq, lag, keys in (("Q", lag_q, ("q_inc", "q_cf", "q_bs")), ("A", lag_a, ("a_inc", "a_cf", "a_bs"))):
        frames = [statements.get(k) for k in keys]
        cols = {}
        for field, names in YROWS.items():
            s = _yrow(frames, names)
            if field == "capex":
                s = s.abs()
            cols[field] = s
        df = pd.DataFrame(cols)
        if df.empty:
            continue
        df.index = pd.to_datetime(df.index)
        df = df[df["eps"].notna() | df["net_income"].notna()]
        df["period_end"] = df.index
        df["available"] = df.index + pd.Timedelta(days=lag)
        df["freq"] = freq
        out.append(df.reset_index(drop=True))
    return tidy(pd.concat(out, ignore_index=True)) if out else empty()


class YahooProvider:
    def __init__(self, cache_dir: Path, lag_q: int = 45, lag_a: int = 60, max_age_days: int = 20):
        self.cache = Path(cache_dir)
        self.cache.mkdir(parents=True, exist_ok=True)
        self.lag_q, self.lag_a, self.max_age = lag_q, lag_a, max_age_days

    def get(self, ticker: str, cik=None, refresh: bool = True) -> pd.DataFrame:
        f = self.cache / f"{ticker}.csv"
        fresh = f.exists() and (time.time() - f.stat().st_mtime) < self.max_age * 86400
        if f.exists() and (fresh or not refresh):
            return tidy(pd.read_csv(f))
        try:
            import yfinance as yf

            t = yf.Ticker(ticker)
            st = {"q_inc": t.quarterly_income_stmt, "q_cf": t.quarterly_cashflow, "q_bs": t.quarterly_balance_sheet,
                  "a_inc": t.income_stmt, "a_cf": t.cashflow, "a_bs": t.balance_sheet}
            new = yahoo_table(st, self.lag_q, self.lag_a)
        except Exception as exc:  # noqa: BLE001
            print(f"[yahoo] {ticker}: {type(exc).__name__}")
            return tidy(pd.read_csv(f)) if f.exists() else empty()
        # Yahoo only shows the last ~4 years; keep older periods already in the cache
        if f.exists():
            old = tidy(pd.read_csv(f))
            new = pd.concat([new, old[~old.set_index(["freq", "period_end"]).index.isin(
                new.set_index(["freq", "period_end"]).index)]], ignore_index=True)
            new = tidy(new)
        if not new.empty:
            new.to_csv(f, index=False)
        return new


# =============================================================== point-in-time views

def known(fin: pd.DataFrame, asof) -> pd.DataFrame:
    return fin[fin["available"] <= pd.Timestamp(asof)]


def ttm(fin: pd.DataFrame, asof) -> dict | None:
    """Trailing twelve months as of a date: the last four quarters if all four are known and
    recent, otherwise the last fiscal year. Balance-sheet items from the latest period."""
    k = known(fin, asof)
    if k.empty:
        return None
    asof = pd.Timestamp(asof)
    q = k[k["freq"] == "Q"].sort_values("period_end")
    a = k[k["freq"] == "A"].sort_values("period_end")
    out = None
    if len(q) >= 4:
        last4 = q.iloc[-4:]
        span = (last4["period_end"].iloc[-1] - last4["period_end"].iloc[0]).days
        if 250 <= span <= 300 and (asof - last4["period_end"].iloc[-1]).days <= 200 \
                and last4["eps"].notna().all():
            out = {f: last4[f].sum(min_count=4) for f in FLOWS}
            out["period_end"] = last4["period_end"].iloc[-1]
            out["basis"] = "4 quarters"
    if out is None and not a.empty:
        last = a.iloc[-1]
        if (asof - last["period_end"]).days <= 470:
            out = {f: last[f] for f in FLOWS}
            out["period_end"] = last["period_end"]
            out["basis"] = "fiscal year"
    if out is None:
        return None
    bal = k.sort_values("period_end")
    for f in STOCKS:
        s = bal[f].dropna()
        out[f] = s.iloc[-1] if len(s) else np.nan
    return out


def eps_steps(fin: pd.DataFrame) -> pd.Series:
    """TTM EPS as a step series indexed by the date it became known."""
    if fin.empty:
        return pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    pts = {}
    for d in sorted(fin["available"].dropna().unique()):
        t = ttm(fin, d)
        if t is not None and pd.notna(t["eps"]):
            pts[pd.Timestamp(d)] = t["eps"]
    if not pts:
        return pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    return pd.Series(pts).sort_index()


def annual_history(fin: pd.DataFrame, asof, years: int = 3) -> pd.DataFrame:
    a = known(fin, asof)
    return a[a["freq"] == "A"].sort_values("period_end").tail(years)
