"""Cloud mode: state copy to a database, /health, dashboard password, and the full engine on a REST feed."""
from __future__ import annotations

import base64

import pandas as pd
import pytest
import yaml
from fastapi.testclient import TestClient

from quant_engine import cli
from quant_engine.cloud.app import EngineRunner, _authorized, create_cloud_app
from quant_engine.cloud.persist import DirBackend, PostgresBackend, StateSync, from_env
from quant_engine.config import load_config
from quant_engine.feeds.config import FeedConfig, load_feed_config
from quant_engine.feeds.session import feed_app_config, open_feed_session

from .feed_helpers import FakeFeed
from .live_helpers import Clock, Recorder


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for k in ("QE_FEED", "DATABASE_URL", "QE_STATE_DIR", "DASHBOARD_PASSWORD", "DASHBOARD_USER",
              "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "OANDA_API_TOKEN"):
        monkeypatch.delenv(k, raising=False)


# ------------------------------------------------------------ state copy
class Tick:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _sync(tmp_path, clock):
    return StateSync(DirBackend(tmp_path / "db"), tmp_path / "app", instant=["data/signals/messages.jsonl"],
                     periodic=["data/signals/state.json", "data/breakout"], bulky=["data/feed"],
                     periodic_minutes=60, bulky_hours=6, clock=clock)


def _write(p, text):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def test_sync_rules_and_restore(tmp_path):
    clock, app = Tick(), tmp_path / "app"
    s = _sync(tmp_path, clock)
    _write(app / "data/signals/state.json", "{}")
    _write(app / "data/feed/oanda/raw/XAUUSD/M5.parquet", "bars")
    assert s.maybe_sync() == 0                         # only periodic / bulky changes: wait
    _write(app / "data/signals/messages.jsonl", "sent\n")
    assert s.maybe_sync() == 2                         # a message was sent: copy it with the state
    assert s.maybe_sync() == 0                         # nothing changed
    clock.t = 7 * 3600
    assert s.maybe_sync() == 1                         # the bulky candle cache after 6 h
    _write(app / "data/breakout/state.json", "x")
    assert s.maybe_sync(force=True) == 1               # shutdown copies everything changed

    # a new machine with an empty disk gets every file back
    app2 = tmp_path / "app2"
    s2 = StateSync(DirBackend(tmp_path / "db"), app2, instant=["data/signals/messages.jsonl"],
                   periodic=["data/signals/state.json", "data/breakout"], bulky=["data/feed"])
    assert s2.restore() == 4
    assert (app2 / "data/signals/messages.jsonl").read_text() == "sent\n"
    assert s2.maybe_sync(force=True) == 0              # restored files are not copied back


def test_restore_refuses_paths_outside_the_lists(tmp_path):
    db = DirBackend(tmp_path / "db")
    db.put_many({"data/signals/state.json": b"{}", "config/engine.yaml": b"evil", "data/../x": b"x"})
    s = StateSync(db, tmp_path / "app", instant=[], periodic=["data/signals/state.json"], bulky=[])
    assert s.restore() == 1
    assert not (tmp_path / "app/config/engine.yaml").exists()


def test_sync_survives_database_errors(tmp_path):
    class Down(DirBackend):
        def put_many(self, files):
            raise ConnectionError("db asleep")

    s = StateSync(Down(tmp_path / "db"), tmp_path, instant=["m.jsonl"], periodic=[], bulky=[])
    (tmp_path / "m.jsonl").write_text("x")
    assert s.maybe_sync() == 0 and "db asleep" in s.status()["last_error"]
    s.backend = DirBackend(tmp_path / "db")
    assert s.maybe_sync() == 1                         # retried on the next cycle


def test_postgres_backend_sql():
    class Cur:
        def __init__(self, log):
            self.log = log

        def execute(self, sql, params=None):
            self.log.append((sql, params))

        def fetchall(self):
            return [("data/open_risk.json", memoryview(b"{}"))]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class Conn:
        def __init__(self):
            self.log, self.commits = [], 0

        def cursor(self):
            return Cur(self.log)

        def commit(self):
            self.commits += 1

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    conns = []
    b = PostgresBackend("postgresql://u:p@h/db", connect=lambda url: conns.append(Conn()) or conns[-1])
    assert b.load_all() == {"data/open_risk.json": b"{}"}
    b.put_many({"data/open_risk.json": b"{}"})
    sql = [x[0] for c in conns for x in c.log]
    assert any("CREATE TABLE IF NOT EXISTS qe_state_files" in q for q in sql)
    assert any("ON CONFLICT (path) DO UPDATE" in q for q in sql)
    assert all(c.commits == 1 for c in conns)


def test_from_env_disabled_without_database(tmp_path):
    assert not from_env(tmp_path, FeedConfig().cloud).enabled


# --------------------------------------------------------------- auth
def test_basic_auth_check():
    h = "Basic " + base64.b64encode(b"me:pw").decode()
    assert _authorized(h, "pw", None) and _authorized(h, "pw", "me")
    assert not _authorized(h, "other", None) and not _authorized(h, "pw", "you")
    assert not _authorized(None, "pw", None) and not _authorized("Basic !!!", "pw", None)


# ------------------------------------------------- engine on a REST feed
@pytest.fixture
def cloud_cfg(config_dir, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)          # engine state paths (data/signals ...) are relative
    eng = yaml.safe_load((config_dir / "engine.yaml").read_text())
    eng["live"]["trend_pullback_history_days"] = 120
    (config_dir / "engine.yaml").write_text(yaml.safe_dump(eng))
    feed = yaml.safe_load((config_dir / "feed.yaml").read_text())
    feed.update(source="oanda", history_days=130, min_fetch_seconds=0, settle_seconds=0)
    (config_dir / "feed.yaml").write_text(yaml.safe_dump(feed))
    cfg = load_config(config_dir, load_env_file=False)
    return cfg, load_feed_config(config_dir)


def _runner(cloud_cfg, config_dir, tmp_path, clock, feed=None, notifier=None):
    cfg, fcfg = cloud_cfg
    cfg = feed_app_config(cfg, fcfg)
    sync = StateSync(DirBackend(tmp_path / "db"), tmp_path, instant=fcfg.cloud.instant_paths,
                     periodic=fcfg.cloud.periodic_paths, bulky=fcfg.cloud.bulky_paths)
    feed = feed or FakeFeed()
    return EngineRunner(cfg, fcfg, str(config_dir), sync, now=clock, notifier=notifier or Recorder(),
                        news_fetch=lambda url: "[]",
                        session_factory=lambda: open_feed_session(cfg, fcfg, now=clock, feed=feed))


def test_engine_runs_all_strategies_on_a_feed(cloud_cfg, config_dir, tmp_path):
    clock = Clock("2026-12-02 12:03")
    r = _runner(cloud_cfg, config_dir, tmp_path, clock)
    r.setup()
    assert r.strategies == ["london", "pmh_breakout", "trend_pullback"]
    res = r.step()
    assert res is not None and res["candle"] == "2026-12-02 12:00:00+00:00"
    assert r.engine.symbol.name == "XAUUSD" and r.engine.cfg.engine.execution_mode == "signals_only"
    ok, detail = r.health()
    assert ok, detail
    clock.now = pd.Timestamp("2026-12-02 12:05:20", tz="UTC")
    assert r.step()["candle"] == "2026-12-02 12:05:00+00:00"       # the next candle arrives on time
    r.shutdown()
    assert (tmp_path / "db" / "data/signals/state.json").exists()   # state copied at shutdown


def test_health_reports_a_dead_feed(cloud_cfg, config_dir, tmp_path):
    clock = Clock("2026-12-02 12:03")
    feed = FakeFeed()
    r = _runner(cloud_cfg, config_dir, tmp_path, clock, feed=feed)
    r.setup()
    r.step()
    feed.fail = True
    clock.now = pd.Timestamp("2026-12-02 13:00", tz="UTC")          # past the 30 min start grace
    r.step()
    ok, detail = r.health()
    assert not ok and any("feed" in p for p in detail["problems"])
    assert "401" in detail["feed"]["last_error"]


def test_health_before_start(cloud_cfg, config_dir, tmp_path):
    clock = Clock("2026-12-02 12:03")
    r = _runner(cloud_cfg, config_dir, tmp_path, clock)
    assert r.health()[0]                                # warming up: still OK
    clock.now += pd.Timedelta(hours=1)
    ok, d = r.health()
    assert not ok and "engine not running" in d["problems"][0]


def test_web_app_health_and_password(cloud_cfg, config_dir, tmp_path, monkeypatch):
    cfg, fcfg = cloud_cfg
    clock = Clock("2026-12-02 12:03")
    r = _runner(cloud_cfg, config_dir, tmp_path, clock)
    r.setup()
    r.step()
    app = create_cloud_app(str(config_dir), runner=r, start_engine=False, cfg=cfg, fcfg=fcfg)
    c = TestClient(app)
    assert c.get("/healthz").json() == {"ok": True}
    h = c.get("/health")
    assert h.status_code == 200 and h.json()["strategies"] == ["london", "pmh_breakout", "trend_pullback"]
    assert c.head("/health").status_code == 200
    assert c.get("/").status_code == 503                 # no password set: dashboard locked
    monkeypatch.setenv("DASHBOARD_PASSWORD", "s3cret")
    app = create_cloud_app(str(config_dir), runner=r, start_engine=False, cfg=cfg, fcfg=fcfg)
    c = TestClient(app)
    assert c.get("/").status_code == 401
    assert c.get("/", auth=("me", "wrong")).status_code == 401
    assert c.get("/", auth=("me", "s3cret")).status_code == 200
    assert c.get("/health").status_code == 200           # UptimeRobot needs no password


def test_cloud_refuses_mt5(config_dir):
    with pytest.raises(SystemExit):
        create_cloud_app(str(config_dir), start_engine=False, cfg=load_config(config_dir, load_env_file=False),
                         fcfg=FeedConfig(source="mt5"))


# ---------------------------------------------------------------- CLI
def test_cli_run_on_a_feed(cloud_cfg, config_dir, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("QE_FEED", "oanda")
    monkeypatch.setattr("quant_engine.feeds.session.make_feed", lambda fcfg: FakeFeed())
    rc = cli.run(["--config", str(config_dir), "run", "--once", "--dry-run"],
                 now=lambda: pd.Timestamp("2026-12-02 12:03", tz="UTC"), fetch_text=lambda url: "[]")
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "Live strategies: london, pmh_breakout, trend_pullback" in out
    assert (tmp_path / "data/feed/oanda/raw/XAUUSD/M5.parquet").exists()


def test_cli_feed_check(cloud_cfg, config_dir, monkeypatch, capsys):
    rc = cli.run(["--config", str(config_dir), "feed-check"], now=lambda: pd.Timestamp("2026-12-02 12:03", tz="UTC"))
    assert rc == 1 and "OANDA_API_TOKEN is not set" in capsys.readouterr().err    # no token: clear message
    monkeypatch.setattr("quant_engine.feeds.session.make_feed", lambda fcfg: FakeFeed())
    rc = cli.run(["--config", str(config_dir), "feed-check", "--count", "3"],
                 now=lambda: pd.Timestamp("2026-12-02 12:03", tz="UTC"))
    out = capsys.readouterr().out
    assert rc == 0 and "11:55:00+00:00" in out
