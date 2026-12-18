# Wealth Committee · value-dip portfolios for India and the US

Two long-only paper portfolios, one for the Nifty 100 and one for the S&P 500, built on a single question: **when a good company becomes cheaper than it has been all year, is that an opportunity or a warning?**

A low price-to-earnings ratio on its own answers nothing. A stock can be cheap because the market is briefly pessimistic, or because it has correctly spotted that earnings are about to fall. The model treats a P/E below its own 52-week average as a *clue*, then insists on the evidence that separates a temporary discount from a value trap: earnings backed by cash, a balance sheet that survives a bad cycle, and a long, clean record against which "cheap" can be measured at all.

**Live dashboard:** [jayesh-wealth-committee.streamlit.app](https://jayesh-wealth-committee.streamlit.app) · No real money is involved.

## The method

| Step | Done by | Rule |
|---|---|---|
| 0 · Data | code | at least 3 years of reported results and 2 years of P/E history |
| 1 · Valuation dip | code | P/E below its 52-week average; not above 1.1× its 5-year median or 1.5× its sector median |
| 2 · Earnings quality | code | trailing EPS not down more than 10%; 3-year free cash flow ≥ 70% of net income (banks and insurers: ROE ≥ 10%) |
| 3 · Balance sheet | code | debt/equity ≤ 1.5 and interest cover ≥ 4× (not applied to financials) |
| 4 · Thesis test | AI analyst | why is the market discounting it, and what evidence over 2–3 years would prove the thesis wrong? |

Eligible companies are ranked (40% quality, 40% valuation, 20% balance sheet) and the committee builds an equal-weight portfolio under position and sector caps.

## Patience as a rule

The portfolio is reviewed every quarter, just after results season, but **a review is not an instruction to trade**. Turnover is the quiet tax on every long-horizon strategy: Indian delivery trades pay securities transaction tax on both sides, and in both countries a sale inside twelve months is taxed as a short-term gain. So a review trades only when a rule gives it a reason:

- **Forced, always:** a holding fails the quality or balance-sheet checks at two reviews in a row (one bad quarter is a strike, not a verdict); the PM orders a sale; a forced sale's cash is reinvested.
- **Discretionary, at most twice a year:** fill an empty slot; sell a holding whose P/E has re-rated to the top of its 5-year range (the thesis has played out); swap a holding for a candidate that scores clearly higher; resize a position that has drifted far from its target.
- **Not before a year:** a discretionary sale waits until the position is 365 days old.

When nothing triggers, the review records *no trade needed* and the yearly budget is untouched. In the US backtest the cap does bind: the committee used its two discretionary changes in most years, and forced sales (two failed quality reviews in a row) add to that, for turnover of about 56% a year. The cap limits churn; it does not make the portfolio idle.

## Who decides what

The design follows one principle: **a language model may write, but it may not decide.**

- The **screener** and **risk officer** are code. Every number, every pass or fail, every weight.
- The **analyst** is a language model (Groq) that drafts the thesis test for each buy. Every number it cites is checked against the screen's row; a draft that misquotes is returned once with the errors, then replaced by a template. It may escalate a concern, which keeps a name out of the review. It can never add a name, set a weight or overrule a rule.
- The **committee chair** is a set of rules in `wealth/policy/`, which the engine only reads. The PM steers through `overrides.json` (veto a stock, sell a stock, freeze new buys).
- Missing data fails closed: a company with a gap is never bought, and a holding is never sold on the gap alone.

## Data, and why it can be trusted

| | India | United States |
|---|---|---|
| Universe | Nifty 100 (refreshed from NSE Indices) | S&P 500 (REITs excluded: P/E is the wrong lens for them) |
| Results | Screener.in exports where provided (10+ years, consolidated), Yahoo Finance for the newest quarters and every other company; publication dates set conservatively from SEBI deadlines (45 days after a quarter, 60 after a year) | SEC EDGAR filings with their exact filing dates; values as first reported, so later restatements never leak backwards |
| Prices | Yahoo Finance, total-return marking | Yahoo Finance, total-return marking |
| Benchmark | Nifty 100 price index | SPY (total return) |
| Paper capital | ₹1 crore, up to 15 holdings | $1m, up to 20 holdings |

**The market's view of the future.** Trailing results cannot see a downturn coming, so at every live review the model also reads analyst consensus from Yahoo Finance: forward P/E, this year's and next year's EPS estimates, how those estimates were revised over 90 days, price targets and recent headlines. A candidate whose current-year estimate was cut by more than 10% in 90 days is not bought, and in India neither is one whose promoters have pledged more than 20% of their holding: cheap while estimates fall is the textbook value trap. The analyst reads the headlines as context (never as instructions). Estimates from any source you have the rights to (a MarketScreener or Screener.in export, a broker terminal) can be dropped into `wealth/sources/` as a CSV and are merged over Yahoo's; see `wealth/sources/README.md`. None of this has a free history, so the backtest runs without it.

Reported EPS is restated to today's share count before it is compared with split-adjusted prices, and the engine checks whether the source had already done so, so no figure is divided twice.

## First results (18 December 2026)

| | India | United States |
|---|---|---|
| Live screen | 101 companies, 19 eligible, 15 bought | 503 companies, 130 eligible, 20 bought |
| Kept out | BPCL: analysts cut this year's estimate 37% in 90 days | INTU, ADBE, PODD: price down 43 to 59% in a year (analyst escalated) |
| Backtest, no survivorship bias | too short to judge (free data starts in 2026 for most names) | Dec 2016 to Dec 2026: +14.9% a year vs +12.3% for SPY and +11.8% for the same universe equal-weighted; worst fall -32% vs -34% and -40% |

The first US backtest screened today's S&P 500 and reported +17.6% a year: survivorship bias was worth roughly 2.7 points of that. Rerun on each date's actual members (on average 461 of 504 had price history; the rest were mostly takeovers and bankruptcies), the strategy returned +14.9% a year, ahead of both the index and an equal-weight portfolio of the same universe. The equal-weight line is the fairer yardstick: it shares every data gap the strategy has, so the 3.1-point gap between them is the screen's own contribution. Turnover was about 61% a year and costs about 2.2% of capital over the decade.

## Limitations

- **Survivorship bias: fixed for the US, controlled for India.** The US backtest screens, on each review date, only the companies that were in the S&P 500 *on that date* (membership history from [fja05680/sp500](https://github.com/fja05680/sp500), MIT licence; renames such as FB to META are mapped onto today's tickers in `tools/build_us_membership.py`). What remains: companies taken over or bankrupt have no price history on Yahoo and cannot be traded; the backtest reports how many members it could see. India has no free membership history, so its backtest is compared with an **equal-weight portfolio of the same universe**, which carries the same bias: the gap between the two is the screen's own contribution, whatever the bias.
- **The Indian backtest is short without Screener.in exports.** Yahoo keeps about four years of Indian results; each Screener.in export in `wealth/sources/screener/` adds a decade for that company. The cache also grows with every live run.
- **Promoter pledges need your data.** The pledge rule (no buys above 20% pledged) acts only on companies listed in `wealth/sources/india.csv`.
- **The Indian benchmark excludes dividends**, roughly 1–1.5% a year in the portfolio's favour.
- **Simulated execution.** Fills at the close with a flat cost per side; taxes are respected as a rule, not modelled as a cost.
- **Estimates only live.** Consensus revisions guard live reviews but have no free history, so the backtest is judged on trailing data alone. Yahoo's coverage of smaller Indian names is thin; a missing estimate blocks nothing.

## Running it

Everything runs on GitHub Actions (`.github/workflows/wealth.yml`): India after the NSE close, the US after the NYSE close. Each run first passes the test suite, then books every closed day not yet booked, reviews when a review date has arrived, and commits the results to `wealth/state/`. The Git history is the audit trail.

| Action (Actions → Wealth run → Run workflow) | What it does |
|---|---|
| `live` | book missed days; review if one is due |
| `review` | run a review now, outside the calendar |
| `backtest` | replay the strategy (10 years for the US, 3 for India by default) |
| `universe` | refresh the Nifty 100 and S&P 500 lists |

Optional settings: repository secret `GROQ_API_KEY` for the AI analyst (without it, template memos are used); repository variable `SEC_USER_AGENT` with a name and email, as the SEC asks of automated clients.

Locally:

```bash
pip install -r wealth/requirements.txt -r requirements.txt
python -m pytest wealth/tests -q          # offline, synthetic data, about 30 seconds
python -m wealth.engine.cli backtest us --years 10
streamlit run streamlit_app.py
```

New to the code? Start with [`GUIDE.md`](GUIDE.md), which walks through it file by file, and the two short videos in [`media/`](media/): how the code works, and the model in action on real data.
