"""Strategist: reads the market mood and picks which setup may trade."""
from __future__ import annotations

from datetime import datetime, timedelta

from .chartist import Chartist
from .config import Config
from .models import Candle, Mood, Signal

TREND = (Mood.TREND_UP, Mood.TREND_DOWN)

# Which setups each mood switches on
ALLOWED = {
    Mood.RANGE: {"failed_breakout_fade", "second_sweep_reversal", "failed_reclaim_continuation",
                 "squeeze_breakout", "climax_failure", "gap_trap"},
    Mood.TREND_UP: {"pullback_continuation", "failed_breakdown_reclaim",
                    "failed_reclaim_continuation", "three_push_exhaustion",
                    "climax_failure", "gap_go"},
    Mood.UNCLEAR: {"gap_trap", "gap_go", "climax_failure"},
    Mood.NEWS: {"failed_breakout_fade", "climax_failure"},
}
ALLOWED[Mood.TREND_DOWN] = ALLOWED[Mood.TREND_UP]

# Setups that trade against the latest move
FADES = {"failed_breakout_fade", "second_sweep_reversal", "three_push_exhaustion",
         "climax_failure", "gap_trap"}
MAJOR_LEVELS = {"pdh", "pdl", "orh", "orl"}


class Strategist:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.mood = Mood.UNCLEAR
        self.mood_log: list[dict] = []              # every reading, all days
        self.day_log: list[tuple[datetime, str]] = []
        self._last_fire: dict[str, int] = {}
        self._gap_done = False

    def start_day(self, open_ts: datetime) -> None:
        self.mood = Mood.UNCLEAR
        self.day_log = [(open_ts, Mood.UNCLEAR.value)]
        self._last_fire = {}
        self._gap_done = False

    # ------------------------------------------------------------------ mood
    def classify(self, ch: Chartist, now: datetime) -> Mood:
        """Re-read the mood. Called every `mood_interval_min` minutes."""
        cfg = self.cfg
        f: dict = {}
        news = next((t for t in cfg.news_times
                     if t <= now < t + timedelta(minutes=cfg.news_window_min)), None)
        if news is not None:
            mood = Mood.NEWS
        elif ch.minutes_elapsed() < cfg.mood_warmup_min:
            mood = Mood.UNCLEAR
        else:
            bars, vw = ch.bars, ch.vwap_1m
            idx5 = list(range(4, len(bars), 5))[-24:]          # 5-min samples, last 2h
            closes = [bars[k].close for k in idx5]
            net = closes[-1] - closes[0]
            path = sum(abs(b - a) for a, b in zip(closes, closes[1:]))
            er = abs(net) / path if path else 0.0              # 1 = straight line
            signs = [1 if bars[k].close > vw[k] else -1 for k in idx5]
            crosses = sum(1 for a, b in zip(signs, signs[1:]) if a != b)
            last60 = range(max(0, len(bars) - 60), len(bars))
            above = sum(1 for k in last60 if bars[k].close > vw[k]) / len(last60)
            atr = ch.atr or 1.0
            dist = (bars[-1].close - vw[-1]) / atr
            pd = ch.prev_day
            gap_up = bool(pd) and ch.day_low > pd["high"]
            gap_dn = bool(pd) and ch.day_high < pd["low"]
            sd = self._straddle_trend(ch)

            up = (above >= 0.85) + (er >= 0.35 and net > 0) + (dist >= 1.0) + gap_up + (sd > 0)
            down = (above <= 0.15) + (er >= 0.35 and net < 0) + (dist <= -1.0) + gap_dn + (sd > 0)
            rng = (crosses >= 3) + (er < 0.2) + (abs(dist) < 0.75) + (sd < 0)
            if up >= 2 and up > down and up >= rng:
                mood = Mood.TREND_UP
            elif down >= 2 and down > up and down >= rng:
                mood = Mood.TREND_DOWN
            elif rng >= 2:
                mood = Mood.RANGE
            else:
                mood = Mood.UNCLEAR
            f = {"efficiency": round(er, 2), "vwap_crosses": crosses,
                 "above_vwap_60m": round(above, 2), "dist_atr": round(dist, 2),
                 "up_votes": int(up), "down_votes": int(down), "range_votes": int(rng)}
        self.mood = mood
        self.day_log.append((now, mood.value))
        self.mood_log.append({"ts": now, "mood": mood.value, **f})
        return mood

    @staticmethod
    def _straddle_trend(ch: Chartist) -> int:
        """+1 straddle expanding, -1 decaying, 0 flat or no data."""
        s = [b.straddle for b in ch.bars if b.straddle is not None]
        if len(s) < 31 or not s[-31]:
            return 0
        chg = s[-1] / s[-31] - 1
        return 1 if chg > 0.03 else -1 if chg < -0.03 else 0

    # --------------------------------------------------------------- signals
    def on_candle(self, c: Candle, ch: Chartist, now: datetime) -> Signal | None:
        cfg = self.cfg
        t = now.time()
        if t < cfg.no_entry_before or t > cfg.no_entry_after or ch.atr <= 0:
            return None
        if self.mood == Mood.NEWS and any(
                n <= now < n + timedelta(minutes=cfg.timeframe_min) for n in cfg.news_times):
            return None                                   # never trade the news candle

        i = len(ch.candles) - 1
        found: list[Signal] = []
        for fn in (self._sweep_setups, self._second_sweep, self._failed_reclaim,
                   self._squeeze, self._pullback, self._three_push, self._climax, self._gap):
            found += fn(c, ch, i, now)

        best: Signal | None = None
        for s in found:
            if s.setup not in ALLOWED[self.mood]:
                continue
            if cfg.midday_start <= t < cfg.midday_end and s.setup not in FADES:
                continue
            against = (self.mood == Mood.TREND_UP and s.side < 0) or \
                      (self.mood == Mood.TREND_DOWN and s.side > 0)
            if against and s.setup == "failed_reclaim_continuation":
                continue
            if against and t >= cfg.no_fade_trend_after:
                continue
            if i - self._last_fire.get(s.setup, -99) < cfg.cooldown_candles:
                continue
            self._score(s, c, ch, i)
            if s.score >= cfg.min_score and (best is None or s.score > best.score):
                best = s
        if best:
            self._last_fire[best.setup] = i
        return best

    def _score(self, s: Signal, c: Candle, ch: Chartist, i: int) -> None:
        score = 1
        if self.mood != Mood.UNCLEAR or s.setup.startswith("gap"):
            score += 1
            s.reasons.append(f"fits {self.mood.value.lower().replace('_', ' ')} mood")
        if s.level in MAJOR_LEVELS:
            score += 1
            s.reasons.append(f"major level {s.level.upper()}")
        elif not s.level:
            vols = [x.volume for x in ch.candles[max(0, i - 10): i]]
            if vols and c.volume > 0 and c.volume > sum(vols) / len(vols):
                score += 1
                s.reasons.append("above-average volume")
        sd = self._straddle_trend(ch)
        fade = s.setup in FADES
        if sd:
            ok = (sd < 0) if fade else (sd > 0)
            score += 1 if ok else -1
            s.reasons.append("straddle agrees" if ok else "straddle disagrees")
        if c.oi is not None and i >= 3 and ch.candles[i - 3].oi:
            oi_up = c.oi > ch.candles[i - 3].oi
            ok = (not oi_up) if fade else oi_up
            score += 1 if ok else 0
            if ok:
                s.reasons.append("OI agrees")
        s.score += score

    # --------------------------------------------------------------- helpers
    def _sig(self, setup: str, side: int, c: Candle, stop: float, cands: list[float],
             now: datetime, reason: str, level: str = "", invalidate: float | None = None,
             bonus: int = 0) -> list[Signal]:
        risk = side * (c.close - stop)
        if risk <= 0:
            return []
        good = sorted((p for p in cands if p is not None
                       and side * (p - c.close) >= self.cfg.min_rr * risk),
                      key=lambda p: side * (p - c.close))
        t1 = good[0] if good else c.close + side * 1.5 * risk
        far = [p for p in good if side * (p - t1) >= 0.5 * risk]
        t2 = far[0] if far else t1 + side * risk
        return [Signal(now, setup, side, c.close, stop, [t1, t2], self.mood, bonus,
                       [reason], level, invalidate)]

    def _buf(self, ch: Chartist) -> float:
        return self.cfg.stop_buffer_atr * ch.atr

    # ---------------------------------------------------------------- setups
    def _sweep_setups(self, c, ch, i, now):
        """First sweep of a level: fade it in a range, join it with a trend."""
        out = []
        for e in ch.recent_events("sweep_up", 0) + ch.recent_events("sweep_down", 0):
            side = -1 if e.kind == "sweep_up" else 1
            with_trend = (side > 0 and self.mood == Mood.TREND_UP) or \
                         (side < 0 and self.mood == Mood.TREND_DOWN)
            if self.mood in TREND and not with_trend:
                continue
            setup = "failed_breakdown_reclaim" if with_trend else "failed_breakout_fade"
            if setup == "failed_breakout_fade" and ch.tests(e.level) > 3:
                continue                                  # edge is worn out, stop fading
            stop = e.extreme - side * self._buf(ch)
            far_edge = ch.day_high if side > 0 else ch.day_low
            opp = (ch.or_high if side > 0 else ch.or_low)
            out += self._sig(setup, side, c, stop, [ch.vwap, opp, far_edge], now,
                             f"{e.level.name.upper()} swept and closed back", e.level.name)
        return out

    def _second_sweep(self, c, ch, i, now):
        """The first sweep's wick is taken too, then price reclaims the level."""
        out = []
        for e in ch.events:
            if not 2 <= i - e.idx <= 12:
                continue
            side = 1 if e.kind == "sweep_down" else -1
            took = c.low < e.extreme if side > 0 else c.high > e.extreme
            back = c.close > e.level.price if side > 0 else c.close < e.level.price
            if took and back:
                stop = (c.low if side > 0 else c.high) - side * self._buf(ch)
                opp = ch.or_high if side > 0 else ch.or_low
                out += self._sig("second_sweep_reversal", side, c, stop,
                                 [ch.vwap, opp, ch.day_high if side > 0 else ch.day_low], now,
                                 f"second sweep of {e.level.name.upper()}, first wick taken",
                                 e.level.name, bonus=1)
        return out

    def _failed_reclaim(self, c, ch, i, now):
        """A sweep reclaimed the level but price then closes beyond the wick."""
        out = []
        for e in ch.events:
            if not 1 <= i - e.idx <= 3:
                continue
            side = -1 if e.kind == "sweep_down" else 1      # go with the break
            broke = c.close < e.extreme if side < 0 else c.close > e.extreme
            if broke:
                seg = ch.candles[e.idx: i + 1]
                stop = (max(x.high for x in seg) if side < 0 else min(x.low for x in seg)) \
                    - side * self._buf(ch)
                out += self._sig("failed_reclaim_continuation", side, c, stop, [], now,
                                 f"reclaim of {e.level.name.upper()} failed", e.level.name)
        return out

    def _squeeze(self, c, ch, i, now):
        """Price presses an edge with rising lows, then closes through it."""
        if i < 5:
            return []
        out, atr, prev = [], ch.atr, ch.candles[i - 4: i]
        for lv in ch.levels():
            for side, names in ((1, ("orh", "pdh", "hod")), (-1, ("orl", "pdl", "lod"))):
                if lv.name not in names:
                    continue
                L = lv.price
                if side > 0:
                    ok = (all(x.close < L for x in prev) and max(x.high for x in prev) >= L - 0.3 * atr
                          and min(x.low for x in prev) >= L - 2 * atr
                          and prev[-1].low > prev[0].low and prev[-2].low >= prev[0].low
                          and c.close > L and c.open <= L + 0.2 * atr)
                    stop = min(x.low for x in prev[-2:]) - self._buf(ch)
                else:
                    ok = (all(x.close > L for x in prev) and min(x.low for x in prev) <= L + 0.3 * atr
                          and max(x.high for x in prev) <= L + 2 * atr
                          and prev[-1].high < prev[0].high and prev[-2].high <= prev[0].high
                          and c.close < L and c.open >= L - 0.2 * atr)
                    stop = max(x.high for x in prev[-2:]) + self._buf(ch)
                if ok:
                    out += self._sig("squeeze_breakout", side, c, stop, [], now,
                                     f"squeeze against {lv.name.upper()} then break", lv.name)
        return out

    def _pullback(self, c, ch, i, now):
        """With the trend: a pullback to the average that resumes."""
        if self.mood not in TREND or i < 5:
            return []
        side = 1 if self.mood == Mood.TREND_UP else -1
        pb, atr, ref = ch.candles[i - 4: i], ch.atr, ch.ema_c[i - 1]
        if side > 0:
            pb_ext = min(x.low for x in pb)
            ok = (c.close > ch.vwap and pb_ext <= ref + 0.5 * atr and pb_ext > ch.vwap - 0.5 * atr
                  and any(not x.bullish for x in pb) and c.bullish and c.close > ch.candles[i - 1].high)
            stop = min(pb_ext, c.low) - self._buf(ch)
        else:
            pb_ext = max(x.high for x in pb)
            ok = (c.close < ch.vwap and pb_ext >= ref - 0.5 * atr and pb_ext < ch.vwap + 0.5 * atr
                  and any(x.bullish for x in pb) and not c.bullish and c.close < ch.candles[i - 1].low)
            stop = max(pb_ext, c.high) + self._buf(ch)
        if not ok:
            return []
        return self._sig("pullback_continuation", side, c, stop,
                         [ch.day_high if side > 0 else ch.day_low], now,
                         "pullback to average resumed with trend")

    def _three_push(self, c, ch, i, now):
        """Three pushes, each gaining less: the trend is tiring."""
        if self.mood not in TREND:
            return []
        if self.mood == Mood.TREND_UP:
            p = ch.pivot_highs()[-3:]
            if len(p) == 3 and p[0][1] < p[1][1] < p[2][1] and p[2][1] - p[1][1] < p[1][1] - p[0][1] \
                    and i - p[2][0] <= 3 and c.close < ch.candles[p[2][0]].low:
                return self._sig("three_push_exhaustion", -1, c, p[2][1] + self._buf(ch),
                                 [ch.vwap], now, "third push up gained less, then broke")
        else:
            p = ch.pivot_lows()[-3:]
            if len(p) == 3 and p[0][1] > p[1][1] > p[2][1] and p[1][1] - p[2][1] < p[0][1] - p[1][1] \
                    and i - p[2][0] <= 3 and c.close > ch.candles[p[2][0]].high:
                return self._sig("three_push_exhaustion", 1, c, p[2][1] - self._buf(ch),
                                 [ch.vwap], now, "third push down gained less, then broke")
        return []

    def _climax(self, c, ch, i, now):
        """Biggest candle of an old move gets no follow-through."""
        cs, atr = ch.candles, ch.atr
        for k in (i - 1, i - 2):
            if k < 8:
                continue
            K = cs[k]
            if K.range < 1.8 * atr or K.range < max(x.range for x in cs[:k]):
                continue
            for side in (-1, 1):                     # -1: bull climax fails, bears take it
                bull = side < 0
                strong_close = (K.close >= K.low + 0.66 * K.range) if bull \
                    else (K.close <= K.low + 0.34 * K.range)
                stretched = (K.close - ch.vwap_c[k] >= 1.5 * atr) if bull \
                    else (ch.vwap_c[k] - K.close >= 1.5 * atr)
                between = cs[k + 1: i]
                no_follow = all((x.close <= K.high) if bull else (x.close >= K.low) for x in between)
                failed = c.close < K.mid if bull else c.close > K.mid
                if K.bullish == bull and strong_close and stretched and no_follow and failed:
                    seg = cs[k: i + 1]
                    stop = (max(x.high for x in seg) if bull else min(x.low for x in seg)) \
                        - side * self._buf(ch)
                    origin = K.low if bull else K.high
                    return self._sig("climax_failure", side, c, stop, [origin, ch.vwap], now,
                                     "largest candle of a stretched move, no follow-through",
                                     invalidate=K.mid)
        return []

    def _gap(self, c, ch, i, now):
        """Opening gap: fade it if the first 15 minutes reject, join it if they hold."""
        f, pd = ch.first15, ch.prev_day
        if self._gap_done or f is None or pd is None or ch.minutes_elapsed() > 90:
            return []
        gap = f.open - pd["close"]
        if abs(gap) < 0.15 * (pd["high"] - pd["low"]):
            self._gap_done = True
            return []
        side_gap = 1 if gap > 0 else -1
        out = []
        rejected = side_gap * (f.close - f.open) < 0 and side_gap * (c.close - f.open) < 0
        if rejected and i <= 3:
            stop = (f.high if side_gap > 0 else f.low) + side_gap * self._buf(ch)
            out = self._sig("gap_trap", -side_gap, c, stop, [pd["close"]], now,
                            "gap rejected in first 15 minutes")
        else:
            beyond = f.open > pd["high"] if side_gap > 0 else f.open < pd["low"]
            since = ch.bars[15:]
            if side_gap > 0:
                held = bool(since) and min(b.low for b in since) > max(pd["high"], f.low)
                broke = c.close > f.high
            else:
                held = bool(since) and max(b.high for b in since) < min(pd["low"], f.high)
                broke = c.close < f.low
            if beyond and held and broke:
                stop = (f.low if side_gap > 0 else f.high) - side_gap * self._buf(ch)
                out = self._sig("gap_go", side_gap, c, stop, [], now,
                                "gap held beyond yesterday's range and extended")
        if out:
            self._gap_done = True
        return out
