"""Paper vs executable-account summaries (owner decision 2026-11-30: report them separately).

* ``paper``: every signal, including UNSIZABLE and cap-blocked ones, in R multiples.
* ``executable``: only signals the $500 account could take at 0.5% inside the 1% cap,
  in R and in account money.

This only counts what it is given. It is not a backtest and makes no performance claim.
"""
from __future__ import annotations

from .rules import Signal


def _stats(sigs: list[Signal], money: bool) -> dict:
    closed = [s for s in sigs if s.trade is not None and s.trade.status == "closed"]
    rs = [float(s.trade.r_multiple) for s in closed]
    out = {"signals": len(sigs), "closed": len(closed), "open": len(sigs) - len(closed),
           "wins": int(sum(r > 0 for r in rs)), "losses": int(sum(r < 0 for r in rs)),
           "flat": int(sum(r == 0 for r in rs)), "total_r": round(sum(rs), 4),
           "avg_r": round(sum(rs) / len(rs), 4) if rs else None}
    if money:
        out["net_money"] = round(float(sum(s.trade.r_multiple * s.risk_money for s in closed)), 2)
    return out


def summarize(signals: list[Signal]) -> dict:
    """Separate paper and executable-account summaries, plus why signals were not executable."""
    executable = [s for s in signals if s.executable]
    return {
        "paper": _stats(signals, money=False),
        "executable": _stats(executable, money=True),
        "not_executable": {
            "unsizable": sum(s.size_status == "UNSIZABLE" for s in signals),
            "blocked_open_risk": sum(s.size_status == "BLOCKED_OPEN_RISK" for s in signals),
        },
    }
