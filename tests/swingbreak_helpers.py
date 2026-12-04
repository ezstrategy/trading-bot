"""Synthetic data for swingbreak tests (shapes only; never used for reported results)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from quant_engine.swingbreak.bars import _slot_expected

# Monday 2024-03-04 00:00 UTC = Sunday 19:00 New York (market open)
START = pd.Timestamp("2024-03-04 00:00", tz="UTC")


def slots(n: int, start: pd.Timestamp = START) -> list[pd.Timestamp]:
    """The next ``n`` M30 open times inside normal market hours."""
    out, t = [], pd.Timestamp(start)
    while len(out) < n:
        if _slot_expected(t):
            out.append(t)
        t += pd.Timedelta(minutes=30)
    return out


def m5_from_m30(bars: list[tuple[float, float, float, float]], times: list[pd.Timestamp] | None = None,
                spread_points: int = 8) -> pd.DataFrame:
    """Six M5 candles per M30 candle whose aggregate is exactly (o, h, l, c)."""
    times = times or slots(len(bars))
    rows = []
    for t0, (o, h, l, c) in zip(times, bars):
        pts = [o, l, h, c] if c >= o else [o, h, l, c]
        line = np.interp(np.arange(7), [0, 2, 4, 6], pts)
        for j in range(6):
            a, b = line[j], line[j + 1]
            rows.append((t0 + pd.Timedelta(minutes=5 * j), a, max(a, b), min(a, b), b))
    df = pd.DataFrame(rows, columns=["time", "open", "high", "low", "close"])
    df["tick_volume"] = 100
    df["spread"] = spread_points
    df["real_volume"] = 0
    return df


def flat(n: int, px: float = 2000.0, half: float = 0.5) -> list[tuple[float, float, float, float]]:
    return [(px, px + half, px - half, px) for _ in range(n)]


def bar(o: float, c: float, half: float = 0.5) -> tuple[float, float, float, float]:
    return (o, max(o, c) + half, min(o, c) - half, c)


def peak_series(peak_at: int = 120, n: int = 160, base: float = 2000.0, peak: float = 2005.0):
    """Flat bars with one swing high of ``peak`` at index ``peak_at``."""
    b = flat(n, base)
    b[peak_at] = (base, peak, base - 0.5, base)
    return b


def random_walk(n: int, seed: int = 3, base: float = 2000.0, step: float = 1.5, drift: float = 0.05):
    r = np.random.default_rng(seed)
    out, px = [], base
    for _ in range(n):
        o = px
        c = o + r.normal(drift, step)
        h = max(o, c) + abs(r.normal(0.6, 0.3))
        l = min(o, c) - abs(r.normal(0.6, 0.3))
        out.append((o, h, l, c))
        px = c
    return out
