# Strategy 2: Happy Gold-inspired XAUUSD swing breakout (specification, for approval)

Status: **SPEC ONLY, nothing coded yet.** Proposed id and version: `swingbreak 1.0.0`.
This is an original implementation of a confirmed-swing-high breakout (fractal / ZigZag-style). It is not
a copy of the commercial Happy Gold EA and makes no claim about how that product works or performs.
Signals only, BUY only. Nothing in this module can place, modify or close an order. No backtest,
optimisation or profitability claim is part of this stage. Defaults below are reasoned, not fitted.

GUESS markers flag assumptions you may want to change.

---

## 0. Definitions used everywhere

| Term | Exact meaning |
|---|---|
| Time | All times UTC, tz-aware. A bar's `time` is its **open** time; it is final at `open + timeframe`. |
| Prices | MT5 bars are **bid**. Ask = bid + spread (bar spread, floored at your broker's 0.08). Commission 0. |
| M5 | Execution data. The raw stored bars. |
| M30 | Signal timeframe. Built from the six M5 bars :00–:25 or :30–:55 (UTC). Built only if **all six** exist; otherwise the M30 is `missing` and logged, never patched. Final at open + 30 min. GUESS: building from M5 (not MT5's own M30) keeps one source of truth and matches the Orion module; MT5's M30 is identical when no M5 is missing. |
| Trading day / D1 | 17:00 New York boundary (DST-correct), same day builder as the D1 breakout module and Orion. Only used by the optional D1 trend filter and the session guards. |
| Normal closures | The daily 17:00–18:00 NY break and the weekend are market closures, not data gaps. |
| ATR | Wilder ATR14 on completed M30 (section 5). |

## 1. Swing detection algorithm (exact)

A swing high is a **fractal**: an M30 candle whose high is the highest of a fixed window around it.
Defaults `left = 12`, `right = 12`.

```
Candles are indexed by position in the series of EXISTING completed M30 candles (closures skipped).
Candle i is a SWING HIGH when all of:
  (a) i - left >= 0 and i + right exists and is COMPLETED
  (b) High[i] >  max(High[i-left .. i-1])        strictly higher than every left candle
  (c) High[i] >= max(High[i+1 .. i+right])       not exceeded by any right candle
  (d) no in-session data gap inside the window [i-left, i+right] (see 1.2)
  (e) optional ZigZag depth: High[i] - min(Low[i+1 .. i+right]) >= min_depth_atr * ATR(i+right)
      (default min_depth_atr = 0, i.e. off)

level      = High[i]                (bid price of the swing candle's high)
swing_time = open time of candle i
known_at   = close time of candle i+right  = open(i+right) + 30 min
```

### 1.1 Why these exact rules

- **Plateaus (equal highs):** (b) strict on the left and (c) "not exceeded" on the right means a flat top
  of two or more equal highs produces **exactly one** swing, at its first candle. The project's existing
  `features/swings.py` uses strict on both sides, which drops plateaus completely; for a breakout level a
  double top is exactly the level traders watch, so this module uses its own rule. Configurable
  (`tie_rule: first_of_plateau | strict`).
- **Counted in candles, not hours.** 12 candles across a weekend are still 12 candles. 12 + 1 + 12 M30
  candles is about 12.5 trading hours of structure; the swing becomes known **6 hours after** the swing
  candle closes.
- **Why a fractal and not a classic ZigZag.** A classic ZigZag (percentage/deviation based) keeps
  redrawing its last leg until price reverses far enough, so its most recent pivot repaints. A fixed-window
  fractal can never change once its right-side candles have closed, because nothing after `known_at`
  enters the test. The optional depth rule (e) gives the "meaningful swing" property of a ZigZag using
  only bars already inside the window, so it adds no repainting.
- **ZigZag alternation is not enforced** (two swing highs can be confirmed without a swing low between
  them). Only the most recent one matters for entries (section 2), so alternation would not change any
  signal; it only matters for drawing.

### 1.2 Missing data inside a window

If any expected M30 candle is `missing` inside `[i-left, i+right]` during market hours (i.e. not the daily
break or weekend), the candidate is **not** a swing and is logged as `swing_rejected: data_gap`. We never
assume what the missing candle's high was.

### 1.3 Swing lifecycle (append-only, never repaints)

```
confirmed  -> becomes the ACTIVE level when it is the most recently confirmed swing high
superseded -> a newer swing high was confirmed before this one was broken (logged, never signals)
broken     -> first completed M30 close above the level (consumed; never signals again)
expired    -> optional, older than max_level_age_bars (default off)
```
A confirmed swing is never deleted or moved. Every transition is logged with the time it happened.

Note: because of (c), no right-side candle exceeded the level, so every right-side candle closed at or
below it. A swing is therefore never "already broken" at the moment it is confirmed.

## 2. Entry rules (exact)

Evaluated once at every M30 close time *t* (live: as soon as the M5 bar opening at *t* exists, which
also proves the six M5 bars of the M30 are final). Inputs are only bars with close time <= *t*.

1. **Active level.** Take the swing high with the latest `known_at <= t` that is not yet broken
   (`level_selection: most_recent`, default). Older unbroken swing highs are superseded and ignored.
   Alternative in config: `any_unbroken` (break of any confirmed, unbroken swing high counts; the
   lowest one is broken first).
2. **Breakout candle.** The M30 candle closing at *t* has `open >= known_at` of the level (strictly
   after confirmation) and `Close > level` (strictly greater; equal is not a breakout).
3. **First break only.** This is the first M30 close above that level. The level is marked `broken`
   **whether or not the signal passes the filters** (`consume_on_rejected: true`). Reason: otherwise a
   filter-rejected first break would let a later, higher close become a chase entry on the same level.
4. **Gap jump.** If the breakout candle *opened* above the level (price gapped over it, e.g. Monday open
   or after the daily break), default is **reject** (`skip_gap_breakouts: true`, code `gap_open`).
5. **Guards and filters** in sections 3 and 4 pass.
6. **Signal time** = open of the next M5 candle = *t*. **Entry reference** = ask at that M5 open
   (backtest: M5 open + that bar's spread, floored at 0.08). If that M5 bar does not exist within
   10 minutes, reject with `missing_entry_bar`.

### 2.1 Duplicate prevention

- Key = `swingbreak|version|BUY|swing_time|level`. One signal per key, ever. The key is written to
  SQLite **before** the signal is published, so a restart or reconnect cannot resend it.
- A broken level is never re-armed, even if price falls back below it and breaks again (logged as
  `duplicate`).
- `max_open_signals: 1` (default). A new breakout while this module already has a pending or open signal
  is logged as `position_open` and the level is still consumed. GUESS: keeps exposure simple; 2 would
  still fit inside the 1% combined cap.

## 3. Exit and risk management (initial defaults, not optimised)

All distances use **ATR14 on M30 at the breakout candle** (closed, so no look-ahead). R = entry − stop.

| Rule | Default | Exact behaviour |
|---|---|---|
| Stop-loss | `entry − 2.0 × ATR` | Fixed at signal time. Never widened. Never tightened to fit the account. |
| Take-profit | `3.0 R` | `entry + 3R`. BUY exits on **bid**. `tp_r: null` = no fixed target (trail only). |
| Break-even | on, at `+1.0 R` | When an M5 bid high reaches entry + 1R, the stop moves to the entry price (ask fill), which is net zero after spread. Applies from the next M5 bar. `be_offset_r` (default 0) adds a small lock-in. |
| Trailing stop | on, from `+1.5 R` | After the bid high reaches +1.5R: `stop = max(stop, highest M5 close since entry − 2.0 × ATR_signal)`. Uses M5 closes only (not intrabar ticks), uses the ATR fixed at signal, never loosens. |
| Max holding time | 24 h (48 M30) | Closed at the first M5 open after 24 h. |
| Weekend | Friday 16:30 NY | Any open signal is closed; no new signal from Friday 12:00 NY. Avoids weekend gaps. |
| Rollover window | 16:30–18:00 NY | No new signals (spread spike around the daily break). Open signals are held through it. |
| Signal expiry | 15 min | Manual approval must happen within 3 M5 bars. Expires early if, before approval, price moves more than `max_chase_r` (0.3R) above entry, or touches the stop. Expired signals are kept and marked. |
| Max spread | 0.40 and 10% of stop | Always-on guard, see section 4. |

Backtest resolution (for the later unified backtest): exits checked on M5 bars from the entry bar on; if
stop and target fall inside one M5 bar, the **stop is assumed first** (conservative). Break-even and trail
changes only take effect from the bar after they trigger.

### 3.1 Why these defaults

- **ATR on M30.** It matches the signal timeframe. A D1 ATR stop would be tens of dollars; an M5 ATR stop
  would sit inside the breakout candle's own noise.
- **2.0 × ATR.** The breakout candle is often 1–2 ATR tall, and entry is at its close. A 1×ATR stop
  usually sits inside that candle, so ordinary retests would stop it out. 2×ATR normally puts the stop
  back under the broken level, which is where the idea is actually wrong. Starting point only.
- **3R target with trailing on.** Swing breakouts are trend-continuation trades: the payoff comes from
  the few that run. That is also how ZigZag-breakout EAs are usually run (trail rather than small fixed
  target). The 3R cap stops a winner from being handed back over 24 h. Orion uses 2R with trailing off;
  keeping these different is deliberate so the two strategies are not the same trade.
- **Break-even at 1R, trail from 1.5R at 1R distance.** Once trailing starts, the worst outcome is about
  +0.5R. Break-even turns some later winners into zero exits; that cost is accepted and the backtest
  should measure it (it is a parameter, not a fact).
- **24 h hold.** A 12/12 M30 swing is about a day of structure. If the break has not paid within a day,
  the thesis is stale. Holding overnight costs swap; it will be included in the backtest costs.
- **15 min expiry, 0.3R chase limit.** With manual approval, a late fill at a worse price breaks the R:R.

### 3.2 Risk and position size

- `risk_per_trade_pct: 0.5` for this module only. `max_combined_open_pct: 1.0` across all strategies,
  checked against the exposure list from the future integration layer (until then: own signals only).
  The shared `engine.yaml` (London 2% natural-stop rule) is **not touched**.
- `lots = floor_to_lot_step(equity × 0.5% / (stop distance × value per 1.0 price per lot))`, from the
  broker symbol spec. If 0.01 lot already risks more than 0.5%, the signal is still logged and shown,
  marked `unsizable`. The stop is never moved to make it fit.
- **$500 account warning.** 0.01 lot of gold is about $1 per $1 move, so 0.5% of $500 = $2.50 allows a
  stop of at most about $2.50. GUESS: M30 ATR on gold at today's prices is several dollars, so a 2×ATR
  stop will be well above $2.50 and **almost every signal will be `unsizable` on $500**, at 0.5% and very
  likely at 1% too. The module can be paper-tracked, but it cannot be traded at this risk on that account.
  The real numbers will be counted from data in the backtest, not assumed.

## 4. Guards (always on) and quality filters (optional)

**Always-on guards** (data and execution protection, not edge filters):

| Guard | Default | Reject code |
|---|---|---|
| Spread at entry | <= 0.40 absolute and <= 10% of stop distance | `spread_wide`, `spread_vs_stop` |
| Data | breakout M30 complete; ATR warm-up >= 100 M30; entry M5 exists within 10 min | `incomplete_data`, `missing_entry_bar` |
| Live freshness | newest M5 no older than 10 min | `stale_feed` |
| Time | rollover window, Friday cut-off | `rollover_window`, `weekend_cutoff` |
| Risk | combined 1% cap | `combined_risk_cap` |

**Quality filters: all OFF by default.** The rulebook says measure the base rule first, then switch each
filter on **one at a time** with the value below fixed in advance. I cannot say today whether any of them
helps; that needs the backtest.

| Filter | Proposed value when on | Benefit | Trade-off / cost |
|---|---|---|---|
| D1 bullish trend | Close(D-1) > SMA50(D1) of completed days | Avoids buying breakouts inside a daily downtrend. | Gold was above most daily averages for nearly all of 2023+, so it removes few trades in the main window and mostly acts in 2015–2019 and pullback periods. Slow: reacts weeks late at turns. SMA50 (not 200) so it reflects the swing horizon and is not identical to Orion's filter. |
| M30 momentum | RSI14(M30) of the breakout candle >= 55 | Skips weak, drifting closes over the level. | A close above a 12-candle high already implies momentum, so it may be mostly redundant; it also cuts breakouts from tight ranges where RSI is flat. |
| Minimum breakout distance | Close − level >= 0.10 × ATR | Ignores a close a few cents over the level. | Larger values mean later, worse entries and fewer trades. |
| ATR volatility | M30 ATR between the 20th and 90th percentile of the last 20 trading days (strictly earlier bars) | Skips dead markets (no follow-through) and chaotic ones (very wide stops, news). | Breakouts often start from low volatility, so the lower bound may remove the best ones. Earlier London research (EXP-016) found volatility filters did not help there. |
| Stricter spread | e.g. <= 0.20 | Tighter cost control than the guard. | With a 0.08 normal spread it rarely triggers outside rollover/news. |
| False-breakout rejection | `mode: strong_close` (close in the top 30% of the candle range) or `confirm_close` (the next M30 also closes above the level; signal moves 30 min later) | Filters wicky pokes that are typical stop-runs above swing highs. | `strong_close` is cheap; `confirm_close` gives a later, worse entry and misses fast moves. EXP-016: confirmation/retest variants did not improve London. |

Ideas noted, not included unless you want them: news blackout (existing `features/news.py`), and
"headroom" (skip if an older, higher unbroken swing high is within 1R above entry).

## 5. Indicator calculations (exact)

- **ATR14 (M30), Wilder:** `TR = max(H−L, |H−Cprev|, |L−Cprev|)`; first ATR = mean of the first 14 TR;
  then `ATR = (ATR_prev × 13 + TR) / 14`. Completed M30 only; `Cprev` = previous existing close (a gap
  counts in TR). First usable after 100 M30 candles.
- **RSI14 (filter):** Wilder RSI on completed M30 closes.
- **SMA50 D1 (filter):** mean of the 50 completed D1 closes ending with D-1. Forming day never used.
- **ATR percentile (filter):** rank of the current ATR among M30 ATRs of the previous 20 trading days.

## 6. Repainting and look-ahead prevention

1. **Completed candles only.** M30 exists only after its close and only with all six M5 bars; the live
   loop uses `closed_bars()` / `as_of()` from `data/candles.py`.
2. **Swing known only at `known_at`.** A swing is stored with `known_at` = close of candle i+12, and every
   query filters `known_at <= t`. The breakout candle must also open at or after `known_at`.
3. **Fixed-window fractal, no deviation ZigZag.** Nothing after `known_at` can change a swing, so the
   swing list is append-only; superseded/broken are new states, not edits.
4. **Indicators frozen at the signal.** ATR, RSI and SMA are taken from candles closed at *t*; stop, TP
   and trail distance never use later values.
5. **Entry at the next bar's open**, with spread, never at the breakout close.
6. **Tests that prove it** (synthetic data, no MT5): truncation invariance (cutting all data after *t*
   never changes any decision at or before *t*); a swing is invisible at `known_at − 1 s` and visible at
   `known_at`; a forming M30 or forming D1 is never used; incremental (bar-by-bar live) and batch
   (backtest) runs produce identical swings and signals.

## 7. Logging

JSON log lines (`get_logger`, `extra=`) plus SQLite rows for: `swing_confirmed` (level, swing_time,
known_at, depth), `swing_rejected` (data_gap), `level_superseded`, `breakout` (candle, close, distance in
ATR), `signal` (full fields), `rejected` (with code), `expired`, and later `exit` events.

Every signal stores: key, strategy + version, direction BUY, swing time + level + known_at, breakout M30
open/close (UTC), signal time (UTC), breakout close, entry reference, stop, TP, R in price, ATR, spread,
suggested lots at 0.5% or `unsizable`, expiry time, each filter checked with its value, a plain-English
reason (e.g. "BUY: M30 closed 4,031.2 above swing high 4,028.7 from 03:30 UTC, confirmed 10:00 UTC"),
status (pending / approved / expired / closed).

Reject codes: `gap_open`, `duplicate`, `position_open`, `spread_wide`, `spread_vs_stop`,
`incomplete_data`, `missing_entry_bar`, `stale_feed`, `rollover_window`, `weekend_cutoff`,
`combined_risk_cap`, `filter_<name>`, `unsizable` (logged, still shown).

## 8. All configurable parameters (`config/swingbreak.yaml`)

```yaml
strategy: swingbreak
version: 1.0.0
symbol: XAUUSD
execution_mode: signals_only        # validator rejects anything else
direction: buy_only                 # validator rejects anything else
manual_approval_required: true
signal_tf: M30
execution_tf: M5

swings:
  left: 12
  right: 12
  tie_rule: first_of_plateau        # | strict
  min_depth_atr: 0.0                # ZigZag-style depth, 0 = off
  reject_on_data_gap: true
  level_selection: most_recent      # | any_unbroken
  max_level_age_bars: 0             # 0 = off

entry:
  skip_gap_breakouts: true
  consume_on_rejected: true
  max_open_signals: 1
  entry_bar_max_delay_min: 10

exits:
  atr_period: 14
  atr_warmup_bars: 100
  stop_atr_mult: 2.0
  tp_r: 3.0                         # null = trail only
  breakeven: {enabled: true, trigger_r: 1.0, offset_r: 0.0}
  trailing:  {enabled: true, start_r: 1.5, atr_mult: 2.0, price: m5_close}
  max_hold_hours: 24
  friday_close_ny: "16:30"
  no_new_signal_friday_after_ny: "12:00"
  rollover_block_ny: ["16:30", "18:00"]
  expiry_minutes: 15
  max_chase_r: 0.3
  same_bar_stop_first: true

guards:
  max_spread: 0.40
  max_spread_pct_of_stop: 10
  min_spread_floor: 0.08
  max_feed_age_min: 10

risk:
  risk_per_trade_pct: 0.5
  max_combined_open_pct: 1.0

filters:                            # all off by default; test one at a time
  d1_trend:      {enabled: false, sma_period: 50}
  m30_momentum:  {enabled: false, rsi_period: 14, min_rsi: 55}
  min_break_distance: {enabled: false, atr_mult: 0.10}
  atr_band:      {enabled: false, lookback_days: 20, min_pct: 20, max_pct: 90}
  strict_spread: {enabled: false, max_spread: 0.20}
  false_break:   {enabled: false, mode: strong_close, strong_close_top_pct: 30}
```

## 9. Potential weaknesses (known before any test)

1. **Long-only during a gold bull market.** Gold rose strongly through 2023–2026, so any BUY rule looks
   good there. A positive result may be "gold went up", not an edge. The backtest must compare against
   simply holding gold over the same hours, and must include 2015–2019 (sideways/down years).
2. **Confirmation lag.** The level is known 6 hours after the swing candle. Highs that are taken out
   within 6 hours never become swings, so the strategy only trades levels that held for half a day.
3. **Obvious levels attract stop-runs.** Swing highs are where buy-stops cluster; false breaks that close
   just above and reverse are common. This project's earlier research found M5 breakouts and sweeps near
   50/50 after costs (EXP-016 and before).
4. **Late entry.** Entry is after the breakout candle closes, often after a large candle; the stop then
   sits far below and R is large.
5. **"Most recent" ignores older resistance.** Breaking a fresh, lower swing high can run straight into an
   older, higher unbroken one.
6. **$500 sizing** (section 3.2): nearly every signal likely `unsizable`.
7. **Overnight holding** adds swap and rollover-spread risk; weekend gaps are avoided only by the Friday close.
8. **Trailing on M5 closes in the backtest** will differ from a trader managing ticks by hand. Results
   for BE/trail are approximations.
9. **Manual approval latency** worsens fills; expiry and chase limit only cap it.
10. **Overlap with Orion.** Both are long-biased breakouts in the same market, so signals will cluster on
    the same up-days and the 1% combined cap will often bind when both fire.
11. **Trade count unknown.** I have not counted how many 12/12 M30 swing breaks occur per year; reaching
    the rulebook's 200 trades in the 2023+ window is not guaranteed.
12. **Parameter sensitivity.** 12/12 is your starting value, not a tested one. The later backtest should
    check neighbours (e.g. 8/8, 16/16) once, not optimise over them.

## 10. Planned structure (after approval)

```
config/swingbreak.yaml
src/quant_engine/swingbreak/
  config.py      # typed settings + validation (signals_only, buy_only enforced)
  bars.py        # M30 from M5 with completeness flags; D1 via the shared day builder
  swings.py      # fractal detection, known_at, lifecycle (confirmed/superseded/broken)
  indicators.py  # Wilder ATR, RSI, SMA, ATR percentile
  rules.py       # pure function: bars as of t -> signal | rejection (no I/O)
  manage.py      # BE / trailing / TP / max hold / Friday close / expiry state machine
  risk.py        # 0.5% sizing, unsizable, 1% combined cap check
  store.py       # SQLite swings, signals, rejections, duplicate keys
  service.py     # paper scan loop on live MT5 data via SafeMT5; no Telegram until you approve
tests/test_swingbreak_*.py   # synthetic data, no MT5
```
Same base branch as Orion (on top of PR #11) only to reuse the shared D1 day builder and broker symbol
spec. No strategy logic is shared with Orion, London or the D1 breakout module, and none of them changes.

Tests will cover: swing confirmation (12/12, plateaus, strict vs first-of-plateau, not visible before
`known_at`, data gaps, weekend/closure spanning windows, depth rule), breakout detection (strict close,
equal-to-level, opened-before-known_at, gap jump, most_recent vs any_unbroken, superseded levels),
duplicates and restarts, consume-on-rejected, max open signals, truncation invariance, incremental vs
batch equality, every guard and filter, BE / trail / TP / max hold / Friday close / expiry, stop-first in
one bar, sizing and `unsizable`.

## 11. Questions for you (defaults used if you don't answer)

1. **Level rule:** only the most recent swing high (default) or any unbroken swing high?
2. **Exits:** 3R target + break-even + trailing (default), or trail only with no fixed target?
3. **Overnight:** hold up to 24 h including overnight (default), or close every signal before the daily
   17:00 NY rollover like Orion?
4. **Name:** code package `swingbreak` (default) so nothing in the repo looks like the commercial
   product's name; the Telegram/dashboard label can still say "Strategy 2 (Happy Gold-inspired)".
