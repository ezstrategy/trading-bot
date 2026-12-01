"""Trend pullback: trade management, expiry, sizing, config rules, store, report, CLI."""
import json

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from quant_engine.live.risk import OpenRiskBook
from quant_engine.trendpullback import load_trendpullback_config, scan, summarize
from quant_engine.trendpullback.__main__ import main as cli_main
from quant_engine.trendpullback.manage import expiry_status, simulate_trade, weekend_close_time
from quant_engine.trendpullback.risk import size_signal, sync_open_risk
from quant_engine.trendpullback.store import SignalStore

from .trendpullback_helpers import Builder, cfg_small

CFG = load_trendpullback_config()


def bars(start: str, rows: list[tuple[float, float, float, float]]) -> pd.DataFrame:
    t = pd.date_range(pd.Timestamp(start, tz="UTC"), periods=len(rows), freq="5min")
    o, h, l, c = (np.array(x, float) for x in zip(*rows))
    return pd.DataFrame({"time": t, "open": o, "high": h, "low": l, "close": c, "spread": 8.0})


WED = "2026-01-07 15:00"   # Wednesday, mid-session


# ------------------------------------------------------------------ exits
def test_stop_assumed_first_when_stop_and_target_share_a_bar():
    m5 = bars(WED, [(100, 125, 85, 100)])
    t = simulate_trade(m5, 0, 100.0, 90.0, 120.0, 10 / 1.5, CFG, None)
    assert t.exit_reason == "stop" and t.r_multiple == -1.0


def test_target_hit_at_2r():
    m5 = bars(WED, [(100, 105, 99, 104), (104, 121, 103, 118)])
    t = simulate_trade(m5, 0, 100.0, 90.0, 120.0, 6.67, CFG, None)
    assert t.exit_reason == "tp" and t.exit_price == 120.0 and t.r_multiple == 2.0


def test_breakeven_after_1r_then_exit_at_entry():
    m5 = bars(WED, [(100, 111, 99, 108), (108, 109, 99.5, 100)])
    t = simulate_trade(m5, 0, 100.0, 90.0, 120.0, 6.67, CFG, None)
    assert t.breakeven_moved and t.exit_reason == "breakeven" and t.r_multiple == 0.0


def test_breakeven_can_be_switched_off():
    cfg = load_trendpullback_config(overrides={"risk": {"breakeven": {"enabled": False}}})
    m5 = bars(WED, [(100, 111, 99, 108), (108, 109, 99.5, 100), (100, 100, 89, 89)])
    assert simulate_trade(m5, 0, 100.0, 90.0, 120.0, 6.67, cfg, None).exit_reason == "stop"


def test_gap_below_stop_exits_at_the_worse_open():
    m5 = bars(WED, [(100, 101, 99, 100), (85, 86, 84, 85)])
    t = simulate_trade(m5, 0, 100.0, 90.0, 120.0, 6.67, CFG, None)
    assert t.exit_price == 85.0 and t.r_multiple == -1.5


def test_weekend_close_friday_1645_new_york():
    assert weekend_close_time(pd.Timestamp(WED, tz="UTC"), CFG) == pd.Timestamp("2026-01-09 21:45", tz="UTC")
    assert weekend_close_time(pd.Timestamp("2026-07-08 15:00", tz="UTC"), CFG) == \
        pd.Timestamp("2026-07-10 20:45", tz="UTC")                  # EDT
    m5 = bars("2026-01-09 21:30", [(100, 101, 99, 100)] * 4)
    t = simulate_trade(m5, 0, 100.0, 90.0, 120.0, 6.67, CFG, None)
    assert t.exit_reason == "weekend_close" and t.exit_time == pd.Timestamp("2026-01-09 21:45", tz="UTC")


def test_max_hold_deadline_closes_trade():
    m5 = bars(WED, [(100, 101, 99, 100)] * 6)
    t = simulate_trade(m5, 0, 100.0, 90.0, 120.0, 6.67, CFG, m5["time"].iloc[3])
    assert t.exit_reason == "max_hold" and t.exit_time == m5["time"].iloc[3]


def test_trade_stays_open_when_data_ends():
    m5 = bars(WED, [(100, 101, 99, 100)] * 3)
    assert simulate_trade(m5, 0, 100.0, 90.0, 120.0, 6.67, CFG, None).status == "open"


def test_atr_trailing_stop_when_enabled_and_no_fixed_target():
    cfg = load_trendpullback_config(overrides={"risk": {"trailing": {"enabled": True}}})
    rows = [(100, 116, 99, 115), (115, 131, 114, 130), (130, 131, 115, 116)]
    t = simulate_trade(bars(WED, rows), 0, 100.0, 90.0, None, 5.0, cfg, None)
    assert t.exit_reason == "trail" and t.exit_price == pytest.approx(130 - 2 * 5.0)


# ------------------------------------------------------------------ expiry before approval
def test_expiry_states():
    sig_t = pd.Timestamp(WED, tz="UTC")
    calm = bars(WED, [(100, 100.5, 99.5, 100)] * 3)
    assert expiry_status(100.08, 90, sig_t, calm, sig_t + pd.Timedelta(minutes=15), CFG, 0.08) == "pending"
    assert expiry_status(100.08, 90, sig_t, calm, sig_t + pd.Timedelta(minutes=60), CFG, 0.08) == "expired_time"
    chase = bars(WED, [(100, 103, 99.5, 102)])
    assert expiry_status(100.08, 90, sig_t, chase, sig_t + pd.Timedelta(minutes=5), CFG, 0.08) == "expired_chase"
    stop = bars(WED, [(100, 100, 89, 89)])
    assert expiry_status(100.08, 90, sig_t, stop, sig_t + pd.Timedelta(minutes=5), CFG, 0.08) == "expired_stop"


# ------------------------------------------------------------------ sizing (shared rules)
def test_500_account_wide_stop_is_unsizable():
    d = size_signal(CFG, 2000.0, 1990.0)            # $10 stop: 0.01 lot risks $10 = 2%
    assert d.status == "UNSIZABLE" and d.lots == 0 and d.min_lot_risk_pct == pytest.approx(2.0)


def test_500_account_small_stop_is_executable_at_min_lot():
    d = size_signal(CFG, 2000.0, 1998.0)            # $2 stop: 0.01 lot risks $2 = 0.4%
    assert d.executable and d.lots == pytest.approx(0.01) and d.risk_pct == pytest.approx(0.4)
    assert d.margin_required == pytest.approx(0.01 * 100 * 2000 / 500)


def test_combined_open_risk_never_above_1pct():
    assert size_signal(CFG, 2000.0, 1998.0, open_risk_money=2.5).executable      # 0.5% + 0.4%
    assert size_signal(CFG, 2000.0, 1998.0, open_risk_money=4.0).status == "BLOCKED_OPEN_RISK"


def test_sync_open_risk_adds_executable_open_and_skips_paper(tmp_path):
    b = Builder()
    b.trend(61)
    b.dip(2)
    b.signal_candle()
    cfg = cfg_small(account={"balance": 100000}, risk={"close_before_weekend": False, "tp_r": 50,
                                                       "breakeven": {"enabled": False}})
    sigs = scan(b.m5(), cfg).signals
    book = OpenRiskBook(tmp_path / "open_risk.json")
    sync_open_risk(book, sigs)
    assert book.total() == pytest.approx(sigs[0].risk_money)
    paper = scan(b.m5(), cfg_small()).signals
    book2 = OpenRiskBook(tmp_path / "other.json")
    sync_open_risk(book2, paper)
    assert book2.total() == 0


# ------------------------------------------------------------------ config rules
def test_repository_config_holds_the_approved_decisions():
    c = CFG
    assert c.setup.touch_lookback_bars == 0                       # decision 1: same candle
    assert c.risk.close_before_weekend and c.risk.weekend_close_ny == "16:45"   # decision 2
    assert c.risk.stop_mode == "atr" and c.risk.stop_atr_mult == 1.5             # decision 4
    assert c.risk.risk_per_trade_pct == 0.5 and c.risk.max_combined_open_pct == 1.0
    assert c.account.balance == 500 and c.account.leverage == 500
    assert c.risk.tp_r == 2.0 and c.risk.breakeven.enabled and not c.risk.trailing.enabled
    assert c.filters.enabled_names() == []
    assert c.costs.min_spread == 0.08 and c.costs.commission_per_lot == 0
    assert c.direction == "buy_only" and c.execution_mode == "signals_only"


@pytest.mark.parametrize("override", [
    {"direction": "both"},
    {"execution_mode": "live"},
    {"manual_approval_required": False},
    {"risk": {"risk_per_trade_pct": 0.6}},
    {"risk": {"max_combined_open_pct": 1.5}},
    {"risk": {"stop_atr_mult": 0.8}},
    {"symbol": "EURUSD"},
    {"unknown_key": 1},
])
def test_config_rejects_rule_breaking_values(override):
    with pytest.raises(ValidationError):
        load_trendpullback_config(overrides=override)


# ------------------------------------------------------------------ store, report, CLI
def test_store_never_stores_a_key_twice_even_after_restart(tmp_path):
    b = Builder()
    b.trend(61)
    b.dip(2)
    b.signal_candle()
    sig = scan(b.m5(), cfg_small()).signals[0]
    db = tmp_path / "s.sqlite"
    st = SignalStore(db)
    assert st.add_signal(sig) is True
    st.close()
    st = SignalStore(db)
    assert st.has(sig.key) and st.add_signal(sig) is False
    assert len(st.signals()) == 1
    st.close()


def test_report_separates_paper_and_executable():
    b = Builder()
    b.trend(61)
    b.dip(2)
    b.signal_candle()
    b.away(5, step=8)
    paper = summarize(scan(b.m5(), cfg_small()).signals)
    assert paper["paper"]["signals"] == 1 and paper["executable"]["signals"] == 0
    assert paper["not_executable"]["unsizable"] == 1
    big = summarize(scan(b.m5(), cfg_small(account={"balance": 100000})).signals)
    assert big["executable"]["signals"] == 1 and "net_money" in big["executable"]


def test_cli_scan_writes_signals(tmp_path, capsys):
    b = Builder()
    b.trend(61)
    b.dip(2)
    b.signal_candle()
    m5_path = tmp_path / "m5.parquet"
    b.m5().to_parquet(m5_path)
    cfg_path = tmp_path / "tp.yaml"
    import yaml
    from .trendpullback_helpers import SMALL
    cfg_path.write_text(yaml.safe_dump(SMALL))
    assert cli_main(["scan", "--m5", str(m5_path), "--config", str(cfg_path), "--db", str(tmp_path / "x.sqlite")]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["new_signals_stored"] == 1 and out["summary"]["paper"]["signals"] == 1


def test_backtest_report_on_synthetic_data(tmp_path):
    from quant_engine.trendpullback.backtest import metrics, run_backtest
    m = metrics(pd.Series([1.0, -1.0, 2.0, -1.0, -1.0]))
    assert m["profit_factor"] == 1.0 and m["longest_losing_streak"] == 2 and m["max_drawdown_r"] == 2.0
    b = Builder()
    b.trend(61)
    b.dip(2)
    b.signal_candle()
    b.away(5, step=8)
    rep = run_backtest(b.m5(), cfg_small(), random_runs=2)
    full = rep["periods"]["full_history"]
    assert full["trades"] == 1 and full["exit_reasons"] == {"tp": 1}
    assert full["executable_on_500"]["unsizable"] == 1
    assert len(rep["trades"]) == 1
