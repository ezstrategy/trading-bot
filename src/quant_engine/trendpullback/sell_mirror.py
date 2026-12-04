"""SELL-side research mirror of the trend-pullback rules (EXP-TP2; research only, not live).

Hypothesis (EXP-TP2): in a D1 downtrend (EMA50 < EMA200), an H4 candle that rallies up to
EMA20 and closes below the previous H4 low marks the end of the rally, so SELLs there beat
random SELLs in the same downtrend.

How: the BUY rules are applied unchanged to a price-reflected copy of the M5 data, so the
SELL rules are an exact mirror and no rule code is duplicated. The reflection is built on
the **ask** so that costs come out right for a short:

    open' = -(open + s)   high' = -(low + s)   low' = -(high + s)   close' = -(close + s)

where ``s`` is the bar spread floored at ``costs.min_spread`` (the same floor the rules use).
The BUY logic enters at ``open' + s`` = ``-open`` (a SELL at the real **bid**) and exits on
the reflected bid, which is ``-(real ask)`` (a SELL is closed at the real **ask**). Stops,
targets, break-even, max hold and the Friday close all mirror one to one; R multiples and
risk money are unchanged. Every decision still uses only candles closed by then.

GUESS / caveat: the EMAs, ATR and touch test are computed on ask prices instead of bid
(a constant ~0.1-0.3 shift at ~$2,000+; ATR is unaffected by a constant shift).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import TrendPullbackConfig


def mirror_m5(m5: pd.DataFrame, cfg: TrendPullbackConfig) -> pd.DataFrame:
    """Return the price-reflected (ask-based) copy of bid M5 bars used for the SELL mirror."""
    out = m5.copy()
    s = np.maximum(m5["spread"].to_numpy(float) * cfg.costs.point, cfg.costs.min_spread)
    out["open"] = -(m5["open"].to_numpy(float) + s)
    out["close"] = -(m5["close"].to_numpy(float) + s)
    out["high"] = -(m5["low"].to_numpy(float) + s)
    out["low"] = -(m5["high"].to_numpy(float) + s)
    return out


PRICE_COLS = ("entry", "stop", "tp", "exit_price")


def unmirror_trades(tt: pd.DataFrame) -> pd.DataFrame:
    """Map a trade table from the mirror back to real SELL prices (entry at bid, exit at ask)."""
    tt = tt.copy()
    for c in PRICE_COLS:
        if c in tt:
            tt[c] = -tt[c]
    tt.insert(0, "direction", "SELL")
    return tt


def run_sell_backtest(m5: pd.DataFrame, cfg: TrendPullbackConfig, random_runs: int = 20) -> dict:
    """Baseline SELL backtest: the BUY report on the mirror, prices mapped back to real SELLs.

    The random benchmark becomes random SELLs at H4 closes while D1 is in a downtrend
    (bullish on the mirror), with the same stop / target / management.
    The buy-and-hold block is replaced with the real gold change over each period.
    """
    from .backtest import PERIODS, buy_and_hold, run_backtest

    m5 = m5.sort_values("time").reset_index(drop=True)
    rep = run_backtest(mirror_m5(m5, cfg), cfg, random_runs=random_runs)
    rep["trades"] = unmirror_trades(rep["trades"])
    for name, (a, b) in PERIODS.items():
        p = rep["periods"].get(name)
        if p is not None:
            p.pop("buy_and_hold", None)
            p["gold_change"] = buy_and_hold(m5, a, b)
    rep["direction"] = "SELL (mirror of BUY rules)"
    return rep
