"""Shared account risk rules for every strategy's signals (owner decisions, 2026-11-30).

All strategies (London breakout, ORION, swingbreak, previous-month breakout, D1/H4 pullback) size their
signals through :func:`size_signal` and register open positions in one :class:`OpenRiskBook`, so the
account-wide limit holds across strategies:

* Risk per trade: ``risk.per_trade_pct`` (0.5% of equity), costs included, at the strategy's own stop.
* Maximum combined open risk: ``risk.max_open_risk_pct`` (1%). Never exceeded: a new signal gets at most
  the head-room that is left, at the same stop (fewer lots, never a tighter stop).
* If the broker's minimum lot would risk more than allowed, the signal is **UNSIZABLE**: it is kept as a
  paper signal (tracked, reported separately) and never resized by moving the stop.
* If the per-trade risk fits but the combined limit has no room even for the minimum lot, the signal is
  **BLOCKED_OPEN_RISK**, also kept as a paper signal.

Signals only: nothing here places, changes or closes orders.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from ..logging_setup import get_logger
from .sizing import lot_size

log = get_logger(__name__)

EXECUTABLE, UNSIZABLE, BLOCKED = "EXECUTABLE", "UNSIZABLE", "BLOCKED_OPEN_RISK"
PAPER_STATUSES = (UNSIZABLE, BLOCKED)


@dataclass
class SizingDecision:
    """Outcome of sizing one signal against the account rules."""

    status: str                 # EXECUTABLE / UNSIZABLE / BLOCKED_OPEN_RISK
    lots: float                 # 0 unless EXECUTABLE
    risk_money: float           # loss at the full stop incl. costs (0 unless EXECUTABLE)
    risk_pct: float             # risk_money as % of equity
    min_lot_risk_pct: float     # what the broker's minimum lot would risk, % of equity
    note: str = ""

    @property
    def executable(self) -> bool:
        return self.status == EXECUTABLE

    @property
    def paper(self) -> bool:
        return self.status in PAPER_STATUSES


def size_signal(equity: float, entry: float, stop: float, *, per_trade_pct: float, max_open_risk_pct: float,
                open_risk_money: float = 0.0, contract_size: float = 100.0, volume_min: float = 0.01,
                volume_step: float = 0.01, volume_max: float | None = None, cost_per_unit: float = 0.0,
                commission_per_lot: float = 0.0) -> SizingDecision:
    """Size one signal at its own stop under the per-trade and combined open-risk limits.

    ``open_risk_money`` is the risk already open across all strategies (from :class:`OpenRiskBook`).
    The allowed risk is ``min(per_trade_pct, max_open_risk_pct - open risk %)``; the stop is never moved.
    """
    if equity <= 0 or entry == stop:
        return SizingDecision(UNSIZABLE, 0.0, 0.0, 0.0, float("inf"), "invalid equity or stop")
    per_lot = (abs(entry - stop) + max(cost_per_unit, 0.0)) * contract_size + max(commission_per_lot, 0.0)
    min_pct = 100 * volume_min * per_lot / equity
    open_pct = 100 * max(open_risk_money, 0.0) / equity
    room = max(max_open_risk_pct - open_pct, 0.0)
    if min_pct > per_trade_pct + 1e-9:
        return SizingDecision(UNSIZABLE, 0.0, 0.0, 0.0, min_pct,
                              f"UNSIZABLE: minimum lot {volume_min:g} would risk {min_pct:.2f}% "
                              f"(limit {per_trade_pct:g}%); paper signal only, stop not changed")
    allowed = min(per_trade_pct, room)
    s = lot_size(equity, allowed, entry, stop, contract_size, volume_min, volume_step, volume_max,
                 cost_per_unit=cost_per_unit, commission_per_lot=commission_per_lot, skip_if_over=True)
    if s.skipped or s.lots <= 0:
        return SizingDecision(BLOCKED, 0.0, 0.0, 0.0, min_pct,
                              f"BLOCKED: {open_pct:.2f}% already open, combined limit {max_open_risk_pct:g}% "
                              f"leaves {room:.2f}%, minimum lot needs {min_pct:.2f}%; paper signal only")
    note = "" if allowed >= per_trade_pct else f"reduced to {allowed:.2f}% by the {max_open_risk_pct:g}% combined limit"
    return SizingDecision(EXECUTABLE, s.lots, s.risk_money, 100 * s.risk_money / equity, min_pct, note)


@dataclass
class OpenPosition:
    strategy: str
    key: str
    risk_money: float


class OpenRiskBook:
    """Risk currently open across all strategies, kept in one JSON file shared by every engine.

    A position counts at its full-stop risk from the signal until it is closed (or its stop reaches
    entry and the caller sets its risk to 0 with :meth:`update`).
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.positions: dict[str, OpenPosition] = {}
        if self.path.exists():
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self.positions = {k: OpenPosition(**v) for k, v in raw.items()}

    @staticmethod
    def _id(strategy: str, key: str) -> str:
        return f"{strategy}:{key}"

    def total(self) -> float:
        """Open risk in account money."""
        return float(sum(p.risk_money for p in self.positions.values()))

    def add(self, strategy: str, key: str, risk_money: float) -> None:
        self.positions[self._id(strategy, key)] = OpenPosition(strategy, key, float(risk_money))
        self.save()

    def update(self, strategy: str, key: str, risk_money: float) -> None:
        pid = self._id(strategy, key)
        if pid in self.positions:
            self.positions[pid].risk_money = max(float(risk_money), 0.0)
            self.save()

    def close(self, strategy: str, key: str) -> None:
        if self.positions.pop(self._id(strategy, key), None) is not None:
            self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({k: asdict(v) for k, v in self.positions.items()}, indent=1), encoding="utf-8")
        tmp.replace(self.path)
