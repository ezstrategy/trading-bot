"""Trend pullback: entry rules, owner decisions of 2026-11-30, duplicates, no look-ahead."""
import logging

import pandas as pd
import pytest

from quant_engine.trendpullback import scan

from .trendpullback_helpers import Builder, cfg_small


def _reasons(res):
    return [r.reason for r in res.rejections]


def basic(signal_at: int = 63, **cfg_over):
    """Uptrend, 2-candle dip, then a same-candle touch + break of the previous high."""
    b = Builder()
    b.trend(signal_at - 2)
    b.dip(2)
    i = b.signal_candle()
    assert i == signal_at
    return b, i, cfg_small(**cfg_over)


# ------------------------------------------------------------------ baseline signal
def test_baseline_signal_fields():
    b, i, cfg = basic()
    res = scan(b.m5(), cfg)
    assert res.counts.get("signal") == 1
    s = res.signals[0]
    t = b.close_time_of(i)
    assert s.candle_close == t and s.signal_time == t
    assert s.entry_bar_time == t                           # next M5 open (slot 3, no break)
    entry_bar = b.m5().set_index("time").loc[t]
    assert s.spread == pytest.approx(0.08)
    assert s.entry == pytest.approx(entry_bar["open"] + 0.08)  # ask = bid open + spread
    assert s.stop == pytest.approx(s.entry - 1.5 * s.atr, abs=1e-4)
    assert s.tp == pytest.approx(s.entry + 2 * (s.entry - s.stop), abs=1e-4)
    assert s.direction == "BUY" and s.key.startswith("trend_pullback|1.0.0|BUY|")
    assert s.close > s.prev_high and s.low <= s.ema_h4_fast < s.close
    assert s.ema_d1_fast > s.ema_d1_slow and s.ema_h4_fast > s.ema_h4_slow
    assert "touched EMA5" in s.reason
    assert s.expiry_time == t + pd.Timedelta(minutes=60)
    assert set(s.filters) == {"d1_ema200_slope", "h4_trend_strength", "adx", "rsi", "atr_volatility",
                              "min_pullback_depth", "relative_spread"}


def test_signals_are_buy_only():
    b, _, cfg = basic()
    assert {s.direction for s in scan(b.m5(), cfg).signals} == {"BUY"}


# ------------------------------------------------------------------ decision 1: same candle
def _touch_then_break():
    b = Builder()
    b.trend(61)
    o = b.closes[-1]
    c = o - 1.0                                            # T: closes below previous high
    e = b.fast_ema_with(c)
    t_idx = b.add(o, o + 0.5, min(e - 0.05, c - 0.1), c)
    o2 = b.closes[-1]
    c2 = b.candles[-1][1] + 1.0                            # C: closes above T's high...
    assert o2 - 0.5 > b.fast_ema_with(c2)                  # ...but its low never touches EMA
    c_idx = b.add(o2, c2 + 0.5, o2 - 0.5, c2)
    return b, t_idx, c_idx


def test_decision1_touch_on_previous_candle_does_not_qualify():
    b, t_idx, c_idx = _touch_then_break()
    res = scan(b.m5(), cfg_small())
    assert res.signals == []
    assert res.counts.get("no_touch", 0) >= 1
    assert any(r.reason == "no_break_prev_high" and r.time == b.close_time_of(t_idx) for r in res.rejections)


def test_touch_window_alternative_exists_but_is_not_default():
    b, _, c_idx = _touch_then_break()
    res = scan(b.m5(), cfg_small(setup={"touch_lookback_bars": 1}))
    assert [s.candle_close for s in res.signals] == [b.close_time_of(c_idx)]


def test_low_exactly_on_ema_counts_as_touch():
    b = Builder()
    b.trend(61)
    b.dip(2)
    b.signal_candle(touch_gap=0.0)
    assert scan(b.m5(), cfg_small()).counts.get("signal") == 1


def test_low_above_ema_is_not_a_touch():
    b = Builder()
    b.trend(61)
    b.dip(2)
    prev_high = b.candles[-1][1]
    c = prev_high + 1.0
    e = b.fast_ema_with(c)
    o = max(b.closes[-1], e + 0.1)
    b.add(o, c + 0.5, e + 0.05, c)                         # low 0.05 above the EMA
    res = scan(b.m5(), cfg_small())
    assert res.signals == [] and res.counts.get("no_touch", 0) > 0


def test_close_equal_to_previous_high_is_not_a_break():
    b = Builder()
    b.trend(61)
    b.dip(2)
    b.signal_candle(close_above=0.0)
    res = scan(b.m5(), cfg_small())
    assert res.signals == [] and "no_break_prev_high" in _reasons(res)


def test_close_must_be_above_ema20():
    b = Builder()
    b.trend(61)
    o = b.closes[-1]
    c = o - 30                                             # closes far below the EMA
    b.add(o, o + 0.5, c - 0.5, c)
    res = scan(b.m5(), cfg_small())
    assert res.signals == [] and "no_reclaim" in _reasons(res)


# ------------------------------------------------------------------ D1 trend
def test_bearish_d1_trend_blocks_signal():
    b = Builder(price=3000)
    b.trend(120, step=-5)                                  # 20 days down
    b.trend(16, step=5)                                    # short H4 rally
    b.dip(2)
    b.signal_candle()
    cfg = cfg_small(ema={"d1_fast": 5, "d1_slow": 10})
    res = scan(b.m5(), cfg)
    assert res.signals == []
    assert any(r in ("trend_not_bull", "trend_lost") for r in _reasons(res))


def test_d1_trend_uses_only_completed_days():
    b, i, cfg = basic()
    s = scan(b.m5(), cfg).signals[0]
    d1 = scan(b.m5(), cfg).d1
    used = d1.loc[d1["close_time"] <= s.signal_time].iloc[-1]
    assert s.ema_d1_fast == pytest.approx(used["ema_fast"], abs=1e-4)


# ------------------------------------------------------------------ duplicates and re-arm
def test_second_qualifying_candle_in_same_pullback_is_duplicate():
    b, i, cfg = basic()
    b.signal_candle()
    res = scan(b.m5(), cfg)
    assert res.counts.get("signal") == 1
    assert "duplicate" in _reasons(res)


def test_new_pullback_after_rearm_gives_a_new_signal():
    b, i, cfg = basic()
    b.away(5, step=8)                                      # trade reaches 2R, price leaves the EMA
    b.dip(2)
    b.signal_candle()
    res = scan(b.m5(), cfg)
    assert res.counts.get("signal") == 2
    assert res.signals[0].trade.exit_reason == "tp"
    assert res.signals[0].key != res.signals[1].key


def test_no_new_signal_while_previous_trade_is_open():
    b, i, cfg = basic(risk={"tp_r": 50, "breakeven": {"enabled": False}, "close_before_weekend": False})
    b.away(4)
    b.dip(2)
    b.signal_candle()
    res = scan(b.m5(), cfg)
    assert res.counts.get("signal") == 1 and "already_in_trade" in _reasons(res)


# ------------------------------------------------------------------ entry timing
def test_friday_close_confirmation_is_weekend_gap():
    b, i, cfg = basic(signal_at=59)                        # slot 5 of a Friday
    res = scan(b.m5(), cfg)
    assert res.signals == [] and "weekend_gap" in _reasons(res)


def test_daily_break_entry_at_reopen_within_65_minutes():
    b, i, cfg = basic(signal_at=65)                        # slot 5 of a Monday: closes 17:00 NY
    s = scan(b.m5(), cfg).signals[0]
    assert s.entry_bar_time - s.signal_time == pd.Timedelta(hours=1)


def test_missing_entry_bar_is_rejected_not_filled():
    b, i, cfg = basic()
    res = scan(b.m5(tail_candles=0), cfg)
    assert res.signals == [] and "missing_entry_bar" in _reasons(res)


def test_entry_bar_not_yet_open_is_left_pending_in_live_mode():
    b, i, cfg = basic()
    m5 = b.m5(tail_candles=0)
    res = scan(m5, cfg, now=b.close_time_of(i) + pd.Timedelta(minutes=2))
    assert res.signals == [] and res.counts.get("pending_entry_bar") == 1
    assert "missing_entry_bar" not in _reasons(res)


# ------------------------------------------------------------------ data guards
def test_thin_confirmation_candle_is_rejected():
    b, i, cfg = basic(signal_at=66, setup={"h4_min_m5_bars": 48})   # slot 0 has only 36 M5 bars
    res = scan(b.m5(), cfg)
    assert res.signals == [] and "thin_candle" in _reasons(res)


def test_missing_previous_h4_is_incomplete_data():
    b = Builder()
    b.trend(61)
    b.dip(2)
    i = b.signal_candle(touch_gap=3.0)                     # still touches without the missing candle
    cfg = cfg_small()
    m5 = b.m5()
    prev = b.time_of(i - 1)
    m5 = m5.loc[(m5["time"] < prev) | (m5["time"] >= prev + pd.Timedelta(hours=4))]
    res = scan(m5, cfg)
    assert res.signals == [] and "incomplete_data" in _reasons(res)


def test_wide_spread_rejected_and_spread_floored_at_008():
    b, i, cfg = basic()
    assert "spread_wide" in _reasons(scan(b.m5(tail_spread=50), cfg))
    s = scan(b.m5(tail_spread=2), cfg).signals[0]
    assert s.spread == pytest.approx(0.08)


# ------------------------------------------------------------------ filters
def test_filters_off_by_default_and_reject_when_switched_on():
    b, i, cfg = basic()
    assert cfg.filters.enabled_names() == []
    res = scan(b.m5(), cfg_small(filters={"rsi": {"enabled": True, "min": 98, "max": 99}}))
    assert res.signals == [] and "filter_rsi" in _reasons(res)
    res = scan(b.m5(), cfg_small(filters={"h4_trend_strength": {"enabled": True, "min_ema_gap_atr": 0.0}}))
    assert res.counts.get("signal") == 1


# ------------------------------------------------------------------ sizing decisions
def test_500_account_atr_stop_is_unsizable_paper_signal_and_stop_not_tightened():
    b, i, cfg = basic()
    s = scan(b.m5(), cfg).signals[0]
    assert s.size_status == "UNSIZABLE" and not s.executable and s.lots == 0.0
    assert s.min_lot_risk_pct > 0.5
    assert s.stop == pytest.approx(s.entry - 1.5 * s.atr, abs=1e-4)   # stop unchanged
    assert "UNSIZABLE" in s.reason


def test_larger_account_is_executable_and_combined_cap_blocks_above_1pct():
    b, i, _ = basic()
    cfg = cfg_small(account={"balance": 100000})
    s = scan(b.m5(), cfg).signals[0]
    assert s.executable and s.size_status == "EXECUTABLE" and s.risk_pct <= 0.5
    reduced = scan(b.m5(), cfg, open_risk_money=700.0).signals[0]      # 0.7% already open
    assert reduced.executable and reduced.risk_pct <= 0.3 + 1e-9        # only the head-room is used
    blocked = scan(b.m5(), cfg, open_risk_money=1000.0).signals[0]     # 1% already open
    assert blocked.size_status == "BLOCKED_OPEN_RISK" and not blocked.executable
    assert blocked.stop == s.stop == reduced.stop                       # stop never moved


# ------------------------------------------------------------------ no look-ahead
def _decision(s):
    return (s.key, s.signal_time, round(s.entry, 5), round(s.stop, 5), s.tp)


def test_truncating_future_data_never_changes_past_decisions():
    b, i, cfg = basic()
    b.away(5, step=8)
    b.dip(2)
    b.signal_candle()
    b.trend(6)
    m5 = b.m5()
    full = scan(m5, cfg)
    assert len(full.signals) == 2
    for k in range(40, len(b.candles) + 1):
        now = b.close_time_of(k - 1) + pd.Timedelta(minutes=7)
        part = scan(m5, cfg, now=now)
        expect = [_decision(s) for s in full.signals if s.entry_bar_time <= now]
        assert [_decision(s) for s in part.signals] == expect
        assert (part.h4["close_time"] <= now).all()


def test_changing_future_prices_does_not_change_past_signal():
    b, i, cfg = basic()
    m5 = b.m5(tail_candles=6)
    altered = m5.copy()
    later = altered["time"] >= b.close_time_of(i) + pd.Timedelta(hours=4)
    altered.loc[later, ["open", "high", "low", "close"]] += 500
    a = scan(m5, cfg).signals[0]
    c = scan(altered, cfg).signals[0]
    assert _decision(a) == _decision(c)


def test_forming_h4_candle_cannot_trigger_a_signal():
    b, i, cfg = basic()
    m5 = b.m5()
    mid = b.time_of(i) + pd.Timedelta(hours=3, minutes=55)       # signal candle still forming
    assert scan(m5, cfg, now=mid).signals == []


# ------------------------------------------------------------------ logging
class _Grab(logging.Handler):
    def __init__(self):
        super().__init__()
        self.events = []

    def emit(self, record):
        self.events.append(record.getMessage())


def test_logs_trend_state_pullback_and_signal():
    b, i, cfg = basic()
    lg = logging.getLogger("quant_engine.trendpullback.rules")
    h = _Grab()
    lg.addHandler(h)
    lg.setLevel(logging.DEBUG)
    try:
        scan(b.m5(), cfg)
    finally:
        lg.removeHandler(h)
    for ev in ("tp_trend_state", "tp_pullback_detected", "tp_confirmation", "tp_signal"):
        assert ev in h.events
