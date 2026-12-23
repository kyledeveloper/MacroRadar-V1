"""Single-writer collection and import. No HTTP request can initiate a collection."""
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
import logging
import os
from pathlib import Path
import time

from . import equities, macro
from .application import equity_update, missing
from .core.market_sessions import latest_completed_session_date
from .data import spy
from .data.store import publish, read, writer

log = logging.getLogger(__name__)
FEED_ERRORS = (OSError, ValueError, KeyError, TypeError, OverflowError, AttributeError, HTTPException)


def pool_due(pool, now):
    if not pool.get("attempted_at"):
        return True
    elapsed = now - datetime.fromisoformat(pool["attempted_at"])
    if pool.get("session") != latest_completed_session_date(now):
        return elapsed >= timedelta(minutes=10)
    return pool.get("reason") in {"provider_error", "rates_unavailable", "rate_limit", "collecting",
                                  "universe_unavailable"} and elapsed >= timedelta(hours=1)


def refresh(db, root, now, symbols=None, *, include_pool=True):
    start = time.monotonic()

    def clock():
        return now + timedelta(seconds=time.monotonic() - start)

    curve, metrics = macro.collect(now, root / "feeds")
    publish(db, clock(), metrics, curve=curve)
    path = os.getenv("RADAR_SPY_FILE")
    try:
        exposures = spy.collect(clock(), curve, Path(path) if path else None, os.getenv("RADAR_SPY_TIMEZONE"))
    except spy.MissingCredentials:
        exposures = {k:missing("missing_credentials") for k in ("gex", "flip")}
    except FEED_ERRORS as exc:
        log.warning("No verified SPY chain (%s)", type(exc).__name__)
        reason = "incomplete_chain" if isinstance(exc, ValueError) else "source_error"
        if getattr(exc, "code", None) in (401,403):
            reason = "entitlement_denied"
        exposures = {k:missing(reason) for k in ("gex", "flip")}
    publish(db, clock(), exposures)
    if include_pool:
        pool_time = clock()
        try:
            equities.collect(db, pool_time, curve, symbols)
        except FEED_ERRORS as exc:
            log.warning("Pool unavailable (%s)", type(exc).__name__)
            pool = equities.summary(db, pool_time, symbols)
            pool.update(reason="provider_error",attempted_at=pool_time.isoformat())
        else:
            pool = equities.summary(db, pool_time, symbols)
        equity_update(db, clock(), pool)


def run(root, symbols, interval, once=False, macro_only=False):
    while True:
        with writer(root) as db:
            now = datetime.now(timezone.utc)
            previous = read(root).get("pool", {})
            due = not macro_only and (once or pool_due(previous, now))
            refresh(db, root, now, symbols, include_pool=due)
            log.info("Published observations in %s", root)
        if once:
            return
        time.sleep(interval)


def ingest(root, path, symbols):
    with writer(root) as db:
        now = datetime.now(timezone.utc)
        count = equities.import_csv(db, path, now)
        equity_update(db, now, equities.summary(db, now, symbols))
        return count

