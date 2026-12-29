"""Dated metric history, separate from the latest publication and the SPY study."""
from contextlib import closing
from datetime import date, datetime, timedelta
import math
import sqlite3

from radar.core.market_sessions import (
    is_nyse_trading_day, latest_completed_session_date, session_close, to_ny_time,
)
from radar.macro.catalog import NEW_KEYS, RELEASE_KEYS, WEEKLY_KEYS

KEYS = "rate10 spread vix vix3m ratio pc skew vvix hv20 vrp ivr hy tips move breadth gex flip".split() + list(NEW_KEYS)
_CREATE = """CREATE TABLE IF NOT EXISTS metric_eod(
    metric TEXT NOT NULL, session TEXT NOT NULL, value REAL NOT NULL,
    source TEXT NOT NULL, quality TEXT NOT NULL,
    PRIMARY KEY(metric, session))"""


def save(db, rows):
    """Prefer observed closes to estimates. An absent reading never deletes history."""
    db.execute(_CREATE)
    db.executemany("""INSERT INTO metric_eod VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(metric,session) DO UPDATE SET value=excluded.value,
            source=excluded.source, quality=excluded.quality
        WHERE metric_eod.quality = excluded.quality
           OR excluded.quality IN ('close', 'release')
           OR (metric_eod.quality = 'estimated_limited' AND excluded.quality = 'estimated')""", rows)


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
                yield key, day, value, source, quality
            continue
        if key in ("gex", "flip"):
            try:
                stamp = datetime.fromisoformat(item.get("valuation_at") or day)
                if stamp.tzinfo is None or stamp > now:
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
            yield key, day, value, source, quality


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


def read_history(root, now, metric, days, *, demo=False):
    start, end, sessions = window(now, days, releases=metric in RELEASE_KEYS)
    path = root / "radar.sqlite3"
    rows = []
    if not demo and path.is_file():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='metric_eod'").fetchone():
                rows = [dict(session=day, value=value, source=source, quality=quality)
                        for day, value, source, quality in db.execute("""
                    SELECT session, value, source, quality FROM metric_eod
                        WHERE metric=? AND session BETWEEN ? AND ?
                          AND (? OR quality IN ('release', 'revised')) ORDER BY session DESC
                        """, (metric, start, end, metric not in WEEKLY_KEYS))]
    return dict(metric=metric, start=start, end=end, sessions=sessions, rows=rows)
