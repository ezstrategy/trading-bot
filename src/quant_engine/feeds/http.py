"""Read-only HTTP for price feeds.

SIGNALS ONLY: a feed may only *read* candles. :func:`safe_get` is the one way feeds talk to the network,
it only sends GET requests and refuses any URL whose path is not an allowed read-only market-data path
(so an OANDA ``/orders`` or ``/trades`` call cannot be made even by mistake). ``tests/test_feeds.py``
checks both rules.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable

from ..logging_setup import get_logger

log = get_logger(__name__)

# path patterns a feed may read (everything else is refused before any request is made)
ALLOWED_PATHS = (
    re.compile(r"^/v3/instruments/[A-Z0-9_]+/candles$"),   # OANDA v20 candles
    re.compile(r"^/time_series$"),                         # Twelve Data candles
)
FORBIDDEN_WORDS = ("order", "trade", "position", "transaction")


class FeedError(RuntimeError):
    """The feed could not deliver data (network, auth, limits). Never contains a token."""


class ForbiddenFeedRequest(PermissionError):
    """A feed tried to call something that is not a read-only candle endpoint."""


Getter = Callable[[str, dict], tuple[int, bytes]]


def check_url(url: str) -> None:
    """Raise :class:`ForbiddenFeedRequest` unless ``url`` is an allowed read-only candle endpoint."""
    path = urllib.parse.urlparse(url).path
    low = path.lower()
    if any(w in low for w in FORBIDDEN_WORDS) or not any(p.match(path) for p in ALLOWED_PATHS):
        raise ForbiddenFeedRequest(f"feeds may only read candles, refused path {path!r}")


def urllib_get(url: str, headers: dict, timeout: float = 20.0) -> tuple[int, bytes]:
    """GET ``url``; returns (status, body). HTTP errors return their status and body instead of raising."""
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read() or b""


def redact(url: str) -> str:
    """URL without query-string secrets (``apikey``/``token``), safe to log."""
    p = urllib.parse.urlparse(url)
    q = [(k, "***" if k.lower() in ("apikey", "token", "access_token") else v)
         for k, v in urllib.parse.parse_qsl(p.query)]
    return urllib.parse.urlunparse(p._replace(query=urllib.parse.urlencode(q)))


def safe_get(url: str, headers: dict | None = None, *, get: Getter | None = None, retries: int = 4,
             backoff: float = 2.0, timeout: float = 20.0, sleep: Callable[[float], None] = time.sleep,
             retry_on: tuple[int, ...] = (429, 500, 502, 503, 504)) -> dict:
    """GET a JSON document from an allowed candle endpoint, retrying network errors with backoff.

    Raises:
        ForbiddenFeedRequest: the URL is not a read-only candle endpoint (checked before any request).
        FeedError: after ``retries`` failed attempts, or at once on a non-retryable HTTP error.
    """
    check_url(url)
    headers = dict(headers or {})
    getter = get or (lambda u, h: urllib_get(u, h, timeout))
    last = ""
    for attempt in range(retries):
        try:
            status, body = getter(url, headers)
        except Exception as exc:  # network error: retry (the URL is logged redacted, headers never)
            last = f"{type(exc).__name__}: {exc}"
            log.warning("feed_retry", extra={"url": redact(url), "attempt": attempt + 1, "error": last})
            sleep(backoff * (2 ** attempt))
            continue
        if status == 200:
            try:
                return json.loads(body.decode("utf-8"))
            except ValueError as exc:
                raise FeedError(f"feed returned invalid JSON from {redact(url)}") from exc
        text = body.decode("utf-8", "replace")[:300]
        last = f"HTTP {status}: {text}"
        if status not in retry_on:
            raise FeedError(last)
        log.warning("feed_retry", extra={"url": redact(url), "attempt": attempt + 1, "status": status})
        sleep(backoff * (2 ** attempt))
    raise FeedError(f"feed unavailable after {retries} attempts ({last})")
