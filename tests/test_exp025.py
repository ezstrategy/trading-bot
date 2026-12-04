"""EXP-025 research rules on synthetic bars (no MT5)."""
import numpy as np
import pandas as pd

from quant_engine.research.exp025 import Params, metrics, mirror_bars, prepare, simulate


def _bars(prices, start="2024-03-05 14:00", spread=8.0):
    t = pd.date_range(start, periods=len(prices), freq="5min", tz="UTC")
    p = np.asarray(prices, float)
    return pd.DataFrame({"time": t, "open": p, "high": p + 0.5, "low": p - 0.5, "close": p, "spread": spread})


def test_mirror_swaps_high_low():
    b = _bars([100, 101])
    m = mirror_bars(b, 1000)
    assert (m["high"] == 1000 - b["low"]).all() and (m["low"] == 1000 - b["high"]).all()
    assert (m["high"] >= m["low"]).all()


def test_sell_hits_target_and_pays_spread():
    df = prepare(_bars([100, 99, 97, 95, 93, 90, 88]))
    sig = pd.DataFrame([{"entry_idx": 1, "direction": -1, "stop_dist": 2.0, "day": df["day"].iat[1],
                         "close_time": df["time"].iat[1]}])
    t = simulate(df, sig, Params())
    assert len(t) == 1 and t["reason"].iat[0] == "tp"
    assert t["entry"].iat[0] == 99 and abs(t["r"].iat[0] - 2.0) < 1e-9


def test_stop_checked_first_and_flat_before_next_day():
    df = prepare(_bars([100, 100, 100, 100]))
    sig = pd.DataFrame([{"entry_idx": 1, "direction": 1, "stop_dist": 0.4, "day": df["day"].iat[1],
                         "close_time": df["time"].iat[1]}])
    t = simulate(df, sig, Params())
    assert t["reason"].iat[0] == "stop" and t["r"].iat[0] == -1.0
    assert metrics(t)["trades"] == 1
