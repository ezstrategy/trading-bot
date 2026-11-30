"""Paper signal service for swingbreak (signals only, never trades, no Telegram).

Each :meth:`SwingbreakService.cycle`:

1. reads closed M5 candles of the last ``lookback_days`` from MT5 (never the forming candle) and
   refuses to act on a stale feed (newest M5 older than ``guards.max_feed_age_min`` while the market
   should be open);
2. replays the strategy with :func:`.rules.scan` (identical code to the backtest);
3. stores and logs every new swing (confirmed or rejected) and every new broken level (signal or
   rejected setup). The key is stored BEFORE any publication, so a restart never repeats a signal;
4. sizes new signals through the shared account rules (``live/risk.py``): 0.5% per trade, 1% combined
   open risk across ALL strategies via the shared :class:`~quant_engine.live.risk.OpenRiskBook`.
   EXECUTABLE signals are added to the book and removed when they expire or their paper trade ends;
   UNSIZABLE / BLOCKED_OPEN_RISK signals stay paper signals and add no open risk;
5. expires signals not approved within ``expiry_minutes`` or after price ran ``max_chase_r`` past
   entry / touched the stop, and updates paper outcomes.
"""
from __future__ import annotations

import json
import time as _time
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from ..instruments import InstrumentSpec
from ..live.risk import OpenRiskBook
from ..logging_setup import get_logger
from ..mt5.client import MT5Error
from ..timeframes import Timeframe
from .bars import market_open_at
from .config import STRATEGY_ID, SwingbreakConfig
from .risk import size_signal
from .rules import PENDING, SIGNAL, costs_of, scan
from .store import EXPIRED, FINAL_PAPER, PENDING_APPROVAL, SwingbreakStore

log = get_logger(__name__)
LOOKBACK_DAYS = 90     # >= ATR warm-up, swing window, ATR band (20 days) and D1 SMA50 filter


def state_path(cfg: SwingbreakConfig) -> Path:
    return Path(cfg.store.path).with_name("state.json")


class SwingbreakService:
    """Generates and tracks swingbreak paper signals from live MT5 data."""

    def __init__(self, cfg: SwingbreakConfig, collector: Any, spec: InstrumentSpec, store: SwingbreakStore, *,
                 equity: Callable[[], float | None] | None = None,
                 book: OpenRiskBook | None = None,
                 now: Callable[[], pd.Timestamp] | None = None, point: float | None = None,
                 lookback_days: int = LOOKBACK_DAYS) -> None:
        if cfg.mode == "off":
            raise ValueError("swingbreak mode is off in swingbreak.yaml")
        self.cfg, self.collector, self.spec, self.store = cfg, collector, spec, store
        self.equity = equity or (lambda: None)
        self.book = book
        self.now = now or (lambda: pd.Timestamp.now(tz="UTC"))
        self.point = point or spec.point
        self.lookback = lookback_days

    def cycle(self) -> dict:
        """One pass (see module docstring). Returns what happened."""
        now = self.now()
        out: dict = {"time": now.isoformat(), "data_ok": True, "new_swings": 0, "new_signals": [],
                     "new_rejected": [], "expired": [], "updated": 0, "note": ""}
        m5 = self.collector.bars(Timeframe.M5, now - pd.Timedelta(days=self.lookback), now)
        if m5.empty:
            out.update(data_ok=False, note="MT5 returned no M5 candles")
            log.warning("swingbreak_no_data", extra=out)
            return out
        last_close = pd.Timestamp(m5["time"].iat[-1]) + Timeframe.M5.delta
        age = (now - last_close).total_seconds() / 60
        if market_open_at(now) and age > self.cfg.guards.max_feed_age_min:
            out.update(data_ok=False, note=f"stale_feed: newest M5 closed {age:.0f} min ago")
            log.warning("swingbreak_stale_feed", extra={"age_minutes": round(age, 1)})
            return out
        costs = costs_of(self.cfg, self.spec.tick_size, self.point, self.spec.swap_long_points)
        res = scan(m5, self.cfg, as_of=now, point=self.point, costs=costs)
        for s in res.swings:
            d = s.to_dict()
            if self.store.insert_swing({"key": d["key"], "swing_time": d["time"], "level": s.level,
                                        "known_at": d["known_at"], "status": s.status, "reason": s.reason,
                                        "depth": s.depth, "created_at": now.isoformat()}):
                out["new_swings"] += 1
                log.info("swingbreak_swing_" + s.status, extra={"level": s.level, "swing_time": d["time"],
                                                                 "known_at": d["known_at"], "reason": s.reason})
        for lg in res.level_log:
            if lg.kind != "broken":
                log.debug("swingbreak_level_" + lg.kind, extra={"level": lg.swing.level, "time": lg.time.isoformat()})
        for ev in res.events:
            if ev.kind == PENDING or self.store.has(ev.key):
                continue
            self._store_event(ev, now, out)
        # follow open signals
        by_key = {e.key: e for e in res.events}
        m5t = pd.DatetimeIndex(m5["time"])
        for r in self.store.open_signals():
            if r["status"] == PENDING_APPROVAL:
                why = self._expiry_reason(r, m5, m5t, now)
                if why:
                    self.store.expire(r["key"], why)
                    self._release(r["key"])
                    out["expired"].append(r["key"])
                    log.info("swingbreak_signal_expired", extra={"key": r["key"], "reason": why})
            e = by_key.get(r["key"])
            if e is not None and e.trade is not None:
                before = r["paper_status"]
                new = self.store.update_paper(r["key"], e.trade.to_dict())
                if new and new["paper_status"] != before:
                    out["updated"] += 1
                    if new["paper_status"] in FINAL_PAPER:
                        self._release(r["key"])
        p = state_path(self.cfg)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"time": now.isoformat(), "data_last_close": last_close.isoformat(),
                                 **res.state()}, indent=1, default=str), encoding="utf-8")
        return out

    def _store_event(self, ev, now: pd.Timestamp, out: dict) -> None:
        cfg = self.cfg
        row = {"key": ev.key, "kind": ev.kind, "source": "paper", "version": cfg.version, "rule_hash": cfg.rule_hash(),
               "swing_time": ev.swing.time.isoformat(), "level": ev.swing.level,
               "known_at": ev.swing.known_at.isoformat(), "breakout_time": ev.breakout_time.isoformat(),
               "signal_time": ev.signal_time.isoformat(), "breakout_close": ev.breakout_close, "atr": ev.atr,
               "entry_time": None if ev.entry_time is None else ev.entry_time.isoformat(),
               "entry_ref": ev.entry_ref, "spread": ev.spread, "stop": ev.stop, "target": ev.target,
               "expiry_time": ev.expiry_time(cfg).isoformat(), "codes": ",".join(ev.codes),
               "checks": ev.checks, "explanation": ev.explanation, "created_at": now.isoformat()}
        if ev.kind == SIGNAL:
            equity = self.equity() or cfg.risk.account_equity
            open_risk = (100 * self.book.total() / equity) if self.book is not None else self.store.open_risk_pct()
            d = size_signal(self.spec, cfg.risk, equity, ev.entry_ref, ev.stop, open_risk,
                            extra_cost=cfg.guards.slippage_points * self.spec.tick_size)
            row.update(sizing=d.reason, lots=d.lots, risk_pct=d.risk_pct, risk_money=d.risk_money,
                       min_lot_risk_pct=d.min_lot_risk_pct, equity=equity)
            if now > ev.expiry_time(cfg):
                row["status"] = EXPIRED
                row["codes"] = "expired:first seen after the approval window"
        if self.store.insert_setup(row):
            if self.book is not None and row.get("sizing") == "EXECUTABLE" and row.get("status") != EXPIRED:
                self.book.add(STRATEGY_ID, ev.key, float(row["risk_money"]))
            (out["new_signals"] if ev.kind == SIGNAL else out["new_rejected"]).append(ev.key)
            log.info("swingbreak_" + ("signal" if ev.kind == SIGNAL else "setup_rejected"),
                     extra={"key": ev.key, "codes": row["codes"], "sizing": row.get("sizing"),
                            "lots": row.get("lots"), "level": ev.swing.level, "close": ev.breakout_close})

    def _release(self, key: str) -> None:
        if self.book is not None:
            self.book.close(STRATEGY_ID, key)

    def _expiry_reason(self, r: dict, m5: pd.DataFrame, m5t: pd.DatetimeIndex, now: pd.Timestamp) -> str:
        if r["expiry_time"] and now > pd.Timestamp(r["expiry_time"]):
            return "not approved within the approval window"
        if r["entry_ref"] is None or r["stop"] is None:
            return ""
        since = m5[m5t >= pd.Timestamp(r["signal_time"])]
        if since.empty:
            return ""
        risk = r["entry_ref"] - r["stop"]
        if float(since["high"].max()) >= r["entry_ref"] + self.cfg.exits.max_chase_r * risk:
            return f"price ran more than {self.cfg.exits.max_chase_r}R above entry before approval"
        if float(since["low"].min()) <= r["stop"]:
            return "stop touched before approval"
        return ""

    def run_forever(self, poll_seconds: float = 60.0, stop: Callable[[], bool] = lambda: False) -> None:
        """Cycle until ``stop()``; MT5 errors are logged and retried on the next cycle."""
        log.info("swingbreak_service_started", extra={"mode": self.cfg.mode})
        while not stop():
            try:
                res = self.cycle()
                if res["new_signals"] or res["new_rejected"] or res["expired"] or not res["data_ok"]:
                    log.info("swingbreak_cycle", extra=res)
            except MT5Error as exc:
                log.error("swingbreak_mt5_error", extra={"error": str(exc)})
            except Exception as exc:  # keep running; logged with context
                log.exception("swingbreak_cycle_failed", extra={"error": str(exc)})
            _time.sleep(poll_seconds)
