# Reading the code, step by step

The engine is about 1,800 lines across ten files (most of them docstrings and comments). Read them in the order below: each one uses only what came before it, so nothing appears before it has been explained.

```
policy ──► fundamentals ──► screen ──► analyst ──► sources ──► committee ──► ledger ──► run ──► dashboard
(rules)    (what was known   (steps    (step 4:     (consensus,  (should we     (paper     (daily   (what you
            and when)         0-3)      thesis)      headlines)   trade at all?) portfolio) loop)     see)
```

---

### 1. `wealth/policy/us.json` (5 minutes)

**Start here, before any code.** Every number the model obeys lives in this file: how many stocks, the caps, the screen thresholds, the review dates, the rebalance budget. The engine only reads it.

Look for: `screen` (the thresholds for steps 1 to 3), `rebalance` (the patience rules), `exit` (when a holding must go).

Try: compare it with `india.json`. Same structure, different values: costs, deadlines, review dates.

### 2. `wealth/engine/fundamentals.py` (20 minutes)

**The foundation: what was known, and when.** Every company's results become one table with a column called `available`, the first day the market could have seen the numbers. This single column is what makes the backtest honest.

Read in this order:
1. The module docstring and `COLS`: the shape of the table.
2. `ttm()`: trailing twelve months *as of a date*. Notice the first line: `known(fin, asof)` throws away everything not yet published.
3. `eps_steps()`: EPS as a staircase that steps up on each publication date.
4. Skim `edgar_table()` (US), `yahoo_table()` (India) and `screener_in.py` (Screener.in exports, India's long history). They are plumbing: turning each source's format into the table above. The interesting idea is in `_flow_periods()`: US cash-flow statements are year-to-date, so a quarter is computed as (nine months − six months).

### 3. `wealth/engine/screen.py` (25 minutes)

**Steps 0 to 3: the heart of the idea.**

1. `Company.__init__`: builds the daily P/E history once: price ÷ the EPS staircase.
2. `Company.metrics(asof)`: every number for one company on one date: P/E, its 52-week average, its 5-year median, earnings growth, cash conversion, ROE, debt.
3. `check()`: the four steps, written as plain `if` statements. Every failure adds a sentence to `reasons`; those sentences are what the dashboard shows. Note the rule that a missing number *fails*: "not assessed" is never a pass.
4. `score()`: ranks eligible names (percentile ranks, 40/40/20).
5. `split_adjust()`: a small but important detail. A 10-for-1 split would otherwise make every stock look ten times cheaper.

### 4. `wealth/engine/analyst.py` (10 minutes)

**Step 4: where the AI sits, and how it is fenced in.**

1. `SYSTEM`: the exact prompt. The model is told it drafts and never decides.
2. `check_memo()`: the harness. Every number the model cites must match the screen's row.
3. `sanitize()`: anything malformed becomes an escalation (fail closed).
4. `TemplateAnalyst`: what runs when there is no API key, and always in the backtest.

### 4b. `wealth/engine/sources.py` (10 minutes)

**The forward-looking layer.** Yahoo Finance consensus (forward P/E, 90-day estimate revisions, price targets, headlines) and your own CSV exports in `wealth/sources/`. Read `revision_from_trend()` and `enrich()`. Notice it runs only in live reviews: none of it exists point in time, so the backtest cannot use it.

### 5. `wealth/engine/committee.py` (25 minutes)

**The decision: should this review trade at all?** This is the file that encodes "quarterly, but not as a strict rule".

Read `review()` top to bottom; it follows the docstring's order:
1. Holdings checks: strikes and forced sales.
2. Candidates: sorted by score, filtered by sector cap, estimate cuts and the analyst's challenge (`take()`).
3. Discretionary actions, only `if budget_left`: valuation-full sales, empty slots, swaps, drift.
4. `used_now`: a review consumes the yearly budget only if it did something discretionary.

Then `execute()`: sells first, buys from the cash raised.

### 6. `wealth/engine/ledger.py` (10 minutes)

**The paper portfolio.** Cash plus positions, `mark()` revalues them every day, `buy()`/`sell()` charge costs. The one identity to keep in mind: NAV = cash + market values.

### 6b. `wealth/engine/membership.py` (10 minutes)

**Who was in the index, and when.** The backtest screens only the companies that were members on each review date, so it cannot accidentally use hindsight about which companies would survive. Read `members()` and the module docstring; then open `tools/build_us_membership.py` to see how renames (FB to META) are handled.

### 7. `wealth/engine/run.py` (15 minutes)

**The loop that ties it together.**
- `run_live()`: book every missed trading day; on a review date, screen, review, execute.
- `run_backtest()`: the same functions over past dates, with point-in-time results *and* point-in-time index membership, plus an equal-weight portfolio of the same universe as a yardstick.
- `performance()`: CAGR, volatility, drawdown, turnover, costs.

### 8. `wealth/tests/` (15 minutes)

**The rules, restated as tests.** `synth.py` builds a fake market where every company is designed to fail exactly one step (RICH fails valuation, LEVER the balance sheet, CASHY earnings quality). `test_engine.py` reads like a specification: each test name is a rule.

Try: `python -m pytest wealth/tests -q -k strike`, then change `quality_strikes_to_sell` to 1 in the test's policy and watch it fail.

### 9. `dashboard/market.py` and `.github/workflows/wealth.yml` (10 minutes)

The dashboard only reads `wealth/state/`. The workflow is the schedule: tests first, then the run, then a guard that refuses to commit if anything outside `wealth/state/` changed.

---

## Three exercises that make it click

1. **Follow one company.** Run the tests, then in Python:
   ```python
   from wealth.tests.synth import SynthData
   from wealth.engine.screen import Company
   s = SynthData()
   c = Company("LEVER", "Industrials", s.fins["LEVER"], s.closes["LEVER"])
   c.metrics("2026-12-15")
   ```
   Then pass the result to `check()` and read the reasons.
2. **Feel the patience rule.** Run a backtest, open `wealth/state/us/backtest/reviews.json`, and count reviews that ended with "no trade needed". Set `max_rebalances_per_year` to 4 and compare turnover and costs.
3. **Prove there is no look-ahead.** Read `test_future_results_do_not_change_a_past_screen`: it adds a disastrous result published *after* the review date and checks that nothing changes.
