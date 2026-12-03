"""Keep the engine's state files across restarts on a host with a throw-away disk (Render free).

Render's free web service loses its disk on every restart, redeploy or spin-down. :class:`StateSync`
copies the files that matter (sent signals, message log, open-risk ledger, breakout store, the feed's
candle cache) into one table of a free Postgres database (``DATABASE_URL``, e.g. Neon) and writes them
back to disk when the service starts, before the engine reads them.

Files are copied whole and only when their content changed (SHA-256). To keep a free database's compute
hours low, three groups are copied at different rates (``feed.yaml`` ``cloud``):

* instant  - the message log and open-risk ledger: copied in the cycle they change (a Telegram message
  was sent / logged, or open risk moved), together with every other changed state file;
* periodic - engine and breakout state: copied with the next instant copy, else every ``periodic_minutes``;
* bulky    - the feed's candle cache (MB): every ``bulky_hours`` and at shutdown.

Without ``DATABASE_URL`` nothing is copied and state starts empty after a restart (see
docs/CLOUD_DEPLOY.md for what that means for duplicate or missed messages).
"""
from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path
from typing import Callable, Iterable, Protocol

from ..logging_setup import get_logger

log = get_logger(__name__)

TABLE = "qe_state_files"
SKIP_SUFFIXES = (".tmp", "-journal", "-wal", "-shm")


class Backend(Protocol):
    name: str

    def load_all(self) -> dict[str, bytes]:
        """Every stored file: relative path -> content."""

    def put_many(self, files: dict[str, bytes]) -> None:
        """Store (insert or replace) these files."""


class PostgresBackend:
    """One table ``qe_state_files(path, data, sha256, updated_at)`` in any Postgres (``DATABASE_URL``).

    A new connection per call: free serverless databases close idle connections and sleep.
    """

    name = "postgres"

    def __init__(self, url: str, connect: Callable[[str], object] | None = None) -> None:
        if not url:
            raise ValueError("DATABASE_URL is empty")
        self._url = url
        self._connect = connect

    def _conn(self):
        if self._connect is not None:
            return self._connect(self._url)
        import psycopg   # requirements-cloud.txt; imported lazily so the PC never needs it
        return psycopg.connect(self._url, connect_timeout=15)

    def _ensure(self, cur) -> None:
        cur.execute(f"CREATE TABLE IF NOT EXISTS {TABLE} (path TEXT PRIMARY KEY, data BYTEA NOT NULL, "
                    "sha256 TEXT NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT now())")

    def load_all(self) -> dict[str, bytes]:
        with self._conn() as conn:
            with conn.cursor() as cur:
                self._ensure(cur)
                cur.execute(f"SELECT path, data FROM {TABLE}")
                rows = cur.fetchall()
            conn.commit()
        return {p: bytes(d) for p, d in rows}

    def put_many(self, files: dict[str, bytes]) -> None:
        if not files:
            return
        with self._conn() as conn:
            with conn.cursor() as cur:
                self._ensure(cur)
                for p, data in files.items():
                    cur.execute(f"INSERT INTO {TABLE} (path, data, sha256, updated_at) VALUES (%s, %s, %s, now()) "
                                "ON CONFLICT (path) DO UPDATE SET data = EXCLUDED.data, sha256 = EXCLUDED.sha256, "
                                "updated_at = now()", (p, data, _sha(data)))
            conn.commit()


class DirBackend:
    """Files in another folder (tests, or a mounted disk on a paid host)."""

    name = "dir"

    def __init__(self, folder: str | Path) -> None:
        self.dir = Path(folder)

    def load_all(self) -> dict[str, bytes]:
        if not self.dir.exists():
            return {}
        return {p.relative_to(self.dir).as_posix(): p.read_bytes() for p in self.dir.rglob("*") if p.is_file()}

    def put_many(self, files: dict[str, bytes]) -> None:
        for rel, data in files.items():
            p = self.dir / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _files(root: Path, paths: Iterable[str]) -> list[Path]:
    out: list[Path] = []
    for rel in paths:
        p = root / rel
        if p.is_dir():
            out += sorted(x for x in p.rglob("*") if x.is_file() and not x.name.endswith(SKIP_SUFFIXES))
        elif p.is_file():
            out.append(p)
    return out


class StateSync:
    """Restore state files at start, copy changed ones while running (see module docstring)."""

    def __init__(self, backend: Backend | None, root: str | Path = ".", *, instant: list[str],
                 periodic: list[str], bulky: list[str], periodic_minutes: float = 60.0, bulky_hours: float = 6.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.backend, self.root = backend, Path(root)
        self.groups = {"instant": instant, "periodic": periodic, "bulky": bulky}
        self.periodic_s, self.bulky_s = periodic_minutes * 60, bulky_hours * 3600
        self.clock = clock
        self._hashes: dict[str, str] = {}
        self._last = {"periodic": clock(), "bulky": clock()}
        self.last_sync: float | None = None
        self.last_error: str | None = None
        self.copies = 0

    @property
    def enabled(self) -> bool:
        return self.backend is not None

    def _rel(self, p: Path) -> str:
        return p.relative_to(self.root).as_posix()

    def restore(self) -> int:
        """Write every stored file to disk (the database wins at start). Returns files restored."""
        if not self.enabled:
            return 0
        allowed = tuple(x.rstrip("/") for g in self.groups.values() for x in g)
        files = self.backend.load_all()
        n = 0
        for rel, data in files.items():
            if ".." in Path(rel).parts or not any(rel == a or rel.startswith(a + "/") for a in allowed):
                log.warning("state_restore_skipped", extra={"path": rel})
                continue
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(p.name + ".restore")
            tmp.write_bytes(data)
            os.replace(tmp, p)
            self._hashes[rel] = _sha(data)
            n += 1
        log.info("state_restored", extra={"backend": self.backend.name, "files": n})
        return n

    def _changed(self, groups: Iterable[str]) -> dict[str, bytes]:
        out = {}
        for g in groups:
            for p in _files(self.root, self.groups[g]):
                data = p.read_bytes()
                h = _sha(data)
                rel = self._rel(p)
                if self._hashes.get(rel) != h:
                    out[rel] = data
        return out

    def maybe_sync(self, force: bool = False) -> int:
        """Copy what changed by the group rules (``force``: everything changed, all groups). Never raises."""
        if not self.enabled:
            return 0
        t = self.clock()
        try:
            if force:
                files = self._changed(("instant", "periodic", "bulky"))
            else:
                instant = self._changed(("instant",))
                files = dict(instant)
                if instant or t - self._last["periodic"] >= self.periodic_s:
                    files.update(self._changed(("periodic",)))
                    self._last["periodic"] = t
                if t - self._last["bulky"] >= self.bulky_s:
                    files.update(self._changed(("bulky",)))
                    self._last["bulky"] = t
            if not files:
                return 0
            self.backend.put_many(files)
        except Exception as exc:  # database down: keep running, retry next time
            self.last_error = f"{type(exc).__name__}: {exc}"[:300]
            log.error("state_sync_failed", extra={"error": self.last_error})
            return 0
        for rel, data in files.items():
            self._hashes[rel] = _sha(data)
        self.last_sync, self.last_error = t, None
        self.copies += len(files)
        log.info("state_synced", extra={"files": sorted(files), "bytes": sum(len(d) for d in files.values())})
        return len(files)

    def status(self) -> dict:
        return {"backend": self.backend.name if self.backend else None, "files_copied": self.copies,
                "last_error": self.last_error}


def from_env(root: str | Path, cloud_cfg, connect=None) -> StateSync:
    """StateSync on ``DATABASE_URL`` (Postgres) or ``QE_STATE_DIR`` (folder); disabled when neither is set."""
    url = os.getenv("DATABASE_URL", "").strip()
    folder = os.getenv("QE_STATE_DIR", "").strip()
    backend: Backend | None = PostgresBackend(url, connect) if url else DirBackend(folder) if folder else None
    if backend is None:
        log.warning("state_not_persisted", extra={"reason": "DATABASE_URL not set: state is lost on restart"})
    return StateSync(backend, root, instant=cloud_cfg.instant_paths, periodic=cloud_cfg.periodic_paths,
                     bulky=cloud_cfg.bulky_paths, periodic_minutes=cloud_cfg.periodic_minutes,
                     bulky_hours=cloud_cfg.bulky_hours)
