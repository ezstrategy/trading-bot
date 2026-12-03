"""Tests for the AUDUSD -> XAUUSD lead-lag research module (synthetic data, no MT5)."""
import numpy as np
import pandas as pd

from quant_engine.research.leadlag import aligned_returns, analyse, follow_rule, lag_table


def _bars(closes, start="2024-01-01", minutes=5):
    t = pd.date_range(start, periods=len(closes), freq=f"{minutes}min", tz="UTC")
    return pd.DataFrame({"time": t, "close": closes})


def _pair(lead: bool, n=6000, seed=1):
    rng = np.random.default_rng(seed)
    a = rng.normal(0, 0.0005, n)
    g = rng.normal(0, 0.0005, n)
    if lead:
        g[1:] += 2 * a[:-1]  # gold copies AUD one bar later
    aud = _bars(0.66 * np.exp(np.cumsum(a)))
    gold = _bars(2000 * np.exp(np.cumsum(g)))
    return gold, aud


def test_detects_planted_lead():
    gold, aud = _pair(lead=True)
    m = aligned_returns(gold, aud, 5)
    lags = {r["lag"]: r for r in lag_table(m)}
    assert lags[1]["aud_leads_gold"] > 0.5
    assert abs(lags[1]["gold_leads_aud"]) < lags[1]["noise_band_95"] * 2
    r = follow_rule(m, lookback=500, hold=1)
    assert r["trades"] > 100 and r["avg_net_usd"] > 0 and r["gold_followed_pct"] > 70


def test_no_edge_on_independent_series():
    gold, aud = _pair(lead=False)
    m = aligned_returns(gold, aud, 5)
    lags = {r["lag"]: r for r in lag_table(m)}
    assert abs(lags[1]["aud_leads_gold"]) < 3 * lags[1]["noise_band_95"]
    r = follow_rule(m, lookback=500, hold=1)
    assert r["avg_net_usd"] < 0  # spread eats a random coin flip


def test_gaps_are_not_returns():
    gold, aud = _pair(lead=False, n=100)
    gold = gold.drop(index=range(40, 45)).reset_index(drop=True)
    m = aligned_returns(gold, aud, 5)
    after_gap = m.index[m["time"] == pd.Timestamp("2024-01-01", tz="UTC") + pd.Timedelta(minutes=5 * 45)]
    assert m.loc[after_gap, "g_ret"].isna().all()


def test_analyse_runs_with_start():
    gold, aud = _pair(lead=False, n=3000)
    r = analyse(gold, aud, "M5", start="2024-01-02")
    assert r["bars"] > 0 and len(r["lags"]) == 6 and "follow_rule" in r


def test_usd_base_leader_trades_opposite():
    rng = np.random.default_rng(3)
    n = 6000
    a = rng.normal(0, 0.0005, n)
    g = rng.normal(0, 0.0005, n)
    g[1:] -= 2 * a[:-1]  # gold moves opposite to a USD-base pair, one bar later
    m = aligned_returns(_bars(2000 * np.exp(np.cumsum(g))), _bars(150 * np.exp(np.cumsum(a))), 5)
    assert follow_rule(m, lookback=500, sign=-1)["avg_net_usd"] > 0
    assert follow_rule(m, lookback=500, sign=1)["avg_net_usd"] < 0
