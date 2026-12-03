"""EXP-LL1: does AUDUSD lead XAUUSD? Lead-lag research on MT5 bars (research only, no signals).

Question (owner, 2026-12-03, from an Instagram claim): "when gold is unclear, check AUDUSD;
AUDUSD usually reveals gold's next direction". We test that on the owner's MT5 history:

1. Same-bar correlation of close-to-close returns, and how often it breaks down (per day / week).
2. Lagged cross-correlation: corr(AUDUSD return of bar t, gold return of bar t+k), k = 1..5,
   next to the reverse direction (gold leading AUDUSD) as a sanity check.
3. A simple rule: after AUDUSD makes a strong move (|return| above its own trailing 90th
   percentile, computed only from earlier bars), trade gold in that direction at the close of
   that bar and exit after N bars. Costs: 0.08 spread on gold per trade, no commission, no swap.
   Variant "gold unclear": same, but only when gold's own bar was small (below its trailing median).

No look-ahead: a decision at the close of bar t uses only bars that closed at or before t, and
the strong-move threshold is a trailing quantile shifted by one bar. Returns are only computed
between bars exactly one timeframe apart on BOTH symbols (gaps and weekends are skipped).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

TF_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "H1": 60}
# Pairs with USD as the base currency move opposite to gold, so "follow" means trade gold the other way.
USD_BASE_SIGN = {"USDJPY": -1, "USDCHF": -1}


def aligned_returns(gold: pd.DataFrame, aud: pd.DataFrame, tf_minutes: int) -> pd.DataFrame:
    """Join two bar frames on candle open time and return one row per bar with both returns.

    Columns: time, g_close, g_ret (gold $ change), a_ret (AUDUSD log return), g_lret (gold log return).
    A row is kept only if both symbols have the previous bar exactly ``tf_minutes`` earlier.
    """
    g = gold[["time", "close"]].rename(columns={"close": "g_close"})
    a = aud[["time", "close"]].rename(columns={"close": "a_close"})
    m = g.merge(a, on="time", how="inner").sort_values("time").reset_index(drop=True)
    step = pd.Timedelta(minutes=tf_minutes)
    ok = m["time"].diff() == step
    m["g_ret"] = m["g_close"].diff()
    m["g_lret"] = np.log(m["g_close"]).diff()
    m["a_ret"] = np.log(m["a_close"]).diff()
    m.loc[~ok, ["g_ret", "g_lret", "a_ret"]] = np.nan
    return m


def _corr(x: pd.Series, y: pd.Series) -> tuple[float, int]:
    d = pd.concat([x, y], axis=1).dropna()
    if len(d) < 30:
        return float("nan"), len(d)
    return float(d.iloc[:, 0].corr(d.iloc[:, 1])), len(d)


def lag_table(m: pd.DataFrame, max_lag: int = 5) -> list[dict]:
    """Correlation of AUD return at t with gold return at t+k (and the reverse), k = 0..max_lag.

    Lags only count when the k later bars are consecutive (no gap), checked via time difference.
    """
    rows = []
    step = m["time"].diff().dropna().mode().iloc[0]
    for k in range(0, max_lag + 1):
        later_ok = (m["time"].shift(-k) - m["time"]) == step * k
        g_fwd = m["g_lret"].shift(-k).where(later_ok)
        a_fwd = m["a_ret"].shift(-k).where(later_ok)
        c_ag, n = _corr(m["a_ret"], g_fwd)      # AUD leads gold
        c_ga, _ = _corr(m["g_lret"], a_fwd)     # gold leads AUD
        rows.append({"lag": k, "aud_leads_gold": round(c_ag, 4), "gold_leads_aud": round(c_ga, 4),
                     "n": n, "noise_band_95": round(1.96 / np.sqrt(max(n, 1)), 4)})
    return rows


def breakdown(m: pd.DataFrame, freq: str) -> dict:
    """Same-bar correlation per calendar period (``D`` or ``W``): how often it is weak or negative."""
    d = m.dropna(subset=["g_lret", "a_ret"])
    per = d.groupby(d["time"].dt.tz_convert("UTC").dt.tz_localize(None).dt.to_period(freq).astype(str))
    vals = per.apply(lambda x: x["g_lret"].corr(x["a_ret"]) if len(x) >= 20 else np.nan).dropna()
    if vals.empty:
        return {"periods": 0}
    same_sign = (np.sign(d["g_lret"]) == np.sign(d["a_ret"]))[(d["g_lret"] != 0) & (d["a_ret"] != 0)]
    return {"periods": int(len(vals)), "median_corr": round(float(vals.median()), 3),
            "pct_below_0.2": round(float((vals < 0.2).mean() * 100), 1),
            "pct_negative": round(float((vals < 0).mean() * 100), 1),
            "bars_same_direction_pct": round(float(same_sign.mean() * 100), 1)}


def follow_rule(m: pd.DataFrame, lookback: int = 2000, q: float = 0.9, hold: int = 1,
                spread: float = 0.08, gold_unclear: bool = False, move_bars: int = 1,
                sign: int = 1) -> dict:
    """Trade gold in AUDUSD's direction after a strong AUDUSD move; exit after ``hold`` bars.

    Strong move: |AUD return over the last ``move_bars`` bars| above the trailing ``q`` quantile of
    that same quantity over the previous ``lookback`` bars (shifted one bar: no look-ahead).
    ``gold_unclear``: only when gold's own move over those bars was below its trailing median.
    Entry at gold close of the signal bar, exit at gold close ``hold`` bars later, minus ``spread``.
    ``sign`` = -1 for leaders quoted with USD as base (USDJPY, USDCHF): gold is traded opposite.
    Trades do not overlap. Gross/net are in gold dollars per 1 oz-equivalent ($ move of price).
    """
    a_mv = m["a_ret"].rolling(move_bars).sum()
    g_mv = m["g_ret"].rolling(move_bars).sum()
    thr = a_mv.abs().rolling(lookback, min_periods=lookback // 2).quantile(q).shift(1)
    g_med = g_mv.abs().rolling(lookback, min_periods=lookback // 2).median().shift(1)
    step = m["time"].diff().dropna().mode().iloc[0]
    exit_ok = (m["time"].shift(-hold) - m["time"]) == step * hold
    fwd = (m["g_close"].shift(-hold) - m["g_close"]).where(exit_ok)
    sig = (a_mv.abs() > thr) & fwd.notna()
    if gold_unclear:
        sig &= g_mv.abs() < g_med
    idx = np.flatnonzero(sig.to_numpy())
    taken, last = [], -10**9
    for i in idx:
        if i >= last + hold:
            taken.append(i)
            last = i
    if not taken:
        return {"trades": 0}
    t = np.array(taken)
    direction = sign * np.sign(a_mv.to_numpy()[t])
    gross = direction * fwd.to_numpy()[t]
    net = gross - spread
    g_abs = np.abs(fwd.to_numpy()[t])
    return {"trades": int(len(t)), "gold_followed_pct": round(float((gross > 0).mean() * 100), 1),
            "avg_gross_usd": round(float(gross.mean()), 4), "avg_net_usd": round(float(net.mean()), 4),
            "total_net_usd": round(float(net.sum()), 2), "avg_abs_gold_move_usd": round(float(g_abs.mean()), 3),
            "net_positive_pct": round(float((net > 0).mean() * 100), 1),
            "t_stat_gross": round(float(gross.mean() / (gross.std(ddof=1) / np.sqrt(len(gross)))), 2)
            if len(gross) > 2 else None}


def analyse(gold: pd.DataFrame, aud: pd.DataFrame, tf: str, start: str | None = None,
            spread: float = 0.08, sign: int = 1) -> dict:
    """Run the full lead-lag study for one timeframe and an optional UTC start date."""
    m = aligned_returns(gold, aud, TF_MINUTES[tf])
    if start:
        m = m[m["time"] >= pd.Timestamp(start, tz="UTC")].reset_index(drop=True)
    out: dict = {"tf": tf, "start": str(m["time"].min()), "end": str(m["time"].max()),
                 "bars": int(m["g_lret"].notna().sum())}
    out["lags"] = lag_table(m)
    out["daily_breakdown"] = breakdown(m, "D") if tf in ("M1", "M5", "M15") else None
    out["weekly_breakdown"] = breakdown(m, "W")
    lb = {"M1": 3000, "M5": 2000, "M15": 1000, "H1": 500}[tf]
    rules = {}
    for mb in (1, 2):
        for hold in (1, 3):
            for unclear in (False, True):
                key = f"aud_move_{mb}bar_hold_{hold}" + ("_gold_unclear" if unclear else "")
                rules[key] = follow_rule(m, lookback=lb, hold=hold, spread=spread,
                                         gold_unclear=unclear, move_bars=mb, sign=sign)
    out["follow_rule"] = rules
    return out


def main(argv: list[str] | None = None) -> None:
    """CLI: python -m quant_engine.research.leadlag --raw data/raw --out reports/leadlag_audusd."""
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--raw", default="data/raw")
    p.add_argument("--out", default="reports/leadlag_audusd")
    p.add_argument("--spread", type=float, default=0.08)
    p.add_argument("--leader", default="AUDUSD", help="the market tested as a leader of gold")
    a = p.parse_args(argv)
    raw = Path(a.raw)
    leader = a.leader.upper()
    sign = USD_BASE_SIGN.get(leader, 1)
    res: dict = {"leader": leader, "sign": sign, "spread": a.spread, "runs": []}
    for tf in ("M1", "M5", "M15", "H1"):
        path = raw / leader / f"{tf}.parquet"
        if not path.exists():
            print(f"skip {leader} {tf}: no data")  # CLI output
            continue
        g = pd.read_parquet(raw / "XAUUSD" / f"{tf}.parquet")
        au = pd.read_parquet(path)
        for start in ("2023-01-01", None):
            if tf == "M1" and start is None:
                continue  # M1 history is only a few months; one run is enough
            r = analyse(g, au, tf, start, a.spread, sign)
            r["window"] = "2023+" if start else "full"
            res["runs"].append(r)
            print(json.dumps({k: r[k] for k in ("tf", "window", "start", "end", "bars")}))  # CLI output
    out = Path(a.out if a.out != "reports/leadlag_audusd" or leader == "AUDUSD" else f"reports/leadlag_{leader.lower()}")
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(res, indent=2))
    print(f"wrote {out / 'report.json'}")


if __name__ == "__main__":
    main()
