"""Dated macro readings. Retrieval dates never stand in for source dates."""
from datetime import date, datetime, time, timedelta
from csv import Error as CsvError
from http.client import HTTPException
import json
import math
from pathlib import Path
from xml.etree.ElementTree import ParseError

from radar.core.market_sessions import (
    NY_TZ, is_completed_baseline_fresh, is_nyse_trading_day, latest_completed_session_date,
    session_close, to_ny_time,
)


FEED_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError,
               ParseError, CsvError, HTTPException, RuntimeError)


def number(raw, low=-math.inf, high=math.inf):
    if isinstance(raw, bool):
        raise ValueError("invalid_number")
    value = float(raw)
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError("out_of_range")
    return value


def previous_sessions(end: date, count: int) -> list[str]:
    days = []
    while len(days) < count:
        if is_nyse_trading_day(end):
            days.append(end.isoformat())
        end -= timedelta(days=1)
    return days[::-1]


def missing(source, reason="missing_verified_observation"):
    return dict(value=None, source=source, observed_at=None, status="unavailable",
                reason=reason, regime="UNAVAILABLE")


def current_quote(now, stamp):
    try:
        quote = datetime.fromisoformat(stamp)
        if quote.tzinfo is None or now.tzinfo is None:
            return False
        local = to_ny_time(quote)
        day = local.date()
        return (day == to_ny_time(now).date() and is_nyse_trading_day(day)
                and time(9, 30) <= local.time() <= session_close(day, "cash_regular")
                and timedelta(0) <= now - quote <= timedelta(minutes=30))
    except (TypeError, ValueError, OverflowError):
        return False


def reading(now, source, observed, value, regime=None, *, require_latest=False, **extra):
    local = to_ny_time(now)
    if len(observed) > 10:
        stamp = datetime.fromisoformat(observed)
        if stamp.tzinfo is None or stamp > now:
            raise ValueError("invalid_quote_time")
        day = to_ny_time(stamp).date()
        age = now.timestamp() - stamp.timestamp()
        current = age <= 96 * 3600 and (
            (day == local.date() and local.time() >= time(9, 30)) or
            day.isoformat() == latest_completed_session_date(now)
        )
        if require_latest:
            current = current_quote(now, observed)
        observed = to_ny_time(stamp).isoformat()
    else:
        day = date.fromisoformat(observed)
        if observed > latest_completed_session_date(now):
            raise ValueError("unfinished_observation")
        current = is_completed_baseline_fresh(observed, now, max_hours=96)
        if require_latest:
            current = current and observed == latest_completed_session_date(now)
    if not is_nyse_trading_day(day):
        raise ValueError("not_a_trading_day")
    return dict(value=number(value), source=source, observed_at=observed,
                status="fresh" if current else "stale",
                reason=None if current else "observation_not_current_session",
                regime=regime if current else "UNAVAILABLE", **extra)


def release_time(value):
    """Normalize a dated or timestamped release boundary to aware New York time."""
    if isinstance(value, datetime):
        stamp = value
    elif isinstance(value, str) and len(value) == 10:
        stamp = datetime.combine(date.fromisoformat(value), time(0, 0), tzinfo=NY_TZ)
    else:
        stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=NY_TZ)
    return to_ny_time(stamp)


def release_reading(now, source, observed, value, next_release, regime=None, **extra):
    """Reading whose freshness ends at the next scheduled publication.

    ``observed`` is the publication date for monthly releases (it need not be
    an NYSE session). For weekly series it is the reference-period date. The
    next release boundary is a dated calendar value, never a guess from the
    oldest observation.
    """
    local = to_ny_time(now)
    day = date.fromisoformat(observed)
    if day > local.date():
        raise ValueError("unfinished_observation")
    if next_release is None:
        raise ValueError("release_calendar_missing")
    following = release_time(next_release)
    if following <= now:
        current = False
        reason = "release_overdue"
    else:
        current = True
        reason = None
    return dict(value=number(value), source=source, observed_at=observed,
                status="fresh" if current else "stale", reason=reason,
                regime=regime if current else "UNAVAILABLE",
                next_release_at=following.isoformat(), **extra)


def read_state(path: Path):
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
        return result if isinstance(result, dict) else {}
    except (OSError, ValueError):
        return {}


def write_state(path: Path, data: dict):
    """Only the collector writes this bounded feed checkpoint."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, allow_nan=False), encoding="utf-8")
    temporary.replace(path)

