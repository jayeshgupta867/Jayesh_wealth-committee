"""The screen: four steps, all done by code, every number traceable.

Step 1  Valuation dip     P/E below its own 52-week average (the trigger), not expensive against
                          its 5-year median or its sector, and inside a sane P/E range.
Step 2  Earnings quality  Earnings not collapsing, and backed by cash: 3-year free cash flow at
                          least 70% of net income. Banks and insurers: return on equity instead.
Step 3  Balance sheet     Debt/equity and interest cover within limits (not applied to financials,
                          for which leverage is the business model).
Step 0  Data              Only companies with enough reliable history: a valuation dip is only
                          meaningful against a long, clean record.

Step 4, the written thesis test, is the analyst's job (analyst.py); it can only remove names.
A missing number never passes a check: it fails it, with the reason "not assessed".
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import fundamentals as F

FIN_WORDS = ("financ", "bank", "insur")


def is_financial(sector: str) -> bool:
    s = str(sector).lower()
    return any(w in s for w in FIN_WORDS)


# ------------------------------------------------------------------ split handling

def split_adjust(fin: pd.DataFrame, splits: pd.Series | None) -> pd.DataFrame:
    """Put EPS on today's share basis, so it matches split-adjusted prices.

    A figure reported before a split is on the old share count. SEC values are used as first
    filed, so they always need adjusting; Yahoo sometimes restates them already. The implied
    share count (net income / EPS) tells which case applies, so a figure is never divided twice.
    """
    if fin.empty or splits is None or len(splits) == 0:
        return fin
    fin = fin.copy()
    splits = splits[splits > 0]
    shares = (fin["net_income"] / fin["eps"]).where(fin["eps"].abs() > 1e-9)
    last_split = splits.index.max()
    ref = shares[fin["available"] > last_split].median()
    for i, r in fin.iterrows():
        factor = float(np.prod(splits[splits.index > r["available"]].values)) if pd.notna(r["available"]) else 1.0
        if abs(factor - 1) < 1e-9 or pd.isna(r["eps"]):
            continue
        if pd.notna(ref) and pd.notna(shares[i]) and shares[i] > 0:
            ratio = ref / shares[i]
            if abs(ratio - 1) < 0.3:      # already restated to today's basis
                continue
        fin.at[i, "eps"] = r["eps"] / factor
    return fin


# ------------------------------------------------------------------ per-company panel

class Company:
    """Everything known about one company, with the P/E history computed once."""

    def __init__(self, ticker: str, sector: str, fin: pd.DataFrame, close: pd.Series,
                 volume: pd.Series | None = None, splits: pd.Series | None = None):
        self.ticker, self.sector = ticker, sector
        self.fin = split_adjust(F.tidy(fin), splits)
        self.close = close.dropna()
        self.volume = volume
        steps = F.eps_steps(self.fin)
        if len(steps) and len(self.close):
            eps = steps.reindex(self.close.index.union(steps.index)).ffill().reindex(self.close.index)
            self.pe = (self.close / eps).where(eps > 0)
        else:
            self.pe = pd.Series(dtype=float, index=pd.DatetimeIndex([]))
        self.eps = steps if len(steps) else pd.Series(dtype=float, index=pd.DatetimeIndex([]))

    def metrics(self, asof) -> dict:
        asof = pd.Timestamp(asof)
        m = {"ticker": self.ticker, "sector": self.sector, "financial": is_financial(self.sector)}
        close = self.close.loc[:asof]
        if close.empty:
            return m | {"data_issue": "no price"}
        m["price"] = float(close.iloc[-1])
        m["price_date"] = close.index[-1].strftime("%Y-%m-%d")
        if len(close) >= 253:
            m["return_52w"] = float(close.iloc[-1] / close.iloc[-253] - 1)
        t = F.ttm(self.fin, asof)
        if t is None:
            return m | {"data_issue": "no recent reported earnings"}
        m["basis"] = t["basis"]
        m["period_end"] = t["period_end"].strftime("%Y-%m-%d")
        eps = t["eps"]
        m["eps_ttm"] = _f(eps)
        m["pe"] = _f(m["price"] / eps) if eps and eps > 0 else None
        pe = self.pe.loc[:asof].dropna()
        last_year = pe[pe.index > asof - pd.Timedelta(days=365)]
        m["pe_52w_avg"] = _f(last_year.mean()) if len(last_year) >= 150 else None
        five = pe[pe.index > asof - pd.Timedelta(days=5 * 365)]
        m["pe_history_years"] = round(len(five) / 252, 1)
        if len(five) >= 2 * 252 and m["pe"]:
            m["pe_5y_median"] = _f(five.median())
            m["pe_5y_pct"] = _f((five < m["pe"]).mean())
        steps = self.eps[self.eps.index <= asof]
        before = steps[steps.index <= asof - pd.Timedelta(days=365)]
        if len(before) and before.iloc[-1] > 0 and eps is not None:
            m["eps_growth"] = _f(eps / before.iloc[-1] - 1)
        hist = F.annual_history(self.fin, asof, 3)
        ni, fcf = hist["net_income"].sum(min_count=1), (hist["cfo"] - hist["capex"].fillna(0)).sum(min_count=1)
        if len(hist) and hist["cfo"].notna().all() and pd.notna(ni) and ni > 0:
            m["fcf_conversion"] = _f(fcf / ni)
            m["fcf_years"] = int(len(hist))
        eq = t.get("equity")
        if eq and eq > 0:
            m["roe"] = _f(t["net_income"] / eq) if pd.notna(t["net_income"]) else None
            m["debt_equity"] = _f(t["debt"] / eq) if pd.notna(t["debt"]) else None
        if pd.notna(t.get("interest")) and t["interest"] and t["interest"] > 0 and pd.notna(t.get("ebit")):
            m["interest_cover"] = _f(t["ebit"] / t["interest"])
        elif pd.notna(t.get("ebit")):
            m["interest_cover"] = None   # no interest reported
            m["no_interest_reported"] = True
        k = F.known(self.fin, asof)
        if len(k):
            m["history_years"] = round((asof - k["period_end"].min()).days / 365, 1)
        if self.volume is not None:
            v = (self.close * self.volume).loc[:asof].tail(63)
            m["adv_value"] = _f(v.mean()) if len(v) else None
        return m


def _f(x):
    if x is None:
        return None
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(x) or math.isinf(x) else round(x, 4)


# ------------------------------------------------------------------ the four steps

def check(m: dict, rules: dict, sector_pe: dict) -> dict:
    """Run steps 0-3 on one company. Returns the metrics plus a pass/fail per step and reasons."""
    out = dict(m)
    reasons = {"data": [], "valuation": [], "quality": [], "balance_sheet": []}
    if m.get("data_issue"):
        reasons["data"].append(m["data_issue"])
    if (m.get("history_years") or 0) < rules["min_history_years"]:
        reasons["data"].append(f"only {m.get('history_years', 0)} years of reported results "
                               f"(need {rules['min_history_years']})")
    if m.get("pe_5y_median") is None and not m.get("data_issue"):
        reasons["data"].append("under 2 years of P/E history")
    if str(m.get("sector")) in rules.get("exclude_sectors", []):
        reasons["data"].append(f"sector excluded ({m['sector']}: P/E not meaningful)")

    pe, avg, med = m.get("pe"), m.get("pe_52w_avg"), m.get("pe_5y_median")
    if pe is None:
        reasons["valuation"].append("no positive trailing earnings")
    else:
        if not rules["pe_min"] <= pe <= rules["pe_max"]:
            reasons["valuation"].append(f"P/E {pe:.1f} outside {rules['pe_min']}-{rules['pe_max']}")
        if avg is None:
            reasons["valuation"].append("52-week average P/E not assessed")
        elif pe > avg * rules["pe_vs_52w_avg_max"]:
            reasons["valuation"].append(f"P/E {pe:.1f} is above its 52-week average {avg:.1f}")
        if med is not None and pe > med * rules["pe_vs_5y_median_max"]:
            reasons["valuation"].append(f"P/E {pe:.1f} is above its 5-year median {med:.1f} "
                                        f"(x{rules['pe_vs_5y_median_max']})")
        peer = sector_pe.get(m.get("sector"))
        if peer and pe > peer * rules["pe_vs_sector_median_max"]:
            reasons["valuation"].append(f"P/E {pe:.1f} is over {rules['pe_vs_sector_median_max']}x "
                                        f"the sector median {peer:.1f}")

    g = m.get("eps_growth")
    if g is None:
        reasons["quality"].append("earnings trend not assessed")
    elif g < rules["eps_growth_min"]:
        reasons["quality"].append(f"trailing EPS down {g:.0%} on a year ago")
    if m.get("financial"):
        roe = m.get("roe")
        if roe is None or roe < rules["financials_roe_min"]:
            reasons["quality"].append(f"return on equity {_pct(roe)} below {rules['financials_roe_min']:.0%}")
    else:
        fc = m.get("fcf_conversion")
        if fc is None:
            reasons["quality"].append("cash conversion not assessed")
        elif fc < rules["fcf_conversion_min"]:
            reasons["quality"].append(f"free cash flow only {fc:.0%} of net income over "
                                      f"{m.get('fcf_years', '?')} years")
        de, ic = m.get("debt_equity"), m.get("interest_cover")
        if de is None:
            reasons["balance_sheet"].append("debt/equity not assessed")
        elif de > rules["de_max"]:
            reasons["balance_sheet"].append(f"debt/equity {de:.2f} above {rules['de_max']}")
        if ic is not None and ic < rules["interest_cover_min"]:
            reasons["balance_sheet"].append(f"interest cover {ic:.1f}x below {rules['interest_cover_min']}x")

    out["reasons"] = reasons
    out["pass"] = {k: not v for k, v in reasons.items()}
    out["eligible"] = all(out["pass"].values())
    out["quality_ok"] = out["pass"]["quality"] and out["pass"]["balance_sheet"]
    out["quality_assessed"] = not any("not assessed" in r for r in reasons["quality"] + reasons["balance_sheet"]) \
        and not m.get("data_issue")
    return out


def _pct(x):
    return "n/a" if x is None else f"{x:.0%}"


def sector_medians(rows: list[dict]) -> dict:
    df = pd.DataFrame([{"sector": r.get("sector"), "pe": r.get("pe")} for r in rows])
    if df.empty:
        return {}
    df = df.dropna()
    return {s: float(g["pe"].median()) for s, g in df.groupby("sector") if len(g) >= 3}


def safe_metrics(c: Company, asof) -> dict:
    """One company's bad data must never stop the whole review: it is reported and skipped."""
    try:
        return c.metrics(asof)
    except Exception as exc:  # noqa: BLE001
        return {"ticker": c.ticker, "sector": c.sector, "financial": is_financial(c.sector),
                "data_issue": f"data error ({type(exc).__name__})"}


def run_screen(companies: dict[str, Company], asof, rules: dict) -> list[dict]:
    ms = [safe_metrics(c, asof) for c in companies.values()]
    peers = sector_medians(ms)
    rows = [check(m, rules, peers) for m in ms]
    score(rows)
    return rows


def score(rows: list[dict]) -> None:
    """Rank eligible names: 40% valuation, 40% quality, 20% balance sheet (percentile ranks)."""
    elig = [r for r in rows if r["eligible"]]
    for r in rows:
        r["score"] = None
    if not elig:
        return
    df = pd.DataFrame(elig)
    v1 = (df["pe"] / df["pe_52w_avg"]).rank(pct=True, ascending=False)
    v2 = (df["pe"] / df["pe_5y_median"]).rank(pct=True, ascending=False)
    roe = df["roe"].astype(float).rank(pct=True)
    fcf = df.get("fcf_conversion", pd.Series(np.nan, index=df.index)).astype(float).clip(upper=1.5).rank(pct=True)
    quality = pd.concat([roe, fcf], axis=1).mean(axis=1)
    de = df.get("debt_equity", pd.Series(np.nan, index=df.index)).astype(float)
    safety = de.rank(pct=True, ascending=False).where(~df["financial"], 0.5).fillna(0.5)
    s = 0.2 * v1 + 0.2 * v2 + 0.4 * quality.fillna(0.5) + 0.2 * safety
    for r, val in zip(elig, s):
        r["score"] = round(float(val), 4)
