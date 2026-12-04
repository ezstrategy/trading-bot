"""Live signal engine: same rules as the backtest, run on each newly closed M5 candle.

Each cycle:
1. load closed M5/M15/H1/H4 candles from MT5 (UTC, the forming candle is never used);
2. when a new M5 candle has closed, run the entry model and risk locks exactly as
   the backtest does on the recent history, and send a signal if one fires on
   that candle (only one open signal at a time; never a stale signal);
3. replay every open signal through :func:`strategy.lifecycle.simulate` and
   send the new follow-ups (filled, TP1/breakeven, TP2/TP3, stop, expiry ...)
   as replies to the signal;
4. warn open signals before high-impact news, and send the daily summary.

SIGNALS ONLY: this module reads market data and sends messages. It never
places, modifies or closes orders.
"""
from __future__ import annotations

import time as _time
from typing import Any, Callable

import pandas as pd

from ..config import AppConfig
from ..features.context import STRUCTURE_TFS, MarketFeatures
from ..features.news import NewsCalendar, load_calendar, refresh_calendar
from ..logging_setup import get_logger
from ..mt5.client import MT5Error
from ..mt5.symbols import BrokerSymbol
from ..notify import messages as msg
from ..notify.telegram import Notifier
from ..strategy.backtest import Backtester
from ..strategy.lifecycle import simulate
from ..timeframes import Timeframe
from .risk import EXECUTABLE, OpenRiskBook, SizingDecision, size_signal
from .sizing import lot_size  # noqa: F401  (kept for callers that size without the account rules)
from .state import CLOSED, OPEN, PENDING, EngineState, SentSignal

log = get_logger(__name__)


class SignalEngine:
    """Watches the market and sends signals and follow-ups through ``notifier``."""

    def __init__(self, cfg: AppConfig, collector: Any, symbol: BrokerSymbol, notifier: Notifier, *,
                 balance: Callable[[], float | None] | None = None,
                 now: Callable[[], pd.Timestamp] | None = None,
                 news_fetch: Callable[[str], str] | None = None, addons: list | None = None) -> None:
        self.cfg, self.collector, self.symbol, self.notifier = cfg, collector, symbol, notifier
        self.live = cfg.engine.live
        self.balance = balance or (lambda: None)
        self.now = now or (lambda: pd.Timestamp.now(tz="UTC"))
        self.news_fetch = news_fetch
        self.state = EngineState(self.live.state_dir)
        self.book = OpenRiskBook(cfg.engine.risk.open_risk_file)     # shared by all strategies
        self.calendar = NewsCalendar(load_calendar(cfg.strategy.news.calendar_file), cfg.strategy.news)
        # extra strategies run next to strategy.mode (engine.yaml live.extra_strategies, live/addons.py)
        self.addons = list(addons or [])

    # ------------------------------------------------------------ helpers
    def _digits(self) -> int:
        return self.symbol.digits or 2

    def _send(self, kind: str, text: str, key: str | None = None, reply_to: int | None = None,
              strategy: str | None = None) -> int | None:
        """Send (and log) one message; ``strategy`` puts the strategy's name on its first line."""
        if strategy:
            text = f"{msg.strategy_tag(strategy)}\n{text}"
        mid = self.notifier.send(text, reply_to=reply_to)
        self.state.log(kind, text, self.now(), key, sent=mid is not None)
        return mid

    def _refresh_news(self, now: pd.Timestamp) -> None:
        nc = self.cfg.strategy.news
        if not nc.enabled:
            return
        last = pd.Timestamp(self.state.news_refreshed) if self.state.news_refreshed else None
        if last is None or now - last >= pd.Timedelta(minutes=nc.refresh_minutes):
            self.calendar = NewsCalendar(refresh_calendar(nc, self.news_fetch), nc)
            self.state.news_refreshed = now.isoformat()

    def load_bars(self, now: pd.Timestamp) -> dict[Timeframe, pd.DataFrame]:
        days = self.live.lookback_days
        return {tf: self.collector.bars(tf, now - pd.Timedelta(days=days.get(tf.value, 30)), now)
                for tf in STRUCTURE_TFS}

    # -------------------------------------------------------------- cycle
    def cycle(self) -> dict:
        """One pass. Returns what happened (for logs and tests)."""
        now = self.now()
        out = {"new_signal": None, "followups": 0, "alerts": 0, "summary": False, "candle": None}
        self._refresh_news(now)
        bars = self.load_bars(now)
        m5 = bars[Timeframe.M5]
        if not m5.empty and not any(b.empty for b in bars.values()):
            last_close = m5["time"].iat[-1] + Timeframe.M5.delta
            out["candle"] = str(last_close)
            if self.state.last_candle != last_close.isoformat():
                self._on_new_candle(bars, last_close, now, out)
                out["addons"] = self._run_addons(now)
                self.state.last_candle = last_close.isoformat()
        out["alerts"] = self._news_alerts(now)
        out["summary"] = self._daily_summary(now)
        self.state.save()
        return out

    def _run_addons(self, now: pd.Timestamp) -> dict:
        """One pass of each extra strategy. A failing strategy is logged and never stops the others."""
        res = {}
        for a in self.addons:
            try:
                res[a.name] = a.on_candle(self, now)
            except MT5Error as exc:
                log.error("addon_mt5_error", extra={"strategy": a.name, "error": str(exc)})
            except Exception as exc:  # keep the engine alive; logged with context
                log.exception("addon_failed", extra={"strategy": a.name, "error": str(exc)})
        return res

    def _legacy_active(self) -> list[SentSignal]:
        """Open signals of ``strategy.mode`` itself (not of the extra strategies)."""
        from .addons import ADDON_STRATEGIES
        return [s for s in self.state.active() if s.signal.strategy not in ADDON_STRATEGIES]

    def _on_new_candle(self, bars, last_close, now, out) -> None:
        cfg = self.cfg.strategy
        if cfg.mode == "london":
            self._london(bars, last_close, now, out)
            return
        features = MarketFeatures(bars, cfg, self.symbol.point or 0.01)
        bt = Backtester(features, cfg, self.calendar if cfg.news.enabled else None)
        bt.run()
        m5 = bars[Timeframe.M5]
        t = pd.DatetimeIndex(m5["time"])
        h, l, c = (m5[k].to_numpy(dtype="float64") for k in ("high", "low", "close"))

        # follow-ups for signals already sent
        for sent in self._legacy_active():
            out["followups"] += self._follow(sent, t, h, l, c)

        # a new signal on the candle that just closed
        fresh = now - last_close <= pd.Timedelta(minutes=self.live.max_signal_age_minutes)
        for sig, outcome in bt.decisions:
            if sig.time != last_close or sig.time.isoformat() in self.state.signals:
                continue
            if outcome.startswith("grade B") or outcome.startswith("skipped"):
                self.state.log("logged", f"{sig.side} {sig.grade} {sig.score}: {outcome}", now, sig.time.isoformat(),
                               sent=False)
                continue
            if not fresh:
                log.warning("stale_signal_skipped", extra={"signal_time": str(sig.time), "now": str(now)})
                continue
            if self._legacy_active():
                self.state.log("logged", f"{sig.side} {sig.grade}: skipped, a signal is still open", now,
                               sig.time.isoformat(), sent=False)
                continue
            key = self._publish(sig, now)
            if key:
                out["new_signal"] = key

    def _publish(self, sig, now: pd.Timestamp | None = None) -> str | None:
        bal = self.sizing_balance()
        risk = self.cfg.engine.risk
        costs, point = self.cfg.strategy.research.costs, self.symbol.point or 0.01
        # costs not inside entry / stop: spread floor + slippage on both fills
        cost_per_unit = (costs.min_spread_points + 2 * costs.slippage_points) * point
        dec = size_signal(bal, sig.entry, sig.stop_loss, per_trade_pct=risk.per_trade_pct,
                          max_open_risk_pct=risk.max_open_risk_pct, open_risk_money=self.book.total(),
                          contract_size=self.symbol.contract_size or 100.0,
                          volume_min=self.symbol.volume_min or 0.01, volume_step=self.symbol.volume_step or 0.01,
                          cost_per_unit=cost_per_unit, commission_per_lot=costs.commission_per_lot)
        # UNSIZABLE / BLOCKED signals are still sent and followed, marked PAPER ONLY (owner 2026-11-30)
        text = msg.signal_text(sig, self.symbol.name, dec.lots, risk.per_trade_pct, self._digits(),
                               self.cfg.strategy.entry.expiry_candles * 5, dec.note, paper=dec.paper)
        mid = self._send("signal", text, sig.time.isoformat())
        sent = SentSignal(sig, mid, dec.lots, dec.note, sizing=dec.status)
        if dec.executable:
            self.book.add(sig.strategy or "engine", sent.key, dec.risk_money)
        self.state.signals[sent.key] = sent
        log.info("signal_sent", extra={"signal_time": str(sig.time), "side": sig.side, "grade": sig.grade,
                                       "score": sig.score, "entry": sig.entry, "lots": dec.lots,
                                       "sizing": dec.status, "open_risk": self.book.total()})
        return sent.key

    def sizing_balance(self) -> float:
        """Balance signals are sized from: ``live.sizing_balance`` when set (the owner's $500 account),
        else the MT5 account balance, else ``live.balance_fallback``."""
        if self.live.sizing_balance is not None:
            return float(self.live.sizing_balance)
        return self.balance() or self.live.balance_fallback

    # ---------------------------------------------------------- london mode
    def _size(self, entry: float, stop: float) -> SizingDecision:
        """Size one London side under the shared account rules (live/risk.py, owner 2026-11-30).

        0.5% per trade at the strategy's own stop, costs included, and never above the 1% combined
        open risk already held in the :class:`OpenRiskBook`. The stop is never moved.
        """
        bal = self.sizing_balance()
        risk = self.cfg.engine.risk
        costs, point = self.cfg.strategy.research.costs, self.symbol.point or 0.01
        cost_per_unit = (costs.min_spread_points + 2 * costs.slippage_points) * point
        return size_signal(bal, entry, stop, per_trade_pct=risk.per_trade_pct,
                           max_open_risk_pct=risk.max_open_risk_pct, open_risk_money=self.book.total(),
                           contract_size=self.symbol.contract_size or 100.0,
                           volume_min=self.symbol.volume_min or 0.01, volume_step=self.symbol.volume_step or 0.01,
                           cost_per_unit=cost_per_unit, commission_per_lot=costs.commission_per_lot)

    def _london(self, bars, last_close, now, out) -> None:
        """London breakout: setup at 01:00 NY, then follow-ups replayed from the closed candles."""
        from ..strategy import london as lb
        strat = self.cfg.strategy
        sp = strat.research.costs.min_spread_points * (self.symbol.point or 0.01)
        known = lb.days_known_at(bars[Timeframe.M5], bars[Timeframe.H4], strat, sp, last_close)
        days = {d.setup_time.isoformat(): d for d in known if d.setup_time}
        # follow-ups for setups already sent
        for sent in self.state.active():
            if sent.signal.strategy != "london":
                continue
            d = days.get(sent.key)
            if d is None:
                sent.status, sent.outcome = CLOSED, "history no longer available"
                self.book.close("london", sent.key)
                continue
            out["followups"] += self._london_follow(sent, d)
        if not known or known[-1].setup_time is None:      # today's Asian range is still forming
            return
        d = known[-1]
        key = d.setup_time.isoformat()
        if key in self.state.signals or not any(e.kind == lb.SETUP for e in d.events):
            return
        if d.side or d.finished:      # engine was not running when the setup formed: never send late
            self.state.log("logged", f"London setup {d.setup_time:%Y-%m-%d} missed (already "
                           f"{'triggered' if d.side else 'over'} when the engine saw it)", now, key, sent=False)
            self.state.signals[key] = SentSignal(self._london_signal(d, sp), None, 0.0, status=CLOSED,
                                                 outcome="missed (engine offline at setup)")
            return
        decs = {s_: self._size(lvl.entry, lvl.stop) for s_, lvl in d.levels.items()}
        sig = self._london_signal(d, sp)
        executable = {s_: x for s_, x in decs.items() if x.executable}
        # UNSIZABLE / BLOCKED sides are still sent and followed, marked PAPER ONLY (owner 2026-11-30)
        text = msg.london_setup_text(d, self.symbol.name, decs, self.cfg.engine.risk.per_trade_pct,
                                     self._digits(), strat.london.is_tested_version())
        mid = self._send("signal", text, key, strategy="london")
        first = decs[max(decs)] if len(decs) == 1 else decs.get(1, next(iter(decs.values())))
        lead = executable.get(1) or next(iter(executable.values()), None) or first
        sent = SentSignal(sig, mid, lead.lots, lead.note, events_sent=1, sizing=lead.status,
                          extra={"lots": {str(k): v.lots for k, v in decs.items()},
                                 "sizing": {str(k): v.status for k, v in decs.items()},
                                 "notes": {str(k): v.note for k, v in decs.items() if v.note}})
        if executable:
            # One cancels the other: only one side can fill, so the larger executable side is held as
            # open risk from the setup until the day ends. GUESS: a pending stop order counts as open
            # risk, because it can fill without anyone acting; this keeps the 1% limit safe.
            self.book.add("london", key, max(x.risk_money for x in executable.values()))
        self.state.signals[key] = sent
        out["new_signal"] = key
        log.info("signal_sent", extra={"signal_time": key, "mode": "london", "sides": sorted(decs),
                                       "sizing": {str(k): v.status for k, v in decs.items()},
                                       "open_risk": self.book.total()})

    def _london_signal(self, d, sp: float):
        """A :class:`Signal` record of the setup (direction 0 = both sides) for state and the dashboard."""
        from ..strategy.entry import Signal
        lv = d.levels.get(d.side) or d.levels.get(1) or d.levels.get(-1)
        direction = d.side or (lv.side if len(d.levels) == 1 else 0)
        reasons = [f"Asian range {d.range_low:.2f}-{d.range_high:.2f}", f"H4 trend {d.trend}"]
        tp1 = lv.tp1 if lv.tp1 is not None else lv.target
        return Signal(d.setup_time, 0, direction, lv.entry, lv.stop, tp1, lv.target, None, 0, "LB", 0,
                      float("nan"), "london", sp, reasons=reasons, strategy="london", close_by=d.close_time)

    def _london_follow(self, sent: SentSignal, d) -> int:
        from ..strategy import london as lb
        new = d.events[sent.events_sent:]
        for ev in new:
            if ev.kind == lb.TRIGGERED:
                s = sent.signal
                s.direction, s.entry, s.stop_loss = d.side, d.entry, d.initial_stop
                s.tp1 = d.tp1 if d.tp1 == d.tp1 else d.target       # TP1 = partial close level when on
                s.tp2 = d.target
                side = str(d.side)
                sent.lots = float(sent.extra.get("lots", {}).get(side, 0.0))
                sent.sizing = sent.extra.get("sizing", {}).get(side, sent.sizing)
                sent.size_note = sent.extra.get("notes", {}).get(side, "")
                if sent.sizing == EXECUTABLE:
                    # the filled side's own risk replaces the reservation made at the setup
                    self.book.update("london", sent.key, self._side_risk(sent, d))
                else:
                    self.book.close("london", sent.key)     # paper only: no account risk is open
            text = msg.london_event_text(ev, d, self._digits())
            if ev.kind == lb.TRIGGERED and sent.sizing != EXECUTABLE:
                text = "📝 <b>PAPER ONLY</b> · " + text + " Not tradable on this account; tracked for the paper record."
            self._send(ev.kind, text, sent.key, reply_to=sent.message_id, strategy="london")
        sent.events_sent = len(d.events)
        if d.finished:
            last = d.events[-1]
            sent.status = CLOSED
            self.book.close("london", sent.key)
            sent.outcome = {lb.TARGET: "target", lb.STOP: "stop loss", lb.BE_STOP: "breakeven",
                            lb.SESSION_CLOSE: "closed 16:00 NY", lb.CANCELLED: "cancelled",
                            lb.NO_SETUP: "no setup"}.get(last.kind, last.kind)
            if d.partial_frac and last.kind != lb.TARGET:
                sent.outcome = "TP1, then " + sent.outcome
            sent.r = None if d.r is None else round(d.r, 4)
        else:
            sent.status = OPEN if d.side else PENDING
        return len(new)

    def _side_risk(self, sent: SentSignal, d) -> float:
        """Account risk of the side that filled: its lots at its own stop, costs included."""
        lvl = d.levels[d.side]
        costs, point = self.cfg.strategy.research.costs, self.symbol.point or 0.01
        cost_per_unit = (costs.min_spread_points + 2 * costs.slippage_points) * point
        per_lot = ((abs(lvl.entry - lvl.stop) + cost_per_unit) * (self.symbol.contract_size or 100.0)
                   + costs.commission_per_lot)
        return per_lot * sent.lots

    def _follow(self, sent: SentSignal, t, h, l, c) -> int:
        s = sent.signal
        idx = t.get_indexer([s.time - Timeframe.M5.delta])[0]
        if idx < 0:
            sent.status, sent.outcome = CLOSED, "history no longer available"
            self.book.close(s.strategy or "engine", sent.key)
            return 0
        res = simulate(s, t, h, l, c, self.cfg.strategy, idx)
        new = res.events[sent.events_sent:]
        for ev in new:
            self._send(ev.kind, msg.event_text(ev, s, self._digits()), sent.key, reply_to=sent.message_id)
        sent.events_sent = len(res.events)
        sent.status = OPEN if res.filled and res.is_open else PENDING if res.is_open else CLOSED
        if not res.is_open:
            sent.outcome, sent.r = res.outcome, round(res.r, 4)
            self.book.close(s.strategy or "engine", sent.key)
        return len(new)

    def _news_alerts(self, now: pd.Timestamp) -> int:
        nc = self.cfg.strategy.news
        if not nc.enabled:
            return 0
        n = 0
        for sent in self._legacy_active():      # D1 / H4 swing strategies hold through news by design
            for w in self.calendar.upcoming(now, nc.alert_before_min):
                k = w.event_time.isoformat()
                if k in sent.alerts:
                    continue
                mins = max(1, int((w.event_time - now).total_seconds() // 60))
                self._send("news_alert", msg.news_alert_text(w.title, mins, sent.status == OPEN), sent.key,
                           reply_to=sent.message_id)
                sent.alerts.append(k)
                n += 1
        return n

    def _daily_summary(self, now: pd.Timestamp) -> bool:
        tz = self.live.summary_timezone
        local = now.tz_convert(tz)
        day = local.strftime("%Y-%m-%d")
        hh, mm = (int(x) for x in self.live.daily_summary_time.split(":"))
        if day in self.state.summaries or (local.hour, local.minute) < (hh, mm):
            return False
        rows, week_r = [], 0.0
        week_start = (local.normalize() - pd.Timedelta(days=local.weekday()))
        for s in self.state.signals.values():
            lt = s.signal.time.tz_convert(tz)
            if lt.strftime("%Y-%m-%d") == day:
                rows.append({"time": f"{lt:%H:%M}", "side": s.signal.side,
                             "grade": msg.STRATEGY_LABEL.get(s.signal.strategy, s.signal.grade),
                             "outcome": s.outcome if s.status == CLOSED else s.status, "r": s.r})
            if lt >= week_start and s.r is not None:
                week_r += s.r
        self._send("summary", msg.daily_summary_text(day, rows, week_r))
        self.state.summaries.append(day)
        return True

    # --------------------------------------------------------------- loop
    def run_forever(self, stop: Callable[[], bool] = lambda: False) -> None:
        """Cycle every ``poll_seconds`` until ``stop()``; MT5 errors are logged and retried."""
        log.info("engine_started", extra={"symbol": self.symbol.name, "mode": self.cfg.engine.execution_mode})
        while not stop():
            try:
                res = self.cycle()
                if res["new_signal"] or res["followups"] or res["alerts"]:
                    log.info("cycle", extra=res)
            except MT5Error as exc:
                log.error("cycle_mt5_error", extra={"error": str(exc)})
            except Exception as exc:  # keep the loop alive; the error is logged with context
                log.exception("cycle_failed", extra={"error": str(exc)})
            _time.sleep(self.live.poll_seconds)
