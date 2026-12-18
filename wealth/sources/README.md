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
| `note` | one line the analyst will read | `margin guidance cut in Q2 call` |
| `source` | where the numbers came from (shown on the dashboard) | `MarketScreener, 2027-02-15` |

Only `ticker` is required. The backtest never uses these files: they are not point in time.
