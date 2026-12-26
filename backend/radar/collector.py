"""Single-writer collection and import. No HTTP request can initiate a collection."""
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
import logging
import os
from pathlib import Path
import time

from . import equities, macro
from .application import equity_update, missing
from .core.market_sessions import latest_completed_session_date, is_nyse_trading_day, to_ny_time
from .data import spy
from .data.store import capture_spot, collector_lifetime, publish, read, writer
from .equities.reference import SERIES

log = logging.getLogger(__name__)
FEED_ERRORS = (OSError, ValueError, KeyError, TypeError, OverflowError, AttributeError, HTTPException)


def pool_due(pool, now):
    if pool.get("iv_series") != SERIES and (pool.get("max_days") or pool.get("eligible")):
        return True
    if not pool.get("attempted_at"):
        return True
    elapsed = now - datetime.fromisoformat(pool["attempted_at"])
    if pool.get("session") != latest_completed_session_date(now):
        return elapsed >= timedelta(minutes=10)
    if pool.get("reason") == "missing_credentials" and pool.get("breadth_count", 0) < pool.get("total", 0):
        local = to_ny_time(now)
        opening = local.replace(hour=9, minute=30, second=0, microsecond=0)
        return (is_nyse_trading_day(local.date()) and local.date().isoformat() > pool["session"]
                and datetime.fromisoformat(pool["attempted_at"]) < opening <= local)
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
        exposures = spy.collect(clock(), curve, Path(path) if path else None, os.getenv("RADAR_SPY_TIMEZONE"),
                                on_spot=lambda item: capture_spot(db, clock(), item))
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
    with collector_lifetime(root) as record:
        while True:
            now = datetime.now(timezone.utc)
            record(now)
            with writer(root) as db:
                previous = read(root).get("pool", {})
                due = not macro_only and (once or pool_due(previous, now))
                refresh(db, root, now, symbols, include_pool=due)
                log.info("Published observations in %s", root)
            record(now, datetime.now(timezone.utc), None if once else interval)
            if once:
                return
            time.sleep(interval)


def ingest(root, path, symbols):
    with writer(root) as db:
        now = datetime.now(timezone.utc)
        count = equities.import_csv(db, path, now)
        equity_update(db, now, equities.summary(db, now, symbols))
        return count

