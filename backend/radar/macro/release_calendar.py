"""Validate bundled and synchronized release calendars for macro publications."""
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
import fcntl
import hashlib
import json
import sqlite3

from radar.core.market_sessions import NY_TZ, _last_weekday, _nth_weekday, _observed_date, to_ny_time

from .catalog import MONTHLY_KEYS, WEEKLY_KEYS

DEFAULT_PATH = Path(__file__).with_name("release_calendar.json")
SYNC_DB = "release-calendar.sqlite3"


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


@dataclass(frozen=True)
class CancelledRelease:
    period: date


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
    event_valid_through: dict[str, date] = field(default_factory=dict)

    def __post_init__(self):
        self.by_series = {series: event for event in self.events for series in event.series}

    def expired(self, now, series=None):
        event = self.by_series.get(series)
        until = self.event_valid_through.get(event.id, self.valid_through) if event else self.valid_through
        return to_ny_time(now).date() > until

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

    def reading_window(self, series, item):
        """Resolve a stored observation against the active schedule for its series."""
        reference = date.fromisoformat(item.get("reference_period", ""))
        if series in WEEKLY_KEYS:
            stamp = self.weekly_release(series, reference)
            following = self.weekly_next(series, reference)
        else:
            releases = self.event_for(series).releases
            for index, entry in enumerate(releases):
                if entry.period == reference:
                    stamp = entry.release_at
                    following = releases[index + 1].release_at if index + 1 < len(releases) else None
                    break
            else:
                raise ValueError("release_calendar_changed")
        if stamp.date().isoformat() != item.get("observed_at"):
            raise ValueError("release_calendar_changed")
        return stamp, following

    def reading_current(self, series, item, now):
        if item.get("status") != "fresh" or item.get("value") is None or self.expired(now, series):
            return False
        try:
            stamp, following = self.reading_window(series, item)
        except (TypeError, ValueError):
            return False
        return stamp <= now and (following is None or now < following)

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
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("release_calendar_invalid") from exc
    return parse(raw, str(target))


@contextmanager
def publication_lock(root):
    """Serialize changes to the schedule with live release publication."""
    with (root / "release-calendar.publish.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def load_for(root):
    database = root / SYNC_DB
    if database.exists():
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            try:
                document = active_document(connection)
            except sqlite3.OperationalError as exc:
                if "no such table" not in str(exc):
                    raise
                document = None
        if document:
            return parse(document, str(database))
    return load()


def sync_version(document):
    content = [document["base_version"], document["events"], document.get("event_valid_through", {})]
    return "sync-" + hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()[:16]


def _recover_cancelled_periods(connection, stored, base):
    """Recover removals made by older sync versions before explicit cancellation storage."""
    existing = {event["id"]: {row["period"] for row in event["releases"]} for event in stored["events"]}
    cancelled = {event["id"]: set(event.get("cancelled_periods", [])) for event in stored["events"]}
    versions = connection.execute("""SELECT document FROM calendar_versions
        WHERE id >= (SELECT max(id) FROM calendar_versions WHERE version=?)""", (base,))
    for (encoded,) in versions:
        old = json.loads(encoded)
        if old.get("base_version", base) != base:
            continue
        for event in old["events"]:
            key = event["id"]
            if key in existing:
                cancelled[key].update(row["period"] for row in event["releases"]
                                      if row["period"] not in existing[key])
    return cancelled


def active_document(connection, *, recover_cancellations=False):
    active = connection.execute("SELECT document FROM calendar_versions ORDER BY id DESC LIMIT 1").fetchone()
    bundled = json.loads(DEFAULT_PATH.read_text(encoding="utf-8"))
    parse(bundled)
    bundled["base_version"] = bundled["version"]
    if not active:
        return bundled
    stored = json.loads(active[0])
    parse(stored)
    base = stored.get("base_version")
    if base is None:
        base, = connection.execute("SELECT version FROM calendar_versions ORDER BY id LIMIT 1").fetchone()
    if recover_cancellations or base != bundled["version"]:
        recovered = _recover_cancelled_periods(connection, stored, base)
        changed = False
        for event in stored["events"]:
            cancelled = sorted(recovered[event["id"]])
            if cancelled != event.get("cancelled_periods", []):
                event["cancelled_periods"] = cancelled
                changed = True
        if changed:
            stored["base_version"] = base
            stored["version"] = sync_version(stored)
    if base == bundled["version"]:
        stored["base_version"] = base
        return stored

    # Apply reviewed dates and weekly rules while keeping recorded cancellations
    # and contiguous extensions from the synchronized calendar.
    previous = {item["id"]: item for item in stored["events"]}
    coverage = {}
    has_cancellations = False
    for event in bundled["events"]:
        old = previous.get(event["id"])
        if old is None or old["series"] != event["series"]:
            continue
        cancelled = set(event.get("cancelled_periods", [])) | set(old.get("cancelled_periods", []))
        if cancelled:
            has_cancellations = True
            event["cancelled_periods"] = sorted(cancelled)
            event["releases"] = [row for row in event["releases"] if row["period"] not in cancelled]
        last = date.fromisoformat(event["releases"][-1]["period"]) if event["releases"] else None
        for row in old["releases"]:
            period = date.fromisoformat(row["period"])
            if row["period"] in cancelled or (last is not None and period <= last):
                continue
            if last is not None:
                next_period = (last.replace(day=28) + timedelta(days=4)).replace(day=1)
                while next_period.isoformat() in cancelled:
                    next_period = (next_period.replace(day=28) + timedelta(days=4)).replace(day=1)
                if (period != next_period
                        or _aware(row["release_at"]) <= _aware(event["releases"][-1]["release_at"])):
                    break
            event["releases"].append(row)
            last = period
            coverage[event["id"]] = max(bundled["valid_through"], row["release_at"][:10])
    if coverage:
        bundled["event_valid_through"] = bundled.get("event_valid_through", {}) | coverage
    if coverage or has_cancellations:
        bundled["version"] = sync_version(bundled)
    return bundled


def parse(raw, path=""):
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
        releases = _parse_releases(item.get("releases"))
        cancelled = item.get("cancelled_periods", [])
        if not isinstance(cancelled, list):
            raise ValueError("invalid_release_calendar")
        cancelled_dates = {_first_of_month(period) for period in cancelled}
        if len(cancelled_dates) != len(cancelled) or cancelled_dates.intersection(r.period for r in releases):
            raise ValueError("invalid_release_calendar")
        events.append(Event(event_id, name, list(series), releases))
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
    coverage = raw.get("event_valid_through", {})
    if not isinstance(coverage, dict) or set(coverage) - seen_ids:
        raise ValueError("invalid_release_coverage")
    try:
        coverage = {key: date.fromisoformat(value) for key, value in coverage.items()}
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid_release_coverage") from exc
    return Calendar(raw["version"].strip(), published_at, valid_through, raw["timezone"],
                    events, weekly, sources, path=path, event_valid_through=coverage)
