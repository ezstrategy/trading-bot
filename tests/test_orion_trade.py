"""Strategy 1 (Orion): trade management, approval expiry, sizing (owner risk decisions), store, service."""
from __future__ import annotations

import sqlite3

import numpy as np
import pandas as pd
import pytest

from quant_engine import cli
from quant_engine.instruments import InstrumentSpec
from quant_engine.orion import BUY, SELL, scan
from quant_engine.orion.manage import (BE_HIT, EXPIRED_CHASE, EXPIRED_STOP, EXPIRED_TIME, FORCE_CLOSE, OPEN, SL_HIT,
                                       TIME_EXIT, TP_HIT, TRAIL_HIT, approval_expiry, simulate)
from quant_engine.orion.risk import BLOCKED, EXECUTABLE, UNSIZABLE, AccountRules, OpenRiskBook, size_orion
from quant_engine.orion.rules import OrionSignal
from quant_engine.orion.service import OrionService
from quant_engine.orion.store import APPROVED, DECLINED, EXPIRED, PENDING, OrionStore, StoreError

from .orion_helpers import cfg, day_signals, m15_close_of_bar, scenario

REPO_CONFIG = __import__("pathlib").Path(__file__).resolve().parents[1] / "config"

T0 = pd.Timestamp("2024-03-14 08:00", tz="UTC")
SPEC = InstrumentSpec(symbol="XAUUSD", contract_size=100, min_lot=0.01, max_lot=100, lot_step=0.01, tick_size=0.01,
                      tick_value=1.0, digits=2)


def sig(direction=BUY, entry=2000.0, r=4.0, atr=2.0, **kw) -> OrionSignal:
    sgn = 1 if direction == BUY else -1
    d = dict(key=f"orion|1.0.0|{direction}|2024-03-14|0", direction=direction, day="2024-03-14",
             breakout_open_time=T0 - pd.Timedelta(minutes=15), breakout_close_time=T0, signal_time=T0,
             level_name="PDH" if direction == BUY else "PDL", level=entry - sgn, breakout_close=entry, entry=entry,
             entry_source="m5_open", stop=entry - sgn * r, target=entry + sgn * 2 * r, risk_price=r, rr=2.0, atr=atr,
             sma=1900.0, prev_close=1990.0, spread=0.1, expires_at=T0 + pd.Timedelta(minutes=15),
             max_hold_until=T0 + pd.Timedelta(hours=8),
             force_close_at=pd.Timestamp("2024-03-14 16:45", tz="America/New_York").tz_convert("UTC"), reason="test")
    d.update(kw)
    return OrionSignal(**d)


def path(rows: list[tuple[float, float, float, float]], start=T0, spread=0) -> pd.DataFrame:
    t = pd.date_range(start, periods=len(rows), freq="5min")
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"])
    df.insert(0, "time", t)
    df["spread"] = spread
    return df


def flat(n, px=2000.0):
    return [(px, px + 0.5, px - 0.5, px)] * n


# ------------------------------------------------------------------ management
def test_tp_and_sl():
    assert simulate(sig(), path(flat(2) + [(2000, 2008.5, 1999, 2008)]), cfg()).status == TP_HIT
    r = simulate(sig(), path(flat(2) + [(2000, 2001, 1995.5, 1996)]), cfg())
    assert r.status == SL_HIT and r.exit_price == 1996.0 and r.r_multiple == -1.0


def test_stop_assumed_first_when_both_in_one_candle():
    r = simulate(sig(), path([(2000, 2009, 1995, 2000)]), cfg())
    assert r.status == SL_HIT and r.r_multiple == -1


def test_gap_through_stop_fills_at_open():
    r = simulate(sig(), path(flat(1) + [(1990, 1991, 1989, 1990)]), cfg())
    assert r.status == SL_HIT and r.exit_price == 1990 and r.r_multiple == -2.5


def test_breakeven_from_next_candle_and_zero_r_exit():
    rows = flat(1) + [(2000, 2004.2, 2000.2, 2003)] + [(2003, 2003, 1999, 1999.5)]
    r = simulate(sig(), path(rows), cfg())
    assert r.status == BE_HIT and r.r_multiple == 0.0 and r.breakeven_moved
    r2 = simulate(sig(), path(rows), cfg(exit__breakeven_enabled=False))
    assert r2.status == OPEN                            # stop 1996 never reached


def test_trailing_stop_ratchets():
    c = cfg(exit__trailing_enabled=True, exit__breakeven_enabled=False)
    rows = flat(1) + [(2000, 2006, 2000, 2006), (2006, 2007, 2005, 2007), (2007, 2007, 2002.5, 2003)]
    r = simulate(sig(), path(rows), c)
    assert r.status == TRAIL_HIT and r.exit_price == pytest.approx(2003.0)     # 2007 - 2 x ATR 2


def test_max_hold_and_force_close():
    rows = flat(8 * 12 + 2)
    r = simulate(sig(), path(rows), cfg())
    assert r.status == TIME_EXIT and pd.Timestamp(r.exit_time) == T0 + pd.Timedelta(hours=8)
    fc = pd.Timestamp("2024-03-14 16:45", tz="America/New_York").tz_convert("UTC")
    late = sig(signal_time=fc - pd.Timedelta(minutes=30), max_hold_until=fc + pd.Timedelta(hours=7))
    r = simulate(late, path(flat(12), start=fc - pd.Timedelta(minutes=30)), cfg())
    assert r.status == FORCE_CLOSE and pd.Timestamp(r.exit_time) == fc


def test_sell_exits_on_ask():
    s = sig(SELL)                                       # entry 2000 bid, stop 2004 (ask), target 1992
    r = simulate(s, path(flat(1) + [(2000, 2003.85, 1999, 2000)], spread=20), cfg())   # ask high 2004.05
    assert r.status == SL_HIT
    r = simulate(s, path(flat(1) + [(2000, 2001, 1991.9, 1992)], spread=20), cfg())    # ask low 1992.1 > 1992
    assert r.status == OPEN
    r = simulate(s, path(flat(1) + [(2000, 2001, 1991.7, 1992)], spread=20), cfg())
    assert r.status == TP_HIT


def test_open_trade_uses_only_closed_candles():
    rows = flat(2) + [(2000, 2009, 2000, 2009)]
    r = simulate(sig(), path(rows), cfg(), as_of=T0 + pd.Timedelta(minutes=12))
    assert r.status == OPEN and r.bars == 2


# ------------------------------------------------------------------ approval expiry
def test_expiry_time_chase_and_stop_touch():
    c = cfg()
    assert approval_expiry(sig(), path(flat(2)), c, T0 + pd.Timedelta(minutes=10)) is None
    assert approval_expiry(sig(), path(flat(4)), c, T0 + pd.Timedelta(minutes=15))[0] == EXPIRED_TIME
    chase = path(flat(1) + [(2000, 2001.4, 2000, 2001)])          # ask 2001.48 > entry + 0.3 x 4
    assert approval_expiry(sig(), chase, c, T0 + pd.Timedelta(minutes=10))[0] == EXPIRED_CHASE
    touch = path(flat(1) + [(2000, 2000, 1996, 1997)])
    assert approval_expiry(sig(), touch, c, T0 + pd.Timedelta(minutes=10))[0] == EXPIRED_STOP


# ------------------------------------------------------------------ owner risk decisions (2026-11-30), shared rules
RULES = AccountRules()
SLIP = 0.04                                                     # 2 x 2 points x 0.01 (GUESS in risk.py)


def test_unsizable_on_500_account_is_kept_and_stop_untouched():
    d = size_orion(2000.0, 1996.0, SPEC, 500, RULES)            # 0.01 lot x $4.04 = 0.81% > 0.5%
    assert d.status == UNSIZABLE and not d.executable and d.lots == 0
    assert d.min_lot_risk_pct == pytest.approx(100 * 0.01 * (4 + SLIP) * 100 / 500)
    assert "stop not changed" in d.note


def test_executable_at_half_percent_costs_included():
    d = size_orion(2000.0, 1998.0, SPEC, 500, RULES)            # $2.04 at 0.01 lot = 0.41%
    assert d.status == EXECUTABLE and d.lots == 0.01 and d.risk_money == pytest.approx(2.04)
    big = size_orion(2000.0, 1996.0, SPEC, 10_000, RULES)       # $50 budget / $404 per lot
    assert big.lots == 0.12 and big.risk_pct <= 0.5


def test_combined_open_risk_never_above_one_percent():
    d = size_orion(2000.0, 1999.0, SPEC, 1000, RULES, open_risk_money=9.0)     # room 0.1% = $1
    assert d.status == BLOCKED and not d.executable                              # 0.01 lot = $1.04
    d = size_orion(2000.0, 1999.0, SPEC, 10_000, RULES, open_risk_money=80.0)  # room $20
    assert d.status == EXECUTABLE and d.risk_money <= 20 and "reduced" in d.note
    for used in np.linspace(0, 100, 11):
        d = size_orion(2000.0, 1999.5, SPEC, 10_000, RULES, open_risk_money=float(used))
        assert used + d.risk_money <= 100 + 1e-6


def test_equity_fallback_is_the_500_account():
    assert size_orion(2000.0, 1998.0, SPEC, None, RULES).risk_pct == pytest.approx(100 * 2.04 / 500)


# ------------------------------------------------------------------ store
def test_store_unique_permanent_and_approval_flow(tmp_path):
    st = OrionStore(tmp_path / "o.sqlite")
    s = sig()
    d = size_orion(s.entry, s.stop, SPEC, 10_000, RULES)
    assert st.add_signal(s, d, T0) and not st.add_signal(s, d, T0)      # duplicate refused
    assert st.get(s.key)["approval"] == PENDING
    with pytest.raises(StoreError):
        st.approve(s.key, T0 + pd.Timedelta(minutes=20))                 # after expiry
    assert st.get(s.key)["approval"] == EXPIRED
    s2 = sig(key="k2")
    st.add_signal(s2, d, T0)
    assert st.approve("k2", T0 + pd.Timedelta(minutes=5))["approval"] == APPROVED
    with pytest.raises(StoreError):
        st.decline("k2", T0)
    s3 = sig(key="k3")
    st.add_signal(s3, d, T0)
    assert st.decline("k3", T0)["approval"] == DECLINED
    db = sqlite3.connect(tmp_path / "o.sqlite")
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("DELETE FROM signals")
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("UPDATE events SET kind='x'")


def test_paper_and_executable_reported_separately(tmp_path):
    st = OrionStore(tmp_path / "o.sqlite")
    a, b = sig(key="a"), sig(key="b")
    st.add_signal(a, size_orion(a.entry, a.stop, SPEC, 10_000, RULES), T0)        # executable
    st.add_signal(b, size_orion(b.entry, b.stop, SPEC, 500, RULES), T0)           # unsizable
    win = simulate(a, path(flat(1) + [(2000, 2008.5, 2000, 2008)]), cfg())
    st.update_paper("a", win, T0)
    st.update_paper("b", win, T0)
    p = st.performance()
    assert p["paper_all_signals"]["trades"] == 2 and p["paper_all_signals"]["total_r"] == 4.0
    assert p["executable_account"]["trades"] == 1 and p["unsizable_or_capped"] == 1


# ------------------------------------------------------------------ service
class FakeCollector:
    def __init__(self, m5, now):
        self.m5, self.now = m5, now

    def bars(self, tf, start, end, closed_only=True):
        t = pd.DatetimeIndex(self.m5["time"])
        return self.m5[(t >= start) & (t + pd.Timedelta(minutes=5) <= self.now())].reset_index(drop=True)


def test_service_stores_once_logs_rejections_and_tracks(tmp_path):
    m5, dl, _ = scenario(BUY, breakout_bar=120)
    t = m15_close_of_bar(dl[-1], 120)
    clock = {"now": t + pd.Timedelta(minutes=5, seconds=10)}
    st = OrionStore(tmp_path / "o.sqlite")
    book = OpenRiskBook(tmp_path / "open_risk.json")
    svc = OrionService(cfg(), FakeCollector(m5, lambda: clock["now"]), SPEC, st, now=lambda: clock["now"],
                       equity=lambda: 10_000.0, book=book)
    out = svc.cycle()
    assert out["data_ok"] and len(out["new_signals"]) == 1
    row = st.get(out["new_signals"][0])
    assert row["size_status"] == EXECUTABLE and row["approval"] == PENDING
    assert book.total() == pytest.approx(row["risk_money"])          # reserved in the SHARED ledger
    assert OpenRiskBook(tmp_path / "open_risk.json").total() == pytest.approx(row["risk_money"])
    assert svc.cycle()["new_signals"] == []                          # never twice
    clock["now"] = t + pd.Timedelta(minutes=30)
    out = svc.cycle()
    assert out["expired"] == [row["key"]] and st.get(row["key"])["approval"] == EXPIRED
    assert book.total() == 0                                         # released when it expired
    clock["now"] = t + pd.Timedelta(hours=9)
    svc.cycle()
    assert st.get(row["key"])["paper_status"] != "open"


def test_service_ignores_old_signals_and_stale_feed(tmp_path):
    m5, dl, _ = scenario(BUY, breakout_bar=120)
    t = m15_close_of_bar(dl[-1], 120)
    st = OrionStore(tmp_path / "o.sqlite")
    book = OpenRiskBook(tmp_path / "r.json")
    late = t + pd.Timedelta(hours=1)
    assert OrionService(cfg(), FakeCollector(m5, lambda: late), SPEC, st, now=lambda: late,
                        book=book).cycle()["new_signals"] == []
    cut = m5[m5["time"] < t - pd.Timedelta(hours=1)]
    out = OrionService(cfg(), FakeCollector(cut, lambda: t), SPEC, st, now=lambda: t, book=book).cycle()
    assert not out["data_ok"] and "not current" in out["note"]
    with pytest.raises(ValueError):
        OrionService(cfg(mode="off"), FakeCollector(m5, lambda: t), SPEC, st, book=book)


def test_service_respects_other_strategies_open_risk(tmp_path):
    m5, dl, _ = scenario(BUY, breakout_bar=120)
    t = m15_close_of_bar(dl[-1], 120) + pd.Timedelta(minutes=5, seconds=5)
    st = OrionStore(tmp_path / "o.sqlite")
    book = OpenRiskBook(tmp_path / "r.json")
    book.add("london", "x", 500.0)                                   # 0.5% of $100k
    book.add("swingbreak", "y", 500.0)                               # combined limit reached
    svc = OrionService(cfg(), FakeCollector(m5, lambda: t), SPEC, st, now=lambda: t, equity=lambda: 100_000.0,
                       book=book)
    key = svc.cycle()["new_signals"][0]
    assert st.get(key)["size_status"] == BLOCKED and st.get(key)["executable"] == 0
    assert book.total() == 1000.0                                    # paper signal adds no risk


# ------------------------------------------------------------------ CLI
def test_cli_scan_status_and_decisions(request, config_dir, tmp_path, monkeypatch, capsys):
    from quant_engine.data.storage import ParquetStore
    from quant_engine.timeframes import Timeframe
    app = request.getfixturevalue("cfg")
    monkeypatch.chdir(tmp_path)
    m5, dl, _ = scenario(BUY)
    ParquetStore(app.data.storage.root).write_bars("XAUUSD", Timeframe.M5, m5)
    out = tmp_path / "scan"
    assert cli.run(["--config", str(config_dir), "orion-scan", "--out", str(out)]) == 0
    text = capsys.readouterr().out
    assert "No performance figures" in text and "Missing M5 history for 2015, 2016, 2017, 2018, 2019" in text
    assert (out / "signals.csv").exists() and (out / "rejections.csv").exists() and (out / "summary.json").exists()
    # repo defaults (SMA200) cannot judge 9 days: every setup is rejected, nothing invented
    assert "0 signals" in text
    assert cli.run(["--config", str(config_dir), "orion-status"]) == 0
    assert cli.run(["--config", str(config_dir), "orion-approve", "nope"]) == 1
    assert "Refused" in capsys.readouterr().out


def test_orion_run_once_with_fake_mt5(config_dir, tmp_path, monkeypatch, capsys):
    from .fake_mt5 import NOW_UTC, FakeMT5
    monkeypatch.chdir(tmp_path)
    rc = cli.run(["--config", str(config_dir), "orion-run", "--once"], mt5_module=FakeMT5(), now=lambda: NOW_UTC)
    assert rc == 0 and '"data_ok"' in capsys.readouterr().out
    assert (tmp_path / "data" / "orion" / "signals.sqlite").exists()


# ------------------------------------------------------------------ baseline backtest plumbing (synthetic shapes only)
def test_backtest_costs_windows_and_report(tmp_path):
    from quant_engine.instruments import load_instruments
    from quant_engine.orion.backtest import r_stats, run_backtest, screening, write_report
    from .breakout_helpers import flat_days, m5_from_daily
    days_, ohlc = flat_days("2022-06-01", 160, base=1800, rng=25, drift=1.5, seed=3)
    m5 = m5_from_daily(days_, ohlc)
    spec = load_instruments(REPO_CONFIG).get(None)
    bt = run_backtest(m5, cfg(trend__sma_period=20, guards__max_spread_pct_of_stop=50.0), spec)
    tr = bt.trades
    assert len(tr) > 10 and set(tr["direction"]) <= {BUY, SELL}
    assert np.allclose(tr["r"], tr["r_gross"] - tr["cost_r"])               # slippage charged
    assert (tr["cost_r"] > 0).all() and (tr["exit_time"] > tr["entry_time"]).all()
    assert set(bt.results["windows"]) == {"2023+ (main)", "full history", "2015-2019", "2020-2022"}
    assert bt.data["missing_years_2015_2019"] == ["2015", "2016", "2017", "2018", "2019"]
    rep = write_report(bt, tmp_path / "rep").read_text()
    assert "2023+ (main)" in rep and "Screening" in rep and "$500 account" in rep
    s = r_stats(np.array([2.0, -1.0, -1.0, 2.0, -1.0]))
    assert s["PF"] == 1.33 and s["max_dd_R"] == 2.0 and s["max_losing_streak"] == 2
    assert screening(s) == "fails screening (< 200 trades)"
