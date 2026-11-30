# Strategy 2: swingbreak (Happy Gold-inspired swing breakout), implementation notes

Original implementation of a confirmed M30 swing-high breakout for XAUUSD. Not a copy of any commercial
EA. **Signals only, BUY only, manual approval.** Full specification: [SWINGBREAK_SPEC.md](SWINGBREAK_SPEC.md).
Every parameter lives in `config/swingbreak.yaml`; changing a rule means a new `version`.

## Owner decisions (2026-11-30) and where they are enforced

| Decision | Where | Test |
|---|---|---|
| Only the most recent confirmed swing high counts | `swings.level_selection: most_recent` (validator refuses others); `rules.scan` supersedes older levels | `test_only_most_recent_swing_counts_older_one_superseded`, `test_config_rejects_unsafe_or_unapproved_values` |
| Fixed 3R target, trailing OFF in the baseline | `exits.tp_r: 3.0`, `exits.trailing.enabled: false`; `manage.simulate_buy` | `test_target_is_fixed_3r_and_trailing_off` |
| Overnight holding allowed (max 24 h) | `exits.max_hold_hours: 24` | `test_overnight_allowed_max_hold_24h` |
| Close Friday 16:30 New York | `exits.friday_close_ny: "16:30"`, DST-correct | `test_friday_1630_new_york_close` |
| Code name `swingbreak` | package `quant_engine.swingbreak`, config `swingbreak.yaml` | - |
| 2015-2019 and 2020+ reported separately, vs buy-and-hold | `backtest.periods`, `swingbreak.backtest` | `test_backtest_reports_periods_separately_missing_data_and_buy_and_hold` |
| $500 account, 0.5% per trade, 1% combined cap across all strategies | shared `live/risk.py` (`size_signal` + `OpenRiskBook`, docs/RISK_RULES.md) via `swingbreak/risk.py`; `risk.*` validator refuses > 0.5% / > 1% | `test_sizing_500_unsizable_and_10000_executable`, `test_combined_open_risk_never_above_1pct`, `test_service_uses_shared_open_risk_book_across_strategies` |
| Min lot above the risk -> UNSIZABLE (no room left -> BLOCKED_OPEN_RISK), kept as a paper signal; stop never tightened | `risk.size_signal`, `service` stores the signal with its `sizing` status | `test_stop_is_never_tightened_to_fit_account`, `test_service_marks_unsizable_with_wide_stop` |
| Paper vs executable performance reported separately | `store.performance()`, backtest `paper_account` / `executable_account` | same tests |
| Missing history reported, never invented | backtest coverage per period and year: `MISSING DATA` below `min_coverage_pct` | backtest test |

## Rules in one paragraph

M30 candles are built from M5 (all six required). A swing high is a candle whose high is strictly above the
12 candles before it and not exceeded by the 12 after it; it becomes usable only when the 12th right-hand
candle has closed. The first completed M30 close strictly above the most recent unbroken swing high is the
breakout; the level is used up at that moment, even if a check rejects the signal, so one level gives at most
one signal (also across restarts, via a UNIQUE key in SQLite). The BUY reference is the ask at the next M5
open. Stop = entry - 2 x ATR14(M30, Wilder), target = entry + 3R, break-even at +1R (from the next M5 candle),
max 24 h, Friday 16:30 NY close, no new signals 16:30-18:00 NY or after Friday 12:00 NY, spread <= 0.40 and
<= 10% of the stop, approval within 15 minutes (or earlier expiry if price runs 0.3R or touches the stop).
Stop and target in one M5 candle = stop first.

## Optional filters (all OFF)

`d1_trend` (D1 close > SMA50), `m30_momentum` (RSI14 >= 55), `min_break_distance` (0.10 ATR), `atr_band`
(20th-90th percentile of 20 days), `strict_spread` (0.20), `false_break` (`strong_close` or `confirm_close`).
They are for later one-at-a-time tests; nothing has been measured. GUESS: `atr_band` turns days into candles
with 46 M30 per day.

## Look-ahead and repainting protection

1. Only closed candles: `scan(..., as_of=t)` drops every M5 candle not closed at `t`; M30 needs all six M5.
2. Swings carry `known_at` (close of candle i+12); a level is activated only for candles opening at/after it.
3. Fixed-window fractal: a confirmed swing never changes; superseded/broken are new states, not edits.
4. ATR/RSI/SMA are taken from candles closed at the decision time; the stop never uses later values.
5. Tests: truncating the data after `t` never changes any decision up to `t`; bar-by-bar replay equals batch.

## Commands (run on the PC)

```
python -m quant_engine swingbreak-backtest            # baseline historical run from 2015 (report in reports/swingbreak/)
python -m quant_engine swingbreak-run --once          # one paper cycle on live MT5 data (never trades, no Telegram)
python -m quant_engine swingbreak-run                 # paper service loop
python -m quant_engine swingbreak-status              # active level, stored signals, paper vs executable results
```

## Known limits

* No real-data result exists yet; the historical run needs the M5 history on the owner's PC.
* Swap is not included until a broker swap value is in `instruments.yaml` (the report says so).
* The combined 1% cap uses the shared open-risk file (`engine.yaml` `risk.open_risk_file`). An EXECUTABLE
  signal counts from the moment it is stored until it expires unapproved or its paper trade ends. GUESS:
  approved signals are not yet linked to your real fills, so a trade you close early by hand still counts
  until the paper trade ends.
* Holidays without data count as gaps (a swing window across them is rejected, logged as `data_gap`).
