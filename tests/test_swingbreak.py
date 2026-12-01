"""swingbreak (Strategy 2): config decisions, M30 bars, swing confirmation, breakout rules, no
look-ahead, trade management, sizing, store, service and the historical runner. No MT5 needed."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import yaml

from quant_engine import cli
from quant_engine.instruments import load_instruments
from quant_engine.swingbreak.backtest import run_backtest, write_report
from quant_engine.swingbreak.bars import build_m30, gap_flags
from quant_engine.swingbreak.config import SwingbreakConfig, SwingSettings, load_swingbreak_config
from quant_engine.swingbreak.manage import (BE, FRIDAY, MAX_HOLD, SL, TP, Costs, M5Arrays, friday_cutoff,
                                            simulate_buy)
from quant_engine.swingbreak.risk import CAP, EXECUTABLE, UNSIZABLE, size_signal
from quant_engine.swingbreak.rules import PENDING, REJECTED, SIGNAL, scan
from quant_engine.swingbreak.swings import CONFIRMED, find_swings, known_at
from quant_engine.swingbreak.store import EXPIRED, SwingbreakStore

from .swingbreak_helpers import bar, flat, m5_from_m30, peak_series, random_walk, slots

M30 = pd.Timedelta(minutes=30)


@pytest.fixture
def cfg() -> SwingbreakConfig:
    return SwingbreakConfig()


@pytest.fixture
def spec():
    return load_instruments("config").get()


def m30_of(m5):
    return build_m30(m5)[0]


# --------------------------------------------------------------------------- config / decisions
def test_defaults_are_the_owner_decisions(cfg):
    assert cfg.swings.left == 12 and cfg.swings.right == 12
    assert cfg.swings.level_selection == "most_recent"          # decision 1
    assert cfg.exits.tp_r == 3.0 and cfg.exits.trailing.enabled is False   # decision 2
    assert cfg.exits.max_hold_hours == 24                         # decision 3: overnight allowed
    assert cfg.exits.friday_close_ny == "16:30"                    # decision 4
    assert cfg.risk.risk_per_trade_pct == 0.5 and cfg.risk.max_combined_open_pct == 1.0
    assert cfg.risk.account_equity == 500
    assert cfg.filters.enabled_names() == []
    names = [p.name for p in cfg.backtest.periods]                 # decision 6
    assert "2015-2019" in names and "2020+" in names


def test_yaml_file_matches_defaults():
    f = load_swingbreak_config("config")
    assert f.model_dump() == SwingbreakConfig().model_dump()


@pytest.mark.parametrize("bad", [
    {"execution_mode": "auto"}, {"direction": "both"}, {"manual_approval_required": False},
    {"risk": {"risk_per_trade_pct": 1.0}}, {"risk": {"max_combined_open_pct": 2.0}},
    {"swings": {"level_selection": "any_unbroken"}}, {"symbol": "EURUSD"},
    {"exits": {"tp_r": None}}, {"mode": "live"},
])
def test_config_rejects_unsafe_or_unapproved_values(bad):
    with pytest.raises(Exception):
        SwingbreakConfig(**bad)


def test_cli_has_swingbreak_commands():
    p = cli.build_parser() if hasattr(cli, "build_parser") else None
    if p is None:
        pytest.skip("no parser factory")
    for c in ("swingbreak-backtest", "swingbreak-status"):
        assert p.parse_args([c]).cmd == c


# --------------------------------------------------------------------------- M30 bars
def test_m30_needs_all_six_m5_and_never_returns_forming():
    m5 = m5_from_m30(flat(4))
    full, inc = build_m30(m5)
    assert len(full) == 4 and inc == 0
    m30, inc = build_m30(m5.drop(index=8).reset_index(drop=True))      # one M5 of candle 1 missing
    assert len(m30) == 3 and inc == 1
    assert m30["gap_before"].tolist() == [False, True, False]
    t0 = m5["time"].iat[0]
    part, _ = build_m30(m5, as_of=t0 + pd.Timedelta(minutes=55))     # 2nd candle still forming
    assert len(part) == 1


def test_daily_break_and_weekend_are_not_gaps():
    # Friday 16:00 NY -> Sunday 18:00 NY and 16:30 -> 18:00 NY daily break
    t = pd.DatetimeIndex([pd.Timestamp("2024-03-08 16:30", tz="America/New_York").tz_convert("UTC"),
                          pd.Timestamp("2024-03-10 18:00", tz="America/New_York").tz_convert("UTC"),
                          pd.Timestamp("2024-03-10 18:30", tz="America/New_York").tz_convert("UTC"),
                          pd.Timestamp("2024-03-11 16:30", tz="America/New_York").tz_convert("UTC"),
                          pd.Timestamp("2024-03-11 18:00", tz="America/New_York").tz_convert("UTC"),
                          pd.Timestamp("2024-03-11 19:30", tz="America/New_York").tz_convert("UTC")])
    assert gap_flags(t).tolist() == [False, False, False, True, False, True]


# --------------------------------------------------------------------------- swing confirmation
def test_swing_high_12_left_12_right_known_only_after_right_side_closes():
    m30 = m30_of(m5_from_m30(peak_series(peak_at=120)))
    sw = [s for s in find_swings(m30, SwingSettings()) if s.status == CONFIRMED]
    assert [s.idx for s in sw] == [120]
    s = sw[0]
    assert s.level == 2005.0 and s.confirm_idx == 132
    assert s.known_at == m30["time"].iat[132] + M30
    assert known_at(sw, s.known_at - pd.Timedelta(seconds=1)) == []
    assert known_at(sw, s.known_at) == [s]


def test_swing_not_confirmed_with_only_11_right_candles():
    b = peak_series(peak_at=120, n=132)       # candles 121..131 = 11 right candles
    assert find_swings(m30_of(m5_from_m30(b)), SwingSettings()) == []
    b2 = peak_series(peak_at=120, n=133)
    assert len(find_swings(m30_of(m5_from_m30(b2)), SwingSettings())) == 1


def test_right_side_higher_high_cancels_and_left_side_must_be_strictly_lower():
    b = peak_series(peak_at=120)
    b[125] = (2000, 2005.5, 1999.5, 2000)    # beats the peak on the right
    assert all(s.idx != 120 for s in find_swings(m30_of(m5_from_m30(b)), SwingSettings()))
    b = peak_series(peak_at=120)
    b[110] = (2000, 2005, 1999.5, 2000)      # equal high on the LEFT -> 120 is not a swing
    sw = find_swings(m30_of(m5_from_m30(b)), SwingSettings())
    assert all(s.idx != 120 for s in sw)


def test_plateau_first_of_plateau_vs_strict():
    b = peak_series(peak_at=120)
    b[121] = (2000, 2005, 1999.5, 2000)      # equal high right after
    m30 = m30_of(m5_from_m30(b))
    assert [s.idx for s in find_swings(m30, SwingSettings())] == [120]
    assert find_swings(m30, SwingSettings(tie_rule="strict")) == []


def test_data_gap_inside_window_rejects_swing():
    b = peak_series(peak_at=120)
    m5 = m5_from_m30(b)
    t = m5["time"]
    drop = (t >= slots(160)[126]) & (t < slots(160)[126] + M30)
    m30 = m30_of(m5[~drop].reset_index(drop=True))
    sw = find_swings(m30, SwingSettings())
    assert len(sw) == 1 and sw[0].status == "rejected" and sw[0].reason == "data_gap"


def test_depth_rule_optional():
    m30 = m30_of(m5_from_m30(peak_series(peak_at=120)))
    atr = np.full(len(m30), 1.0)
    # depth = 2005 - 1999.5 = 5.5 ATR
    assert find_swings(m30, SwingSettings(min_depth_atr=6.0), atr)[0].reason == "depth"
    assert find_swings(m30, SwingSettings(min_depth_atr=5.5), atr)[0].status == CONFIRMED
    assert find_swings(m30, SwingSettings(min_depth_atr=2.0), atr)[0].status == CONFIRMED


# --------------------------------------------------------------------------- breakout detection
def breakout_series(close: float = 2006.0, extra: int = 40, open_: float = 2000.0):
    b = peak_series(peak_at=120, n=133)        # swing known at the close of candle 132
    b.append(bar(open_, close))                # candle 133 = breakout candle
    b += flat(extra, close)
    return b


def test_breakout_close_above_level_signals_at_next_m5_open(cfg):
    m5 = m5_from_m30(breakout_series())
    res = scan(m5, cfg)
    sig = res.signals
    assert len(sig) == 1
    e = sig[0]
    t133 = slots(200)[133]
    assert e.breakout_time == t133 and e.signal_time == t133 + M30
    assert e.entry_time == e.signal_time                       # next M5 candle opens at the M30 close
    m5i = m5.set_index("time")
    assert e.entry_ref == pytest.approx(m5i.loc[e.signal_time, "open"] + 0.08)
    assert e.stop == pytest.approx(e.entry_ref - 2.0 * e.atr)
    assert e.target == pytest.approx(e.entry_ref + 3.0 * 2.0 * e.atr)
    assert e.key.startswith("swingbreak|1.0.0|BUY|")


def test_close_equal_to_level_is_not_a_breakout(cfg):
    b = peak_series(peak_at=120, n=133) + [(2000, 2005, 1999.5, 2005)] + flat(20, 2004)
    assert scan(m5_from_m30(b), cfg).events == []


def test_no_signal_from_unconfirmed_swing(cfg):
    # price closes above 2005 at candle 131: the swing at 120 is not confirmed then (needs 132).
    # The higher high at 131 also cancels the swing, so nothing can fire from it later.
    b = peak_series(peak_at=120, n=131) + [bar(2000, 2006)] + flat(40, 2006)
    res = scan(m5_from_m30(b), cfg)
    assert all(e.swing.idx != 120 for e in res.events)


def test_one_signal_per_level_even_after_re_break(cfg):
    b = breakout_series(extra=5) + flat(5, 2003) + [bar(2003, 2007)] + flat(30, 2007)
    res = scan(m5_from_m30(b), cfg)
    keys = [e.key for e in res.events if e.swing.idx == 120]
    assert len(keys) == 1


def test_only_most_recent_swing_counts_older_one_superseded(cfg):
    b = peak_series(peak_at=110, n=140, peak=2010.0)       # swing A 2010 at 110 (known at close of 122)
    b[130] = (2000, 2003, 1999.5, 2000)                   # swing B 2003 at 130 (known at close of 142)
    b += flat(5, 2000)                                    # up to index 144
    b.append(bar(2000, 2004))                             # breaks B
    b += flat(5, 2004)
    b.append(bar(2004, 2011))                             # above A: A was superseded -> no signal
    b += flat(30, 2011)
    res = scan(m5_from_m30(b), cfg)
    assert [e.swing.level for e in res.events] == [2003.0]
    sup = [lg for lg in res.level_log if lg.kind == "superseded"]
    assert sup and sup[0].swing.level == 2010.0


def test_rejected_breakout_still_uses_up_the_level(cfg):
    b = breakout_series(open_=2005.5, close=2006.0, extra=3)    # opened above the level: gap jump
    b += flat(3, 2004) + [bar(2004, 2007)] + flat(20, 2007)
    res = scan(m5_from_m30(b), cfg)
    assert [(e.kind, e.codes) for e in res.events] == [(REJECTED, ["gap_open"])]


def test_wide_spread_rejected(cfg):
    m5 = m5_from_m30(breakout_series())
    sig_t = slots(200)[134]
    m5.loc[m5["time"] == sig_t, "spread"] = 60                 # 0.60 > 0.40
    ev = scan(m5, cfg).events[0]
    assert ev.kind == REJECTED and "spread_wide" in ev.codes


def _breakout_closing_at(close_ny: str) -> pd.DataFrame:
    """Swing + breakout candle that closes at ``close_ny`` (New York), entry candles after it."""
    sig = pd.Timestamp(close_ny, tz="America/New_York").tz_convert("UTC")
    bo_open = sig - M30
    pre = [t for t in slots(800, sig - pd.Timedelta(days=12)) if t < bo_open][-133:]
    b = peak_series(peak_at=120, n=133) + [bar(2000, 2006)] + flat(3, 2006)
    return m5_from_m30(b, pre + [bo_open] + slots(3, sig))


@pytest.mark.parametrize("close_ny,code", [("2024-03-08 14:00", "weekend_cutoff"),
                                           ("2024-03-05 16:30", "rollover_window"),
                                           ("2024-03-05 17:00", "rollover_window")])
def test_friday_afternoon_and_rollover_window_blocked(cfg, close_ny, code):
    ev = scan(_breakout_closing_at(close_ny), cfg).events[0]
    assert ev.kind == REJECTED and code in ev.codes


def test_friday_morning_and_evening_signals_allowed(cfg):
    for close_ny in ("2024-03-08 11:30", "2024-03-05 18:30"):
        ev = scan(_breakout_closing_at(close_ny), cfg).events[0]
        assert ev.kind == SIGNAL, (close_ny, ev.codes)


def test_entry_bar_pending_then_missing(cfg):
    b = breakout_series(extra=0)
    m5 = m5_from_m30(b)
    sig_t = slots(200)[134]
    ev = scan(m5, cfg, as_of=sig_t + pd.Timedelta(minutes=2)).events[0]
    assert ev.kind == PENDING
    ev = scan(m5, cfg, as_of=sig_t + pd.Timedelta(minutes=30)).events[0]
    assert ev.kind == REJECTED and "missing_entry_bar" in ev.codes


def test_position_open_blocks_second_signal(cfg):
    # second swing confirmed and broken while the first trade is still running (wide ATR stop)
    b = breakout_series(extra=0)
    b += flat(14, 2006)
    b[-1 - 12] = (2006, 2007, 2005.5, 2006)        # new swing high 2007
    b += [bar(2006, 2008)] + flat(30, 2008)
    res = scan(m5_from_m30(b), cfg)
    kinds = [(e.kind, e.codes) for e in res.events]
    assert kinds[0][0] == SIGNAL
    assert len(kinds) == 2 and "position_open" in kinds[1][1]


def test_optional_filters_off_by_default_and_work_when_on(cfg):
    m5 = m5_from_m30(breakout_series())
    assert scan(m5, cfg).events[0].kind == SIGNAL
    on = cfg.model_copy(deep=True)
    on.filters.min_break_distance.enabled = True
    on.filters.min_break_distance.atr_mult = 5.0      # close is ~1 above the level, ATR ~1.4
    assert "filter_min_break_distance" in scan(m5, on).events[0].codes
    on = cfg.model_copy(deep=True)
    on.filters.m30_momentum.enabled = True
    assert scan(m5, on).events[0].checks["rsi"] > 55
    on = cfg.model_copy(deep=True)
    on.filters.false_break.enabled = True               # strong close: closes at its high-0.5
    assert "close_position" in scan(m5, on).events[0].checks


# --------------------------------------------------------------------------- no look-ahead
@pytest.mark.parametrize("cut", [180, 260, 340, 420])
def test_truncation_never_changes_past_decisions(cfg, cut):
    b = random_walk(500, seed=7)
    m5 = m5_from_m30(b)
    full = scan(m5, cfg)
    t_cut = slots(500)[cut]
    part = scan(m5[m5["time"] < t_cut].reset_index(drop=True), cfg)
    assert full.events, "synthetic walk should produce breakouts"

    def decided(res):
        return [(e.key, e.kind, tuple(e.codes), round(e.entry_ref, 6)) for e in res.events
                if e.kind != PENDING and e.signal_time + pd.Timedelta(minutes=10) <= t_cut]
    assert decided(part) == decided(full)
    sw_full = [(s.idx, s.level, s.status) for s in full.swings if s.known_at <= t_cut]
    assert [(s.idx, s.level, s.status) for s in part.swings] == sw_full


def test_incremental_replay_equals_batch(cfg):
    m5 = m5_from_m30(random_walk(400, seed=11))
    full = scan(m5, cfg)
    seen = {}
    for k in range(150, 400, 25):
        t = slots(400)[k]
        for e in scan(m5, cfg, as_of=t).events:
            if e.kind != PENDING:
                seen.setdefault(e.key, (e.kind, tuple(e.codes)))
    batch = {e.key: (e.kind, tuple(e.codes)) for e in full.events if e.key in seen}
    assert seen == batch


# --------------------------------------------------------------------------- trade management
def trade_m5(path: list[tuple[float, float, float, float]], start: pd.Timestamp, spread: int = 8):
    t = pd.date_range(start, periods=len(path), freq="5min")
    df = pd.DataFrame(path, columns=["open", "high", "low", "close"])
    df.insert(0, "time", t)
    df["spread"] = spread
    return M5Arrays.build(df)


TUE = pd.Timestamp("2024-03-05 02:00", tz="UTC")
COST = Costs(spread_floor=0.08, slippage=0.0)


def test_target_is_fixed_3r_and_trailing_off(cfg):
    # entry 2000.08, ATR 1 -> stop 1998.08, R=2, target 2006.08
    path = [(2000, 2001, 1999.5, 2001)] + [(2001 + k, 2002 + k, 2000.5 + k, 2002 + k) for k in range(8)]
    tr = simulate_buy(trade_m5(path, TUE), 0, 1.0, cfg.exits, COST)
    assert tr.status == TP and tr.exit == pytest.approx(2006.08) and tr.r == pytest.approx(3.0)


def test_stop_first_when_stop_and_target_in_same_candle(cfg):
    path = [(2000, 2000.2, 1999.9, 2000), (2000, 2010, 1990, 2000)]
    tr = simulate_buy(trade_m5(path, TUE), 0, 1.0, cfg.exits, COST)
    assert tr.status == SL and tr.r == pytest.approx(-1.0) and "stop counted first" in tr.note


def test_break_even_after_1r_applies_from_next_candle(cfg):
    path = [(2000, 2002.2, 1999.5, 2002), (2002, 2002.1, 1999, 1999.5)]   # +1R hit, then back down
    tr = simulate_buy(trade_m5(path, TUE), 0, 1.0, cfg.exits, COST)
    assert tr.status == BE and tr.exit == pytest.approx(2000.08) and tr.r == pytest.approx(0.0)
    # same-candle: the +1R candle itself also hit the old stop -> full loss (BE not yet active)
    path = [(2000, 2002.2, 1998.0, 2000)]
    tr = simulate_buy(trade_m5(path, TUE), 0, 1.0, cfg.exits, COST)
    assert tr.status == SL


def test_overnight_allowed_max_hold_24h(cfg):
    n = 24 * 12 + 10
    path = [(2000, 2000.5, 1999.5, 2000)] * n
    tr = simulate_buy(trade_m5(path, TUE), 0, 1.0, cfg.exits, COST)     # Tue 02:00 UTC -> Wed 02:00 UTC
    assert tr.status == MAX_HOLD and tr.exit_time == TUE + pd.Timedelta(hours=24)
    assert tr.rollovers == 1                                           # held through the 17:00 NY rollover


def test_friday_1630_new_york_close(cfg):
    start = pd.Timestamp("2024-03-08 12:00", tz="America/New_York").tz_convert("UTC")
    path = [(2000, 2000.5, 1999.5, 2000)] * 80
    tr = simulate_buy(trade_m5(path, start), 0, 1.0, cfg.exits, COST)
    assert tr.status == FRIDAY
    assert tr.exit_time == pd.Timestamp("2024-03-08 16:30", tz="America/New_York").tz_convert("UTC")
    assert friday_cutoff(pd.Timestamp("2024-03-04 01:00", tz="UTC"), "16:30") == \
        pd.Timestamp("2024-03-08 16:30", tz="America/New_York").tz_convert("UTC")


def test_stop_is_never_tightened_to_fit_account(cfg, spec):
    path = [(2000, 2000.5, 1999.5, 2000)] * 5
    tr = simulate_buy(trade_m5(path, TUE), 0, 5.0, cfg.exits, COST)
    assert tr.stop0 == pytest.approx(tr.entry - 10.0)                   # 2 x ATR, whatever the account
    d = size_signal(spec, cfg.risk, 500, tr.entry, tr.stop0)
    assert d.reason == UNSIZABLE and not d.executable


# --------------------------------------------------------------------------- sizing / combined cap
def test_sizing_500_unsizable_and_10000_executable(cfg, spec):
    d = size_signal(spec, cfg.risk, 500, 2000.0, 1990.0)        # 0.01 lot loses $10 = 2% > 0.5%
    assert d.reason == UNSIZABLE and d.min_lot_risk_pct == pytest.approx(2.0)
    d = size_signal(spec, cfg.risk, 500, 2000.0, 1997.6)        # $2.40 at 0.01 lot -> fits
    assert d.reason == EXECUTABLE and d.lots == 0.01 and d.risk_pct <= 0.5
    d = size_signal(spec, cfg.risk, 10000, 2000.0, 1990.0)
    assert d.executable and d.lots == 0.05 and d.risk_pct == pytest.approx(0.5)


def test_combined_open_risk_never_above_1pct(cfg, spec):
    d = size_signal(spec, cfg.risk, 10000, 2000.0, 1990.0, open_risk_pct=0.8)
    assert d.executable and d.risk_pct <= 0.2 + 1e-9
    d = size_signal(spec, cfg.risk, 10000, 2000.0, 1990.0, open_risk_pct=1.0)
    assert d.reason == CAP and not d.executable


# --------------------------------------------------------------------------- store / service
class FakeCollector:
    def __init__(self, m5, now):
        self.m5, self.now = m5, now

    def bars(self, tf, start, end, closed_only=True):
        t = pd.DatetimeIndex(self.m5["time"])
        keep = (t >= start) & (t + pd.Timedelta(minutes=5) <= self.now())
        return self.m5[keep].reset_index(drop=True)


def test_store_never_duplicates_and_is_permanent(tmp_path):
    st = SwingbreakStore(tmp_path / "s.sqlite")
    row = {"key": "k1", "kind": "signal", "source": "paper", "version": "1.0.0",
           "signal_time": "2024-01-01T00:00:00+00:00", "level": 1.0, "breakout_close": 1.1}
    assert st.insert_setup(row) is True
    assert st.insert_setup(row) is False
    import sqlite3
    with sqlite3.connect(st.path) as c, pytest.raises(sqlite3.DatabaseError):
        c.execute("DELETE FROM setups")
    assert any(e["kind"] == "duplicate_ignored" for e in st.events("k1"))


def test_service_paper_cycle_stores_once_marks_unsizable_and_expires(tmp_path, cfg, spec):
    from quant_engine.swingbreak.service import SwingbreakService
    m5 = m5_from_m30(breakout_series(extra=40))
    sig_t = slots(200)[134]
    clock = {"now": sig_t + pd.Timedelta(minutes=6)}
    col = FakeCollector(m5, lambda: clock["now"])
    c = cfg.model_copy(deep=True)
    c.store.path = str(tmp_path / "sb.sqlite")
    store = SwingbreakStore(c.store.path)
    svc = SwingbreakService(c, col, spec, store, now=lambda: clock["now"])
    out = svc.cycle()
    assert out["data_ok"] and len(out["new_signals"]) == 1 and out["new_swings"] >= 1
    key = out["new_signals"][0]
    r = store.get(key)
    assert r["status"] == "pending_approval" and r["sizing"] in (EXECUTABLE, UNSIZABLE)
    assert r["equity"] == 500
    # restart: a new service on the same store never re-sends
    svc2 = SwingbreakService(c, col, spec, SwingbreakStore(c.store.path), now=lambda: clock["now"])
    assert svc2.cycle()["new_signals"] == []
    # 16 minutes later without approval -> expired (still kept as a paper signal)
    clock["now"] = sig_t + pd.Timedelta(minutes=16)
    out = svc2.cycle()
    assert key in out["expired"] and store.get(key)["status"] == EXPIRED
    with pytest.raises(ValueError):
        store.approve(key, clock["now"])


def test_service_marks_unsizable_with_wide_stop(tmp_path, cfg, spec):
    from quant_engine.swingbreak.service import SwingbreakService
    b = [(o, h + 4, l - 4, c) for (o, h, l, c) in breakout_series(close=2010.0, extra=10)]    # ATR ~9 -> stop ~18
    m5 = m5_from_m30(b)
    now = slots(200)[134] + pd.Timedelta(minutes=6)
    c = cfg.model_copy(deep=True)
    c.store.path = str(tmp_path / "sb.sqlite")
    store = SwingbreakStore(c.store.path)
    out = SwingbreakService(c, FakeCollector(m5, lambda: now), spec, store, now=lambda: now).cycle()
    rows = [store.get(k) for k in out["new_signals"] + out["new_rejected"]]
    sig = [r for r in rows if r["kind"] == "signal"]
    assert sig and sig[0]["sizing"] == UNSIZABLE and sig[0]["lots"] == 0
    perf = store.performance()
    assert perf["unsizable_signals"] == 1 and "executable_on_account" in perf


def test_service_refuses_stale_feed(tmp_path, cfg, spec):
    from quant_engine.swingbreak.service import SwingbreakService
    m5 = m5_from_m30(flat(150))
    now = slots(200)[160]
    c = cfg.model_copy(deep=True)
    c.store.path = str(tmp_path / "sb.sqlite")
    out = SwingbreakService(c, FakeCollector(m5, lambda: now), spec, SwingbreakStore(c.store.path),
                            now=lambda: now).cycle()
    assert not out["data_ok"] and "stale_feed" in out["note"]


# --------------------------------------------------------------------------- historical runner
def test_backtest_reports_periods_separately_missing_data_and_buy_and_hold(tmp_path, cfg, spec):
    start = pd.Timestamp("2020-01-06 00:00", tz="UTC")
    times = slots(1500, start)
    m5 = m5_from_m30(random_walk(1500, seed=5), times)
    run = run_backtest(m5, cfg, spec)
    p = run.results["periods"]
    assert p["2015-2019"]["status"] == "MISSING DATA"                 # no 2015-2019 data: nothing invented
    assert "strategy" not in p["2015-2019"]
    assert "2015" in run.results["data"]["years_below_min_coverage"]
    q = p["2020+"]
    assert q["status"] in ("OK", "MISSING DATA")
    # the synthetic window covers only part of 2020+, so coverage decides; force a full-coverage check
    c2 = cfg.model_copy(deep=True)
    c2.backtest.periods[1].start = times[0].isoformat()
    c2.backtest.periods[1].end = (times[-1] + M30).isoformat()
    q = run_backtest(m5, c2, spec).results["periods"]["2020+"]
    assert q["status"] == "OK"
    assert {"strategy", "paper_account", "executable_account", "buy_and_hold", "naive_long_control"} <= set(q)
    assert q["buy_and_hold"]["return_pct"] == pytest.approx(
        100 * (m5["close"].iat[-1] / m5["open"].iat[0] - 1), abs=0.01)
    out = write_report(run, tmp_path / "rep")
    text = out.read_text()
    assert "MISSING DATA" in text and "Buy-and-hold" not in text.split("## 2015-2019")[1].split("##")[0]


def test_service_uses_shared_open_risk_book_across_strategies(tmp_path, cfg, spec):
    from quant_engine.live.risk import BLOCKED, OpenRiskBook
    from quant_engine.swingbreak.service import SwingbreakService
    m5 = m5_from_m30(breakout_series(extra=40))
    sig_t = slots(200)[134]
    clock = {"now": sig_t + pd.Timedelta(minutes=6)}
    col = FakeCollector(m5, lambda: clock["now"])

    def svc_for(name, book):
        c = cfg.model_copy(deep=True)
        c.store.path = str(tmp_path / name / "sb.sqlite")
        st = SwingbreakStore(c.store.path)
        return SwingbreakService(c, col, spec, st, equity=lambda: 10000.0, book=book,
                                 now=lambda: clock["now"]), st
    # another strategy already holds the full 1% -> this signal is a paper signal, book unchanged
    full = OpenRiskBook(tmp_path / "full.json")
    full.add("orion", "x", 100.0)
    svc, st = svc_for("a", full)
    k = svc.cycle()["new_signals"][0]
    assert st.get(k)["sizing"] == BLOCKED and full.total() == pytest.approx(100.0)
    # 0.8% open elsewhere -> at most 0.2% here, so the 1% total is never exceeded
    part = OpenRiskBook(tmp_path / "part.json")
    part.add("orion", "x", 80.0)
    svc, st = svc_for("b", part)
    k = svc.cycle()["new_signals"][0]
    r = st.get(k)
    assert r["sizing"] == EXECUTABLE and r["risk_pct"] <= 0.2 + 1e-9
    assert part.total() <= 100.0 + 1e-9 and len(part.positions) == 2
    # expiry releases the open risk
    clock["now"] = sig_t + pd.Timedelta(minutes=16)
    svc.cycle()
    assert OpenRiskBook(tmp_path / "part.json").total() == pytest.approx(80.0)


def test_unfinished_last_year_is_not_reported_missing(cfg, spec):
    from quant_engine.swingbreak.backtest import yearly_coverage
    times = slots(1500, pd.Timestamp("2020-01-06", tz="UTC"))
    m30 = m30_of(m5_from_m30(random_walk(1500, seed=5), times))
    end = times[-1] + M30
    assert yearly_coverage(m30, 2020, 2020, end)["2020"] > 90
    assert yearly_coverage(m30, 2020, 2020)["2020"] < 90          # whole calendar year: mostly empty
