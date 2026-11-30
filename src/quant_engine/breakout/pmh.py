"""Strategy 3: XAUUSD previous-month high breakout (``pmh_breakout``, owner approval 2026-11-30).

It replaced the earlier ``prev_month_high`` strategy (Strategy A of the 2026-11-27 module). Every
parameter lives in ``config/pmh_breakout.yaml``. Approved decisions:

* **Level** = highest high of the previous completed calendar month of trading days (D1 candles
  built from M5, NY 17:00 day). The current month is never used. The level is frozen for the whole
  month and recorded once (:func:`pmh_levels`).
* **Breakout** = a completed D1 close strictly above ``level + min_break_distance``.
* **One signal per monthly level.** The first breakout of the month uses the level: it becomes a
  signal, or a blocked breakout (data invalid, ATR missing), or is ignored when the strategy still
  holds a position. Price staying above the level never produces another signal that month.
* **No re-entry after a failed breakout** in the baseline (``reclaim_mode: none``). Options, off by
  default: ``after_failure`` (only after a stop-loss) and ``after_close_below`` (after any exit),
  both need a D1 close at or below ``level - reclaim_buffer_atr x ATR`` before a new close above the
  level; at most ``max_reentries`` per month; labelled ``reentry1``, ``reentry2``...
* **Filters** (all off by default) reject a breakout candle but do not use up the level, so a later
  D1 close above the level the same month may still pass. ``two_closes`` needs two consecutive
  closes above the level; the signal is generated at the second close.
* **Entry** at the next M5 open; **spread at most $0.50**; when it is wider, wait up to 15 minutes
  for an M5 candle with an acceptable spread, else the signal **expires** (recorded, not traded).
* **Stop** entry - 1.5 x D1 ATR(14); **target** 2R; **max hold** 5 sessions; break-even and
  trailing are built but **disabled** (stops only ever move up when enabled).
* Signal keys: ``pmh_breakout:<version>:<YYYY-MM>:<label>`` (UNIQUE in the store).

Only completed D1 candles are used; every decision on day *d* uses rows up to *d* only.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..logging_setup import get_logger
from .config import BreakoutConfig, PMHConfig
from .rules import daily_atr, prev_month_high
from .state import CONFIRMED, SIGNAL, WAITING_FRESH, BreakoutStateMachine
from .trade import NO_FILL, OPEN, M5Arrays, StopManagement, TradeCosts, TradeResult, simulate_long

log = get_logger(__name__)
SIGNAL_EXPIRED = "signal_expired"
STRATEGY_ID = "pmh_breakout"


def pmh_levels(d1: pd.DataFrame, min_days: int = 15) -> list[dict]:
    """One record per month of the data: the level that month's closes are compared with."""
    if d1.empty:
        return []
    days = pd.DatetimeIndex(d1["day"])
    month = days.to_period("M")
    df = pd.DataFrame({"m": month, "day": days, "h": d1["high"].to_numpy(float),
                       "ok": d1["complete"].to_numpy(bool)})
    lvl, note = prev_month_high(d1, min_days)
    out = []
    for m in month.unique():
        src = df[df["m"] == m - 1]
        i = int(np.argmax(month == m))
        valid = bool(np.isfinite(lvl[i]))
        out.append({"strategy_id": STRATEGY_ID, "month": str(m), "source_month": str(m - 1),
                    "value": float(lvl[i]) if valid else None,
                    "high_day": src.loc[src["h"].idxmax(), "day"].strftime("%Y-%m-%d") if len(src) else None,
                    "n_days": int(len(src)), "complete_days": int(src["ok"].sum()) if len(src) else 0,
                    "valid": valid, "reason": "" if valid else str(note[i])})
    return out


def _rolling_prev(x: np.ndarray, n: int, fn: str) -> np.ndarray:
    """Statistic of the ``n`` rows before each row (row itself excluded)."""
    s = pd.Series(x).shift(1).rolling(n, min_periods=n)
    return (s.mean() if fn == "mean" else s.median()).to_numpy()


@dataclass(frozen=True)
class PMHStrategy:
    """Strategy 3 with its own replay (:meth:`run`), used through :func:`.scan.scan`."""

    params: PMHConfig
    id: str = STRATEGY_ID
    priority: str = "primary"
    side: int = 1

    @property
    def name(self) -> str:
        return "Strategy 3 · Previous-Month High Breakout"

    @property
    def version(self) -> str:
        return self.params.version

    level_name = "highest high of the previous completed calendar month (trading days), frozen for the month"

    @property
    def reset_rules(self) -> str:
        p = self.params
        base = "one signal per monthly level (the first D1 close above the level uses it)"
        if p.reclaim_mode == "none":
            return base + "; no re-entry after a failed breakout"
        why = "a stop-loss" if p.reclaim_mode == "after_failure" else "any exit"
        return (base + f"; re-entry allowed after {why} once a D1 close is at or below the level - "
                f"{p.reclaim_buffer_atr:g} x ATR, at most {p.max_reentries} per month")

    def levels(self, d1: pd.DataFrame, cfg: BreakoutConfig) -> tuple[np.ndarray, np.ndarray]:
        return prev_month_high(d1, cfg.daily.min_days_in_month)

    def with_params(self, **changes) -> "PMHStrategy":
        return PMHStrategy(self.params.model_copy(update=changes))

    def describe(self) -> dict:
        p = self.params
        tgt = f"entry + {p.target_r:g} x initial risk" if p.target_r is not None else "no fixed target"
        mg = []
        if p.be_enabled:
            mg.append(f"break-even (+{p.be_offset_r:g}R) after +{p.be_trigger_r:g}R")
        if p.trail_enabled:
            mg.append(f"trail {p.trail_atr_mult:g} x ATR from +{p.trail_start_r:g}R at D1 closes")
        return {"id": self.id, "version": self.version, "name": self.name, "priority": self.priority,
                "direction": "BUY", "level": self.level_name,
                "entry": (f"BUY at the next M5 open after the breakout D1 close; spread at most {p.max_spread:.2f}, "
                          f"else wait up to {p.entry_wait_minutes:g} minutes, then the signal expires"),
                "stop_loss": f"entry - {p.stop_atr_mult:g} x D1 ATR({p.atr_period}) (ATR includes the breakout candle)",
                "take_profit": tgt,
                "exit": (f"stop or target, else close at the end of trading session {p.max_sessions} (entry session = 1); "
                         "stop first when both are touched in one M5 candle; "
                         + ("; ".join(mg) if mg else "break-even and trailing disabled")),
                "reset": self.reset_rules, "params": p.model_dump(exclude={"enabled"}), "rule_hash": p.rule_hash()}

    # ------------------------------------------------------------------ filters
    def _filter_arrays(self, d1: pd.DataFrame, atr: np.ndarray) -> dict:
        f = self.params.filters
        close = d1["close"].to_numpy(float)
        out = {"sma": pd.Series(close).rolling(f.sma_period, min_periods=f.sma_period).mean().to_numpy(),
               "atr_long": pd.Series(atr).rolling(f.atr_regime_long_period, min_periods=f.atr_regime_long_period).mean().to_numpy()}
        tv = d1["tick_volume"].to_numpy(float) if "tick_volume" in d1 else np.full(len(d1), np.nan)
        sp = d1["spread_median"].to_numpy(float) if "spread_median" in d1 else np.full(len(d1), np.nan)
        out.update(tv=tv, tv_avg=_rolling_prev(tv, f.tick_volume_days, "mean"),
                   sp=sp, sp_med=_rolling_prev(sp, f.spread_regime_days, "median"))
        return out

    def _filters(self, d1: pd.DataFrame, i: int, lvl: float, atr: float, fa: dict) -> list[dict]:
        """Enabled filters at D1 row ``i`` (empty list when all are off). Unknown inputs fail the filter."""
        f, res = self.params.filters, []
        c, h, lo = (float(d1[k].iat[i]) for k in ("close", "high", "low"))

        def add(name: str, ok: bool, detail: str) -> None:
            res.append({"filter": name, "ok": bool(ok), "detail": detail})

        if f.sma200_enabled:
            v = fa["sma"][i]
            add("close above SMA", np.isfinite(v) and c > v, f"close {c:.2f} vs SMA({f.sma_period}) {v:.2f}")
        if f.break_distance_enabled:
            d = (c - lvl) / atr if atr > 0 else np.nan
            add("break distance", np.isfinite(d) and f.break_distance_min_atr <= d <= f.break_distance_max_atr,
                f"(close - level) / ATR = {d:.2f}, allowed {f.break_distance_min_atr:g}-{f.break_distance_max_atr:g}")
        if f.atr_regime_enabled:
            v = fa["atr_long"][i]
            q = atr / v if np.isfinite(v) and v > 0 else np.nan
            add("ATR regime", np.isfinite(q) and f.atr_regime_min <= q <= f.atr_regime_max,
                f"ATR / ATR avg({f.atr_regime_long_period}) = {q:.2f}, allowed {f.atr_regime_min:g}-{f.atr_regime_max:g}")
        if f.tick_volume_enabled:
            v, a = fa["tv"][i], fa["tv_avg"][i]
            add("tick volume", np.isfinite(v) and np.isfinite(a) and v >= f.tick_volume_mult * a,
                f"tick volume {v:.0f} vs {f.tick_volume_mult:g} x avg of {f.tick_volume_days} days {a:.0f}")
        if f.spread_regime_enabled:
            v, a = fa["sp"][i], fa["sp_med"][i]
            add("spread regime", np.isfinite(v) and np.isfinite(a) and v <= f.spread_regime_mult * a,
                f"D1 median spread {v:.2f} vs {f.spread_regime_mult:g} x median of {f.spread_regime_days} days {a:.2f}")
        if f.false_breakout_mode == "close_buffer":
            add("close buffer", c > lvl + f.close_buffer_atr * atr,
                f"close {c:.2f} vs level + {f.close_buffer_atr:g} x ATR = {lvl + f.close_buffer_atr * atr:.2f}")
        elif f.false_breakout_mode == "close_location":
            loc = (c - lo) / (h - lo) if h > lo else np.nan
            add("close location", np.isfinite(loc) and loc >= f.close_location_min,
                f"close in the top {100 * (1 - f.close_location_min):.0f}% of the D1 range (location {loc:.2f})")
        return res

    # ------------------------------------------------------------------ replay
    def run(self, d1: pd.DataFrame, m: M5Arrays, cfg: BreakoutConfig, costs: TradeCosts,
            as_of: pd.Timestamp | None = None, snapshot_days: int = 25):
        """Replay Strategy 3 over the final D1 candles (same inputs as :func:`.scan.scan`)."""
        from .scan import BLOCKED, GENERATED, IGNORED, ScanResult, _checks, _event

        p = self.params
        levels, notes = self.levels(d1, cfg)
        atr = daily_atr(d1, p.atr_period)
        fa = self._filter_arrays(d1, atr)
        manage = None
        if p.be_enabled or p.trail_enabled:
            manage = StopManagement(be_trigger_r=p.be_trigger_r if p.be_enabled else None, be_offset_r=p.be_offset_r,
                                    trail_start_r=p.trail_start_r if p.trail_enabled else None,
                                    trail_atr_mult=p.trail_atr_mult)
        sm = BreakoutStateMachine("new_month")
        events, decisions = [], []
        end = pd.Timestamp(as_of) if as_of is not None else (
            m.t[-1] + pd.Timedelta(minutes=5) if len(m.t) else pd.Timestamp.now(tz="UTC"))
        days = pd.DatetimeIndex(d1["day"])
        closes = d1["close"].to_numpy(float)
        ctimes, complete = pd.DatetimeIndex(d1["close_time"]), d1["complete"].to_numpy(bool)
        active: TradeResult | None = None
        cur_month = None
        level_used = False        # the month's single initial signal has been used
        failed = False            # a reclaim is possible (see reclaim_mode)
        reclaim_armed = False
        reentries = 0
        pending_two = False       # two_closes: first close above the level seen yesterday

        def advance(t: pd.Timestamp) -> None:
            nonlocal active, failed
            if active is None:
                return
            if sm.state == SIGNAL and active.entry_time is not None and active.entry_time <= t:
                sm.entry_filled(active.entry_time)
            if active.exit_time is not None and active.exit_time <= t:
                if sm.state == SIGNAL:
                    sm.entry_filled(active.entry_time)
                sm.position_closed(active.exit_time, active.status)
                if p.reclaim_mode == "after_failure" and active.status == "sl_hit":
                    failed = True
                elif p.reclaim_mode == "after_close_below":
                    failed = True
                active = None

        for i in range(len(d1)):
            t, day = ctimes[i], days[i]
            advance(t)
            month = day.to_period("M")
            in_pos = active is not None
            if month != cur_month:
                if cur_month is not None:        # not armed at the start of the data
                    sm._arm(t, f"new month {month}: new level", in_pos)
                level_used, failed, reclaim_armed, reentries, pending_two = False, False, False, 0, False
                if cur_month is None:
                    level_used = True            # first month of the data: wait for the next month
                cur_month = month
            lvl = float(levels[i])
            eff = lvl + p.min_break_distance
            c, a = float(closes[i]), float(atr[i])
            dec = {"strategy_id": self.id, "day": f"{day:%Y-%m-%d}", "month": str(month),
                   "close_time": t.isoformat(), "level": None if not np.isfinite(lvl) else round(lvl, 3),
                   "effective_level": None if not np.isfinite(eff) else round(eff, 3), "close": round(c, 3),
                   "atr": None if not np.isfinite(a) else round(a, 3), "in_position": in_pos, "label": "",
                   "action": "", "reason": ""}
            decisions.append(dec)
            if not np.isfinite(lvl):
                dec.update(action="no_level", reason=str(notes[i]))
                continue
            # reclaim arming: a close back at/below level - buffer x ATR after a failed breakout
            if (p.reclaim_mode != "none" and failed and not in_pos and not reclaim_armed
                    and reentries < p.max_reentries and np.isfinite(a) and c <= lvl - p.reclaim_buffer_atr * a):
                reclaim_armed, failed = True, False
                sm._arm(t, f"reclaim: D1 close {c:.2f} <= level - {p.reclaim_buffer_atr:g} x ATR", in_pos)
                dec.update(action="reclaim_armed", reason=f"close {c:.2f} <= {lvl - p.reclaim_buffer_atr * a:.2f}")
                continue
            if c <= eff:
                if pending_two:
                    pending_two = False
                    dec.update(action="filtered", reason="two closes: second D1 close not above the level")
                else:
                    dec.update(action="below_level", reason=f"close {c:.2f} <= {eff:.2f}")
                continue
            # close above the (effective) level
            initial = not level_used
            if not initial and not reclaim_armed:
                dec.update(action="above_level_used", reason="the level of this month was already used"
                           + ("" if p.reclaim_mode == "none" else " and no reclaim is armed"))
                continue
            label = "initial" if initial else f"reentry{reentries + 1}"
            dec["label"] = label
            if in_pos:     # one position per strategy: the breakout is used up but not traded
                level_used = True if initial else level_used
                if not initial:
                    reclaim_armed, reentries = False, reentries + 1
                sm.armed = False
                sm.history.append((t, sm.state, sm.state, "breakout ignored: position active"))
                ev = _event(IGNORED, self, d1, i, lvl, notes[i], atr, snapshot_days,
                            [{"check": "no conflicting position", "ok": False,
                              "detail": "strategy already has a pending/active position"}])
                self._key(ev, month, label)
                events.append(ev)
                dec.update(action="breakout_ignored", reason="strategy already has a position")
                continue
            flt = self._filters(d1, i, lvl, a, fa) if np.isfinite(a) and a > 0 else []
            if any(not x["ok"] for x in flt):
                dec.update(action="filtered", reason="; ".join(x["detail"] for x in flt if not x["ok"]))
                continue
            if p.filters.false_breakout_mode == "two_closes" and not pending_two:
                pending_two = True
                dec.update(action="awaiting_confirmation", reason="two closes: waiting for a second D1 close above")
                continue
            pending_two = False
            # breakout: uses up the level (or the reclaim)
            if initial:
                level_used = True
            else:
                reclaim_armed, reentries = False, reentries + 1
            sm.armed = False
            sm._go(t, CONFIRMED, f"D1 close {c:.2f} > level {eff:.2f}")
            checks = _checks(d1, i, lvl, a, complete[i], cfg)
            ev = _event(GENERATED, self, d1, i, lvl, notes[i], atr, snapshot_days, checks)
            self._key(ev, month, label)
            ev.filters = {"enabled": flt}
            if any(x["ok"] is False for x in checks):
                ev.kind = BLOCKED
                sm.checks_failed(t, "; ".join(ev.failed_checks))
                events.append(ev)
                dec.update(action="breakout_blocked", reason="; ".join(ev.failed_checks))
                continue
            tr = simulate_long(m, t, a, p.stop_atr_mult, p.target_r, p.max_sessions, costs,
                               max_spread=p.max_spread, entry_wait_minutes=p.entry_wait_minutes,
                               manage=manage, session_atr=atr)
            ev.trade = tr
            if tr.status == NO_FILL and tr.note.startswith("signal expired"):
                tr.status = SIGNAL_EXPIRED
                ev.checks.append({"check": f"spread within {p.max_spread:.2f}", "ok": False, "detail": tr.note})
                sm.signal_generated(t)
                sm._go(tr.entry_time or t, WAITING_FRESH, "signal expired: " + tr.note)
                dec.update(action="signal_expired", reason=tr.note)
            elif tr.status == NO_FILL and tr.entry_idx >= 0:
                ev.kind = BLOCKED
                ev.checks.append({"check": "entry candle checks", "ok": False, "detail": tr.note})
                sm.checks_failed(t, tr.note)
                dec.update(action="breakout_blocked", reason=tr.note)
            else:
                ok = tr.status != NO_FILL
                ev.checks.append({"check": f"spread within {p.max_spread:.2f}", "ok": True if ok else None,
                                  "detail": f"spread {tr.spread:.2f} at {tr.entry_time:%Y-%m-%d %H:%M} UTC" if ok
                                  else "checked when the entry candle opens (waits up to "
                                       f"{p.entry_wait_minutes:g} minutes)"})
                ev.checks.append({"check": "stop and target on the correct side", "ok": True if ok else None,
                                  "detail": f"stop {tr.stop:.2f} < entry {tr.entry:.2f}"
                                            + (f" < target {tr.target:.2f}" if p.target_r is not None else "")
                                  if ok else "checked when the entry candle opens"})
                sm.signal_generated(t)
                active = tr
                dec.update(action="signal", reason=f"close {c:.2f} > {eff:.2f}")
            ev.explanation = self.explain(ev)
            events.append(ev)
            log.debug("pmh_breakout_signal", extra={"key": ev.key, "kind": ev.kind, "status": tr.status})
        advance(end)
        if active is not None and active.status == OPEN and active.entry_time is not None and sm.state == SIGNAL:
            sm.entry_filled(active.entry_time)
        out = ScanResult(self, d1, levels, atr, events, sm, end)
        out.decisions = decisions
        out.level_records = pmh_levels(d1, cfg.daily.min_days_in_month)
        return out

    def _key(self, ev, month: pd.Period, label: str) -> None:
        ev.key = f"{self.id}:{self.version}:{month}:{label}"
        ev.label = label

    def explain(self, ev) -> str:
        """Plain-language reason for a Strategy 3 signal."""
        p, t = self.params, ev.trade
        src = (ev.day.to_period("M") - 1).strftime("%B %Y")
        txt = (f"{self.name} ({ev.label}): the D1 candle of {ev.day:%a %d %b %Y} closed at {ev.d1_close:.2f}, "
               f"{ev.d1_close - ev.level:.2f} above the highest high of {src} ({ev.level:.2f}"
               + (f", plus the minimum break distance {p.min_break_distance:g}" if p.min_break_distance else "")
               + f"). The candle was final at {ev.signal_time:%Y-%m-%d %H:%M} UTC. This uses the level of "
               f"{ev.day:%B %Y}: no further signal this month"
               + ("" if p.reclaim_mode == "none" else " unless a reclaim is armed") + ". "
               f"D1 ATR({p.atr_period}) = {ev.atr:.2f}, so the stop is {p.stop_atr_mult:g} x ATR = "
               f"{p.stop_atr_mult * ev.atr:.2f} below entry"
               + (f" and the target {p.target_r:g}R above it. " if p.target_r is not None else " (no fixed target). "))
        if t is not None and t.status == SIGNAL_EXPIRED:
            txt += f"The signal expired: {t.note}. "
        elif t is not None and t.entry_time is not None and t.status != NO_FILL:
            txt += (f"Entry at the M5 open {t.entry_time:%Y-%m-%d %H:%M} UTC: bid {t.entry_bid:.2f} + spread "
                    f"{t.spread:.2f} + slippage = {t.entry:.2f}; stop {t.stop:.2f}"
                    + (f"; target {t.target:.2f}. " if p.target_r is not None else ". "))
        else:
            txt += (f"Entry will be the next M5 open if its spread is at most {p.max_spread:.2f} "
                    f"(else wait up to {p.entry_wait_minutes:g} minutes). ")
        txt += f"If neither is hit, the trade closes at the end of trading session {p.max_sessions}."
        return txt
