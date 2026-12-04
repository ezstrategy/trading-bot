# Account risk rules (owner decisions, 2026-11-30)

These apply to **every** strategy's signals (London breakout, ORION, swingbreak, previous-month
breakout, D1/H4 pullback). Code: `src/quant_engine/live/risk.py`. Settings: `config/engine.yaml` → `risk`.
Signals only: nothing places, changes or closes orders.

| Parameter | Value | Setting |
|---|---|---|
| Account | $500 (used when MT5 reports no balance) | `live.balance_fallback: 500` |
| Leverage | 1:500 | `risk.leverage: 500` |
| Risk per trade | 0.5% of equity ($2.50 on $500), at the strategy's own stop, spread + slippage + commission included | `risk.per_trade_pct: 0.5` |
| Max combined open risk | 1% ($5 on $500), all strategies together, never exceeded | `risk.max_open_risk_pct: 1.0` |
| Open-risk ledger | one JSON file shared by every engine | `risk.open_risk_file: data/open_risk.json` |
| Minimum lot / step | broker's (0.01 / 0.01 for XAUUSD) | from MT5 symbol info |

## Decision per signal (`size_signal`)
1. Loss per lot = (|entry − stop| + costs per oz) × contract size + commission. The stop is the
   strategy's own (e.g. the opposite Asian-range boundary, the 1.5 × H4 ATR stop) and is **never
   tightened or moved** to fit the account.
2. If the minimum lot would risk more than 0.5% → **UNSIZABLE**: the signal is still sent and followed,
   marked **PAPER ONLY**, and adds no open risk.
3. Otherwise the allowed risk is min(0.5%, 1% − open risk). Lots are rounded **down** to the step at the
   same stop. If even the minimum lot does not fit the room left → **BLOCKED_OPEN_RISK**, also a paper
   signal.
4. EXECUTABLE signals are added to the open-risk ledger when sent and removed when closed (a strategy may
   set a position's risk to 0 once its stop is at entry).

## Reporting
Paper performance (every signal, in R) and executable-account performance (only EXECUTABLE signals, real
lots, compounding) are always reported separately. London breakout: `python -m quant_engine lb-account
--trades <costed trade csv>`.

## London breakout (owner: reduce from 2% to 0.5% or disable)
Reduced to 0.5% through the shared setting above; it uses the same ledger, so it respects the 1% combined
limit. Its natural stop (median about $14 since 2023) means 0.01 lot risks about 2.8% of $500, so on a
$500 account almost every London signal is UNSIZABLE and runs as a paper signal (see the
experiment log, 2026-11-30 entry).

How the live London mode applies it (`live/engine.py`, `SignalEngine._london`, 2026-12-01):
- At the 01:00 New York setup each side (buy stop / sell stop) is sized with `size_signal` at its own
  stop (the other side of the Asian range). The setup is always sent: EXECUTABLE sides show the lots,
  UNSIZABLE / BLOCKED sides are marked **PAPER ONLY** (whole message prefixed when no side is tradable).
- Open risk: one cancels the other, so only one side can fill. The larger EXECUTABLE side is added to the
  ledger at the setup (GUESS: a pending stop order counts as open risk, since it can fill unattended),
  replaced by the filled side's risk when it triggers (removed if the filled side is paper), and removed
  when the day ends (target, stop, breakeven, 16:00 NY close, cancelled). Risk is kept until the close
  even after the stop moves to breakeven (conservative).
- Paper sides are followed to the end like executable ones, so the paper record is complete.

## For the other strategy modules
```python
from quant_engine.live.risk import OpenRiskBook, size_signal
book = OpenRiskBook(cfg.engine.risk.open_risk_file)
d = size_signal(equity, entry, stop, per_trade_pct=r.per_trade_pct, max_open_risk_pct=r.max_open_risk_pct,
                open_risk_money=book.total(), contract_size=..., volume_min=..., volume_step=...,
                cost_per_unit=..., commission_per_lot=...)
if d.executable: book.add("orion", key, d.risk_money)   # ... book.close("orion", key) when it ends
else: send as PAPER ONLY with d.note (status d.status)
```
Backtests: `research.lb_natural.account_run(trades, balance, per_trade_pct, max_open_risk_pct)` gives the
paper vs executable split for any costed trade list (columns entry_time, exit_time, entry, stop, risk, r,
cost_r); for several strategies, concatenate their trades so overlaps count against the 1% limit.

## Sizing balance (2026-12-04)
Every live signal (London breakout, previous-month high, trend pullback) is sized from `engine.yaml`
`live.sizing_balance` (500 = the owner's account), not from the balance of the MT5 account connected for data
(that was a demo account, which made signals look tradable). `sizing_balance: null` goes back to the MT5 balance.
