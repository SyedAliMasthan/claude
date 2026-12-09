"""Chart drawing for trade snapshots (static PNG, matplotlib)."""
from __future__ import annotations

from datetime import datetime, timedelta

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

INK = "#191919"
INK_2 = "#666666"
GRID = "#e6e6e6"
UP = "#008a17"
DOWN = "#ec4647"
VWAP = "#257de0"
LEVEL = "#8a8a8a"
MOOD_COLOR = {
    "TREND_UP": "#00b894", "TREND_DOWN": "#f47230", "RANGE": "#257de0",
    "NEWS": "#6a4ce2", "UNCLEAR": "#c9c9c9",
}
MOOD_LABEL = {"TREND_UP": "Trend up", "TREND_DOWN": "Trend down", "RANGE": "Range",
              "NEWS": "News", "UNCLEAR": "Unclear"}


def draw_snapshot(ch, path: str, trade, mood_log, phase: str) -> str:
    """Draw today's candles as the engine saw them at this moment.

    phase is "entry" or "exit". Nothing after the current bar is drawn, so
    the entry picture carries no hindsight.
    """
    tf = ch.cfg.timeframe_min
    open_ts = ch.bars[0].ts

    def x_of(ts: datetime) -> float:
        return (ts - open_ts).total_seconds() / 60 / tf

    candles = list(ch.candles)
    if ch._bucket:                                   # candle still forming
        b = ch._bucket
        candles.append(type(b[0])(b[0].ts, b[0].open, max(x.high for x in b),
                                  min(x.low for x in b), b[-1].close))

    fig, ax = plt.subplots(figsize=(12, 6.5), dpi=110)
    ax.set_facecolor("white")
    for c in candles:
        x = x_of(c.ts) + 0.5
        color = UP if c.close >= c.open else DOWN
        ax.plot([x, x], [c.low, c.high], color=color, linewidth=1, zorder=2)
        body_lo, body_hi = min(c.open, c.close), max(c.open, c.close)
        ax.add_patch(Rectangle(
            (x - 0.32, body_lo), 0.64, max(body_hi - body_lo, 1e-9),
            facecolor="white" if c.close >= c.open else color,   # hollow = up
            edgecolor=color, linewidth=1.2, zorder=3))

    xs = [x_of(b.ts) + 1 / tf for b in ch.bars]
    ax.plot(xs, ch.vwap_1m, color=VWAP, linewidth=2, zorder=1, label="VWAP")

    x_now = xs[-1]
    x_max = max(x_now + 6, 20)
    lo = min(c.low for c in candles)
    hi = max(c.high for c in candles)
    marks = [trade.entry, trade.stop_initial, *trade.targets]
    pad = (max(hi, *marks) - min(lo, *marks)) * 0.08 or 1.0
    y0, y1 = min(lo, *marks) - pad, max(hi, *marks) + pad

    # Levels that sit almost on top of each other share one line and label
    groups: list[list] = []
    for lv in sorted(ch.levels(), key=lambda v: v.price):
        if not (y0 <= lv.price <= y1):
            continue
        if groups and lv.price - groups[-1][0] <= (y1 - y0) * 0.015:
            if lv.name.upper() not in groups[-1][1]:
                groups[-1][1].append(lv.name.upper())
        else:
            groups.append([lv.price, [lv.name.upper()]])
    for price, names in groups:
        ax.axhline(price, color=LEVEL, linewidth=1, linestyle=":", zorder=1)
        ax.text(-0.3, price, " / ".join(names), ha="left", va="bottom", fontsize=8, color=INK_2)

    xe = x_of(trade.entry_ts)
    ax.hlines(trade.entry, xe, x_max, color=INK, linewidth=1.2, zorder=4)
    ax.hlines(trade.stop_initial, xe, x_max, color=DOWN, linewidth=1.2, linestyle="--", zorder=4)
    ax.text(x_max - 0.2, trade.entry, f"Entry {trade.entry:.1f}", ha="right", va="bottom",
            fontsize=8, color=INK)
    ax.text(x_max - 0.2, trade.stop_initial, f"Stop {trade.stop_initial:.1f}", ha="right",
            va="top" if trade.side > 0 else "bottom", fontsize=8, color=INK)
    for n, t in enumerate(trade.targets, 1):
        ax.hlines(t, xe, x_max, color=UP, linewidth=1.2, linestyle="--", zorder=4)
        ax.text(x_max - 0.2, t, f"Target {n} {t:.1f}", ha="right",
                va="bottom" if trade.side > 0 else "top", fontsize=8, color=INK)
    ax.scatter([xe], [trade.entry], marker="^" if trade.side > 0 else "v", s=110,
               color=INK, zorder=6, label="Entry (long)" if trade.side > 0 else "Entry (short)")
    if phase == "exit":
        for _frac, px, reason, ts in trade.fills:
            ax.scatter([x_of(ts) + 1 / tf], [px], marker="X", s=90, color=INK,
                       edgecolor="white", linewidth=1, zorder=6)
            ax.annotate(reason, (x_of(ts) + 1 / tf, px), xytext=(6, 8),
                        textcoords="offset points", fontsize=8, color=INK)

    # Mood strip along the bottom: one block per mood reading
    band = (y1 - y0) * 0.035
    ax.set_ylim(y0 - band * 1.6, y1)
    for k, (ts, mood) in enumerate(mood_log):
        a = x_of(ts)
        b = x_of(mood_log[k + 1][0]) if k + 1 < len(mood_log) else x_now
        if b <= a:
            continue
        ax.add_patch(Rectangle((a, y0 - band * 1.5), b - a - 0.03, band,
                               facecolor=MOOD_COLOR[mood], edgecolor="none", zorder=3))
    runs = []
    for k, (ts, mood) in enumerate(mood_log):
        if not runs or runs[-1][0] != mood:
            runs.append([mood, x_of(ts), None])
        runs[-1][2] = x_of(mood_log[k + 1][0]) if k + 1 < len(mood_log) else x_now
    for mood, a, b in runs:
        if b - a >= 2.5:
            ax.text((a + b) / 2, y0 - band * 0.35, MOOD_LABEL[mood], ha="center", va="bottom",
                    fontsize=7.5, color=INK_2)

    first = open_ts.replace(minute=0, second=0) + timedelta(hours=1)
    marks_t = [open_ts]
    while x_of(first) <= x_max:
        marks_t.append(first)
        first += timedelta(hours=1)
    ax.set_xticks([x_of(t) for t in marks_t])
    ax.set_xticklabels([t.strftime("%H:%M") for t in marks_t])
    ax.set_xlim(-0.5, x_max)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.tick_params(colors=INK_2, labelsize=8)

    side = "Long" if trade.side > 0 else "Short"
    head = f"#{trade.id}  {open_ts:%d %b %Y}  {side} · {trade.setup.replace('_', ' ')}"
    if phase == "exit":
        head += f"  →  {trade.r_multiple:+.2f}R ({trade.exit_reason})"
    else:
        head += "  ·  at entry"
    ax.set_title(head, loc="left", fontsize=12, color=INK, pad=22)
    sub = f"{tf}-min candles · mood {MOOD_LABEL[trade.mood.value]} · score {trade.score} · " \
          + ", ".join(trade.reasons)
    ax.text(0, 1.015, sub, transform=ax.transAxes, fontsize=8.5, color=INK_2, va="bottom")
    ax.legend(loc="lower right", bbox_to_anchor=(1, 1.0), ncol=2, fontsize=8, frameon=False,
              labelcolor=INK)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path
