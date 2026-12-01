# Strategy 4: XAUUSD D1/H4 trend pullback (BUY only), implementation notes

Status: **implemented, signals only, not backtested.** Version `trend_pullback 1.0.0`.
Spec as approved: [`TREND_PULLBACK_SPEC.md`](TREND_PULLBACK_SPEC.md). Settings: `config/trendpullback.yaml`.
Code: `src/quant_engine/trendpullback/`. Tests: `tests/test_trendpullback_*.py` (no MT5 needed).
No performance numbers exist for this strategy. Nothing was optimised (CLAUDE.md rule 13, rulebook).

## Owner decisions (2026-11-30) and where they are enforced

| Decision | Setting | Enforced / tested by |
|---|---|---|
| The **same** H4 candle must touch EMA20 and close above the previous H4 high | `setup.touch_lookback_bars: 0` | `test_decision1_touch_on_previous_candle_does_not_qualify`, `test_low_exactly_on_ema_counts_as_touch`, `test_close_equal_to_previous_high_is_not_a_break` |
| Close positions before the weekend (Friday 16:45 New York) | `risk.close_before_weekend: true`, `weekend_close_ny: "16:45"` | `test_weekend_close_friday_1645_new_york` (EST and EDT) |
| Keep the 1.5 x H4 ATR stop, never tightened to fit the account | `risk.stop_mode: atr`, `stop_atr_mult: 1.5` (validator refuses < 1.0) | `test_500_account_atr_stop_is_unsizable_paper_signal_and_stop_not_tightened`, `test_larger_account_is_executable_and_combined_cap_blocks_above_1pct` |
| Unsizable signals stay paper signals | shared `live/risk.py` (`UNSIZABLE`) | `test_500_account_wide_stop_is_unsizable`, `test_report_separates_paper_and_executable` |
| $500, 1:500, 0.5% per trade, 1% combined open risk, never above | `account`, `risk` (validator refuses > 0.5% / > 1%) | `test_combined_open_risk_never_above_1pct`, `test_config_rejects_rule_breaking_values` |
| Paper and executable performance reported separately | `report.summarize` | `test_report_separates_paper_and_executable` |
| Completed candles only, no look-ahead | `bars.build_h4/build_d1(now)`, causal indicators | `test_truncating_future_data_never_changes_past_decisions`, `test_changing_future_prices_does_not_change_past_signal`, `test_forming_h4_candle_cannot_trigger_a_signal`, `test_forming_candles_are_never_returned` |
| Signals only | `execution_mode: signals_only`, `manual_approval_required: true` (validator) | `test_config_rejects_rule_breaking_values`, repo-wide `test_safety.py` |

Sizing uses the shared account rules from PR #8 (`live/risk.py`, `docs/RISK_RULES.md`), so this
module uses the same UNSIZABLE / BLOCKED_OPEN_RISK logic and the same open-risk ledger
(`OpenRiskBook`, via `risk.sync_open_risk`) as every other strategy. That is why this branch is
stacked on PR #8.

## How a signal is decided (at the close *t* of H4 candle C)

1. Candles: H4 and D1 are built from M5 on the 17:00 New York trading day (DST-correct). A candle
   exists only once `close_time <= t`; only closed M5 bars are used.
2. D1 trend: EMA50 > EMA200 on the newest D1 whose close is <= *t* (an H4 closing exactly at 17:00 NY
   may use the day that closed at that moment).
3. H4: EMA20 > EMA50 at C; Low(C) <= EMA20(C); Close(C) > EMA20(C); Close(C) > High(P), where P is the
   immediately preceding H4 slot (a missing P is `incomplete_data`, never filled).
4. C must have >= 30 M5 bars; one signal per pullback episode; no new signal while one is open.
5. Entry: open of the first M5 bar at/after *t*, at the ask (bid open + spread, floored at 0.08),
   within 65 minutes (covers the daily break). Friday-close confirmations are `weekend_gap`.
6. Stop = entry − 1.5 x H4 ATR14 (Wilder); TP = 2R; break-even at +1R; trailing off; max hold 30 H4
   candles; Friday 16:45 NY close; spread <= 0.40 and <= 5% of the stop; expiry 60 min / 0.25R chase.
7. Size through the shared rules; on $500 nearly all signals will be UNSIZABLE (paper).

All seven optional filters are implemented and **off**. Their values are stored on every signal and
rejection so the unified backtest can measure each one alone.

Every rejected pullback is stored with a reason code (`no_reclaim`, `no_break_prev_high`,
`trend_not_bull`, `trend_lost`, `duplicate`, `already_in_trade`, `weekend_gap`, `missing_entry_bar`,
`spread_wide`, `spread_vs_stop`, `thin_candle`, `incomplete_data`, `filter_<name>`).
JSON log events: `tp_trend_state`, `tp_pullback_detected`, `tp_confirmation`, `tp_signal`, `tp_rejected`.

## Commands (on the PC, with stored M5 data)

```
python -m quant_engine.trendpullback align --m5 data/XAUUSD/M5.parquet --broker-h4 data/XAUUSD/H4.parquet
python -m quant_engine.trendpullback scan  --m5 data/XAUUSD/M5.parquet
```
`align` must show a high OHLC match before any backtest; otherwise the broker's day is not 17:00 NY
and `day_boundary` needs revisiting. `scan` is a rule replay that stores signals in SQLite; it is not
the unified backtest.

## Data and what is not done yet

- **No historical run was made here.** The cloud session has no XAUUSD history. EMA200 x 3 warm-up
  needs about 2.3 years of D1, so signals can start only around 2017 if M5 starts in 2015. Whether the
  owner's MT5 M5 history really covers 2015–2019 without gaps has not been checked; the run must report
  any gaps (`data/quality.py`) instead of filling them.
- No live MT5 loop or Telegram output yet: this is planned for the integration of all four strategies.
- GUESSES: broker H4/D1 aligned to 17:00 NY (checked by `align`); MT5 spread points = 0.01 price;
  no extra slippage allowance in sizing (the unified backtest adds it).

## Known weaknesses
See section 9 of the spec: $500 account cannot take these stops at 0.5% (UNSIZABLE), lagging D1 trend
filter, BUY-only in a gold bull market (compare with buy-and-hold), correlation with Strategies 2 and 3,
the strict same-candle rule may give few trades, late entries, news candles, daily-break spreads.
