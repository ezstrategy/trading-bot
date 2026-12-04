# Live paper signals: three strategies in one engine (owner request 2026-12-01)

`python -m quant_engine run` (double-click `start_signals.bat`) now sends signals from three strategies to
the same Telegram chat. **Signals only**: nothing is ever placed, changed or closed at the broker.

| Strategy | Code | Settings | Research status (from the committed reports) |
|---|---|---|---|
| London breakout (Asian range, H4 trend) | `strategy/london.py` via `strategy.mode: london` | `strategy.yaml` | EXP-016 / EXP-020, exit EXP-026 E (owner 2026-12-04), RESEARCH REQUIRED |
| Previous-month high breakout (Strategy 3) | `breakout/pmh.py` via `live/addons.py` `PMHAddon` | `pmh_breakout.yaml` | EXP-022, RESEARCH REQUIRED |
| D1/H4 trend pullback (Strategy 4) | `trendpullback/rules.py` via `live/addons.py` `TrendPullbackAddon` | `trendpullback.yaml` | EXP-TP1, RESEARCH REQUIRED |

None of the three is validated; these are forward **paper** signals, which is the next test the rulebook asks for.
London breakout exit (owner choice 2026-12-04, EXP-026 variant E): TP1 at 1R closes half and moves the
stop to entry, the rest runs to TP2 at 3R; `london.partial_r: null` restores the single 3R target.
Since 2023 this earned +0.104R per trade vs +0.124R for the single target (win rate 54% vs 38.5%, longest
losing run 5 vs 12; `reports/exp026/report.md`). It is a reachability choice, not an improvement.

Not included: the 20-day channel (switched off inside the live wrapper), ORION and swingbreak (not approved).

## Choosing strategies
`config/engine.yaml`:

```yaml
live:
  extra_strategies: [pmh_breakout, trend_pullback]   # next to strategy.mode (london)
```

Remove a name to stop that strategy. Any other name is refused by the config check.

## How each one runs
- Every new closed M5 candle the engine runs the London rules, then each extra strategy. A failure in one
  strategy is logged (`addon_failed`) and never stops the others.
- **Same code as the backtests.** Strategy 3 runs `BreakoutService` (120 days of M5, stores to
  `data/breakout/signals.sqlite`, also shown on the Breakout page). Strategy 4 replays `trendpullback.scan`
  on about 3 years of M5 (the D1 EMA200 needs 3 x 200 completed days): seeded once from
  `data/raw/XAUUSD/M5.parquet` when present, then topped up from MT5 each candle (about 1 s).
- **Never late.** Strategy 3 is sent only within 2 h of its D1 close (its own rule); Strategy 4 only within
  `extra_max_signal_age_minutes` (30) of its H4 close. If the engine was off at that moment, the signal is
  not sent afterwards.
- Strategy 4 uses closed M5 candles only, so its message arrives about 5 minutes after the H4 close, with the
  reference entry (ask at the first M5 open after the H4 close) and the module's own skip rules (60 minutes,
  0.25R chase, stop touched).
- Follow-ups are replies to the signal: Strategy 3 entry known, target / stop / 5-session time exit;
  Strategy 4 breakeven at +1R, target / stop / breakeven / Friday 16:45 NY close / 30 H4 max hold.
- Every message starts with the strategy's name (🏷 line). The daily summary lists the strategy per signal.
- News alerts are sent only for London breakout signals (the D1 / H4 strategies hold through news by design).

## Account rules (docs/RISK_RULES.md)
One `OpenRiskBook` (`data/open_risk.json`) for all three: 0.5% per trade, at most 1% combined open risk.
A signal whose minimum lot would risk more than 0.5% is **UNSIZABLE**, one that would break the 1% limit is
**BLOCKED_OPEN_RISK**; both are still sent and followed, marked **PAPER ONLY**, with the strategy's own stop
(never tightened). On the $500 account practically every signal of all three strategies is paper only
(stops of $14-$90 per ounce vs $2.50 allowed for 0.01 lot). Costs: spread floor $0.08, commission 0,
**swap not included** (owner 2026-12-01).

## Dashboard
The Signals page lists every sent signal with its strategy and EXECUTABLE / PAPER, plus a per-strategy table
(sent, open, closed, paper, total R of closed paper trades).
