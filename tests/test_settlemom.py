"""Tests for research/settlemom.py (EXP-024): no MT5 needed, synthetic M5 bars only."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from quant_engine.research.settlemom import (SettleMomConfig, daily_table, h1_atr_at, main, metrics,
                                             prepare_trades, simulate, step_a, step_b)

CFG = SettleMomConfig(lookback_days=5, random_resamples=20)


def make_m5(n_days: int = 120, beta: float = 0.0, seed: int = 0, start: str = "2022-11-01") -> pd.DataFrame:
    """Weekday M5 bid bars 00:00-23:55 New York; the 13:00-13:30 drift = beta x the 08:20-08:50 move."""
    rng = np.random.default_rng(seed)
    rows = []
    price = 2000.0
    for d in pd.bdate_range(start, periods=n_days):
        ny = pd.date_range(d, periods=288, freq="5min", tz="America/New_York")
        rets = rng.normal(0, 0.0004, 288)
        m = ny.hour * 60 + ny.minute
        morning = rets[(m >= 500) & (m < 530)].sum()
        rets[(m >= 780) & (m < 810)] += beta * morning / 6
        for t, r in zip(ny, rets):
            o = price
            c = price * np.exp(r)
            rows.append((t.tz_convert("UTC"), o, max(o, c) + 0.1, min(o, c) - 0.1, c, 8.0))
            price = c
    return pd.DataFrame(rows, columns=["time", "open", "high", "low", "close", "spread"])


def test_daily_table_uses_only_window_prices_and_skips_incomplete_days():
    m5 = make_m5(10)
    ny = pd.DatetimeIndex(m5["time"]).tz_convert("America/New_York")
    first = ny.normalize()[0]
    drop = (ny.normalize() == first) & (ny.hour == 10) & (ny.minute == 0)
    days, skips = daily_table(m5[~drop].reset_index(drop=True), CFG)
    assert skips["skipped_incomplete_window"] == 1 and len(days) == 9
    d = days.index[0]
    sel = m5[(ny.tz_localize(None).normalize() == d)]
    mins = pd.DatetimeIndex(sel["time"]).tz_convert("America/New_York")
    mm = mins.hour * 60 + mins.minute
    assert days.loc[d, "p_ms"] == sel.loc[mm == 500, "open"].iloc[0]
    assert days.loc[d, "p_te"] == sel.loc[mm == 810, "open"].iloc[0]
    assert np.isclose(days.loc[d, "r1"], np.log(days.loc[d, "p_me"] / days.loc[d, "p_ms"]))


def test_no_lookahead_r1_and_atr_unchanged_by_later_data():
    m5 = make_m5(30, seed=3)
    days, _ = daily_table(m5, CFG)
    atr = h1_atr_at(m5, days["t_entry"], 14)
    d = days.index[20]
    cut = days.loc[d, "t_entry"]
    later = m5["time"] >= cut
    m5b = m5.copy()
    m5b.loc[later, ["open", "high", "low", "close"]] *= 1.5   # change everything from 13:00 on
    atr_b = h1_atr_at(m5b, days["t_entry"], 14)
    assert atr.loc[d] == pytest.approx(atr_b.loc[d])
    days_b, _ = daily_table(m5b, CFG)
    assert days_b.loc[d, "r1"] == pytest.approx(days.loc[d, "r1"])


def test_threshold_uses_earlier_days_only():
    m5 = make_m5(40, seed=5)
    days, _ = daily_table(m5, CFG)
    tr = prepare_trades(days, m5, CFG, use_filter=False)
    d = tr.index[3]
    pos = days.index.get_loc(d)
    expect = days["r1"].abs().iloc[pos - CFG.lookback_days:pos].quantile(0.5)
    assert tr.loc[d, "r1_threshold"] == pytest.approx(expect)


def test_simulate_costs_and_stop():
    days = pd.DataFrame({"p_ts": [100.0, 100.0], "p_te": [102.0, 102.0], "spread_entry": [0.0, 0.0],
                         "spread_exit": [0.0, 0.0], "stop_dist": [1.0, 1.0], "win_low": [99.5, 98.0],
                         "win_high_ask": [102.5, 102.5]})
    r = simulate(days, np.array([1.0, 1.0]), CFG)
    # buy at 100 + 0.08 + 0.02, exit 102 - 0.02 -> +1.88R; second day stop hit -> -1.02R
    assert r[0] == pytest.approx(1.88)
    assert r[1] == pytest.approx(-1.02)
    rs = simulate(days.iloc[:1], np.array([-1.0]), CFG)
    assert rs[0] == pytest.approx(-1.02)   # sell stopped at 101.0 by the 102.5 ask high


def test_metrics_drawdown_and_streak():
    m = metrics(np.array([1.0, -1.0, -1.0, -1.0, 2.0]), 0.5)
    assert m["max_losing_streak"] == 3 and m["max_dd_pct"] == pytest.approx(1.5)
    assert m["profit_factor"] == pytest.approx(1.0)


def test_step_a_detects_planted_momentum_and_not_noise():
    m5 = make_m5(260, beta=2.0, seed=1, start="2022-03-01")
    days, _ = daily_table(m5, CFG)
    tab, go = step_a(days)
    assert go and tab.set_index("period").loc["all", "slope"] > 0
    noise, _ = daily_table(make_m5(260, beta=0.0, seed=2, start="2022-03-01"), CFG)
    _, go0 = step_a(noise)
    assert not go0


def test_step_b_runs_with_controls():
    m5 = make_m5(80, beta=2.0, seed=4, start="2022-10-01")
    days, _ = daily_table(m5, CFG)
    res = step_b(days, m5, CFG)
    base = res["tables"]["baseline"].set_index("period")
    off = res["tables"]["filter_off"].set_index("period")
    assert off.loc["all", "trades"] >= base.loc["all", "trades"] > 0
    assert {"random_pctile", "always_long_avg_r", "reversed_avg_r", "executable_500"} <= set(base.columns)


def test_cli_writes_outputs(tmp_path):
    m5 = make_m5(70, beta=2.0, seed=6, start="2022-10-01")
    p = tmp_path / "M5.parquet"
    m5.to_parquet(p)
    cfgp = tmp_path / "c.yaml"
    cfgp.write_text("settlemom:\n  lookback_days: 5\n  random_resamples: 10\n")
    assert main(["--m5", str(p), "--config", str(cfgp), "--out", str(tmp_path / "o"), "--force-step-b"]) == 0
    assert (tmp_path / "o" / "step_a.csv").exists() and (tmp_path / "o" / "step_b_baseline.csv").exists()
