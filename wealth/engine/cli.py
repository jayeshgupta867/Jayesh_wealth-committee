"""Command line:  python -m wealth.engine.cli live us
                  python -m wealth.engine.cli review india      (review now, outside the calendar)
                  python -m wealth.engine.cli backtest us --years 10
                  python -m wealth.engine.cli universe india
"""
from __future__ import annotations

import argparse
import json
import sys

from .prices import DataError
from .run import STATE, _write_json, run_backtest, run_live
from .universe import refresh


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="wealth")
    p.add_argument("action", choices=["live", "review", "backtest", "universe"])
    p.add_argument("market", choices=["india", "us", "both"])
    p.add_argument("--years", type=int, default=None)
    a = p.parse_args(argv)
    markets = ["india", "us"] if a.market == "both" else [a.market]
    code = 0
    for m in markets:
        try:
            if a.action == "universe":
                print(refresh(m))
            elif a.action == "backtest":
                years = a.years or (10 if m == "us" else 3)
                print(json.dumps(run_backtest(m, years), indent=2))
            else:
                print(json.dumps(run_live(m, force_review=a.action == "review"), indent=2))
        except DataError as exc:
            # fail closed: nothing is booked, the reason is shown on the dashboard
            print(f"[{m}] no run: {exc}")
            _write_json(STATE / m / "status.json", {"market": m, "ok": False, "message": f"no run: {exc}"})
            code = 1
    return code


if __name__ == "__main__":
    sys.exit(main())
