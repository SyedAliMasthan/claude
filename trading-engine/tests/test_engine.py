import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from engine.chartist import Chartist
from engine.config import Config
from engine.data import synthetic_days
from engine.engine import Engine
from engine.models import Candle, Mood, Signal
from engine.strategist import Strategist
from engine.trade_manager import TradeManager

T0 = datetime(2026, 1, 5, 9, 15)


def bar(i, o, h, l, c, v=100):
    return Candle(T0 + timedelta(minutes=i), o, h, l, c, v)


def feed(ch, closes, start=0, wick=1.0):
    prev = closes[0]
    out = []
    for k, c in enumerate(closes):
        cndl = ch.on_bar(bar(start + k, prev, max(prev, c) + wick, min(prev, c) - wick, c))
        if cndl:
            out.append(cndl)
        prev = c
    return out


def test_candles_are_built_on_the_timeframe():
    ch = Chartist(Config(timeframe_min=7))
    done = feed(ch, [100 + k for k in range(21)])
    assert len(done) == 3
    assert done[0].open == 100 and done[0].close == 106
    assert done[1].ts == T0 + timedelta(minutes=7)


def test_opening_range_and_first15_are_marked():
    ch = Chartist(Config())
    feed(ch, [100 + (k % 5) for k in range(30)])
    assert ch.first15 is not None and ch.or_high == 105 and ch.or_low == 99


def test_sweep_of_previous_day_high_is_detected():
    cfg = Config(timeframe_min=1, round_step=0)
    ch = Chartist(cfg)
    feed(ch, [100, 101, 102, 101, 100], wick=0)      # yesterday: high 102
    ch.start_day()
    assert ch.prev_day["high"] == 102
    ch.on_bar(bar(0, 100, 101, 99.5, 101))
    ch.on_bar(bar(1, 101, 103, 100.8, 101.5))        # pokes above 102, closes back
    ev = [e for e in ch.events if e.kind == "sweep_up" and e.level.name == "pdh"]
    assert len(ev) == 1 and ev[0].extreme == 103


def test_mood_reads_a_steady_climb_as_trend_up_and_chop_as_range():
    cfg = Config()
    ch, st = Chartist(cfg), Strategist(cfg)
    st.start_day(T0)
    feed(ch, [100 + 0.2 * k for k in range(90)], wick=0.1)
    assert st.classify(ch, T0 + timedelta(minutes=90)) == Mood.TREND_UP

    ch2, st2 = Chartist(cfg), Strategist(cfg)
    st2.start_day(T0)
    feed(ch2, [100 + (2 if (k // 10) % 2 else -2) for k in range(120)], wick=0.1)
    assert st2.classify(ch2, T0 + timedelta(minutes=120)) == Mood.RANGE


def test_mood_is_unclear_during_warmup_and_news_inside_news_window():
    cfg = Config(news_times=[T0 + timedelta(minutes=45)])
    ch, st = Chartist(cfg), Strategist(cfg)
    st.start_day(T0)
    feed(ch, [100 + 0.2 * k for k in range(20)])
    assert st.classify(ch, T0 + timedelta(minutes=20)) == Mood.UNCLEAR
    feed(ch, [104 + 0.2 * k for k in range(30)], start=20)
    assert st.classify(ch, T0 + timedelta(minutes=50)) == Mood.NEWS


def _signal(side=1, entry=100.0, stop=98.0, targets=(103.0, 106.0), invalidate=None):
    return Signal(T0, "test", side, entry, stop, list(targets), Mood.RANGE, 2, ["t"],
                  invalidate=invalidate)


def test_position_size_comes_from_the_stop_distance():
    tm = TradeManager(Config(risk_per_trade=1000, lot_size=50))
    t = tm.open_trade(_signal(), bar(0, 100, 100, 100, 100))
    assert t.qty == 500                               # 1000 / 2 points = 500


def test_stop_out_loses_about_one_r():
    tm = TradeManager(Config(cost_bps_per_side=0))
    tm.open_trade(_signal(), bar(0, 100, 100, 100, 100))
    closed = tm.on_bar(bar(1, 100, 100.5, 97.5, 98))
    assert closed.exit_reason == "stop" and round(closed.r_multiple, 2) == -1.0


def test_half_off_at_target_one_then_breakeven():
    tm = TradeManager(Config(cost_bps_per_side=0))
    tm.open_trade(_signal(), bar(0, 100, 100, 100, 100))
    assert tm.on_bar(bar(1, 100, 103.5, 100, 103)) is None
    assert tm.open.stop == 100 and tm.open.remaining == 0.5
    closed = tm.on_bar(bar(2, 103, 103, 99.5, 100))
    assert closed.exit_reason == "breakeven stop" and round(closed.r_multiple, 2) == 0.75


def test_stop_wins_when_stop_and_target_hit_in_one_bar():
    tm = TradeManager(Config(cost_bps_per_side=0))
    tm.open_trade(_signal(), bar(0, 100, 100, 100, 100))
    assert tm.on_bar(bar(1, 100, 104, 97, 100)).exit_reason == "stop"


def test_time_stop_exits_a_trade_that_has_not_moved():
    tm = TradeManager(Config(cost_bps_per_side=0, time_stop_candles=3))
    tm.open_trade(_signal(), bar(0, 100, 100, 100, 100))
    flat = Candle(T0, 100, 100.4, 99.8, 100.2)
    assert tm.on_candle(flat, T0) is None and tm.on_candle(flat, T0) is None
    assert tm.on_candle(flat, T0).exit_reason == "time stop"


def test_invalidation_needs_two_closes_beyond_the_line():
    tm = TradeManager(Config(cost_bps_per_side=0))
    tm.open_trade(_signal(side=-1, stop=103, targets=(96, 93), invalidate=101),
                  bar(0, 100, 100, 100, 100))
    over = Candle(T0, 100, 102, 100, 101.5)
    assert tm.on_candle(over, T0) is None
    assert tm.on_candle(over, T0).exit_reason == "invalidated"


def test_daily_limits_block_new_trades():
    tm = TradeManager(Config(cost_bps_per_side=0, max_daily_loss_r=2))
    for k in range(2):
        tm.open_trade(_signal(), bar(k, 100, 100, 100, 100))
        tm.on_bar(bar(k, 100, 100, 97, 98))
    assert not tm.can_trade()
    tm.start_day()
    assert tm.can_trade()


def test_replay_runs_and_writes_two_snapshots_per_trade(tmp_path):
    cfg = Config()
    eng = Engine(cfg, str(tmp_path))
    trades = eng.run(synthetic_days(4, cfg, seed=3))
    assert trades, "expected at least one trade on four synthetic days"
    for t in trades:
        assert not t.is_open and len(t.snapshots) == 2
        assert all(os.path.exists(os.path.join(tmp_path, s)) for s in t.snapshots)
        assert t.entry_ts.time() >= cfg.no_entry_before
    per_day = {}
    for t in trades:
        per_day[t.entry_ts.date()] = per_day.get(t.entry_ts.date(), 0) + 1
    assert max(per_day.values()) <= cfg.max_trades_per_day
    gaps = {(b["ts"] - a["ts"]).seconds // 60 for a, b in
            zip(eng.strategist.mood_log, eng.strategist.mood_log[1:]) if a["ts"].date() == b["ts"].date()}
    assert gaps == {cfg.mood_interval_min}
