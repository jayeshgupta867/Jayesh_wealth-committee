"""Offline tests: no network, no API key. Each test states the rule it protects."""
from __future__ import annotations

import copy
import datetime as dt
import json

import numpy as np
import pandas as pd
import pytest

from wealth.engine import fundamentals as F
from wealth.engine import run as R
from wealth.engine.analyst import TemplateAnalyst, check_memo, sanitize
from wealth.engine.committee import execute, review, target_weight
from wealth.engine.ledger import Ledger
from wealth.engine.screen import Company, check, run_screen, split_adjust
from wealth.tests.synth import SynthData, dip

ASOF = pd.Timestamp("2026-12-15")


@pytest.fixture(scope="module")
def synth():
    return SynthData()


@pytest.fixture
def policy():
    p = R.load_policy("us")
    p["benchmark"] = "BENCH"
    p["max_holdings"] = 5
    p["max_weight"] = 0.25
    p["sector_cap"] = 0.4   # 2 names per sector out of 5
    return p


@pytest.fixture
def rows(synth, policy):
    comps = {t: Company(t, synth.sectors[t], synth.fins[t], synth.closes[t]) for t in synth.sectors}
    return run_screen(comps, ASOF, policy["screen"])


def by(rows):
    return {r["ticker"]: r for r in rows}


# ============================================================ fundamentals

def edgar_fixture():
    """A company whose 10-Qs report cash flow year-to-date only, with a later restatement."""
    def e(tag_rows):
        return {"units": {"USD": tag_rows}}
    ni = [  # three-month income statement values + the 10-K year
        {"start": "2024-01-01", "end": "2024-03-31", "val": 100, "filed": "2024-05-01", "form": "10-Q"},
        {"start": "2024-04-01", "end": "2024-06-30", "val": 110, "filed": "2024-08-01", "form": "10-Q"},
        {"start": "2024-07-01", "end": "2024-09-30", "val": 120, "filed": "2024-11-01", "form": "10-Q"},
        {"start": "2024-01-01", "end": "2024-12-31", "val": 460, "filed": "2025-02-20", "form": "10-K"},
        # restated a year later: must NOT replace the first-filed value
        {"start": "2024-01-01", "end": "2024-03-31", "val": 90, "filed": "2025-05-01", "form": "10-Q"},
    ]
    cfo = [  # year-to-date chain: 3M, 6M, 9M, 12M
        {"start": "2024-01-01", "end": "2024-03-31", "val": 80, "filed": "2024-05-01", "form": "10-Q"},
        {"start": "2024-01-01", "end": "2024-06-30", "val": 200, "filed": "2024-08-01", "form": "10-Q"},
        {"start": "2024-01-01", "end": "2024-09-30", "val": 330, "filed": "2024-11-01", "form": "10-Q"},
        {"start": "2024-01-01", "end": "2024-12-31", "val": 500, "filed": "2025-02-20", "form": "10-K"},
    ]
    eps = [{**r, "val": r["val"] / 100} for r in ni[:4]]
    eq = [{"end": d, "val": 1000, "filed": f, "form": "10-Q"} for d, f in
          [("2024-03-31", "2024-05-01"), ("2024-06-30", "2024-08-01"), ("2024-09-30", "2024-11-01"),
           ("2024-12-31", "2025-02-20")]]
    return {"facts": {"us-gaap": {
        "NetIncomeLoss": e(ni), "NetCashProvidedByUsedInOperatingActivities": e(cfo),
        "EarningsPerShareDiluted": {"units": {"USD/shares": eps}}, "StockholdersEquity": e(eq),
        "LongTermDebt": e([{**x, "val": 300} for x in eq])}}}


def test_edgar_quarters_from_year_to_date_and_q4_from_the_year():
    t = F.edgar_table(edgar_fixture())
    q = t[t["freq"] == "Q"].set_index("period_end")
    assert q.loc["2024-06-30", "cfo"] == 120          # 6M 200 - 3M 80
    assert q.loc["2024-09-30", "cfo"] == 130          # 9M 330 - 6M 200
    assert q.loc["2024-12-31", "cfo"] == 170          # year 500 - 9M 330
    assert q.loc["2024-12-31", "net_income"] == 130   # year 460 - (100+110+120)
    assert q.loc["2024-12-31", "available"] == pd.Timestamp("2025-02-20")


def test_edgar_uses_first_filed_value_not_the_restatement():
    t = F.edgar_table(edgar_fixture())
    q = t[t["freq"] == "Q"].set_index("period_end")
    assert q.loc["2024-03-31", "net_income"] == 100


def test_ttm_is_point_in_time():
    t = F.edgar_table(edgar_fixture())
    assert F.ttm(t, "2025-02-19") is None or F.ttm(t, "2025-02-19")["basis"] != "4 quarters"
    after = F.ttm(t, "2025-02-21")
    assert after["basis"] == "4 quarters" and after["net_income"] == 460


def test_yahoo_table_shapes_and_capex_sign():
    cols = pd.to_datetime(["2025-03-31", "2024-03-31", "2023-03-31"])
    inc = pd.DataFrame({c: [10.0, 1000.0, 1500.0, 50.0] for c in cols},
                       index=["Diluted EPS", "Net Income", "EBIT", "Interest Expense"])
    cf = pd.DataFrame({c: [1200.0, -200.0] for c in cols}, index=["Operating Cash Flow", "Capital Expenditure"])
    bs = pd.DataFrame({c: [8000.0, 2000.0] for c in cols}, index=["Stockholders Equity", "Total Debt"])
    t = F.yahoo_table({"a_inc": inc, "a_cf": cf, "a_bs": bs}, 45, 60)
    assert len(t) == 3 and (t["capex"] == 200).all()
    assert t.iloc[-1]["available"] == pd.Timestamp("2025-03-31") + pd.Timedelta(days=60)


def test_split_adjust_divides_pre_split_eps_once():
    fin = pd.DataFrame({"period_end": pd.to_datetime(["2023-12-31", "2024-12-31"]),
                        "available": pd.to_datetime(["2024-02-01", "2025-02-01"]), "freq": "A",
                        "eps": [10.0, 1.1], "net_income": [1000.0, 1100.0]})
    fin = F.tidy(fin)
    splits = pd.Series([10.0], index=[pd.Timestamp("2024-06-10")])
    adj = split_adjust(fin, splits)
    assert adj["eps"].tolist() == [1.0, 1.1]
    # already restated by the source: the implied share count shows it, so no second division
    fin2 = fin.copy()
    fin2.loc[0, "eps"] = 1.0
    assert split_adjust(fin2, splits)["eps"].tolist() == [1.0, 1.1]


# ============================================================ screen

def test_screen_answers(rows):
    b = by(rows)
    for t in ["GOOD1", "GOOD2", "GOOD3", "GOOD4", "GOOD5"]:
        assert b[t]["eligible"], (t, b[t]["reasons"])
    assert not b["RICH"]["pass"]["valuation"]
    assert not b["LEVER"]["pass"]["balance_sheet"] and b["LEVER"]["pass"]["valuation"]
    assert not b["CASHY"]["pass"]["quality"]


def test_financials_judged_on_roe_not_cash_flow_or_debt(rows):
    b = by(rows)["BANK"]
    assert b["pass"]["quality"] and b["pass"]["balance_sheet"]


def test_missing_data_never_passes(policy):
    m = {"ticker": "X", "sector": "Tech", "financial": False, "pe": 10, "pe_52w_avg": 12, "pe_5y_median": 12,
         "history_years": 6, "eps_growth": 0.05, "fcf_conversion": None, "debt_equity": None, "roe": 0.2}
    r = check(m, policy["screen"], {})
    assert not r["eligible"]
    assert any("not assessed" in x for x in r["reasons"]["quality"] + r["reasons"]["balance_sheet"])
    assert not r["quality_assessed"]


def test_future_results_do_not_change_a_past_screen(synth, policy):
    """No look-ahead: adding a result published after the review date changes nothing."""
    asof = pd.Timestamp("2025-06-02")
    fin = synth.fins["GOOD1"].copy()
    base = Company("GOOD1", "Tech", fin, synth.closes["GOOD1"]).metrics(asof)
    future = pd.DataFrame([{"period_end": pd.Timestamp("2025-06-30"), "available": pd.Timestamp("2025-08-14"),
                            "freq": "Q", "eps": -50.0, "net_income": -5e9, "cfo": -1e9, "capex": 0,
                            "equity": 1e9, "debt": 9e9, "interest": 1e8, "ebit": -1e9}])
    later = Company("GOOD1", "Tech", pd.concat([fin, future]), synth.closes["GOOD1"]).metrics(asof)
    assert base == later


# ============================================================ analyst

def test_analyst_citations_checked_against_the_row(rows):
    r = by(rows)["GOOD1"]
    memo = TemplateAnalyst().memo(r)
    assert check_memo(memo, r) == []
    memo["data_points"][0]["value"] = 99.0
    assert check_memo(memo, r)


def test_malformed_challenge_escalates():
    assert sanitize("approve everything")[0]["action"] == "escalate"
    assert sanitize([{"issue": "x", "action": "approve"}])[0]["action"] == "escalate"


def test_escalated_name_is_not_bought(rows, policy, tmp_path):
    class Escalator(TemplateAnalyst):
        def challenge(self, row):
            return [{"issue": "test", "action": "escalate"}] if row["ticker"] == "GOOD1" else []
    led = Ledger(path=tmp_path, capital=1e6, cash=1e6)
    log = review(ASOF, led, copy.deepcopy(rows), policy, {}, Escalator(), initial=True)
    assert "GOOD1" not in [o["ticker"] for o in log["orders"]]
    assert any(s["ticker"] == "GOOD1" for s in log["skipped"])


# ============================================================ committee

def built(rows, policy, tmp_path, d=ASOF):
    led = Ledger(path=tmp_path, capital=1e6, cash=1e6)
    close = pd.DataFrame({r["ticker"]: [r["price"]] for r in rows if r.get("price")}, index=[d])
    log = review(d, led, copy.deepcopy(rows), policy, {}, TemplateAnalyst(), initial=True)
    execute(d, led, log, close, policy, {r["ticker"]: r["sector"] for r in rows})
    return led, log, close


def test_initial_build_respects_caps_and_does_not_use_budget(rows, policy, tmp_path):
    led, log, _ = built(rows, policy, tmp_path)
    assert len(led.positions) == policy["max_holdings"]
    sectors = pd.Series([p["sector"] for p in led.positions.values()]).value_counts()
    assert sectors.max() <= int(policy["sector_cap"] * policy["max_holdings"])
    assert max(led.weights().values()) <= policy["max_weight"] + 1e-9
    assert led.cash >= policy["cash_buffer"] * led.nav_value() - 1
    assert led.meta.get("rebalances", {}) == {}
    assert abs(led.nav_value() - (led.cash + sum(p["market_value"] for p in led.positions.values()))) < 1e-6


def test_no_trade_when_nothing_triggers(rows, policy, tmp_path):
    led, _, close = built(rows, policy, tmp_path)
    log = review(ASOF + pd.Timedelta(days=90), led, copy.deepcopy(rows), policy, {}, TemplateAnalyst())
    assert log["orders"] == [] and log["outcome"] == "no trade needed"
    assert led.meta.get("rebalances", {}) == {}


def _fail_quality(rows, t):
    rows = copy.deepcopy(rows)
    r = by(rows)[t]
    r["quality_ok"] = False
    r["eligible"] = False
    r["reasons"]["quality"] = ["free cash flow only 10% of net income over 3 years"]
    return rows


def test_one_bad_review_is_a_strike_two_force_a_sale(rows, policy, tmp_path):
    led, _, _ = built(rows, policy, tmp_path)
    t = next(iter(led.positions))
    bad = _fail_quality(rows, t)
    log1 = review(ASOF + pd.Timedelta(days=30), led, bad, policy, {}, TemplateAnalyst())
    assert t not in [o["ticker"] for o in log1["orders"]] and led.positions[t]["strikes"] == 1
    log2 = review(ASOF + pd.Timedelta(days=60), led, copy.deepcopy(bad), policy, {}, TemplateAnalyst())
    sell = [o for o in log2["orders"] if o["ticker"] == t]
    assert sell and sell[0]["kind"] == "forced"


def test_forced_sale_happens_even_when_budget_is_used(rows, policy, tmp_path):
    led, _, _ = built(rows, policy, tmp_path)
    t = next(iter(led.positions))
    led.positions[t]["strikes"] = 1
    d = ASOF + pd.Timedelta(days=30)
    led.meta["rebalances"] = {str(d.year): policy["rebalance"]["max_rebalances_per_year"]}
    log = review(d, led, _fail_quality(rows, t), policy, {}, TemplateAnalyst())
    assert not log["budget"]["available"]
    assert any(o["ticker"] == t and o["action"] == "SELL" for o in log["orders"])
    assert all(o["kind"] == "forced" for o in log["orders"])


def test_drift_rebalance_waits_when_budget_is_used(rows, policy, tmp_path):
    led, _, _ = built(rows, policy, tmp_path)
    t = next(iter(led.positions))
    led.positions[t]["market_value"] *= 2.5   # far outside the drift band
    d = ASOF + pd.Timedelta(days=30)
    led.meta["rebalances"] = {str(d.year): 2}
    log = review(d, led, copy.deepcopy(rows), policy, {}, TemplateAnalyst())
    assert log["orders"] == []
    led.meta["rebalances"] = {}
    log = review(d, led, copy.deepcopy(rows), policy, {}, TemplateAnalyst())
    assert any(o["ticker"] == t and o["action"] == "SELL" and "drifted" in o["reason"] for o in log["orders"])
    assert led.meta["rebalances"][str(d.year)] == 1


def test_young_holding_is_not_sold_for_valuation(rows, policy, tmp_path):
    led, _, _ = built(rows, policy, tmp_path)
    t = next(iter(led.positions))
    hot = copy.deepcopy(rows)
    by(hot)[t]["pe_5y_pct"] = 0.97
    log = review(ASOF + pd.Timedelta(days=100), led, hot, policy, {}, TemplateAnalyst())
    assert t not in [o["ticker"] for o in log["orders"] if o["action"] == "SELL"]
    log = review(ASOF + pd.Timedelta(days=400), led, copy.deepcopy(hot), policy, {}, TemplateAnalyst())
    assert any(o["ticker"] == t and "valuation full" in o["reason"] for o in log["orders"])


def test_pm_veto_and_sell_override(rows, policy, tmp_path):
    led = Ledger(path=tmp_path, capital=1e6, cash=1e6)
    log = review(ASOF, led, copy.deepcopy(rows), policy, {"veto": ["GOOD1"]}, TemplateAnalyst(), initial=True)
    assert "GOOD1" not in [o["ticker"] for o in log["orders"]]


def test_target_weight_capped():
    assert target_weight(5, {"cash_buffer": 0.02, "max_weight": 0.08}) == 0.08
    assert abs(target_weight(20, {"cash_buffer": 0.02, "max_weight": 0.08}) - 0.049) < 1e-9


# ============================================================ end to end

@pytest.fixture
def patched(monkeypatch, policy):
    monkeypatch.setattr(R, "load_policy", lambda m: copy.deepcopy(policy))
    monkeypatch.setattr(R, "load_overrides", lambda m: {})
    return policy


def test_live_first_run_builds_then_daily_runs_only_mark(synth, patched, tmp_path):
    now = dt.datetime(2026, 12, 15, 23, 0, tzinfo=dt.timezone.utc)
    s = R.run_live("us", data=synth, now=now, state_dir=tmp_path, uni=synth.universe())
    assert s["ok"] and s["review"]
    led = Ledger.load(tmp_path / "live", 1e6)
    assert len(led.positions) == patched["max_holdings"]
    assert (tmp_path / "live" / "reviews" / "2026-12-15.json").exists()
    s2 = R.run_live("us", data=synth, now=now, state_dir=tmp_path, uni=synth.universe())
    assert s2["days_booked"] == [] or "nothing new" in s2.get("message", "")


def test_intraday_bar_is_not_booked(synth, patched, tmp_path):
    now = dt.datetime(2026, 12, 15, 15, 0, tzinfo=dt.timezone.utc)   # before the US close
    s = R.run_live("us", data=synth, now=now, state_dir=tmp_path, uni=synth.universe())
    assert "2026-12-15" not in s["days_booked"]


def test_backtest_runs_and_reports_honestly(synth, patched, tmp_path):
    stats = R.run_backtest("us", 3, data=synth, state_dir=tmp_path, uni=synth.universe())
    assert stats["reviews"] >= 10
    assert any("Survivorship" in c for c in stats["caveats"])
    nav = pd.read_csv(tmp_path / "backtest" / "nav.csv")
    led = Ledger.load(tmp_path / "backtest", 1e6)
    assert abs(nav["nav"].iloc[-1] - led.nav_value()) < 1
    reviews = json.loads((tmp_path / "backtest" / "reviews.json").read_text())
    per_year = pd.Series([r["date"][:4] for r in reviews if r["used_budget"]]).value_counts()
    assert per_year.empty or per_year.max() <= patched["rebalance"]["max_rebalances_per_year"]


# ============================================================ forward-looking sources

from wealth.engine import sources as S  # noqa: E402


def test_revision_read_from_yahoo_eps_trend():
    trend = pd.DataFrame({"current": [5.0, 6.0], "90daysAgo": [5.5, 6.1]}, index=["0y", "+1y"])
    out = S.revision_from_trend(trend)
    assert out["eps_revision_90d"] == round(5.0 / 5.5 - 1, 4) and out["eps_next_year"] == 6.0


def test_headlines_keep_only_title_publisher_date():
    news = [{"content": {"title": "T" * 400, "provider": {"displayName": "Reuters"}, "pubDate": "2026-12-01T10:00Z",
                         "body": "long text"}}]
    h = S.headlines(news)
    assert h == [{"title": "T" * 160, "publisher": "Reuters", "date": "2026-12-01"}]


def test_candidate_with_estimates_being_cut_is_not_bought(synth, patched, tmp_path):
    now = dt.datetime(2026, 12, 15, 23, 0, tzinfo=dt.timezone.utc)
    R.run_live("us", data=synth, now=now, state_dir=tmp_path, uni=synth.universe())
    log = json.loads((tmp_path / "live" / "reviews" / "2026-12-15.json").read_text())
    assert "GOOD2" not in [o["ticker"] for o in log["orders"]]
    assert any(s["ticker"] == "GOOD2" and "value trap" in s["why"] for s in log["skipped"])


def test_missing_estimates_block_nothing(rows, policy, tmp_path):
    led = Ledger(path=tmp_path, capital=1e6, cash=1e6)
    log = review(ASOF, led, copy.deepcopy(rows), policy, {}, TemplateAnalyst(), initial=True)
    assert len(log["orders"]) == policy["max_holdings"]


def test_manual_source_overrides_yahoo(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "MANUAL", tmp_path)
    (tmp_path / "us.csv").write_text("ticker,forward_eps,eps_revision_90d,source\nAAA,5,-0.2,MarketScreener export\n")
    rows = [{"ticker": "AAA", "eligible": True, "score": 0.9, "price": 50.0}]
    S.enrich(rows, "us", set(), fetch=lambda t, p: {"forward_pe": 30.0, "eps_revision_90d": 0.05})
    assert rows[0]["forward_pe"] == 10.0 and rows[0]["eps_revision_90d"] == -0.2
    assert rows[0]["estimates_source"] == "MarketScreener export"


# ============================================================ Screener.in exports

from wealth.engine import screener_in as SC  # noqa: E402


def write_screener_export(path, name="Infosys Ltd"):
    """A file laid out like Screener's 'Data Sheet' (figures in Rs crore)."""
    from openpyxl import Workbook
    years = [pd.Timestamp(f"{y}-03-31") for y in range(2015, 2026)]
    quarters = [pd.Timestamp(d) for d in ("2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31")]
    wb = Workbook()
    ws = wb.active
    ws.title = "Data Sheet"
    def put(label, vals=None):
        ws.append([label] + (list(vals) if vals is not None else []))
    put("COMPANY NAME", [name])
    put("")
    put("PROFIT & LOSS")
    put("Report Date", [d.to_pydatetime() for d in years])
    put("Sales", [1000 + 100 * i for i in range(11)])
    put("Depreciation", [20] * 11)
    put("Interest", [10] * 11)
    put("Profit before tax", [210 + 20 * i for i in range(11)])
    put("Tax", [50] * 11)
    put("Net profit", [160 + 20 * i for i in range(11)])
    put("Quarters")
    put("Report Date", [d.to_pydatetime() for d in quarters])
    put("Net profit", [90, 95, 100, 105])
    put("Profit before tax", [120, 125, 130, 135])
    put("Interest", [3, 3, 3, 3])
    put("BALANCE SHEET")
    put("Report Date", [d.to_pydatetime() for d in years])
    put("Equity Share Capital", [10] * 11)
    put("Reserves", [990 + 100 * i for i in range(11)])
    put("Borrowings", [200] * 11)
    put("Net Block", [500 + 30 * i for i in range(11)])
    put("Capital Work in Progress", [50] * 11)
    put("CASH FLOW:")
    put("Report Date", [d.to_pydatetime() for d in years])
    put("Cash from Operating Activity", [180 + 20 * i for i in range(11)])
    put("DERIVED:")
    put("Adjusted Equity Shares in Cr", [10] * 11)
    wb.save(path)


def test_screener_export_becomes_ten_years_of_point_in_time_results(tmp_path):
    f = tmp_path / "INFY.xlsx"
    write_screener_export(f)
    t = SC.screener_table(f)
    a = t[t["freq"] == "A"].set_index("period_end")
    assert len(a) == 11
    last = a.loc["2025-03-31"]
    assert last["eps"] == 36.0                                   # 360 crore / 10 crore shares
    assert last["net_income"] == 360 * 1e7                       # crore -> rupees
    assert last["capex"] == (30 + 0 + 20) * 1e7                  # change in block + CWIP + depreciation
    assert last["equity"] == (10 + 1990) * 1e7 and last["debt"] == 200 * 1e7
    assert last["available"] == pd.Timestamp("2025-03-31") + pd.Timedelta(days=60)
    q = t[t["freq"] == "Q"]
    assert len(q) == 4 and q["eps"].iloc[-1] == 10.5


def test_screener_file_found_by_symbol_or_by_company_name(tmp_path):
    write_screener_export(tmp_path / "INFY.xlsx")
    write_screener_export(tmp_path / "Tata Consultancy.xlsx", name="Tata Consultancy Services Ltd")
    uni = pd.DataFrame({"ticker": ["INFY.NS", "TCS.NS"], "name": ["Infosys Limited", "Tata Consultancy Services Limited"]})
    found = SC.index_files(uni, tmp_path)
    assert found["INFY.NS"].name == "INFY.xlsx" and found["TCS.NS"].name == "Tata Consultancy.xlsx"


def test_screener_history_kept_yahoo_adds_only_newer_periods(tmp_path):
    f = tmp_path / "INFY.xlsx"
    write_screener_export(f)
    s = SC.screener_table(f)
    yahoo = F.tidy(pd.DataFrame([
        {"period_end": "2025-03-31", "available": "2025-05-30", "freq": "A", "eps": 999.0, "net_income": 1.0},
        {"period_end": "2026-03-31", "available": "2026-05-30", "freq": "A", "eps": 40.0, "net_income": 4.0e9}]))
    m = SC.merge(s, yahoo).set_index(["freq", "period_end"])
    assert m.loc[("A", pd.Timestamp("2025-03-31")), "eps"] == 36.0
    assert m.loc[("A", pd.Timestamp("2026-03-31")), "eps"] == 40.0


def test_pledged_promoters_block_a_buy(rows, policy, tmp_path):
    policy["max_promoter_pledge"] = 0.2
    rows = copy.deepcopy(rows)
    by(rows)["GOOD1"]["promoter_pledge_pct"] = 0.35
    led = Ledger(path=tmp_path, capital=1e6, cash=1e6)
    log = review(ASOF, led, rows, policy, {}, TemplateAnalyst(), initial=True)
    assert "GOOD1" not in [o["ticker"] for o in log["orders"]]
    assert any(s["ticker"] == "GOOD1" and "pledged" in s["why"] for s in log["skipped"])


def test_short_price_history_does_not_crash_the_screen(synth, policy):
    """A stock listed (or renamed) under a year ago: no 52-week return, no crash."""
    for n in (250, 251, 252, 253):
        c = Company("NEW", "Tech", synth.fins["GOOD1"], synth.closes["GOOD1"].iloc[-n:])
        m = c.metrics(ASOF)
        assert ("return_52w" in m) == (n >= 253)


def test_company_without_usable_results_is_skipped_not_fatal(synth, policy):
    """A company with no results (or only losses) fails the data step; the review carries on."""
    empty = Company("NODATA", "Tech", F.empty(), synth.closes["GOOD1"])
    assert empty.metrics(ASOF).get("data_issue")
    losses = synth.fins["GOOD1"].copy()
    losses["eps"] = -1.0
    lossy = Company("LOSSY", "Tech", losses, synth.closes["GOOD1"])
    m = lossy.metrics(ASOF)
    assert m.get("pe") is None
    noeps = synth.fins["GOOD1"].copy()
    noeps["eps"] = float("nan")          # results filed, but no EPS reported: the case that crashed live
    noeps_c = Company("NOEPS", "Tech", noeps, synth.closes["GOOD1"])
    assert noeps_c.metrics(ASOF).get("pe") is None
    comps = {"NODATA": empty, "LOSSY": lossy, "NOEPS": noeps_c,
             "GOOD1": Company("GOOD1", "Tech", synth.fins["GOOD1"], synth.closes["GOOD1"])}
    rows = run_screen(comps, ASOF, policy["screen"])
    assert {r["ticker"] for r in rows} == {"NODATA", "LOSSY", "NOEPS", "GOOD1"}
    assert not by(rows)["NODATA"]["eligible"] and not by(rows)["LOSSY"]["eligible"]


# ============================================================ survivorship: point-in-time universe

from wealth.engine import membership as M  # noqa: E402


def test_point_in_time_universe_never_buys_a_company_before_it_joined(synth, patched, tmp_path):
    uni = synth.universe()
    mem = pd.DataFrame({"ticker": uni["ticker"], "start": pd.Timestamp("2010-01-01"), "end": pd.NaT})
    mem.loc[mem["ticker"] == "GOOD1", "start"] = pd.Timestamp("2026-06-01")   # joins late
    mem.loc[mem["ticker"] == "GOOD2", "end"] = pd.Timestamp("2025-01-01")     # leaves early
    stats = R.run_backtest("us", 3, data=synth, state_dir=tmp_path, uni=uni, membership=mem)
    reviews = json.loads((tmp_path / "backtest" / "reviews.json").read_text())
    for r in reviews:
        if r["date"] < "2026-06-01":
            assert "GOOD1" not in r["buys"], r
        if r["date"] >= "2025-01-01":
            assert "GOOD2" not in r["buys"], r
    assert stats["universe"]["point_in_time"]
    nav = pd.read_csv(tmp_path / "backtest" / "nav.csv")
    assert nav["ew_index"].notna().all() and "ew_cagr" in stats


def test_membership_lookup():
    m = pd.DataFrame({"ticker": ["A", "B"], "start": pd.to_datetime(["2015-01-01", "2020-01-01"]),
                      "end": pd.to_datetime([pd.NaT, "2022-01-01"])})
    assert M.members(m, "2019-06-01") == {"A"}
    assert M.members(m, "2021-06-01") == {"A", "B"}
    assert M.members(m, "2022-01-01") == {"A"}          # the day it leaves, it is gone
    assert M.ever(m, "2023-01-01", "2024-01-01") == {"A"}
