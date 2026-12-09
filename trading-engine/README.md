# Intraday trading engine

A replay engine for 5/7-minute intraday trading, built from three parts:

| Part | Job | File |
|---|---|---|
| **Chartist** | Builds candles, marks levels, detects sweeps, draws a chart snapshot for every trade | `engine/chartist.py`, `engine/charts.py` |
| **Strategist** | Reads the market mood every 10 minutes and decides which setup may trade | `engine/strategist.py` |
| **Trade Manager** | Sizes the position, manages stop, targets and exits, enforces daily limits | `engine/trade_manager.py` |

It runs on stored 1-minute candles (replay). It does **not** connect to a broker and
does **not** place orders. Its purpose is to turn the trading ideas into fixed rules,
run them over past sessions, and produce a journal with a chart for every trade so each
rule can be judged by eye and by numbers.

> **Status of the ideas.** The setups are reasoned hypotheses, not proven edges.
> The bundled demo data is randomly generated, so results on it only show that the
> engine runs. Nothing here is financial advice.

## Quick start

```bash
pip install -r requirements.txt
```

```bash
python3 run_replay.py --synthetic-days 30
```

```bash
python3 run_replay.py --csv my_nifty_1min.csv --timeframe 7 --mood-interval 10 --lot-size 75
```

```bash
python3 -m pytest -q tests
```

Output goes to `out/`:

| File | Content |
|---|---|
| `report.html` | Journal: results by setup, mood and exit reason, then every trade with its two charts |
| `trades.csv` | One row per trade, including the snapshot file names |
| `mood_log.csv` | Every mood reading with the numbers behind it |
| `skipped_signals.csv` | Signals the Trade Manager refused, with the reason |
| `snapshots/` | Two PNG charts per trade: at entry and at exit |

### Input data

A CSV of **1-minute** candles. Timestamps are bar start times in exchange local time.

| Column | Required | Used for |
|---|---|---|
| `timestamp`, `open`, `high`, `low`, `close` | yes | everything |
| `volume` | no | VWAP weighting, volume confirmation. Without it VWAP is a plain average |
| `oi` | no | open-interest confirmation in scoring |
| `straddle` | no | ATM call + put premium, used for mood and scoring |

### Command options

| Option | Default | Meaning |
|---|---|---|
| `--csv` | none | Candle file. Without it, synthetic days are generated |
| `--synthetic-days`, `--seed` | 20, 7 | Size and seed of the synthetic data |
| `--timeframe` | 7 | Signal candle size in minutes |
| `--mood-interval` | 10 | Minutes between mood readings |
| `--risk` | 1000 | Rupees lost if a stop is hit |
| `--lot-size` | 1 | Contract lot size; quantity is rounded down to whole lots |
| `--round-step` | 100 | Spacing of round-number levels; 0 turns them off |
| `--cost-bps` | 1.0 | Charges plus slippage per side, in basis points |
| `--news` | none | A news time such as `"2026-02-06 10:00"`; repeatable |
| `--no-snapshots` | off | Skip chart drawing for a faster run |

All other settings (session times, limits, thresholds) are in `engine/config.py`.
Defaults match the NSE session, 09:15 to 15:30. MCX needs its own session times and
time windows set there.

## How one bar flows through the engine

For each 1-minute bar, in this order:

1. **Fill.** A signal from the previous candle is filled at this bar's open. The entry snapshot is drawn first, so it shows only what was known at entry.
2. **Stop and targets.** The Trade Manager checks the open trade against this bar.
3. **Chartist update.** The bar is added; VWAP, levels and the signal candle are updated.
4. **Mood.** If the session minute is a multiple of the mood interval, the Strategist re-reads the mood.
5. **Candle close.** When a signal candle completes, the open trade gets its per-candle checks. If flat and allowed, the Strategist looks for a new signal.
6. **Square-off.** Any open trade is closed at 15:15. The exit snapshot is drawn when a trade closes.

Only one trade is open at a time.

## Chartist

### Candles and indicators

- **Signal candles** are built from 1-minute bars at the chosen timeframe, counted from the session open. The last candle of the day may be shorter.
- **VWAP** is cumulative from the open, updated every minute.
- **ATR** is the average true range of the last 14 signal candles, carried across days.
- **EMA20** of signal-candle closes, restarted each day.

### Levels

| Name | Meaning |
|---|---|
| `PDH`, `PDL`, `PDC` | Previous day's high, low and close |
| `ORH`, `ORL` | High and low of the first 30 minutes |
| `HOD`, `LOD` | Today's high or low, counted only once it is at least 5 candles old |
| `ROUND` | Round numbers at the configured spacing |

The Chartist also counts how many separate times each level has been tested.

### Sweep detection

A **sweep** is a poke through a level that closes back on the original side within
three candles. `sweep_up` is a failed break above a level; `sweep_down` is a failed
break below. Each sweep stores the furthest price reached (the wick), which later
setups use.

### Chart snapshots

Two PNG files per trade, named `<date>_<id>_<setup>_<entry|exit>.png`.

- **Entry snapshot:** the session up to the moment of entry and nothing after it.
- **Exit snapshot:** the session up to the exit, with every partial and final exit marked and the result in R in the title.

Each chart shows:

- candles (hollow green for up, filled red for down) and the VWAP line;
- the levels in view, labelled at the left;
- entry, stop and both targets as labelled lines;
- a **mood strip** along the bottom, one block per mood reading;
- setup name, mood, score and the reasons for the trade in the heading.

![Entry snapshot](docs/sample_entry.png)
![Exit snapshot](docs/sample_exit.png)

*Samples drawn from synthetic data.*

## Strategist

### Mood reading

The mood is re-read every `mood_interval_min` minutes (default 10), for the whole
session. Before 30 minutes of data it is `UNCLEAR`.

It uses these measurements:

| Measurement | Meaning |
|---|---|
| Efficiency | Net move divided by total path over the last 2 hours of 5-minute closes. 1 is a straight line, 0 is pure chop |
| VWAP crosses | How many times price changed side of VWAP in that window |
| Time above VWAP | Share of the last 60 minutes closed above VWAP |
| Distance | Price minus VWAP, in ATRs |
| Gap hold | Whether the whole day has stayed beyond yesterday's range |
| Straddle | Expanding or decaying by more than 3% over 30 minutes, when the column exists |

Each mood collects votes:

| Mood | Votes |
|---|---|
| **Trend up** | Above VWAP at least 85% of the hour; efficiency at least 0.35 with a net rise; at least 1 ATR above VWAP; gap held above yesterday's high; straddle expanding |
| **Trend down** | The mirror of trend up |
| **Range** | At least 3 VWAP crosses; efficiency below 0.2; within 0.75 ATR of VWAP; straddle decaying |

A trend needs at least 2 votes, more than the opposite trend and no fewer than range.
Otherwise range needs 2 votes. Anything else is `UNCLEAR`. Inside the 30 minutes
after a configured news time the mood is `NEWS`.

### Setups

Ten setups are built. Each mood switches on only its own list.

| Setup | Trades | Trigger | Stop | Moods |
|---|---|---|---|---|
| `failed_breakout_fade` | Against the poke | A level is swept and price closes back. Skipped once the level has been tested more than 3 times | Beyond the sweep wick | Range, News |
| `failed_breakdown_reclaim` | With the trend | The same sweep, but in the trend's direction (a failed breakdown in an uptrend) | Beyond the sweep wick | Trend |
| `second_sweep_reversal` | Against the poke | 2 to 12 candles after a sweep, price takes that sweep's wick and again closes back past the level | Beyond the new wick | Range |
| `failed_reclaim_continuation` | With the break | 1 to 3 candles after a sweep, price closes beyond the sweep's wick instead of reversing | Other side of the sweep | Range, Trend (with trend only) |
| `squeeze_breakout` | With the break | Four candles press an edge with rising lows (or falling highs), then one closes through | Behind the last two squeeze candles | Range |
| `pullback_continuation` | With the trend | A pullback reaches the EMA20 area without losing VWAP, then a candle closes beyond the prior candle | Behind the pullback | Trend |
| `three_push_exhaustion` | Against the trend | Three rising swing highs, the third gaining less than the second, then a close below the third push's candle | Beyond the third push | Trend |
| `climax_failure` | Against the big candle | The day's largest candle (at least 1.8 ATR) closes strong while at least 1.5 ATR from VWAP, gets no follow-through, and price closes back past its midpoint within 2 candles | Beyond the climax | All |
| `gap_trap` | Against the gap | Opening gap of at least 15% of yesterday's range, and the first 15 minutes close against it | Beyond the first 15 minutes | Range, Unclear |
| `gap_go` | With the gap | Gap opens beyond yesterday's range, holds it, and breaks the first 15 minutes' extreme within 90 minutes | Other side of the first 15 minutes | Trend, Unclear |

`gap_trap` and `gap_go` are the two sides of one gap rule. `climax_failure` covers
both the big bull candle that fails and the big bear candle that fails.

### Targets

Each setup proposes natural targets (VWAP, the opposite opening-range edge, the day's
extreme, the climax candle's origin, yesterday's close). A proposed target is used
only if it is at least 0.8R away. If none qualifies, target 1 is 1.5R. Target 2 is the
next proposed target at least 0.5R further, or target 1 plus 1R.

### Time rules

| Rule | Default |
|---|---|
| No new entries before | 09:30 |
| No new entries after | 15:00 |
| Midday window where only fades are allowed | 11:30 to 13:00 |
| No trades against a trend after | 14:30 |
| News candle | No entry during the first signal candle after a news time |
| Cooldown | The same setup cannot fire again within 4 candles |

### Scoring

When several setups fire on one candle, the highest score trades. A signal needs at
least 2 points.

| Points | Condition |
|---|---|
| +1 | Base |
| +1 | The mood is known (not `UNCLEAR`), or it is a gap setup |
| +1 | The level is a major one (`PDH`, `PDL`, `ORH`, `ORL`); for setups with no level, volume above the 10-candle average |
| +1 | It is a second sweep |
| +1 / −1 | Straddle agrees or disagrees: decaying for fades, expanding for continuation (only with straddle data) |
| +1 | Open interest agrees: falling for fades, rising for continuation (only with OI data) |

## Trade Manager

| Rule | Behaviour |
|---|---|
| **Entry** | At the open of the 1-minute bar after the signal candle closes |
| **Refusals** | Entry already beyond the stop; target 1 closer than 0.8R; stop too wide to afford one lot |
| **Size** | `risk_per_trade ÷ stop distance`, rounded down to whole lots |
| **Stop** | Checked first on every bar. If a bar hits both stop and target, the stop is assumed |
| **Target 1** | Half the position exits and the stop moves to the entry price |
| **Target 2** | The rest exits |
| **Time stop** | At the close of the 3rd candle, exit if the trade is not at least 0.5R in profit and target 1 has not been hit |
| **Invalidation** | For `climax_failure`: exit after 2 candle closes back beyond the climax midpoint |
| **Square-off** | Everything closes at 15:15 |
| **Daily limits** | No new trades after 4 trades, or once the day is down 2R |
| **Costs** | 1 basis point per side by default, taken out of every result |

Results are reported in **R** (multiples of the amount risked) and in rupees.

## What is not built yet

These ideas from the discussion are not in the engine:

- **Heavyweight check** (HDFC Bank, Reliance, ICICI Bank against their VWAP): needs those stocks' candles as extra inputs.
- **Expiry-day pin and break**: needs the option chain and open interest by strike.
- **Square-off giveback after 15:10** and the **session-open fade**.
- **Lower high after a structure break** (the second-signal reversal).
- **News rules beyond the basics**: "reaction beats news" and the news-candle range are not coded. News days only switch the mood and block the first candle.
- **MCX international levels**: the engine reads one instrument's candles; it does not read NYMEX/COMEX or USDINR.
- **Live data and orders**: there is no broker connection. A live feed would replace `engine/data.py`; order placement is deliberately left out.

## Layout

```
trading-engine/
├── run_replay.py          command-line entry point
├── engine/
│   ├── config.py          every setting
│   ├── models.py          Candle, Level, Event, Signal, Trade, Mood
│   ├── data.py            CSV loader and synthetic generator
│   ├── chartist.py        candles, levels, sweeps
│   ├── charts.py          snapshot drawing
│   ├── strategist.py      mood and setups
│   ├── trade_manager.py   sizing, exits, limits
│   ├── engine.py          the replay loop
│   └── report.py          CSV and HTML journal
├── tests/test_engine.py
└── docs/                  sample snapshots
```
