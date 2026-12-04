"""Telegram message texts (HTML). Follow-ups are sent as replies to the signal."""
from __future__ import annotations

import html

import pandas as pd

from ..strategy import lifecycle as lc
from ..strategy.entry import Signal

IST = "Asia/Kolkata"
KZ_NAME = {"london_kz": "London", "newyork_kz": "New York"}
MODE_NAME = {"bullish": "Uptrend · buy the dip", "bearish": "Downtrend · sell the rally",
             "sideways": "Range · fade the false breakout", "v1": "Sweep reversal",
             "london": "London breakout · H4 trend"}


def _px(x: float | None, digits: int) -> str:
    return "-" if x is None else f"{x:,.{digits}f}"


def signal_text(s: Signal, symbol: str, lots: float, risk_pct: float, digits: int = 2,
                expiry_minutes: int = 30, size_note: str = "", paper: bool = False) -> str:
    """The signal message. ``paper``: the account cannot take it (UNSIZABLE / combined-risk limit)."""
    head = "🟢 <b>BUY LIMIT</b>" if s.direction == 1 else "🔴 <b>SELL LIMIT</b>"
    if paper:
        head = "📝 <b>PAPER ONLY</b> · " + head
    p = lambda x: _px(x, digits)  # noqa: E731
    tps = [f"<b>TP1:</b> {p(s.tp1)} ({s.r_multiple(s.tp1):.1f}R) close 50%, then stop to breakeven",
           f"<b>TP2:</b> {p(s.tp2)} ({s.r_multiple(s.tp2):.1f}R)"]
    if s.tp3 is not None:
        tps.append(f"<b>TP3:</b> {p(s.tp3)} ({s.r_multiple(s.tp3):.1f}R)")
    local = s.time.tz_convert(IST)
    lines = [
        f"{head} {html.escape(symbol)}  ·  Grade {s.grade} ({s.score}/100)",
        f"<i>{MODE_NAME.get(s.strategy, s.strategy)}</i>",
        "",
        f"<b>Entry:</b> {p(s.entry)}",
        f"<b>Stop loss:</b> {p(s.stop_loss)}  ({s.risk:.2f} = 1R)",
        *tps,
        (f"<b>Size:</b> not tradable on this account. {html.escape(size_note)}" if paper else
         f"<b>Size:</b> {lots:g} lot ({risk_pct:g}% risk)" + (f"  ⚠️ {html.escape(size_note)}" if size_note else "")),
        f"<b>Valid for:</b> {expiry_minutes} min (until {(local + pd.Timedelta(minutes=expiry_minutes)):%H:%M} IST)",
        "",
        "<b>Why:</b>",
        *[f"• {html.escape(r, quote=False)}" for r in s.reasons],
        "",
        f"<i>{local:%d %b %H:%M} IST · {KZ_NAME.get(s.kill_zone, s.kill_zone)} session · signal only, "
        f"no trade was placed</i>",
    ]
    return "\n".join(lines)


def event_text(ev: lc.TradeEvent, s: Signal, digits: int = 2) -> str:
    """Follow-up message for a lifecycle event."""
    p = lambda x: _px(x, digits)  # noqa: E731
    be = s.entry + s.direction * s.spread
    side = "low" if s.direction == 1 else "high"
    return {
        lc.FILLED: f"✅ Filled at {p(s.entry)}",
        lc.TP1: f"🎯 TP1 hit (+{s.r_multiple(s.tp1):.1f}R). Close 50%, move stop to {p(be)}",
        lc.TP2: f"🎯 TP2 hit (+{s.r_multiple(s.tp2):.1f}R)" + (". Close 25%, TP3 left" if s.tp3 is not None else ". Trade closed"),
        lc.TP3: f"🏁 TP3 hit (+{s.r_multiple(s.tp3):.1f}R). Trade closed" if s.tp3 is not None else "TP3 hit",
        lc.STOP: "❌ Stopped out (−1R)",
        lc.BREAKEVEN: f"➖ Closed at breakeven after TP1 (total {ev.r:+.2f}R)",
        lc.TIME_STOP: f"⏱ Close at market ({p(ev.price)}): {(s.time_stop_candles or 24) * 5} min without TP1 "
                      f"({ev.r:+.2f}R)",
        lc.SESSION_END: f"🔔 Session over: close at market ({p(ev.price)}), {ev.r:+.2f}R",
        lc.EXPIRED: "⌛ Cancelled: not filled within 30 min",
        lc.CANCEL_TP1: "🚫 Cancelled: price reached TP1 before the entry filled",
        lc.CANCEL_SWEEP: f"🚫 Cancelled: price closed beyond the sweep {side}",
    }.get(ev.kind, ev.kind)


def news_alert_text(title: str, minutes: int, filled: bool) -> str:
    action = "Take profit or move the stop to breakeven" if filled else "Consider cancelling the pending order"
    return f"📰 {html.escape(title)} in {minutes} min. {action}."


def daily_summary_text(day: str, rows: list[dict], week_r: float) -> str:
    """rows: dicts with time, side, grade, outcome, r."""
    if not rows:
        body = ["No signals today."]
    else:
        body = [f"• {r['time']} {r['side']} {r['grade']}: {html.escape(r['outcome'])}"
                + (f" ({r['r']:+.2f}R)" if r.get("r") is not None else "") for r in rows]
    total = sum(r["r"] for r in rows if r.get("r") is not None)
    return "\n".join([f"📊 <b>Daily summary {day}</b>", *body, "",
                      f"Today: {total:+.2f}R · This week: {week_r:+.2f}R"])


# ------------------------------------------------------------------ London breakout mode
def london_setup_text(d, symbol: str, sizing: dict, risk_pct: float, digits: int = 2,
                      tested: bool = True) -> str:
    """Setup message sent when the Asian range closes (01:00 New York).

    ``d``: strategy.london.LondonDay; ``sizing``: side -> :class:`live.risk.SizingDecision`. Sides the
    account cannot take (UNSIZABLE / BLOCKED_OPEN_RISK) are shown as PAPER ONLY, stop unchanged.
    """
    p = lambda x: _px(x, digits)  # noqa: E731
    local = d.setup_time.tz_convert(IST)
    close_local = d.close_time.tz_convert(IST)
    trend = {"bullish": "bullish (buys only)", "bearish": "bearish (sells only)",
             "neutral": "neutral (both sides, first breakout wins)"}.get(d.trend, d.trend)
    paper_all = all(x.paper for x in sizing.values())
    lines = [("📝 <b>PAPER ONLY</b> · " if paper_all else "") + f"🟡 <b>LONDON BREAKOUT SETUP</b> {html.escape(symbol)}",
             f"<i>{MODE_NAME['london']}</i>", "",
             f"<b>Asian range:</b> {p(d.range_low)} – {p(d.range_high)} ({d.range_high - d.range_low:.2f})",
             f"<b>H4 trend:</b> {trend}", ""]
    for side, lvl in sorted(d.levels.items(), reverse=True):
        head = "🟢 <b>BUY STOP</b>" if side == 1 else "🔴 <b>SELL STOP</b>"
        lines.append(f"{head} {p(lvl.entry)}")
        tgt_r = abs(lvl.target - lvl.entry) / lvl.risk
        if lvl.tp1 is not None:
            lines.append(f"   Stop {p(lvl.stop)} ({lvl.risk:.2f} = 1R, other side of the range)")
            lines.append(f"   TP1 {p(lvl.tp1)} ({abs(lvl.tp1 - lvl.entry) / lvl.risk:g}R, close half) · "
                         f"TP2 {p(lvl.target)} ({tgt_r:g}R)")
        else:
            lines.append(f"   Stop {p(lvl.stop)} ({lvl.risk:.2f} = 1R, other side of the range) · "
                         f"Target {p(lvl.target)} ({tgt_r:g}R)")
        x = sizing[side]
        if x.executable:
            lines.append(f"   Size: {x.lots:g} lot ({risk_pct:g}% max risk, costs incl.)"
                         + (f" ⚠️ {html.escape(x.note)}" if x.note else ""))
            if lvl.tp1 is not None and x.lots < 0.02 - 1e-9:
                lines.append("   ⚠️ One minimum lot cannot be split at TP1: hold it to TP2 with the stop at entry.")
        else:
            lines.append(f"   📝 PAPER ONLY ({x.status}): not tradable on this account. {html.escape(x.note)}")
    lines.append("")
    if len(d.levels) == 2:
        lines.append("One cancels the other: when one side fills, cancel the other order.")
    else:
        other = "below " + p(d.range_low) if 1 in d.levels else "above " + p(d.range_high)
        lines.append(f"If price breaks {other} first, there is no trade today: cancel the order.")
    has_tp1 = any(lvl.tp1 is not None for lvl in d.levels.values())
    lines += [("At TP1 close half and move the stop to entry; the rest runs to TP2. " if has_tp1 else
               "Stop to breakeven at +1R. ") + "Close anything still open at "
              f"{close_local:%H:%M} IST on {close_local:%d %b} (16:00 New York).", ""]
    if not tested:
        lines += ["⚠️ <b>Settings differ from the tested version</b> (strategy.london in config): untested.", ""]
    lines.append(f"<i>{local:%d %b %H:%M} IST · paper signal, research stage (not validated) · "
                 f"no trade was placed</i>")
    return "\n".join(lines)


def london_event_text(ev, d, digits: int = 2) -> str:
    """Follow-up for a :class:`strategy.london.Event`."""
    from ..strategy import london as lb
    p = lambda x: _px(x, digits)  # noqa: E731
    side = "BUY" if d.side == 1 else "SELL"
    r = "" if ev.r is None else f"{ev.r:+.2f}R"
    return {
        lb.TRIGGERED: (f"✅ {side} triggered at {p(ev.price)} · stop {p(d.initial_stop)} · "
                       + (f"TP1 {p(d.tp1)} · TP2 {p(d.target)}. " if d.tp1 == d.tp1 else f"target {p(d.target)}. ")
                       + "Cancel the other order."),
        lb.PARTIAL: f"💰 TP1 hit at {p(ev.price)}: close half ({r} banked) and move the stop to entry. "
                    f"The rest runs to TP2 {p(d.target)}.",
        lb.BREAKEVEN: f"➖ +1R reached: move the stop to breakeven ({p(ev.price)})",
        lb.TARGET: f"🏁 {'TP2' if d.tp1 == d.tp1 else 'Target'} hit at {p(ev.price)} ({r} on the whole trade). Trade closed",
        lb.STOP: f"❌ Stopped out at {p(ev.price)} ({r})",
        lb.BE_STOP: (f"➖ Rest closed at entry after TP1 ({r} on the whole trade)" if d.partial_frac
                     else f"➖ Closed at breakeven ({r})"),
        lb.SESSION_CLOSE: f"🔔 16:00 New York: close {'the rest ' if d.partial_frac else ''}at market ({p(ev.price)}), "
                          f"{r}{' on the whole trade' if d.partial_frac else ''}",
        lb.CANCELLED: f"🚫 Cancelled: {html.escape(ev.note)}",
    }.get(ev.kind, ev.kind)


# ------------------------------------------------------------------ multi-strategy live mode (2026-12-01)
STRATEGY_LABEL = {"london": "London breakout", "pmh_breakout": "Previous-month high breakout",
                  "trend_pullback": "D1/H4 trend pullback"}
STRATEGY_SHORT = {"london": "LB", "pmh_breakout": "PMH", "trend_pullback": "TPB"}


def strategy_tag(strategy: str) -> str:
    """First line of every message of a strategy, so the owner always sees where it came from."""
    return f"🏷 <b>{html.escape(STRATEGY_LABEL.get(strategy, strategy))}</b>"


def _paper_head(paper: bool) -> str:
    return "📝 <b>PAPER ONLY</b> · " if paper else ""


def _ist(ts) -> pd.Timestamp:
    return pd.Timestamp(ts).tz_convert(IST)


def pmh_signal_text(r: dict, symbol: str, risk_pct: float, digits: int = 2, paper: bool = True) -> str:
    """New Strategy 3 signal from a breakout-store row (``breakout/store.py``)."""
    p = lambda x: _px(x, digits)  # noqa: E731
    entry = r.get("entry") or r.get("entry_est")
    stop = r.get("stop") or r.get("stop_est")
    tgt = r.get("target") or r.get("target_est")
    risk = abs(entry - stop) if entry is not None and stop is not None else None
    size = (f"<b>Size:</b> not tradable on this account. {html.escape(str(r.get('risk_reason') or ''))}" if paper
            else f"<b>Size:</b> {r.get('suggested_lots'):g} lot ({r.get('risk_pct')}% risk, max {risk_pct:g}%)")
    lines = [f"{_paper_head(paper)}🟢 <b>BUY</b> {html.escape(symbol)} · D1 breakout",
             "",
             f"<b>Breakout:</b> D1 {r['day']} closed {p(r['d1_close'])} above last month's high {p(r['breakout_level'])}",
             f"<b>Entry:</b> next M5 open after the daily close (about {p(entry)})",
             f"<b>Stop loss:</b> {p(stop)}" + (f" ({risk:.2f} = 1R, 1.5 x D1 ATR {r['atr']:.2f})" if risk else ""),
             (f"<b>Target:</b> {p(tgt)} ({r.get('rr') or 2:g}R)" if tgt else "<b>Target:</b> none (time exit)"),
             "<b>Time exit:</b> close after 5 sessions if neither is hit",
             size, "",
             f"<i>{_ist(r['signal_time']):%d %b %H:%M} IST · {html.escape(str(r.get('version') or ''))} · paper signal, "
             f"research stage (not validated) · no trade was placed</i>"]
    return "\n".join(lines)


def pmh_entry_text(r: dict, digits: int = 2) -> str:
    """Strategy 3 follow-up: the entry candle is known."""
    p = lambda x: _px(x, digits)  # noqa: E731
    tgt = f" · target {p(r['target'])}" if r.get("target") is not None else ""
    return f"✅ Entry at {p(r['entry'])} ({_ist(r['entry_time']):%d %b %H:%M} IST) · stop {p(r['stop'])}{tgt}"


def pmh_exit_text(r: dict, digits: int = 2) -> str:
    """Strategy 3 follow-up: the paper trade ended."""
    p = lambda x: _px(x, digits)  # noqa: E731
    rr = "" if r.get("paper_r") is None else f" ({float(r['paper_r']):+.2f}R)"
    px = p(r.get("paper_exit")) if r.get("paper_exit") is not None else "-"
    return {"tp_hit": f"🏁 Target hit at {px}{rr}. Trade closed",
            "sl_hit": f"❌ Stopped out at {px}{rr}",
            "expired": f"⏱ 5 sessions over: close at market ({px}){rr}",
            "signal_expired": "🚫 Spread stayed too wide for 15 min after the signal: signal expired, no trade.",
            }.get(r.get("paper_status"), str(r.get("paper_status")))


def tp_signal_text(sig, symbol: str, risk_pct: float, digits: int = 2) -> str:
    """New Strategy 4 signal (``trendpullback.rules.Signal``)."""
    p = lambda x: _px(x, digits)  # noqa: E731
    paper = not sig.executable
    size = (f"<b>Size:</b> not tradable on this account ({html.escape(sig.size_status)}): 0.01 lot would risk "
            f"{sig.min_lot_risk_pct:.2f}% (limit {risk_pct:g}%)" if paper
            else f"<b>Size:</b> {sig.lots:g} lot ({sig.risk_pct:.2f}% risk, max {risk_pct:g}%)")
    lines = [f"{_paper_head(paper)}🟢 <b>BUY</b> {html.escape(symbol)} · H4 pullback in a D1 uptrend",
             "",
             f"<b>Entry:</b> {p(sig.entry)} (ask at {_ist(sig.entry_bar_time):%H:%M} IST, the M5 open after the H4 close)",
             f"<b>Stop loss:</b> {p(sig.stop)} ({sig.r_price:.2f} = 1R, 1.5 x H4 ATR)",
             f"<b>Target:</b> {p(sig.tp)} (2R)" if sig.tp is not None else "<b>Target:</b> trailing",
             "Stop to breakeven at +1R · close by Friday 16:45 New York",
             f"<b>Skip if:</b> not entered by {_ist(sig.expiry_time):%H:%M} IST, or price is already more than "
             f"0.25R above the entry, or the stop was touched",
             size, "",
             "<b>Why:</b>",
             f"• D1 EMA50 {p(sig.ema_d1_fast)} > EMA200 {p(sig.ema_d1_slow)}",
             f"• H4 low {p(sig.low)} touched EMA20 {p(sig.ema_h4_fast)}, closed {p(sig.close)} above it and above "
             f"the previous high {p(sig.prev_high)}",
             "",
             f"<i>{_ist(sig.signal_time):%d %b %H:%M} IST · v{html.escape(sig.version)} · paper signal, research "
             f"stage (not validated) · no trade was placed</i>"]
    return "\n".join(lines)


def tp_breakeven_text(sig, digits: int = 2) -> str:
    """Strategy 4 follow-up: +1R reached."""
    return f"➖ +1R reached: move the stop to breakeven ({_px(sig.entry, digits)})"


def tp_exit_text(sig, digits: int = 2) -> str:
    """Strategy 4 follow-up: the paper trade ended."""
    t = sig.trade
    px = _px(t.exit_price, digits)
    rr = "" if t.r_multiple is None else f" ({t.r_multiple:+.2f}R)"
    return {"tp": f"🏁 Target hit at {px}{rr}. Trade closed",
            "stop": f"❌ Stopped out at {px}{rr}",
            "breakeven": f"➖ Closed at breakeven ({px}){rr}",
            "trail": f"🔒 Trailing stop hit at {px}{rr}",
            "weekend_close": f"🔔 Friday 16:45 New York: close at market ({px}){rr}",
            "max_hold": f"⏱ 30 H4 candles held: close at market ({px}){rr}",
            }.get(t.exit_reason or "", f"Closed at {px}{rr}")
