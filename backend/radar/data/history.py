"""Dated metric history, separate from the latest publication and the SPY study."""
from contextlib import closing
from datetime import date, datetime, timedelta
import json
import math
import sqlite3

from radar.core.market_sessions import (
    is_nyse_trading_day, latest_completed_session_date, session_close, to_ny_time,
)
from radar.core.rates import precedes_valuation
from radar.macro import release_calendar
from radar.macro.catalog import DAILY_KEYS, MONTHLY_KEYS, NEW_KEYS, RELEASE_KEYS, WEEKLY_KEYS

KEYS = "rate10 spread vix vix3m ratio pc skew vvix hv20 vrp ivr hy tips move breadth gex flip".split() + list(NEW_KEYS)
_CREATE = """CREATE TABLE IF NOT EXISTS metric_eod(
    metric TEXT NOT NULL, session TEXT NOT NULL, value REAL NOT NULL,
    source TEXT NOT NULL, quality TEXT NOT NULL, rate_asof TEXT,
    PRIMARY KEY(metric, session))"""
_CREATE_MONTHLY = """CREATE TABLE IF NOT EXISTS metric_monthly(
    metric TEXT NOT NULL, session TEXT NOT NULL, value REAL NOT NULL,
    source TEXT NOT NULL, quality TEXT NOT NULL, reference_period TEXT NOT NULL,
    PRIMARY KEY(metric, reference_period))"""


def save(db, rows, *, missing_only=False):
    """Prefer observed closes to estimates. An absent reading never deletes history."""
    db.execute(_CREATE)
    if not _has_rate_asof(db):
        db.execute("ALTER TABLE metric_eod ADD COLUMN rate_asof TEXT")
    dated, monthly = [], []
    for row in rows:
        if len(row) == 6 and row[0] in MONTHLY_KEYS:
            monthly.append(row)
        else:
            dated.append(row if len(row) == 6 else (*row, None))
    dated_conflict = "DO NOTHING" if missing_only else """DO UPDATE SET value=excluded.value,
            source=excluded.source, quality=excluded.quality, rate_asof=excluded.rate_asof
        WHERE metric_eod.quality = excluded.quality
           OR excluded.quality IN ('close', 'release')
           OR (metric_eod.quality = 'estimated_limited' AND excluded.quality = 'estimated')"""
    db.executemany(f"""INSERT INTO metric_eod(metric, session, value, source, quality, rate_asof)
        VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(metric, session) {dated_conflict}""", dated)
    if monthly:
        db.execute(_CREATE_MONTHLY)
        # Recovery validates the incoming release date against the active calendar.
        # A revised row on a superseded date is invisible to readers and counts as missing.
        replace = ("metric_monthly.quality = 'revised' AND metric_monthly.session <> excluded.session"
                   if missing_only else "metric_monthly.quality = 'revised' OR excluded.quality IN ('close', 'release')")
        monthly_conflict = f"""DO UPDATE SET session=excluded.session,
                value=excluded.value, source=excluded.source, quality=excluded.quality
            WHERE {replace}"""
        db.executemany(f"""INSERT INTO metric_monthly VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(metric, reference_period) {monthly_conflict}""", monthly)


def publication_rows(now, metrics):
    end = latest_completed_session_date(now)
    today = to_ny_time(now).date().isoformat()
    for key, item in metrics.items():
        value, source = item.get("value"), item.get("source")
        if (key not in KEYS or item.get("status") != "fresh" or not source
                or isinstance(value, bool) or not isinstance(value, (float, int))
                or not math.isfinite(value)):
            continue
        day = item.get("observed_at")
        quality = "close"
        if key in RELEASE_KEYS:
            # Using the publication date prevents history from appearing before release.
            try:
                session = date.fromisoformat(day)
            except (TypeError, ValueError):
                continue
            if session.isoformat() == day and day <= today:
                if key in WEEKLY_KEYS:
                    reference = item.get("reference_period")
                    if not isinstance(reference, str) or reference >= day:
                        continue
                    quality = "release"
                if day < today:
                    quality = "revised"
                row = (key, day, value, source, quality)
                reference = item.get("reference_period")
                if key in MONTHLY_KEYS and reference:
                    yield (*row, reference)
                else:
                    yield row
            continue
        if key in ("gex", "flip"):
            try:
                stamp = datetime.fromisoformat(item.get("valuation_at") or day)
                if stamp.tzinfo is None or stamp > now:
                    continue
                if "rate_asof" in item and not precedes_valuation(item["rate_asof"], stamp):
                    continue
                local = to_ny_time(stamp)
                day = local.date().isoformat()
                if local.time() != session_close(local.date(), "cash_regular"):
                    continue
            except (ValueError, TypeError):
                continue
            if item.get("quality") == "estimated":
                if item.get("source_asof") != day or item.get("source_date_conflict") is not False:
                    continue
                quality = "estimated_limited" if item.get("coverage_limited") else "estimated"
            elif item.get("quote_time_unknown") or item.get("coverage_limited") is not False:
                continue
        if key in ("vrp", "move") and item.get("eod") is not True:
            continue
        try:
            session = date.fromisoformat(day)
        except (ValueError, TypeError):
            continue
        if session.isoformat() == day and day <= end and is_nyse_trading_day(session):
            row = (key, day, value, source, quality)
            if key in ("gex", "flip") and "rate_asof" in item:
                yield (*row, item["rate_asof"])
            else:
                yield row


def window(now, days, *, releases=False):
    if releases:
        end = to_ny_time(now).date()
        start = end - timedelta(days=days - 1)
        sessions = [(start + timedelta(days=i)).isoformat() for i in range(days)]
        return start.isoformat(), end.isoformat(), sessions
    end = date.fromisoformat(latest_completed_session_date(now))
    start = end - timedelta(days=days - 1)
    dates = (start + timedelta(days=i) for i in range(days))
    sessions = [day.isoformat() for day in dates if is_nyse_trading_day(day)]
    return start.isoformat(), end.isoformat(), sessions


def dashboard_closes(db, now, metrics):
    """Return recent, completed closes for V2 daily metrics missing a publication."""
    missing = sorted(key for key in DAILY_KEYS if metrics.get(key, {}).get("value") is None)
    if not missing or not db.execute("SELECT 1 FROM sqlite_master WHERE name='metric_eod'").fetchone():
        return {}
    start, end, sessions = window(now, 30)
    sessions = set(sessions)
    placeholders = ", ".join("?" for _ in missing)
    rows = db.execute(f"""SELECT metric, session, value, source FROM metric_eod
                          WHERE metric IN ({placeholders}) AND quality='close'
                            AND session BETWEEN ? AND ? ORDER BY session DESC""", (*missing, start, end))
    result = {}
    for key, day, value, source in rows:
        if key not in result and day in sessions and isinstance(value, (int, float)) and math.isfinite(value) and source:
            result[key] = dict(value=value, source=source, observed_at=day, status="stale",
                               reason="history_close", regime=None)
    return result


def monthly_dates(calendar, key, now):
    if calendar is None:
        return {}
    return {entry.period.isoformat(): entry.release_date
            for entry in calendar.event_for(key).releases if entry.release_at <= now}


def monthly_rows(db, metric, start, end, dates):
    """Read one observation per active reference period, including compatible legacy rows."""
    periods_by_day = {}
    for period, day in dates.items():
        if start <= day <= end:
            periods_by_day.setdefault(day, []).append(period)
    if not periods_by_day:
        return []

    by_period = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='metric_eod'").fetchone():
        for day, value, source, quality in db.execute("""
            SELECT session, value, source, quality FROM metric_eod
            WHERE metric=? AND session BETWEEN ? AND ?
            """, (metric, start, end)):
            periods = periods_by_day.get(day, [])
            if len(periods) == 1:
                by_period[periods[0]] = dict(session=day, value=value, source=source, quality=quality)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='metric_monthly'").fetchone():
        for day, value, source, quality, period in db.execute("""
            SELECT session, value, source, quality, reference_period FROM metric_monthly
            WHERE metric=? AND session BETWEEN ? AND ?
            """, (metric, start, end)):
            if dates.get(period) != day:
                continue
            legacy = by_period.get(period)
            if legacy is None or legacy["quality"] == "revised" or quality in ("close", "release"):
                by_period[period] = dict(session=day, value=value, source=source, quality=quality)
    return sorted(by_period.values(), key=lambda row: row["session"], reverse=True)


def _has_rate_asof(db):
    return any(row[1] == "rate_asof" for row in db.execute("PRAGMA table_info(metric_eod)"))


def _ineligible_legacy_spy_closes(db, now, start, end):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='spy_observations'").fetchone():
        return set()
    until = (date.fromisoformat(end) + timedelta(days=1)).isoformat()
    invalid, valid = set(), set()
    for (encoded,) in db.execute("""
        SELECT evidence FROM spy_observations
        WHERE spot_only=0 AND valuation_at>=? AND valuation_at<?
        """, (start, until)):
        evidence = json.loads(encoded)
        asof = evidence.pop("rate_asof", None)
        if asof is None:
            continue
        for _, day, _, source, quality in publication_rows(now, {"gex": evidence}):
            stamp = datetime.fromisoformat(evidence.get("valuation_at") or evidence["observed_at"])
            result = valid if precedes_valuation(asof, stamp) else invalid
            result.add((day, source, quality))
    return invalid - valid


def read_history(root, now, metric, days, *, demo=False):
    start, end, sessions = window(now, days, releases=metric in RELEASE_KEYS)
    path = root / "radar.sqlite3"
    rows = []
    if not demo and path.is_file():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            if metric in MONTHLY_KEYS:
                active = release_calendar.load_for(root)
                rows = monthly_rows(db, metric, start, end, monthly_dates(active, metric, now))
            elif db.execute("SELECT 1 FROM sqlite_master WHERE name='metric_eod'").fetchone():
                spy_history = metric in ("gex", "flip")
                rate_column = "rate_asof" if spy_history and _has_rate_asof(db) else "NULL"
                stored = db.execute(f"""
                    SELECT session, value, source, quality, {rate_column} FROM metric_eod
                        WHERE metric=? AND session BETWEEN ? AND ?
                          AND (? OR quality IN ('release', 'revised')) ORDER BY session DESC
                        """, (metric, start, end, metric not in WEEKLY_KEYS)).fetchall()
                invalid = (_ineligible_legacy_spy_closes(db, now, start, end)
                           if spy_history and any(row[4] is None for row in stored) else set())
                blocked = set()
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='quality_holds'").fetchone():
                    from radar.quality import DEPENDENTS
                    blocked = {day for key, day in db.execute(
                        "SELECT metric,session FROM quality_holds WHERE reason='source_conflict' AND session BETWEEN ? AND ?",
                        (start, end)) if key == metric or metric in DEPENDENTS.get(key, ())}
                rows = [dict(session=day, value=value, source=source, quality=quality)
                        for day, value, source, quality, asof in stored
                        if day not in blocked and (asof is not None or (day, source, quality) not in invalid)]
    return dict(metric=metric, start=start, end=end, sessions=sessions, rows=rows)
