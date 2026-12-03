# Strategy 4: XAUUSD D1/H4 Trend Pullback, BUY only (specification, for approval)

Status: **SPEC ONLY, nothing coded yet.** Proposed version: `trend_pullback 1.0.0`.
Signals only. Nothing in this module can place, modify or close an order. Every signal needs manual
approval. No backtest, optimisation or profitability claim is part of this stage. Every default
below is a reasoned starting point, not a tested value.

---

## 0. Definitions used everywhere

| Term | Exact meaning |
|---|---|
| Time | All times UTC, tz-aware. A bar's `time` is its **open** time; it is final at `open + timeframe`. |
| Prices | MT5 bars are **bid**. Ask = bid + spread (bar spread, floored at your broker's 0.08). BUY entry is filled at ask, BUY exits (stop, TP, BE, trail, time) at bid. |
| Trading day | The metals day ending **17:00 New York** (DST-correct), same as Orion and the D1 breakout module. Sunday-evening trading belongs to Monday. GUESS: your broker's D1 uses this boundary (true for GMT+2/+3 servers). `day_boundary: ny_close` default, `utc_midnight` available. |
| D1 candle | Built from M5 bars of one trading day. **Completed** only at 17:00 NY. Flagged `thin` if it has fewer than 100 M5 bars (holiday sessions). |
| H4 candle | Built from M5 and aligned to the trading day: opens at 17:00, 21:00, 01:00, 05:00, 09:00, 13:00 **NY time**. That equals 00/04/08/12/16/20 on a GMT+2/+3 broker server, so it matches the H4 chart you see in MT5. GUESS: to be checked against your broker's MT5 H4 on the PC before the backtest. Completed only at open + 4 h. Flagged `thin` if it has fewer than `h4_min_m5_bars` (30) of its possible 48 M5 bars. The first H4 of each day normally has ~36 bars because of the 17:00 to 18:00 NY break; that is still normal, not thin. |
| M5 | Execution data only: entry price, spread at entry, and bar-by-bar trade management. |
| *t* | The decision time = close time of the confirmation H4 candle. Only bars with close time <= *t* are visible. |

Notation: `C` = the H4 candle that just completed at *t* (candidate confirmation candle), `P` = the
previous completed H4 candle. `EMA20(C)` = H4 EMA20 value including C's close.

## 1. Exact EMA calculations

```
alpha(n)  = 2 / (n + 1)                      # EMA20: 0.095238, EMA50: 0.039216, EMA200: 0.009950
seed      = simple mean of the first n closes of the series
EMA_n[k]  = alpha * Close[k] + (1 - alpha) * EMA_n[k-1]      for every later completed candle k
```

- Input is the **close of completed candles only**, D1 for the D1 EMAs and H4 for the H4 EMAs.
  The forming D1 / H4 candle is never fed in, so the EMA cannot repaint.
- **Warm-up:** an EMA value is "usable" only after `3 × n` completed candles (EMA200 on D1: 600 D1
  candles, about 2.3 years; EMA50 on H4: 150 H4 candles, about 25 trading days). Before that the
  module returns `warmup` and gives no signal. Your MT5 history from 2015 covers this. With 3 × n the
  seed's influence is below 0.3% of its starting gap.
- **MT5 difference:** MT5's built-in EMA seeds with the first close instead of an SMA. After the
  warm-up both agree to within cents. The implementation will include a check script to compare our
  EMAs against MT5's on your PC (it reads indicator values, it never trades).
- `thin` candles are still real candles and stay in the EMA. Missing candles are **not** filled in;
  the EMA simply steps from the last existing candle. The gap is logged.
- Supporting indicators (H4 unless stated): ATR14 Wilder (`TR = max(H−L, |H−Cprev|, |L−Cprev|)`,
  first ATR = mean of 14 TR, then `ATR = (ATR_prev × 13 + TR) / 14`), plus ADX14 and RSI14 (both
  Wilder) used only by the optional filters.

## 2. D1 trend conditions

Evaluated **at the confirmation time *t***, on the most recent D1 candle whose close is <= *t* (call it `Dlast`).

```
TrendBull(t) = EMA50_D1(Dlast) > EMA200_D1(Dlast)        # strict
               and both EMAs are past warm-up
               and Dlast is not older than 4 calendar days (covers weekends and holidays)
```

- Inside trading day D (before 17:00 NY), `Dlast` = day D−1. The forming D1 is never used.
- An H4 that closes **exactly at 17:00 NY** closes at the same moment as day D. Day D is then
  completed and is usable at *t*. This is legal (close time <= *t*), and it is the only H4 of the day
  where today's D1 is already known.
- "The bullish trend must remain valid when the H4 setup is confirmed": the trend is checked at *t*,
  not when the pullback started. If the D1 cross turned bearish in between, there is no signal
  (`trend_lost`). Optional stricter check `trend_required_at_touch: false` (default off) also
  requires TrendBull at the touch candle when the touch is on an earlier candle (see A1).
- Trend-state changes (bull→not bull and back) are logged once per D1 close as `tp_trend_state`.

## 3. H4 pullback and confirmation rules

All conditions are tested at *t* on completed candles only.

| # | Rule | Exact test |
|---|---|---|
| H1 | H4 uptrend | `EMA20(C) > EMA50(C)` (strict) |
| H2 | Pullback reached EMA20 | `Low(C) <= EMA20(C)` ("touch or cross", inclusive). `touch_tolerance_atr: 0.0`, so no near-miss counts by default. |
| H3 | Reclaimed EMA20 | `Close(C) > EMA20(C)` (strict) |
| H4 | Momentum confirmation | `Close(C) > High(P)` (strict; equal is not a break) |
| H5 | Data | C is not `thin`; P exists and is the immediately preceding existing H4 |
| H6 | Duplicate | C does not belong to a pullback that already produced a signal (section 3.2) |
| H7 | Trend | TrendBull(*t*) (section 2) |

When all pass: **signal at the open of the next M5 candle** = the M5 bar with open time *t*.
Entry reference = that bar's open + its spread (ask).

### 3.1 Entry-bar handling (no look-ahead, real gaps)

- Normal case: the M5 bar opening at *t* exists → entry there.
- *t* = 17:00 NY (daily break): the next M5 bar opens about 18:00 NY. Allowed, as long as the first
  available bar is within `max_entry_delay_minutes: 65` and passes the spread guard. Spreads are often
  wide in the first minutes after the reopen, so many of these will be rejected as `spread_wide`.
- *t* = Friday 17:00 NY: next bar is Sunday. Rejected as `weekend_gap` (the setup is two days old by then).
- Missing M5 bar beyond the delay → `missing_entry_bar`, logged, not filled.

### 3.2 Duplicate prevention ("one signal per pullback")

A **pullback episode** starts at the first H4 candle (with H1 true) whose low touches EMA20 after
price had been away from it. It ends ("re-arms") only when **`rearm_bars_away: 3` consecutive
completed H4 candles have `Low > EMA20`**, i.e. price has clearly left the EMA zone, or when an H4
closes below EMA50 (pullback failed; anything after that is a new pullback).

- At most **one signal per episode**. Later candles in the same episode that pass H1–H5 are logged as
  `duplicate`.
- Key = `trend_pullback|version|BUY|episode_start_time`, written to SQLite **before** the signal is
  published, so a restart cannot resend it.
- `max_open_signals: 1`: no new signal while a previous one of this module is still pending or open.
  It is logged as `already_in_trade`.

### 3.3 Ambiguities in the brief and the reading I chose

| # | Ambiguity | Default (literal reading) | Alternative in config |
|---|---|---|---|
| A1 | Must the **same** candle touch EMA20 and close above the previous high? Your rules 3–5 all say "the H4 candle", so the default is yes. That is strict: it needs one candle that dips to the EMA and then closes above the prior high. | `touch_lookback_bars: 0` (same candle) | `1` or `2`: the touch may be on C or the 1–2 candles before it, and C only has to close above EMA20 and above High(P). This is the more common "red pullback candle, then green break" pattern and will give more signals. |
| A2 | Which EMA20 value is the low compared with? | EMA20 **including C's close** (what the chart line shows at that candle) | `touch_ema_ref: previous` = EMA20(P), the value known when C opened |
| A3 | Is EMA20 > EMA50 needed only at C? | Only at C | `ema_order_bars: 2` (at P and C) |
| A4 | When is the D1 trend checked? | At *t* only | Also at the touch candle (A1 alternative only) |
| A5 | What if the pullback low goes below EMA50? | Still allowed if C closes back above EMA20 and H1 still holds; logged as `deep_pullback` | Optional filter "max depth" not added unless you want it |
| A6 | "Pull back towards EMA20" | Fully defined by the touch test H2; optional min-depth filter (section 5) adds "a real pullback, not a drift along the EMA" | |
| A7 | H4 and D1 boundaries | NY-close aligned (section 0) | `utc_midnight` |
| A8 | Previous candle when there was a data gap | The previous **existing** H4; if more than 8 h older than C, `incomplete_data` | |

## 4. Stop-loss, take-profit and trade management (proposal)

ATR = H4 ATR14 (Wilder) at C. C is completed, so this is not look-ahead.

| Rule | Default | Exact behaviour | Why |
|---|---|---|---|
| Stop-loss | `entry − 1.5 × ATR` | Fixed at signal time, never widened. `stop_mode: atr`. | Entry is near C's close and C's low sits on EMA20, usually about 1 ATR below. 1.5 × ATR puts the stop roughly half an ATR under the pullback low, outside normal H4 noise. A 1 × ATR stop would often sit inside the signal candle. Alternative `stop_mode: pullback_low` (`lowest low of the episode − 0.25 × ATR`) is available for the backtest to compare. |
| Take-profit | `2.0 R` | R = entry − stop. TP = entry + 2R, hit on bid. | Trend-following systems usually win less than half the time, so the payoff must be above 1R. 2R also matches Strategies 1–3, which makes the unified comparison fair. |
| Break-even | on, at `+1.0 R` | When bid reaches entry + 1R, stop → entry + spread at entry. Active from the next M5 bar. | Limits the damage of a pullback that turns into a reversal after a first push. It also turns some later 2R winners into scratches; that trade-off is measured, not assumed. |
| Trailing stop | **off** | If on: `trail_mode: atr` (after +1.5R, stop = highest M5 close since entry − 2 × H4 ATR, updated on M5 closes, never loosens) or `trail_mode: ema20` (after each H4 close, stop = EMA20 − 0.25 × ATR if higher). TP is removed when trailing is on (`tp_with_trail: false`). | A trend strategy is the natural place for a trail, but trail + fixed 2R adds a second moving part. The baseline stays simple; the backtest compares "2R fixed" with "trail, no TP". |
| Max holding period | `30` H4 candles (5 trading days) | Closed at the first M5 open after the 30th H4 close. | An H4 pullback that hasn't reached 2R in a week has lost its momentum. |
| Weekend | `close_before_weekend: true` | Closed at Friday 16:45 NY. | Gold can gap far beyond a stop over the weekend, and a manual trader can't react. Turn off if you want weekend holds. |
| Max spread | `max_spread: 0.40` and `max_spread_pct_of_stop: 5` | Checked at the entry bar. | Your normal spread is 0.08. Above 5× normal the market is thin (reopen, news). Stops here are wide, so 5% of stop is a loose second check. |
| Signal expiry | `60` minutes | The signal expires if not approved within 60 min, or earlier if, before approval, ask moves more than `max_chase_r: 0.25` R above entry or bid touches the stop. Expired signals are marked, not deleted. | An H4 setup survives an hour, but a late, higher fill destroys the planned R:R. |

Backtest resolution (for the later unified backtest): exits checked on M5 bars from the entry bar
on; if stop and TP are both inside one M5 bar, the **stop is assumed first** (conservative).

## 5. Optional filters (all OFF by default)

The rulebook says measure the base rule first, then switch on **one filter at a time** with the
value fixed in advance. I cannot tell you yet whether any filter helps; that needs the unified
backtest. The "expected effect" column is reasoning, not evidence.

| Filter | Exact test when on (proposed value) | Expected effect |
|---|---|---|
| D1 EMA200 slope | `EMA200_D1(Dlast) − EMA200_D1(Dlast − 20 days) > 0` | Removes signals when EMA50 is above a flat or falling EMA200 (late-cycle / topping). Few removals in 2023+, since gold trended up. |
| H4 trend strength | `(EMA20(C) − EMA50(C)) / ATR >= 0.5` | Requires a clear H4 trend, not two EMAs braided together. Fewer signals in ranges. |
| ADX | `ADX14(H4) at C >= 20` | Same aim as trend strength, measured differently. Likely overlaps with it, so they should not both be on. |
| RSI momentum | `50 <= RSI14(H4) at C <= 75` | Momentum has resumed but isn't overbought. May remove the strongest breakaway candles. |
| ATR volatility | H4 ATR at C between the 20th and 90th percentile of the previous 120 H4 ATRs | Skips dead markets and chaotic (news) markets. Earlier project tests (EXP-016) found no gain from volatility filters on the London breakout; different strategy, so it is still worth one test. |
| Min pullback depth | `(highest High of the 10 H4 candles before the episode start − lowest Low of the episode) >= 1.0 × ATR` | Ensures a real pullback, not price drifting along EMA20. Fewer, cleaner setups. |
| Spread | Always on as a guard (section 4). An optional stricter relative check: spread <= 2 × the median spread of the last 20 days at that time of day. | Avoids unusual cost spikes. |

Every filter result (pass/fail and its value) is stored with each signal and each rejection, so the
backtest can show what each filter would have removed without rerunning the scan.

## 6. Configurable parameters (`config/trendpullback.yaml`)

```yaml
strategy: trend_pullback
version: 1.0.0
symbol: XAUUSD
direction: buy_only            # validator rejects anything else
execution_mode: signals_only   # validator rejects anything else
manual_approval_required: true # not switchable in this module
day_boundary: ny_close         # ny_close | utc_midnight
timeframes: {trend: D1, setup: H4, execution: M5}

ema:
  d1_fast: 50
  d1_slow: 200
  h4_fast: 20
  h4_slow: 50
  warmup_multiple: 3
setup:
  touch_lookback_bars: 0        # A1
  touch_ema_ref: current        # A2: current | previous
  touch_tolerance_atr: 0.0
  ema_order_bars: 1             # A3
  trend_required_at_touch: false
  h4_min_m5_bars: 30
  rearm_bars_away: 3
  max_open_signals: 1
entry:
  max_entry_delay_minutes: 65
  skip_weekend_gap: true
risk:
  risk_per_trade_pct: 0.5       # module-local; engine.yaml untouched
  max_combined_open_pct: 1.0
  atr_period: 14
  stop_mode: atr                # atr | pullback_low
  stop_atr_mult: 1.5
  pullback_low_buffer_atr: 0.25
  tp_r: 2.0
  breakeven: {enabled: true, trigger_r: 1.0}
  trailing: {enabled: false, mode: atr, start_r: 1.5, atr_mult: 2.0, ema_buffer_atr: 0.25}
  max_hold_h4_bars: 30
  close_before_weekend: true
  max_spread: 0.40
  max_spread_pct_of_stop: 5
  expiry_minutes: 60
  max_chase_r: 0.25
filters:                         # all off
  d1_ema200_slope: {enabled: false, lookback_days: 20}
  h4_trend_strength: {enabled: false, min_ema_gap_atr: 0.5}
  adx: {enabled: false, period: 14, min: 20}
  rsi: {enabled: false, period: 14, min: 50, max: 75}
  atr_volatility: {enabled: false, lookback_bars: 120, min_pct: 20, max_pct: 90}
  min_pullback_depth: {enabled: false, swing_lookback_bars: 10, min_atr: 1.0}
  relative_spread: {enabled: false, max_vs_median: 2.0, lookback_days: 20}
```

## 7. Logging and what every signal stores

JSON log events (via `get_logger`, `extra=` fields):
- `tp_trend_state` once per D1 close: EMA50, EMA200, bull yes/no, change yes/no.
- `tp_pullback_detected` when an episode starts: candle time, Low, EMA20, EMA50, ATR.
- `tp_confirmation` when C passes H1–H5: Close, High(P), EMA20, filter values.
- `tp_signal` / `tp_rejected` with a reason code: `warmup`, `trend_not_bull`, `trend_lost`,
  `h4_ema_order`, `no_touch`, `no_reclaim`, `no_break_prev_high`, `thin_candle`, `incomplete_data`,
  `duplicate`, `already_in_trade`, `weekend_gap`, `missing_entry_bar`, `spread_wide`,
  `spread_vs_stop`, `filter_<name>`, `unsizable`, `combined_risk_cap`.

Each signal stores: key, version, episode start, C open/close (UTC), signal time, entry reference,
stop, TP, R in price, ATR, all four EMAs, Close(C), High(P), Low(C), spread, suggested lots at 0.5%
(or `unsizable`), expiry time, filter values, status, and a plain-English reason, e.g. "BUY: D1
EMA50 3,912 > EMA200 3,601; H4 EMA20 4,031 > EMA50 4,002; H4 low 4,028 touched EMA20, closed 4,047
above EMA20 and above previous high 4,041."

## 8. Planned structure (after approval)

```
config/trendpullback.yaml
src/quant_engine/trendpullback/
  config.py      # typed settings + validation (buy_only, signals_only enforced)
  bars.py        # H4 and D1 from M5 (NY-close aligned), thin/complete flags, as-of views
  indicators.py  # EMA (SMA seed), Wilder ATR, ADX, RSI, percentiles
  rules.py       # pure function: bars visible at t -> signal | rejection (no I/O)
  episodes.py    # pullback episode tracking / re-arm / duplicate keys
  manage.py      # BE / trailing / max hold / weekend / expiry state machine
  risk.py        # 0.5% sizing, 1% combined cap
  store.py       # SQLite signals + rejections
  service.py     # paper scan loop on live MT5 data via SafeMT5, no Telegram until you approve
tests/test_trendpullback_*.py   # synthetic data, no MT5 needed
```
Only shared infrastructure is reused (bar loading, D1 day builder and symbol spec from the
breakout work, SafeMT5, logging). No strategy logic is shared with Strategies 1–3.

Tests will cover: EMA against a hand-computed series and the SMA seed; warm-up; H4/D1 alignment
across DST changes, Sunday open and Friday close; forming D1/H4 never used; **truncating future
data never changes a past decision**; the 17:00 NY H4 using the just-closed D1; every rule H1–H7
including the equal-value edge cases; A1–A3 alternatives; episodes, re-arm and restart dedupe;
entry delay, weekend gap, missing bars; spread guards; expiry and chase; BE, trail, max hold,
weekend close; stop-before-TP in one bar; sizing and `unsizable`; a source scan that no
`order_send` exists.

## 9. Weaknesses and failure conditions (known before any test)

1. **$500 account cannot trade this at 0.5%.** 0.01 lot of gold = 1 oz, so it moves about $1 per $1
   of price. 0.5% of $500 is $2.50. GUESS (to be measured on your data): recent H4 ATR is roughly
   $20–35, so a 1.5 × ATR stop is about $30–50, which is **6–10% of $500 at the minimum 0.01 lot**.
   Nearly every signal will be marked `unsizable`. Trading it at 0.5% needs about $6,000–10,000
   equity. Paper signals still work.
2. **Lagging trend filter.** EMA50/200 on D1 confirms trends late and exits them late. The first
   pullbacks after a trend turns down still pass (the cross takes weeks), which is where this kind
   of system loses most.
3. **BUY only + gold's 2023–2026 bull run.** A good result may mostly be "gold went up". The
   backtest must compare against a simple buy-and-hold and against random-entry BUYs with the same
   stop/TP, and report by year and by regime.
4. **Correlated with Strategies 2 and 3** (both long-gold breakouts). They will often signal in the
   same week, so the 1% combined cap will block many signals once all four run together.
5. **Same-candle rule (A1) is strict**, so the base version may produce few trades (possibly under
   the rulebook's 200-trade threshold even over 2015–2026). The A1 alternative gives more trades but
   is a different rule, chosen in advance, not after seeing results.
6. **Late entries.** C must close above P's high, so entry is often well above the EMA touch; R:R
   relative to the natural invalidation (pullback low) is worse than it looks on a chart.
7. **Ranges with EMAs still in bullish order** produce repeated touches and failed breaks of the
   prior high. The duplicate rule limits this to one try per episode, but each failure is a full loss.
8. **News candles.** An H4 that contains NFP/CPI/FOMC can make a large touch-and-reclaim candle that
   reverses next session. No news filter by default (none was requested); the existing calendar can
   be added later as another optional filter.
9. **Daily-break and Monday entries** get wide spreads and gaps; some valid setups will be rejected
   by the spread guard, and some entries will be worse than the reference.
10. **Broker alignment.** If your broker's D1 or H4 boundaries differ from NY close, the EMAs and the
    candles differ from your chart. The check script on the PC will confirm before the backtest.
11. **Manual approval latency** makes real fills later and worse; the expiry and chase limit only
    cap that.
12. **Warm-up** of about 2.3 years of D1 data before the first signal (EMA200 × 3).

## 10. Questions for you (defaults are used if you don't answer)

1. **A1, same candle or touch window?** Default is the literal reading: the same H4 candle must touch
   EMA20 and close above the previous high. Or allow the touch on the 1–2 candles before.
2. **Weekend holding.** Default closes open signals Friday 16:45 NY. Keep, or let trades run over the weekend?
3. **$500 account.** OK to run this as paper signals marked `unsizable`, with the stop never moved to fit the account?
