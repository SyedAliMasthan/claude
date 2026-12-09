"""Trade journal: CSV files plus an HTML page that pairs each trade with its charts."""
from __future__ import annotations

import html
import os

import pandas as pd

from .models import Trade


def trades_frame(trades: list[Trade]) -> pd.DataFrame:
    rows = [{
        "id": t.id, "date": t.entry_ts.date(), "setup": t.setup,
        "side": "long" if t.side > 0 else "short", "mood": t.mood.value, "score": t.score,
        "level": t.level, "entry_time": t.entry_ts.time(), "entry": round(t.entry, 2),
        "stop": round(t.stop_initial, 2), "target_1": round(t.targets[0], 2),
        "target_2": round(t.targets[1], 2) if len(t.targets) > 1 else None,
        "qty": t.qty, "exit_time": t.exit_ts.time() if t.exit_ts else None,
        "exit_reason": t.exit_reason, "r": round(t.r_multiple, 2), "pnl": round(t.pnl, 2),
        "reasons": "; ".join(t.reasons),
        "snapshot_entry": t.snapshots[0] if t.snapshots else "",
        "snapshot_exit": t.snapshots[1] if len(t.snapshots) > 1 else "",
    } for t in trades if not t.is_open]
    return pd.DataFrame(rows)


def summarize(df: pd.DataFrame, by: str) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame()
    g = df.groupby(by)["r"]
    out = pd.DataFrame({
        "trades": g.count(),
        "win_rate_%": (g.apply(lambda s: (s > 0).mean()) * 100).round(0),
        "avg_r": g.mean().round(2),
        "total_r": g.sum().round(2),
    })
    return out.sort_values("total_r", ascending=False)


def write_report(trades: list[Trade], mood_log: list[dict], skipped, out_dir: str,
                 note: str = "") -> pd.DataFrame:
    os.makedirs(out_dir, exist_ok=True)
    df = trades_frame(trades)
    df.to_csv(os.path.join(out_dir, "trades.csv"), index=False)
    pd.DataFrame(mood_log).to_csv(os.path.join(out_dir, "mood_log.csv"), index=False)
    pd.DataFrame(skipped, columns=["ts", "setup", "why"]).to_csv(
        os.path.join(out_dir, "skipped_signals.csv"), index=False)

    parts = ["<!doctype html><meta charset='utf-8'><title>Trade journal</title>",
             "<style>body{font:14px/1.5 system-ui,sans-serif;color:#191919;max-width:1200px;"
             "margin:24px auto;padding:0 16px}table{border-collapse:collapse;margin:8px 0 24px}"
             "th,td{padding:4px 12px;border-bottom:1px solid #e6e6e6;text-align:right}"
             "th:first-child,td:first-child{text-align:left}img{width:100%;border:1px solid #e6e6e6;"
             "margin:6px 0}h2{margin-top:32px}.note{background:#fff6e0;padding:8px 12px}"
             ".meta{color:#666}</style>", "<h1>Trade journal</h1>"]
    if note:
        parts.append(f"<p class='note'>{html.escape(note)}</p>")
    if df.empty:
        parts.append("<p>No trades were taken.</p>")
    else:
        total = pd.DataFrame({"trades": [len(df)], "win_rate_%": [round((df.r > 0).mean() * 100)],
                              "avg_r": [round(df.r.mean(), 2)], "total_r": [round(df.r.sum(), 2)]},
                             index=["all trades"])
        for title, table in (("Overall", total), ("By setup", summarize(df, "setup")),
                             ("By mood", summarize(df, "mood")),
                             ("By exit reason", summarize(df, "exit_reason"))):
            parts.append(f"<h2>{title}</h2>" + table.to_html(border=0))
        parts.append("<h2>Every trade</h2>")
        for r in df.itertuples():
            parts.append(
                f"<h3>#{r.id} · {r.date} · {r.side} · {r.setup.replace('_', ' ')} · {r.r:+.2f}R</h3>"
                f"<p class='meta'>Mood {r.mood} · score {r.score} · in {r.entry_time} at {r.entry} · "
                f"out {r.exit_time} ({html.escape(r.exit_reason)}) · {html.escape(r.reasons)}</p>")
            for snap in (r.snapshot_entry, r.snapshot_exit):
                if snap:
                    parts.append(f"<img loading='lazy' src='{html.escape(snap)}' alt='chart'>")
    with open(os.path.join(out_dir, "report.html"), "w") as fh:
        fh.write("\n".join(parts))
    return df
