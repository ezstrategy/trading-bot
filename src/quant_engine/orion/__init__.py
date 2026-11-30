"""Strategy 1: Orion-inspired XAUUSD breakout (signals only).

An independent trend-filtered previous-day breakout: the previous completed D1 close vs its
SMA200 sets the direction for the trading day; the first completed M15 close beyond the previous
day's high (BUY) or low (SELL) produces a signal at the next M5 open. It is not a copy of any
commercial "Orion" EA. Nothing in this package can place, modify or close an order.

Modules: ``config`` (orion.yaml), ``bars`` (M15/D1 from M5), ``indicators`` (SMA, Wilder ATR),
``rules`` (pure scan), ``manage`` (break-even, trailing, max hold, expiry), ``risk`` (0.5% /
1% combined / UNSIZABLE), ``store`` (SQLite), ``service`` (paper loop), ``commands`` (CLI).
"""
from .config import OrionConfig, load_orion_config
from .rules import BUY, SELL, OrionSignal, Rejection, ScanResult, scan

__all__ = ["OrionConfig", "load_orion_config", "scan", "OrionSignal", "Rejection", "ScanResult", "BUY", "SELL"]
