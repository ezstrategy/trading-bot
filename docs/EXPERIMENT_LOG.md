# Experiment log

Permanent record (Rulebook rule 13). Entries are never edited after the fact except to add a
later note marked **Note (date)**. All runs: XAUUSD, MT5 broker bars, UTC, signals only.
"Older / unseen" = the first 60% / last 40% of the period by candles.

**Retroactive note (2026-11-26).** EXP-001 to EXP-012 ran before the rulebook. Several of them
searched hundreds or thousands of variants (now forbidden by rule 7), none charged commission or
slippage (rule 6), and the 2020-2026 data has been looked at many times, so it can no longer be
treated as untouched out-of-sample data for any strategy chosen after looking at it. Classifications
below are re-stated under rule 14.

| ID | Date | Hypothesis | What was tested | Period | Result | Decision |
|---|---|---|---|---|---|---|
| EXP-001 | 2026-11-25 | Repeatable M5 event patterns per H4 regime | Pattern miner, 1,625 candidates, BH FDR 10% | 1 yr M5 | 0 passed | REJECTED |
| EXP-002 | 2026-11-25 | Same, longer history | 2,304 candidates | 2015-2026 M5 | 0 passed | REJECTED |
| EXP-003 | 2026-11-25 | Round numbers, S/R levels, news spikes add edge | 3,849 candidates, fixed $0.20 spread | 2015-2026 M5 | 0 passed; family medians -0.18 to -0.29R | REJECTED |
| EXP-004 | 2026-11-25 | Losing patterns win when reversed | 1,918 opposite pairs | 2015-2026 M5 | 91% of pairs lose both ways; pair sum about -0.45R (costs) | REJECTED |
| EXP-005 | 2026-11-25 | Edges on swing timeframes | H1 4,080 / H4 2,053 candidates | 2015-2026 | 0 passed; medians -0.04 to -0.10R | REJECTED |
| EXP-006 | 2026-11-25 | Price action and SMC (sweeps, OB, FVG, pins, engulfing) | M5 1,584 / H1 1,324 / H4 485 | 2020-2026 | 0 passed. Lead: H4 bullish BUY after bearish engulfing +0.27R (74 tr) then +0.32R (69 tr) | RESEARCH REQUIRED (small sample, found in a search) |
| EXP-007 | 2026-11-26 | 70% win rate on 30-50 pip moves in 30 min | 720 setup x target combos | 2020-2026 M5 | none reached 70%; setups predict volatility in both directions | REJECTED |
| EXP-008 | 2026-11-26 | 10 / 20 pip targets at 1:2 | 960 combos, $0.08 spread | 2020-2026 M5 | all-setup averages lose $0.07-0.15/trade; best +0.08R p=0.12 | REJECTED |
| EXP-009 | 2026-11-26 | Owner's entry: sweep of 30-min low/high + reversal candle | 180 variants (filter x session x 1-3R x 60/180 min) | 2020-2026 M5 | 55k signals; about -0.05R older, -0.01 to -0.04R unseen; 0 passed | REJECTED |
| EXP-010 | 2026-11-26 | VWAP position explains the owner's entries | 4 VWAP filters, 420 variants, distance buckets | 2020-2026 M5 | 0 passed; win rates flat across VWAP distance | REJECTED |
| EXP-011 | 2026-11-26 | Published strategies work on gold as published | 9 strategies, no tuning, $0.08 spread | 2020-2026 | see below | see below |
| EXP-012 | 2026-11-26 | Changes improve the London breakout | 360-version grid; best chosen on older data | 2020-2026 M5 | best (H4 trend filter, 3R, BE 1R, close 16:00 NY): older +0.103R / 752 tr, unseen +0.144R / 491 tr, p 0.007; max DD about 26R | RESEARCH REQUIRED (chosen from a grid; violates rule 7) |
| EXP-013 | 2026-11-26 | 50%+ win-rate versions; other symbols | 793-version grid on 5 symbols | — | **cancelled before running** (rule 7) | — |
| EXP-015 | 2026-11-27 | The London breakout edge exists before 2020 | 2 versions fixed in advance, one run, untouched 2015-2019 | 2015-2019 M5 | trend version +0.089R, PF 1.19, 914 tr, p 0.020 (passes Bonferroni 0.025); published +0.033R, p 0.21 | trend version: RESEARCH REQUIRED (survives untouched data, misses PF 1.3 / DD 10% targets); published: REJECTED as stand-alone |

## EXP-011 detail: public strategies, no tuning, $0.08 spread, no commission / slippage

Holding gold over the same parts: +32.7% older, +77.0% unseen.

| Strategy | Older | Unseen | Decision |
|---|---|---|---|
| London breakout, Asian range (mql5 blog 777540) | +0.026R, PF 1.05, 801 tr | +0.144R, PF 1.32, 602 tr, p 0.0016 | RESEARCH REQUIRED: weak older part, max DD about 25R (12.5% at 0.5%) is above the 10% target, no commission / slippage yet |
| Gold overnight long (16:00 -> 09:30 NY) | +35.8% (1x) | +71% (1x) | REJECTED as an edge: mostly gold's own rise; swap not charged |
| COMEX 08:20 opening-range breakout | +0.109R | +0.001R | REJECTED: did not hold up |
| NY 09:30 opening-range breakout | -0.013R | +0.028R | REJECTED |
| Turtle System 1 (daily) | -0.04R, 49 tr | +0.54R, 27 tr | REJECTED for now: too few trades |
| Connors RSI(2) (daily) | -3% | +6.7% | REJECTED for now: too few trades |
| 50/200-day MA cross | 11 tr | 1 tr | REJECTED: no sample |
| ICT Silver Bullet (10-11 NY) | -0.094R | -0.065R | REJECTED |
| Gold US day session (09:30-16:00 NY) | -24.7% | +19.9% | REJECTED |

## GTC-SBR (owner's spec, 2026-11-26)

`research/gtc_sbr.py` codes the owner's GTC-SBR rules (experiments A-F, 60/20/20 split). It has
**not** been run on real data. GTC-SBR v1.0.0 is tested in the Quant Lab (PR #9, programme
`gtc_sbr_2020`), which locks the last 20% of 2020+ as its test period. To keep that period
untouched, `python -m quant_engine gtc` must not be run on real data before the Quant Lab's test.

## EXP-014 (2026-11-27): regime behaviour study (rule 2), descriptive, development data only

Hypothesis: gold behaves differently in bullish / bearish / sideways / uncertain H4 regimes (drift,
momentum, breakout follow-through, sweep reversals), which would justify separate engines.
Data: MT5 XAUUSD M5, 2020-01-02 to 2024-02-22 (first 60% of 2020+). No costs, no strategy.

- Time in regime: bullish 29%, bearish 23%, sideways 18%, uncertain 29% (H4).
- Next-hour drift by regime x session: no cell significant (largest |t| = 1.63).
- Last-hour vs next-hour correlation: -0.04 to +0.02 in every regime (no momentum, no reversion).
- 2-hour range breakouts, +1 ATR before -1 ATR: 45.8-49.2% in every regime, with or against the trend.
- Sweep table in the first run used uneven levels (reversal from the close, failure beyond the wick),
  which biases it above 50%; **those numbers are void**. Fixed to symmetric levels and re-run (commit c1e182a): **49.6-53.6% in every regime, a coin flip** (highest: sideways swept high 53.6%, 1,541 cases, 1 of 8 rows, before costs).

Reading: at the 1-hour horizon on M5, the H4 regime does not change gold's short-term behaviour in
this period. A trend-continuation engine has no support from simple drift or breakout follow-through.
Decision: no strategy; informs the engine hypotheses (rule 2).

## EXP-015 (2026-11-27): London breakout, one-shot test on untouched 2015-2019 data

Hypothesis: the London-breakout edge seen on 2020-2026 (EXP-011 / EXP-012) is not specific to that
period. Two versions fixed in advance in `research/london_oos.py` (commit 080d3a8), run **once** on
MT5 XAUUSD M5 2015-01-02 to 2019-12-31, which no London-breakout test had used. Costs: historical bar
spread (at least $0.08), 2 points slippage per fill, commission 0. 0.5% risk compounded. Bonferroni
over 2 versions (p < 0.025). M5 quality issues reported by validate_bars: 82 spikes, 200 gaps.

| Version | Trades | Win % | PF | Expectancy | Net (0.5%) | Max DD | Max losing streak | p |
|---|---|---|---|---|---|---|---|---|
| published (mql5 777540) | 731 | 43.5 | 1.07 | +0.033R | +11.6% | 11.3% (23.4R) | 10 | 0.211 |
| trend version (EXP-012) | 914 | 33.5 | 1.19 | +0.089R | +47.3% | 10.9% (22.3R) | 19 | **0.020** |

Trend version detail: BUY +0.095R / SELL +0.083R; bull +0.142R, bear +0.157R, sideways +0.072R,
uncertain +0.035R. By year (R): 2015 +38.8, 2016 +18.9, 2017 +30.9, 2018 +12.5, **2019 -19.6**.
"asia" in the session table = entries 01:00-03:00 NY (orders open at 01:00 NY, rule-11 London starts
03:00 NY), not a bug. Published version: losses come from bearish regime (-0.117R, 183 tr).

Decision (rule 14): **trend version RESEARCH REQUIRED.** It is the first result in this log that held
on data never used to choose it, with costs, after a multiple-test correction. It does not meet the
screening targets (PF 1.19 < 1.3, DD 10.9% > 10%), 2019 was a losing year, and it still needs walk-
forward, a nearby-parameter check and an independent audit. Published version: REJECTED as a stand-
alone strategy (not significant). Rules are not changed after this result (rule 7).

## EXP-016 (2026-11-27): Phase 2 research on the London breakout trend version, plan (written before the run)

Owner brief "Phase 2 research" (2026-11-27). Code: `research/lb_phase2.py`, `python -m quant_engine lb-phase2`.
The original (EXP-012 / EXP-015 trend version) is frozen as `ORIGINAL`; the run first reproduces EXP-015
(914 trades, +81.4R) and stops if it cannot. One change at a time against the original:
H1 Asian range width (past-250-day percentile thirds of range / daily ATR), H2 breakout candle (body,
close position, break distance, rejection wick; on close-confirmed entries, thirds fixed on 2015-2019),
H3 previous-day levels (room to the opposing level < 1R / 1-3R / 3R+; side of previous close),
H4 volatility (daily ATR % of price, past-250-day thirds), H5 news (only with a verified historical
calendar file), H6 entry (close-confirmed, retest within 12 candles), exits B-F against A (= original).
Split: development 2015-2019, validation 2020-2022, test 2023+ (none untouched). Screen on development
(diff > 0, block-bootstrap p < 0.05, 100+ trades), confirm on validation with Holm, then nearby settings,
costs x1.5 / x2, yearly results and the test part. Highest possible class here: "promising, needs
forward validation". Part 4 explains 2019 with the same features, each checked on other years.

## EXP-016 result (2026-11-27, commit be8812d, run once on MT5 data 2015-01-02 to 2026-11-27)

Reproduction: **914 trades, +81.4R, trade for trade** with the original code. H5 (news) not run yet
(no calendar); it is added as EXP-016b with an official-source calendar.

Original, unchanged (historical spread + 2 pt slippage), block-bootstrap 95% interval of expectancy:

| Part | Trades | Win % | PF | Expectancy | 95% interval | Max DD | Max losing streak |
|---|---|---|---|---|---|---|---|
| development 2015-2019 | 914 | 33.5 | 1.19 | +0.089R | +0.014 to +0.173 | 10.9% | 19 |
| validation 2020-2022 | 545 | 32.1 | 1.25 | +0.115R | +0.010 to +0.218 | 9.0% | 13 |
| test 2023-2026 | 695 | 32.9 | 1.24 | +0.105R | +0.021 to +0.195 | 12.5% | 27 |
| all | 2,154 | | | +0.101R | +0.051 to +0.154 | | |

Newey-West p: 0.018 / 0.017 / 0.011. Only development was out of sample for this version.
Spread charged in 2015-2019 was much higher (median $0.17-0.40) than from 2020 ($0.08-0.14); at x2
costs development expectancy falls to about +0.02R.

Changes, one at a time (30): **1 passed the development screen** (H3 entry against the previous
close, +0.18R vs the rest, p 0.043, 121 trades) and it **failed validation** (diff +0.21, p 0.31, not
Holm-significant). Every exit variant B-F and both entry variants (close-confirmed, retest) were
worse than or equal to the original on development and validation. By the pre-set code rule three
rows are labelled "2 interesting": H3 against previous close, H4 volatility middle third (dev p 0.087,
validation diff -0.016) and H2 break distance low third (dev p 0.17, negative on validation and test);
the last two reverse out of sample and are **treated as rejected**. Audit notes: H2 close position and
rejection wick are near mirror images (one test counted twice; no effect on the outcome).

Part 4 (2019, 190 trades, -19.7R): no feature known before entry is weak in 2019 and also weak in
2015-2018 and 2020+; sells (-21.7R) and with-trend days (-13.3R) carried the loss but are positive in
every other period. Trades that closed back inside the range within 30 minutes lost -33.5R (an
outcome, not a usable filter). 2019 is about 2.4 standard deviations below the expected year (per-
trade SD about 1.1R): unusual but within what 12 years of trading can produce.

Decision: **no modification improves the original; the original is preserved unchanged.** Original
class: **promising, needs forward validation** (positive in every part with costs, but only 2015-2019
was out of sample, PF 1.19-1.25 < 1.3 and drawdown up to 12.5% > 10%). Next: forward paper signals.

## EXP-017 (2026-11-27): unchanged London breakout on other instruments, plan (written before the run)

Owner asked (2026-11-26, again 2026-11-27) whether other metals / FX pairs do better. Code:
`research/lb_symbols.py`, `python -m quant_engine lb-symbols`. Rules: the EXP-016 original, unchanged.
Instruments fixed in advance: XAGUSD, EURUSD, GBPUSD, USDJPY; Bonferroni over 4 (p < 0.0125, block
bootstrap and Newey-West both required). Costs: each instrument's own historical MT5 bar spread (floor 1
point) + 2 points slippage per fill (GUESS), commission 0; stress x1.5 / x2. All MT5 history from 2015.
Run once; nothing is tuned per instrument. Best possible class: "promising, needs forward validation".

## EXP-017 result (2026-11-27, commit 985a8cc, run once; MT5 history 2015-01-02 to 2026-11-27)

| Instrument | Trades | Win % | PF | Expectancy | 95% interval | Max DD | Since 2023 | Last 2 yrs | Years + | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| XAUUSD (ref.) | 2,152 | 33.0 | 1.23 | +0.102R | +0.051 to +0.155 | 12.6% | +0.109R | +0.118R | 11/12 | reference |
| XAGUSD | 2,214 | 20.5 | 0.60 | -0.290R | -0.348 to -0.229 | 96.2% | -0.107R | -0.057R | 0/12 | REJECTED |
| EURUSD | 2,170 | 27.0 | 0.97 | -0.016R | -0.070 to +0.037 | 37.6% | -0.011R | +0.043R | 6/12 | REJECTED |
| GBPUSD | 2,181 | 25.0 | 0.93 | -0.036R | -0.094 to +0.018 | 43.5% | -0.023R | -0.045R | 4/12 | REJECTED |
| USDJPY | 2,179 | 40.1 | 1.14 | +0.054R | +0.011 to +0.097 | 12.4% | +0.033R | +0.026R | 9/12 | p 0.0085 (< 0.0125), see note |

Note: stored MT5 FX spreads are 0 on 17-31% of M5 candles (floored at 1 point = 0.1 pip), so FX costs are
understated. USDJPY: development +0.019R (p 0.26), validation +0.141R (p 0.003), test +0.033R (p 0.22),
2026 negative; at x2 costs development is negative. Its verdict waits for a re-cost with a realistic
0.5-1.5 pip spread (cost assumption only, rules unchanged). Gold reference differs slightly from EXP-016
(2,152 vs 2,154 trades) because this run floors every instrument at 1 point instead of gold's $0.08.

**Note (2026-11-27), EXP-017 FX cost check** (from the trades files; rules unchanged, cost assumption only):
with a spread floor of 0.5 / 1.0 / 1.5 pips, USDJPY is +0.047R (t 1.99) / +0.035R (t 1.47) / +0.019R
(t 0.79) on all data, and +0.027R (t 0.63) / +0.016R / +0.005R since 2023. The broker's own spread
(MetaQuotes-Demo, London session) was 0.5 pip. Below the EXP-017 bar (p < 0.0125): **USDJPY REJECTED**
(not confirmed after realistic costs). EURUSD and GBPUSD stay negative at every floor. Only XAUUSD holds.

## EXP-016b (2026-11-27): H5 news, add-on run with an official-source calendar

Calendar built on the owner's PC from official pages only (no rule-generated dates): FOMC statements
(federalreserve.gov, time from each statement), BLS Employment Situation and CPI (8:30 ET, embargo time
on each release page), BoE MPC (bankofengland.co.uk, 12:00 UK except three Bank-published exceptions).
483 rows, 2015-01-08 to 2026-11-10. Left out: BoE emergency moves of March 2020 (no official time),
BEA GDP and ONS releases (no reliable archive obtained). Spot checks matched the source pages.
Same code (be8812d), run once with `--calendar`; all 30 non-H5 rows identical to EXP-016.

| Change | Dev n | Dev diff | Dev p | Val diff | Val p | Test diff | Class |
|---|---|---|---|---|---|---|---|
| US high-impact news day only | 107 | -0.283 | 0.998 | -0.024 | 0.51 | +0.001 | rejected |
| UK high-impact news day only | 36 | -0.008 | 0.57 | +0.666 | 0.014 | -0.21 | rejected |
| No US / UK high-impact news | 774 | +0.214 | 0.014 (screen pass) | -0.125 | 0.88 | +0.043 | rejected |

US news days were weak in 2015-2019 (-0.161R) but normal from 2020 (+0.10R). A news filter is not
supported. 2019 is not explained by news (days without US news also lost that year).

## EXP-018 (2026-11-27): scale-out exit, plan (written before the run)

Owner idea: split into 3 x 0.01 lots with targets T1 / T2 / T3, so a move to T1 that reverses still
pays. Code `research/lb_scaleout.py`, `python -m quant_engine lb-scaleout`. Entries are exactly the
original's trades; only the exit changes. Three equal parts; after T1 the other parts' stop goes to
entry. Versions: **S1 1/2/3R (main)**, nearby S2 0.75/1.5/3R, S3 1/2/4R, and S4 1/2/3R without break-
even. Same costs as EXP-016. Compared trade by trade with the original (paired block bootstrap).
"Better" needs: 2015-2019 diff > 0 with p < 0.05, 2020-2022 diff > 0 with p < 0.0125, and 2023+ diff > 0.
Reported with 2023+ as the main window, plus last 2 years and full history; win rate both as trade net
> 0 and as T1 reached; minimum account for 3 x 0.01 lots at 0.5% risk.

## EXP-018 result (2026-11-27, commit cc29fef, run once)

| Exit (same 2,154 entries) | Since 2023: win % | PF | R / trade | Max DD | Longest losing run | vs original (p) |
|---|---|---|---|---|---|---|
| Original 3R, BE 1R | 32.9 | 1.24 | +0.105 | 12.5% | 27 | - |
| S1 1/2/3R, BE after T1 | 52.5 | 1.16 | +0.068 | 12.4% | 6 | -0.037 (0.995) |
| S2 0.75/1.5/3R | 58.3 | 1.11 | +0.045 | 11.3% | 5 | -0.060 (0.993) |
| S3 1/2/4R | 52.5 | 1.15 | +0.064 | 12.2% | 6 | -0.041 (0.995) |
| S4 1/2/3R, no BE | 45.0 | 1.18 | +0.084 | 12.7% | 15 | -0.021 (0.77) |

All four are worse than the original in every window (2015-2019, 2020-2022, 2023+, last 2 years);
verdict **not better, REJECTED**. Scaling out raises the win rate and shortens losing runs but gives up
profit, because two thirds of each winner exit before 3R. Minimum account for 3 x 0.01 lots at 0.5%:
$4,113 at the median stop, $15,380 for 95% of trades. Audit: the original's 27-loss run counts break-
even exits (-0.035R after costs) as losses. One trade (of 2,154) exits stop/breakeven/breakeven: the
break-even step can trigger on the fill candle while a target cannot (same convention as the original
code); negligible.

## EXP-019 (2026-11-27): Monte Carlo account survival, $500 at 1:500, risk 1-5% (strategy frozen)
- **Question (owner)**: can the frozen EXP-016 original run on a $500 live account at 1:500, 5% risk?
  No strategy change; the same 695 trades since 2023 (`research_data/exp016_trades_original.csv`,
  costs included) feed every risk level.
- **Method**: `python -m quant_engine montecarlo` (`research/montecarlo.py`). 10,000 paths x 500
  trades per level, circular block bootstrap (10-trade blocks, same random draws for all levels), lot
  floored to 0.01 (100 oz contract), margin at 1:500, stop-out at 50% margin level (GUESS, broker not
  chosen), swap 0 (trades close same day). Two policies: `min_lot` (always trade, at least 0.01) and
  `skip` (skip a signal when 0.01 lot risks more than the target %). Checks: block length 1 and 30,
  edge at the lower 95% bound, zero edge, costs x2; full history as secondary.
- **Key fact**: median stop $13.62 per oz, so 0.01 lot risks 2.7% of $500 (5.7% at the p95 stop).
- **Results (min_lot)**: every level loses half the account in 23-26% of paths; P(DD>30%) 71% at 1%
  up to 100% at 5%. The risk % barely changes ruin because 0.01 lot dominates.
- **Results (skip)**: 1%: 91% of signals skipped (median $536 after 500 trades). 2%: 58% skipped,
  P(lose 30%) 0.7%, P(DD>30%) 4.8%, P(reach $1,000) 16%, median $671. 3%: P(lose 50%) 0.4%,
  P(DD>30%) 58%, median $960. 5%: P(lose 50%) 10.5%, P(DD>50%) 68%, median $1,797; at the
  lower-bound edge P(lose 50%) 47.8%.
- **Conclusion**: do not use 5%. On $500, 2% with the skip rule is the survival-based choice and 3%
  the upper limit; for real 1-2% sizing on every signal the account needs about $1,400-2,850.
  Strategy class unchanged ("promising, needs forward validation"); forward paper trading first.

## EXP-020 (2026-11-27): natural stop first, position sizing second, plan (written before the run)
- **Owner rule (verbatim in substance)**: stop at the strategy's natural invalidation (opposite Asian range
  boundary), never tightened or moved to fit the account; size for at most 2% of equity with all costs;
  skip when 0.01 lot would risk more; never raise risk to avoid a skip; report how many signals are skipped.
- **Finding before the run**: the EXP-016 original caps the stop at 0.6% of price, which TIGHTENS the stop
  on wide-range days: 548 of 2,154 trades (25%), and 313 of the 695 trades since 2023 (45%). That breaks
  the owner's rule, so the main version drops the cap ("natural stop"); the capped original stays
  unchanged and is shown next to it (rule 18, nothing overwritten).
- **Code**: `lb_trades` takes `stop_cap` (default 0.006 = original; None = natural). `live/sizing.lot_size`
  gains costs (`cost_per_unit`, `commission_per_lot`) and `skip_if_over`; the signal engine now skips
  (logs, sends nothing) when 0.01 lot would exceed `risk.per_trade_pct`, set to 2.0 in config/engine.yaml.
- **Run**: `python -m quant_engine lb-natural` (lb_natural.bat), balances $500 / $1,000 / $2,500 / $5,000,
  windows since 2023 and all history, equity compounding, margin checked at 1:500. One run.
- **Pre-check on the capped original's trade list (not the answer, the cap still tightens stops)**: at
  $500 since 2023, 300 of 695 signals (43%) would be skipped; none at $1,000 or more; none over full
  history from $500 (2015 prices made stops small and the account grows before stops widen).

## EXP-020 result (2026-11-27, commit 3c12ffb, run once on MT5 XAUUSD 2015-01-02 to 2026-11-27)
- **Per trade (costs included)**: natural stop since 2023: 695 trades, win 38.3%, PF 1.32, +0.121R
  (95% CI +0.042 to +0.200, p 0.0015), longest losing run 12; all history: 2,154 trades, PF 1.26, +0.110R.
  Capped original for comparison: since 2023 PF 1.24, +0.105R, losing run 27. Dropping the cap did not
  hurt; on capped days the tightened stop was being hit by noise. Median stop since 2023 $14.40, p95 $65.90
  (capped original p95 $28.50), so wide-stop days now need a bigger account.
- **Skipped signals at 2% max risk (0.01 lot over the limit; no margin skips)**, natural stop:
  since 2023: $500 348 of 695 (50.1%), $1,000 88 (12.7%), $2,500 8 (1.2%), $5,000 1 (0.1%).
  All history: $500 7 of 2,154 (0.3%; the account grows before stops widen), $1,000+ none.
  Skipped signals averaged +0.10R at $500 since 2023 (missed profit, not avoided losses).
- **Sized ledger since 2023, natural stop**: $500 -> $1,024 (max DD 21.3%), $1,000 -> $3,288 (24.5%),
  $2,500 -> $10,449 (28.8%), $5,000 -> $21,865 (30.0%). Worst single loss 2.4-2.6% of equity (costs
  beyond the stop on slippage/spread, see report note). Back-test only; not a forecast.
- **Class**: unchanged, "promising, needs forward validation". The natural stop becomes the reference
  rule set going forward (owner rule); the capped original stays logged as EXP-016.

## EXP-021 (2026-11-27): regime behaviour study on H1 instead of H4, plan (written before the run)
- **Owner ask**: "why our 3 mode strategy not worked?" then "So use h1". The 3-mode idea (bull: buy the dip,
  bear: sell the rally, sideways: fade breakouts) needs gold to behave differently per regime. EXP-014 found
  no difference with the H4 regime. Hypothesis: a faster H1 regime does separate behaviour.
- **Test**: the EXP-014 study unchanged except the regime is worked out on H1 (same regime4 settings,
  counted in H1 candles: EMA 50, slope over 10 candles, etc.; labels used only after the H1 candle closes).
  `python -m quant_engine study --regime-tf H1`, MT5 XAUUSD M5, development part only (first 60% of 2020+,
  about 2020-01 to 2024-02, same as EXP-014). One run, no settings changed after it.
- **Pass bar (fixed now, before costs)**: H1 regimes "behave differently" only if at least one of:
  (a) a drift cell with |t| >= 3.0 (about 5% after Bonferroni over the 16 regime x session cells);
  (b) a breakout or sweep row with >= 500 decided cases and >= 55% first-way;
  (c) a last-hour vs next-hour correlation of |r| >= 0.05 in a regime;
  and the effect must point the way the matching mode needs (continuation in bull / bear, reversal in
  sideways). If none passes: stop, the 3 modes are not backtested on H1 (rule 7, no fishing).
- **If it passes**: one pre-registered 3-mode backtest with the H1 regime, costs included, 2023+ as the
  owner's main window and full history secondary; plan written in this log before that run.

## 2026-11-30: account rules (owner decisions) applied to the London breakout (not a new strategy test)
- Owner: $500 at 1:500, 0.5% per trade, at most 1% combined open risk across all strategies, UNSIZABLE
  signals kept as paper, stops never tightened, paper and executable results reported separately; London
  breakout reduced from 2% to 0.5%. Code `live/risk.py`, rules `docs/RISK_RULES.md`.
- Pre-check on the EXP-016 capped trade list (`lb-account`, research_data/exp016_trades_original.csv):
  since 2023 all 695 signals are UNSIZABLE on $500 (smallest stop $3.15 > $2.50 for 0.01 lot); paper
  695 trades, PF 1.24, +0.105R. All history: 39 executable (2015-2016 small stops), 2,115 paper. The
  natural-stop list (EXP-020, stops wider) can only be more UNSIZABLE; to be re-run on the PC with
  `lb-account --trades reports/lb_natural_mt5_exp020/trades_natural.csv`.
- 0.01 lot fits 0.5% only when the stop (plus costs) is under $2.50 per oz on $500; at the natural stop's
  median ($14.40 since 2023) the account would need about $2,900, and about $13,000 for 95% of signals.

## EXP-022 (2026-11-27, renumbered 2026-11-30 from EXP-021, which the H1 regime study also used): long-only D1 breakouts, reproduction plan (written before any real-data run)
- **Source**: owner spec "LONG-ONLY BREAKOUT STRATEGY" (2026-11-27). The owner calls earlier
  previous-month / 20-day breakout results "preliminary research findings" from outside this log;
  they are not in this repository and are not relied on. This experiment reproduces them
  independently with the exact rules.
- **Hypothesis**: after a completed D1 close above (A) the previous calendar month's high or (B) the
  previous 20 D1 highs, gold drifts up enough over 5 sessions that a 1.5 x ATR stop / 2R target BUY
  has positive expectancy after spread, slippage and swap.
- **Rules (fixed, version 1.0.0, rule hashes in the report)**: docs/BREAKOUT_ARCHITECTURE.md sections
  4-5. Reset: A once per calendar month (`new_month`), B after a D1 close back at or below the
  channel (`close_below_level`). Nothing will be changed to improve results (spec section 10).
- **Data**: the owner's MT5 XAUUSD M5 history 2015 onward (stored bars or a catalog version), D1 built
  from M5 (NY 17:00 day). Quality report included. No synthetic data in any reported number.
- **Costs**: data spread, floor $0.08 (owner); 2-point slippage per fill; commission 0 (owner); swap
  from the broker spec read with `mt5-instrument` (if missing: reported as NOT INCLUDED + stress row).
- **Windows**: main 2023+ (owner); full history secondary; 2015-2018 / 2019-2022 / 2023+; train <2023 /
  test >=2023; walk-forward 3y/1y with no candidates (fixed rules). Neighbourhood table information only.
- **Screening (rulebook)**: PF > 1.3, max DD < 10% at 0.5% risk, >= 200 trades. Monthly breakouts give
  roughly 12-15 signals a year for A, so A cannot reach 200 trades in any window: it can at most be
  RESEARCH REQUIRED on sample size, whatever the result. Said now, before the run.
- **Sizing**: shared risk engine, 0.5% per trade, 1% combined, correlated A+B = one budget, $500 and
  $10,000 accounts; skipped signals reported. Expected before the run: with D1 ATR stops of roughly
  $40-90, 0.01 lot risks about $40-90 = 8-18% of $500, so on a $500 account nearly every signal is
  skipped at 0.5% risk.
- **Run**: `breakout_backtest.bat` once on the PC. Result to be added below as "EXP-022 result".

## 2026-11-30: EXP-022 amended before any run (Strategy 3 replaces Strategy A)
- Owner approved Strategy 3 (previous-month high breakout, `pmh_breakout` 1.0.0, `config/pmh_breakout.yaml`)
  and asked that it replace Strategy A in the breakout module; the 20-day channel stays as written above.
- Rules that differ from Strategy A: max spread $0.50 with a 15-minute wait, then the signal expires
  (A: $1.00, no wait); a signal is issued live only within 2 h of the D1 close; break-even, trailing,
  re-entry and all filters are built but OFF. Level, entry, 1.5 x ATR stop, 2R target, 5 sessions unchanged.
- Account: $500 at 1:500, 0.5% per trade, 1% combined across all strategies (docs/RISK_RULES.md);
  UNSIZABLE and BLOCKED_OPEN_RISK signals are paper only. Paper and executable results reported apart.
- Not run. No optimisation until all four strategies are integrated (owner). Missing history (for
  example 2015-2019 on the PC) is to be reported in the data section of the report, not filled in.


## EXP-022 result (2026-12-01, commit 4e0e980, run once on MT5 XAUUSD 2015-01-02 to 2026-11-27)
- **Run**: `breakout-backtest --profile my_broker` (full options), owner's PC, stored M5 bars
  (835,394 candles, 3,072 D1 built from M5, 1 incomplete; no month short of data; quality issues reported,
  nothing patched). Output copied unedited to `docs/results/EXP-022_breakout_report.md`. Run once; no
  setting changed before or after.
- **Costs**: data spread (floor 0.08), slippage 0.02 per fill, commission 0. **Swap not included**: the
  stored `my_broker` profile has no swap. MT5 quoted swap long -12.6 / short -4.6 points (read during the
  run, not used). Stress row at a guessed -50 points/lot/night is shown and stays positive.
- **Strategy 3 (`pmh_breakout` 1.0.0)**: full history 60 trades, PF 2.27, +0.325R, t 2.55, max DD 3.96R;
  2023+ 23 trades, PF 3.7, +0.602R. Blocks: 2015-2018 PF 2.51 (16 trades), 2019-2022 PF 1.29 (21),
  2023+ PF 3.7 (23). Walk-forward test years positive in 8 of 9 (2022 negative). Neighbourhood stable
  (PF 2.08-2.53). 38 of 60 trades end on the 5-session time exit (9 TP, 13 SL). 1 signal expired on spread.
- **20-day channel (`channel_20d` 1.0.0)**: full 117 trades, PF 1.62, +0.211R, t 2.2, max DD 6.09R;
  2023+ 47 trades, PF 2.72, +0.501R. But before 2023 there is no edge: train PF 1.04 (+0.016R, 70 trades),
  2015-2018 PF 0.74. 70 of 117 trades end on the time exit.
- **Overlap**: same breakout day 44 times (only S3 16, only channel 73).
- **Account**: $500 at 0.5%: 0 executable, all 177 signals UNSIZABLE (paper only). $10,000: 2023+ 25 taken,
  +4.9%, max DD 1.5%; full history 97 taken, +6.5%, max DD 2.4%.
- **Rulebook screening**: PF > 1.3 yes (both, full and 2023+); DD < 10% at 0.5% yes; >= 200 trades **no**
  (60 and 117). Not an untouched out-of-sample test: 2023+ was chosen by the owner after earlier research.
- **Caveat**: long-only 5-day holds in 2019-2025, a strong gold uptrend; most trades exit on time, so the
  result may be mostly market drift rather than a breakout edge. Not yet compared with random long entries
  of the same holding time.
- **Classification (rule 14)**: Strategy 3 **B. RESEARCH REQUIRED** (consistent sign across blocks and
  walk-forward, but 60 trades and no drift benchmark). 20-day channel **B. RESEARCH REQUIRED**, weak: no
  edge before 2023, so its result rests on the recent trend. Neither is validated for paper trading yet.
  No optimisation done (owner: only after all four strategies are integrated).
- **Note (2026-12-01)**: `lb-account` on the EXP-020 natural-stop trades (PC, commit 67a6a23): since 2023
  695 paper signals (PF 1.32, +0.121R, 84.2R), 0 executable on $500; all history 2,154 paper (PF 1.26),
  39 executable (2015-2016), $500 -> $517. London breakout is paper-only on a $500 account at 0.5%.

## EXP-TP1 (2026-12-01): Strategy 4 D1/H4 trend pullback, baseline real-data run (rules frozen, one run)
- **Hypothesis**: in a D1 uptrend (EMA50 > EMA200), an H4 candle that dips to EMA20 and closes above the
  previous H4 high marks the end of a pullback, so BUYs there beat random BUYs in the same trend.
- **Rules**: exactly the owner-approved spec (PR #12, `config/trendpullback.yaml` v1.0.0): same-candle touch,
  1.5 x H4 ATR stop, 2R, break-even at 1R, Friday 16:45 NY close, all filters off. Nothing tuned.
- **Data/costs**: owner's MT5 XAUUSD M5 2015-01-02 to 2026-11-27 (835,394 bars, ~70k per year, no missing
  year). Our NY-close H4 matched the broker's H4 on 100% of 18,365 candles (`align`). Entry at ask (bar
  spread, floored 0.08; median bar spread 0.16), exits at bid, commission 0. No swap, no extra slippage.
- **Command**: `python -m quant_engine.trendpullback backtest --m5 data/raw/XAUUSD/M5.parquet --out reports/trendpullback`
  (output committed: reports/trendpullback/report.json, trades.csv). Signals start 2017 (EMA200 x 3 warm-up).
- **Result, 2023+ (owner's primary window)**: 101 trades, win 42.6%, PF 1.61, +0.24R/trade, +24.1R,
  max DD 6.4R (3.2% at 0.5% risk), +12.6% at 0.5% fixed-fractional, longest losing streak 6. Random BUYs
  with the same exits averaged +6.3R; the strategy beat all 20 random runs. By year: 2023 +1.2R, 2024 +6.4R,
  2025 +19.5R, 2026 YTD -3.0R (12 trades). 2025 alone is 81% of the 2023+ gain.
- **Full history (secondary)**: 219 trades, PF 1.32, +0.135R, +29.6R, max DD 13.0R (6.3%). 2017-2019:
  PF 1.12, +3.0R (equal to random, beat 50% of runs). 2020-2022: PF 1.09, +2.5R (beat 65% of runs).
- **$500 account**: 0 executable trades. Median stop $19.50 since 2023, so 0.01 lot risks ~3.9% of $500
  (limit 0.5%). Every signal is UNSIZABLE (paper). About $3,900 equity is needed for the median signal.
- **Classification (rulebook)**: RESEARCH REQUIRED. 2023+ passes PF > 1.3 and DD < 10% but has 101 trades
  (< 200), the gain is concentrated in 2025, 2026 is negative so far, and before 2023 the edge over random
  BUYs is small. No validation / walk-forward / out-of-sample split was run (this was the baseline only).
  Next, if the owner wants: forward paper signals, and the unified four-strategy test.

## EXP-025 (2026-12-03): signals that catch big intraday moves, plan (written before the runs)
Trigger: on 2026-12-03 gold moved sharply and the live engine (London breakout + S3 + S4) sent nothing;
S3 and S4 are BUY-only and gold is in a D1 downtrend since Aug 2026. Owner asked for a signal that catches
big moves like that. Rules below are fixed before any result is seen; each is run once, nothing tuned.
Data: owner's MT5 XAUUSD M5 2015-01-02 to 2026-12-03 07:25 UTC. Costs: bar spread floored at 0.08 on
every fill, commission 0, no swap. Same-candle stop and target: stop first.
Windows: development 2015-2020, validation 2021-2022, main (owner's) 2023+. Screening (rulebook):
2023+ PF > 1.3 and positive in development and validation and >= 200 trades over full history; otherwise
REJECTED or RESEARCH REQUIRED. Four hypotheses are tested, so a single p ~ 0.05 is not enough (Bonferroni 0.0125).

- **A. S4 sell mirror** (D1 EMA50 < EMA200, H4 EMA20 < EMA50, the same H4 candle touches EMA20 and closes
  below the previous H4 low, SELL). Run as the frozen S4 backtester (trendpullback 1.0.0, unchanged) on a
  price-mirrored copy of the M5 series (p' = 10000 - p, high/low swapped). Exact mirror for EMA/ATR rules;
  GUESS/limitation: stops in the mirror trigger on bid instead of ask (spread ignored on the stop trigger,
  slightly optimistic for shorts).
- **B. S3 sell mirror** (D1 close below the previous calendar month's low, SELL, 1.5 x D1 ATR stop, 2R,
  5 sessions). Frozen breakout backtester on the same mirrored series.
- **C. Previous-day range breakout with the D1 trend (PDB)**. D1 = 17:00 New York days. Trend down when the
  last completed D1 close < D1 EMA50 and EMA20 < EMA50 (up = mirror). From the day open to 12:00 New York,
  the first M15 close below the previous D1 low (down trend) gives a SELL at the next M5 open; BUY mirror
  above the previous D1 high. Stop = entry -/+ 0.5 x D1 ATR14 (GUESS: no natural level closer than the
  broken range), target 2R, flat at 16:00 New York. Max one signal per day.
- **D. Volatility-expansion continuation (VEC)**. An M15 candle between 03:00 and 12:00 New York whose range
  >= 2 x M15 ATR14 (ATR up to the previous candle) and which closes in its outer 25% in the direction of the
  D1 trend (as in C) gives an entry that way at the next M5 open; stop = the far end of that candle,
  target 2R, flat at 16:00 New York. Max one signal per day. Low prior: EXP-014 and the big-move study found
  expansion predicts volatility, not direction.
All four are scored as paper signals and as executable on $500 / 0.5% ($2.50 per trade).

## EXP-025 result (2026-12-03, run once per rule; output in reports/exp025/)
What happened on 2026-12-03 (owner's MT5 M15, UTC): Asian range 3638.13-3678.89; gold broke above it at
06:30, pulled back to 3647.85 by 08:30, then rallied from ~3652 (09:00) to 3759.77 (12:30), about +$100,
AGAINST the D1 downtrend (D1 EMA20 < EMA50 since Aug 2026). The live London breakout produced a BUY at
the 06:30 break (entry 3679.62, stop 3638.13, TP 3804.09), but the engine was started at 08:53 UTC, after
the trigger, so it logged "missed (engine offline at setup)". None of rules A-D below would have signalled
this day: they all follow the D1 trend, which was down.

| rule | dev 2015-20 | validation 2021-22 | main 2023+ | full | $500 executable |
|---|---|---|---|---|---|
| A. S4 sell mirror | (2015-19 13 tr PF 3.08; 2020-22 27 tr PF 1.51) | | 9 tr, PF 0.67, -0.22R, worse than random sells (beats 25%) | 49 tr, PF 1.51 | 0 |
| B. S3 sell mirror (prev-month low) | train 30 tr PF 1.16 | | 13 tr, PF 0.99, -0.00R | 43 tr, PF 1.10, t 0.24 | 0 |
| B'. 20-day channel sell mirror | train 55 tr PF 1.36 | | 23 tr, PF 1.06 | 78 tr, PF 1.25, t 0.79 | 0 |
| C. PDB prev-day breakout + D1 trend | 515 tr, PF 0.96, -0.017R | 190 tr, PF 0.94, -0.028R | 424 tr, PF 1.41, +0.149R, t 2.99, DD 15.7R | 1129 tr, PF 1.11 | 0 (median stop $19) |
| D. VEC expansion candle + D1 trend | 751 tr, PF 1.00 | 286 tr, PF 1.15 | 539 tr, PF 1.00, +0.001R | 1576 tr, PF 1.03 | 317 (mostly pre-2021) |

C by side: BUYs +73.2R over 754 trades, SELLs -24.3R over 375 trades (sells lost in every year 2016-2022).
C by year: 2017 -14.4, 2018 -18.0, 2019 -3.2, 2021 -5.4, 2023 -5.3, 2024 +9.6, 2025 +35.4, 2026 +23.3.
Notes: the mirror runs used the default instrument profile (the PC's my_broker profile is not in the repo);
the real-price reruns reproduced EXP-TP1 (101 tr, PF 1.605) and EXP-022 (23 tr, PF 3.7) exactly. The
breakout report's header ("BUY only") and swap-stress rows refer to the mirrored series and do not apply.

Classification: A REJECTED (9 trades since 2023, negative). B REJECTED (no edge). D REJECTED (no edge,
as expected from EXP-014). C REJECTED under the plan: it loses in development and validation; the 2023+
gain is the 2024-2026 gold bull run on the BUY side (the same pattern as S3/S4), and its sell side, the
part the owner asked for, loses overall. No rule goes to live signals.

## EXP-027 (2026-12-04): two strategies from the owner's old Antigravity bot, plan (written before the runs)
Trigger: owner asked which of the ~17 strategies in an earlier bot (built with Antigravity, folder on the
owner's PC, not in this repo) are usable. Review: 15 duplicate rules already tested or rejected here; two
are new and are tested here, re-written from the old `backend/strategy.py` with its look-ahead removed.
Rules are fixed below before any result is seen; each is run once, nothing tuned.
Data: owner's MT5 XAUUSD M5 (data/raw/XAUUSD/M5.parquet, last bar 2026-12-03). Costs: bar spread floored
at 0.08 on every fill, commission 0, no swap. Entry at the next M5 open; same-candle stop and target: stop
first; flat at 16:00 New York; at most one trade per trading day (17:00 New York boundary) per rule.
Simulator, metrics and windows: reused unchanged from EXP-025 (`research/exp025.py`).
Windows: development 2015-2020, validation 2021-2022, main (owner's) 2023+.
Pass (screening, rulebook): 2023+ PF > 1.3, positive in development AND validation, >= 200 trades over the
full history, and actual net R above the 95th percentile of a random-direction control (same entry bars
and stop distances, direction drawn at random, 2,000 draws). Two hypotheses: Bonferroni p 0.025.
Sell side is reported separately because the owner asked for sell signals.

- **A. 20-hour breakout ("Trend Rider", old XAUUSD_TREND_RIDER).** Hypothesis: a close beyond the last 20
  completed H1 bars' high/low, in the direction of the M5 trend, keeps going far enough to pay 2R, in both
  directions and at any hour. Rules: H1 bars built from M5 (UTC hours); channel = max high / min low of the
  20 H1 bars completed before the hour of the signal bar. On a closed M5 bar: BUY if close > channel high,
  EMA50 > EMA200, EMA50 > EMA50 five bars earlier, close > EMA50, body >= 50% of the bar range and range
  <= 2 x ATR14 (Wilder, M5). SELL is the mirror. Stop 2 x ATR14, target 4 x ATR14 (2R). Signals all day
  except 16:00-18:00 New York. Old code read the still-forming candle; here only closed bars are used.
- **B. Asian fake-out reversal (old GOLD_SMC_TREND / GOLD_SMC_DISPLACEMENT / ILM_XAU core).** Hypothesis:
  when London trades through the Asian range and closes back inside on the same M5 bar, price reverses.
  Rules: Asian range = high/low of M5 bars 00:00-06:55 London time (needs >= 60 of 84 bars); window =
  bars opening 07:00-15:55 London time (DST-correct; equals the old 00:00/07:00/16:00 UTC in winter).
  BUY if a closed M5 bar has low < Asian low and close > Asian low and close > EMA200 (M5); SELL mirror on
  the Asian high with close < EMA200. A bar sweeping both sides is skipped. Stop = sweep bar low - $3
  (BUY) / high + $3 (SELL), target 3R. The old RSI/MACD/Bollinger/H1-structure filters are dropped (too
  many knobs, and the related 30-minute sweep tests found nothing). Low prior: our sweep-reversal studies
  were negative, and this is the losing side of the live London breakout.
Both are scored as paper signals and as executable on $500 / 0.5% ($2.50 per trade, 0.01 lot = $1/$1).

## EXP-027 result (2026-12-04, run once per rule on MT5 XAUUSD M5 2015-01-02 to 2026-12-03 13:00 UTC; output in reports/exp027/)
Data check (data/quality.py): 836,514 bars; 200+ "missing" errors are the single bar at the daily broker
break (21:55 UTC), plus 151 range spikes (news bars) and 6 gaps, all as in earlier runs; nothing patched.

| rule | dev 2015-20 | validation 2021-22 | main 2023+ | full | random control 2023+ | $500 executable |
|---|---|---|---|---|---|---|
| A. 20-hour breakout | 1369 tr, PF 0.82, -0.125R, t -3.48 | 473 tr, PF 0.88 | 917 tr, PF 1.06, +0.041R, t 0.88, DD 56R | 2759 tr, PF 0.91, -170R | p 0.375 (no better than random) | 1469 of 2759 (median stop $2.34) |
| B. Asian fake-out | 491 tr, PF 0.79, -0.117R | 164 tr, PF 1.17 | 279 tr, PF 1.08, +0.047R, t 0.53 | 934 tr, PF 0.94, -29.5R | p 0.072 (above 0.025) | 0 (median stop $5.19) |

By side: A buys -67.7R, sells -102.7R (2023+: buys +68.7R, sells -31.3R). B buys +23.1R, sells -52.6R
(2023+: buys +33.4R, sells -20.2R). A by year: losing every year 2015-2023 except 2020; gains only 2024-26.
B by year: 2015 -17.6, 2016 -8.6, 2017 -27.8, 2018 +0.9, 2019 +6.2, 2020 -10.6, 2021 +15.4, 2022 -0.6,
2023 +3.8, 2024 -14.3, 2025 +17.5, 2026 +6.2.

Classification: A REJECTED (loses in development and validation, 2023+ PF 1.06 is no better than random
direction, sell side loses). B REJECTED (loses in development, 2023+ PF 1.08 fails the 1.3 screen and is
not significant, sell side loses). Neither goes to live signals. Again, the only gains in both are
2024-2026 BUY trades during the gold bull run.

## EXP-028 plan (2026-12-07, written before any code or run): buy the bounce off the Asian range low
Owner's question (07 Dec): the live London breakout setup had range 3,753.18-3,800.33 and H4 bullish
(buy stop above 3,801). Price fell to about 3,753 and bounced. "If price goes to 3,753 and pulls back,
it is support: can we buy there and target 3,801?"

**Hypothesis.** After the Asian range is complete, a rejection of the range low (price trades at or
through it, then an M5 candle closes back inside / bullish) marks support that holds often enough for a
long with a stop just under the rejection low to reach the range high (or 2R) with positive expectancy
after costs. The sell side is the mirror (rejection of the range high, target the range low). The prior
is LOW: EXP-027 B (same London-hours sweep-and-close-back rule, EMA200 filter, 3R target) was rejected,
and the 30-minute sweep studies of 2026-11-26 found nothing. New ingredients here: (1) the target is
the other side of the range, as the owner proposes, instead of a fixed 3R; (2) the H4 trend filter of the
live London signal instead of an M5 EMA200; (3) a "touch + bullish close" confirmation that does not
need a break of the low.

**Rules (fixed).**
- Asian range = high/low of M5 candles 20:00-01:00 New York (same as live London, needs >= 50 candles).
- Window: signal candles that close 01:05-12:00 New York, at most one BUY and one SELL per trading day
  (the first qualifying candle of each side). Entry = next M5 open (+ spread for buys). Flat 16:00 NY.
- Confirmation C1 "wick reclaim": BUY candle low < range low and close > range low. SELL mirror on the high.
- Confirmation C2 "touch + bullish close": BUY candle low <= range low + 10% of the range width, close >
  open and close > range low. SELL mirror. A candle that also qualifies on the other side is skipped.
- Stop: BUY = signal candle low - 0.02% of price (live London buffer); SELL = high + 0.02%. Never moved.
- Target T-range: the other side of the range (BUY: range high; SELL: range low). Target T-2R: fixed 2R.
  A signal whose entry is already beyond the target is skipped.
- Filter F0 none; F-H4: BUY only when the live H4 trend (EMA50, 10-bar slope >= 0.5 ATR, as engine) is
  bullish at 01:00 NY, SELL only when bearish. H4 candles are built from M5 in broker alignment
  (checked: identical to the MT5 H4 file where both exist).
- Costs: spread max(bar spread, $0.08), no commission, no swap (trades close the same day).
- 8 versions (C1/C2 x T-range/T-2R x F0/F-H4), each reported for buys and sells separately. The primary
  version, named in advance, is C1 + T-range + F-H4 BUY (the owner's idea on the owner's day).
- Windows: 2023+ main, full history 2015+ secondary, plus 2015-2020 and 2021-2022 and each year.
- Control for the primary version: placebo buys on the same days at a random candle of the same window
  with the same stop and target distances (200 draws); the real version must beat 95% of them.
- Pass (VALIDATED FOR PAPER needs all): 2023+ PF > 1.3, >= 200 trades or clearly flagged if fewer, not
  losing on 2015-2020, beats the placebo, and its neighbours (other confirmation, other target) agree in
  sign. Otherwise RESEARCH REQUIRED (positive but unproven) or REJECTED.
- $500 / 0.5%: executable when stop distance x $1 per $1 (0.01 lot) <= $2.50.

## EXP-028 result (2026-12-07, run once on MT5 XAUUSD M5 2015-01-02 to 2026-12-03 13:00 UTC; output in reports/exp028/)
Same data file as EXP-027 (quality report unchanged; nothing patched). Placebo: 200 draws, seed 28.

Primary version C1 + range-high target + H4 filter, BUY (owner's idea):

| window | trades | PF | R/trade | net R | max DD | win % | t |
|---|---|---|---|---|---|---|---|
| 2015-2020 | 307 | 0.65 | -0.279 | -85.8 | 90.1R | 19.5 | -3.03 |
| 2021-2022 | 105 | 1.02 | +0.014 | +1.4 | 12.0R | 21.9 | 0.07 |
| 2023+ (main) | 245 | 1.05 | +0.036 | +8.8 | 23.1R | 22.4 | 0.25 |
| full | 657 | 0.85 | -0.115 | -75.5 | 96.2R | 21.0 | -1.49 |

By year: 2015 -16.9, 2016 -28.3, 2017 -24.0, 2018 -10.4, 2019 +4.7, 2020 -11.0, 2021 +1.8, 2022 -0.4,
2023 +11.7, 2024 -0.2, 2025 +2.1, 2026 -4.8. Exits: 79% stop, 19% target, 2% flat. Median target 4.35R.
Placebo (random candle same day, same stop and target distance): 2023+ actual +8.8R vs placebo mean
-62.7R (p 0.02); full -75.5R vs -186.2R (p 0.00). The rejection candle times entries better than random,
but not well enough to pay the spread and the losses.
$500: median stop $2.49 (2023+), 125 of 245 executable; executable 2023+ +10.7R PF 1.11, full -65.6R.
Sells of the same version: 2023+ 148 tr PF 0.72 -35.6R; full PF 0.71 -127R.

All eight versions, 2023+ BUY / SELL PF (full BUY / SELL PF): C1 range all 0.89/1.01 (0.79/0.83);
C1 range H4 1.05/0.72 (0.85/0.71); C1 2R all 0.79/0.93 (0.73/0.74); C1 2R H4 0.93/0.82 (0.79/0.64);
C2 range all 0.99/0.82 (0.82/0.75); C2 range H4 0.99/0.82 (0.86/0.76); C2 2R all 0.97/0.92 (0.79/0.72);
C2 2R H4 1.09/0.96 (0.88/0.72). Every version loses on full history on both sides; none reaches PF 1.3
in any main window; 2015-2020 loses in all 16 version-sides.

Classification: REJECTED (fails PF > 1.3, loses in development, no neighbour is better, sells lose).
Nothing changes in live signals.

## EXP-028b plan (2026-12-07, written before the run): same bounce, fixed 10 / 20 pip target
Owner (07 Dec): "I don't need the target as the Asian high, I want to reach 10 to 20 pips."
Same entry, stop, window, filters and costs as EXP-028 (C1 / C2, with / without H4 trend, BUY and SELL
separately). Only the target changes: a fixed distance from the actual entry price.
- Pip reading P (primary): 1 pip = $0.10 (MT5 gold quotes 2 decimals; the usual retail convention and
  the one the owner used on 2026-11-26 with TP1 10 pips / TP2 20 pips): targets $1.00 and $2.00.
- Pip reading Q (secondary): 1 pip = $1.00: targets $10 and $20.
Primary version: C1 + H4 + BUY + $1 and $2. Pass rule as in EXP-028 (2023+ PF > 1.3, not losing in
2015-2020, both readings reported). R is still measured against the stop under the signal candle.

## EXP-028b result (2026-12-07, same data and run as EXP-028; output in reports/exp028/*pip*)
Primary C1 + H4 + BUY (2023+ / full):
- 10 pips = $1: 247 tr, win 63.6%, PF 0.70, -0.108R, -26.6R / 661 tr, win 53.4%, PF 0.63, -112.9R.
- 20 pips = $2: 247 tr, win 51.8%, PF 0.80, -0.096R, -23.7R / 661 tr, win 41.9%, PF 0.75, -95.8R.
Median stop $2.49 (2023+), so $1 needs about 72% wins to break even and $2 about 56%.
Sizable on $500 (125 of 247): $1 target PF 0.75, $2 target PF 0.78 since 2023.
Reading Q (10 pips = $10, 20 pips = $20): 2023+ PF 1.08 / 1.22 (+14.1R / +44.2R, t 0.42 / 0.97), full
PF 0.82 / 0.83, 2015-2020 PF 0.55 / 0.59: the same pattern as the range target (only the 2023+ gold
rally helps, not significant). All 32 version-sides lose over the full history; none passes.
Classification: REJECTED (both pip readings).

## EXP-028c plan (2026-12-07, written before the run): same bounce, thirds at 1R / 2R / 3R
Owner (07 Dec): "SL below the main candle that made the rejection at the Asian low; TP1 1R, TP2 2R,
TP3 3R." The stop is unchanged from EXP-028 (signal candle low - 0.02%; mirror for sells), and R is
the distance from the actual entry to that stop.
- Exit: close 1/3 at 1R, 1/3 at 2R, 1/3 at 3R; anything left closes at 16:00 NY.
- Variant S0 (primary, the owner's literal rule): the stop stays at the original level.
- Variant BE: after TP1 the stop moves to the entry price (like the live London exit).
- Same entry rules C1 / C2, with / without H4 trend, BUY / SELL separately, same costs and windows.
- Bar order is conservative: on each M5 bar the stop in force at the bar's start is checked first,
  then the targets (several targets can fill on one bar). Primary: C1 + H4 + BUY + S0.

## EXP-028c result (2026-12-07, same data; output in reports/exp028/*thirds*)
Primary C1 + H4 + BUY, thirds at 1R/2R/3R, stop kept (S0): 2023+ 247 tr, PF 0.93, -0.042R, -10.3R,
DD 16.4R, "win" (net R > 0) 32.4%; full 661 tr, PF 0.75, -104.8R; 2015-2020 PF 0.61. TP1 reached 44.9%
of 2023+ trades (TP2 30.8%, TP3 23.1%); 61% stop out before 1R. Losing in 10 of 12 years.
BE variant (stop to entry after TP1): 2023+ PF 0.84, -21.8R, win 45.3%; full PF 0.70, -117.0R.
Sizable on $500 (125 of 247 since 2023): S0 PF 0.89, BE PF 0.78. Sells: 2023+ PF 0.83 (S0) / 0.85 (BE).
Best of all 16 version-sides: C2 + H4 + BUY + S0, 2023+ PF 1.04 (+5.3R), full PF 0.84.
Classification: REJECTED.
