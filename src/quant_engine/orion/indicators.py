"""Indicator maths of the Orion strategy (pure functions, no look-ahead by construction).

Every value at row *i* uses rows ``<= i`` only.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def sma(values: pd.Series | np.ndarray, period: int) -> np.ndarray:
    """Simple moving average; NaN until ``period`` values exist."""
    s = pd.Series(np.asarray(values, dtype=float))
    return s.rolling(period, min_periods=period).mean().to_numpy()


def true_range(high: np.ndarray, low: np.ndarray, close: np.ndarray) -> np.ndarray:
    """``max(H-L, |H-Cprev|, |L-Cprev|)``; the first bar uses ``H-L``. ``Cprev`` is the previous
    EXISTING candle's close, so a gap between candles is part of the range (correct for risk)."""
    h, l, c = (np.asarray(x, dtype=float) for x in (high, low, close))
    tr = h - l
    if len(h) > 1:
        pc = c[:-1]
        tr[1:] = np.maximum.reduce([h[1:] - l[1:], np.abs(h[1:] - pc), np.abs(l[1:] - pc)])
    return tr


def wilder_atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int) -> np.ndarray:
    """Wilder ATR: first value = mean of the first ``period`` TRs, then
    ``ATR = (ATR_prev * (period - 1) + TR) / period``. NaN before ``period`` candles."""
    tr = true_range(high, low, close)
    out = np.full(len(tr), np.nan)
    if len(tr) < period:
        return out
    out[period - 1] = tr[:period].mean()
    for i in range(period, len(tr)):
        out[i] = (out[i - 1] * (period - 1) + tr[i]) / period
    return out


def atr_percentile(atr: np.ndarray, times: pd.DatetimeIndex, lookback: pd.Timedelta) -> np.ndarray:
    """Percentile rank (0-100) of each ATR among the ATRs of strictly earlier candles within
    ``lookback``. NaN when there is no earlier value."""
    a = np.asarray(atr, dtype=float)
    t = pd.DatetimeIndex(times).asi8
    lb = lookback.value
    out = np.full(len(a), np.nan)
    start = 0
    for i in range(len(a)):
        while start < i and t[start] < t[i] - lb:
            start += 1
        prev = a[start:i]
        prev = prev[~np.isnan(prev)]
        if len(prev) and not np.isnan(a[i]):
            out[i] = 100.0 * (prev < a[i]).sum() / len(prev)
    return out
