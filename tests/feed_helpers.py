"""A fake REST feed: deterministic closed M5 candles for any range (no network)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from quant_engine.breakout.service import market_expected_open
from quant_engine.data.schema import BAR_COLUMNS, empty_bars

M5 = pd.Timedelta(minutes=5)


class FakeFeed:
    """Candles every 5 minutes while gold trades; ``delay`` holds back the newest candles (a late feed)."""

    name = "fake"

    def __init__(self, delay: pd.Timedelta = pd.Timedelta(0), fail: bool = False) -> None:
        self.delay, self.fail = delay, fail
        self.calls: list[tuple[pd.Timestamp, pd.Timestamp]] = []

    def fetch_chunk(self, start, end, now):
        from quant_engine.feeds.http import FeedError
        self.calls.append((start, end))
        if self.fail:
            raise FeedError("HTTP 401: bad token")
        last_ok = now - self.delay
        t = pd.date_range(pd.Timestamp(start).ceil("5min"), end, freq="5min", inclusive="left")
        t = t[(t + M5 <= last_ok)]
        t = pd.DatetimeIndex([x for x in t if market_expected_open(x)])
        if len(t) == 0:
            return empty_bars()
        i = (t.asi8 // 300_000_000_000).astype("float64")
        mid = 2000 + 20 * np.sin(i / 500.0) + 3 * np.sin(i / 37.0)
        df = pd.DataFrame({"time": t, "open": mid, "high": mid + 1.2, "low": mid - 1.1, "close": mid + 0.3,
                           "tick_volume": 10.0, "spread": 8.0, "real_volume": 0.0})
        return df[BAR_COLUMNS]
