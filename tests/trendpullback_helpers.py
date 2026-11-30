"""Hand-built XAUUSD-like data for the trend-pullback tests (no MT5, no real prices).

Candles are described at H4 level and expanded into M5 bars that reproduce each H4's
exact open/high/low/close, on the real trading calendar (17:00 NY day, 17:00-18:00 NY
break, weekends closed). Small EMA periods keep the warm-up short; the rule logic is
identical to the production periods.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from quant_engine.trendpullback.config import load_trendpullback_config
from quant_engine.trendpullback.indicators import ema

NY = "America/New_York"

SMALL = {
    "ema": {"d1_fast": 2, "d1_slow": 3, "h4_fast": 5, "h4_slow": 10, "warmup_multiple": 1},
    "risk": {"atr_period": 3},
    "filters": {"atr_volatility": {"lookback_bars": 10}},
}


def cfg_small(**overrides):
    """Config with short EMAs, merged with ``overrides`` (nested dicts)."""
    from quant_engine.trendpullback.config import _deep_merge
    return load_trendpullback_config(overrides=_deep_merge(SMALL, overrides))


def slot_opens(first_trading_day: str, n: int) -> list[pd.Timestamp]:
    """UTC open times of ``n`` consecutive H4 slots starting at slot 0 of a trading day."""
    out: list[pd.Timestamp] = []
    day = pd.Timestamp(first_trading_day)
    while len(out) < n:
        if day.dayofweek < 5:
            for s in range(6):
                local = (day - pd.Timedelta(days=1) + pd.Timedelta(hours=17 + 4 * s)).tz_localize(NY)
                out.append(local.tz_convert("UTC"))
                if len(out) == n:
                    break
        day += pd.Timedelta(days=1)
    return out


def m5_for_h4(open_time: pd.Timestamp, o: float, h: float, l: float, c: float,
              spread_points: float = 8.0) -> pd.DataFrame:
    """M5 bars inside one H4 (skipping the 17:00 NY hour) reproducing its exact OHLC."""
    times = [open_time + pd.Timedelta(minutes=5 * i) for i in range(48)]
    times = [t for t in times if t.tz_convert(NY).hour != 17]
    n = len(times)
    a, b = n // 3, 2 * n // 3
    path = np.concatenate([np.linspace(o, l, a + 1)[1:], np.linspace(l, h, b - a + 1)[1:],
                           np.linspace(h, c, n - b + 1)[1:]])
    opens = np.concatenate([[o], path[:-1]])
    return pd.DataFrame({"time": times, "open": opens, "high": np.maximum(opens, path),
                         "low": np.minimum(opens, path), "close": path, "tick_volume": 1.0,
                         "spread": spread_points, "real_volume": 0.0})


class Builder:
    """Accumulates H4 candles on consecutive trading slots and renders M5."""

    def __init__(self, first_trading_day: str = "2026-01-05", price: float = 2000.0, slots: int = 400):
        self.opens = slot_opens(first_trading_day, slots)
        self.candles: list[tuple[float, float, float, float]] = []
        self.spreads: list[float] = []
        self.price = price

    @property
    def closes(self) -> list[float]:
        return [c[3] for c in self.candles]

    def add(self, o: float, h: float, l: float, c: float, spread: float = 8.0) -> int:
        self.candles.append((o, h, l, c))
        self.spreads.append(spread)
        return len(self.candles) - 1

    def trend(self, n: int, step: float = 5.0, wick: float = 0.5) -> None:
        """Steady rise; lows stay well above a 5-period EMA (no touches)."""
        for _ in range(n):
            o = self.closes[-1] if self.candles else self.price
            c = o + step
            self.add(o, c + wick, o - wick, c)

    def fast_ema_with(self, close: float, period: int = 5) -> float:
        return float(ema(pd.Series(self.closes + [close]), period).iloc[-1])

    def dip(self, n: int = 2, step: float = 2.5, wick: float = 0.5) -> None:
        """Falling candles whose lows stay above the EMA (a pullback that has not touched yet)."""
        for _ in range(n):
            o = self.closes[-1]
            c = o - step
            e = self.fast_ema_with(c)
            assert c - wick > e, "dip too deep for the test fixture"
            self.add(o, o + wick, c - wick, c)

    def away(self, n: int = 3, step: float = 5.0, wick: float = 0.5) -> None:
        """Rising candles whose lows stay above the EMA (re-arms a pullback episode).

        If the previous close is too near the EMA the candle gaps up, so its low is clear.
        """
        for _ in range(n):
            o = self.closes[-1]
            for _ in range(20):
                e = self.fast_ema_with(o + step)
                if o - wick > e:
                    break
                o = e + wick + 0.5
            self.add(o, o + step + wick, o - wick, o + step)

    def signal_candle(self, period: int = 5, close_above: float = 1.0, touch_gap: float = 0.05,
                      spread: float = 8.0) -> int:
        """A candle whose low touches EMA(fast) and that closes above the previous high."""
        prev_high = self.candles[-1][1]
        c = prev_high + close_above
        e = self.fast_ema_with(c, period)
        o = self.closes[-1]
        l = min(e - touch_gap, o)
        return self.add(o, c + 0.5, l, c, spread)

    def time_of(self, i: int) -> pd.Timestamp:
        return self.opens[i]

    def close_time_of(self, i: int) -> pd.Timestamp:
        return self.opens[i] + pd.Timedelta(hours=4)

    def m5(self, tail_candles: int = 2, tail_price: float | None = None,
           tail_spread: float = 8.0) -> pd.DataFrame:
        """All M5 bars, plus ``tail_candles`` flat candles after the last one (entry bars)."""
        frames = [m5_for_h4(self.opens[i], *cd, spread_points=self.spreads[i])
                  for i, cd in enumerate(self.candles)]
        last = self.closes[-1] if tail_price is None else tail_price
        for j in range(tail_candles):
            i = len(self.candles) + j
            frames.append(m5_for_h4(self.opens[i], last, last + 0.05, last - 0.05, last,
                                    spread_points=tail_spread))
        return pd.concat(frames, ignore_index=True)
