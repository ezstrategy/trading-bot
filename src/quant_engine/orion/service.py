"""Paper signal service for the Orion strategy (signals only, never trades).

Each :meth:`OrionService.cycle`:

1. reads closed M5 candles of the last ``lookback_days`` from MT5 and checks the feed is current
   (nothing is decided from a stale feed while the market is open);
2. replays the rules with :func:`.rules.scan` (the same code a backtest uses), with the live
   quote as the entry price when the entry M5 candle has only just opened;
3. stores and logs each new signal whose entry time is inside the approval window, sized with the
   SHARED account rules (0.5% per trade, 1% combined open risk read from the shared
   ``OpenRiskBook``; UNSIZABLE / BLOCKED_OPEN_RISK kept as paper signals). EXECUTABLE signals are
   added to the shared book; and each new rejected setup of the last ``rejection_window_hours``;
4. expires pending signals (time, chase, stop touch) and updates every unfinished paper outcome;
   a signal leaves the shared book when it is declined, expires or finishes, and counts 0 once its
   stop is at break-even.

Telegram delivery is not wired in this version (paper mode only). MT5 errors are logged and the
cycle is retried; nothing is stored from a failed read.
"""
from __future__ import annotations

import time as _time
from typing import Any, Callable

import pandas as pd

from ..instruments import InstrumentSpec
from ..logging_setup import get_logger
from ..mt5.client import MT5Error
from ..timeframes import Timeframe
from .config import OrionConfig
from .manage import approval_expiry, simulate
from .risk import STRATEGY, AccountRules, OpenRiskBook, size_orion
from .rules import NewsLookup, OrionSignal, Quote, scan
from .store import PENDING, OrionStore

log = get_logger(__name__)
NY = "America/New_York"
LOOKBACK_DAYS = 320          # 200 D1 sessions for the SMA + weekends/holidays + ATR warm-up


def market_expected_open(now: pd.Timestamp) -> bool:
    """True when gold normally trades (Sun 18:00 - Fri 17:00 New York, minus the 17-18 daily break)."""
    ny = pd.Timestamp(now).tz_convert(NY)
    wd, hm = ny.weekday(), ny.hour + ny.minute / 60
    if wd == 5 or (wd == 4 and hm >= 17) or (wd == 6 and hm < 18):
        return False
    return not (17 <= hm < 18)


def signal_from_row(row: dict) -> OrionSignal:
    """Rebuild a stored signal."""
    import json
    d = json.loads(row["signal_json"])
    for k in ("breakout_open_time", "breakout_close_time", "signal_time", "expires_at", "max_hold_until",
              "force_close_at"):
        d[k] = pd.Timestamp(d[k])
    return OrionSignal(**d)


class OrionService:
    """Generates and tracks Orion signals from live MT5 data (paper mode)."""

    def __init__(self, cfg: OrionConfig, collector: Any, spec: InstrumentSpec, store: OrionStore, *,
                 rules: AccountRules | None = None, book: OpenRiskBook | None = None,
                 equity: Callable[[], float | None] | None = None, quote: Callable[[], Quote | None] | None = None,
                 news: NewsLookup | None = None,
                 now: Callable[[], pd.Timestamp] | None = None, point: float | None = None,
                 lookback_days: int = LOOKBACK_DAYS, rejection_window_hours: float = 24.0) -> None:
        if cfg.mode == "off":
            raise ValueError("orion mode is off in orion.yaml")
        self.cfg, self.collector, self.spec, self.store = cfg, collector, spec, store
        self.equity = equity or (lambda: None)
        self.quote = quote or (lambda: None)
        self.rules = rules or AccountRules()
        self.book = book or OpenRiskBook(self.rules.open_risk_file)
        self.news = news
        self.now = now or (lambda: pd.Timestamp.now(tz="UTC"))
        self.point = point or spec.point
        self.lookback = lookback_days
        self.rej_window = pd.Timedelta(hours=rejection_window_hours)

    def cycle(self) -> dict:
        """One pass (see module docstring). Returns what happened."""
        now = self.now()
        out: dict = {"time": now.isoformat(), "new_signals": [], "new_rejections": 0, "expired": [],
                     "paper_updates": 0, "data_ok": True, "note": ""}
        m5 = self.collector.bars(Timeframe.M5, now - pd.Timedelta(days=self.lookback), now)
        if m5.empty:
            out.update(data_ok=False, note="MT5 returned no M5 candles")
            log.warning("orion_no_data", extra=out)
            return out
        last_close = pd.Timestamp(m5["time"].iat[-1]) + Timeframe.M5.delta
        age = (now - last_close).total_seconds() / 60
        if market_expected_open(now) and age > self.cfg.guards.max_data_age_minutes:
            out.update(data_ok=False, note=f"newest M5 candle closed {age:.0f} min ago: feed not current")
            log.warning("orion_stale_data", extra={"age_minutes": round(age, 1)})
            return out
        res = scan(m5, self.cfg, as_of=now, point=self.point, news=self.news, quote=self.quote())
        if res.issues.notes:
            out["data_issues"] = res.issues.to_dict()
        for sig in res.signals:
            if sig.expires_at <= now or self.store.has(sig.key):
                continue
            size = size_orion(sig.entry, sig.stop, self.spec, self.equity(), self.rules, self.book.total())
            if self.store.add_signal(sig, size, now):
                if size.executable:
                    self.book.add(STRATEGY, sig.key, size.risk_money)
                out["new_signals"].append(sig.key)
                log.info("orion_signal", extra={**sig.to_dict(), "size_status": size.status, "lots": size.lots,
                                                "risk_money": size.risk_money, "size_note": size.note})
        for rej in res.rejections:
            if now - rej.time <= self.rej_window and self.store.add_rejection(rej, now):
                out["new_rejections"] += 1
                log.info("orion_rejected", extra=rej.to_dict())
        for row in self.store.pending():
            why = approval_expiry(signal_from_row(row), m5, self.cfg, now, self.point)
            if why:
                self.store.expire(row["key"], now, f"{why[0]}: {why[1]}")
                self.book.close(STRATEGY, row["key"])
                out["expired"].append(row["key"])
                log.info("orion_signal_expired", extra={"key": row["key"], "why": why[0]})
        for row in self.store.unfinished():
            r = simulate(signal_from_row(row), m5, self.cfg, as_of=now, point=self.point)
            if self.store.update_paper(row["key"], r, now):
                out["paper_updates"] += 1
            if r.final or row["approval"] in ("declined", "expired"):
                self.book.close(STRATEGY, row["key"])
            elif r.breakeven_moved:
                self.book.update(STRATEGY, row["key"], 0.0)
        return out

    def run_forever(self, poll_seconds: float = 30.0, stop: Callable[[], bool] = lambda: False) -> None:
        """Cycle until ``stop()``; MT5 errors are logged and retried on the next cycle."""
        log.info("orion_service_started", extra={"mode": self.cfg.mode, "version": self.cfg.version})
        while not stop():
            try:
                res = self.cycle()
                if res["new_signals"] or res["expired"] or res["paper_updates"] or not res["data_ok"]:
                    log.info("orion_cycle", extra=res)
            except MT5Error as exc:
                log.error("orion_mt5_error", extra={"error": str(exc)})
            except Exception as exc:  # keep running; logged with context
                log.exception("orion_cycle_failed", extra={"error": str(exc)})
            _time.sleep(poll_seconds)
