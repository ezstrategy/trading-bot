"""Command line for the trend-pullback module (signals only, never trades).

    python -m quant_engine.trendpullback scan  --m5 data/XAUUSD/M5.parquet [--db PATH] [--now ISO]
    python -m quant_engine.trendpullback backtest --m5 M5.parquet --out reports/trendpullback
    python -m quant_engine.trendpullback backtest-sell --m5 M5.parquet --out reports/trendpullback_sell
    python -m quant_engine.trendpullback align --m5 M5.parquet --broker-h4 H4.parquet

``scan`` replays the stored M5 history, stores signals and rejections in SQLite and
prints the paper / executable summary. It is a rule replay for checking signals, not
the unified backtest (which comes after all four strategies are integrated).
``align`` checks that our NY-close H4 candles match the broker's MT5 H4 candles.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

from ..logging_setup import setup_logging
from .bars import alignment_report, build_h4
from .config import load_trendpullback_config
from .report import summarize
from .rules import scan
from .store import SignalStore


def _read_bars(path: str) -> pd.DataFrame:
    p = Path(path)
    df = pd.read_parquet(p) if p.suffix == ".parquet" else pd.read_csv(p)
    df["time"] = pd.to_datetime(df["time"], utc=True)
    if "spread" not in df:
        df["spread"] = 0.0
    return df.sort_values("time").reset_index(drop=True)


def main(argv: list[str] | None = None) -> int:
    """Entry point; returns the process exit code."""
    ap = argparse.ArgumentParser(prog="python -m quant_engine.trendpullback")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="replay M5 history and store signals")
    s.add_argument("--m5", required=True)
    s.add_argument("--config")
    s.add_argument("--db")
    s.add_argument("--now", help="decision clock (UTC ISO); default = end of data")
    bt = sub.add_parser("backtest", help="baseline backtest report (no optimisation)")
    bt.add_argument("--m5", required=True)
    bt.add_argument("--config")
    bt.add_argument("--out", required=True, help="folder for report.json and trades.csv")
    bt.add_argument("--random-runs", type=int, default=20)
    bs = sub.add_parser("backtest-sell", help="EXP-TP2 research: SELL mirror of the rules (not live)")
    bs.add_argument("--m5", required=True)
    bs.add_argument("--config")
    bs.add_argument("--out", required=True, help="folder for report.json and trades.csv")
    bs.add_argument("--random-runs", type=int, default=20)
    a = sub.add_parser("align", help="compare our H4 with the broker's MT5 H4")
    a.add_argument("--m5", required=True)
    a.add_argument("--broker-h4", required=True)
    a.add_argument("--config")
    args = ap.parse_args(argv)
    setup_logging("WARNING")
    cfg = load_trendpullback_config(args.config)
    m5 = _read_bars(args.m5)
    if args.cmd == "align":
        print(json.dumps(alignment_report(build_h4(m5, None, cfg.day_boundary), _read_bars(args.broker_h4)), indent=2))
        return 0
    if args.cmd in ("backtest", "backtest-sell"):
        from .backtest import run_backtest
        from .sell_mirror import run_sell_backtest
        run = run_sell_backtest if args.cmd == "backtest-sell" else run_backtest
        rep = run(m5, cfg, random_runs=args.random_runs)
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        rep.pop("trades").to_csv(out / "trades.csv", index=False)
        rep["config"] = cfg.model_dump()
        (out / "report.json").write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
        print(json.dumps(rep["periods"], indent=2, default=str))
        return 0
    now = pd.Timestamp(args.now) if args.now else None
    res = scan(m5, cfg, now=now)
    store = SignalStore(args.db or cfg.storage.db_path)
    new = sum(store.add_signal(sig) for sig in res.signals)
    for rej in res.rejections:
        store.add_rejection(rej)
    store.close()
    print(json.dumps({"m5_bars": len(m5), "first": str(m5["time"].iat[0]) if len(m5) else None,
                      "last": str(m5["time"].iat[-1]) if len(m5) else None,
                      "new_signals_stored": new, "counts": res.counts,
                      "summary": summarize(res.signals)}, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
