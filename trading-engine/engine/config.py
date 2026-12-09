from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time


@dataclass
class Config:
    """All tunable settings. Defaults suit the NSE cash/F&O session."""

    # Candle and mood cadence
    timeframe_min: int = 7           # signal candle size
    mood_interval_min: int = 10      # Strategist re-reads the mood this often
    mood_warmup_min: int = 30        # no mood before this much of the session

    # Session clock (bar timestamps are bar START times)
    session_open: time = time(9, 15)
    session_close: time = time(15, 30)
    no_entry_before: time = time(9, 30)
    no_entry_after: time = time(15, 0)
    square_off: time = time(15, 15)
    midday_start: time = time(11, 30)   # only fades allowed in this window
    midday_end: time = time(13, 0)
    no_fade_trend_after: time = time(14, 30)

    # Levels
    opening_range_min: int = 30
    round_step: float = 100.0        # round-number spacing, 0 disables

    # Scheduled news (timestamps); mood is NEWS for the window after each
    news_times: list[datetime] = field(default_factory=list)
    news_window_min: int = 30

    # Risk
    risk_per_trade: float = 1000.0   # rupees lost if the stop is hit
    lot_size: int = 1
    point_value: float = 1.0         # rupees per point per unit
    cost_bps_per_side: float = 1.0   # charges + slippage, 1 bps = 0.01%
    max_trades_per_day: int = 4
    max_daily_loss_r: float = 2.0
    time_stop_candles: int = 3       # exit if trade has not moved by then
    time_stop_min_r: float = 0.5
    min_rr: float = 0.8              # first target must be at least this far
    stop_buffer_atr: float = 0.1

    # Signal selection
    min_score: int = 2
    cooldown_candles: int = 4        # same setup cannot refire sooner
