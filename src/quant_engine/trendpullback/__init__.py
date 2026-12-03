"""Strategy 4: XAUUSD D1/H4 trend pullback, BUY only. Signals only: this package never trades.

Independent of the other strategy modules; it reuses only shared infrastructure
(logging, the shared lot-size helper). See ``docs/TREND_PULLBACK.md``.
"""
from .config import TrendPullbackConfig, load_trendpullback_config
from .report import summarize
from .rules import Rejection, ScanResult, Signal, scan

__all__ = ["TrendPullbackConfig", "load_trendpullback_config", "scan", "Signal", "Rejection",
           "ScanResult", "summarize"]
