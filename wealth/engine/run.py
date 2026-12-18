"""Daily run, quarterly review and backtest for one market. The only module that touches state.

live      Mark the paper portfolio for every closed trading day not yet booked. On a review
          date (or on the very first run) download the whole universe, screen it and let the
          committee decide. Results are written to wealth/state/<market>/.
backtest  Replay the same screen and committee over past years with point-in-time
          fundamentals, written to wealth/state/<market>/backtest/.

Data comes through a DataSource, so the tests run the identical code on synthetic data.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import numpy as np
import pandas as pd

from . import fundamentals as F
from . import screener_in as SC
from . import membership as M
from .analyst import TemplateAnalyst, make_analyst
from .committee import execute, review
from .ledger import Ledger
from .prices import DataError, Prices, download, validate
from .screen import Company, run_screen
from .sources import enrich, yahoo_insights

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "policy"
STATE = ROOT / "state"
UNIVERSE = ROOT / "universe"

MARKETS = {
    "india": {"close_utc": 10.5, "provider": "yahoo"},   # NSE closes 15:30 IST = 10:00 UTC
    "us": {"close_utc": 21.5, "provider": "edgar"},       # NYSE closes 16:00 ET = 21:00 UTC (20:00 in summer)
}


# ------------------------------------------------------------------ inputs

def load_policy(market: str) -> dict:
    return json.loads((POLICY / f"{market}.json").read_text())


def load_overrides(market: str) -> dict:
    f = POLICY / "overrides.json"
    return json.loads(f.read_text()).get(market, {}) if f.exists() else {}


def load_universe(market: str) -> pd.DataFrame:
    df = pd.read_csv(UNIVERSE / f"{market}.csv", dtype={"cik": str})
    return df.drop_duplicates("ticker").reset_index(drop=True)


class LiveData:
    """US: SEC filings. India: Screener.in exports where you have dropped them (10+ years),
    with Yahoo Finance adding the newest quarters and covering every other company."""

    def __init__(self, market: str, policy: dict, cache: Path, uni: pd.DataFrame | None = None):
        self.market = market
        self.lag = policy["report_lag_days"]
        self.screener = {}
        self.fallback = None
        if MARKETS[market]["provider"] == "edgar":
            self.fin = F.EdgarProvider(cache / "fundamentals")
            # if the SEC refuses or lacks a company, Yahoo fills in (4 years, estimated report dates)
            self.fallback = F.YahooProvider(cache / "fundamentals_yahoo", self.lag["quarter"], self.lag["annual"])
        else:
            self.fin = F.YahooProvider(cache / "fundamentals", self.lag["quarter"], self.lag["annual"])
            if uni is not None:
                self.screener = SC.index_files(uni)
                if self.screener:
                    print(f"[screener.in] exports found for {len(self.screener)} companies")

    def prices(self, tickers, period) -> Prices:
        return download(tickers, period=period)

    def fundamentals(self, ticker, cik):
        base = self.fin.get(ticker, cik)
        if self.fallback is not None and (base.empty or len(base[base["freq"] == "A"]) < 3):
            alt = self.fallback.get(ticker, cik)
            if len(alt) > len(base):
                self.used_fallback = getattr(self, "used_fallback", 0) + 1
                base = alt
        f = self.screener.get(ticker)
        if f is None:
            return base
        try:
            return SC.merge(SC.screener_table(f, self.lag["quarter"], self.lag["annual"]), base)
        except Exception as exc:  # noqa: BLE001
            print(f"[screener.in] {f.name}: unreadable ({type(exc).__name__}), Yahoo used")
            return base


def build_companies(data, uni: pd.DataFrame, prices: Prices) -> dict[str, Company]:
    out = {}
    for _, u in uni.iterrows():
        t = u["ticker"]
        if t not in prices.close:
            continue
        fin = data.fundamentals(t, u.get("cik"))
        vol = prices.volume[t] if t in prices.volume else None
        out[t] = Company(t, u["sector"], fin, prices.close[t], vol, prices.splits.get(t))
    return out


# ------------------------------------------------------------------ review dates

def review_dates(policy: dict, start: pd.Timestamp, end: pd.Timestamp) -> list[pd.Timestamp]:
    out = []
    for y in range(start.year, end.year + 1):
        for md in policy["rebalance"]["review_dates"]:
            d = pd.Timestamp(f"{y}-{md}")
            if start < d <= end:
                out.append(d)
    return sorted(out)


def next_review(policy: dict, after: pd.Timestamp) -> str:
    ds = review_dates(policy, after, after + pd.Timedelta(days=400))
    return ds[0].strftime("%Y-%m-%d")


def closed_dates(idx: pd.DatetimeIndex, market: str, now: dt.datetime | None = None) -> pd.DatetimeIndex:
    """Drop today's bar if the market has not closed yet (it would be an intraday price)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    today = pd.Timestamp(now.date())
    hour = now.hour + now.minute / 60
    if hour < MARKETS[market]["close_utc"] + 0.5:
        return idx[idx < today]
    return idx[idx <= today]


# ------------------------------------------------------------------ live

def run_live(market: str, data=None, now: dt.datetime | None = None, force_review: bool = False,
             state_dir: Path | None = None, uni: pd.DataFrame | None = None) -> dict:
    policy, overrides = load_policy(market), load_overrides(market)
    uni = load_universe(market) if uni is None else uni
    state = Path(state_dir or STATE / market)
    data = data or LiveData(market, policy, state, uni)
    led = Ledger.load(state / "live", policy["capital"])
    bench = policy["benchmark"]
    last = pd.Timestamp(led.last_date) if led.last_date else None
    initial = last is None
    nxt = pd.Timestamp(led.meta["next_review"]) if led.meta.get("next_review") else None
    today = pd.Timestamp((now or dt.datetime.now(dt.timezone.utc)).date())
    due = initial or force_review or (nxt is not None and nxt <= today)

    tickers = sorted(set(uni["ticker"]) | {bench}) if due else sorted(set(led.positions) | {bench})
    prices = data.prices(tickers, "7y" if due else "6mo")
    dates = closed_dates(prices.adj.index, market, now)
    prices = prices.upto(dates[-1]) if len(dates) else prices
    validate(prices, tickers, bench)
    todo = [d for d in dates if last is None or d > last]
    if initial:
        todo = todo[-1:]
    status = {"market": market, "run_at_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M"),
              "days_booked": [d.strftime("%Y-%m-%d") for d in todo], "ok": True}
    if not todo:
        status["message"] = "nothing new to book (market closed or already up to date)"
        _write_json(state / "status.json", status)
        return status

    sectors = dict(zip(uni["ticker"], uni["sector"]))
    companies = None
    for d in todo:
        stale = led.mark(d, prices.adj, prices.close)
        if stale:
            status.setdefault("stale_marks", {})[d.strftime("%Y-%m-%d")] = stale
        review_now = initial or (force_review and d == todo[-1]) or (nxt is not None and d >= nxt)
        if review_now and due:
            companies = companies or build_companies(data, uni, prices)
            rows = run_screen(companies, d, policy["screen"])
            est = policy.get("estimates", {})
            try:  # forward-looking context: helps, never required
                enrich(rows, market, set(led.positions), est.get("enrich_top_n", 30),
                       fetch=getattr(data, "insights", yahoo_insights))
            except Exception as exc:  # noqa: BLE001
                status["enrich_error"] = type(exc).__name__
            log = review(d, led, rows, policy, overrides, make_analyst("live"), initial=initial)
            execute(d, led, log, prices.close, policy, sectors)
            log["screen_summary"] = screen_summary(rows)
            log["screen"] = [_slim(r) for r in rows]
            _write_json(state / "live" / "reviews" / f"{d.strftime('%Y-%m-%d')}.json", log)
            led.meta["last_review"] = d.strftime("%Y-%m-%d")
            led.meta["next_review"] = next_review(policy, d)
            nxt = pd.Timestamp(led.meta["next_review"])
            initial, force_review = False, False
            status["review"] = log["outcome"]
        led.record_nav(d, float(prices.close.at[d, bench]))
    led.save()
    if getattr(data, "used_fallback", 0):
        status["fundamentals_fallback"] = f"Yahoo used for {data.used_fallback} companies the SEC did not serve"
    status["nav"] = round(led.nav_value(), 2)
    status["next_review"] = led.meta.get("next_review")
    _write_json(state / "status.json", status)
    return status


# ------------------------------------------------------------------ backtest

def run_backtest(market: str, years: int, data=None, end=None, state_dir: Path | None = None,
                 uni: pd.DataFrame | None = None, membership="auto") -> dict:
    """Replays the strategy with no look-ahead:
    - fundamentals are point in time (nothing is used before it was published);
    - the universe is point in time where a membership history exists (US: S&P 500 members on
      each review date, including companies that later left the index);
    - an equal-weight portfolio of the same universe, rebalanced on the same dates, is tracked
      beside the index: it carries the same data gaps, so the gap between it and the strategy
      is the screen's own contribution."""
    policy, overrides = load_policy(market), {}
    current = load_universe(market) if uni is None else uni
    if isinstance(membership, pd.DataFrame):
        m = membership
    else:
        m = M.load(market) if (membership == "auto" and uni is None) else None
    end_guess = pd.Timestamp(end) if end is not None else pd.Timestamp.today().normalize()
    if m is not None:
        tickers = sorted(M.ever(m, end_guess - pd.DateOffset(years=years), end_guess) | set(current["ticker"]))
        uni = M.resolve_meta(market, tickers, current) if uni is None else current[current["ticker"].isin(tickers)]
    else:
        uni = current
    state = Path(state_dir or STATE / market)
    data = data or LiveData(market, policy, state, uni)
    bench = policy["benchmark"]
    prices = data.prices(sorted(set(uni["ticker"]) | {bench}), f"{years + 6}y")
    idx = prices.adj.index
    end = pd.Timestamp(end) if end is not None else idx[-1]
    start = end - pd.DateOffset(years=years)
    days = idx[(idx >= start) & (idx <= end)]
    if len(days) < 50:
        raise DataError("not enough price history for the backtest")
    companies = build_companies(data, uni, prices)
    has_fin = {t for t, c in companies.items() if not c.fin.empty}
    sectors = dict(zip(uni["ticker"], uni["sector"]))
    out = state / "backtest"
    led = Ledger(path=out, capital=policy["capital"], cash=policy["capital"])
    reviews = review_dates(policy, days[0], days[-1])
    pending = [days[0]] + reviews
    summaries, coverage = [], []
    analyst = TemplateAnalyst()
    adj = prices.adj.ffill(limit=10)
    ew_units: dict = {}
    ew_val, ew_start = 1.0, None
    for d in days:
        led.mark(d, prices.adj, prices.close)
        if ew_units:
            ew_val = sum(u * float(adj.at[d, t]) for t, u in ew_units.items() if pd.notna(adj.at[d, t]))
        if pending and d >= pending[0]:
            while pending and d >= pending[0]:
                pending.pop(0)
            names = M.members(m, d) if m is not None else set(uni["ticker"])
            priced = {t for t in names if t in prices.adj and pd.notna(prices.adj.at[d, t])}
            allowed = (priced | set(led.positions)) & set(companies)
            rows = run_screen({t: companies[t] for t in allowed}, d, policy["screen"])
            initial = not led.positions and not led.trades
            log = review(d, led, rows, policy, overrides, analyst, initial=initial)
            execute(d, led, log, prices.close, policy, sectors)
            s = screen_summary(rows)
            coverage.append({"date": d.strftime("%Y-%m-%d"), "members": len(names), "with_prices": len(priced),
                             "with_results": len(priced & has_fin)})
            summaries.append({"date": d.strftime("%Y-%m-%d"), "outcome": log["outcome"],
                              "orders": len(log["orders"]), "eligible": s["eligible"],
                              "assessed": s["assessed"], "holdings": len(led.positions),
                              "used_budget": log["budget"]["used_by_this_review"],
                              "buys": [o["ticker"] for o in log["orders"] if o["action"] == "BUY"],
                              "sells": [o["ticker"] for o in log["orders"] if o["action"] == "SELL"]})
            # equal-weight portfolio of the same universe, rebalanced on the same dates
            ew_names = [t for t in priced if t != bench]
            if ew_names:
                ew_units = {t: ew_val / len(ew_names) / float(adj.at[d, t]) for t in ew_names}
        if pd.notna(prices.close.at[d, bench]):
            led.record_nav(d, float(prices.close.at[d, bench]), ew=ew_val)
    led.save()
    nav = pd.DataFrame(led.nav)
    # measure from the first day the strategy could invest: before that the data was too short
    invested = nav[nav["n_positions"].astype(int) > 0]
    first = invested["date"].iloc[0] if len(invested) else None
    stats = performance(nav[nav["date"] >= first].reset_index(drop=True) if first else nav, led)
    stats["invested_from"] = first
    stats["years_invested"] = round((pd.Timestamp(nav["date"].iloc[-1]) - pd.Timestamp(first)).days / 365.25, 1) if first else 0
    cov = pd.DataFrame(coverage)
    stats["universe"] = {"point_in_time": m is not None,
                         "companies_seen": int(len(uni)),
                         "avg_members": round(float(cov["members"].mean()), 1) if len(cov) else None,
                         "avg_with_prices": round(float(cov["with_prices"].mean()), 1) if len(cov) else None,
                         "avg_with_results": round(float(cov["with_results"].mean()), 1) if len(cov) else None}
    stats.update({"market": market, "years": years, "start": days[0].strftime("%Y-%m-%d"),
                  "end": days[-1].strftime("%Y-%m-%d"), "reviews": len(summaries),
                  "reviews_that_traded": sum(1 for s in summaries if s["orders"]),
                  "universe_size": len(uni), "benchmark": policy["benchmark_name"],
                  "caveats": caveats(market, first, days[0].strftime("%Y-%m-%d"), stats["universe"])})
    _write_json(out / "summary.json", stats)
    _write_json(out / "reviews.json", summaries)
    _write_json(out / "coverage.json", coverage)
    return stats


def caveats(market: str, first=None, start=None, universe=None) -> list[str]:
    c = []
    u = universe or {}
    if first and start and first > start:
        c.append(f"Returns are measured from {first}, the first day any company had a long enough record to "
                 f"pass the data step; before that the portfolio was in cash.")
    if u.get("point_in_time"):
        c.append(f"Point-in-time universe: on each review date only that day's index members are screened, "
                 f"including companies that later left the index. On average {u.get('avg_with_prices')} of "
                 f"{u.get('avg_members')} members had price history; the rest (mostly takeovers and bankruptcies) "
                 f"could not be traded, a small remaining bias.")
    else:
        c.append("Survivorship bias: the universe is today's index list, so companies that fell out of it are "
                 "missing. Compare the strategy with the equal-weight line, which carries the same bias.")
    c += [
         "Fills at the close with a flat cost per side; no taxes modelled.",
         "The analyst is the deterministic template in the backtest (no hindsight from a language model)."]
    if market == "india":
        c.append("Without Screener.in exports, Yahoo keeps only about 4 years of Indian results, so the Indian "
                 "backtest is short; report dates are estimated from SEBI deadlines.")
        c.append("The benchmark is the Nifty 100 price index, which excludes dividends (about 1-1.5% a year), "
                 "so it flatters the portfolio by that much.")
    else:
        c.append("US results come from SEC filings with their exact filing dates (no look-ahead).")
    return c


def performance(nav: pd.DataFrame, led: Ledger | None = None) -> dict:
    if nav.empty or len(nav) < 2:
        return {}
    f = nav["fund_index"].astype(float)
    b = nav["bench_index"].astype(float)
    yrs = max((pd.Timestamp(nav["date"].iloc[-1]) - pd.Timestamp(nav["date"].iloc[0])).days / 365.25, 1 / 365)
    rf, rb = f.pct_change().dropna(), b.pct_change().dropna()

    def dd(x):
        return float((x / x.cummax() - 1).min())

    out = {"total_return": float(f.iloc[-1] / f.iloc[0] - 1), "bench_return": float(b.iloc[-1] / b.iloc[0] - 1),
           "cagr": float((f.iloc[-1] / f.iloc[0]) ** (1 / yrs) - 1),
           "bench_cagr": float((b.iloc[-1] / b.iloc[0]) ** (1 / yrs) - 1),
           "vol": float(rf.std() * np.sqrt(252)), "bench_vol": float(rb.std() * np.sqrt(252)),
           "max_drawdown": dd(f), "bench_max_drawdown": dd(b)}
    out["sharpe_like"] = out["cagr"] / out["vol"] if out["vol"] else None
    if "ew_index" in nav and nav["ew_index"].notna().sum() > 2:
        e = nav["ew_index"].astype(float)
        out["ew_return"] = float(e.iloc[-1] / e.iloc[0] - 1)
        out["ew_cagr"] = float((e.iloc[-1] / e.iloc[0]) ** (1 / yrs) - 1)
        out["ew_max_drawdown"] = dd(e)
    if led is not None:
        tr = pd.DataFrame(led.trades)
        if not tr.empty:
            avg_nav = nav["nav"].astype(float).mean()
            out["turnover_per_year"] = float(tr["value"].sum() / 2 / avg_nav / yrs)
            out["costs_pct_of_capital"] = float(tr["cost"].sum() / led.capital)
            out["trades"] = int(len(tr))
    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in out.items()}


# ------------------------------------------------------------------ helpers

def screen_summary(rows: list[dict]) -> dict:
    steps = ["data", "valuation", "quality", "balance_sheet"]
    alive = len(rows)
    funnel = {"universe": alive}
    remaining = rows
    for s in steps:
        remaining = [r for r in remaining if r["pass"][s]]
        funnel[f"after_{s}"] = len(remaining)
    return {"universe": len(rows), "assessed": sum(1 for r in rows if r["pass"]["data"]),
            "eligible": sum(1 for r in rows if r["eligible"]), "funnel": funnel}


SLIM = ["ticker", "sector", "price", "pe", "pe_52w_avg", "pe_5y_median", "pe_5y_pct", "eps_growth",
        "fcf_conversion", "roe", "debt_equity", "interest_cover", "history_years", "basis", "score",
        "eligible", "return_52w", "forward_pe", "eps_revision_90d", "target_upside", "n_analysts",
        "estimates_source", "headlines"]


def _slim(r: dict) -> dict:
    out = {k: r.get(k) for k in SLIM}
    out["fails"] = [x for v in r["reasons"].values() for x in v]
    return out


def _write_json(f: Path, obj) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(obj, indent=2, default=_jsonable))


def _jsonable(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return None if np.isnan(o) else float(o)
    if isinstance(o, (pd.Timestamp, dt.date)):
        return str(o)[:10]
    return str(o)
