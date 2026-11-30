"""Permanent swingbreak record (SQLite): swings, setups (signals + rejected) and an event log.

* ``swings``: every swing-high candidate (confirmed or rejected), key UNIQUE.
* ``setups``: one row per swing level that was broken (key ``swingbreak|version|BUY|swing|level``,
  UNIQUE). A level can therefore produce at most one signal, even across restarts. The row is
  written BEFORE anything is published. ``kind`` = signal or rejected (with reason codes).
* ``events``: append-only history (triggers refuse UPDATE/DELETE); setups cannot be deleted.

Paper (theoretical) results and executable-account results are kept in separate columns:
``paper_*`` for every signal, ``sizing`` (EXECUTABLE / UNSIZABLE / BLOCKED_OPEN_RISK) and ``lots``
for whether the owner's account could take it.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

import pandas as pd

PENDING_APPROVAL, APPROVED, EXPIRED, OWNER_REJECTED, CLOSED, REJECTED_SETUP = (
    "pending_approval", "approved", "expired", "owner_rejected", "closed", "rejected_setup")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS swings (
  key TEXT PRIMARY KEY, swing_time TEXT NOT NULL, level REAL NOT NULL, known_at TEXT NOT NULL,
  status TEXT NOT NULL, reason TEXT, depth REAL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS setups (
  key TEXT PRIMARY KEY, kind TEXT NOT NULL, source TEXT NOT NULL, version TEXT NOT NULL, rule_hash TEXT,
  swing_time TEXT, level REAL, known_at TEXT, breakout_time TEXT, signal_time TEXT NOT NULL,
  breakout_close REAL, atr REAL, entry_time TEXT, entry_ref REAL, spread REAL, stop REAL, target REAL,
  expiry_time TEXT, codes TEXT, sizing TEXT, lots REAL, risk_pct REAL, risk_money REAL,
  min_lot_risk_pct REAL, equity REAL, checks TEXT, explanation TEXT, status TEXT NOT NULL,
  paper_status TEXT, paper_exit_time TEXT, paper_exit REAL, paper_r REAL,
  created_at TEXT NOT NULL, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL, time TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT
);
CREATE TRIGGER IF NOT EXISTS sb_events_no_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS sb_events_no_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS sb_setups_no_delete BEFORE DELETE ON setups BEGIN SELECT RAISE(ABORT, 'setups are permanent'); END;
"""
FINAL_PAPER = ("tp_hit", "sl_hit", "be_exit", "trail_exit", "max_hold", "friday_close")


def _now() -> str:
    return pd.Timestamp.now(tz="UTC").isoformat()


class SwingbreakStore:
    """SQLite file of the swingbreak strategy (thread-safe)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._conn() as c:
            c.executescript(_SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        return c

    @staticmethod
    def _event(c: sqlite3.Connection, key: str, kind: str, detail: dict, when: str | None = None) -> None:
        c.execute("INSERT INTO events (key, time, kind, detail) VALUES (?, ?, ?, ?)",
                  (key, when or _now(), kind, json.dumps(detail, default=str)))

    # -------------------------------------------------------------- writes
    def insert_swing(self, row: dict) -> bool:
        """Store a swing candidate once; returns False if it was already stored."""
        row = {**row, "created_at": row.get("created_at") or _now()}
        cols = ["key", "swing_time", "level", "known_at", "status", "reason", "depth", "created_at"]
        with self._lock, self._conn() as c:
            try:
                c.execute(f"INSERT INTO swings ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                          [row.get(k) for k in cols])
            except sqlite3.IntegrityError:
                return False
            kind = "swing_confirmed" if row["status"] == "confirmed" else "swing_rejected"
            self._event(c, row["key"], kind, {"level": row["level"], "known_at": row["known_at"],
                                              "reason": row.get("reason")}, row["created_at"])
        return True

    def insert_setup(self, row: dict) -> bool:
        """Store a broken level (signal or rejected setup) once; False if the key exists (duplicate)."""
        row = dict(row)
        row.setdefault("created_at", _now())
        row["updated_at"] = row["created_at"]
        row.setdefault("status", PENDING_APPROVAL if row["kind"] == "signal" else REJECTED_SETUP)
        if not isinstance(row.get("checks"), str):
            row["checks"] = json.dumps(row.get("checks") or {}, default=str)
        cols = list(row)
        with self._lock, self._conn() as c:
            try:
                c.execute(f"INSERT INTO setups ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                          [row[k] for k in cols])
            except sqlite3.IntegrityError:
                self._event(c, row["key"], "duplicate_ignored", {"signal_time": row.get("signal_time")})
                return False
            self._event(c, row["key"], "signal" if row["kind"] == "signal" else "setup_rejected",
                        {"codes": row.get("codes"), "sizing": row.get("sizing"), "level": row.get("level")},
                        row["created_at"])
        return True

    def _update(self, key: str, changes: dict, kind: str) -> dict:
        changes = {**changes, "updated_at": _now()}
        with self._lock, self._conn() as c:
            if c.execute("SELECT 1 FROM setups WHERE key = ?", (key,)).fetchone() is None:
                raise KeyError(f"no setup {key!r}")
            c.execute(f"UPDATE setups SET {', '.join(f'{k} = ?' for k in changes)} WHERE key = ?",
                      [*changes.values(), key])
            self._event(c, key, kind, changes)
        return self.get(key)  # type: ignore[return-value]

    def update_paper(self, key: str, trade: dict) -> dict | None:
        """Apply the newest theoretical trade state from a replay (exit when final)."""
        r = self.get(key)
        if r is None or r["paper_status"] == trade.get("status"):
            return r
        ch = {"paper_status": trade.get("status")}
        if trade.get("status") in FINAL_PAPER:
            ch.update(paper_exit_time=trade.get("exit_time"), paper_exit=trade.get("exit"), paper_r=trade.get("r"))
            if r["status"] in (APPROVED, PENDING_APPROVAL):
                ch["status"] = CLOSED if r["status"] == APPROVED else r["status"]
        return self._update(key, ch, "paper_exit" if trade.get("status") in FINAL_PAPER else "paper_update")

    def approve(self, key: str, when: pd.Timestamp | None = None) -> dict:
        """Owner approval; refused after the expiry time."""
        r = self._require(key)
        now = pd.Timestamp(when) if when is not None else pd.Timestamp.now(tz="UTC")
        if r["kind"] != "signal" or r["status"] != PENDING_APPROVAL:
            raise ValueError(f"setup is {r['status']}: cannot approve")
        if r["expiry_time"] and now > pd.Timestamp(r["expiry_time"]):
            self.expire(key, "approval came after the expiry time")
            raise ValueError("signal expired")
        return self._update(key, {"status": APPROVED}, "approved")

    def expire(self, key: str, reason: str) -> dict:
        r = self._require(key)
        if r["status"] != PENDING_APPROVAL:
            return r
        return self._update(key, {"status": EXPIRED, "codes": (r["codes"] or "") + f"|expired:{reason}"}, "expired")

    def _require(self, key: str) -> dict:
        r = self.get(key)
        if r is None:
            raise KeyError(f"no setup {key!r}")
        return r

    # --------------------------------------------------------------- reads
    def get(self, key: str) -> dict | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM setups WHERE key = ?", (key,)).fetchone()
        if r is None:
            return None
        d = dict(r)
        d["checks"] = json.loads(d["checks"] or "{}")
        return d

    def has(self, key: str) -> bool:
        return self.get(key) is not None

    def has_swing(self, key: str) -> bool:
        with self._conn() as c:
            return c.execute("SELECT 1 FROM swings WHERE key = ?", (key,)).fetchone() is not None

    def setups(self, limit: int = 500) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT key FROM setups ORDER BY signal_time DESC LIMIT ?", (limit,)).fetchall()
        return [self.get(r["key"]) for r in rows]  # type: ignore[misc]

    def swings(self, limit: int = 500) -> list[dict]:
        with self._conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM swings ORDER BY known_at DESC LIMIT ?", (limit,))]

    def events(self, key: str | None = None, limit: int = 500) -> list[dict]:
        with self._conn() as c:
            q = "SELECT * FROM events" + (" WHERE key = ?" if key else "") + " ORDER BY id DESC LIMIT ?"
            rows = c.execute(q, ((key, limit) if key else (limit,))).fetchall()
        return [{**dict(r), "detail": json.loads(r["detail"] or "{}")} for r in rows]

    def open_signals(self) -> list[dict]:
        """Signals whose paper trade is not finished."""
        return [r for r in self.setups(100000) if r["kind"] == "signal" and r["paper_status"] not in FINAL_PAPER]

    def open_risk_pct(self) -> float:
        """% of equity at risk in this strategy's open, executable, not-expired signals."""
        return float(sum(r["risk_pct"] or 0 for r in self.open_signals()
                         if r["sizing"] == "EXECUTABLE" and r["status"] in (PENDING_APPROVAL, APPROVED)))

    def performance(self) -> dict:
        """Paper (every signal, theoretical) and executable-account results, reported separately."""
        rows = [r for r in self.setups(100000) if r["kind"] == "signal"]

        def s(x: list[float]) -> dict:
            if not x:
                return {"trades": 0}
            w = [v for v in x if v > 0]
            neg = -sum(v for v in x if v <= 0)
            return {"trades": len(x), "win_rate_pct": round(100 * len(w) / len(x), 1), "net_r": round(sum(x), 2),
                    "expectancy_r": round(sum(x) / len(x), 3),
                    "profit_factor": round(sum(w) / neg, 2) if neg > 0 else None}
        done = [r for r in rows if r["paper_status"] in FINAL_PAPER and r["paper_r"] is not None]
        return {"paper_all_signals": s([r["paper_r"] for r in done]),
                "executable_on_account": s([r["paper_r"] for r in done if r["sizing"] == "EXECUTABLE"]),
                "unsizable_signals": sum(r["sizing"] == "UNSIZABLE" for r in rows),
                "blocked_open_risk_signals": sum(r["sizing"] == "BLOCKED_OPEN_RISK" for r in rows),
                "signals": len(rows), "rejected_setups": len(self.setups(100000)) - len(rows)}
