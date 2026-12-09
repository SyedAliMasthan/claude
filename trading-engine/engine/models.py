from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class Mood(str, Enum):
    UNCLEAR = "UNCLEAR"
    TREND_UP = "TREND_UP"
    TREND_DOWN = "TREND_DOWN"
    RANGE = "RANGE"
    NEWS = "NEWS"


@dataclass
class Candle:
    ts: datetime            # start time
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    oi: float | None = None
    straddle: float | None = None

    @property
    def range(self) -> float:
        return self.high - self.low

    @property
    def mid(self) -> float:
        return (self.high + self.low) / 2

    @property
    def bullish(self) -> bool:
        return self.close > self.open


@dataclass
class Level:
    name: str               # pdh, pdl, pdc, orh, orl, hod, lod, round
    price: float


@dataclass
class Event:
    kind: str               # sweep_up, sweep_down
    idx: int                # signal-candle index where it completed
    level: Level
    extreme: float          # furthest price reached beyond the level


@dataclass
class Signal:
    ts: datetime
    setup: str
    side: int               # +1 long, -1 short
    entry: float            # reference price (signal candle close)
    stop: float
    targets: list[float]
    mood: Mood
    score: int = 0
    reasons: list[str] = field(default_factory=list)
    level: str = ""
    invalidate: float | None = None   # exit after 2 closes beyond this


@dataclass
class Trade:
    id: int
    setup: str
    side: int
    mood: Mood
    score: int
    reasons: list[str]
    level: str
    entry_ts: datetime
    entry: float
    stop_initial: float
    stop: float
    targets: list[float]
    qty: int
    invalidate: float | None = None
    remaining: float = 1.0
    fills: list[tuple[float, float, str, datetime]] = field(default_factory=list)
    candles_held: int = 0
    closes_beyond_invalidate: int = 0
    t1_hit: bool = False
    exit_ts: datetime | None = None
    exit_reason: str = ""
    r_multiple: float = 0.0
    pnl: float = 0.0
    snapshots: list[str] = field(default_factory=list)

    @property
    def risk_points(self) -> float:
        return abs(self.entry - self.stop_initial)

    @property
    def is_open(self) -> bool:
        return self.remaining > 1e-9
