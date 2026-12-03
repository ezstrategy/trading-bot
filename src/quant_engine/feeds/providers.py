"""REST price feeds for XAUUSD M5 candles: OANDA v20 (demo/practice) and Twelve Data.

Both return closed M5 candles in the engine's bar layout (:data:`data.schema.BAR_COLUMNS`) with
``time`` = candle OPEN time in UTC (tz-aware), exactly like :class:`data.collector.MarketDataCollector`.
Neither feed is the owner's broker, so prices differ slightly from MT5 (see docs/CLOUD_DEPLOY.md).

SIGNALS ONLY: providers only read candles through :func:`feeds.http.safe_get` (GET, candle paths only).
"""
from __future__ import annotations

import os
import time
import urllib.parse
from collections import deque
from typing import Callable, Protocol

import numpy as np
import pandas as pd

from ..data.schema import BAR_COLUMNS, empty_bars
from ..logging_setup import get_logger
from .config import FeedConfig
from .http import FeedError, Getter, safe_get

log = get_logger(__name__)

M5 = pd.Timedelta(minutes=5)


class CandleFeed(Protocol):
    name: str

    def fetch_chunk(self, start: pd.Timestamp, end: pd.Timestamp, now: pd.Timestamp) -> pd.DataFrame:
        """Closed M5 candles with UTC open time in ``[start, end)`` (at most ~5000 candles)."""


def _frame(times: pd.DatetimeIndex, o, h, l, c, vol, spread) -> pd.DataFrame:
    df = pd.DataFrame({"time": times, "open": o, "high": h, "low": l, "close": c,
                       "tick_volume": vol, "spread": spread, "real_volume": 0.0})
    for col in BAR_COLUMNS[1:]:
        df[col] = df[col].astype("float64")
    return df[BAR_COLUMNS]


def _cut(df: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp, now: pd.Timestamp) -> pd.DataFrame:
    """Keep ``[start, end)`` candles that have closed by ``now``, sorted and unique."""
    if df.empty:
        return empty_bars()
    df = df[(df["time"] >= start) & (df["time"] < end) & (df["time"] + M5 <= now)]
    return df.drop_duplicates("time", keep="last").sort_values("time").reset_index(drop=True)


# =========================================================================== OANDA
class OandaFeed:
    """OANDA v20 ``GET /v3/instruments/XAU_USD/candles`` (M5, bid + ask). Needs ``OANDA_API_TOKEN``.

    Only candles OANDA marks ``complete`` are used. ``price: bid`` gives bid OHLC like an MT5 chart;
    the spread column is the ask-bid close spread in points (or the owner's broker spread, see
    ``spread_mode``).
    """

    name = "oanda"
    BASE = {"practice": "https://api-fxpractice.oanda.com", "live": "https://api-fxtrade.oanda.com"}

    def __init__(self, token: str, cfg: FeedConfig, *, get: Getter | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        if not token:
            raise FeedError("OANDA_API_TOKEN is not set")
        self._token, self.cfg, self._get, self._sleep = token, cfg, get, sleep
        env = os.getenv("OANDA_ENV", "").strip().lower() or cfg.oanda.environment
        if env not in self.BASE:
            raise FeedError(f"OANDA_ENV must be practice or live, not {env!r}")
        self.base = self.BASE[env]

    @classmethod
    def from_env(cls, cfg: FeedConfig, **kw) -> "OandaFeed":
        return cls(os.getenv("OANDA_API_TOKEN", "").strip(), cfg, **kw)

    def fetch_chunk(self, start: pd.Timestamp, end: pd.Timestamp, now: pd.Timestamp) -> pd.DataFrame:
        to = min(end, now - pd.Timedelta(seconds=1))         # OANDA refuses a `to` in the future
        if to <= start:
            return empty_bars()
        price = "BA" if self.cfg.oanda.price == "bid" else "MBA"
        q = urllib.parse.urlencode({"granularity": "M5", "price": price,
                                    "from": f"{start.timestamp():.0f}", "to": f"{to.timestamp():.0f}"})
        url = f"{self.base}/v3/instruments/{self.cfg.oanda.instrument}/candles?{q}"
        doc = safe_get(url, {"Authorization": f"Bearer {self._token}", "Accept-Datetime-Format": "UNIX",
                             "Accept": "application/json"}, get=self._get, retries=self.cfg.max_retries,
                       backoff=self.cfg.retry_backoff_seconds, timeout=self.cfg.request_timeout_seconds,
                       sleep=self._sleep)
        return _cut(self.parse(doc), start, end, now)

    def parse(self, doc: dict) -> pd.DataFrame:
        """OANDA candles JSON -> bar frame (complete candles only)."""
        rows = [c for c in doc.get("candles", []) if c.get("complete")]
        if not rows:
            return empty_bars()
        key = "bid" if self.cfg.oanda.price == "bid" else "mid"
        times = pd.to_datetime(np.array([float(c["time"]) for c in rows]).round(), unit="s", utc=True)
        px = {k: np.array([float(c[key][k]) for c in rows]) for k in "ohlc"}
        pt = self.cfg.symbol.point
        if self.cfg.spread_mode == "feed" and all("ask" in c and "bid" in c for c in rows):
            spread = np.round(np.array([float(c["ask"]["c"]) - float(c["bid"]["c"]) for c in rows]) / pt)
        else:
            spread = np.full(len(rows), self.cfg.broker_spread_points)
        vol = np.array([float(c.get("volume", 0)) for c in rows])
        return _frame(times, px["o"], px["h"], px["l"], px["c"], vol, spread)


# ====================================================================== Twelve Data
class TwelveDataFeed:
    """Twelve Data ``GET /time_series`` (XAU/USD, 5min, timezone=UTC). Needs ``TWELVEDATA_API_KEY``.

    The free plan allows 8 requests a minute and 800 a day; requests are spaced to stay under the
    per-minute limit. Twelve Data has no bid/ask spread, so the spread column is the broker spread.
    GUESS: Twelve Data's ``datetime`` is the candle open time (as for all its intervals) and the newest
    row can still be forming, so a candle is used only once ``open + 5 min`` has passed.
    """

    name = "twelvedata"
    URL = "https://api.twelvedata.com/time_series"

    def __init__(self, api_key: str, cfg: FeedConfig, *, get: Getter | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> None:
        if not api_key:
            raise FeedError("TWELVEDATA_API_KEY is not set")
        self._key, self.cfg, self._get, self._sleep, self._clock = api_key, cfg, get, sleep, clock
        self._calls: deque[float] = deque()

    @classmethod
    def from_env(cls, cfg: FeedConfig, **kw) -> "TwelveDataFeed":
        return cls(os.getenv("TWELVEDATA_API_KEY", "").strip(), cfg, **kw)

    def _throttle(self) -> None:
        limit = self.cfg.twelvedata.max_requests_per_minute
        t = self._clock()
        while self._calls and t - self._calls[0] >= 60:
            self._calls.popleft()
        if len(self._calls) >= limit:
            wait = 60 - (t - self._calls[0]) + 0.5
            log.info("feed_throttle", extra={"feed": self.name, "wait_seconds": round(wait, 1)})
            self._sleep(wait)
            self._calls.popleft()
        self._calls.append(self._clock())

    def fetch_chunk(self, start: pd.Timestamp, end: pd.Timestamp, now: pd.Timestamp) -> pd.DataFrame:
        stop = min(end, now)
        if stop <= start:
            return empty_bars()
        q = urllib.parse.urlencode({"symbol": self.cfg.twelvedata.symbol, "interval": "5min",
                                    "start_date": f"{start:%Y-%m-%d %H:%M:%S}",
                                    "end_date": f"{stop:%Y-%m-%d %H:%M:%S}", "timezone": "UTC",
                                    "order": "asc", "outputsize": 5000, "format": "JSON", "apikey": self._key})
        self._throttle()
        doc = safe_get(f"{self.URL}?{q}", {"Accept": "application/json"}, get=self._get,
                       retries=self.cfg.max_retries, backoff=self.cfg.retry_backoff_seconds,
                       timeout=self.cfg.request_timeout_seconds, sleep=self._sleep)
        if doc.get("status") == "error":
            code, text = doc.get("code"), str(doc.get("message", ""))[:200]
            if code == 400 and "no data" in text.lower():
                return empty_bars()               # weekend / holiday range
            raise FeedError(f"Twelve Data error {code}: {text}")
        return _cut(self.parse(doc), start, end, now)

    def parse(self, doc: dict) -> pd.DataFrame:
        """Twelve Data time_series JSON -> bar frame."""
        rows = doc.get("values") or []
        if not rows:
            return empty_bars()
        tz = (doc.get("meta") or {}).get("exchange_timezone")
        times = pd.to_datetime([r["datetime"] for r in rows])
        if times.tz is None:
            times = times.tz_localize("UTC")      # requested with timezone=UTC
        elif tz:
            times = times.tz_convert("UTC")
        px = {k: np.array([float(r[k]) for r in rows]) for k in ("open", "high", "low", "close")}
        vol = np.array([float(r.get("volume") or 0) for r in rows])
        spread = np.full(len(rows), self.cfg.broker_spread_points)
        return _frame(pd.DatetimeIndex(times), px["open"], px["high"], px["low"], px["close"], vol, spread)


def make_feed(cfg: FeedConfig, **kw) -> CandleFeed:
    """The REST feed named by ``cfg.source`` (credentials from the environment only)."""
    if cfg.source == "oanda":
        return OandaFeed.from_env(cfg, **kw)
    if cfg.source == "twelvedata":
        return TwelveDataFeed.from_env(cfg, **kw)
    raise FeedError(f"no REST feed for source {cfg.source!r} (mt5 uses the MetaTrader 5 session)")
