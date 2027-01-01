"""Single-writer collection and import. No HTTP request can initiate a collection."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
import logging
import os
from pathlib import Path
import time
from threading import Event, Thread
import sqlite3
from xml.etree.ElementTree import ParseError

from . import backfill, equities, macro, recovery, monitor, quality, reconcile
from .application import dashboard, equity_update, missing
from .core.market_sessions import NY_TZ, is_completed_baseline_fresh, latest_completed_session_date, is_nyse_trading_day, session_close, to_ny_time
from .core.rates import RateCurve
from .core.study import collection_window, eligible_sample
from .data import spy
from .data.http import alpaca_headers
from .data.store import capture_spot, capture_study, collector_lifetime, publish, read, writer
from .equities.reference import SERIES
from .macro import calendar_sync, release_calendar
from .macro.catalog import RELEASE_KEYS
from .macro.observations import write_state

log = logging.getLogger(__name__)
FEED_ERRORS = (OSError, ValueError, KeyError, TypeError, OverflowError, AttributeError, HTTPException, ParseError)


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


def snapshot_signature(path):
    try:
        stat = Path(path).stat()
    except OSError:
        return (path, None, None)
    return (path, stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size)


def spy_due(schedule, now, previous, path):
    if path:
        return snapshot_signature(path) != schedule.snapshot_signature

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


def refresh(db, root, now, symbols=None, *, include_pool=True, schedule=None, previous=None, stop=None):
    start = time.monotonic()

    def clock():
        return now + timedelta(seconds=time.monotonic() - start)

    previous = previous or {}
    if schedule is None and not previous:
        curve, metrics = macro.collect(now, root / "feeds", calendar_root=root)
    else:
        curve, metrics = macro.collect(now, root / "feeds", schedule=schedule, previous=previous, calendar_root=root)
    if stop is not None and stop.is_set():
        return
    metrics, held = quality.screen(db, now, metrics, previous)
    if held.intersection({"rate10", "spread"}):
        curve = RateCurve(asof="", is_fallback=True, is_frozen=True)
        if schedule is not None:
            schedule.curve = curve
    if schedule is not None and schedule.cboe_closes and held.intersection({"vix", "vix3m"}):
        for key in held:
            schedule.cboe_closes.pop(key.upper(), None)
        write_state(root / "feeds" / "cboe-closes.json", schedule.cboe_closes)
    if RELEASE_KEYS.intersection(metrics):
        with release_calendar.publication_lock(root):
            try:
                active = release_calendar.load_for(root)
            except (OSError, ValueError, sqlite3.Error):
                active = None
            published = clock()
            # A sync can finish while the collection is downloading a release.
            metrics = {key: item for key, item in metrics.items()
                       if key not in RELEASE_KEYS or item.get("status") != "fresh"
                       or (active is not None and active.reading_current(key, item, published))}
            if metrics:
                publish(db, published, metrics, curve=curve)
    elif metrics:
        publish(db, clock(), metrics, curve=curve)
    success = any(item.get("status") == "fresh" and item.get("value") is not None for item in metrics.values())
    path = os.getenv("RADAR_SPY_FILE")
    signature = snapshot_signature(path) if path else None
    due = schedule is None or (
        signature != schedule.snapshot_signature if path
        else spy_due(schedule, clock(), previous.get("gex", {}), None))
    if due:
        exposures = collect_spy(db, clock, curve, path, stop=stop)
        if stop is not None and stop.is_set():
            return
        publish(db, clock(), exposures)
        success |= exposures.get("gex", {}).get("status") == "fresh"
        if path and schedule is not None and exposures.get("gex", {}).get("status") == "fresh":
            schedule.snapshot_signature = signature
    if include_pool and (stop is None or not stop.is_set()):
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
        success |= pool.get("breadth") is not None or pool.get("ivr") is not None
    return success


def collect_spy(db, clock, curve, path, *, stop=None):
    def record_spot(item):
        if stop is None or not stop.is_set():
            capture_spot(db, clock(), item)

    try:
        exposures = spy.collect(clock(), curve, Path(path) if path else None, os.getenv("RADAR_SPY_TIMEZONE"),
                                on_spot=record_spot,
                                historical_rates=lambda stamp: macro.markets.rates(stamp, prior_day=True)[0])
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
    if any(previous.get("metrics", {}).get(key, {}).get("reason") == "quality_review"
           for key in ("rate10", "spread")):
        return RateCurve(asof="", is_fallback=True, is_frozen=True)
    if tenors and is_completed_baseline_fresh(asof, now):
        return RateCurve({float(key): value for key, value in tenors.items()}, asof=asof, is_frozen=True)
    return RateCurve(asof="", is_fallback=True, is_frozen=True)


def _sync_calendar(root, now):
    try:
        result = calendar_sync.sync(root, now)
        if result is not None:
            log.info("Release calendar %s: %s", result["version"],
                     {key: item["status"] for key, item in result["results"].items()})
    except (OSError, ValueError, sqlite3.Error):
        log.exception("Release calendar sync failed")


def _research_loop(root, stop):
    attempt = None
    while not stop.is_set():
        now = datetime.now(timezone.utc)
        due, _ = research_timing(now, attempt)
        if due > now:
            stop.wait(min(30, (due - now).total_seconds()))
            continue
        accepted = False
        try:
            curve = restore_curve(read(root), now)
            # Research commits only observations. SQLite serializes its short
            # writes independently of the regular collector's network I/O.
            with closing(sqlite3.connect(root / "radar.sqlite3")) as db:
                db.execute("PRAGMA synchronous=FULL")
                exposures = collect_spy(db, lambda: datetime.now(timezone.utc), curve, None, stop=stop)
                if stop.is_set():
                    return
                published = datetime.now(timezone.utc)
                sample = exposures.get("gex", {})
                capture_study(db, published, sample)
                accepted = eligible_sample(sample, published)
        except (OSError, sqlite3.Error):
            log.exception("Cannot record SPY research sample")
        attempt = now, accepted
        log.info("SPY research sample %s", "eligible" if accepted else "unavailable or ineligible")


@contextmanager
def _research_lifetime(root, enabled, stop=None):
    if stop is None:
        stop = Event()
    try:
        if enabled:
            Thread(target=_research_loop, args=(root, stop), daemon=True).start()
        yield
    finally:
        stop.set()


def run(root, symbols, interval, once=False, macro_only=False, *, recover_history=False, stop=None):
    if stop is None:
        stop = Event()
    schedule = None if once else macro.FeedSchedule()
    study_enabled = not once and research_enabled()
    regular_due = datetime.now(timezone.utc)
    last_calendar_day = None
    last_audit = None
    calendar_job = None
    recovery_due = regular_due
    recovery_job = None
    wake_at = regular_due
    with collector_lifetime(root) as record, _research_lifetime(root, study_enabled, stop), ExitStack() as cleanup:
        recovery_worker = None
        if recover_history and not once:
            recovery_worker = cleanup.enter_context(ThreadPoolExecutor(max_workers=1))
        cleanup.callback(stop.set)
        while not stop.is_set():
            now = datetime.now(timezone.utc)
            if now < wake_at and not (recovery_job and recovery_job.done()):
                stop.wait(min(30, (wake_at - now).total_seconds()))
                continue
            if now - wake_at > timedelta(minutes=5):
                log.info("Schedule resumed after a delay, checking missed feeds")
                regular_due = recovery_due = now
                schedule = macro.FeedSchedule()
            success = False
            record(now)
            local = to_ny_time(now)
            if (schedule is not None and local.hour >= 6 and local.date() != last_calendar_day
                    and (calendar_job is None or not calendar_job.is_alive())):
                last_calendar_day = local.date()
                calendar_job = Thread(target=_sync_calendar, args=(root, now), daemon=True)
                calendar_job.start()
            with ExitStack() as cycle:
                try:
                    db = cycle.enter_context(writer(root))
                except BlockingIOError:
                    if once:
                        raise
                    log.info("Writer busy, retrying in 10 seconds")
                    stop.wait(10)
                    continue
                previous = read(root)
                if schedule is not None and schedule.curve is None:
                    schedule.curve = restore_curve(previous, now)
                _, reserve_end = research_timing(now, None) if study_enabled else (None, None)
                if reserve_end is None and not stop.is_set():
                    if recovery_job is not None and recovery_job.done():
                        try:
                            prepared = recovery_job.result()
                            if prepared is not None:
                                asof, start, end, sessions, rows = prepared
                                _, inserted = backfill.apply(root, db, asof, start, sessions, rows, symbols,
                                                             missing_only=True)
                                last_audit = None
                                log.info("History recovery %s to %s: %d rows added", start, end, inserted)
                        except Exception:
                            log.exception("History recovery failed; will retry")
                            recovery_due = now + timedelta(hours=1)
                        recovery_job = None
                    if not once:
                        promoted = reconcile.promote(db, now)
                        if promoted:
                            previous["metrics"].update(promoted)
                            success = True
                            log.info("Published recovered closes: %s", ", ".join(sorted(promoted)))
                    if recovery_worker is not None and recovery_job is None and now >= recovery_due:
                        log.info("Preparing history recovery in %s", root)
                        recovery_job = recovery_worker.submit(recovery.prepare, root, now, stop)
                        recovery_due = now + timedelta(days=1)
                if now >= regular_due and reserve_end is None and not stop.is_set():
                    due = not macro_only and (once or (
                        macro.daily_window("pool", now) and pool_due(previous.get("pool", {}), now)
                    ))
                    success = refresh(db, root, now, symbols, include_pool=due, schedule=schedule,
                                      previous=previous.get("metrics", {}), stop=stop) or success
                    if stop.is_set():
                        break
                    if not once:
                        checks = reconcile.recheck(db, datetime.now(timezone.utc))
                        if checks:
                            log.info("Delayed close verification: %s", checks)
                            if checks.get("rate10") == "conflict" or checks.get("spread") == "conflict":
                                schedule.curve = RateCurve(asof="", is_fallback=True, is_frozen=True)
                    log.info("Checked scheduled feeds in %s", root)
                    regular_due = datetime.now(timezone.utc) + timedelta(seconds=interval)
            if not once and local.date() != last_audit:
                try:
                    write_state(root / "history-audit.json", monitor.audit(root, now))
                    last_audit = local.date()
                except (OSError, ValueError, sqlite3.Error):
                    log.exception("History audit failed")
            completed = datetime.now(timezone.utc)
            if once:
                record(now, completed, success=success)
                return
            try:
                monitor.notify(root, completed, monitor.data_health(root, completed, dashboard(root, completed)))
            except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
                log.exception("Could not update local alerts")
            _, reserve_end = research_timing(completed, None) if study_enabled else (None, None)
            next_run = max(regular_due, reserve_end) if reserve_end else regular_due
            delay = max(0, (next_run - completed).total_seconds())
            record(now, completed, delay, success=success)
            wake_at = next_run
            stop.wait(min(delay, 30))
        log.info("Collector stopped")


def ingest(root, path, symbols):
    with writer(root) as db:
        now = datetime.now(timezone.utc)
        count = equities.import_csv(db, path, now)
        equity_update(db, now, equities.imported_summary(db, now, symbols))
        return count
