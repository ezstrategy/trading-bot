"""swingbreak sizing through the shared account risk rules (``live/risk.py``, docs/RISK_RULES.md).

* 0.5% of equity per trade at the strategy's own 2 x ATR stop, spread/slippage/commission included.
  The stop is never tightened or moved to make a size fit.
* If the broker's minimum lot would risk more than 0.5%: **UNSIZABLE**, kept as a paper signal.
* Combined open risk of ALL strategies (shared :class:`~quant_engine.live.risk.OpenRiskBook`) plus this
  signal never exceeds 1%; with no room left: **BLOCKED_OPEN_RISK**, also a paper signal.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from ..instruments import InstrumentSpec
from ..live.risk import BLOCKED, EXECUTABLE, UNSIZABLE
from ..live.risk import size_signal as shared_size_signal
from .config import RiskSettings

CAP = BLOCKED
__all__ = ["EXECUTABLE", "UNSIZABLE", "CAP", "SizeDecision", "size_signal"]


@dataclass
class SizeDecision:
    executable: bool
    reason: str                 # EXECUTABLE | UNSIZABLE | BLOCKED_OPEN_RISK (shared status names)
    lots: float = 0.0
    risk_money: float = 0.0
    risk_pct: float = 0.0       # actual % at risk with these lots
    min_lot_risk_pct: float = 0.0
    equity: float = 0.0
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def size_signal(spec: InstrumentSpec, s: RiskSettings, equity: float, entry: float, stop: float,
                open_risk_pct: float = 0.0, extra_cost: float = 0.0) -> SizeDecision:
    """Size one BUY. ``open_risk_pct`` = % of equity already open across all strategies."""
    d = shared_size_signal(equity, entry, stop, per_trade_pct=s.risk_per_trade_pct,
                           max_open_risk_pct=s.max_combined_open_pct,
                           open_risk_money=equity * max(open_risk_pct, 0.0) / 100.0,
                           contract_size=spec.money_per_price_unit(1.0), volume_min=spec.min_lot,
                           volume_step=spec.lot_step, volume_max=spec.max_lot, cost_per_unit=extra_cost,
                           commission_per_lot=spec.commission_per_lot)
    mlp = round(d.min_lot_risk_pct, 3) if d.min_lot_risk_pct != float("inf") else d.min_lot_risk_pct
    return SizeDecision(d.executable, d.status, d.lots, round(d.risk_money, 2), round(d.risk_pct, 3), mlp,
                        equity, d.note)
