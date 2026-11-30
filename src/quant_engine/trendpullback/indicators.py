"""Indicators for the trend-pullback module. All are causal: value *i* uses candles <= *i*.

EMA definition (spec section 1):
    alpha = 2 / (n + 1); seed = simple mean of the first n closes (placed on candle n-1);
    EMA[k] = alpha * close[k] + (1 - alpha) * EMA[k-1].
Values before the seed are NaN. ``usable`` masks apply the warm-up rule (3 x n candles).
ATR, ADX and RSI use Wilder smoothing.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def ema(close: pd.Series, n: int) -> pd.Series:
    """SMA-seeded exponential moving average of ``close`` (see module docstring)."""
    x = close.to_numpy(dtype="float64")
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        a = 2.0 / (n + 1.0)
        out[n - 1] = x[:n].mean()
        for k in range(n, len(x)):
            out[k] = a * x[k] + (1.0 - a) * out[k - 1]
    return pd.Series(out, index=close.index, name=f"ema{n}")


def usable(length: int, n: int, warmup_multiple: float) -> np.ndarray:
    """Boolean mask: True from the candle where ``warmup_multiple * n`` candles exist."""
    first = int(np.ceil(warmup_multiple * n)) - 1
    m = np.zeros(length, dtype=bool)
    m[first:] = True
    return m


def true_range(bars: pd.DataFrame) -> np.ndarray:
    """max(H-L, |H-prev C|, |L-prev C|); the first candle uses H-L."""
    h = bars["high"].to_numpy(float)
    l = bars["low"].to_numpy(float)
    c = bars["close"].to_numpy(float)
    pc = np.concatenate([[np.nan], c[:-1]])
    tr = np.nanmax(np.vstack([h - l, np.abs(h - pc), np.abs(l - pc)]), axis=0)
    return tr


def _wilder(values: np.ndarray, n: int, start: int = 0) -> np.ndarray:
    """Wilder smoothing: first value = mean of n inputs, then (prev*(n-1)+x)/n."""
    out = np.full(len(values), np.nan)
    if len(values) - start >= n:
        out[start + n - 1] = values[start:start + n].mean()
        for i in range(start + n, len(values)):
            out[i] = (out[i - 1] * (n - 1) + values[i]) / n
    return out


def atr(bars: pd.DataFrame, n: int = 14) -> pd.Series:
    """Wilder ATR."""
    return pd.Series(_wilder(true_range(bars), n), index=bars.index, name=f"atr{n}")


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """Wilder RSI (0-100). First value at candle n."""
    x = close.to_numpy(float)
    d = np.diff(x, prepend=np.nan)
    up = np.where(d > 0, d, 0.0)
    dn = np.where(d < 0, -d, 0.0)
    au = _wilder(up, n, start=1)
    ad = _wilder(dn, n, start=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = au / ad
        out = np.where(ad == 0, np.where(au == 0, 50.0, 100.0), 100.0 - 100.0 / (1.0 + rs))
    out[np.isnan(au)] = np.nan
    return pd.Series(out, index=close.index, name=f"rsi{n}")


def adx(bars: pd.DataFrame, n: int = 14) -> pd.Series:
    """Wilder ADX (0-100)."""
    h = bars["high"].to_numpy(float)
    l = bars["low"].to_numpy(float)
    upm = np.diff(h, prepend=np.nan)
    dnm = -np.diff(l, prepend=np.nan)
    pdm = np.where((upm > dnm) & (upm > 0), upm, 0.0)
    ndm = np.where((dnm > upm) & (dnm > 0), dnm, 0.0)
    tr = true_range(bars)
    atr_s = _wilder(tr, n, start=1)
    pdi_s = _wilder(pdm, n, start=1)
    ndi_s = _wilder(ndm, n, start=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        pdi = 100 * pdi_s / atr_s
        ndi = 100 * ndi_s / atr_s
        dx = np.where((pdi + ndi) == 0, 0.0, 100 * np.abs(pdi - ndi) / (pdi + ndi))
    dx[np.isnan(atr_s)] = np.nan
    first = n  # first DX index
    out = _wilder(np.nan_to_num(dx), n, start=first) if len(dx) > first else np.full(len(dx), np.nan)
    return pd.Series(out, index=bars.index, name=f"adx{n}")


def trailing_percentile(values: pd.Series, lookback: int) -> pd.Series:
    """Percentile rank (0-100) of each value among the ``lookback`` values strictly before it."""
    x = values.to_numpy(float)
    out = np.full(len(x), np.nan)
    for i in range(lookback, len(x)):
        window = x[i - lookback:i]
        window = window[~np.isnan(window)]
        if len(window) and not np.isnan(x[i]):
            out[i] = 100.0 * (window < x[i]).sum() / len(window)
    return pd.Series(out, index=values.index)
