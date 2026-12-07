# EXP-028: buy the bounce off the Asian range low (2026-12-07)

**Verdict: REJECTED.** Buying when price rejects the Asian range low does not make money after costs, with or without the H4 trend filter. Nothing changes in live signals.

## What was tested
The hypothesis and rules were written down before any code ran ([EXPERIMENT_LOG.md](https://github.com/ezstrategy/trading-bot/blob/claude/project-thread-14a56n/docs/EXPERIMENT_LOG.md), EXP-028).

- **Asian range:** the same as the live London signal, 20:00 to 01:00 New York time (01:00 NY is 11:30 IST).
- **Buy signal**, from 01:05 to 12:00 New York time, first one per day:
  - C1 "wick reclaim": an M5 candle goes below the range low and closes back above it.
  - C2 "touch + bullish close": an M5 candle comes within 10% of the range of the low and closes green above the low.
- **Entry** at the next M5 open. **Stop** just under the signal candle's low (0.02% buffer). Anything still open is closed at 16:00 New York.
- **Target:** the range high (your idea), or a fixed 2R.
- **Filter:** none, or buys only when the live H4 trend is bullish (as today).
- **Sells** are the mirror at the range high, shown separately.
- **Costs:** $0.08 spread, no commission, no swap. Data: your MT5 gold M5 data, 2015 to 3 Dec 2026.

## Main result: your exact idea (C1, target the range high, H4 bullish, buys)

| period | trades | profit factor | avg R per trade | net R | max drawdown |
|---|---|---|---|---|---|
| 2023 onward (main) | 245 | 1.05 | +0.04 | +8.8R | 23.1R (11.6%) |
| 2021-2022 | 105 | 1.02 | +0.01 | +1.4R | 12.0R |
| 2015-2020 | 307 | 0.65 | -0.28 | -85.8R | 90.1R |
| full history | 657 | 0.85 | -0.12 | -75.5R | 96.2R |

- Only about 1 trade in 5 reaches the range high (21%); 79% hit the stop first.
- The target is far: on average about 4.3 times the stop. Wins are big, but there are not enough of them.
- 2023 onward is roughly breakeven (+8.8R in almost 4 years). It needs PF above 1.3 to count.
- **Sells lose:** 2023 onward 148 trades, PF 0.72, -35.6R.
- **Random-entry check:** buying at a random candle on the same days, with the same stop and target, loses much more (-63R since 2023). So the bounce candle is better timing than random, but not good enough to pay for itself.

## All 8 versions (profit factor, buys / sells)

| version | 2023+ | full history |
|---|---|---|
| C1, range target, no filter | 0.89 / 1.01 | 0.79 / 0.83 |
| C1, range target, H4 filter | **1.05** / 0.72 | 0.85 / 0.71 |
| C1, 2R, no filter | 0.79 / 0.93 | 0.73 / 0.74 |
| C1, 2R, H4 filter | 0.93 / 0.82 | 0.79 / 0.64 |
| C2, range target, no filter | 0.99 / 0.82 | 0.82 / 0.75 |
| C2, range target, H4 filter | 0.99 / 0.82 | 0.86 / 0.76 |
| C2, 2R, no filter | 0.97 / 0.92 | 0.79 / 0.72 |
| C2, 2R, H4 filter | 1.09 / 0.96 | 0.88 / 0.72 |

None reaches 1.3. All of them lose over the full history, and all of them lose in 2015-2020.

## How it differs from EXP-027 B (Asian fake-out reversal, rejected)
It is a close cousin. B used almost the same range, the same "wick below, close back inside" candle, an M5 EMA200 filter, a stop $3 under the wick and a 3R target. EXP-028 adds what is new in your idea: the target is the range high, the filter is the live H4 trend, and there is a version that needs only a touch. Both fail the same way. B had a wider stop and failed too, so a wider stop is not the missing piece.

## $500 account
- The live **breakout** signal today was UNSIZABLE: its stop is the whole 47-point range ($47.90 at 0.01 lot, 9.6% of $500).
- The **bounce** trade has a small stop, because it sits just under the low: median $2.49 since 2023. About half of the signals fit the $2.50 limit. Those trades made +10.7R since 2023 (PF 1.11) but lost -65.6R over the full history, so being sizable does not rescue it.

## Why today's bounce happened, in simple words
- After the Asian session, London often pokes below the night's low to trigger stop-losses, then buyers step in. On a bullish H4 day that dip is more likely to be bought, and that is what you saw at 3,753.
- The trouble is that the same picture also appears on days when the low then breaks for real. From the chart in the moment, you can't tell which kind of day it is. Across 657 such days, the bounce reached the range high about 1 time in 5, and the other 4 times the stop under the low was hit.
- So today's bounce was real, but it is not a repeatable edge on its own. My price data stops on 3 Dec, so I couldn't check today's candles.

Code and output: `src/quant_engine/research/exp028.py`, `reports/exp028/`, `tests/test_exp028.py`.
