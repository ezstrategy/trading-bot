# Breakout backtest

Signals only, BUY only. Theoretical results of fixed rules on historical data: not a forecast, not evidence of profitability on its own (owner spec section 10).

- Data: 836447 M5 candles, 2015-01-02 07:00:00+00:00 to 2026-12-03 07:25:00+00:00 (UTC); 3076 D1 candles built from M5 (1 incomplete).
- Dataset: stored MT5 bars data/raw/XAUUSD/M5.parquet; data quality: ISSUES REPORTED (bars used as they are, nothing patched) {'spike': 151, 'gap': 6, 'missing': 200, 'missing_truncated': 1}.
- Complete D1 candles per year: {2015: 257, 2016: 258, 2017: 257, 2018: 258, 2019: 258, 2020: 259, 2021: 258, 2022: 258, 2023: 257, 2024: 259, 2025: 258, 2026: 238}. Months with fewer than the minimum complete days (no previous-month level from them, nothing filled in): 2026-12.
- Costs: spread = data spread (never below 0.08), slippage 0.02 per fill (targets too), commission 0.0/lot. **Swap: NOT INCLUDED (no broker swap value known).**
- Same-candle stop and target: stop counted first. Entry: next M5 open after the D1 close.

## Strategy 3 · Previous-Month High Breakout (pmh_breakout 1.0.0, rules c79e186af138)

- Level: highest high of the previous completed calendar month (trading days), frozen for the month. Entry: BUY at the next M5 open after the breakout D1 close; spread at most 0.50, else wait up to 15 minutes, then the signal expires. Stop: entry - 1.5 x D1 ATR(14) (ATR includes the breakout candle). Target: entry + 2 x initial risk.
- Exit: stop or target, else close at the end of trading session 5 (entry session = 1); stop first when both are touched in one M5 candle; break-even and trailing disabled. Fresh breakout: one signal per monthly level (the first D1 close above the level uses it); no re-entry after a failed breakout.
- Breakout events: {'signal': 43, 'ignored': 1}; signals expired on spread: 0; open at data end: 0; not traded because: {'strategy already has a pending/active position': 1}.

| window | trades | win rate pct | profit factor | expectancy r | net r | max drawdown r | max losing streak | avg hold hours | tp hit | sl hit | expired | cost r per trade | t stat | longest recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2023+ (main) | 13 | 46.2 | 0.99 | -0.004 | -0.05 | 3.73 | 5 | 145 | 2 | 4 | 7 | 0.003 | -0.01 | 1144.5 d (2023-10-02 to 2026-11-20, not recovered) |
| full history | 43 | 48.8 | 1.1 | 0.032 | 1.37 | 3.73 | 5 | 138.6 | 3 | 10 | 30 | 0.01 | 0.24 | 2434.0 d (2015-11-12 to 2022-07-12) |
| train (before split) | 30 | 50 | 1.16 | 0.047 | 1.42 | 3 | 3 | 135.9 | 1 | 6 | 23 | 0.012 | 0.33 | 2434.0 d (2015-11-12 to 2022-07-12) |
| test (from split) | 13 | 46.2 | 0.99 | -0.004 | -0.05 | 3.73 | 5 | 145 | 2 | 4 | 7 | 0.003 | -0.01 | 1144.5 d (2023-10-02 to 2026-11-20, not recovered) |
| 2015-2018 | 17 | 52.9 | 0.92 | -0.026 | -0.45 | 3 | 3 | 140.1 | 0 | 4 | 13 | 0.017 | -0.15 | 1001.0 d (2015-11-12 to 2018-08-09, not recovered) |
| 2019-2022 | 13 | 46.2 | 1.54 | 0.143 | 1.86 | 1.62 | 3 | 130.3 | 1 | 2 | 10 | 0.007 | 0.58 | 382.9 d (2019-03-03 to 2020-03-20) |

Swap stress row (GUESS -50.0 points/lot/night):

| window | trades | win rate pct | profit factor | expectancy r | net r | max drawdown r | max losing streak | avg hold hours | tp hit | sl hit | expired | cost r per trade | t stat | longest recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2023+ (main) | 13 | 46.2 | 0.86 | -0.059 | -0.77 | 4 | 5 | 145 | 2 | 4 | 7 | 0.059 | -0.2 | 1144.5 d (2023-10-02 to 2026-11-20, not recovered) |
| full history | 43 | 46.5 | 0.86 | -0.054 | -2.32 | 5.7 | 5 | 138.6 | 3 | 10 | 30 | 0.095 | -0.41 | 4025.2 d (2015-11-12 to 2026-11-20, not recovered) |

Yearly (net R):

| period | trades | net_r | win_rate_pct |
|---|---|---|---|
| 2015 | 4 | 0.06 | 50 |
| 2016 | 5 | -0.49 | 60 |
| 2017 | 4 | 1.14 | 75 |
| 2018 | 4 | -1.15 | 25 |
| 2019 | 3 | -0.4 | 33.3 |
| 2020 | 3 | 1.08 | 66.7 |
| 2021 | 4 | 0.38 | 25 |
| 2022 | 3 | 0.81 | 66.7 |
| 2023 | 6 | -0.09 | 50 |
| 2024 | 2 | -1.57 | 0 |
| 2026 | 5 | 1.6 | 60 |

Walk-forward (fixed rules unless candidates are configured):

| train | test | chosen | train_expectancy_r | test_trades | test_expectancy_r | test_net_r | test_profit_factor |
|---|---|---|---|---|---|---|---|
| 2015-2017 | 2018 | spec | 0.055 | 4 | -0.288 | -1.15 | 0.33 |
| 2016-2018 | 2019 | spec | -0.039 | 3 | -0.134 | -0.4 | 0.12 |
| 2017-2019 | 2020 | spec | -0.038 | 3 | 0.358 | 1.08 | 2.07 |
| 2018-2020 | 2021 | spec | -0.048 | 4 | 0.095 | 0.38 | 1.23 |
| 2019-2021 | 2022 | spec | 0.105 | 3 | 0.271 | 0.81 | 3.28 |
| 2020-2022 | 2023 | spec | 0.227 | 6 | -0.015 | -0.09 | 0.96 |
| 2021-2023 | 2024 | spec | 0.085 | 2 | -0.785 | -1.57 | 0 |
| 2022-2024 | 2025 | spec | -0.077 | 0 | - | - | - |
| 2023-2025 | 2026 | spec | -0.207 | 5 | 0.321 | 1.6 | 2.38 |

Parameter neighbourhood (information only, never used to choose rules):

| change | trades | expectancy_r | profit_factor | main_trades | main_expectancy_r | main_profit_factor |
|---|---|---|---|---|---|---|
| stop_atr_mult = 1.25 | 44 | 0.021 | 1.05 | 13 | 0.083 | 1.2 |
| stop_atr_mult = 1.75 | 42 | 0.039 | 1.14 | 12 | 0.052 | 1.18 |
| target_r = 1.5 | 43 | 0.037 | 1.11 | 13 | -0.021 | 0.95 |
| target_r = 2.5 | 42 | -0.008 | 0.98 | 12 | 0.07 | 1.2 |
| max_sessions = 4 | 43 | 0.115 | 1.41 | 13 | 0.098 | 1.33 |
| max_sessions = 6 | 43 | -0.084 | 0.78 | 13 | -0.213 | 0.6 |

## 20-Day Daily Channel Breakout (channel_20d 1.0.0, rules d409a5ea6612)

- Level: highest high of the previous 20 completed D1 candles. Entry: BUY at the open of the next available M5 candle after the breakout D1 candle has closed (ask = bid open + spread, plus slippage). Stop: entry - 1.5 x D1 ATR(14) (ATR includes the breakout candle). Target: entry + 2 x initial risk.
- Exit: stop or target, else close at the end of trading session 5 (the entry session is session 1); if both are touched in one M5 candle the stop counts first. Fresh breakout: re-arms after a completed D1 candle closes at or below the breakout level.
- Breakout events: {'signal': 78, 'ignored': 22}; signals expired on spread: 0; open at data end: 0; not traded because: {'strategy already has a pending/active position': 22}.

| window | trades | win rate pct | profit factor | expectancy r | net r | max drawdown r | max losing streak | avg hold hours | tp hit | sl hit | expired | cost r per trade | t stat | longest recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2023+ (main) | 23 | 52.2 | 1.06 | 0.022 | 0.5 | 4.53 | 3 | 137.5 | 3 | 6 | 14 | 0.003 | 0.11 | 1147.5 d (2023-09-29 to 2026-11-20, not recovered) |
| full history | 78 | 53.8 | 1.25 | 0.074 | 5.79 | 7.1 | 4 | 138.3 | 5 | 17 | 56 | 0.009 | 0.79 | 3040.2 d (2018-07-24 to 2026-11-20, not recovered) |
| train (before split) | 55 | 54.5 | 1.36 | 0.096 | 5.29 | 5.15 | 4 | 138.6 | 2 | 11 | 42 | 0.012 | 0.91 | 1529.0 d (2018-07-24 to 2022-09-30, not recovered) |
| test (from split) | 23 | 52.2 | 1.06 | 0.022 | 0.5 | 4.53 | 3 | 137.5 | 3 | 6 | 14 | 0.003 | 0.11 | 1147.5 d (2023-09-29 to 2026-11-20, not recovered) |
| 2015-2018 | 29 | 69 | 2.77 | 0.269 | 7.79 | 1.69 | 2 | 146.7 | 1 | 3 | 25 | 0.017 | 2.14 | 336.0 d (2015-11-10 to 2016-10-11) |
| 2019-2022 | 26 | 38.5 | 0.76 | -0.096 | -2.5 | 3.46 | 4 | 129.5 | 1 | 8 | 17 | 0.006 | -0.57 | 1306.9 d (2019-03-03 to 2022-09-30, not recovered) |

Swap stress row (GUESS -50.0 points/lot/night):

| window | trades | win rate pct | profit factor | expectancy r | net r | max drawdown r | max losing streak | avg hold hours | tp hit | sl hit | expired | cost r per trade | t stat | longest recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2023+ (main) | 23 | 52.2 | 0.95 | -0.02 | -0.46 | 4.83 | 3 | 137.5 | 3 | 6 | 14 | 0.045 | -0.1 | 1147.5 d (2023-09-29 to 2026-11-20, not recovered) |
| full history | 78 | 51.3 | 0.98 | -0.006 | -0.44 | 10.14 | 6 | 138.3 | 5 | 17 | 56 | 0.089 | -0.06 | 3040.2 d (2018-07-24 to 2026-11-20, not recovered) |

Yearly (net R):

| period | trades | net_r | win_rate_pct |
|---|---|---|---|
| 2015 | 7 | 2.27 | 57.1 |
| 2016 | 6 | 3.21 | 100 |
| 2017 | 7 | 2.69 | 71.4 |
| 2018 | 9 | -0.38 | 55.6 |
| 2019 | 4 | -1.24 | 25 |
| 2020 | 5 | -0.33 | 40 |
| 2021 | 9 | -1.16 | 33.3 |
| 2022 | 8 | 0.23 | 50 |
| 2023 | 7 | 1.62 | 71.4 |
| 2024 | 5 | -2.53 | 20 |
| 2025 | 2 | -2 | 0 |
| 2026 | 9 | 3.41 | 66.7 |

Walk-forward (fixed rules unless candidates are configured):

| train | test | chosen | train_expectancy_r | test_trades | test_expectancy_r | test_net_r | test_profit_factor |
|---|---|---|---|---|---|---|---|
| 2015-2017 | 2018 | spec | 0.409 | 9 | -0.042 | -0.38 | 0.8 |
| 2016-2018 | 2019 | spec | 0.251 | 4 | -0.311 | -1.24 | 0.04 |
| 2017-2019 | 2020 | spec | 0.053 | 5 | -0.065 | -0.33 | 0.86 |
| 2018-2020 | 2021 | spec | -0.109 | 9 | -0.129 | -1.16 | 0.76 |
| 2019-2021 | 2022 | spec | -0.152 | 8 | 0.029 | 0.23 | 1.12 |
| 2020-2022 | 2023 | spec | -0.057 | 7 | 0.231 | 1.62 | 1.81 |
| 2021-2023 | 2024 | spec | 0.029 | 5 | -0.506 | -2.53 | 0.05 |
| 2022-2024 | 2025 | spec | -0.034 | 2 | -1 | -2 | 0 |
| 2023-2025 | 2026 | spec | -0.208 | 9 | 0.379 | 3.41 | 3.38 |

Parameter neighbourhood (information only, never used to choose rules):

| change | trades | expectancy_r | profit_factor | main_trades | main_expectancy_r | main_profit_factor |
|---|---|---|---|---|---|---|
| stop_atr_mult = 1.25 | 80 | 0.051 | 1.13 | 23 | -0.005 | 0.99 |
| stop_atr_mult = 1.75 | 78 | 0.068 | 1.26 | 23 | 0.004 | 1.01 |
| target_r = 1.5 | 78 | 0.085 | 1.29 | 23 | -0.01 | 0.97 |
| target_r = 2.5 | 78 | 0.052 | 1.17 | 23 | 0.038 | 1.11 |
| max_sessions = 4 | 85 | 0.072 | 1.24 | 24 | 0.014 | 1.04 |
| max_sessions = 6 | 76 | 0.024 | 1.07 | 22 | 0.016 | 1.04 |

## Correlation between the strategies

Both strategies signalled on the same breakout day 21 times (only Strategy 3: 22, only the 20-day channel: 57). The risk engine treats such signals as one exposure.

## Sized simulation (shared risk engine, both strategies, compounding)

Paper results above count every signal in R. Here only **executable** signals are taken: a signal whose 0.01 lot would exceed the risk or margin is UNSIZABLE and stays a paper signal; correlated signals and the 1% combined cap are applied.

| run | start_equity | end_equity | executable_signals | unsizable_paper_signals | return_pct | max_drawdown_pct | signals | taken | skipped | skipped_pct | skipped_avg_r | window_start | skipped reasons |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| main_window_500 | 500 | 500 | 0 | 36 | 0 | 0 | 36 | 0 | 36 | 100 | 0.012 | 2023-01-01 | UNSIZABLE (minimum lot over the risk or margin): paper only: 36 |
| full_history_500 | 500 | 500 | 0 | 121 | 0 | 0 | 121 | 0 | 121 | 100 | 0.059 | full history | UNSIZABLE (minimum lot over the risk or margin): paper only: 121 |
| main_window_10000 | 10000 | 10024.1 | 11 | 20 | 0.2 | 0.7 | 36 | 11 | 25 | 69.4 | 0.01 | 2023-01-01 | correlated with pmh_breakout: 4; correlated with channel_20d: 1; UNSIZABLE (minimum lot over the risk or margin): paper only: 20 |
| full_history_10000 | 10000 | 10103.4 | 69 | 24 | 1 | 2.4 | 121 | 69 | 52 | 43 | 0.094 | full history | correlated with pmh_breakout: 18; correlated with channel_20d: 10; UNSIZABLE (minimum lot over the risk or margin): paper only: 24 |
