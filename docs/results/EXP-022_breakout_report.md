<!-- EXP-022 output, copied unedited from reports\breakout\20261201T044714\report.md on the owner's PC.
     Run once on 2026-12-01 with `python -m quant_engine breakout-backtest --profile my_broker` (no --quick)
     at commit 4e0e980, stored MT5 M5 bars data\raw\XAUUSD\M5.parquet (MetaQuotes-Demo).
     Reproduce: breakout_backtest.bat on the same stored bars. -->
# Breakout backtest

Signals only, BUY only. Theoretical results of fixed rules on historical data: not a forecast, not evidence of profitability on its own (owner spec section 10).

- Data: 835394 M5 candles, 2015-01-02 07:00:00+00:00 to 2026-11-27 06:25:00+00:00 (UTC); 3072 D1 candles built from M5 (1 incomplete).
- Dataset: stored MT5 bars data\raw\XAUUSD\M5.parquet; data quality: ISSUES REPORTED (bars used as they are, nothing patched) {'spike': 151, 'gap': 6, 'missing': 200, 'missing_truncated': 1}.
- Complete D1 candles per year: {2015: 257, 2016: 258, 2017: 257, 2018: 258, 2019: 258, 2020: 259, 2021: 258, 2022: 258, 2023: 257, 2024: 259, 2025: 258, 2026: 234}. Months with fewer than the minimum complete days (no previous-month level from them, nothing filled in): none.
- Costs: spread = data spread (never below 0.08), slippage 0.02 per fill (targets too), commission 0.0/lot. **Swap: NOT INCLUDED (no broker swap value known).**
- Same-candle stop and target: stop counted first. Entry: next M5 open after the D1 close.

## Strategy 3 · Previous-Month High Breakout (pmh_breakout 1.0.0, rules c79e186af138)

- Level: highest high of the previous completed calendar month (trading days), frozen for the month. Entry: BUY at the next M5 open after the breakout D1 close; spread at most 0.50, else wait up to 15 minutes, then the signal expires. Stop: entry - 1.5 x D1 ATR(14) (ATR includes the breakout candle). Target: entry + 2 x initial risk.
- Exit: stop or target, else close at the end of trading session 5 (entry session = 1); stop first when both are touched in one M5 candle; break-even and trailing disabled. Fresh breakout: one signal per monthly level (the first D1 close above the level uses it); no re-entry after a failed breakout.
- Breakout events: {'signal': 61, 'ignored': 4}; signals expired on spread: 1; open at data end: 0; not traded because: {'strategy already has a pending/active position': 4}.

| window | trades | win rate pct | profit factor | expectancy r | net r | max drawdown r | max losing streak | avg hold hours | tp hit | sl hit | expired | cost r per trade | t stat | longest recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2023+ (main) | 23 | 73.9 | 3.7 | 0.602 | 13.84 | 3.13 | 4 | 115.7 | 6 | 5 | 12 | 0.003 | 2.64 | 420.7 d (2023-01-10 to 2024-03-06) |
| full history | 60 | 66.7 | 2.27 | 0.325 | 19.5 | 3.96 | 4 | 130.2 | 9 | 13 | 38 | 0.008 | 2.55 | 1330.7 d (2020-07-14 to 2024-03-06) |
| train (before split) | 37 | 62.2 | 1.55 | 0.153 | 5.65 | 3 | 3 | 139.1 | 3 | 8 | 26 | 0.011 | 1.05 | 873.9 d (2020-07-14 to 2022-12-05, not recovered) |
| test (from split) | 23 | 73.9 | 3.7 | 0.602 | 13.84 | 3.13 | 4 | 115.7 | 6 | 5 | 12 | 0.003 | 2.64 | 420.7 d (2023-01-10 to 2024-03-06) |
| 2015-2018 | 16 | 68.8 | 2.51 | 0.207 | 3.3 | 1 | 1 | 150 | 1 | 1 | 14 | 0.016 | 1.27 | 547.0 d (2017-04-19 to 2018-10-18) |
| 2019-2022 | 21 | 57.1 | 1.29 | 0.112 | 2.35 | 3 | 3 | 130.9 | 2 | 7 | 12 | 0.007 | 0.49 | 873.9 d (2020-07-14 to 2022-12-05, not recovered) |

Swap stress row (GUESS -50.0 points/lot/night):

| window | trades | win rate pct | profit factor | expectancy r | net r | max drawdown r | max losing streak | avg hold hours | tp hit | sl hit | expired | cost r per trade | t stat | longest recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2023+ (main) | 23 | 73.9 | 3.47 | 0.56 | 12.89 | 3.21 | 4 | 115.7 | 6 | 5 | 12 | 0.044 | 2.49 | 420.7 d (2023-01-10 to 2024-03-06) |
| full history | 60 | 63.3 | 1.92 | 0.251 | 15.09 | 4.78 | 4 | 130.2 | 9 | 13 | 38 | 0.081 | 1.98 | 1363.2 d (2020-07-14 to 2024-04-08) |

Yearly (net R):

| period | trades | net_r | win_rate_pct |
|---|---|---|---|
| 2015 | 1 | 0.26 | 100 |
| 2016 | 6 | 1.53 | 50 |
| 2017 | 6 | 0.51 | 66.7 |
| 2018 | 3 | 1 | 100 |
| 2019 | 5 | -0.17 | 60 |
| 2020 | 7 | 2.44 | 57.1 |
| 2021 | 4 | 1.32 | 75 |
| 2022 | 5 | -1.24 | 40 |
| 2023 | 7 | 0.28 | 42.9 |
| 2024 | 6 | 6.14 | 100 |
| 2025 | 7 | 6.75 | 85.7 |
| 2026 | 3 | 0.67 | 66.7 |

Walk-forward (fixed rules unless candidates are configured):

| train | test | chosen | train_expectancy_r | test_trades | test_expectancy_r | test_net_r | test_profit_factor |
|---|---|---|---|---|---|---|---|
| 2015-2017 | 2018 | spec | 0.21 | 2 | 0.179 | 0.36 | inf |
| 2016-2018 | 2019 | spec | 0.203 | 6 | 0.304 | 1.83 | 1.91 |
| 2017-2019 | 2020 | spec | 0.222 | 6 | 0.074 | 0.44 | 1.2 |
| 2018-2020 | 2021 | spec | 0.188 | 4 | 0.33 | 1.32 | 2.32 |
| 2019-2021 | 2022 | spec | 0.224 | 5 | -0.248 | -1.24 | 0.55 |
| 2020-2022 | 2023 | spec | 0.035 | 7 | 0.04 | 0.28 | 1.09 |
| 2021-2023 | 2024 | spec | 0.023 | 6 | 1.023 | 6.14 | inf |
| 2022-2024 | 2025 | spec | 0.288 | 7 | 0.965 | 6.75 | 7.75 |
| 2023-2025 | 2026 | spec | 0.658 | 3 | 0.224 | 0.67 | 1.67 |

Parameter neighbourhood (information only, never used to choose rules):

| change | trades | expectancy_r | profit_factor | main_trades | main_expectancy_r | main_profit_factor |
|---|---|---|---|---|---|---|
| stop_atr_mult = 1.25 | 61 | 0.398 | 2.53 | 24 | 0.717 | 4.33 |
| stop_atr_mult = 1.75 | 60 | 0.289 | 2.3 | 23 | 0.5 | 3.42 |
| target_r = 1.5 | 61 | 0.317 | 2.35 | 24 | 0.514 | 3.4 |
| target_r = 2.5 | 60 | 0.353 | 2.38 | 23 | 0.61 | 3.73 |
| max_sessions = 4 | 61 | 0.328 | 2.4 | 24 | 0.486 | 2.99 |
| max_sessions = 6 | 60 | 0.323 | 2.08 | 23 | 0.704 | 4.24 |

## 20-Day Daily Channel Breakout (channel_20d 1.0.0, rules d409a5ea6612)

- Level: highest high of the previous 20 completed D1 candles. Entry: BUY at the open of the next available M5 candle after the breakout D1 candle has closed (ask = bid open + spread, plus slippage). Stop: entry - 1.5 x D1 ATR(14) (ATR includes the breakout candle). Target: entry + 2 x initial risk.
- Exit: stop or target, else close at the end of trading session 5 (the entry session is session 1); if both are touched in one M5 candle the stop counts first. Fresh breakout: re-arms after a completed D1 candle closes at or below the breakout level.
- Breakout events: {'signal': 117, 'ignored': 32, 'blocked': 1}; signals expired on spread: 0; open at data end: 0; not traded because: {'strategy already has a pending/active position': 32, 'spread 1.61 above the maximum 1.00 at entry': 1}.

| window | trades | win rate pct | profit factor | expectancy r | net r | max drawdown r | max losing streak | avg hold hours | tp hit | sl hit | expired | cost r per trade | t stat | longest recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2023+ (main) | 47 | 63.8 | 2.72 | 0.501 | 23.57 | 3.6 | 5 | 121.4 | 9 | 12 | 26 | 0.003 | 3.05 | 354.9 d (2023-03-17 to 2024-03-06) |
| full history | 117 | 54.7 | 1.62 | 0.211 | 24.72 | 6.09 | 5 | 127.2 | 14 | 33 | 70 | 0.008 | 2.2 | 1424.3 d (2016-02-08 to 2020-01-02) |
| train (before split) | 70 | 48.6 | 1.04 | 0.016 | 1.15 | 6.09 | 4 | 131.1 | 5 | 21 | 44 | 0.012 | 0.15 | 1424.3 d (2016-02-08 to 2020-01-02) |
| test (from split) | 47 | 63.8 | 2.72 | 0.501 | 23.57 | 3.6 | 5 | 121.4 | 9 | 12 | 26 | 0.003 | 3.05 | 354.9 d (2023-03-17 to 2024-03-06) |
| 2015-2018 | 33 | 45.5 | 0.74 | -0.093 | -3.06 | 6.09 | 3 | 144.3 | 1 | 8 | 24 | 0.017 | -0.71 | 1064.3 d (2016-02-08 to 2019-01-07, not recovered) |
| 2019-2022 | 37 | 51.4 | 1.29 | 0.114 | 4.21 | 5.06 | 4 | 119.3 | 4 | 13 | 20 | 0.008 | 0.64 | 873.8 d (2020-07-24 to 2022-12-15, not recovered) |

Swap stress row (GUESS -50.0 points/lot/night):

| window | trades | win rate pct | profit factor | expectancy r | net r | max drawdown r | max losing streak | avg hold hours | tp hit | sl hit | expired | cost r per trade | t stat | longest recovery |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2023+ (main) | 47 | 63.8 | 2.5 | 0.457 | 21.47 | 3.77 | 5 | 121.4 | 9 | 12 | 26 | 0.048 | 2.8 | 354.9 d (2023-03-17 to 2024-03-06) |
| full history | 117 | 52.1 | 1.38 | 0.14 | 16.36 | 8.5 | 5 | 127.2 | 14 | 33 | 70 | 0.08 | 1.46 | 1627.9 d (2016-02-08 to 2020-07-24) |

Yearly (net R):

| period | trades | net_r | win_rate_pct |
|---|---|---|---|
| 2015 | 4 | -1.38 | 25 |
| 2016 | 10 | -1.09 | 40 |
| 2017 | 11 | -1.02 | 45.5 |
| 2018 | 8 | 0.42 | 62.5 |
| 2019 | 10 | 4.27 | 60 |
| 2020 | 9 | 2.86 | 55.6 |
| 2021 | 8 | 0.97 | 75 |
| 2022 | 10 | -3.9 | 20 |
| 2023 | 13 | 2.02 | 38.5 |
| 2024 | 11 | 5.93 | 72.7 |
| 2025 | 18 | 12.32 | 72.2 |
| 2026 | 5 | 3.3 | 80 |

Walk-forward (fixed rules unless candidates are configured):

| train | test | chosen | train_expectancy_r | test_trades | test_expectancy_r | test_net_r | test_profit_factor |
|---|---|---|---|---|---|---|---|
| 2015-2017 | 2018 | spec | -0.109 | 7 | -0.032 | -0.22 | 0.9 |
| 2016-2018 | 2019 | spec | -0.058 | 10 | 0.427 | 4.27 | 2.24 |
| 2017-2019 | 2020 | spec | 0.127 | 9 | 0.318 | 2.86 | 2.19 |
| 2018-2020 | 2021 | spec | 0.266 | 9 | -0.004 | -0.03 | 0.99 |
| 2019-2021 | 2022 | spec | 0.254 | 9 | -0.322 | -2.89 | 0.5 |
| 2020-2022 | 2023 | spec | -0.002 | 13 | 0.155 | 2.02 | 1.4 |
| 2021-2023 | 2024 | spec | -0.029 | 11 | 0.539 | 5.93 | 2.97 |
| 2022-2024 | 2025 | spec | 0.153 | 18 | 0.684 | 12.32 | 3.64 |
| 2023-2025 | 2026 | spec | 0.482 | 5 | 0.661 | 3.3 | 4.3 |

Parameter neighbourhood (information only, never used to choose rules):

| change | trades | expectancy_r | profit_factor | main_trades | main_expectancy_r | main_profit_factor |
|---|---|---|---|---|---|---|
| stop_atr_mult = 1.25 | 119 | 0.277 | 1.75 | 49 | 0.586 | 2.86 |
| stop_atr_mult = 1.75 | 116 | 0.204 | 1.72 | 46 | 0.433 | 2.71 |
| target_r = 1.5 | 118 | 0.261 | 1.87 | 48 | 0.519 | 3.13 |
| target_r = 2.5 | 115 | 0.25 | 1.74 | 46 | 0.547 | 2.98 |
| max_sessions = 4 | 124 | 0.19 | 1.64 | 52 | 0.349 | 2.29 |
| max_sessions = 6 | 111 | 0.199 | 1.49 | 44 | 0.476 | 2.43 |

## Correlation between the strategies

Both strategies signalled on the same breakout day 44 times (only Strategy 3: 16, only the 20-day channel: 73). The risk engine treats such signals as one exposure.

## Sized simulation (shared risk engine, both strategies, compounding)

Paper results above count every signal in R. Here only **executable** signals are taken: a signal whose 0.01 lot would exceed the risk or margin is UNSIZABLE and stays a paper signal; correlated signals and the 1% combined cap are applied.

| run | start_equity | end_equity | executable_signals | unsizable_paper_signals | return_pct | max_drawdown_pct | signals | taken | skipped | skipped_pct | skipped_avg_r | window_start | skipped reasons |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| main_window_500 | 500 | 500 | 0 | 70 | 0 | 0 | 70 | 0 | 70 | 100 | 0.534 | 2023-01-01 | UNSIZABLE (minimum lot over the risk or margin): paper only: 70 |
| full_history_500 | 500 | 500 | 0 | 177 | 0 | 0 | 177 | 0 | 177 | 100 | 0.25 | full history | UNSIZABLE (minimum lot over the risk or margin): paper only: 177 |
| main_window_10000 | 10000 | 10486.1 | 25 | 31 | 4.9 | 1.5 | 70 | 25 | 45 | 64.3 | 0.557 | 2023-01-01 | correlated with pmh_breakout: 11; correlated with channel_20d: 3; UNSIZABLE (minimum lot over the risk or margin): paper only: 31 |
| full_history_10000 | 10000 | 10647.7 | 97 | 32 | 6.5 | 2.4 | 177 | 97 | 80 | 45.2 | 0.342 | full history | correlated with pmh_breakout: 40; correlated with channel_20d: 8; UNSIZABLE (minimum lot over the risk or margin): paper only: 32 |
