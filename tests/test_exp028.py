"""EXP-028 Asian-range-low bounce rules on synthetic bars (no MT5)."""
import numpy as np
import pandas as pd

from quant_engine.research.exp025 import Params, prepare, simulate
from quant_engine.research.exp028 import Rules, asian_ranges, h4_from_m5, signals


def _day(range_lo=100.0, range_hi=110.0, sweep=True):
    """Winter day: Asian range 20:00-01:00 NY (01:00-06:00 UTC), then a bounce candle at 01:05 NY close."""
    t = pd.date_range("2024-01-09 01:00", "2024-01-09 20:55", freq="5min", tz="UTC")
    p = np.full(len(t), 105.0)
    df = pd.DataFrame({"time": t, "open": p, "high": p + 0.1, "low": p - 0.1, "close": p, "spread": 8.0})
    df.loc[0, "low"], df.loc[1, "high"] = range_lo, range_hi   # range extremes inside 20:00-01:00 NY
    k = 60  # 06:00 UTC = 01:00 NY, first candle after the range
    df.loc[k, ["open", "high", "low", "close"]] = [100.5, 101.0, 99.0 if sweep else 100.5, 100.8]
    df.loc[k + 1:, ["open", "close"]] = 101.0
    df.loc[k + 1:, "high"], df.loc[k + 1:, "low"] = 101.1, 100.9
    df.loc[k + 10, "high"] = 111.0  # later rally reaches the range high
    return df


def test_range_uses_only_asian_candles():
    df = prepare(_day())
    rng = asian_ranges(df, Rules())
    row = rng.iloc[0]
    assert row["lo"] == 100.0 and row["hi"] == 110.0
    assert row["ready_utc"] == pd.Timestamp("2024-01-09 06:00", tz="UTC")


def test_c1_buy_after_wick_below_and_level_target():
    df = prepare(_day())
    s = signals(df, Rules(), "C1", False, True)
    b = s[s["direction"] == 1].iloc[0]
    assert b["close_time"] == pd.Timestamp("2024-01-09 06:05", tz="UTC")  # after the range is complete
    assert b["entry_idx"] == 61 and b["tp_level"] == 110.0
    assert abs(b["stop_level"] - (99.0 - 0.0002 * 100.8)) < 1e-9
    t = simulate(df, s[s["direction"] == 1], Params(), stop_from_level=True)
    assert t.iloc[0]["reason"] == "tp" and t.iloc[0]["r"] > 1


def test_c1_needs_a_break_but_c2_does_not():
    df = prepare(_day(sweep=False))
    assert (signals(df, Rules(), "C1", False, True)["direction"] == 1).sum() == 0
    assert (signals(df, Rules(), "C2", False, True)["direction"] == 1).sum() == 1


def test_h4_filter_blocks_without_trend():
    df = prepare(_day())
    s = signals(df, Rules(), "C1", True, True, h4_from_m5(df))
    assert s.empty  # not enough history for a trend: neutral, so no trade


def test_h4_alignment_is_broker_time():
    df = prepare(_day())
    h4 = h4_from_m5(df)
    # Winter: broker H4 candles open at 22:00, 02:00, 06:00, ... UTC
    assert set(h4["time"].dt.hour) <= {22, 2, 6, 10, 14, 18}


def test_fixed_pip_target_from_actual_entry():
    df = prepare(_day())
    s = signals(df, Rules(), "C1", False, False).assign(tp_dist=1.0)
    t = simulate(df, s[s["direction"] == 1], Params(), stop_from_level=True)
    row = t.iloc[0]
    assert abs(row["tp"] - (row["entry"] + 1.0)) < 1e-9  # $1 = 10 pips at $0.10 per pip


def _thirds_bars(path):
    """Winter day with a C1 bounce at 06:00 UTC, then a scripted path of (high, low) per bar."""
    df = _day()
    k = 61
    for n, (hi, lo) in enumerate(path):
        df.loc[k + n, ["open", "high", "low", "close"]] = [101.0, hi, lo, 101.0]
    df.loc[k + len(path):, ["open", "high", "low", "close"]] = 101.0
    df.loc[k + 10, "high"] = 101.0  # remove the rally of _day()
    return prepare(df)


def test_thirds_all_targets():
    from quant_engine.research.exp028 import simulate_thirds
    df = _thirds_bars([(101.0, 101.0)])
    s = signals(df, Rules(), "C1", False, False)
    s = s[s["direction"] == 1]
    entry = 101.0 + 0.08
    risk = entry - float(s["stop_level"].iat[0])
    df.loc[62, "high"] = entry + 3.1 * risk  # one bar fills all three targets
    t = simulate_thirds(df, s, Params(), move_to_be=False)
    assert t.iloc[0]["reason"] == "tp3" and abs(t.iloc[0]["r"] - 2.0) < 1e-9


def test_thirds_be_vs_original_stop():
    from quant_engine.research.exp028 import simulate_thirds
    df = _thirds_bars([(101.0, 101.0)])
    s = signals(df, Rules(), "C1", False, False)
    s = s[s["direction"] == 1]
    entry = 101.0 + 0.08
    risk = entry - float(s["stop_level"].iat[0])
    df.loc[62, "high"] = entry + 1.05 * risk   # TP1 only
    df.loc[63, "low"] = entry - 0.5 * risk     # back below entry, not to the stop
    df.loc[64, "low"] = entry - 1.5 * risk     # then through the original stop
    be = simulate_thirds(df, s, Params(), move_to_be=True).iloc[0]
    s0 = simulate_thirds(df, s, Params(), move_to_be=False).iloc[0]
    assert abs(be["r"] - 1 / 3) < 1e-9 and be["reason"] == "stop_after_tp1"
    assert abs(s0["r"] - (1 / 3 - 2 / 3)) < 1e-9
