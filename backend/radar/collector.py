"""Single-writer collection and import. No HTTP request can initiate a collection."""
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
import logging
import os
from pathlib import Path
import time

from . import equities, macro
from .application import equity_update, missing
from .core.market_sessions import NY_TZ, is_completed_baseline_fresh, latest_completed_session_date, is_nyse_trading_day, session_close, to_ny_time
from .core.rates import RateCurve
from .core.study import collection_window, eligible_sample
from .data import spy
from .data.http import alpaca_headers
from .data.store import capture_spot, capture_study, collector_lifetime, publish, read, writer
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
    reason = pool.get("collection_reason") or pool.get("reason")
    if reason == "missing_credentials" and pool.get("breadth_count", 0) < pool.get("total", 0):
        local = to_ny_time(now)
        opening = local.replace(hour=9, minute=30, second=0, microsecond=0)
        return (is_nyse_trading_day(local.date()) and local.date().isoformat() > pool["session"]
                and datetime.fromisoformat(pool["attempted_at"]) < opening <= local)
    return reason in {"provider_error", "rates_unavailable", "rate_limit", "collecting",
                                  "universe_unavailable"} and elapsed >= timedelta(hours=1)


def spy_due(schedule, now, previous, path):
    if path:
        try:
            stat = Path(path).stat()
            signature = (path, stat.st_mtime_ns, stat.st_size)
        except OSError:
            signature = (path, None, None)
        if signature == schedule.snapshot_signature:
            return False
        schedule.snapshot_signature = signature
        return True

    intraday, close_ready = macro.market_window(now)
    if intraday:
        return True
    selected = os.getenv("RADAR_SPY_SOURCE", "auto")
    if selected == "opra" or (selected == "auto" and alpaca_headers()):
        return False
    fetched = previous.get("fetched_at")
    session = latest_completed_session_date(now)
    day = date.fromisoformat(session)
    close = datetime.combine(day, session_close(day, "cash_regular"), NY_TZ)
    current = (
        previous.get("source") == "Nasdaq public delayed"
        and previous.get("status") == "fresh"
        and previous.get("value") is not None
        and previous.get("source_asof") == session
        and previous.get("source_date_conflict") is False
        and previous.get("valuation_at") == close.isoformat()
        and fetched is not None
        and latest_completed_session_date(datetime.fromisoformat(fetched)) == session
    )
    return close_ready and schedule.daily_due("spy", now, current)


def refresh(db, root, now, symbols=None, *, include_pool=True, schedule=None, previous=None):
    start = time.monotonic()

    def clock():
        return now + timedelta(seconds=time.monotonic() - start)

    previous = previous or {}
    if schedule is None and not previous:
        curve, metrics = macro.collect(now, root / "feeds")
    else:
        curve, metrics = macro.collect(now, root / "feeds", schedule=schedule, previous=previous)
    if metrics:
        publish(db, clock(), metrics, curve=curve)
    path = os.getenv("RADAR_SPY_FILE")
    if schedule is None or spy_due(schedule, clock(), previous.get("gex", {}), path):
        exposures = collect_spy(db, clock, curve, path)
        publish(db, clock(), exposures)
    if include_pool:
        pool_time = clock()
        try:
            equities.collect(db, pool_time, curve, symbols)
        except FEED_ERRORS as exc:
            log.warning("Pool unavailable (%s)", type(exc).__name__)
            pool = equities.summary(db, pool_time, symbols)
            pool.update(reason="provider_error", collection_reason="provider_error", attempted_at=clock().isoformat())
        else:
            pool = equities.summary(db, pool_time, symbols)
        equity_update(db, clock(), pool)


def collect_spy(db, clock, curve, path):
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
    return exposures


def research_enabled():
    return (not os.getenv("RADAR_SPY_FILE") and os.getenv("RADAR_SPY_SOURCE", "auto") in {"auto", "opra"}
            and bool(alpaca_headers()))


def research_timing(now, attempt):
    """Return the next research attempt and the end of any reserved interval."""
    day = to_ny_time(now).date()
    window = collection_window(day)
    reserve_end = None
    if window:
        start, end = window
        if start - timedelta(minutes=15) <= now < end:
            reserve_end = end
        if now < end:
            due = start
            if attempt is not None and to_ny_time(attempt[0]).date() == day:
                due = end if attempt[1] else attempt[0] + timedelta(minutes=3)
            if due < end:
                return due, reserve_end
    while True:
        day += timedelta(days=1)
        window = collection_window(day)
        if window:
            return window[0], reserve_end


def restore_curve(previous, now):
    asof = previous.get("rate_asof")
    tenors = previous.get("rate_tenors")
    if tenors and is_completed_baseline_fresh(asof, now):
        return RateCurve({float(key): value for key, value in tenors.items()}, asof=asof, is_frozen=True)
    return RateCurve(asof="", is_fallback=True, is_frozen=True)


def run(root, symbols, interval, once=False, macro_only=False):
    schedule = None if once else macro.FeedSchedule()
    study_enabled = not once and research_enabled()
    regular_due = datetime.now(timezone.utc)
    with collector_lifetime(root) as record:
        while True:
            now = datetime.now(timezone.utc)
            record(now)
            with writer(root) as db:
                previous = read(root)
                if schedule is not None and schedule.curve is None:
                    schedule.curve = restore_curve(previous, now)
                research_due, reserve_end = research_timing(now, schedule.research_attempt) if study_enabled else (None, None)
                if research_due is not None and now >= research_due:
                    exposures = collect_spy(db, lambda: datetime.now(timezone.utc), schedule.curve, None)
                    published = datetime.now(timezone.utc)
                    sample = exposures.get("gex", {})
                    capture_study(db, published, sample)
                    accepted = eligible_sample(sample, published)
                    schedule.research_attempt = (now, accepted)
                    log.info("SPY research sample %s", "eligible" if accepted else "unavailable or ineligible")
                if now >= regular_due and reserve_end is None:
                    due = not macro_only and (once or (
                        macro.daily_window("pool", now) and pool_due(previous.get("pool", {}), now)
                    ))
                    refresh(db, root, now, symbols, include_pool=due, schedule=schedule,
                            previous=previous.get("metrics", {}))
                    log.info("Checked scheduled feeds in %s", root)
                    regular_due = datetime.now(timezone.utc) + timedelta(seconds=interval)
            completed = datetime.now(timezone.utc)
            if once:
                record(now, completed)
                return
            research_due, reserve_end = research_timing(completed, schedule.research_attempt) if study_enabled else (None, None)
            next_run = max(regular_due, reserve_end) if reserve_end else regular_due
            if research_due is not None:
                next_run = min(next_run, research_due.astimezone(timezone.utc))
            delay = max(0, (next_run - completed).total_seconds())
            record(now, completed, delay)
            time.sleep(delay)


def ingest(root, path, symbols):
    with writer(root) as db:
        now = datetime.now(timezone.utc)
        count = equities.import_csv(db, path, now)
        equity_update(db, now, equities.summary(db, now, symbols))
        return count

