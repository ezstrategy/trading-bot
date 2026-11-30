"""Position sizing and the combined open-risk cap (owner decisions 2026-11-30).

* Risk per trade 0.5% of equity at the strategy's own ATR stop (costs included). The stop is
  never tightened or moved to make a size fit.
* If even the broker's minimum lot would risk more than allowed, the signal is **UNSIZABLE**: it is
  still stored and tracked as a paper signal, but it is not executable on that account.
* Combined open risk of every open/pending exposure supplied (all strategies) plus this signal
  may never exceed ``max_combined_open_pct`` (1%). Above it the signal is not executable
  (``combined_risk_cap``); it stays a paper signal.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from ..instruments import InstrumentSpec
from .config import RiskSettings

EXECUTABLE, UNSIZABLE, CAP = "ok", "unsizable", "combined_risk_cap"


@dataclass
class SizeDecision:
    executable: bool
    reason: str                 # ok | unsizable | combined_risk_cap
    lots: float = 0.0
    risk_money: float = 0.0
    risk_pct: float = 0.0       # actual % at risk with these lots
    min_lot_risk_pct: float = 0.0
    allowed_pct: float = 0.0
    equity: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


def loss_per_lot(spec: InstrumentSpec, entry: float, stop: float, extra_cost: float = 0.0) -> float:
    """Account-currency loss of 1.00 lot at the stop, exit slippage and commission included."""
    return ((entry - stop) + max(extra_cost, 0.0)) * spec.money_per_price_unit(1.0) + spec.commission_per_lot


def size_signal(spec: InstrumentSpec, s: RiskSettings, equity: float, entry: float, stop: float,
                open_risk_pct: float = 0.0, extra_cost: float = 0.0) -> SizeDecision:
    """Size one BUY. ``open_risk_pct`` = % of equity already at risk in all open/pending exposures."""
    per_lot = loss_per_lot(spec, entry, stop, extra_cost)
    min_pct = 100 * spec.min_lot * per_lot / equity if equity > 0 else float("inf")
    room = s.max_combined_open_pct - open_risk_pct
    allowed = min(s.risk_per_trade_pct, room)
    base = dict(min_lot_risk_pct=round(min_pct, 3), allowed_pct=round(max(allowed, 0.0), 3), equity=equity)
    if entry - stop <= 0 or equity <= 0:
        return SizeDecision(False, UNSIZABLE, **base)
    if allowed <= 1e-9:
        return SizeDecision(False, CAP, **base)
    lots = spec.round_lot(equity * allowed / 100.0 / per_lot)
    if lots <= 0:
        # distinguish: would the min lot fit inside 0.5% if there were no other exposure?
        reason = UNSIZABLE if min_pct > s.risk_per_trade_pct else CAP
        return SizeDecision(False, reason, **base)
    money = lots * per_lot
    return SizeDecision(True, EXECUTABLE, lots, round(money, 2), round(100 * money / equity, 3), **base)
