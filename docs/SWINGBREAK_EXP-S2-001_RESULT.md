# EXP-S2-001 result: swingbreak 1.0.0 baseline on real MT5 data (run once, 2026-12-01)

Run on the owner's PC: `python -m quant_engine swingbreak-backtest --start 2015-01-01 --out reports\swingbreak\EXP-S2-001`,
code at commit 29a5e96, rule hash `f3c241e43dc6`, no filters, rules unchanged. Data: stored MT5 XAUUSD M5
`data\raw\XAUUSD\M5.parquet`, 2015-01-02 07:00 to 2026-11-27 06:25 UTC, 835,394 rows; quality check reported
151 spikes, 6 gaps, 200 missing bars (used as they are, nothing patched). Costs: spread from data (floor 0.08),
slippage 0.02 per fill, commission 0, **swap NOT included** (no broker swap value).

## Data coverage (% of expected M30 candles present)

2015 93.2 · 2016 93.9 · 2017 93.7 · 2018 93.6 · 2019 93.5 · 2020 93.8 · 2021 93.9 · 2022 96.8 · 2023 98.4 ·
2024 98.5 · 2025 97.1 · 2026 86.6 (to 27 Nov). 2015-2019 history exists and passes the 90% minimum.
The 2026 "MISSING DATA" flag in the run came from measuring 2026 to 31 Dec; fixed after the run (the year is
now measured to the end of the data). No period result changed.

## Results (R = initial 2 x ATR stop; costs above)

| Period | Trades | Win % | PF | R/trade | Net R | Max DD (R) | t-stat | Naive long control R/trade (PF) | Buy-and-hold gold |
|---|---|---|---|---|---|---|---|---|---|
| 2015-2019 | 273 | 26.4 | 0.98 | -0.010 | -2.8 | 28.8 | -0.13 | -0.057 (0.89) | +28.1%, DD 19.8% |
| 2020+ | 639 | 25.7 | 1.15 | +0.072 | +46.2 | 40.6 | 1.32 | +0.018 (1.04) | +140.1%, DD 38.5% |
| 2023+ (main) | 409 | 26.9 | 1.27 | +0.127 | +52.0 | 16.6 | 1.81 | +0.039 (1.08) | +99.9%, DD 38.5% |

Exits 2023+: 183 stop, 108 break-even, 62 target, 29 Friday close, 27 max hold. Rejected setups 2023+:
39 position open, 9 gap open, 6 missing entry candle, 5 weekend cut-off, 2 rollover window.

Paper account (0.5% of $10,000 on every signal): 2015-2019 -2.0% (DD 13.5%), 2020+ +24.1% (DD 18.6%),
2023+ +28.4% (DD 8.0%). Buy-and-hold returned far more in every period.

**Executable $500 account at 0.5%:** 16 trades taken in 2015-2019 (-2.9%), **0 trades from 2020 on**: every
signal was UNSIZABLE (median risk of 0.01 lot = 1.57% of $500 in 2020+, 1.75% in 2023+).

## Reading (honest)

* 2015-2019: no edge (PF 0.98, t -0.13). It did lose less than the naive long control in that period.
* 2020+ / 2023+: positive but **not statistically convincing** (t 1.32 / 1.81, below ~2), with the naive
  long control also positive, so a large part is gold's rise. The swing-break entry did better than the
  control per trade in every period (+0.05 to +0.09 R), which is the only hint of something real.
* Rulebook screening (PF > 1.3, DD < 10%, 200+ trades): not met in any period (best: 2023+ PF 1.27).
* Swap is not included; with ~9 h average holding and overnight trades allowed, real results would be lower.
* Not tradable on the $500 account at 0.5% risk.

Classification: **REJECTED as a standalone strategy at baseline** (rulebook rule 14). Nothing was optimised.
Any further work (one-at-a-time filter tests already defined in the spec) is the owner's call and would be
a new experiment on data already seen, so it would need fresh forward paper data to confirm.
