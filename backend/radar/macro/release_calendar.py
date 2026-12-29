"""Versioned, dated release calendar for macro publications.

The calendar is a local, reviewed input (like the pinned SPY dividend table),
not a live forecast feed. A missing or expired calendar suppresses release
readings instead of letting an old value pass as current.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path

from radar.core.market_sessions import NY_TZ, _last_weekday, _nth_weekday, _observed_date, to_ny_time

from .catalog import MONTHLY_KEYS, WEEKLY_KEYS

DEFAULT_PATH = Path(__file__).with_name("release_calendar.json")


def _federal_holiday(day):
    year = day.year
    return day in {
        _observed_date(year, 1, 1), _observed_date(year + 1, 1, 1),
        _nth_weekday(year, 1, 0, 3), _nth_weekday(year, 2, 0, 3),
        _last_weekday(year, 5, 0), _observed_date(year, 6, 19),
        _observed_date(year, 7, 4), _nth_weekday(year, 9, 0, 1),
        _nth_weekday(year, 10, 0, 2), _observed_date(year, 11, 11),
        _nth_weekday(year, 11, 3, 4), _observed_date(year, 12, 25),
    }


def _first_of_month(value):
    if not isinstance(value, str) or len(value) != 10:
        raise ValueError("invalid_release_period")
    day = date.fromisoformat(value)
    if day.day != 1:
        raise ValueError("invalid_release_period")
    return day


def _aware(value):
    if not isinstance(value, str):
        raise ValueError("invalid_release_time")
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("invalid_release_time")
    return to_ny_time(stamp)


@dataclass(frozen=True)
class Release:
    period: date
    release_at: datetime

    @property
    def release_date(self):
        return self.release_at.date().isoformat()


@dataclass
class Event:
    id: str
    name: str
    series: list[str]
    releases: list[Release]


@dataclass
class WeeklyRule:
    offset_days: int
    time: time
    note: str = ""


@dataclass
class Calendar:
    version: str
    published_at: date
    valid_through: date
    timezone: str
    events: list[Event]
    weekly: dict[str, WeeklyRule]
    sources: list[dict] = field(default_factory=list)
    by_series: dict[str, Event] = field(default_factory=dict)
    path: str = ""

    def __post_init__(self):
        self.by_series = {series: event for event in self.events for series in event.series}

    def expired(self, now):
        return to_ny_time(now).date() > self.valid_through

    def event_for(self, series):
        try:
            return self.by_series[series]
        except KeyError as exc:
            raise ValueError("release_calendar_missing") from exc

    def release_for(self, series, now):
        """Return the latest release at or before now and the next one."""
        event = self.event_for(series)
        current = None
        following = None
        for release in event.releases:
            if release.release_at <= now:
                current = release
            else:
                following = release
                break
        if current is None:
            raise ValueError("release_calendar_not_started")
        return current, following

    def weekly_release(self, series, reference):
        rule = self.weekly.get(series)
        if rule is None:
            raise ValueError("release_calendar_missing")
        if isinstance(reference, str):
            reference = date.fromisoformat(reference)
        day = reference + timedelta(days=rule.offset_days - 7)
        if series == "nfci" and any(_federal_holiday(day - timedelta(days=n)) for n in range(3)):
            day += timedelta(days=1)
        elif series == "claims" and _federal_holiday(day):
            day -= timedelta(days=1)
        elif series == "fedbal":
            while day.weekday() >= 5 or _federal_holiday(day):
                day += timedelta(days=1)
        return datetime.combine(day, rule.time, tzinfo=NY_TZ)

    def weekly_next(self, series, reference):
        if isinstance(reference, str):
            reference = date.fromisoformat(reference)
        return self.weekly_release(series, reference + timedelta(days=7))


def _parse_releases(records):
    if not isinstance(records, list) or not records:
        raise ValueError("invalid_release_calendar")
    releases = []
    for item in records:
        if not isinstance(item, dict):
            raise ValueError("invalid_release_calendar")
        releases.append(Release(_first_of_month(item.get("period")), _aware(item.get("release_at"))))
    for previous, current in zip(releases, releases[1:]):
        if current.period <= previous.period or current.release_at <= previous.release_at:
            raise ValueError("release_calendar_out_of_order")
    return releases


def load(path=None):
    """Load and validate the calendar; any malformed field rejects the file."""
    target = Path(path) if path is not None else DEFAULT_PATH
    import json

    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("release_calendar_invalid") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("version"), str) or not raw["version"].strip():
        raise ValueError("invalid_release_calendar")
    try:
        published_at = date.fromisoformat(raw.get("published_at"))
        valid_through = date.fromisoformat(raw.get("valid_through"))
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid_release_calendar") from exc
    if valid_through < published_at:
        raise ValueError("invalid_release_calendar")
    if raw.get("timezone") != "America/New_York":
        raise ValueError("invalid_release_calendar")
    events_raw = raw.get("events")
    if not isinstance(events_raw, list) or not events_raw:
        raise ValueError("invalid_release_calendar")
    events = []
    seen_ids = set()
    seen_series = []
    for item in events_raw:
        if not isinstance(item, dict):
            raise ValueError("invalid_release_calendar")
        event_id = item.get("id")
        name = item.get("name")
        series = item.get("series")
        if not isinstance(event_id, str) or not event_id or event_id in seen_ids:
            raise ValueError("invalid_release_calendar")
        if not isinstance(name, str) or not name or not isinstance(series, list) or not series:
            raise ValueError("invalid_release_calendar")
        if any(not isinstance(key, str) or key not in MONTHLY_KEYS for key in series):
            raise ValueError("invalid_release_calendar")
        seen_ids.add(event_id)
        seen_series.extend(series)
        events.append(Event(event_id, name, list(series), _parse_releases(item.get("releases"))))
    if len(seen_series) != len(set(seen_series)) or set(seen_series) != set(MONTHLY_KEYS):
        raise ValueError("invalid_release_calendar")
    weekly_raw = raw.get("weekly")
    if not isinstance(weekly_raw, dict) or set(weekly_raw) != set(WEEKLY_KEYS):
        raise ValueError("invalid_release_calendar")
    weekly = {}
    for series, rule in weekly_raw.items():
        if not isinstance(rule, dict):
            raise ValueError("invalid_release_calendar")
        offset = rule.get("offset_days")
        stamp = rule.get("time")
        if not isinstance(offset, int) or isinstance(offset, bool) or not 0 < offset <= 14:
            raise ValueError("invalid_release_calendar")
        if not isinstance(stamp, str):
            raise ValueError("invalid_release_calendar")
        try:
            hour, minute = (int(part) for part in stamp.split(":"))
            at_time = time(hour, minute)
        except (TypeError, ValueError):
            raise ValueError("invalid_release_calendar") from None
        weekly[series] = WeeklyRule(offset, at_time, str(rule.get("note") or ""))
    sources = raw.get("sources") or []
    if not isinstance(sources, list):
        raise ValueError("invalid_release_calendar")
    return Calendar(raw["version"].strip(), published_at, valid_through, raw["timezone"],
                    events, weekly, sources, path=str(target))
