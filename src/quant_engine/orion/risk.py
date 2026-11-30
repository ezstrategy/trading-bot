"""Position size shown in an Orion signal, and the cross-strategy combined-risk cap.

Owner decisions 2026-11-30 (apply to all four strategies):

* risk per trade 0.5% of equity ($2.50 on the planned $500 account);
* all open risk across strategies together never above 1% ($5);
* if the broker's minimum lot would risk more than allowed, the signal is **UNSIZABLE**: it is kept
  as a paper signal and the ATR stop is never tightened to make it fit;
* paper performance (every signal) and executable-account performance (only signals that could be
  sized within both limits) are reported separately.

The size uses the broker's symbol specification (:class:`~quant_engine.instruments.InstrumentSpec`),
never an assumed point value. Nothing here can place an order.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from ..instruments import InstrumentSpec
from .config import RiskConfig

SIZABLE, UNSIZABLE, COMBINED_CAP = "sizable", "unsizable", "combined_cap"


@dataclass
class Exposure:
    """Open (or pending-approval) risk of any strategy, as % of equity."""
    strategy: str
    key: str
    risk_pct: float


@dataclass
class SizeDecision:
    status: str                       # sizable | unsizable | combined_cap
    executable: bool
    lots: float
    risk_pct: float                   # actual % at risk with these lots (0 if not executable)
    risk_money: float
    equity: float
    open_risk_pct: float              # other open risk before this signal
    min_lot_risk_pct: float           # % the broker's minimum lot would risk at this stop
    reason: str

    def to_dict(self) -> dict:
        return asdict(self)


def _risk_money(spec: InstrumentSpec, lots: float, distance: float) -> float:
    return lots * spec.money_per_price_unit(1.0) * distance + spec.commission(lots)


def _lots_within(spec: InstrumentSpec, equity: float, pct: float, distance: float) -> float:
    """Largest lot (on the lot step) whose loss at the stop, commission included, is <= ``pct``."""
    lots = spec.lots_for_risk(equity, pct, distance)
    budget = equity * pct / 100.0
    while lots > 0 and _risk_money(spec, lots, distance) > budget + 1e-9:
        lots = spec.round_lot(lots - spec.lot_step)
    return lots


def size_signal(entry: float, stop: float, spec: InstrumentSpec, equity: float | None, cfg: RiskConfig,
                open_exposures: list[Exposure] | None = None) -> SizeDecision:
    """Suggested lots for a signal with ``entry`` and ``stop`` (stop distance includes the spread
    because BUY entries are at the ask and SELL stops trigger on the ask)."""
    eq = float(equity) if equity and equity > 0 else cfg.account_equity_fallback
    dist = abs(entry - stop)
    used = sum(max(e.risk_pct, 0.0) for e in (open_exposures or []))
    min_pct = 100.0 * _risk_money(spec, spec.min_lot, dist) / eq if dist > 0 else float("inf")
    base = dict(equity=eq, open_risk_pct=round(used, 4), min_lot_risk_pct=round(min_pct, 4))
    if dist <= 0:
        return SizeDecision(UNSIZABLE, False, 0.0, 0.0, 0.0, reason="stop distance is zero", **base)
    full = _lots_within(spec, eq, cfg.risk_per_trade_pct, dist)
    if full <= 0:
        return SizeDecision(UNSIZABLE, False, 0.0, 0.0, 0.0, reason=(
            f"UNSIZABLE: {spec.min_lot} lot risks {min_pct:.2f}% (> {cfg.risk_per_trade_pct}%) at this stop; "
            "kept as a paper signal, stop not tightened"), **base)
    room = cfg.max_combined_open_pct - used
    budget = min(cfg.risk_per_trade_pct, room)
    lots = _lots_within(spec, eq, budget, dist) if budget > 0 else 0.0
    if lots <= 0:
        return SizeDecision(COMBINED_CAP, False, 0.0, 0.0, 0.0, reason=(
            f"open risk {used:.2f}% leaves {max(room, 0):.2f}% of the {cfg.max_combined_open_pct}% combined limit; "
            "kept as a paper signal"), **base)
    money = _risk_money(spec, lots, dist)
    note = "" if budget >= cfg.risk_per_trade_pct else f" (reduced to fit the {cfg.max_combined_open_pct}% combined limit)"
    return SizeDecision(SIZABLE, True, lots, round(100 * money / eq, 4), round(money, 2),
                        reason=f"{lots} lots risk {100 * money / eq:.2f}% (${money:.2f}){note}", **base)
