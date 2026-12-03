"""A market-data collector on a REST price feed, with the same ``bars()`` contract as MT5's.

:class:`FeedCollector` keeps closed M5 candles in memory (and in its own parquet store), asks the feed
only for candles that should have closed since the last request, and builds M15 / H1 / H4 from M5:

* M15 and H1 on the UTC grid (like MT5),
* H4 on the 17:00 New York grid, the grid of an MT5 broker on New York close (``data/dukascopy.resample``).

Time rules (CLAUDE.md 4-7): every ``time`` is the candle open in UTC; a higher-timeframe candle is
returned only when it has closed by the clock AND every M5 candle up to its close has been received
(``effective now`` = close of the newest stored M5 candle), so a late feed can never produce a
half-built H1/H4 candle.
"""
from __future__ import annotations

from typing import Any, Callable

import pandas as pd

from ..breakout.service import market_expected_open
from ..data.candles import closed_bars
from ..data.dukascopy import resample
from ..data.schema import BAR_COLUMNS, empty_bars
from ..data.storage import ParquetStore, _atomic_write
from ..logging_setup import get_logger
from ..timeframes import Timeframe
from .config import FeedConfig
from .http import FeedError

log = get_logger(__name__)

M5 = Timeframe.M5


def _utc(ts: Any) -> pd.Timestamp:
    t = pd.Timestamp(ts)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


class FeedCollector:
    """Read-only candles from a REST feed (see module docstring).

    Args:
        feed: a :class:`feeds.providers.CandleFeed`.
        cfg: ``feed.yaml``.
        store: the feed's own :class:`ParquetStore` (``<store_root>/<source>``), never the MT5 store.
        canonical: instrument name used in the store (``XAUUSD``).
        now: injectable UTC clock.
    """

    def __init__(self, feed: Any, cfg: FeedConfig, store: ParquetStore, canonical: str = "XAUUSD",
                 now: Callable[[], pd.Timestamp] | None = None) -> None:
        self.feed, self.cfg, self.store, self.canonical = feed, cfg, store, canonical.upper()
        self.now = now or (lambda: pd.Timestamp.now(tz="UTC"))
        self.symbol = cfg.symbol.name
        self.m5 = store.read_bars(self.canonical, M5)
        self.version = 0
        self.last_fetch: pd.Timestamp | None = None
        self.last_error: str | None = None
        self.last_ok: pd.Timestamp | None = None
        self._htf: dict[Timeframe, tuple[int, pd.Timestamp, pd.DataFrame]] = {}
        self._dash_written: pd.Timestamp | None = None

    # ------------------------------------------------------------ fetching
    def newest_close(self) -> pd.Timestamp | None:
        """Close time of the newest stored M5 candle (the collector's 'effective now')."""
        return None if self.m5.empty else pd.Timestamp(self.m5["time"].iat[-1]) + M5.delta

    def _fetch_range(self, start: pd.Timestamp, end: pd.Timestamp, now: pd.Timestamp) -> pd.DataFrame:
        parts, cur, step = [], start, pd.Timedelta(days=self.cfg.chunk_days)
        while cur < end:
            nxt = min(cur + step, end)
            if market_expected_open(cur) or market_expected_open(nxt) or nxt - cur > pd.Timedelta(days=2):
                parts.append(self.feed.fetch_chunk(cur, nxt, now))
            cur = nxt
        parts = [p for p in parts if not p.empty]
        if not parts:
            return empty_bars()
        df = pd.concat(parts, ignore_index=True)
        return df.drop_duplicates("time", keep="last").sort_values("time").reset_index(drop=True)

    def _merge(self, new: pd.DataFrame) -> int:
        if new.empty:
            return 0
        before = len(self.m5)
        last_before = self.newest_close()
        df = new if self.m5.empty else pd.concat([self.m5, new[BAR_COLUMNS]], ignore_index=True)
        self.m5 = df.drop_duplicates("time", keep="last").sort_values("time").reset_index(drop=True)
        if len(self.m5) != before or self.newest_close() != last_before:
            self.version += 1
            self._htf.clear()
        return len(self.m5) - before

    def warmup(self, history_days: int | None = None) -> int:
        """Make sure the cache holds ``history_days`` of M5 (download what is missing). Returns new rows."""
        now = _utc(self.now())
        days = history_days or self.cfg.history_days
        want = (now - pd.Timedelta(days=days)).floor("D")
        added = 0
        if self.m5.empty:
            log.info("feed_history_download", extra={"feed": self.feed.name, "days": days})
            added += self._merge(self._fetch_range(want, now, now))
        elif pd.Timestamp(self.m5["time"].iat[0]) > want + pd.Timedelta(days=3):
            log.info("feed_history_backfill", extra={"feed": self.feed.name, "from": str(want),
                                                      "to": str(self.m5["time"].iat[0])})
            added += self._merge(self._fetch_range(want, pd.Timestamp(self.m5["time"].iat[0]), now))
        added += self.refresh(force=True)
        self.save()
        log.info("feed_ready", extra={"feed": self.feed.name, "m5_rows": len(self.m5),
                                      "first": str(self.m5["time"].iat[0]) if len(self.m5) else None,
                                      "newest_close": str(self.newest_close())})
        return added

    def due(self, now: pd.Timestamp) -> bool:
        """True when a request could return a new closed candle (and the rate rules allow one)."""
        if self.last_fetch is not None:
            since = (now - self.last_fetch).total_seconds()
            if since < self.cfg.min_fetch_seconds:
                return False
            if not market_expected_open(now) and since < self.cfg.closed_market_fetch_minutes * 60:
                return False
        last = self.newest_close()
        if last is None:
            return True
        return now >= last + M5.delta + pd.Timedelta(seconds=self.cfg.settle_seconds)

    def refresh(self, force: bool = False) -> int:
        """Ask the feed for candles since the newest stored one. Errors are logged, never raised."""
        now = _utc(self.now())
        if not force and not self.due(now):
            return 0
        self.last_fetch = now
        last_open = None if self.m5.empty else pd.Timestamp(self.m5["time"].iat[-1])
        start = last_open if last_open is not None else (now - pd.Timedelta(days=self.cfg.history_days)).floor("D")
        try:
            added = self._merge(self._fetch_range(start, now + M5.delta, now))
        except FeedError as exc:
            self.last_error = str(exc)
            log.error("feed_error", extra={"feed": self.feed.name, "error": str(exc)})
            return 0
        self.last_error, self.last_ok = None, now
        if added:
            self.save()
        return added

    # ------------------------------------------------------------- storage
    def save(self) -> None:
        """Write the M5 cache, plus recent M15/H1/H4 for the dashboard (at most every 15 minutes)."""
        if self.m5.empty:
            return
        _atomic_write(self.m5, self.store.bars_path(self.canonical, M5))
        now = _utc(self.now())
        if self._dash_written is None or now - self._dash_written >= pd.Timedelta(minutes=15):
            start = now - pd.Timedelta(days=self.cfg.dashboard_days)
            for tf in (Timeframe.M15, Timeframe.H1, Timeframe.H4):
                _atomic_write(self.bars(tf, start, now, refresh=False), self.store.bars_path(self.canonical, tf))
            self._dash_written = now

    # ---------------------------------------------------------------- bars
    def _higher(self, tf: Timeframe, start: pd.Timestamp) -> pd.DataFrame:
        """``tf`` candles built from M5 (cached per data version)."""
        base_start = (_utc(self.now()) - pd.Timedelta(days=self.cfg.resample_days)).floor("D")
        from_ = min(base_start, start - pd.Timedelta(days=1))
        hit = self._htf.get(tf)
        if hit and hit[0] == self.version and hit[1] <= from_ + pd.Timedelta(days=1):
            return hit[2]
        src = self.m5[self.m5["time"] >= from_]
        out = resample(src, tf) if len(src) else empty_bars()
        # the first candle is incomplete when it opened before `from_` (cut by the window): drop it
        if len(out) and out["time"].iat[0] < from_:
            out = out.iloc[1:].reset_index(drop=True)
        self._htf[tf] = (self.version, from_, out)
        return out

    def bars(self, tf: Timeframe, start_utc: pd.Timestamp, end_utc: pd.Timestamp,
             closed_only: bool = True, refresh: bool = True) -> pd.DataFrame:
        """Candles with UTC open time in ``[start_utc, end_utc)``, like ``MarketDataCollector.bars``.

        Candles are always closed ones: the feed never delivers a forming M5 candle, and a higher-
        timeframe candle needs both the clock and the newest received M5 candle past its close.
        """
        if refresh:
            self.refresh()
        start, end = _utc(start_utc), _utc(end_utc)
        if self.m5.empty:
            return empty_bars()
        df = self.m5 if tf == M5 else self._higher(tf, start)
        df = df[(df["time"] >= start) & (df["time"] < end)].reset_index(drop=True)
        eff = min(_utc(self.now()), self.newest_close())
        return closed_bars(df, tf, eff)

    def latest_bars(self, tf: Timeframe, count: int) -> pd.DataFrame:
        """The last ``count`` closed candles."""
        now = _utc(self.now())
        days = max(3, int(count * tf.delta / pd.Timedelta(days=1) * 1.6) + 4)
        return self.bars(tf, now - pd.Timedelta(days=days), now + tf.delta).tail(count).reset_index(drop=True)

    def last_tick_server_epoch(self) -> float | None:
        """A REST feed has no broker server clock to calibrate (times are already UTC)."""
        return None

    def status(self) -> dict:
        """Feed health for /health and the logs."""
        return {"feed": self.feed.name, "m5_rows": len(self.m5), "newest_close": str(self.newest_close()),
                "last_fetch": str(self.last_fetch) if self.last_fetch else None,
                "last_ok": str(self.last_ok) if self.last_ok else None, "last_error": self.last_error}
