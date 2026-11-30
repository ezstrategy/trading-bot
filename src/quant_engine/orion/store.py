"""Permanent record of Orion signals and rejected setups (SQLite).

* ``signals``: one row per signal key (UNIQUE, so a breakout can never be stored or sent twice,
  even after a restart). Holds the signal as generated, its size decision, the owner's manual
  approval state, and the theoretical paper outcome.
* ``rejections``: one row per rejected setup key with its reason code.
* ``events``: append-only history of every change (rows can never be updated or deleted).

Nothing is ever executed: "approved" only records that the owner chose to take the trade by hand.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

import pandas as pd

from .manage import TradeResult
from .risk import SizeDecision
from .rules import OrionSignal, Rejection

PENDING, APPROVED, DECLINED, EXPIRED = "pending_approval", "approved", "declined", "expired"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
  key TEXT PRIMARY KEY, strategy TEXT NOT NULL, version TEXT NOT NULL, rule_hash TEXT,
  direction TEXT NOT NULL, day TEXT NOT NULL, signal_time TEXT NOT NULL, created_at TEXT NOT NULL,
  level_name TEXT, level REAL, entry REAL, stop REAL, target REAL, risk_price REAL, rr REAL, atr REAL,
  spread REAL, expires_at TEXT, reason TEXT, signal_json TEXT,
  size_status TEXT, executable INTEGER NOT NULL, lots REAL, risk_pct REAL, risk_money REAL, size_reason TEXT,
  approval TEXT NOT NULL, approval_time TEXT, approval_note TEXT,
  paper_status TEXT NOT NULL DEFAULT 'open', paper_exit_time TEXT, paper_exit REAL, paper_r REAL,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS rejections (
  key TEXT PRIMARY KEY, strategy TEXT NOT NULL, version TEXT NOT NULL, direction TEXT, day TEXT,
  time TEXT NOT NULL, code TEXT NOT NULL, detail TEXT, level REAL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL, time TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT
);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS signals_no_delete BEFORE DELETE ON signals BEGIN SELECT RAISE(ABORT, 'signals are permanent'); END;
CREATE TRIGGER IF NOT EXISTS rejections_no_delete BEFORE DELETE ON rejections BEGIN SELECT RAISE(ABORT, 'rejections are permanent'); END;
"""


class StoreError(ValueError):
    """An action that is not allowed for the signal's current state."""


def _iso(t: pd.Timestamp | str | None) -> str | None:
    return None if t is None else pd.Timestamp(t).isoformat()


class OrionStore:
    """SQLite store; safe to share between the service thread and the CLI."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_SCHEMA)

    # ------------------------------------------------------------- writes
    def _event(self, key: str, time: pd.Timestamp, kind: str, detail: dict | str = "") -> None:
        self._db.execute("INSERT INTO events (key, time, kind, detail) VALUES (?,?,?,?)",
                         (key, _iso(time), kind, detail if isinstance(detail, str) else json.dumps(detail, default=str)))

    def add_signal(self, sig: OrionSignal, size: SizeDecision, now: pd.Timestamp) -> bool:
        """Store a new signal; False (and nothing changes) if its key exists already."""
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT OR IGNORE INTO signals (key, strategy, version, rule_hash, direction, day, signal_time, created_at,"
                " level_name, level, entry, stop, target, risk_price, rr, atr, spread, expires_at, reason, signal_json,"
                " size_status, executable, lots, risk_pct, risk_money, size_reason, approval, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (sig.key, sig.strategy, sig.version, sig.rule_hash, sig.direction, sig.day, _iso(sig.signal_time),
                 _iso(now), sig.level_name, sig.level, sig.entry, sig.stop, sig.target, sig.risk_price, sig.rr, sig.atr,
                 sig.spread, _iso(sig.expires_at), sig.reason, json.dumps(sig.to_dict(), default=str), size.status,
                 int(size.executable), size.lots, size.risk_pct, size.risk_money, size.reason, PENDING, _iso(now)))
            if cur.rowcount:
                self._event(sig.key, now, "generated", {"size": size.to_dict()})
            return bool(cur.rowcount)

    def add_rejection(self, rej: Rejection, now: pd.Timestamp) -> bool:
        """Store a rejected setup; False if its key exists already."""
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT OR IGNORE INTO rejections (key, strategy, version, direction, day, time, code, detail, level,"
                " created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (rej.key, rej.strategy, rej.version, rej.direction, rej.day, _iso(rej.time), rej.code, rej.detail,
                 rej.level, _iso(now)))
            return bool(cur.rowcount)

    def _set_approval(self, key: str, state: str, now: pd.Timestamp, note: str, allowed: tuple[str, ...]) -> dict:
        with self._lock, self._db:
            row = self._db.execute("SELECT * FROM signals WHERE key=?", (key,)).fetchone()
            if row is None:
                raise StoreError(f"unknown signal {key}")
            if row["approval"] not in allowed:
                raise StoreError(f"signal is {row['approval']}, cannot become {state}")
            self._db.execute("UPDATE signals SET approval=?, approval_time=?, approval_note=?, updated_at=? WHERE key=?",
                             (state, _iso(now), note, _iso(now), key))
            self._event(key, now, state, note)
        return self.get(key) or {}

    def approve(self, key: str, now: pd.Timestamp, note: str = "") -> dict:
        """Record the owner's manual approval (refused once the signal has expired)."""
        row = self.get(key)
        if row and row["approval"] == PENDING and pd.Timestamp(now) >= pd.Timestamp(row["expires_at"]):
            self.expire(key, now, "approval came after the expiry time")
            raise StoreError("signal expired before approval")
        return self._set_approval(key, APPROVED, now, note, (PENDING,))

    def decline(self, key: str, now: pd.Timestamp, note: str = "") -> dict:
        return self._set_approval(key, DECLINED, now, note, (PENDING,))

    def expire(self, key: str, now: pd.Timestamp, note: str = "") -> dict:
        return self._set_approval(key, EXPIRED, now, note, (PENDING,))

    def update_paper(self, key: str, result: TradeResult, now: pd.Timestamp) -> bool:
        """Store the latest paper outcome; True if it changed."""
        with self._lock, self._db:
            row = self._db.execute("SELECT paper_status, paper_exit_time FROM signals WHERE key=?", (key,)).fetchone()
            if row is None or (row["paper_status"] == result.status and row["paper_exit_time"] == result.exit_time):
                return False
            self._db.execute("UPDATE signals SET paper_status=?, paper_exit_time=?, paper_exit=?, paper_r=?, updated_at=?"
                             " WHERE key=?", (result.status, result.exit_time, result.exit_price, result.r_multiple,
                                              _iso(now), key))
            self._event(key, now, "paper_" + result.status, result.to_dict())
            return True

    # ------------------------------------------------------------- reads
    def has(self, key: str) -> bool:
        return self._db.execute("SELECT 1 FROM signals WHERE key=?", (key,)).fetchone() is not None

    def get(self, key: str) -> dict | None:
        r = self._db.execute("SELECT * FROM signals WHERE key=?", (key,)).fetchone()
        return dict(r) if r else None

    def signals(self, limit: int | None = None) -> list[dict]:
        q = "SELECT * FROM signals ORDER BY signal_time DESC" + (f" LIMIT {int(limit)}" if limit else "")
        return [dict(r) for r in self._db.execute(q)]

    def rejections(self, limit: int | None = None) -> list[dict]:
        q = "SELECT * FROM rejections ORDER BY time DESC" + (f" LIMIT {int(limit)}" if limit else "")
        return [dict(r) for r in self._db.execute(q)]

    def events(self, key: str) -> list[dict]:
        return [dict(r) for r in self._db.execute("SELECT * FROM events WHERE key=? ORDER BY id", (key,))]

    def pending(self) -> list[dict]:
        return [dict(r) for r in self._db.execute("SELECT * FROM signals WHERE approval=?", (PENDING,))]

    def unfinished(self) -> list[dict]:
        return [dict(r) for r in self._db.execute("SELECT * FROM signals WHERE paper_status='open'")]

    def open_risk(self) -> list[tuple[str, float]]:
        """(key, risk %) of executable signals that still hold risk: pending approval, or approved
        and not finished on paper."""
        q = ("SELECT key, risk_pct FROM signals WHERE executable=1 AND paper_status='open' AND approval IN (?,?)")
        return [(r["key"], float(r["risk_pct"] or 0)) for r in self._db.execute(q, (PENDING, APPROVED))]

    def performance(self) -> dict:
        """Paper results (every finished signal) and executable-account results (only signals that
        could be sized within the limits), reported separately. Theoretical fills only."""
        rows = [dict(r) for r in self._db.execute("SELECT * FROM signals WHERE paper_status != 'open'")]

        def summary(rs: list[dict], money: bool) -> dict:
            rr = [r["paper_r"] for r in rs if r["paper_r"] is not None]
            out = {"trades": len(rr), "total_r": round(sum(rr), 3) if rr else 0.0}
            if money:
                out["total_money"] = round(sum((r["paper_r"] or 0) * (r["risk_money"] or 0) for r in rs), 2)
            return out
        return {"paper_all_signals": summary(rows, False),
                "executable_account": summary([r for r in rows if r["executable"]], True),
                "unsizable_or_capped": sum(1 for r in rows if not r["executable"])}
