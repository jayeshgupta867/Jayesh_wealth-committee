"""Paper ledger for one market: long-only, cash plus positions, stored as CSV/JSON.

Positions are carried at market value and marked with total-return prices (dividends
reinvested), always as a ratio inside one price download, so splits and dividends never
create fake gains. Identity checked by the tests: NAV = cash + sum of market values.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

POS_COLS = ["ticker", "sector", "entry_date", "cost_basis", "market_value", "last_price",
            "mark_date", "strikes"]
TRADE_COLS = ["date", "ticker", "action", "value", "price", "cost", "reason"]
NAV_COLS = ["date", "nav", "cash", "invested_pct", "n_positions", "bench_close",
            "bench_index", "fund_index", "costs_to_date", "ew_index"]


@dataclass
class Ledger:
    path: Path
    capital: float
    cash: float
    inception: str = ""
    positions: dict = field(default_factory=dict)
    trades: list = field(default_factory=list)
    nav: list = field(default_factory=list)
    meta: dict = field(default_factory=dict)   # rebalances by year, last review, bench start

    @classmethod
    def load(cls, path: Path, capital: float) -> "Ledger":
        path = Path(path)
        m = path / "meta.json"
        if not m.exists():
            return cls(path=path, capital=capital, cash=capital)
        meta = json.loads(m.read_text())
        led = cls(path=path, capital=meta["capital"], cash=meta["cash"], inception=meta.get("inception", ""),
                  meta=meta.get("extra", {}))
        for r in _read(path / "positions.csv"):
            r["strikes"] = int(r.get("strikes") or 0)
            led.positions[r["ticker"]] = r
        led.trades = _read(path / "trades.csv")
        led.nav = _read(path / "nav.csv")
        return led

    def save(self) -> None:
        self.path.mkdir(parents=True, exist_ok=True)
        (self.path / "meta.json").write_text(json.dumps(
            {"capital": self.capital, "cash": self.cash, "inception": self.inception, "extra": self.meta},
            indent=2, default=str))
        pd.DataFrame(list(self.positions.values()), columns=POS_COLS).to_csv(self.path / "positions.csv", index=False)
        pd.DataFrame(self.trades, columns=TRADE_COLS).to_csv(self.path / "trades.csv", index=False)
        pd.DataFrame(self.nav, columns=NAV_COLS).to_csv(self.path / "nav.csv", index=False)

    # ---------------------------------------------------------------- values
    @property
    def last_date(self) -> str | None:
        return self.nav[-1]["date"] if self.nav else None

    def nav_value(self) -> float:
        return self.cash + sum(p["market_value"] for p in self.positions.values())

    def weights(self) -> dict:
        nav = self.nav_value()
        return {t: p["market_value"] / nav for t, p in self.positions.items()} if nav > 0 else {}

    def costs_to_date(self) -> float:
        return float(sum(float(t["cost"]) for t in self.trades))

    # ---------------------------------------------------------------- marking
    def mark(self, d: pd.Timestamp, adj: pd.DataFrame, close: pd.DataFrame) -> list[str]:
        """Revalue every position to date d. A position with no price on d keeps its last
        mark (reported, not guessed). Returns tickers that could not be marked."""
        stale = []
        for t, p in self.positions.items():
            if t not in adj or pd.isna(adj.at[d, t]):
                stale.append(t)
                continue
            prev = pd.Timestamp(p["mark_date"])
            if prev not in adj.index or pd.isna(adj.at[prev, t]):
                stale.append(t)
                continue
            p["market_value"] = float(p["market_value"]) * float(adj.at[d, t] / adj.at[prev, t])
            p["last_price"] = float(close.at[d, t])
            p["mark_date"] = d.strftime("%Y-%m-%d")
        return stale

    def record_nav(self, d: pd.Timestamp, bench_close: float, ew: float | None = None) -> None:
        nav = self.nav_value()
        if not self.meta.get("bench_start"):
            self.meta["bench_start"] = bench_close
            self.inception = self.inception or d.strftime("%Y-%m-%d")
        invested = sum(p["market_value"] for p in self.positions.values())
        self.nav.append({
            "date": d.strftime("%Y-%m-%d"), "nav": round(nav, 2), "cash": round(self.cash, 2),
            "invested_pct": round(invested / nav, 4) if nav else 0, "n_positions": len(self.positions),
            "bench_close": bench_close, "bench_index": round(100 * bench_close / self.meta["bench_start"], 4),
            "fund_index": round(100 * nav / self.capital, 4), "costs_to_date": round(self.costs_to_date(), 2),
            "ew_index": round(100 * ew, 4) if ew is not None else None})

    # ---------------------------------------------------------------- trading
    def buy(self, d, ticker, sector, value, price, bps, reason):
        value = min(value, self.cash / (1 + bps / 1e4))
        if value <= 0:
            return
        cost = value * bps / 1e4
        self.cash -= value + cost
        p = self.positions.get(ticker)
        ds = pd.Timestamp(d).strftime("%Y-%m-%d")
        if p:
            p["market_value"] = float(p["market_value"]) + value
            p["cost_basis"] = float(p["cost_basis"]) + value
        else:
            self.positions[ticker] = {"ticker": ticker, "sector": sector, "entry_date": ds, "cost_basis": value,
                                      "market_value": value, "last_price": price, "mark_date": ds, "strikes": 0}
        self.trades.append({"date": ds, "ticker": ticker, "action": "BUY", "value": round(value, 2),
                            "price": price, "cost": round(cost, 2), "reason": reason})

    def sell(self, d, ticker, value, price, bps, reason):
        p = self.positions[ticker]
        value = min(value, float(p["market_value"]))
        cost = value * bps / 1e4
        self.cash += value - cost
        frac = value / float(p["market_value"]) if float(p["market_value"]) else 1
        p["cost_basis"] = float(p["cost_basis"]) * (1 - frac)
        p["market_value"] = float(p["market_value"]) - value
        if p["market_value"] < 1e-6 * self.capital:
            self.cash += p["market_value"]
            del self.positions[ticker]
        self.trades.append({"date": pd.Timestamp(d).strftime("%Y-%m-%d"), "ticker": ticker,
                            "action": "SELL", "value": round(value, 2), "price": price,
                            "cost": round(cost, 2), "reason": reason})


def _read(f: Path) -> list[dict]:
    if not f.exists() or f.stat().st_size == 0:
        return []
    df = pd.read_csv(f)
    return df.to_dict("records")
