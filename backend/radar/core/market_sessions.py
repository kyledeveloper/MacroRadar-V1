"""Deterministic New York exchange sessions and close times."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

NY_TZ = ZoneInfo("America/New_York")
_SPECIAL_CLOSURES = frozenset({
    date(2018, 12, 5), date(2025, 1, 9), date(2012, 10, 29), date(2012, 10, 30),
    date(2007, 1, 2), date(2004, 6, 11), date(2001, 9, 11), date(2001, 9, 12),
    date(2001, 9, 13), date(2001, 9, 14),
})


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    next_month = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    last = next_month - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def easter_date(year: int) -> date:
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * (b % 4) + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _observed_date(year: int, month: int, day: int) -> date:
    holiday = date(year, month, day)
    if holiday.weekday() == 6:
        return holiday + timedelta(days=1)
    if holiday.weekday() == 5:
        return holiday - timedelta(days=1)
    return holiday


def is_nyse_holiday(session_date: date) -> bool:
    """NYSE full-day closures, including special closures and correct New Year handling."""
    if session_date in _SPECIAL_CLOSURES:
        return True
    year = session_date.year
    jan1 = date(year, 1, 1)
    if jan1.weekday() == 6 and session_date == jan1 + timedelta(days=1):
        return True
    if jan1.weekday() != 5 and session_date == jan1:
        return True
    return any((
        year >= 1998 and session_date == _nth_weekday(year, 1, 0, 3),
        session_date == _nth_weekday(year, 2, 0, 3),
        session_date == easter_date(year) - timedelta(days=2),
        session_date == _last_weekday(year, 5, 0),
        year >= 2022 and session_date == _observed_date(year, 6, 19),
        session_date == _observed_date(year, 7, 4),
        session_date == _nth_weekday(year, 9, 0, 1),
        session_date == _nth_weekday(year, 11, 3, 4),
        session_date == _observed_date(year, 12, 25),
    ))


def is_nyse_trading_day(session_date: date) -> bool:
    return session_date.weekday() < 5 and not is_nyse_holiday(session_date)


def is_nyse_early_close(session_date: date) -> bool:
    if not is_nyse_trading_day(session_date):
        return False
    thanksgiving = _nth_weekday(session_date.year, 11, 3, 4)
    return (
        session_date == thanksgiving + timedelta(days=1)
        or (session_date.month == 12 and session_date.day == 24)
        or (session_date.month == 7 and session_date.day == 3 and session_date.weekday() <= 3)
    )


def session_close(
    session_date: date,
    session_kind: str,
    *,
    late_close_eligible: bool = False,
) -> time:
    """Return exchange close; provider publication lag belongs to the data adapter."""
    if session_kind not in {"cash_regular", "options_regular", "options_late_close"}:
        raise ValueError(f"Unsupported session kind: {session_kind}")
    if session_kind == "options_late_close" and not late_close_eligible:
        raise ValueError("Late options close requires verified eligibility")
    close = time(13, 0) if is_nyse_early_close(session_date) else time(16, 0)
    if session_kind == "options_late_close":
        return (datetime.combine(session_date, close) + timedelta(minutes=15)).time()
    return close


def to_ny_time(dt: Optional[datetime] = None) -> datetime:
    if dt is None:
        dt = datetime.now(timezone.utc)
    elif dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(NY_TZ)


def latest_completed_session_date(
    dt: Optional[datetime] = None,
    *,
    session_kind: str = "cash_regular",
    publication_buffer_minutes: int = 15,
) -> str:
    now_ny = to_ny_time(dt)
    today = now_ny.date()
    if is_nyse_trading_day(today):
        cutoff = (datetime.combine(today, session_close(today, session_kind))
                  + timedelta(minutes=publication_buffer_minutes)).time()
        if now_ny.time() >= cutoff:
            return today.isoformat()
    candidate = today - timedelta(days=1)
    while not is_nyse_trading_day(candidate):
        candidate -= timedelta(days=1)
    return candidate.isoformat()


def is_completed_baseline_fresh(
    observation_date: str,
    dt: Optional[datetime] = None,
    max_hours: float = 96.0,
    *,
    session_kind: str = "cash_regular",
    publication_buffer_minutes: int = 15,
) -> bool:
    try:
        observed = date.fromisoformat(observation_date)
    except (TypeError, ValueError):
        return False
    if not is_nyse_trading_day(observed):
        return False
    completed = datetime.combine(observed, session_close(observed, session_kind))
    completed += timedelta(minutes=publication_buffer_minutes)
    completed = completed.replace(tzinfo=NY_TZ)
    age = (to_ny_time(dt) - completed).total_seconds() / 3600
    return 0 <= age <= max_hours


def get_nyse_market_status(dt: datetime) -> str:
    local = to_ny_time(dt)
    if local.weekday() >= 5:
        return "WEEKEND"
    if is_nyse_holiday(local.date()):
        return "HOLIDAY"
    scan_start = time(9, 45)
    close = (datetime.combine(local.date(), session_close(local.date(), "cash_regular"))
             + timedelta(minutes=15)).time()
    if scan_start <= local.time() < close:
        return "OPEN"
    if time(4, 0) <= local.time() < scan_start:
        return "PRE_MARKET"
    if close <= local.time() < time(20, 0):
        return "AFTER_HOURS"
    return "CLOSED"


__all__ = [
    "NY_TZ", "easter_date", "get_nyse_market_status", "is_completed_baseline_fresh",
    "is_nyse_early_close", "is_nyse_holiday", "is_nyse_trading_day",
    "latest_completed_session_date", "session_close", "to_ny_time",
]
