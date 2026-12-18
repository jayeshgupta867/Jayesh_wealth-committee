# Your own data sources

Drop a CSV here named `india.csv` or `us.csv` to add estimates from a source you have the rights to use
(a MarketScreener or Screener.in export, a broker terminal, your own research). At each live review it is
merged over the Yahoo Finance values for the same tickers.

| Column | Meaning | Example |
|---|---|---|
| `ticker` | as in `wealth/universe/` (`RELIANCE.NS`, `AAPL`) | `INFY.NS` |
| `forward_eps` | consensus EPS for the next 12 months | `68.5` |
| `eps_next_year` | consensus EPS for next fiscal year | `74.0` |
| `eps_revision_90d` | change in this year's consensus over 90 days (−0.08 = cut 8%) | `-0.03` |
| `target_price` | mean analyst price target | `1850` |
| `promoter_pledge_pct` | share of promoter holding pledged (India; 0.25 = 25%) | `0.04` |
| `note` | one line the analyst will read | `margin guidance cut in Q2 call` |
| `source` | where the numbers came from (shown on the dashboard) | `MarketScreener, 2027-02-15` |

Only `ticker` is required. The backtest never uses these files: they are not point in time.

## Screener.in exports (India: 10+ years of results)

On screener.in, open a company and press **Export to Excel**. Put the file in `wealth/sources/screener/`.
Keep Screener's file name or rename it to the NSE symbol (`RELIANCE.xlsx`); the model matches either.
Every company with an export gets its full consolidated history (profit and loss, balance sheet, cash flow);
Yahoo Finance still adds the newest quarters and covers every company without an export. The longer
history matters most for the backtest and for the 5-year P/E median. Re-export once a year to keep it fresh.
