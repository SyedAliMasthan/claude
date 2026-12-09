"""Trade Manager: sizing, stops, targets, time stop and daily limits."""
from __future__ import annotations

from datetime import datetime

from .config import Config
from .models import Candle, Signal, Trade


class TradeManager:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.trades: list[Trade] = []
        self.open: Trade | None = None
        self.skipped: list[tuple[datetime, str, str]] = []
        self.day_r = 0.0
        self.day_trades = 0

    def start_day(self) -> None:
        self.day_r = 0.0
        self.day_trades = 0

    def can_trade(self) -> bool:
        return (self.open is None and self.day_trades < self.cfg.max_trades_per_day
                and self.day_r > -self.cfg.max_daily_loss_r)

    # ----------------------------------------------------------------- entry
    def open_trade(self, s: Signal, bar: Candle) -> Trade | None:
        """Fill a signal at the open of the bar after the signal candle."""
        cfg = self.cfg
        entry = bar.open
        risk = s.side * (entry - s.stop)
        if risk <= 0:
            return self._skip(bar.ts, s.setup, "opened beyond the stop")
        if s.side * (s.targets[0] - entry) < cfg.min_rr * risk:
            return self._skip(bar.ts, s.setup, "first target too close for the risk")
        qty = int(cfg.risk_per_trade / (risk * cfg.point_value)) // cfg.lot_size * cfg.lot_size
        if qty < cfg.lot_size:
            return self._skip(bar.ts, s.setup, "stop too wide for the risk budget")
        t = Trade(id=len(self.trades) + 1, setup=s.setup, side=s.side, mood=s.mood,
                  score=s.score, reasons=s.reasons, level=s.level, entry_ts=bar.ts,
                  entry=entry, stop_initial=s.stop, stop=s.stop, targets=list(s.targets),
                  qty=qty, invalidate=s.invalidate)
        self.trades.append(t)
        self.open = t
        self.day_trades += 1
        return t

    def _skip(self, ts: datetime, setup: str, why: str) -> None:
        self.skipped.append((ts, setup, why))
        return None

    # ------------------------------------------------------------ management
    def on_bar(self, bar: Candle) -> Trade | None:
        """Check stop and targets on a 1-minute bar. Stop is checked first."""
        t = self.open
        if t is None:
            return None
        s = t.side
        if s * (bar.low if s > 0 else bar.high) <= s * t.stop:
            px = min(t.stop, bar.open) if s > 0 else max(t.stop, bar.open)
            return self._exit(t, t.remaining, px, "breakeven stop" if t.t1_hit else "stop", bar.ts)
        reach = bar.high if s > 0 else bar.low
        if not t.t1_hit and s * reach >= s * t.targets[0]:
            t.t1_hit = True
            if len(t.targets) == 1:
                return self._exit(t, t.remaining, t.targets[0], "target 1", bar.ts)
            self._exit(t, 0.5, t.targets[0], "target 1", bar.ts)
            t.stop = t.entry                          # rest of the position is now free
        if t.t1_hit and len(t.targets) > 1 and s * reach >= s * t.targets[1]:
            return self._exit(t, t.remaining, t.targets[1], "target 2", bar.ts)
        return None

    def on_candle(self, c: Candle, now: datetime) -> Trade | None:
        """Checks that run once per completed signal candle."""
        t = self.open
        if t is None:
            return None
        cfg = self.cfg
        t.candles_held += 1
        if t.invalidate is not None:
            beyond = t.side * (c.close - t.invalidate) < 0
            t.closes_beyond_invalidate = t.closes_beyond_invalidate + 1 if beyond else 0
            if t.closes_beyond_invalidate >= 2:
                return self._exit(t, t.remaining, c.close, "invalidated", now, at_close=True)
        if t.candles_held == cfg.time_stop_candles and not t.t1_hit:
            if t.side * (c.close - t.entry) / t.risk_points < cfg.time_stop_min_r:
                return self._exit(t, t.remaining, c.close, "time stop", now, at_close=True)
        return None

    def force_exit(self, price: float, now: datetime, reason: str) -> Trade | None:
        if self.open is None:
            return None
        return self._exit(self.open, self.open.remaining, price, reason, now, at_close=True)

    # ------------------------------------------------------------------ exit
    def _exit(self, t: Trade, frac: float, px: float, reason: str, ts: datetime,
              at_close: bool = False) -> Trade | None:
        from datetime import timedelta
        when = ts - timedelta(minutes=1) if at_close else ts   # store bar start time
        t.fills.append((frac, px, reason, when))
        t.remaining -= frac
        if t.is_open:
            return None
        cost_rate = self.cfg.cost_bps_per_side / 1e4
        gross = sum(f * t.side * (p - t.entry) for f, p, _, _ in t.fills)
        cost = cost_rate * (t.entry + sum(f * p for f, p, _, _ in t.fills))
        t.r_multiple = (gross - cost) / t.risk_points
        t.pnl = (gross - cost) * t.qty * self.cfg.point_value
        t.exit_ts = ts
        t.exit_reason = reason
        self.day_r += t.r_multiple
        self.open = None
        return t
