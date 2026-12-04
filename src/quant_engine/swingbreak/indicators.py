"""Indicators on completed candles (Wilder ATR and RSI, SMA, ATR percentile). Pure numpy.

Every value at index ``i`` uses only candles ``0..i``: nothing here looks forward.
"""
from __future__ import annotations

import numpy as np


def wilder_atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 14) -> np.ndarray:
    """Wilder ATR. ``TR = max(H-L, |H-Cprev|, |L-Cprev|)`` with Cprev = previous existing close
    (the first candle uses H-L); first ATR = mean of the first ``period`` TR at index period-1,
    then ``ATR = (ATR_prev * (period-1) + TR) / period``. NaN before that."""
    n = len(high)
    out = np.full(n, np.nan)
    if n < period:
        return out
    prev = np.r_[np.nan, close[:-1]]
    tr = np.where(np.isnan(prev), high - low,
                  np.maximum.reduce([high - low, np.abs(high - prev), np.abs(low - prev)]))
    a = float(tr[:period].mean())
    out[period - 1] = a
    for i in range(period, n):
        a = (a * (period - 1) + tr[i]) / period
        out[i] = a
    return out


def wilder_rsi(close: np.ndarray, period: int = 14) -> np.ndarray:
    """Wilder RSI on closes (NaN for the first ``period`` values)."""
    n = len(close)
    out = np.full(n, np.nan)
    if n <= period:
        return out
    d = np.diff(close)
    up, dn = np.clip(d, 0, None), np.clip(-d, 0, None)
    au, ad = up[:period].mean(), dn[:period].mean()

    def _rsi(u: float, v: float) -> float:
        return 100.0 if v == 0 else 100 - 100 / (1 + u / v)
    out[period] = _rsi(au, ad)
    for i in range(period + 1, n):
        au = (au * (period - 1) + up[i - 1]) / period
        ad = (ad * (period - 1) + dn[i - 1]) / period
        out[i] = _rsi(au, ad)
    return out


def sma(values: np.ndarray, period: int) -> np.ndarray:
    """Simple moving average ending at each index (NaN before ``period`` values)."""
    v = np.asarray(values, float)
    out = np.full(len(v), np.nan)
    if len(v) >= period:
        c = np.cumsum(np.r_[0.0, v])
        out[period - 1:] = (c[period:] - c[:-period]) / period
    return out


def atr_percentile(atr: np.ndarray, i: int, lookback_bars: int) -> float:
    """Percentile rank (0-100) of ``atr[i]`` among the ``lookback_bars`` STRICTLY EARLIER values
    (NaN when fewer than half of them exist)."""
    lo = max(0, i - lookback_bars)
    hist = atr[lo:i]
    hist = hist[np.isfinite(hist)]
    if len(hist) < lookback_bars // 2 or not np.isfinite(atr[i]):
        return float("nan")
    return float(100.0 * (hist < atr[i]).sum() / len(hist))
