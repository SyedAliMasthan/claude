"""Loading 1-minute candles from CSV, and a synthetic generator for demos."""
from __future__ import annotations

import math
import random
from collections import OrderedDict
from datetime import date, datetime, timedelta

import pandas as pd

from .config import Config
from .models import Candle


def load_csv(path: str, cfg: Config) -> "OrderedDict[date, list[Candle]]":
    """Read 1-minute candles.

    Required columns: timestamp, open, high, low, close.
    Optional columns: volume, oi, straddle.
    Timestamps are bar start times in exchange local time.
    """
    df = pd.read_csv(path)
    df.columns = [c.strip().lower() for c in df.columns]
    missing = {"timestamp", "open", "high", "low", "close"} - set(df.columns)
    if missing:
        raise ValueError(f"{path}: missing columns {sorted(missing)}")
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df = df.sort_values("timestamp")
    t = df["timestamp"].dt.time
    df = df[(t >= cfg.session_open) & (t < cfg.session_close)]

    days: OrderedDict[date, list[Candle]] = OrderedDict()
    for row in df.itertuples(index=False):
        def opt(name):
            v = getattr(row, name, None)
            return None if v is None or pd.isna(v) else float(v)

        c = Candle(
            ts=row.timestamp.to_pydatetime(),
            open=float(row.open), high=float(row.high),
            low=float(row.low), close=float(row.close),
            volume=opt("volume") or 0.0, oi=opt("oi"), straddle=opt("straddle"),
        )
        days.setdefault(c.ts.date(), []).append(c)
    return days


def synthetic_days(n_days: int, cfg: Config, seed: int = 7,
                   start_price: float = 25000.0) -> "OrderedDict[date, list[Candle]]":
    """Random 1-minute sessions mixing trend, range and gap days.

    This is made-up data for checking that the engine runs. Results on it
    say nothing about any real market.
    """
    rng = random.Random(seed)
    days: OrderedDict[date, list[Candle]] = OrderedDict()
    day = date(2026, 1, 5)
    price = start_price
    n_bars = int((datetime.combine(day, cfg.session_close)
                  - datetime.combine(day, cfg.session_open)).total_seconds() // 60)
    sigma = 0.00042

    while len(days) < n_days:
        if day.weekday() >= 5:
            day += timedelta(days=1)
            continue
        kind = rng.choices(["trend_up", "trend_down", "range", "gap_fade"],
                           weights=[2, 2, 4, 1])[0]
        gap = rng.gauss(0, 0.002)
        if kind == "gap_fade":
            gap = rng.choice([-1, 1]) * rng.uniform(0.004, 0.007)
        price *= 1 + gap
        anchor = price
        drift = {"trend_up": 0.008, "trend_down": -0.008}.get(kind, 0.0) / n_bars
        if kind == "gap_fade":
            drift = -math.copysign(0.005, gap) / n_bars
        bars: list[Candle] = []
        ts = datetime.combine(day, cfg.session_open)
        for i in range(n_bars):
            u = i / n_bars
            vol_shape = 1.6 - 2.4 * u * (1 - u) * 2      # busier at open/close
            step = rng.gauss(drift, sigma * vol_shape)
            if kind == "range":
                step += -0.012 * (price - anchor) / anchor
            if rng.random() < 0.004:                      # occasional spike
                step += rng.choice([-1, 1]) * sigma * rng.uniform(4, 8)
            o = price
            c = o * (1 + step)
            wick = abs(rng.gauss(0, sigma * 0.6)) * o
            h = max(o, c) + wick
            l = min(o, c) - abs(rng.gauss(0, sigma * 0.6)) * o
            v = max(1.0, rng.gauss(1000, 250) * vol_shape * (1 + 40 * abs(step) / sigma / 40))
            bars.append(Candle(ts, round(o, 2), round(h, 2), round(l, 2), round(c, 2), round(v)))
            price = c
            ts += timedelta(minutes=1)
        days[day] = bars
        day += timedelta(days=1)
    return days
