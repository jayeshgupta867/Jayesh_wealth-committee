"""Daily prices from Yahoo Finance.

Three series per ticker, each a DataFrame (index: dates, columns: tickers):
- close: split-adjusted close, the price used for P/E and for fills
- adj:   split- and dividend-adjusted close, used to mark positions (total return)
- volume
plus the split history, used to put reported EPS on today's share basis.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd


class DataError(Exception):
    """Prices are missing: the run stops and nothing trades."""


@dataclass
class Prices:
    close: pd.DataFrame
    adj: pd.DataFrame
    volume: pd.DataFrame
    splits: dict = field(default_factory=dict)   # ticker -> Series of split ratios by date

    def upto(self, d) -> "Prices":
        d = pd.Timestamp(d)
        return Prices(self.close.loc[:d], self.adj.loc[:d], self.volume.loc[:d], self.splits)


def download(tickers: list[str], period: str = "7y", chunk: int = 100) -> Prices:
    import yfinance as yf

    closes, adjs, vols, splits = [], [], [], {}
    for i in range(0, len(tickers), chunk):
        part = tickers[i:i + chunk]
        raw = yf.download(part, period=period, auto_adjust=False, actions=True, progress=False,
                          threads=True, group_by="column")
        if raw is None or raw.empty:
            continue
        def col(name):
            c = raw[name]
            return c.to_frame(part[0]) if isinstance(c, pd.Series) else c

        closes.append(col("Close"))
        adjs.append(col("Adj Close") if "Adj Close" in raw else col("Close"))
        vols.append(col("Volume"))
        if "Stock Splits" in raw:
            for t, s in col("Stock Splits").items():
                s = s[s.fillna(0) > 0]
                if len(s):
                    splits[t] = s
    if not closes:
        raise DataError("Yahoo returned no prices")
    close = pd.concat(closes, axis=1)
    keep = close.dropna(how="all").index
    close = close.loc[keep]
    close.index = pd.to_datetime(close.index).tz_localize(None).normalize()
    adj = pd.concat(adjs, axis=1).loc[keep]
    adj.index = close.index
    vol = pd.concat(vols, axis=1).loc[keep]
    vol.index = close.index
    return Prices(close, adj, vol, splits)


def validate(prices: Prices, tickers: list[str], benchmark: str, max_missing: float = 0.2) -> list[str]:
    """Fail closed if the benchmark or too many names are missing. Returns the missing names."""
    last = prices.adj.iloc[-1] if len(prices.adj) else pd.Series(dtype=float)
    missing = [t for t in tickers if t not in last.index or pd.isna(last.get(t))]
    if benchmark in missing:
        raise DataError(f"benchmark {benchmark} missing on the latest date")
    if len(missing) > max_missing * len(tickers):
        raise DataError(f"{len(missing)} of {len(tickers)} tickers missing on the latest date")
    return missing
