"""Sizing of Orion signals through the SHARED account risk rules (``live/risk.py``).

Owner decisions 2026-11-30 apply to all strategies and live in ``config/engine.yaml`` -> ``risk``
(not in ``orion.yaml``): 0.5% per trade at the strategy's own stop with costs included, at most 1%
combined open risk across every strategy (one shared :class:`~quant_engine.live.risk.OpenRiskBook`),
UNSIZABLE / BLOCKED_OPEN_RISK signals kept as paper signals, the ATR stop never tightened.

This module only adapts an Orion signal to :func:`quant_engine.live.risk.size_signal`: the broker
spec gives contract size and lot limits; costs not already inside entry/stop are slippage on both
fills (the spread is already in them: BUY entries are at the ask and SELL stops trigger on the ask).
"""
from __future__ import annotations

from dataclasses import dataclass

from ..config import AppConfig
from ..instruments import InstrumentSpec
from ..live.risk import BLOCKED, EXECUTABLE, UNSIZABLE, OpenRiskBook, SizingDecision, size_signal

STRATEGY = "orion"
__all__ = ["AccountRules", "size_orion", "OpenRiskBook", "SizingDecision", "EXECUTABLE", "UNSIZABLE", "BLOCKED",
           "STRATEGY"]


@dataclass
class AccountRules:
    """The shared account settings Orion sizes with (read from engine.yaml, never changed here)."""
    per_trade_pct: float = 0.5
    max_open_risk_pct: float = 1.0
    equity_fallback: float = 500.0
    open_risk_file: str = "data/open_risk.json"

    @classmethod
    def from_app(cls, cfg: AppConfig) -> "AccountRules":
        r = cfg.engine.risk
        return cls(r.per_trade_pct, r.max_open_risk_pct, cfg.engine.live.balance_fallback, r.open_risk_file)


def size_orion(entry: float, stop: float, spec: InstrumentSpec, equity: float | None, rules: AccountRules,
               open_risk_money: float = 0.0) -> SizingDecision:
    """Shared sizing decision for one Orion signal (``equity`` None -> the fallback account)."""
    eq = float(equity) if equity and equity > 0 else rules.equity_fallback
    slip = 2 * spec.execution.slippage_points * spec.tick_size        # GUESS: slippage on entry and exit
    return size_signal(eq, entry, stop, per_trade_pct=rules.per_trade_pct, max_open_risk_pct=rules.max_open_risk_pct,
                       open_risk_money=open_risk_money, contract_size=spec.contract_size, volume_min=spec.min_lot,
                       volume_step=spec.lot_step, volume_max=spec.max_lot, cost_per_unit=slip,
                       commission_per_lot=spec.commission_per_lot)
