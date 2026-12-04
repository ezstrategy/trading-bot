"""EXP-TP2 SELL mirror: a reflected BUY setup must give the mirrored SELL with short-side costs."""
import pandas as pd
import pytest

from quant_engine.trendpullback import scan
from quant_engine.trendpullback.backtest import trade_table
from quant_engine.trendpullback.sell_mirror import mirror_m5, run_sell_backtest, unmirror_trades

from .trendpullback_helpers import Builder, cfg_small

K = 4000.0


def _buy_world():
    b = Builder()
    b.trend(61)
    b.dip(2)
    b.signal_candle()
    b.trend(30)
    return b.m5()


def _real_down(buy: pd.DataFrame, cfg) -> pd.DataFrame:
    """Real bid bars whose ask-mirror equals ``buy`` shifted by -K (a mirrored downtrend)."""
    s = (buy["spread"] * cfg.costs.point).clip(lower=cfg.costs.min_spread)
    d = buy.copy()
    d["open"] = K - buy["open"] - s
    d["close"] = K - buy["close"] - s
    d["high"] = K - buy["low"] - s
    d["low"] = K - buy["high"] - s
    return d


def test_mirror_reflects_on_ask():
    cfg = cfg_small()
    m5 = _buy_world()
    mir = mirror_m5(m5, cfg)
    assert (mir["open"] == -(m5["open"] + 0.08)).all()
    assert (mir["high"] == -(m5["low"] + 0.08)).all()
    assert (mir["low"] <= mir["open"]).all() and (mir["high"] >= mir["close"]).all()


def test_downtrend_rally_gives_mirrored_sell():
    cfg = cfg_small()
    buy = _buy_world()
    real = _real_down(buy, cfg)
    up = scan(buy, cfg)
    dn = scan(mirror_m5(real, cfg), cfg)
    assert up.counts.get("signal") == dn.counts.get("signal") == 1
    su, sd = up.signals[0], dn.signals[0]
    assert sd.signal_time == su.signal_time
    # real SELL entry = bid at the entry-bar open
    t = sd.entry_bar_time
    bid_open = real.set_index("time").loc[t, "open"]
    assert -sd.entry == pytest.approx(bid_open, abs=1e-6)
    assert -sd.entry == pytest.approx(K - su.entry, abs=1e-6)
    assert -sd.stop > -sd.entry and -sd.tp < -sd.entry       # stop above, target below
    assert sd.trade.r_multiple == pytest.approx(su.trade.r_multiple)


def test_sell_exit_is_on_the_ask():
    cfg = cfg_small()
    real = _real_down(_buy_world(), cfg)
    tt = unmirror_trades(trade_table(scan(mirror_m5(real, cfg), cfg).signals))
    row = tt.iloc[0]
    assert row["direction"] == "SELL"
    if row["exit_reason"] == "tp":
        # TP was hit when the ask low reached it: bid low + spread <= tp
        bars = real.loc[real["time"] == row["exit_time"]].iloc[0]
        assert bars["low"] + 0.08 <= row["tp"] + 1e-9
    r = (row["entry"] - row["exit_price"]) / (row["stop"] - row["entry"])
    assert r == pytest.approx(row["r"], abs=1e-3)


def test_uptrend_gives_no_sell():
    cfg = cfg_small()
    assert scan(mirror_m5(_buy_world(), cfg), cfg).counts.get("signal", 0) == 0


def test_run_sell_backtest_report():
    cfg = cfg_small()
    rep = run_sell_backtest(_real_down(_buy_world(), cfg), cfg, random_runs=2)
    assert rep["direction"].startswith("SELL")
    assert (rep["trades"]["direction"] == "SELL").all()
    full = rep["periods"]["full_history"]
    assert "gold_change" in full and "buy_and_hold" not in full
