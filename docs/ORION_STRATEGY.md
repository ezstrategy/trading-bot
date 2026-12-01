# Strategy 1: Orion-Inspired XAUUSD Breakout

Version **orion 1.0.0** (`config/orion.yaml`, package `src/quant_engine/orion/`). Status: **built, paper
mode, not backtested**. Spec approved by the owner on 2026-11-30 with two decisions:

1. the SMA200 trend test uses the **completed D1 candle close** (`trend.test: close`);
2. if the trading day **opens beyond** the previous day's high (low), that day's BUY (SELL) breakout is
   **skipped** (`entry.skip_gap_breakouts: true`, logged as `gap_open`).

All other proposed defaults are unchanged. Owner risk decisions for all four strategies (2026-11-30):
$500 account at 1:500, 0.5% ($2.50) per trade, 1% ($5) combined open risk across strategies, never
above; UNSIZABLE signals (0.01 lot risks more than allowed) are kept as paper signals and the ATR stop
is never tightened; paper and executable-account performance are reported separately.

This is an independent implementation of a trend-filtered previous-day breakout. It is not a copy of
any commercial "Orion" EA and makes no claim about how that product works or performs. Signals only:
nothing in this module can place, modify or close an order, and every signal needs manual approval.

## 0. Definitions used everywhere

| Term | Exact meaning |
|---|---|
| Time | All times UTC, tz-aware. A bar's `time` is its **open** time; it is final at `open + timeframe`. |
| Prices | MT5 bars are **bid** prices. Ask = bid + spread (spread from the bar, floored at the broker's 0.08). |
| Trading day | The metals/FX day ending **17:00 New York** (DST-correct). Sunday-evening trading belongs to Monday. Same builder as the D1 breakout module (`breakout/daily.py`), so Monday's "previous day" is Friday. GUESS: your broker's server D1 uses this boundary (true for GMT+2/+3 servers). Configurable (`utc_midnight` available). |
| D1 candle | Aggregated from M5. Final only at its official close (17:00 NY). "Previous completed day" for any moment inside day D is **day D-1**. A D1 with fewer than 100 M5 bars is flagged `incomplete`. |
| M15 candle | Aggregated from the three M5 bars at :00/:05/:10, :15/:20/:25, etc. (UTC). Built only if **all three** M5 bars exist; otherwise the M15 is missing and logged, never patched. Final at open + 15 min. |
| Level | `PDH` = high of day D-1, `PDL` = low of day D-1. |

## 1. Entry rules

Evaluated once at every M15 close time *t* (live: as soon as the M5 bar starting at *t* exists).
Inputs are only bars with close time <= *t*.

### 1.1 Daily trend state (fixed for the whole of day D)

```
SMA200(D-1) = mean of the closes of the 200 completed D1 candles ending with D-1 (D-1 included)
Trend(D)    = BULL  if Close(D-1) > SMA200(D-1)
              BEAR  if Close(D-1) < SMA200(D-1)
              NONE  if equal, or fewer than 200 usable D1 candles, or D-1 incomplete
```
Owner decision 2026-11-30: "the previous daily candle is above the SMA" = its **close** is above it.
Alternative available in config: `trend_test: whole_candle` (BULL needs Low(D-1) > SMA, BEAR needs High(D-1) < SMA, otherwise NONE).

### 1.2 BUY

1. `Trend(D) == BULL`.
2. A completed M15 candle in day D has `Close > PDH` (strictly greater; equal is not a breakout).
3. It is the **first** such M15 close in day D for the BUY side (duplicate rule, 1.4).
4. Gap rule (owner decision 2026-11-30): if day D's first M5 candle **opens** above PDH, the level was jumped, not broken: no BUY that day (`skip_gap_breakouts: true`), logged as `gap_open`.
5. All guards in section 3 pass (data, spread, time window, optional filters).
6. Signal time = open of the next M5 candle = the M15 close time *t*. Entry reference = ask at that M5 open (backtest: M5 open + spread).

### 1.3 SELL

Mirror image: `Trend(D) == BEAR`, first completed M15 with `Close < PDL`, gap rule if day D opens below PDL, guards pass, entry reference = bid at the next M5 open.

Only one direction can be live per day because the trend state is fixed for the day.

### 1.4 Duplicate prevention

- Key = `orion|version|direction|day D|level`. One signal per key, ever. The key is stored in SQLite before the signal is published, so a restart cannot resend it.
- After the first breakout in a direction, later closes beyond the same level that day are logged as `duplicate` and ignored, even if price fell back inside and broke again.
- Configurable alternative: `rearm: after_close_inside` (allow one more signal after an M15 close back inside the level). Default `once_per_day`.

## 2. Exit and trade-management rules

All distances use **ATR14 on M15** at the breakout candle (it is closed, so this is not look-ahead).

| Rule | Default | Exact behaviour |
|---|---|---|
| Stop-loss | `entry ∓ 2.0 × ATR` | BUY: entry − 2.0·ATR; SELL: entry + 2.0·ATR. Fixed at signal time, never widened. |
| Take-profit | `2.0 R` | R = abs(entry − stop). BUY TP = entry + 2R. Spread is accounted for: BUY exits on bid, SELL exits on ask. |
| Break-even | on, at `1.0 R` | When price has reached +1R, the stop moves to entry + costs (spread). Applies from the next M5 bar. |
| Trailing stop | **off** | If enabled: after +`trail_start_r` (1.0R), stop trails `trail_atr_mult` (2.0) × ATR behind the best close, M5 closes only, never loosens. |
| Max holding time | 8 h | Closed at the first M5 open after 8 hours. |
| Daily cut-off | 16:45 NY | Any open signal is closed before the 17:00 NY rollover (spread spike, swap). |
| Last new signal | 15:30 NY | No new signal after this, so every trade has some time before the cut-off. |
| Signal expiry | 15 min | Manual approval must happen within 3 M5 bars. The signal also expires early if, before approval, price moves more than `max_chase_r` (0.3R) past entry, or touches the stop. Expired signals are marked, not deleted. |

Backtest resolution (for the later unified backtest): exits checked on M5 bars from the entry bar on; if stop and target are both inside one M5 bar, the **stop is assumed first** (conservative).

### Why these defaults (reasoning, not optimisation)

- **ATR on M15, not D1.** This is an intraday strategy. A D1-ATR stop on gold is tens of dollars (seen in the D1 breakout module), far too wide for a same-day trade.
- **2.0 × ATR.** One ATR is the normal size of a single M15 bar, so a 1×ATR stop sits inside ordinary noise and a breakout candle's own range often exceeds it. Two ATR typically places the stop back below the broken level and the breakout candle. It is a reasoned starting point, not a tested optimum.
- **2R target.** Your earlier 1:2 preference; also the common baseline for breakout systems, which usually win less than half the time and need payoffs above 1R.
- **Break-even at 1R on, trailing off.** Break-even caps the damage of a failed breakout that first moved in favour. A trailing stop plus a fixed 2R target changes little and adds a second moving part; it stays available for the backtest to compare.
- **8 h / 16:45 NY.** A breakout that has gone nowhere for a full session has failed; closing before rollover avoids the spread spike and swap.
- **15-minute expiry, 0.3R chase limit.** With manual approval, a late fill at a worse price destroys the planned R:R. Better to drop the signal.

## 3. Guards and market-protection filters

**Always on (data and execution guards, not edge filters):**

| Guard | Default | Purpose |
|---|---|---|
| Spread | max **0.40** and max **10% of stop distance** | Normal spread is about 0.08; above 5× normal the market is thin (rollover, news). The % rule stops a small-ATR signal from being eaten by costs. |
| Data | D1(D-1) complete, 200 D1 available, M15 has all 3 M5 bars, entry M5 bar exists within 10 min | Missing or short data = no signal, logged with the reason. Nothing is filled in. |
| Live freshness | newest M5 no older than 10 min | Protects against acting on a stale feed after a disconnect. |

**Optional filters, all OFF by default.** Reason: the rulebook says hypothesis first and no stacking of filters before the base rule is measured. The unified backtest should measure the base rules first, then each filter switched on **one at a time** with the value below fixed in advance. I cannot tell you today whether any of them improves quality; that needs the backtest.

| Filter | Proposed value when on | Purpose | Prior evidence from this project |
|---|---|---|---|
| ATR volatility band | M15 ATR between the 20th and 90th percentile of the last 20 days | Skip dead markets (breakouts that fail for lack of follow-through) and chaotic ones (stops too wide, news). | EXP-016: volatility filters did not improve the London breakout. |
| Minimum breakout distance | close beyond level by >= 0.10 × ATR | Ignore a close a few cents past the level. | None yet. |
| False-breakout protection | `mode: two_closes` (2 consecutive M15 closes beyond) or `strong_close` (close in the outer 30% of the candle's range) | Avoid stop-hunts just through yesterday's high/low. Costs a later, worse entry. | EXP-016: entry on close/retest variants did not improve London. |
| News protection | no signal 30 min before to 30 min after a high-impact USD event | Avoid NFP/CPI/FOMC spikes. Uses the existing news calendar (`features/news.py`, official history file on your PC). | EXP-016b: the news filter did not improve London. |
| Session window | e.g. London+NY only | Asian-hour breakouts of the previous day's range are often thin. | None for this rule. |

## 4. Indicator calculations (exact)

- **SMA200 (D1):** arithmetic mean of 200 D1 closes, D-1 included. Incomplete D1 candles (holiday short days) are kept as real sessions; if more than 5 of the 200 are flagged incomplete, Trend = NONE and the day is logged as `sma_data_insufficient`.
- **ATR14 (M15), Wilder:** `TR = max(H−L, |H−Cprev|, |L−Cprev|)`; first ATR = mean of the first 14 TR; then `ATR = (ATR_prev × 13 + TR) / 14`. Computed on completed M15 only, warm-up of at least 100 M15 bars before first use. A missing M15 resets nothing; TR uses the previous **existing** close (gap included in TR, which is correct for risk).
- **PDH / PDL:** max high / min low of all M5 bars of day D-1.
- **ATR percentile (optional filter):** rank of the current ATR among the ATRs of the last 20 trading days of M15 bars (strictly earlier bars).
- **Position size (shown in the signal):** shared `size_signal`: loss per lot = (|entry − stop| + slippage) × contract size + commission; lots = allowed risk / loss per lot, rounded down to the broker's lot step. See section 5.

## 5. Risk settings (shared account rules)

Orion sizes through the shared account rules (`live/risk.py`, `docs/RISK_RULES.md`, `engine.yaml` -> `risk`),
which it reads but never changes:

- 0.5% of equity per trade ($2.50 on the $500 fallback account), at Orion's own ATR stop, costs included
  (spread is already in entry/stop; slippage on both fills is added: GUESS 2 points per fill).
- At most 1% combined open risk across every strategy, through the shared `OpenRiskBook`
  (`data/open_risk.json`). A signal gets at most the room left, at the same stop (fewer lots, never a
  tighter stop).
- `UNSIZABLE` (minimum lot would risk more than 0.5%) and `BLOCKED_OPEN_RISK` (no room left under 1%)
  signals are kept and followed as paper signals; they add no open risk.
- An `EXECUTABLE` signal is added to the shared book when it is generated (pending approval reserves the
  risk) and removed when it is declined, expires or finishes on paper; its risk counts 0 once break-even
  has moved the stop to entry.
- `manual_approval_required: true` in `orion.yaml`, which cannot be switched off.

## 6. What every signal stores

id/key, strategy + version, direction, day D, breakout M15 open/close (UTC), signal time (UTC), level (PDH/PDL), breakout close, entry reference, stop, TP, R in price, R:R, ATR, SMA200, Close(D-1), spread at signal, suggested lots and size status (`EXECUTABLE` / `UNSIZABLE` / `BLOCKED_OPEN_RISK`), expiry time, filters that were checked and their values, plain-English reason (e.g. "BUY: D1 close 4,012.3 above SMA200 3,780.1; M15 closed 4,028.6 above PDH 4,025.9"), status (pending approval / approved / expired / closed).

**Rejected setups** are logged too, with a reason code: `trend_none`, `counter_trend`, `gap_open`, `duplicate`, `spread_wide`, `spread_vs_stop`, `after_cutoff`, `incomplete_data`, `missing_entry_bar`, `filter_<name>`, plus `atr_warmup`, `prev_day_missing`, `sma_data_insufficient` (section 8). Size outcomes are stored on the signal, not as rejections. JSON log line + SQLite row.

## 7. Implementation notes (decisions made while coding)

- **One code path.** `rules.scan()` is a pure function of the M5 data and `as_of`. The paper service
  calls it every cycle and a later backtest will call the same function, so live and historical
  signals follow identical rules. Re-running it never changes a past decision (tested by appending
  future data and by changing candles after the decision time).
- **What a breakout "uses up".** The first M15 close beyond the level is THE breakout of that side for
  the day. If a guard or filter rejects it, that breakout is consumed and logged; a later close beyond
  the same level is a `duplicate`, not a second chance. With `rearm: after_close_inside` one more
  breakout is allowed after an M15 close back inside (`max_rearms`). With `false_breakout.mode:
  two_closes` the next M15 close decides: beyond = signal on that close, inside = `filter_false_breakout`.
- **Entry price.** Replay: the open of the M5 candle starting at the M15 close (or the first one within
  `entry_max_delay_minutes`), plus the spread for a BUY. Live: if that candle has only just opened, the
  current MT5 bid/ask is used (`entry_source: live_quote`). If neither exists yet, the breakout is left
  undecided and decided on the next cycle; if no candle opened in time, `missing_entry_bar`.
- **Gap rule** uses the day's first M5 open (the 18:00 NY reopen in normal weeks).
- **Missing data.** Duplicate or invalid M5 rows are excluded and reported (`issues`), never patched.
  An M15 needs all 3 M5 candles. A weekday with no data between D-1 and D blocks day D
  (`prev_day_missing`) unless it is listed in `day.holidays_mmdd` (12-25, 01-01). GUESS: other
  exchange holidays have short sessions in MT5 data rather than none; extend the list if the real
  data shows otherwise.
- **Paper outcome** is theoretical: filled at the reference entry, exits per section 2, stop first if
  both levels are inside one M5 candle. Approval state is kept separately (`pending_approval`,
  `approved`, `declined`, `expired`); approval only records the owner's decision.
- **Combined risk** uses the shared `OpenRiskBook` (section 5), so it already counts every strategy that
  registers there (the London breakout does). The London breakout's own risk change was done in its
  own thread and is not touched here.
- **Telegram** is not wired (paper mode only); `mode` accepts only `off` and `paper`.

## 8. Rejection codes

`trend_none`, `counter_trend`, `gap_open`, `duplicate`, `prev_day_missing`, `incomplete_data`,
`sma_data_insufficient`, `atr_warmup`, `after_cutoff`, `missing_entry_bar`, `spread_wide`,
`spread_vs_stop`, `filter_atr_band`, `filter_min_breakout_distance`, `filter_false_breakout`,
`filter_news`, `filter_session`. Size outcomes (stored with every signal, not rejections):
`EXECUTABLE`, `UNSIZABLE`, `BLOCKED_OPEN_RISK`.

## 9. Files

```
config/orion.yaml                    every parameter (strategy-specific only)
src/quant_engine/orion/
  __init__.py                        public API
  config.py                          pydantic settings; refuses live mode, >1% combined, auto-approval
  bars.py                            M5 checks, M15 from M5, D1 via the shared NY-17:00 day builder
  indicators.py                      SMA, true range, Wilder ATR, ATR percentile
  rules.py                           scan(): signals + rejected setups (pure, no I/O)
  manage.py                          paper trade management + approval expiry
  risk.py                            adapter to the shared live/risk.py rules (0.5% / 1% / UNSIZABLE)
  store.py                           SQLite: signals, rejections, append-only events
  service.py                         paper loop on live MT5 data (via the existing SafeMT5 collector)
  commands.py                        orion-scan / orion-run / orion-status / orion-approve / orion-decline
tests/orion_helpers.py               synthetic data builders (test shapes only)
tests/test_orion_rules.py            rules, owner decisions, look-ahead, boundaries, data, filters
tests/test_orion_trade.py            management, expiry, sizing, store, service, CLI
```
Shared code reused without changes: `live/risk.py` (account rules + open-risk book), `breakout/daily.py` (D1 builder), `instruments.py` (broker spec),
`data/` (collector, storage, quality), `logging_setup.py`. Changed outside the package: `cli.py`
(sub-commands registered) and `docs/EXPERIMENT_LOG.md` (EXP-023 registration).

## 10. Commands (on the PC)

```
python -m quant_engine orion-scan [--start 2015-01-01]   list every signal / rejected setup to CSV (no performance numbers)
python -m quant_engine orion-run [--once]                paper service on live MT5 data
python -m quant_engine orion-status                      recent signals, rejections, paper vs executable summary
python -m quant_engine orion-approve KEY [--note ...]    record a manual approval (refused after expiry)
python -m quant_engine orion-decline KEY
```
`orion-scan` prints the M5 candle count per year and names any year of 2015-2019 that is missing.

## 11. Weaknesses and failure conditions (known before any test)

1. **The idea is very widely known.** Previous-day high/low breakouts are the most common level in retail trading, so stop-hunts just beyond them are frequent. This project's earlier research found M5 breakouts and sweeps near 50/50 after costs, and adding previous-day levels did not help the London breakout (EXP-016).
2. **SMA200 is slow and one-sided right now.** Gold has been above its D1 SMA200 for most of 2023 onward, so almost all signals will be BUYs and SELL results will rest on very few trades. Any positive result risks being "gold went up" rather than an edge; the backtest must report long and short separately.
3. **Stop size vs a $500 account.** 0.01 lot of gold moves about $1 per $1 move. 0.5% of $500 is $2.50, so any stop wider than $2.50 cannot be sized. With a 2×ATR M15 stop, nearly every signal will be `UNSIZABLE` on $500. The strategy can be paper-tracked, but not traded at 0.5% on that account.
4. **Asian-hour breakouts.** The day starts at 17:00 NY, so many first breaks happen in thin Asian trading with small ATR (tight stops) and then get hit at the London open.
5. **News spikes** can close an M15 beyond the level and reverse within minutes; the news filter is off by default.
6. **Broker day boundary.** If your broker's D1 uses a different close, PDH/PDL differ from what you see on your chart. Configurable, but must match.
7. **Manual approval latency.** Fills will be later and worse than the reference entry; the 15-minute expiry and chase limit only cap this.
8. **Whipsaw days** produce one loss and then no re-entry under `once_per_day`, missing the real move later in the day.
9. **Break-even at 1R** turns some eventual 2R winners into zero; it is a trade-off, not a free improvement.
10. **Warm-up:** 200 D1 candles (about 10 months) before the first signal on any fresh data set.

