"""Replay loop: feeds 1-minute bars through Chartist, Strategist and Trade Manager."""
from __future__ import annotations

import os
from datetime import timedelta

from .chartist import Chartist
from .config import Config
from .models import Candle, Signal, Trade
from .strategist import Strategist
from .trade_manager import TradeManager


class Engine:
    def __init__(self, cfg: Config, out_dir: str, snapshots: bool = True):
        self.cfg = cfg
        self.out_dir = out_dir
        self.snap_dir = os.path.join(out_dir, "snapshots")
        self.snapshots = snapshots
        self.chartist = Chartist(cfg)
        self.strategist = Strategist(cfg)
        self.manager = TradeManager(cfg)
        if snapshots:
            os.makedirs(self.snap_dir, exist_ok=True)

    def run(self, days: dict) -> list[Trade]:
        for bars in days.values():
            if bars:
                self.run_day(bars)
        return self.manager.trades

    def run_day(self, bars: list[Candle]) -> None:
        cfg, ch, st, tm = self.cfg, self.chartist, self.strategist, self.manager
        ch.start_day()
        st.start_day(bars[0].ts)
        tm.start_day()
        pending: Signal | None = None

        for n, bar in enumerate(bars):
            last = n == len(bars) - 1
            now = bar.ts + timedelta(minutes=1)          # bar close time

            if pending is not None and tm.can_trade() and ch.bars:
                opened = tm.open_trade(pending, bar)
                if opened:
                    self._snap(opened, "entry")          # before this bar is drawn
            pending = None

            closed = tm.on_bar(bar)
            candle = ch.on_bar(bar, last)
            if ch.minutes_elapsed() % cfg.mood_interval_min == 0:
                st.classify(ch, now)

            if candle is not None:
                if tm.open is not None:
                    closed = closed or tm.on_candle(candle, now)
                if tm.can_trade() and not last:
                    pending = st.on_candle(candle, ch, now)

            if tm.open is not None and (now.time() >= cfg.square_off or last):
                closed = tm.force_exit(bar.close, now, "square-off")
            if closed:
                self._snap(closed, "exit")

    def _snap(self, trade: Trade, phase: str) -> None:
        if not self.snapshots:
            return
        name = f"{trade.entry_ts:%Y%m%d}_{trade.id:03d}_{trade.setup}_{phase}.png"
        self.chartist.snapshot(os.path.join(self.snap_dir, name), trade,
                               self.strategist.day_log, phase)
        trade.snapshots.append(os.path.join("snapshots", name))
