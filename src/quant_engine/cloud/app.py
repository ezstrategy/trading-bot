"""Cloud mode: one process with the web dashboard, ``/health`` and the live engine in a background thread.

``python -m quant_engine cloud`` (Render runs this, see render.yaml and docs/CLOUD_DEPLOY.md):

1. the web server starts at once on ``0.0.0.0:$PORT`` (Render needs the port open within minutes);
2. a background thread restores the saved state (``DATABASE_URL``), downloads the missing candle history
   from the REST feed (``QE_FEED`` = oanda / twelvedata), builds the same live engine as ``run`` and calls
   ``cycle()`` every ``live.poll_seconds``, copying changed state files after each cycle;
3. on shutdown (Render sends SIGTERM) the thread stops and every changed file is copied once more.

Endpoints:

* ``/healthz`` - always 200 while the process runs (Render's own health check: never restarts a
  working service because a feed is late).
* ``/health`` - for UptimeRobot: 200 while the engine works, 503 when no cycle has succeeded for
  ``cloud.health_stale_minutes`` or, while gold trades, the newest M5 candle is that old. Both count as
  traffic, so either answer keeps the free service awake; a 503 makes UptimeRobot e-mail the owner.
* everything else (the dashboard) needs ``DASHBOARD_PASSWORD`` (HTTP Basic auth, any user name or
  ``DASHBOARD_USER``). Without a password the dashboard is locked: it is on the public internet.

SIGNALS ONLY: nothing here places, modifies or closes orders.
"""
from __future__ import annotations

import base64
import binascii
import os
import secrets
import threading
from pathlib import Path
from typing import Any, Callable

import pandas as pd

from ..config import AppConfig, load_config
from ..feeds.config import FeedConfig, load_feed_config
from ..logging_setup import get_logger, setup_logging
from .persist import StateSync, from_env

log = get_logger(__name__)

PUBLIC_PATHS = ("/health", "/healthz", "/robots.txt")


class LogNotifier:
    """Used when Telegram is not configured: messages go to the service log only."""

    def __init__(self) -> None:
        self.n = 0

    def send(self, text: str, reply_to: int | None = None) -> int | None:
        log.warning("telegram_not_configured", extra={"text": text[:500]})
        return None


class EngineRunner:
    """Runs the live engine in a daemon thread and reports its health."""

    def __init__(self, cfg: AppConfig, fcfg: FeedConfig, config_dir: str | None, sync: StateSync, *,
                 session_factory: Callable[[], Any] | None = None, notifier: Any | None = None,
                 now: Callable[[], pd.Timestamp] | None = None, retry_seconds: float = 120.0,
                 news_fetch: Callable[[str], str] | None = None) -> None:
        self.cfg, self.fcfg, self.config_dir, self.sync = cfg, fcfg, config_dir, sync
        self.now = now or (lambda: pd.Timestamp.now(tz="UTC"))
        self._session_factory = session_factory
        self._notifier = notifier
        self.retry_seconds = retry_seconds
        self.news_fetch = news_fetch
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.session: Any = None
        self.engine: Any = None
        self.started_at = self.now()
        self.phase = "starting"
        self.cycles = 0
        self.last_ok: pd.Timestamp | None = None
        self.last_error: str | None = None
        self.last_result: dict | None = None
        self.strategies: list[str] = []

    # --------------------------------------------------------------- setup
    def _open_session(self):
        if self._session_factory is not None:
            return self._session_factory()
        from ..feeds.session import open_feed_session
        return open_feed_session(self.cfg, self.fcfg, now=self.now)

    def _notifier_or_log(self):
        if self._notifier is not None:
            return self._notifier
        from ..notify.telegram import TelegramNotifier
        tg = TelegramNotifier.from_env()
        if tg is None:
            log.warning("telegram_not_configured", extra={"hint": "set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID"})
        return tg or LogNotifier()

    def setup(self) -> None:
        """Restore state, open the feed (history download) and build the engine."""
        from ..live.factory import build_engine, strategy_names
        self.phase = "restoring state"
        self.sync.restore()
        self.phase = "downloading history"
        self.session = self._open_session()
        self.engine = build_engine(self.cfg, self.session, self._notifier_or_log(), self.config_dir, now=self.now,
                                   news_fetch=self.news_fetch)
        self.strategies = strategy_names(self.cfg, self.engine)
        self.phase = "running"
        log.info("cloud_engine_started", extra={"feed": self.fcfg.source, "strategies": self.strategies,
                                                "mode": self.cfg.engine.execution_mode})

    def step(self) -> dict | None:
        """One engine cycle plus a state copy. Errors are logged and kept for /health."""
        try:
            res = self.engine.cycle()
            self.cycles += 1
            self.last_ok, self.last_error, self.last_result = self.now(), None, res
            if res.get("new_signal") or res.get("followups") or res.get("alerts"):
                log.info("cycle", extra=res)
        except Exception as exc:  # keep the loop alive; logged with context
            self.last_error = f"{type(exc).__name__}: {exc}"[:300]
            log.exception("cycle_failed", extra={"error": self.last_error})
            res = None
        self.sync.maybe_sync()
        return res

    # ---------------------------------------------------------------- loop
    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.setup()
                break
            except Exception as exc:  # bad token, feed down, ... : report on /health and retry
                self.phase, self.last_error = "error", f"{type(exc).__name__}: {exc}"[:300]
                log.exception("cloud_setup_failed", extra={"error": self.last_error})
                self._stop.wait(self.retry_seconds)
        while not self._stop.is_set():
            self.step()
            self._stop.wait(self.cfg.engine.live.poll_seconds)
        self.shutdown()

    def shutdown(self) -> None:
        try:
            if self.session is not None:
                self.session.close()
        except Exception as exc:  # never block the final copy
            log.warning("session_close_failed", extra={"error": str(exc)})
        self.sync.maybe_sync(force=True)
        self.phase = "stopped"

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="signal-engine", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 25.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    # -------------------------------------------------------------- health
    def health(self) -> tuple[bool, dict]:
        """(healthy, details) for /health."""
        from ..breakout.service import market_expected_open
        now = self.now()
        cc = self.fcfg.cloud
        stale = pd.Timedelta(minutes=cc.health_stale_minutes)
        in_grace = now - self.started_at < pd.Timedelta(minutes=cc.warmup_grace_minutes)
        problems = []
        if self.last_ok is None:
            if not in_grace:
                problems.append(f"engine not running ({self.phase})")
        elif now - self.last_ok > stale:
            problems.append(f"no successful cycle since {self.last_ok:%Y-%m-%d %H:%M} UTC")
        feed = self.session.collector.status() if self.session is not None else None
        if self.session is not None and market_expected_open(now) and not in_grace:
            newest = self.session.collector.newest_close()
            if newest is None or now - newest > stale:
                problems.append(f"newest candle closed {newest} (feed late or down)")
        detail = {"ok": not problems, "problems": problems, "phase": self.phase, "now_utc": now.isoformat(),
                  "started_utc": self.started_at.isoformat(), "cycles": self.cycles,
                  "last_cycle_ok_utc": self.last_ok.isoformat() if self.last_ok else None,
                  "last_error": self.last_error, "feed": feed, "strategies": self.strategies,
                  "state_copy": self.sync.status(), "execution_mode": self.cfg.engine.execution_mode,
                  "open_signals": len(self.engine.state.active()) if self.engine is not None else None}
        return not problems, detail


# ------------------------------------------------------------------ web app
def _authorized(header: str | None, password: str, user: str | None) -> bool:
    if not header or not header.lower().startswith("basic "):
        return False
    try:
        u, _, p = base64.b64decode(header[6:].strip()).decode("utf-8").partition(":")
    except (binascii.Error, UnicodeDecodeError):
        return False
    ok_user = True if not user else secrets.compare_digest(u, user)
    return ok_user and secrets.compare_digest(p, password)


def create_cloud_app(config_dir: str | None = None, *, runner: EngineRunner | None = None,
                     start_engine: bool = True, cfg: AppConfig | None = None, fcfg: FeedConfig | None = None):
    """The dashboard app plus /health, Basic auth and the engine thread (see module docstring)."""
    from fastapi import Request
    from fastapi.responses import JSONResponse, PlainTextResponse, Response

    from ..feeds.session import feed_app_config
    from ..webapp.api import create_app

    if cfg is None:
        cfg = load_config(config_dir)
        lc = cfg.engine.logging
        setup_logging(lc.level, lc.json_format, lc.file)
    fcfg = fcfg or load_feed_config(config_dir)
    if fcfg.is_mt5:
        raise SystemExit("Cloud mode needs a REST feed: set QE_FEED=oanda (or twelvedata). MT5 runs on the PC only.")
    cfg = feed_app_config(cfg, fcfg)
    if runner is None:
        runner = EngineRunner(cfg, fcfg, config_dir, from_env(Path.cwd(), fcfg.cloud))
    app = create_app(cfg, config_dir)
    app.state.runner = runner

    password = os.getenv("DASHBOARD_PASSWORD", "")
    user = os.getenv("DASHBOARD_USER", "").strip() or None

    @app.middleware("http")
    async def basic_auth(request: Request, call_next):
        if request.url.path in PUBLIC_PATHS:
            return await call_next(request)
        if not password:
            return PlainTextResponse("Dashboard locked: set DASHBOARD_PASSWORD in the Render environment.",
                                     status_code=503)
        if not _authorized(request.headers.get("authorization"), password, user):
            return Response("Login required", status_code=401,
                            headers={"WWW-Authenticate": 'Basic realm="XAUUSD signals"'})
        return await call_next(request)

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict:
        return {"ok": True}

    @app.api_route("/health", methods=["GET", "HEAD"], include_in_schema=False)
    def health() -> JSONResponse:
        ok, detail = runner.health()
        return JSONResponse(detail, status_code=200 if ok else 503)

    @app.get("/robots.txt", include_in_schema=False)
    def robots() -> PlainTextResponse:
        return PlainTextResponse("User-agent: *\nDisallow: /\n")

    if start_engine:
        @app.on_event("startup")
        def _start() -> None:
            runner.start()

        @app.on_event("shutdown")
        def _stop() -> None:
            runner.stop()

    return app


def serve_cloud(config_dir: str | None, host: str = "0.0.0.0", port: int | None = None) -> int:
    """Run the cloud app with uvicorn (blocks). ``port`` defaults to ``$PORT`` (Render) or 10000."""
    import uvicorn
    app = create_cloud_app(config_dir)
    uvicorn.run(app, host=host, port=int(port or os.getenv("PORT", "10000")), log_level="warning",
                timeout_graceful_shutdown=20)
    return 0
