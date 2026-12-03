"""Extra strategies run by the live signal engine next to ``strategy.mode`` (owner request 2026-12-01).

``engine.yaml`` ``live.extra_strategies`` lists them. Each one is a thin live wrapper around the
strategy's own module, so live signals follow exactly the same code as that module's backtest:

* ``pmh_breakout``  — Strategy 3, previous-month high breakout (``breakout/``). The 20-day channel of
  the same module is switched off here (owner: not part of live mode).
* ``trend_pullback`` — Strategy 4, D1/H4 trend pullback (``trendpullback/``).

Each new signal and its follow-ups (entry known, breakeven, target / stop / time exit) go to Telegram
through the engine, with the strategy's name on every message, and are kept in the engine's state, so
the dashboard Signals page shows them next to the London breakout.

Account rules (``live/risk.py``, owner 2026-11-30) are shared through the engine's one
:class:`~.risk.OpenRiskBook`: 0.5% per trade, 1% combined open risk across ALL strategies. A signal the
account cannot take (UNSIZABLE / BLOCKED_OPEN_RISK) is still sent, marked PAPER ONLY, with its own stop
(never tightened). Swap is not included anywhere (owner 2026-12-01).

SIGNALS ONLY: nothing here places, modifies or closes orders.
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import pandas as pd

from ..logging_setup import get_logger
from ..notify import messages as msg
from ..timeframes import Timeframe
from .risk import EXECUTABLE
from .state import CLOSED, OPEN, SentSignal

if TYPE_CHECKING:
    from .engine import SignalEngine

log = get_logger(__name__)

PMH, TP = "pmh_breakout", "trend_pullback"
ADDON_STRATEGIES = (PMH, TP)


def _signal_record(strategy: str, time: pd.Timestamp, entry: float, stop: float, target: float | None,
                   reasons: list[str], spread: float, close_by: pd.Timestamp | None = None):
    """A :class:`strategy.entry.Signal` record (BUY) for the engine state and the dashboard."""
    from ..strategy.entry import Signal
    tgt = target if target is not None else float("nan")
    return Signal(pd.Timestamp(time), 0, 1, float(entry), float(stop), tgt, tgt, None, 0,
                  msg.STRATEGY_SHORT.get(strategy, strategy), 0, float("nan"), strategy, float(spread),
                  reasons=reasons, strategy=strategy, close_by=close_by)


# ======================================================================= Strategy 3
class PMHAddon:
    """Previous-month high breakout (Strategy 3) through :class:`breakout.service.BreakoutService`.

    The service replays the strategy on the last 120 days of closed M5 candles each new candle, stores
    signals in the breakout SQLite store (also used by the dashboard's Breakout page) and keeps their
    paper outcome up to date. This wrapper sends each new generated signal and its paper follow-ups.
    """

    name = PMH

    def __init__(self, service: Any) -> None:
        self.svc = service

    @classmethod
    def build(cls, bcfg: Any, collector: Any, spec: Any, engine: "SignalEngine", **kw) -> "PMHAddon":
        """Service with only Strategy 3 enabled, sharing the engine's open-risk ledger."""
        from ..breakout.service import BreakoutService
        from ..breakout.store import SignalStore
        strategies = bcfg.strategies.model_copy(
            update={"channel_20d": bcfg.strategies.channel_20d.model_copy(update={"enabled": False})})
        bcfg = bcfg.model_copy(update={"strategies": strategies, "mode": "paper"})   # we send, not the service
        svc = BreakoutService(bcfg, collector, spec, SignalStore(bcfg.store.path), notifier=None,
                              risk_book=engine.book, max_open_risk_pct=engine.cfg.engine.risk.max_open_risk_pct,
                              now=engine.now, **kw)
        return cls(svc)

    def on_candle(self, eng: "SignalEngine", now: pd.Timestamp) -> int:
        """Run one service cycle, send new signals and follow-ups. Returns messages sent."""
        res = self.svc.cycle()
        if not res.get("data_ok", True):
            return 0
        sent = 0
        st = self.svc.store
        age = pd.Timedelta(hours=self.svc.cfg.pmh.max_signal_age_hours)
        for r in st.all():
            if r["strategy_id"] != PMH or not r["generated"]:
                continue
            key = f"{PMH}|{r['key']}"
            if key in eng.state.signals:
                continue
            if now - pd.Timestamp(r["signal_time"]) > age:
                continue        # older than the 2 h live window: never sent late
            sent += self._send_new(eng, key, r, now)
        for s in [s for s in eng.state.active() if s.signal.strategy == PMH]:
            r = st.get(s.extra.get("store_key", ""))
            if r is not None:
                sent += self._follow(eng, s, r)
        return sent

    def _send_new(self, eng: "SignalEngine", key: str, r: dict, now: pd.Timestamp) -> int:
        paper = r.get("risk_reason") != "ok"
        sizing = EXECUTABLE if not paper else (r.get("sizing") if r.get("sizing") not in (None, EXECUTABLE)
                                               else "UNSIZABLE")
        text = msg.pmh_signal_text(r, eng.symbol.name, eng.cfg.engine.risk.per_trade_pct, eng._digits(), paper)
        mid = eng._send("signal", text, key, strategy=PMH)
        entry = r.get("entry") or r["entry_est"]
        stop = r.get("stop") or r["stop_est"]
        sig = _signal_record(PMH, pd.Timestamp(r["signal_time"]), entry, stop, r.get("target") or r.get("target_est"),
                             [r.get("explanation") or ""], r.get("spread_at_signal") or 0.0)
        s = SentSignal(sig, mid, 0.0 if paper else float(r.get("suggested_lots") or 0.0),
                       r.get("risk_reason") or "", sizing=sizing,
                       extra={"key": key, "store_key": r["key"], "paper_status": None, "entry_sent": False})
        eng.state.signals[key] = s
        log.info("signal_sent", extra={"strategy": PMH, "key": key, "sizing": s.sizing, "lots": s.lots,
                                       "open_risk": eng.book.total()})
        n = 1 + self._follow(eng, s, r)
        return n

    def _follow(self, eng: "SignalEngine", s: SentSignal, r: dict) -> int:
        n = 0
        d = eng._digits()
        if r.get("entry_time") and not s.extra.get("entry_sent"):
            s.signal.entry, s.signal.stop_loss = float(r["entry"]), float(r["stop"])
            if r.get("target") is not None:
                s.signal.tp1 = s.signal.tp2 = float(r["target"])
            eng._send("entry", msg.pmh_entry_text(r, d), s.key, reply_to=s.message_id, strategy=PMH)
            s.extra["entry_sent"], s.status = True, OPEN
            n += 1
        ps = r.get("paper_status")
        if ps in ("tp_hit", "sl_hit", "expired", "signal_expired") and s.status != CLOSED:   # store's PAPER_FINAL
            eng._send(ps, msg.pmh_exit_text(r, d), s.key, reply_to=s.message_id, strategy=PMH)
            s.status = CLOSED
            s.outcome = {"tp_hit": "target", "sl_hit": "stop loss", "expired": "time exit (5 sessions)",
                         "signal_expired": "expired (spread)"}[ps]
            s.r = None if r.get("paper_r") is None else round(float(r["paper_r"]), 4)
            n += 1
        s.extra["paper_status"] = ps
        return n


# ======================================================================= Strategy 4
class TrendPullbackAddon:
    """D1/H4 trend pullback (Strategy 4) through :func:`trendpullback.rules.scan`.

    The D1 EMA200 needs 3 x 200 completed D1 candles before it is used, so the add-on keeps about three
    years of closed M5 candles in memory: seeded from the stored history (``data/raw``) when present and
    topped up from MT5 on each new candle. The whole replay runs again on each new candle (about a second),
    so live signals and paper outcomes are exactly what the module's backtest would produce.
    """

    name = TP

    def __init__(self, cfg: Any, collector: Any, history_days: int = 1100, seed: pd.DataFrame | None = None,
                 max_signal_age_minutes: float = 30.0) -> None:
        self.cfg, self.collector, self.history_days = cfg, collector, history_days
        self.max_age = pd.Timedelta(minutes=max_signal_age_minutes)
        self.m5: pd.DataFrame | None = None
        self._seed = seed
        self.warned_warmup = False

    def _bars(self, now: pd.Timestamp) -> pd.DataFrame:
        if self.m5 is None:
            start = now - pd.Timedelta(days=self.history_days)
            seed = self._seed
            if seed is not None and len(seed):
                seed = seed[(seed["time"] >= start)]
                start = pd.Timestamp(seed["time"].iat[-1]) - pd.Timedelta(days=2) if len(seed) else start
            fresh = self.collector.bars(Timeframe.M5, start, now)
            self.m5 = self._merge(seed, fresh)
            self._seed = None
        else:
            since = pd.Timestamp(self.m5["time"].iat[-1]) - pd.Timedelta(hours=6) if len(self.m5) else \
                now - pd.Timedelta(days=self.history_days)
            self.m5 = self._merge(self.m5, self.collector.bars(Timeframe.M5, since, now))
        return self.m5

    @staticmethod
    def _merge(old: pd.DataFrame | None, new: pd.DataFrame) -> pd.DataFrame:
        cols = ["time", "open", "high", "low", "close", "spread"]
        parts = [x[[c for c in cols if c in x]] for x in (old, new) if x is not None and len(x)]
        if not parts:
            return pd.DataFrame(columns=cols)
        df = pd.concat(parts, ignore_index=True)
        if "spread" not in df:
            df["spread"] = 0.0
        df["spread"] = df["spread"].fillna(0.0)
        return df.drop_duplicates("time", keep="last").sort_values("time").reset_index(drop=True)

    def on_candle(self, eng: "SignalEngine", now: pd.Timestamp) -> int:
        """Replay the rules as of ``now``; send new signals and follow-ups. Returns messages sent."""
        from ..trendpullback.rules import scan
        m5 = self._bars(now)
        if m5.empty:
            return 0
        own = {s.key for s in eng.state.active() if s.signal.strategy == TP}
        open_risk = sum(p.risk_money for p in eng.book.positions.values() if p.strategy != TP or p.key not in own)
        bal = eng.balance() or eng.live.balance_fallback
        cfg = self.cfg.model_copy(update={"account": self.cfg.account.model_copy(update={"balance": float(bal)})})
        res = scan(m5, cfg, now=now, open_risk_money=open_risk, log_from=now - pd.Timedelta(hours=1))
        if res.d1 is not None and len(res.d1) and not bool(res.d1["usable"].iat[-1]) and not self.warned_warmup:
            self.warned_warmup = True
            log.warning("tp_warmup", extra={"d1_candles": len(res.d1),
                                            "needed": self.cfg.ema.d1_slow * self.cfg.ema.warmup_multiple})
        by_key = {f"{TP}|{s.key}": s for s in res.signals}
        n = 0
        for key, sig in by_key.items():
            if key in eng.state.signals:
                continue
            if now - sig.signal_time > self.max_age:
                continue        # engine was not running at that H4 close: never sent late
            n += self._send_new(eng, key, sig)
        for s in [s for s in eng.state.active() if s.signal.strategy == TP]:
            sig = by_key.get(s.key)
            if sig is None:
                continue
            n += self._follow(eng, s, sig)
        return n

    def _send_new(self, eng: "SignalEngine", key: str, sig: Any) -> int:
        paper = not sig.executable
        text = msg.tp_signal_text(sig, eng.symbol.name, self.cfg.risk.risk_per_trade_pct, eng._digits())
        mid = eng._send("signal", text, key, strategy=TP)
        rec = _signal_record(TP, sig.signal_time, sig.entry, sig.stop, sig.tp, [sig.reason], sig.spread)
        s = SentSignal(rec, mid, 0.0 if paper else sig.lots, "" if not paper else sig.reason.split(". ")[-1],
                       status=OPEN, sizing=sig.size_status,
                       extra={"key": key, "be_sent": False, "risk_money": sig.risk_money})
        if not paper:
            eng.book.add(TP, key, sig.risk_money)
        eng.state.signals[key] = s
        log.info("signal_sent", extra={"strategy": TP, "key": key, "sizing": sig.size_status, "lots": sig.lots,
                                       "open_risk": eng.book.total()})
        return 1 + self._follow(eng, s, sig)

    def _follow(self, eng: "SignalEngine", s: SentSignal, sig: Any) -> int:
        t, n, d = sig.trade, 0, eng._digits()
        if t is None:
            return 0
        if t.breakeven_moved and not s.extra.get("be_sent"):
            if not (t.status == "closed" and t.exit_reason == "tp"):     # a target hit needs no breakeven note
                eng._send("breakeven", msg.tp_breakeven_text(sig, d), s.key, reply_to=s.message_id, strategy=TP)
                n += 1
            s.extra["be_sent"] = True
        if t.status == "closed" and s.status != CLOSED:
            eng._send("exit", msg.tp_exit_text(sig, d), s.key, reply_to=s.message_id, strategy=TP)
            s.status = CLOSED
            s.outcome = {"tp": "target", "stop": "stop loss", "breakeven": "breakeven",
                         "weekend_close": "closed Friday 16:45 NY", "max_hold": "max hold (30 H4)",
                         "trail": "trailing stop"}.get(t.exit_reason or "", t.exit_reason or "closed")
            s.r = None if t.r_multiple is None else round(float(t.r_multiple), 4)
            eng.book.close(TP, s.key)
            n += 1
        return n


def load_seed(root: str | Path, canonical: str) -> pd.DataFrame | None:
    """Stored M5 history (``data/raw/<canonical>/M5.parquet``) used to seed the trend-pullback warm-up."""
    p = Path(root) / canonical / "M5.parquet"
    if not p.exists():
        return None
    try:
        df = pd.read_parquet(p)
    except Exception as exc:  # unreadable file: fall back to MT5 history only
        log.warning("tp_seed_unreadable", extra={"path": str(p), "error": str(exc)})
        return None
    df["time"] = pd.to_datetime(df["time"], utc=True)
    if "spread" not in df:
        df["spread"] = 0.0
    return df.sort_values("time").reset_index(drop=True)


__all__ = ["ADDON_STRATEGIES", "PMHAddon", "TrendPullbackAddon", "load_seed"]
