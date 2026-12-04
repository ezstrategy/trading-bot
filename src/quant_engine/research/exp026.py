"""EXP-026: closer exits for the live London breakout (plan in docs/EXPERIMENT_LOG.md).

``python -m quant_engine.research.exp026 --m5 M5.parquet --h4 H4.parquet --out reports/exp026``

Entries are the live trades, replayed with the live code (:func:`strategy.london.replay_day`). Only the
exit changes. :func:`walk` re-plays each trade from its fill with the same conventions as
``london._follow`` (stop checked before target, no target on the fill candle, breakeven takes effect
from the next candle, anything open closes at 16:00 NY), plus an optional partial close.
A check reproduces the live exit trade for trade before anything else is reported.
Research only: nothing here changes the live engine. SIGNALS ONLY, no orders.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from ..config import load_config
from ..features.sessions import ny_minutes
from ..strategy import london as lb
from ..timeframes import Timeframe
from .lb_phase2 import holm, paired_boot
from .metrics import core_metrics

# Fixed before the run (EXP-026 plan). part_r / part_frac: share closed at part_r, then stop to entry.
VARIANTS: dict[str, dict] = {
    "A live: 3R, BE 1R": {"target_r": 3.0, "be_r": 1.0, "part_r": None, "part_frac": 0.0},
    "B 2R, BE 1R": {"target_r": 2.0, "be_r": 1.0, "part_r": None, "part_frac": 0.0},
    "C 1.5R, BE 1R": {"target_r": 1.5, "be_r": 1.0, "part_r": None, "part_frac": 0.0},
    "D 1R, no BE": {"target_r": 1.0, "be_r": None, "part_r": None, "part_frac": 0.0},
    "E half at 1R + BE, rest 3R": {"target_r": 3.0, "be_r": 1.0, "part_r": 1.0, "part_frac": 0.5},
    "F half at 1R + BE, rest 2R": {"target_r": 2.0, "be_r": 1.0, "part_r": 1.0, "part_frac": 0.5},
}
BASE = "A live: 3R, BE 1R"
SPLITS = (("2015-2019 (development)", "2015-01-01", "2020-01-01"),
          ("2020-2022 (validation)", "2020-01-01", "2023-01-01"),
          ("2023+ (main)", "2023-01-01", "2100-01-01"))
SLIPPAGE_POINTS = 2.0      # GUESS, per fill, as EXP-016/020
POINT = 0.01


def walk(side: int, entry: float, stop: float, bars: np.ndarray, t, o, h, l, c, sp: float, v: dict
         ) -> tuple[float, bool, str, pd.Timestamp]:
    """Gross R of one trade under exit ``v``; returns (r, first target reached, exit reason, exit bar time)."""
    risk = abs(entry - stop)
    tgt = entry + side * v["target_r"] * risk
    part = entry + side * v["part_r"] * risk if v["part_r"] else None
    frac, banked, took, first_hit = v["part_frac"], 0.0, False, False
    cur, state, i0 = stop, "stop", bars[0]

    def done(px: float, why: str, i: int):
        r_rest = side * (px - entry) / risk
        r = banked + (1 - frac) * r_rest if took else r_rest
        return r, first_hit or why == "target", why, t[i]

    for i in bars:
        if side == 1:
            hi_ = h[i]
            if l[i] <= cur:
                return done(min(o[i], cur) if i > i0 else cur, state, i)
            if i > i0 and hi_ >= tgt:
                return done(max(o[i], tgt), "target", i)
            if part is not None and not took and i > i0 and hi_ >= part:
                took, first_hit = True, True
                banked = frac * side * (max(o[i], part) - entry) / risk
            fav = hi_ - entry
        else:
            lo_ = l[i] + sp
            if h[i] + sp >= cur:
                return done(max(o[i] + sp, cur) if i > i0 else cur, state, i)
            if i > i0 and lo_ <= tgt:
                return done(min(o[i] + sp, tgt), "target", i)
            if part is not None and not took and i > i0 and lo_ <= part:
                took, first_hit = True, True
                banked = frac * side * (min(o[i] + sp, part) - entry) / risk
            fav = entry - lo_
        if v["be_r"] is not None and fav >= v["be_r"] * risk and (cur - entry) * side < 0:
            cur, state = entry, "breakeven_stop"
    last = bars[-1]
    return done(c[last] + (sp if side == -1 else 0.0), "session_close", last)


def load_h4(h4: pd.DataFrame, m5: pd.DataFrame) -> pd.DataFrame:
    """Stored broker H4, extended with H4 candles built from M5 (17:00 NY grid) after its last candle.

    Only complete H4 candles are appended (rule 6); the trend uses closed H4 candles only anyway."""
    last_close = h4["time"].iat[-1] + Timeframe.H4.delta
    rest = m5[m5["time"] >= last_close]
    if rest.empty:
        return h4
    ny = rest["time"].dt.tz_convert("America/New_York")
    start = (ny - pd.Timedelta(hours=1)).dt.floor("4h") + pd.Timedelta(hours=1)   # 17:00 NY grid
    g = rest.assign(k=start.dt.tz_convert("UTC")).groupby("k")
    add = pd.DataFrame({"time": g.size().index, "open": g["open"].first().values, "high": g["high"].max().values,
                        "low": g["low"].min().values, "close": g["close"].last().values,
                        "spread": g["spread"].median().values})
    m5_end = m5["time"].iat[-1] + Timeframe.M5.delta
    add = add[add["time"] + Timeframe.H4.delta <= m5_end]
    return pd.concat([h4, add], ignore_index=True).sort_values("time").reset_index(drop=True)


def trades(m5: pd.DataFrame, h4: pd.DataFrame, strat, sp: float) -> pd.DataFrame:
    """One row per live trade with the gross R of every variant (and the live engine's own R)."""
    t, o, h, l, c = lb._arrays(m5)
    trend = lb.trend_per_candle(t, h4, strat.backtest)
    p = strat.london.model_copy(update={"partial_r": None})    # baseline = the EXP-020 single 3R target
    re_, cl = p.minutes(p.range_end_ny), p.minutes(p.close_ny)
    bar_sp = m5["spread"].to_numpy(float) * POINT
    rows = []
    for day, idx in lb.day_groups(t, strat.sessions):
        d = lb.replay_day(t, o, h, l, c, idx, trend, sp, p, day)
        if not d.side or d.r is None:
            continue
        mins = ny_minutes(t[idx])
        a_idx = idx[(mins >= re_) & (mins < cl)]
        i0 = int(t.get_loc(d.entry_time))
        bars = a_idx[a_idx >= i0]
        risk = abs(d.entry - d.initial_stop)
        row = {"day": day, "entry_time": d.entry_time, "side": "BUY" if d.side == 1 else "SELL",
               "entry": d.entry, "stop": d.initial_stop, "risk": risk, "live_r": d.r,
               "live_exit": d.events[-1].kind, "target_dist_usd": 3.0 * risk,
               "cost_r": (max(bar_sp[i0], sp) - sp + 2 * SLIPPAGE_POINTS * POINT) / risk}
        for name, v in VARIANTS.items():
            r, hit, why, _ = walk(d.side, d.entry, d.initial_stop, bars, t, o, h, l, c, sp, v)
            row[f"{name}|r_gross"], row[f"{name}|hit"], row[f"{name}|exit"] = r, hit, why
        rows.append(row)
    return pd.DataFrame(rows)


def _stats(r: np.ndarray, hit: np.ndarray) -> dict:
    m = core_metrics(r, 0.5)
    if not m.get("trades"):
        return {"trades": 0}
    return {"trades": m["trades"], "win %": round(100 * float((r > 0).mean()), 1),
            "first target reached %": round(100 * float(hit.mean()), 1), "PF": m["profit_factor"],
            "R / trade": round(float(r.mean()), 3), "total R": round(float(r.sum()), 1),
            "max DD % (0.5%)": m["max_drawdown_pct"], "longest losing run": m["max_consecutive_losses"]}


def report(tr: pd.DataFrame, k_cost: float = 1.0) -> dict:
    """Stats per window and variant, paired diffs vs live, Holm on validation, yearly and walk-forward."""
    tt = pd.DatetimeIndex(tr["entry_time"])
    year = tt.year
    out: dict = {"windows": {}, "paired_vs_live": {}, "yearly_R": {}, "walk_forward": {}}
    R = {n: (tr[f"{n}|r_gross"] - k_cost * tr["cost_r"]).to_numpy() for n in VARIANTS}
    H = {n: tr[f"{n}|hit"].to_numpy(bool) for n in VARIANTS}
    wins = [(s, (tt >= pd.Timestamp(a, tz="UTC")) & (tt < pd.Timestamp(b, tz="UTC"))) for s, a, b in SPLITS]
    wins.append(("all history", np.ones(len(tr), bool)))
    for s, mk in wins:
        out["windows"][s] = {n: _stats(R[n][mk], H[n][mk]) for n in VARIANTS}
        out["paired_vs_live"][s] = {n: dict(zip(("diff R/trade", "p"), paired_boot(R[n][mk] - R[BASE][mk])))
                                    for n in VARIANTS if n != BASE}
    val = out["paired_vs_live"][SPLITS[1][0]]
    hv = holm({n: (x["p"] if x["diff R/trade"] > 0 else 1.0) for n, x in val.items()})
    dev, test = out["paired_vs_live"][SPLITS[0][0]], out["paired_vs_live"][SPLITS[2][0]]
    out["verdict"] = {n: ("BETTER" if dev[n]["diff R/trade"] > 0 and dev[n]["p"] < 0.05 and hv[n]
                          and test[n]["diff R/trade"] > 0 else "not better")
                      for n in VARIANTS if n != BASE}
    years = sorted(set(year))
    out["yearly_R"] = {int(y): {n: round(float(R[n][year == y].sum()), 1) for n in VARIANTS} for y in years}
    # walk-forward: each year trade the variant with the best total R over all earlier years
    path, live = [], []
    for y in years[1:]:
        prior = year < y
        pick = max(VARIANTS, key=lambda n: R[n][prior].sum())
        path.append({"year": int(y), "picked": pick, "picked R": round(float(R[pick][year == y].sum()), 1),
                     "live R": round(float(R[BASE][year == y].sum()), 1)})
        live.append(R[BASE][year == y].sum())
    out["walk_forward"] = {"years": path, "picked total R": round(sum(x["picked R"] for x in path), 1),
                           "live total R": round(float(sum(live)), 1)}
    return out


def _md_table(rows: dict, cols: list[str]) -> list[str]:
    lines = ["| variant | " + " | ".join(cols) + " |", "|---" * (len(cols) + 1) + "|"]
    for n, s in rows.items():
        lines.append(f"| {n} | " + " | ".join(str(s.get(c, "")) for c in cols) + " |")
    return lines


def to_markdown(rep: dict, rep2: dict, meta: dict, tr: pd.DataFrame) -> str:
    cols = ["trades", "win %", "first target reached %", "PF", "R / trade", "total R", "max DD % (0.5%)",
            "longest losing run"]
    L = ["# EXP-026: closer exits for the live London breakout\n", *[f"- **{k}**: {v}" for k, v in meta.items()], ""]
    for s, rows in rep["windows"].items():
        L += [f"## {s}\n", *_md_table(rows, cols), ""]
        pv = rep["paired_vs_live"][s]
        L += ["Paired difference vs live (R per trade, block-bootstrap p that it is > 0): "
              + "; ".join(f"{n.split(' ')[0]} {x['diff R/trade']:+.3f} (p {x['p']})" for n, x in pv.items()), ""]
    L += ["## Verdict (pre-set rule)\n", *[f"- {n}: **{v}**" for n, v in rep["verdict"].items()], ""]
    L += ["## Stress: x2 costs, 2023+ and all history\n"]
    for s in (SPLITS[2][0], "all history"):
        L += [f"### {s}\n", *_md_table(rep2["windows"][s], cols), ""]
    L += ["## Total R by year\n", "| year | " + " | ".join(n.split(" ")[0] for n in VARIANTS) + " |",
          "|---" * (len(VARIANTS) + 1) + "|"]
    for y, row in rep["yearly_R"].items():
        L.append(f"| {y} | " + " | ".join(f"{row[n]:+.1f}" for n in VARIANTS) + " |")
    wf = rep["walk_forward"]
    L += ["", "## Walk-forward (each year: variant with the best R in all earlier years)\n",
          "| year | picked | picked R | live R |", "|---|---|---|---|",
          *[f"| {x['year']} | {x['picked']} | {x['picked R']:+.1f} | {x['live R']:+.1f} |" for x in wf["years"]],
          f"| total | | {wf['picked total R']:+.1f} | {wf['live total R']:+.1f} |", ""]
    since = tr[pd.DatetimeIndex(tr["entry_time"]) >= pd.Timestamp("2023-01-01", tz="UTC")]
    L += ["## Dollar distances since 2023 (median / 90th percentile)\n",
          f"- stop distance: ${since['risk'].median():.2f} / ${since['risk'].quantile(0.9):.2f}",
          *[f"- {r:g}R target: ${r * since['risk'].median():.2f} / ${r * since['risk'].quantile(0.9):.2f}"
            for r in (1.0, 1.5, 2.0, 3.0)], ""]
    L.append("_Research only. The live engine is unchanged. Signals only, no orders._")
    return "\n".join(L)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--m5", required=True)
    ap.add_argument("--h4", required=True)
    ap.add_argument("--out", default="reports/exp026")
    a = ap.parse_args(argv)
    cfg = load_config(load_env_file=False)
    strat = cfg.strategy
    sp = strat.research.costs.min_spread_points * POINT
    m5 = pd.read_parquet(a.m5).sort_values("time").reset_index(drop=True)
    h4 = load_h4(pd.read_parquet(a.h4).sort_values("time").reset_index(drop=True), m5)
    tr = trades(m5, h4, strat, sp)
    gap = np.abs(tr[f"{BASE}|r_gross"] - tr["live_r"]).max()
    if gap > 1e-9:
        raise SystemExit(f"reproduction failed: variant A differs from the live code by {gap}")
    meta = {"data": f"MT5 XAUUSD M5 {m5['time'].iat[0]:%Y-%m-%d} to {m5['time'].iat[-1]:%Y-%m-%d %H:%M} UTC "
                    f"({len(m5):,} candles); H4 broker candles, extended from M5 after {pd.read_parquet(a.h4)['time'].iat[-1]:%Y-%m-%d}",
            "entries": f"{len(tr)} live London breakout trades (strategy/london.py), reproduced trade for trade",
            "costs": "spread floor $0.08 (simulated) + historical bar spread above it + 2 pt slippage per fill "
                     "(GUESS), commission 0, no swap",
            "risk": "0.5% per trade for drawdown (all London signals are UNSIZABLE on $500: paper)"}
    rep, rep2 = report(tr), report(tr, 2.0)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    tr.to_csv(out / "trades.csv", index=False)
    (out / "report.json").write_text(json.dumps({"meta": meta, "costs_x1": rep, "costs_x2": rep2}, indent=2, default=str))
    (out / "report.md").write_text(to_markdown(rep, rep2, meta, tr), encoding="utf-8")


if __name__ == "__main__":
    main()
