"""Permanent record of every breakout signal (SQLite, append-only history).

Two tables:

* ``signals``: one row per signal key (``strategy:version:breakout-day``; UNIQUE, so a breakout
  can never be stored twice). It holds the signal as generated (levels, ATR, spread, costs,
  suggested size, checks, explanation, market-data snapshot), the theoretical **paper** outcome,
  the owner's **manual** decision and execution, and the current display status.
* ``events``: every change to a signal (generated, entry known, paper exit, approved, rejected,
  executed, exit recorded), with UTC time and details. Rows are never updated or deleted.
* ``levels``: Strategy 3's monthly level, recorded once and frozen (a later different value is
  logged as a mismatch, never overwritten).
* ``decisions``: one row per strategy and D1 close (what the strategy decided and why).

UNSIZABLE signals (owner 2026-11-30: 0.01 lot would exceed the risk or the margin) are kept as
paper signals: their theoretical outcome is tracked, but they cannot be approved for execution.
Performance is reported separately for paper (every generated signal), executable (signals the
risk engine sized) and manually executed trades.

There is no delete function. Theoretical (paper) results and actually executed trades are kept in
separate columns and reported separately.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

import pandas as pd

# display statuses (owner spec section 5)
WAITING, BUY, AWAITING, ACTIVE = "Waiting", "BUY signal", "Awaiting manual approval", "Active"
TP, SL, EXPIRED, CANCELLED = "TP hit", "SL hit", "Expired", "Cancelled"
UNSIZABLE, SIGNAL_EXPIRED = "Unsizable (paper only)", "Signal expired"
BLOCKED_PAPER = "Blocked by 1% limit (paper only)"
FINAL_LABEL = {"tp_hit": TP, "sl_hit": SL, "expired": EXPIRED}
PAPER_FINAL = (*FINAL_LABEL, "signal_expired")
STATUSES = [WAITING, BUY, AWAITING, ACTIVE, TP, SL, EXPIRED, SIGNAL_EXPIRED, UNSIZABLE, BLOCKED_PAPER, CANCELLED]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
  key TEXT PRIMARY KEY,
  source TEXT NOT NULL,              -- paper | live
  strategy_id TEXT NOT NULL, strategy_name TEXT, version TEXT NOT NULL, rule_hash TEXT,
  side TEXT NOT NULL, day TEXT NOT NULL, signal_time TEXT NOT NULL, created_at TEXT NOT NULL,
  breakout_level REAL, d1_close REAL, atr REAL,
  entry_est REAL, stop_est REAL, target_est REAL,
  entry_time TEXT, entry REAL, stop REAL, target REAL, rr REAL,
  spread_at_signal REAL, spread_entry REAL, est_costs TEXT,
  suggested_lots REAL, risk_pct REAL, risk_money REAL, equity REAL, risk_reason TEXT,
  generated INTEGER NOT NULL,        -- 1 = all checks passed; 0 = breakout recorded but blocked
  block_reason TEXT,
  paper_status TEXT, paper_exit_time TEXT, paper_exit REAL, paper_r REAL,
  approval TEXT NOT NULL DEFAULT 'pending', approval_time TEXT, approval_note TEXT,
  executed INTEGER NOT NULL DEFAULT 0, exec_time TEXT, exec_entry REAL, exec_lots REAL,
  exec_exit_time TEXT, exec_exit REAL, exec_result TEXT, exec_r REAL, exec_pnl REAL, exec_note TEXT,
  status TEXT NOT NULL, explanation TEXT, checks TEXT, snapshot TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL, time TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT
);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS signals_no_delete BEFORE DELETE ON signals BEGIN SELECT RAISE(ABORT, 'signals are permanent'); END;
CREATE TABLE IF NOT EXISTS levels (
  strategy_id TEXT NOT NULL, month TEXT NOT NULL, source_month TEXT, value REAL, high_day TEXT,
  n_days INTEGER, complete_days INTEGER, valid INTEGER, reason TEXT, recorded_at TEXT NOT NULL,
  PRIMARY KEY (strategy_id, month)
);
CREATE TRIGGER IF NOT EXISTS levels_no_update BEFORE UPDATE ON levels BEGIN SELECT RAISE(ABORT, 'levels are frozen'); END;
CREATE TRIGGER IF NOT EXISTS levels_no_delete BEFORE DELETE ON levels BEGIN SELECT RAISE(ABORT, 'levels are frozen'); END;
CREATE TABLE IF NOT EXISTS decisions (
  strategy_id TEXT NOT NULL, day TEXT NOT NULL, close_time TEXT, action TEXT, label TEXT, reason TEXT,
  detail TEXT, recorded_at TEXT NOT NULL, PRIMARY KEY (strategy_id, day)
);
"""
# unsizable = 1: paper signal only (UNSIZABLE or BLOCKED_OPEN_RISK, see ``sizing``)
_ADDED_COLUMNS = {"label": "TEXT", "unsizable": "INTEGER NOT NULL DEFAULT 0", "margin": "REAL", "sizing": "TEXT"}


class StoreError(ValueError):
    """An action that is not allowed for the signal's current state."""


def _now() -> str:
    return pd.Timestamp.now(tz="UTC").isoformat()


def derive_status(r: dict) -> str:
    """Display status from the stored fields."""
    if not r.get("generated") or (r.get("approval") == "rejected" and not r.get("executed")):
        return CANCELLED
    if r.get("executed"):
        return r.get("exec_result") or ACTIVE
    ps = r.get("paper_status")
    if ps == "signal_expired":
        return SIGNAL_EXPIRED
    if r.get("unsizable"):
        return BLOCKED_PAPER if r.get("sizing") == "BLOCKED_OPEN_RISK" else UNSIZABLE
    if r.get("risk_reason") not in (None, "", "ok"):
        return CANCELLED
    if ps in FINAL_LABEL:
        return FINAL_LABEL[ps]
    if not r.get("entry_time"):
        return BUY
    if r.get("approval") == "approved":
        return ACTIVE
    return AWAITING


class SignalStore:
    """SQLite file holding signals and their history (thread-safe for the web app)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._conn() as c:
            c.executescript(_SCHEMA)
            have = {r[1] for r in c.execute("PRAGMA table_info(signals)")}
            for col, typ in _ADDED_COLUMNS.items():       # files created before these columns existed
                if col not in have:
                    c.execute(f"ALTER TABLE signals ADD COLUMN {col} {typ}")

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        return c

    # ------------------------------------------------------------- reads
    def get(self, key: str) -> dict | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM signals WHERE key = ?", (key,)).fetchone()
        return None if r is None else self._decode(dict(r))

    def has(self, key: str) -> bool:
        return self.get(key) is not None

    def all(self, limit: int = 500) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM signals ORDER BY signal_time DESC, key LIMIT ?", (limit,)).fetchall()
        return [self._decode(dict(r)) for r in rows]

    def events(self, key: str | None = None, limit: int = 500) -> list[dict]:
        with self._conn() as c:
            q = "SELECT * FROM events" + (" WHERE key = ?" if key else "") + " ORDER BY id DESC LIMIT ?"
            rows = c.execute(q, ((key, limit) if key else (limit,))).fetchall()
        return [{**dict(r), "detail": json.loads(r["detail"] or "{}")} for r in rows]

    def open_signals(self) -> list[dict]:
        """Generated signals whose paper trade or manual trade is not finished (UNSIZABLE included:
        their paper outcome is still tracked)."""
        return [r for r in self.all(5000) if r["generated"] and (
            (r["paper_status"] not in PAPER_FINAL and r["approval"] != "rejected" and not r["executed"])
            or (r["executed"] and r["exec_exit"] is None))]

    def open_exposure_rows(self) -> list[dict]:
        """Open signals that hold (or will hold) account risk: sized by the risk engine, not rejected,
        paper or manual trade not finished. UNSIZABLE and cancelled signals hold no risk."""
        return [r for r in self.open_signals() if r["risk_reason"] == "ok" and not r["unsizable"]]

    # -------------------------------------------------- levels and decisions
    def record_levels(self, records: list[dict]) -> list[dict]:
        """Store each monthly level once (frozen). Returns records whose value differs from the stored
        one (logged as an event, the stored value is kept)."""
        mism = []
        now = _now()
        with self._lock, self._conn() as c:
            for rec in records:
                old = c.execute("SELECT value, valid FROM levels WHERE strategy_id = ? AND month = ?",
                                (rec["strategy_id"], rec["month"])).fetchone()
                if old is None:
                    c.execute("INSERT INTO levels (strategy_id, month, source_month, value, high_day, n_days, "
                              "complete_days, valid, reason, recorded_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                              (rec["strategy_id"], rec["month"], rec.get("source_month"), rec.get("value"),
                               rec.get("high_day"), rec.get("n_days"), rec.get("complete_days"),
                               int(bool(rec.get("valid"))), rec.get("reason"), now))
                    continue
                a, b = old["value"], rec.get("value")
                if (a is None) != (b is None) or (a is not None and abs(a - b) > 1e-6):
                    mism.append({**rec, "stored_value": a})
                    self._event(c, f"level:{rec['strategy_id']}:{rec['month']}", "level_mismatch",
                                {"stored": a, "recomputed": b})
        return mism

    def levels(self, strategy_id: str = "pmh_breakout", limit: int = 60) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM levels WHERE strategy_id = ? ORDER BY month DESC LIMIT ?",
                             (strategy_id, limit)).fetchall()
        return [dict(r) for r in rows]

    def record_decisions(self, decisions: list[dict]) -> int:
        """Store one decision per strategy and D1 day (the first record is kept). Returns rows added."""
        now, n = _now(), 0
        with self._lock, self._conn() as c:
            for d in decisions:
                cur = c.execute("INSERT OR IGNORE INTO decisions (strategy_id, day, close_time, action, label, reason, "
                                "detail, recorded_at) VALUES (?,?,?,?,?,?,?,?)",
                                (d["strategy_id"], d["day"], d.get("close_time"), d.get("action"), d.get("label"),
                                 d.get("reason"), json.dumps(d, default=str), now))
                n += cur.rowcount
        return n

    def decisions(self, strategy_id: str = "pmh_breakout", limit: int = 60) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM decisions WHERE strategy_id = ? ORDER BY day DESC LIMIT ?",
                             (strategy_id, limit)).fetchall()
        return [{**dict(r), "detail": json.loads(r["detail"] or "{}")} for r in rows]

    @staticmethod
    def _decode(r: dict) -> dict:
        for k in ("checks", "snapshot", "est_costs"):
            if r.get(k):
                r[k] = json.loads(r[k])
        return r

    # ------------------------------------------------------------ writes
    def _event(self, c: sqlite3.Connection, key: str, kind: str, detail: dict, when: str | None = None) -> None:
        c.execute("INSERT INTO events (key, time, kind, detail) VALUES (?, ?, ?, ?)",
                  (key, when or _now(), kind, json.dumps(detail, default=str)))

    def insert(self, row: dict) -> bool:
        """Store a new signal; returns False (and changes nothing) when the key already exists."""
        row = dict(row)
        row.setdefault("created_at", _now())
        row["status"] = derive_status(row)
        row["updated_at"] = row["created_at"]
        for k in ("checks", "snapshot", "est_costs"):
            if k in row and not isinstance(row[k], str):
                row[k] = json.dumps(row[k], default=str)
        cols = list(row)
        with self._lock, self._conn() as c:
            try:
                c.execute(f"INSERT INTO signals ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                          [row[k] for k in cols])
            except sqlite3.IntegrityError:
                return False
            self._event(c, row["key"], "generated" if row.get("generated") else "blocked",
                        {"status": row["status"], "reason": row.get("block_reason") or row.get("risk_reason")},
                        row["created_at"])
        return True

    def _update(self, key: str, changes: dict, kind: str, detail: dict) -> dict:
        with self._lock, self._conn() as c:
            r = c.execute("SELECT * FROM signals WHERE key = ?", (key,)).fetchone()
            if r is None:
                raise KeyError(f"no signal {key!r}")
            cur = {**dict(r), **changes}
            cur["status"] = derive_status(cur)
            cur["updated_at"] = _now()
            sets = {**changes, "status": cur["status"], "updated_at": cur["updated_at"]}
            c.execute(f"UPDATE signals SET {', '.join(f'{k} = ?' for k in sets)} WHERE key = ?",
                      [*sets.values(), key])
            self._event(c, key, kind, {**detail, "status": cur["status"]})
        return self.get(key)  # type: ignore[return-value]

    def update_paper(self, key: str, trade: dict) -> dict | None:
        """Apply the newest theoretical trade state (entry known, exit) from a scan."""
        r = self.get(key)
        if r is None:
            return None
        ch = {}
        if trade.get("entry_time") and not r.get("entry_time"):
            ch.update({k: trade[k] for k in ("entry_time", "entry", "stop", "target")})
            ch["spread_entry"] = trade.get("spread")
        if r.get("paper_status") in PAPER_FINAL:
            return r
        if trade.get("status") != r.get("paper_status"):
            ch["paper_status"] = trade.get("status")
            if trade.get("status") in FINAL_LABEL:
                ch.update({"paper_exit_time": trade.get("exit_time"), "paper_exit": trade.get("exit"),
                           "paper_r": trade.get("r")})
        if not ch:
            return r
        kind = "paper_exit" if ch.get("paper_status") in PAPER_FINAL else ("entry_known" if "entry_time" in ch else "paper_update")
        return self._update(key, ch, kind, {k: v for k, v in ch.items()})

    def approve(self, key: str, note: str = "") -> dict:
        r = self._require(key)
        if r.get("unsizable"):
            raise StoreError(f"signal is {r.get('sizing') or 'UNSIZABLE'} (0.01 lot would exceed the permitted "
                             "risk, margin or the 1% combined limit): it is a paper signal only and cannot be "
                             "approved for execution")
        if r["approval"] != "pending" or r["status"] in (CANCELLED, SIGNAL_EXPIRED):
            raise StoreError(f"signal is {r['status']} / {r['approval']}: cannot approve")
        return self._update(key, {"approval": "approved", "approval_time": _now(), "approval_note": note},
                            "approved", {"note": note})

    def reject(self, key: str, note: str = "") -> dict:
        r = self._require(key)
        if r["executed"] or r["approval"] == "rejected":
            raise StoreError("signal already executed or rejected")
        return self._update(key, {"approval": "rejected", "approval_time": _now(), "approval_note": note},
                            "rejected", {"note": note})

    def mark_executed(self, key: str, entry: float, lots: float, when: str | None = None, note: str = "") -> dict:
        r = self._require(key)
        if r["approval"] != "approved":
            raise StoreError("approve the signal before marking it executed")
        if r["executed"]:
            raise StoreError("already marked as executed")
        if not (entry > 0 and lots > 0):
            raise StoreError("entry price and lot size must be positive")
        return self._update(key, {"executed": 1, "exec_entry": float(entry), "exec_lots": float(lots),
                                  "exec_time": when or _now(), "exec_note": note},
                            "executed", {"entry": entry, "lots": lots, "time": when, "note": note})

    def record_exit(self, key: str, exit_price: float, result: str, when: str | None = None,
                    money_per_price_unit_lot: float = 100.0, note: str = "") -> dict:
        """Record the actual exit of a manually executed trade. R uses the signal's stop distance
        measured from the actual entry."""
        r = self._require(key)
        if not r["executed"]:
            raise StoreError("mark the signal as executed first")
        if r["exec_exit"] is not None:
            raise StoreError("exit already recorded")
        if result not in (TP, SL, EXPIRED, CANCELLED, "Closed manually"):
            raise StoreError(f"result must be one of TP hit, SL hit, Expired, Closed manually, Cancelled")
        stop = r["stop"] if r["stop"] is not None else r["stop_est"]
        risk = (r["exec_entry"] - stop) if stop is not None else None
        rr = (exit_price - r["exec_entry"]) / risk if risk and risk > 0 else None
        pnl = (exit_price - r["exec_entry"]) * r["exec_lots"] * money_per_price_unit_lot
        return self._update(key, {"exec_exit": float(exit_price), "exec_exit_time": when or _now(),
                                  "exec_result": result, "exec_r": rr, "exec_pnl": round(pnl, 2),
                                  "exec_note": (r.get("exec_note") or "") + (f" | {note}" if note else "")},
                            "exit_recorded", {"exit": exit_price, "result": result, "r": rr, "pnl": pnl})

    def _require(self, key: str) -> dict:
        r = self.get(key)
        if r is None:
            raise KeyError(f"no signal {key!r}")
        return r

    # ----------------------------------------------------------- reports
    def performance(self) -> dict:
        """Separate summaries (owner 2026-11-30): **paper** = theoretical result of every generated
        signal (UNSIZABLE included), **executable** = only signals the risk engine sized for the account
        (not UNSIZABLE, not cancelled by correlation or the 1% cap), **manual** = trades actually executed."""
        rows = self.all(100000)
        gen = [r for r in rows if r["generated"]]

        def done(r: dict) -> bool:
            return r["paper_status"] in FINAL_LABEL and r["paper_r"] is not None
        paper = [r["paper_r"] for r in gen if done(r)]
        execu = [r["paper_r"] for r in gen if done(r) and r["risk_reason"] == "ok" and not r["unsizable"]]
        manual = [r["exec_r"] for r in rows if r["executed"] and r["exec_r"] is not None]
        by_strat = {}
        for sid in sorted({r["strategy_id"] for r in gen}):
            g = [r for r in gen if r["strategy_id"] == sid]
            by_strat[sid] = {"paper": None, "executable": None}
            by_strat[sid]["paper"] = [r["paper_r"] for r in g if done(r)]
            by_strat[sid]["executable"] = [r["paper_r"] for r in g if done(r) and r["risk_reason"] == "ok"
                                           and not r["unsizable"]]

        def s(x: list[float]) -> dict:
            if not x:
                return {"trades": 0}
            w = [v for v in x if v > 0]
            neg = -sum(v for v in x if v <= 0)
            return {"trades": len(x), "win_rate_pct": round(100 * len(w) / len(x), 1),
                    "net_r": round(sum(x), 2), "expectancy_r": round(sum(x) / len(x), 3),
                    "profit_factor": round(sum(w) / neg, 2) if neg > 0 else None}
        by_src = {}
        for src in sorted({r["source"] for r in gen}):
            by_src[src] = s([r["paper_r"] for r in gen if r["source"] == src and r["paper_status"] in FINAL_LABEL
                             and r["paper_r"] is not None])
        return {"paper": s(paper), "executable": s(execu), "paper_by_source": by_src, "manual": s(manual),
                "by_strategy": {k: {kk: s(vv) for kk, vv in v.items()} for k, v in by_strat.items()},
                "signals": len(gen), "blocked": len(rows) - len(gen),
                "unsizable": sum(bool(r["unsizable"]) for r in gen),
                "signal_expired": sum(r["paper_status"] == "signal_expired" for r in gen),
                "open": len(self.open_signals())}
