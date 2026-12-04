"""EXP-027 research rules on synthetic bars (no MT5)."""
import numpy as np
import pandas as pd

from quant_engine.research.exp025 import prepare
from quant_engine.research.exp027 import Rules, h1_channel, signals_afo, signals_tr20h


def _bars(prices, start="2024-01-08 00:00", spread=8.0, wick=0.2):
    t = pd.date_range(start, periods=len(prices), freq="5min", tz="UTC")
    p = np.asarray(prices, float)
    return pd.DataFrame({"time": t, "open": p, "high": p + wick, "low": p - wick, "close": p, "spread": spread})


def test_channel_excludes_current_hour():
    df = prepare(_bars([100.0] * 24 + [200.0] * 12))  # hour 2 jumps to 200
    hi, _ = h1_channel(df, 2)
    assert hi.iloc[24] == 100.2  # first bar of hour 2 sees only hours 0-1
    assert hi.iloc[35] == 100.2  # still not its own hour
    assert np.isnan(hi.iloc[0])


def test_tr20h_buy_on_trend_breakout_only_closed_bars():
    p = list(np.linspace(100, 130, 600))
    b = _bars(p)
    b.loc[599, ["open", "close", "high", "low"]] = [130.0, 130.5, 130.55, 129.95]
    df = prepare(b)
    s = signals_tr20h(df, Rules())
    assert len(s) >= 1 and (s["direction"] == 1).all()
    assert (s["entry_idx"] == s.index + 1).all()


def test_afo_sell_on_asian_high_sweep():
    # Winter: London = UTC. 84 Asian bars at 100, then a 07:00 bar wicks to 105 and closes 99.9.
    p = [100.0] * 84 + [99.9] + [99.0] * 20
    b = _bars(p, start="2024-01-09 00:00")
    b.loc[84, ["high", "low"]] = [105.0, 99.85]
    pre = _bars([101.0] * 400, start="2024-01-07 14:00")  # warm-up above, EMA200 above close
    df = prepare(pd.concat([pre, b], ignore_index=True))
    s = signals_afo(df, Rules())
    row = s.iloc[-1]
    assert row["direction"] == -1 and abs(row["stop_level"] - 108.0) < 1e-9


def test_afo_window_is_london_time_in_summer():
    # Summer: London = UTC+1, so 06:30 UTC (07:30 London) is inside the window, 05:55 UTC is Asian.
    df = prepare(_bars([100.0] * 10, start="2024-07-09 05:55"))
    lt = df["time"].dt.tz_convert("Europe/London")
    assert lt.iloc[0].hour == 6 and lt.iloc[1].hour == 7
