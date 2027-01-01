"""Independent stock-pool collection. Summary reads never initiate network work."""
from datetime import date, datetime, timedelta
from http.client import HTTPException
from statistics import median
from urllib.error import HTTPError
import json
import logging
import sqlite3
import time

from radar.core.market_sessions import NY_TZ, session_close, latest_completed_session_date, is_completed_baseline_fresh
from radar.core.rates import RateCurve
from radar.data import daily
from radar.data.http import alpaca_headers
from . import providers, store
from .reference import canonical, solve_reference, rank, REQUIRED, WINDOW

__all__ = ["collect", "summary", "import_csv"]
logger = logging.getLogger(__name__)
_FEED_ERRORS = (HTTPException, OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError)


def _name(symbols):
    return "S&P 500" if symbols is None else "Custom"


def _normalize(symbols):
    result = sorted({canonical(s) for s in symbols})
    if not 1 <= len(result) <= 1000:
        raise ValueError("expected 1 to 1000 distinct equity symbols")
    return result


def _stop(exc):
    if isinstance(exc, HTTPError) and exc.code in (401, 403, 429):
        return "rate_limit" if exc.code == 429 else "entitlement_denied"
    return None


def _transient(exc):
    if isinstance(exc, HTTPError):
        return exc.code >= 500 or exc.code == 408
    return isinstance(exc, (OSError, HTTPException))


class _PublicOutage(OSError):
    """Consecutive transport failures after the HTTP layer exhausted retries."""


def _breadth(db, symbols, day, headers):
    failures = 0
    retry = False
    dates = providers.trading_dates(day)
    if headers:
        adjusted = providers.bars(symbols, day, headers, "split")
    for symbol in symbols:
        try:
            if headers:
                prices = [adjusted[symbol][d][0] for d in dates]
                source = "Alpaca SIP split"
            else:
                providers.pace()
                ascending, source = daily.closes(symbol, dates[::-1])
                prices = ascending[::-1]
            failures = 0
            store.save_breadth(db, symbol, day, prices, source)
        except _FEED_ERRORS as exc:
            if _stop(exc):
                raise
            failed = _transient(exc)
            retry |= failed
            failures = failures + 1 if failed else 0
            if not headers and failures >= 3:
                raise _PublicOutage() from exc
            logger.info("No aligned 50-day history for %s (%s)", symbol, type(exc).__name__)
    return retry


def _samples(db, symbols, day, clock, rates, headers):
    raw = providers.bars(symbols, day, headers, "raw")
    cash = providers.dividends(symbols, day, headers)
    retry = False
    for symbol in symbols:
        try:
            providers.pace()
            rows = providers.calls(symbol, day, clock, rates, raw[symbol], cash[symbol], headers)
            sample = solve_reference(rows, clock())
        except _FEED_ERRORS as exc:
            if _stop(exc):
                raise
            retry |= _transient(exc)
            logger.info("No aligned IV evidence for %s (%s)", symbol, type(exc).__name__)
            continue
        with db:
            store.save_iv(db, sample)
    return retry


def collect(db: sqlite3.Connection, now: datetime, rates: RateCurve,
            symbols: list[str] | None = None) -> None:
    """Checkpoint each completed security. Caller holds the writer lock."""
    start = time.monotonic()

    def clock():
        return now + timedelta(seconds=time.monotonic() - start)

    store.initialize(db)
    day = date.fromisoformat(latest_completed_session_date(now))
    name = _name(symbols)
    previous = store.current_members(db, name, day)
    if symbols is None:
        pool = json.loads(previous["members"]) if previous else providers.members()
    else:
        pool = _normalize(symbols)
    headers = alpaca_headers()
    reason = None if headers else "missing_credentials"
    store.pool_record(db, name, day, pool, now, "collecting")
    done = store.completed(db, "breadth", day)
    known = store.completed(db, "iv", day)
    # Finish daily bars before requesting OPRA, which can have a different entitlement.
    for kind, completed in (("prices", done), ("calls", known)):
        pending = [s for s in pool if s not in completed]
        if kind == "calls" and (not headers or not pending):
            break
        if kind == "calls" and (not rates or rates.is_fallback):
            reason = "rates_unavailable"
            break
        # Public prices are requested individually. Only Alpaca uses batches.
        batch_size = 50 if headers else max(1, len(pending))
        for offset in range(0, len(pending), batch_size):
            batch = pending[offset:offset+batch_size]
            try:
                if kind == "prices":
                    retry = _breadth(db, batch, day, headers)
                else:
                    retry = _samples(db, batch, day, clock, rates, headers)
                if retry:
                    reason = "provider_error"
            except _FEED_ERRORS as exc:
                reason = _stop(exc) or "provider_error"
                logger.warning("Equity batch failed (%s)", type(exc).__name__)
                if _stop(exc) or isinstance(exc, _PublicOutage):
                    store.pool_record(db, name, day, pool, clock(), reason)
                    return
    store.pool_record(db, name, day, pool, clock(), reason)


def historical_summary(db, session, name):
    """Reconstruct a close only from the membership recorded for that session."""
    record = store.current_members(db, name, session)
    if record is None:
        return None
    day = date.fromisoformat(session)
    asof = datetime.combine(day, session_close(day, "cash_regular"), NY_TZ) + timedelta(minutes=15)
    symbols = json.loads(record["members"]) if name == "Custom" else None
    return summary(db, asof, symbols)


def import_csv(db, path, now):
    return store.import_csv(db, path, now, reconcile=reconcile_ivr)


def imported_summary(db, now, symbols):
    if symbols is None:
        return summary(db, now)
    day = latest_completed_session_date(now)
    record = store.current_members(db, "Custom", day)
    if record is not None:
        return summary(db, now, json.loads(record["members"]))
    pool = _normalize(symbols)
    result = summary(db, now, pool)
    if result["ivr"] is not None or result["breadth"] is not None:
        store.pool_record(db, "Custom", day, pool, None, None)
        result = summary(db, now, pool)
    return result


def reconcile_ivr(db, *, start="0001-01-01", through="9999-12-31"):
    """Recheck stored ranks whose rolling window includes disputed IV evidence."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='metric_eod'").fetchone():
        return
    conflicts = db.execute("""SELECT symbol, session FROM equity_iv
        WHERE series=? AND conflict IS NOT NULL AND session<=?""", (store.SERIES, through)).fetchall()
    affected = set()
    for symbol, first in conflicts:
        # After WINDOW newer valid samples the disputed value cannot affect rank.
        end = db.execute("""SELECT session FROM equity_iv WHERE symbol=? AND series=?
            AND session>? AND conflict IS NULL ORDER BY session LIMIT 1 OFFSET ?""",
            (symbol, store.SERIES, first, WINDOW - 1)).fetchone()
        for day, name in db.execute("""SELECT session, source FROM metric_eod
                WHERE metric='ivr' AND session BETWEEN ? AND ? AND session<?""",
                (max(first, start), through, end[0] if end else "9999-12-31")):
            record = store.current_members(db, name, day)
            if record is None or symbol in json.loads(record["members"]):
                affected.add((day, name))
    for day, name in affected:
        pool = historical_summary(db, day, name)
        if pool is None or pool["ivr"] is None:
            db.execute("DELETE FROM metric_eod WHERE metric='ivr' AND session=?", (day,))
        else:
            db.execute("UPDATE metric_eod SET value=? WHERE metric='ivr' AND session=?", (pool["ivr"], day))


def summary(db: sqlite3.Connection, now: datetime, symbols: list[str] | None = None) -> dict:
    """Only eligible observations for one completed session enter the median."""
    day = latest_completed_session_date(now)
    name = _name(symbols)
    record = store.current_members(db, name, day)
    pool = (_normalize(symbols) if symbols is not None else
            json.loads(record["members"]) if record else [])
    total = len(pool)
    result = dict(name=name, total=total, eligible=0, breadth_count=0, max_days=0,
                  required_days=REQUIRED, session=day, ivr=None, breadth=None,
                  reason="universe_unavailable" if not pool else "insufficient_history",
                  attempted_at=None, version=None, breadth_source=None)
    if record and json.loads(record["members"]) == pool:
        result.update(attempted_at=record["attempted_at"], version=record["version"],
                      reason=record["reason"] or "insufficient_history", collection_reason=record["reason"])
    if not pool or not db.execute("SELECT 1 FROM sqlite_master WHERE name='equity_iv'").fetchone():
        return result
    if not is_completed_baseline_fresh(day, now):
        result["reason"] = "stale"
        return result
    ranks = []
    for symbol in pool:
        rows = db.execute("""SELECT session,iv FROM equity_iv
            WHERE symbol=? AND series=? AND session<=? AND conflict IS NULL
            ORDER BY session DESC LIMIT ?""", (symbol, store.SERIES, day, WINDOW)).fetchall()
        result["max_days"] = max(result["max_days"], len(rows))
        if rows and rows[0][0] == day:
            value = rank([r[1] for r in reversed(rows)])
            if value is not None and 0 <= value <= 1:
                ranks.append(value)
    members = set(pool)
    bars = [(r[1], r[2]) for r in db.execute(
        "SELECT symbol,above,source FROM equity_breadth WHERE session=?", (day,)) if r[0] in members]
    result.update(eligible=len(ranks), breadth_count=len(bars),
                  breadth_source=", ".join(sorted({source for _, source in bars})) or None)
    if len(ranks)*5 >= total*4:
        result.update(ivr=round(median(ranks)*100, 1), reason=None)
    elif ranks:
        result["reason"] = "insufficient_coverage"
    if len(bars)*5 >= total*4:
        result["breadth"] = round(sum(above for above, _ in bars)*100/len(bars), 2)
    return result

