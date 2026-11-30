"""Synthetic M5 data for Orion tests (shapes only; never used for any reported result)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from quant_engine.orion.config import ExitConfig, OrionConfig, TrendConfig

from .breakout_helpers import session_times

N = 276            # M5 candles in one 18:00-17:00 NY trading day
WICK = 1.0


def cfg(**over) -> OrionConfig:
    """Small SMA / ATR periods so tests need only a few days of data."""
    base = OrionConfig(trend=TrendConfig(sma_period=5), exit=ExitConfig(atr_period=3, atr_warmup_bars=3))
    data = base.model_dump()
    for k, v in over.items():
        sect, _, key = k.partition("__")
        if key:
            sub, _, key2 = key.partition("__")
            if key2:
                data[sect][sub][key2] = v
            else:
                data[sect][key] = v
        else:
            data[sect] = v
    return OrionConfig(**data)


def days(start: str, n: int) -> list[pd.Timestamp]:
    return list(pd.bdate_range(start, periods=n))


def trend_closes(n_days: int, p0: float, step: float) -> list[np.ndarray]:
    """Each day moves linearly by ``step`` (a steady trend)."""
    out, p = [], p0
    for _ in range(n_days):
        out.append(np.linspace(p, p + step, N + 1)[1:])
        p += step
    return out


def bars(day_list: list[pd.Timestamp], closes: list[np.ndarray], spread: int = 10, wick: float = WICK,
         first_open: float | None = None) -> pd.DataFrame:
    """M5 candles: open = previous close (or ``first_open`` / the day's first close), high/low =
    body +/- ``wick``. ``spread`` in MT5 points (x 0.01 = price)."""
    rows = []
    prev = first_open if first_open is not None else float(closes[0][0])
    for d, cs in zip(day_list, closes):
        t = session_times(d)
        assert len(t) == len(cs) == N, (len(t), len(cs))
        for ti, c in zip(t, cs):
            o = prev
            rows.append((ti, o, max(o, c) + wick, min(o, c) - wick, float(c)))
            prev = float(c)
    df = pd.DataFrame(rows, columns=["time", "open", "high", "low", "close"])
    df["tick_volume"] = 100
    df["spread"] = spread
    df["real_volume"] = 0
    return df


def scenario(direction: str = "BUY", n_hist: int = 8, breakout_bar: int = 120, beyond: float = 3.0,
             start: str = "2024-03-04", step: float = 6.0, gap: float | None = None,
             after: float | None = None) -> tuple[pd.DataFrame, list[pd.Timestamp], dict]:
    """``n_hist`` trending days, then a test day that stays inside the previous range until M5 index
    ``breakout_bar`` and then jumps ``beyond`` past the previous day's high (BUY) / low (SELL) and
    stays there. ``gap`` opens the test day that far beyond the level instead."""
    sgn = 1 if direction == "BUY" else -1
    dl = days(start, n_hist + 1)
    hist = trend_closes(n_hist, 2000.0, sgn * step)
    last = hist[-1]
    pdh, pdl = float(last.max()) + WICK, float(last.min()) - WICK
    level = pdh if direction == "BUY" else pdl
    inside = float(last[-1]) - sgn * 2.0          # just inside the range
    test = np.full(N, inside)
    if gap is not None:
        test[:] = level + sgn * gap
    else:
        test[breakout_bar:] = level + sgn * beyond if after is None else after
        test[breakout_bar] = level + sgn * beyond
    m5 = bars(dl, hist + [test])
    if gap is not None:                         # the day's first candle OPENS beyond the level
        i = int(np.flatnonzero(m5["time"] == session_times(dl[-1])[0])[0])
        m5.loc[i, "open"] = m5.loc[i, "close"]
        m5.loc[i, "high"] = m5.loc[i, "close"] + WICK
        m5.loc[i, "low"] = m5.loc[i, "close"] - WICK
    return m5, dl, {"pdh": pdh, "pdl": pdl, "level": level, "test_day": dl[-1]}


def m15_close_of_bar(day: pd.Timestamp, bar: int) -> pd.Timestamp:
    """Close time of the M15 candle containing M5 index ``bar`` of trading day ``day``."""
    t = session_times(day)
    return t[(bar // 3) * 3] + pd.Timedelta(minutes=15)


def day_signals(res, day: pd.Timestamp):
    return [s for s in res.signals if s.day == str(day.date())]


def day_rejections(res, day: pd.Timestamp, code: str | None = None):
    return [r for r in res.rejections if r.day == str(day.date()) and (code is None or r.code == code)]
