#!/usr/bin/env python3
"""Replay 1-minute candles through the engine and write a trade journal."""
from __future__ import annotations

import argparse
from datetime import datetime

from engine.config import Config
from engine.data import load_csv, synthetic_days
from engine.engine import Engine
from engine.report import summarize, write_report


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--csv", help="1-minute candles: timestamp,open,high,low,close[,volume,oi,straddle]")
    ap.add_argument("--synthetic-days", type=int, default=20, help="made-up days if no --csv")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="out")
    ap.add_argument("--timeframe", type=int, default=7, help="signal candle minutes (5 or 7)")
    ap.add_argument("--mood-interval", type=int, default=10, help="minutes between mood checks")
    ap.add_argument("--risk", type=float, default=1000.0, help="rupees risked per trade")
    ap.add_argument("--lot-size", type=int, default=1)
    ap.add_argument("--round-step", type=float, default=100.0)
    ap.add_argument("--cost-bps", type=float, default=1.0, help="cost per side in basis points")
    ap.add_argument("--news", action="append", default=[],
                    help="news time, e.g. '2026-02-06 10:00' (repeatable)")
    ap.add_argument("--no-snapshots", action="store_true")
    a = ap.parse_args()

    cfg = Config(timeframe_min=a.timeframe, mood_interval_min=a.mood_interval,
                 risk_per_trade=a.risk, lot_size=a.lot_size, round_step=a.round_step,
                 cost_bps_per_side=a.cost_bps,
                 news_times=[datetime.fromisoformat(n) for n in a.news])
    if a.csv:
        days, note = load_csv(a.csv, cfg), ""
    else:
        days = synthetic_days(a.synthetic_days, cfg, a.seed)
        note = ("SYNTHETIC DATA: these candles are randomly generated. "
                "The results show that the engine runs, not that any setup makes money.")

    eng = Engine(cfg, a.out, snapshots=not a.no_snapshots)
    trades = eng.run(days)
    df = write_report(trades, eng.strategist.mood_log, eng.manager.skipped, a.out, note)

    print(f"Days: {len(days)}   Trades: {len(df)}   Skipped signals: {len(eng.manager.skipped)}")
    if note:
        print(note)
    if not df.empty:
        print(f"Win rate {round((df.r > 0).mean() * 100)}%   avg {df.r.mean():+.2f}R   "
              f"total {df.r.sum():+.2f}R\n")
        print(summarize(df, "setup").to_string(), "\n")
        print(summarize(df, "mood").to_string())
    print(f"\nJournal: {a.out}/report.html   trades: {a.out}/trades.csv   charts: {a.out}/snapshots/")


if __name__ == "__main__":
    main()
