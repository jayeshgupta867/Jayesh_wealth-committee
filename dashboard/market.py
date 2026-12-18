"""One market's page: the live paper portfolio, the latest committee review, the full screen
and the backtest. Reads only the files GitHub Actions commits to wealth/state/<market>/."""
from __future__ import annotations

import html
import json
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "wealth" / "state"
POLICY = ROOT / "wealth" / "policy"

FUND, BENCH = "#338ced", "#e76624"   # categorical slots 1 and 2, dark steps
MUTED, GRID = "#8fa3bf", "#26395a"

CSS = """<style>
:root{--card:#16233a;--line:#26395a;--muted:#8fa3bf;--pos:#3fb68b;--neg:#e5534b;--warn:#d6a03a;}
.block-container{padding-top:2rem;max-width:1400px;}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;height:100%;}
.kpi .lbl{color:var(--muted);font-size:.72rem;letter-spacing:.06em;text-transform:uppercase;}
.kpi .val{font-size:1.5rem;font-weight:700;margin:.15rem 0;font-variant-numeric:tabular-nums;}
.kpi .sub{color:var(--muted);font-size:.78rem;}
.pos{color:var(--pos);} .neg{color:var(--neg);}
.note{background:#16233a;border-left:3px solid var(--warn);padding:10px 14px;border-radius:6px;margin:.5rem 0 1rem 0;
      color:#e6edf6;font-size:.9rem;}
.field{margin:.35rem 0;font-size:.92rem;} .field b{color:var(--muted);font-weight:600;}
</style>"""


@st.cache_data(ttl=300)
def load(market: str, sub: str) -> dict:
    d = STATE / market / sub
    out = {}
    for name in ("nav", "positions", "trades"):
        f = d / f"{name}.csv"
        out[name] = pd.read_csv(f) if f.exists() and f.stat().st_size else pd.DataFrame()
    m = d / "meta.json"
    out["meta"] = json.loads(m.read_text()) if m.exists() else {}
    out["reviews"] = {f.stem: json.loads(f.read_text()) for f in sorted((d / "reviews").glob("*.json"))} \
        if (d / "reviews").exists() else {}
    for name in ("summary", "reviews"):
        f = d / f"{name}.json"
        if f.exists():
            out[f"{name}_file"] = json.loads(f.read_text())
    return out


def read_json(f: Path):
    return json.loads(f.read_text()) if f.exists() else None


def kpi(col, label, value, sub="", tone=""):
    col.markdown(f'<div class="kpi"><div class="lbl">{label}</div><div class="val {tone}">{value}</div>'
                 f'<div class="sub">{sub}</div></div>', unsafe_allow_html=True)


def tone(x):
    if x is None or pd.isna(x) or abs(x) < 0.0005:
        return ""
    return "pos" if x > 0 else "neg"


def pct(x, d=1):
    return "–" if x is None or pd.isna(x) else f"{x:+.{d}%}"


def money(x, cur):
    sym = "₹" if cur == "INR" else "$"
    if cur == "INR" and abs(x) >= 1e5:
        return f"{sym}{x / 1e5:,.2f} lakh"
    return f"{sym}{x:,.0f}"


EW = "#00a888"   # categorical slot 3, dark step


def index_chart(nav: pd.DataFrame, bench_name: str, height=320):
    cols = ["date", "fund_index", "bench_index"] + (["ew_index"] if "ew_index" in nav and nav["ew_index"].notna().any() else [])
    df = nav[cols].copy()
    df["date"] = pd.to_datetime(df["date"])
    long = df.melt("date", var_name="series", value_name="index")
    names = {"fund_index": "Portfolio", "bench_index": bench_name, "ew_index": "Same universe, equal weight"}
    long["series"] = long["series"].map(names)
    domain = [names[c] for c in cols[1:]]
    hover = alt.selection_point(fields=["date"], nearest=True, on="pointerover", empty=False)
    base = alt.Chart(long).encode(
        x=alt.X("date:T", title=None, axis=alt.Axis(grid=False, labelColor=MUTED, domainColor=GRID, tickColor=GRID)),
        y=alt.Y("index:Q", title="Growth of 100", scale=alt.Scale(zero=False),
                axis=alt.Axis(gridColor=GRID, labelColor=MUTED, titleColor=MUTED, domain=False)),
        color=alt.Color("series:N", scale=alt.Scale(domain=domain, range=[FUND, BENCH, EW][:len(domain)]),
                        legend=alt.Legend(orient="top", title=None, labelColor="#e6edf6")))
    lines = base.mark_line(strokeWidth=2)
    rule = alt.Chart(df).mark_rule(color=MUTED).encode(
        x="date:T", opacity=alt.condition(hover, alt.value(0.6), alt.value(0)),
        tooltip=[alt.Tooltip("date:T", title="Date"), alt.Tooltip("fund_index:Q", title="Portfolio", format=".1f"),
                 alt.Tooltip("bench_index:Q", title=bench_name, format=".1f")]
        + ([alt.Tooltip("ew_index:Q", title="Equal weight", format=".1f")] if "ew_index" in df else [])).add_params(hover)
    points = base.mark_point(size=60, filled=True).encode(
        opacity=alt.condition(hover, alt.value(1), alt.value(0))).transform_filter(hover)
    return (lines + rule + points).properties(height=height).configure_view(stroke=None) \
        .configure(background="transparent")


def funnel_chart(funnel: dict):
    labels = {"universe": "Universe", "after_data": "Reliable data", "after_valuation": "1 · Valuation dip",
              "after_quality": "2 · Earnings quality", "after_balance_sheet": "3 · Balance sheet"}
    df = pd.DataFrame([{"step": labels[k], "companies": v, "order": i} for i, (k, v) in enumerate(funnel.items())])
    bars = alt.Chart(df).mark_bar(color=FUND, cornerRadiusEnd=4, height=22).encode(
        y=alt.Y("step:N", sort=alt.SortField("order"), title=None, axis=alt.Axis(labelColor="#e6edf6", domain=False,
                                                                              ticks=False, labelLimit=220)),
        x=alt.X("companies:Q", title=None, axis=None),
        tooltip=[alt.Tooltip("step:N", title="Step"), alt.Tooltip("companies:Q", title="Companies left")])
    text = bars.mark_text(align="left", dx=6, color="#e6edf6").encode(text="companies:Q")
    return (bars + text).properties(height=40 * len(df)).configure_view(stroke=None).configure(background="transparent")


def stats_row(s: dict, bench_name: str):
    c = st.columns(6)
    kpi(c[0], "Portfolio CAGR", pct(s.get("cagr")), f"total {pct(s.get('total_return'), 0)}", tone(s.get("cagr")))
    kpi(c[1], "Benchmark CAGR", pct(s.get("bench_cagr")), bench_name)
    kpi(c[2], "Max drawdown", pct(s.get("max_drawdown")), f"benchmark {pct(s.get('bench_max_drawdown'))}", "neg")
    kpi(c[3], "Volatility", f"{(s.get('vol') or 0):.1%}", f"benchmark {(s.get('bench_vol') or 0):.1%}")
    kpi(c[4], "Turnover / year", f"{(s.get('turnover_per_year') or 0):.0%}",
        f"costs {(s.get('costs_pct_of_capital') or 0):.2%} of capital")
    kpi(c[5], "Same universe, equal weight", pct(s.get("ew_cagr")), "a year: the fair yardstick")


# ----------------------------------------------------------------------------- page

def render(market: str):
    st.markdown(CSS, unsafe_allow_html=True)
    policy = json.loads((POLICY / f"{market}.json").read_text())
    cur, bench_name = policy["currency"], policy["benchmark_name"]
    title = {"india": "India · Nifty 100", "us": "United States · S&P 500"}[market]
    st.markdown(f"## {title}")
    st.caption("Long-only paper portfolio of quality companies trading below their own 52-week average P/E. "
               "Reviewed every quarter; trades only when a rule gives a reason. No real money.")
    status = read_json(STATE / market / "status.json")
    if status and not status.get("ok", True):
        st.markdown(f'<div class="note">Last run did not trade: {status.get("message")}</div>', unsafe_allow_html=True)

    live = load(market, "live")
    bt = load(market, "backtest")
    tabs = st.tabs(["Portfolio", "Latest review", "Full screen", "Backtest", "Trades"])

    # ---------------------------------------------------------------- portfolio
    with tabs[0]:
        nav = live["nav"]
        if nav.empty:
            st.info("The portfolio starts at the first run on GitHub Actions.")
        else:
            last = nav.iloc[-1]
            meta = live["meta"].get("extra", {})
            fund_ret = last["fund_index"] / 100 - 1
            bench_ret = last["bench_index"] / 100 - 1
            year = str(pd.Timestamp(last["date"]).year)
            used = meta.get("rebalances", {}).get(year, 0)
            c = st.columns(5)
            kpi(c[0], "Net asset value", money(last["nav"], cur), f"since {live['meta'].get('inception', '')}")
            kpi(c[1], "Return", pct(fund_ret), f"{bench_name}: {pct(bench_ret)}", tone(fund_ret))
            kpi(c[2], "Vs benchmark", pct(fund_ret - bench_ret), "difference in return", tone(fund_ret - bench_ret))
            kpi(c[3], "Holdings", f"{int(last['n_positions'])}", f"{1 - last['invested_pct']:.1%} in cash")
            kpi(c[4], "Rebalances used", f"{used} of {policy['rebalance']['max_rebalances_per_year']}",
                f"{year} · next review {meta.get('next_review', '–')}")
            st.write("")
            if len(nav) > 1:
                st.altair_chart(index_chart(nav, bench_name), width="stretch")
            pos = live["positions"]
            if not pos.empty:
                latest = live["reviews"][max(live["reviews"])] if live["reviews"] else {}
                screen = {r["ticker"]: r for r in latest.get("screen", [])}
                p = pos.copy()  # columns below exist even for reviews without estimates
                p["weight"] = p["market_value"] / last["nav"]
                p["gain"] = p["market_value"] / p["cost_basis"] - 1
                for col in ("pe", "pe_52w_avg", "pe_5y_median", "forward_pe", "eps_revision_90d", "fcf_conversion",
                            "roe", "debt_equity"):
                    p[col] = p["ticker"].map(lambda t, c=col: screen.get(t, {}).get(c))
                st.markdown("#### Holdings")
                st.dataframe(p[["ticker", "sector", "entry_date", "weight", "gain", "pe", "pe_52w_avg",
                                "pe_5y_median", "forward_pe", "eps_revision_90d", "fcf_conversion", "roe",
                                "debt_equity", "strikes"]],
                             hide_index=True, width="stretch", column_config={
                                 "weight": st.column_config.NumberColumn("Weight", format="percent"),
                                 "gain": st.column_config.NumberColumn("Gain", format="percent"),
                                 "pe": st.column_config.NumberColumn("P/E", format="%.1f"),
                                 "pe_52w_avg": st.column_config.NumberColumn("52w avg P/E", format="%.1f"),
                                 "pe_5y_median": st.column_config.NumberColumn("5y median P/E", format="%.1f"),
                                 "forward_pe": st.column_config.NumberColumn("Forward P/E", format="%.1f"),
                                 "eps_revision_90d": st.column_config.NumberColumn("Estimate revision 90d",
                                                                                   format="percent"),
                                 "fcf_conversion": st.column_config.NumberColumn("FCF / profit", format="percent"),
                                 "roe": st.column_config.NumberColumn("ROE", format="percent"),
                                 "debt_equity": st.column_config.NumberColumn("Debt / equity", format="%.2f"),
                                 "strikes": st.column_config.NumberColumn("Quality strikes"),
                                 "entry_date": "Bought", "ticker": "Ticker", "sector": "Sector"})
                st.caption("P/E figures are from the latest review. A quality strike is one review where earnings "
                           "quality or the balance sheet failed; two in a row force a sale.")

    # ---------------------------------------------------------------- latest review
    with tabs[1]:
        reviews = live["reviews"]
        if not reviews:
            st.info("No review yet.")
        else:
            pick = st.selectbox("Review", sorted(reviews, reverse=True), key=f"rv_{market}")
            rv = reviews[pick]
            st.markdown(f"**Outcome:** {rv['outcome']}")
            b = rv["budget"]
            st.caption(f"Rebalance budget before this review: {b['used_before']} of {b['max']} used this year"
                       f"{' · this review used one' if b.get('used_by_this_review') else ''}"
                       f"{' · first build (does not count)' if rv.get('initial') else ''}. Analyst: {rv.get('analyst')}.")
            left, right = st.columns([2, 3])
            with left:
                st.markdown("#### Screen funnel")
                st.altair_chart(funnel_chart(rv["screen_summary"]["funnel"]), width="stretch")
            with right:
                st.markdown("#### Orders")
                if rv["orders"]:
                    o = pd.DataFrame(rv["orders"])
                    o["value"] = o["value"].map(lambda v: money(v, cur))
                    st.dataframe(o[["ticker", "action", "kind", "value", "reason"]], hide_index=True,
                                 width="stretch")
                else:
                    st.write("No orders.")
                if rv.get("skipped"):
                    with st.expander(f"Passed over ({len(rv['skipped'])})"):
                        st.dataframe(pd.DataFrame(rv["skipped"]), hide_index=True, width="stretch")
            if rv.get("memos"):
                st.markdown("#### Analyst memos (step 4: the thesis test)")
                for t, m in rv["memos"].items():
                    with st.expander(f"{t} · written by {m.get('written_by', '?')}"):
                        for k, lbl in (("why_discounted", "Why discounted"), ("thesis", "Thesis"),
                                       ("falsifier", "What would prove it wrong"), ("key_risk", "Key risk")):
                            st.markdown(f'<div class="field"><b>{lbl}:</b> {html.escape(str(m.get(k, "")))}</div>',
                                        unsafe_allow_html=True)
                        cites = ", ".join(f"{d['column']} = {d['value']}" for d in m.get("data_points", []))
                        st.markdown(f'<div class="field"><b>Numbers cited (checked):</b> {html.escape(cites)}</div>',
                                    unsafe_allow_html=True)
                        row = next((r for r in rv.get("screen", []) if r["ticker"] == t), {})
                        if row.get("estimates_source"):
                            st.markdown(f'<div class="field"><b>Forward view ({row["estimates_source"]}):</b> '
                                        f'forward P/E {row.get("forward_pe") or "–"}, this year\'s EPS estimate '
                                        f'{pct(row.get("eps_revision_90d"))} over 90 days</div>', unsafe_allow_html=True)
                        for h in row.get("headlines") or []:
                            st.markdown(f'<div class="field">· {html.escape(h["title"])} <span style="color:#8fa3bf">'
                                        f'({html.escape(h["publisher"])}, {html.escape(h["date"])})</span></div>',
                                        unsafe_allow_html=True)
                        for c in m.get("challenges", []):
                            st.markdown(f'<div class="field"><b>Challenge ({c["action"]}):</b> {html.escape(c["issue"])}</div>',
                                        unsafe_allow_html=True)
            if rv.get("holdings"):
                st.markdown("#### Checks on existing holdings")
                st.dataframe(pd.DataFrame(rv["holdings"]), hide_index=True, width="stretch")

    # ---------------------------------------------------------------- full screen
    with tabs[2]:
        if not live["reviews"]:
            st.info("No screen yet.")
        else:
            rv = live["reviews"][max(live["reviews"])]
            df = pd.DataFrame(rv["screen"]).reindex(columns=list(dict.fromkeys(
                [c for r in rv["screen"] for c in r] + ["forward_pe", "eps_revision_90d"])))
            only = st.toggle("Only eligible companies", value=True, key=f"elig_{market}")
            if only:
                df = df[df["eligible"]]
            df["fails"] = df["fails"].map(lambda x: "; ".join(x))
            df["discount_to_52w"] = df["pe"] / df["pe_52w_avg"] - 1
            st.caption(f"Screen of {rv['date']}: {rv['screen_summary']['eligible']} eligible out of "
                       f"{rv['screen_summary']['universe']}. Every reason a company failed is listed.")
            st.dataframe(df.sort_values("score", ascending=False, na_position="last")[[
                "ticker", "sector", "score", "pe", "pe_52w_avg", "discount_to_52w", "pe_5y_median", "forward_pe",
                "eps_revision_90d", "eps_growth",
                "fcf_conversion", "roe", "debt_equity", "history_years", "fails"]],
                hide_index=True, width="stretch", column_config={
                    "discount_to_52w": st.column_config.NumberColumn("P/E vs 52w avg", format="percent"),
                    "eps_growth": st.column_config.NumberColumn("EPS growth", format="percent"),
                    "forward_pe": st.column_config.NumberColumn("Fwd P/E", format="%.1f"),
                    "eps_revision_90d": st.column_config.NumberColumn("Est. rev. 90d", format="percent"),
                    "fcf_conversion": st.column_config.NumberColumn("FCF / profit", format="percent"),
                    "roe": st.column_config.NumberColumn("ROE", format="percent"),
                    "score": st.column_config.NumberColumn("Score", format="%.2f"),
                    "pe": st.column_config.NumberColumn("P/E", format="%.1f"),
                    "pe_52w_avg": st.column_config.NumberColumn("52w avg", format="%.1f"),
                    "pe_5y_median": st.column_config.NumberColumn("5y median", format="%.1f"),
                    "debt_equity": st.column_config.NumberColumn("D/E", format="%.2f")})

    # ---------------------------------------------------------------- backtest
    with tabs[3]:
        s = bt.get("summary_file")
        if not s:
            st.info("No backtest yet. Run it from GitHub: Actions → Wealth run → Run workflow → backtest.")
        else:
            inv = s.get("invested_from")
            st.caption(f"{s['start']} to {s['end']} · {s['reviews']} quarterly reviews, {s['reviews_that_traded']} "
                       f"traded · {s['universe_size']} companies in today's list"
                       + (f" · measured from {inv} ({s.get('years_invested')} years invested)" if inv else ""))
            if inv and s.get("years_invested", 0) < 2:
                st.markdown(f'<div class="note">Only {s.get("years_invested")} years invested: too short to judge the '
                            f'strategy. Longer histories (SEC filings, Screener.in exports) fix this.</div>',
                            unsafe_allow_html=True)
            stats_row(s, bench_name)
            st.write("")
            if not bt["nav"].empty:
                nv = bt["nav"]
                if inv:
                    nv = nv[nv["date"] >= inv].copy()
                    for c in ("fund_index", "bench_index", "ew_index"):
                        if c in nv and nv[c].notna().any():
                            nv[c] = 100 * nv[c] / nv[c].dropna().iloc[0]
                st.altair_chart(index_chart(nv, bench_name), width="stretch")
            u = s.get("universe") or {}
            if u.get("point_in_time"):
                st.markdown(f'<div class="note">Point-in-time universe: each review screens only the companies in the '
                            f'index <i>on that date</i>, including those that later left it. On average '
                            f'{u.get("avg_with_prices")} of {u.get("avg_members")} members had price data.</div>',
                            unsafe_allow_html=True)
            st.caption("The equal-weight line holds every company in the same universe, rebalanced on the same dates. It "
                       "carries the same data gaps as the strategy, so the distance between the two is what the screen added.")
            st.markdown("**Read with care**")
            for c in s.get("caveats", []):
                st.markdown(f"- {c}")
            if bt.get("reviews_file"):
                with st.expander("Every review in the backtest"):
                    r = pd.DataFrame(bt["reviews_file"])
                    for col in ("buys", "sells"):
                        r[col] = r[col].map(", ".join)
                    st.dataframe(r, hide_index=True, width="stretch")

    # ---------------------------------------------------------------- trades
    with tabs[4]:
        tr = live["trades"]
        if tr.empty:
            st.info("No trades yet.")
        else:
            st.dataframe(tr.sort_values("date", ascending=False), hide_index=True, width="stretch")
