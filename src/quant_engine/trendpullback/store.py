"""SQLite store for trend-pullback signals and rejections.

The signal key is the table's primary key and is written before a signal is published,
so a restart can never send the same pullback twice.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .rules import Rejection, Signal

SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
    key TEXT PRIMARY KEY,
    signal_time TEXT NOT NULL,
    size_status TEXT NOT NULL,
    executable INTEGER NOT NULL,
    status TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rejections (
    time TEXT NOT NULL,
    reason TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (time, reason)
);
"""


class SignalStore:
    """Persist signals once per key; rejections once per (candle close, reason)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.executescript(SCHEMA)

    def has(self, key: str) -> bool:
        """True if a signal with ``key`` was already stored."""
        return self.conn.execute("SELECT 1 FROM signals WHERE key = ?", (key,)).fetchone() is not None

    def add_signal(self, sig: Signal) -> bool:
        """Store ``sig``; returns False (and changes nothing) if its key already exists."""
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO signals VALUES (?, ?, ?, ?, ?, ?)",
            (sig.key, sig.signal_time.isoformat(), sig.size_status, int(sig.executable), sig.status,
             json.dumps(sig.to_dict(), default=str)))
        self.conn.commit()
        return cur.rowcount == 1

    def add_rejection(self, rej: Rejection) -> None:
        """Store a rejection (idempotent)."""
        self.conn.execute("INSERT OR IGNORE INTO rejections VALUES (?, ?, ?)",
                          (rej.time.isoformat(), rej.reason, json.dumps(rej.to_dict(), default=str)))
        self.conn.commit()

    def signals(self) -> list[dict]:
        """All stored signals (payload dicts), oldest first."""
        rows = self.conn.execute("SELECT payload FROM signals ORDER BY signal_time").fetchall()
        return [json.loads(r[0]) for r in rows]

    def rejection_counts(self) -> dict[str, int]:
        """Number of stored rejections per reason."""
        return dict(self.conn.execute("SELECT reason, COUNT(*) FROM rejections GROUP BY reason").fetchall())

    def close(self) -> None:
        self.conn.close()
