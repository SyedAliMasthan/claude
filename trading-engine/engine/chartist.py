"""Chartist: builds candles, marks levels, detects events, draws snapshots."""
from __future__ import annotations

from collections import deque
from datetime import datetime

from .config import Config
from .models import Candle, Event, Level


class Chartist:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._tr: deque[float] = deque(maxlen=14)   # true ranges, carried across days
        self._prev_close: float | None = None
        self.prev_day: dict | None = None           # high, low, close of last session
        self._reset_day()

    # ------------------------------------------------------------------ day
    def _reset_day(self) -> None:
        self.bars: list[Candle] = []                # 1-minute bars today
        self.candles: list[Candle] = []             # completed signal candles today
        self.vwap_1m: list[float] = []
        self.vwap_c: list[float] = []               # VWAP at each signal candle close
        self.ema_c: list[float] = []                # EMA20 of signal closes
        self.events: list[Event] = []
        self.first15: Candle | None = None
        self.or_high: float | None = None
        self.or_low: float | None = None
        self._bucket: list[Candle] = []
        self._pv = 0.0
        self._v = 0.0
        self._tp_sum = 0.0
        self._touch: dict[str, tuple[int, int]] = {}   # level key -> (tests, last idx)

    def start_day(self) -> None:
        if self.bars:
            self.prev_day = {
                "high": max(b.high for b in self.bars),
                "low": min(b.low for b in self.bars),
                "close": self.bars[-1].close,
            }
        self._reset_day()

    # ----------------------------------------------------------------- bars
    def on_bar(self, bar: Candle, last_of_session: bool = False) -> Candle | None:
        """Feed one 1-minute bar. Returns a signal candle when one completes."""
        self.bars.append(bar)
        tp = (bar.high + bar.low + bar.close) / 3
        self._pv += tp * bar.volume
        self._v += bar.volume
        self._tp_sum += tp
        vwap = self._pv / self._v if self._v > 0 else self._tp_sum / len(self.bars)
        self.vwap_1m.append(vwap)

        n = len(self.bars)
        if n == 15:
            f = self.bars
            self.first15 = Candle(f[0].ts, f[0].open, max(b.high for b in f),
                                  min(b.low for b in f), f[-1].close)
        if n == self.cfg.opening_range_min:
            self.or_high = max(b.high for b in self.bars)
            self.or_low = min(b.low for b in self.bars)

        self._bucket.append(bar)
        if n % self.cfg.timeframe_min != 0 and not last_of_session:
            return None
        b = self._bucket
        self._bucket = []
        c = Candle(
            ts=b[0].ts, open=b[0].open, high=max(x.high for x in b),
            low=min(x.low for x in b), close=b[-1].close,
            volume=sum(x.volume for x in b), oi=b[-1].oi, straddle=b[-1].straddle,
        )
        ref = self._prev_close if self._prev_close is not None else c.open
        self._tr.append(max(c.high - c.low, abs(c.high - ref), abs(c.low - ref)))
        self._prev_close = c.close
        self.candles.append(c)
        self.vwap_c.append(vwap)
        k = 2 / 21
        self.ema_c.append(c.close if not self.ema_c else self.ema_c[-1] + k * (c.close - self.ema_c[-1]))
        self._detect(c)
        return c

    # ------------------------------------------------------------ indicators
    @property
    def atr(self) -> float:
        if not self._tr:
            return 0.0
        return sum(self._tr) / len(self._tr)

    @property
    def vwap(self) -> float:
        return self.vwap_1m[-1]

    @property
    def day_high(self) -> float:
        return max(b.high for b in self.bars)

    @property
    def day_low(self) -> float:
        return min(b.low for b in self.bars)

    def minutes_elapsed(self) -> int:
        return len(self.bars)

    # ---------------------------------------------------------------- levels
    def levels(self, lo: float | None = None, hi: float | None = None) -> list[Level]:
        """Levels known right now. lo/hi add round numbers inside that span."""
        out: list[Level] = []
        if self.prev_day:
            out += [Level("pdh", self.prev_day["high"]), Level("pdl", self.prev_day["low"]),
                    Level("pdc", self.prev_day["close"])]
        if self.or_high is not None:
            out += [Level("orh", self.or_high), Level("orl", self.or_low)]
        i = len(self.candles) - 1
        prior = self.candles[: max(0, i - 2)]
        if len(prior) >= 4:
            hi_i = max(range(len(prior)), key=lambda j: prior[j].high)
            lo_i = min(range(len(prior)), key=lambda j: prior[j].low)
            if i - hi_i >= 5:
                out.append(Level("hod", prior[hi_i].high))
            if i - lo_i >= 5:
                out.append(Level("lod", prior[lo_i].low))
        step = self.cfg.round_step
        if step and lo is not None and hi is not None:
            m = (int(lo // step) + 1) * step
            while m < hi:
                out.append(Level("round", m))
                m += step
        return out

    def tests(self, level: Level) -> int:
        return self._touch.get(self._key(level), (0, 0))[0]

    @staticmethod
    def _key(level: Level) -> str:
        return f"{level.name}:{level.price:.1f}"

    # ---------------------------------------------------------------- events
    def _detect(self, c: Candle) -> None:
        """Find sweeps: a poke through a level that closes back within 3 candles."""
        cs = self.candles
        i = len(cs) - 1
        window = cs[max(0, i - 2): i + 1]
        w_lo = min(x.low for x in window)
        w_hi = max(x.high for x in window)
        tol = 0.15 * self.atr

        for lv in self.levels(w_lo, w_hi):
            key = self._key(lv)
            tests, last = self._touch.get(key, (0, -10))
            if c.high >= lv.price - tol and c.low <= lv.price + tol and i - last > 2:
                tests += 1
            if c.high >= lv.price - tol and c.low <= lv.price + tol:
                last = i
            self._touch[key] = (tests, last)

            for kind in ("sweep_up", "sweep_down"):
                if any(e.kind == kind and e.level.name == lv.name
                       and abs(e.level.price - lv.price) < 1e-6 and i - e.idx <= 2
                       for e in self.events):
                    continue
                ext = self._sweep(kind, lv.price, i)
                if ext is not None:
                    self.events.append(Event(kind, i, lv, ext))

    def _sweep(self, kind: str, price: float, i: int) -> float | None:
        cs = self.candles
        c = cs[i]
        up = kind == "sweep_up"
        closed_back = c.close < price if up else c.close > price
        if not closed_back:
            return None
        for j in range(i, max(-1, i - 3), -1):
            started_inside = cs[j].open < price if up else cs[j].open > price
            stayed_out = all((x.close > price) if up else (x.close < price) for x in cs[j:i])
            if started_inside and stayed_out:
                seg = cs[j: i + 1]
                ext = max(x.high for x in seg) if up else min(x.low for x in seg)
                if (ext > price) if up else (ext < price):
                    return ext
                return None
        return None

    def recent_events(self, kind: str, within: int) -> list[Event]:
        i = len(self.candles) - 1
        return [e for e in self.events if e.kind == kind and 0 <= i - e.idx <= within]

    # ---------------------------------------------------------------- pivots
    def pivot_highs(self) -> list[tuple[int, float]]:
        cs = self.candles
        return [(k, cs[k].high) for k in range(2, len(cs) - 1)
                if cs[k].high > max(cs[k - 1].high, cs[k - 2].high) and cs[k].high >= cs[k + 1].high]

    def pivot_lows(self) -> list[tuple[int, float]]:
        cs = self.candles
        return [(k, cs[k].low) for k in range(2, len(cs) - 1)
                if cs[k].low < min(cs[k - 1].low, cs[k - 2].low) and cs[k].low <= cs[k + 1].low]

    # ------------------------------------------------------------- snapshots
    def snapshot(self, path: str, trade, mood_log: list[tuple[datetime, str]], phase: str) -> str:
        from .charts import draw_snapshot
        return draw_snapshot(self, path, trade, mood_log, phase)
