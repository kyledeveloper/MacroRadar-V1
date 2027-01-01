"""Refresh the local calendar and keep versioned validation results."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
from functools import partial
import hashlib
from http.client import HTTPException
import json
import sqlite3

from radar.core.market_sessions import to_ny_time
from radar.data import http
from . import calendar_sources as sources, release_calendar as calendar
from .catalog import MONTHLY_KEYS


def _bls_sources(url):
    return ((url, sources.bls),
            (sources.BLS_TEXT_READER + url, partial(sources.bls_text, official_url=url)))


PROVIDERS = {
    "employment": _bls_sources(sources.BLS_EMPLOYMENT),
    "cpi": _bls_sources(sources.BLS_CPI),
    "pce": ((sources.BEA, sources.bea),),
    "industrial": ((sources.FED, sources.fed),),
}
FEED_ERRORS = (OSError, ValueError, HTTPException)


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _download(provider, fetch, event, now, confirmed, *, infer_cancellations=False):
    evidence = []
    for index, (url, parser) in enumerate(provider):
        record = {"url": url}
        evidence.append(record)
        try:
            data = fetch(url)
            record["sha256"] = _digest(data)
            releases = parser(data.decode("utf-8-sig"))
            if not releases:
                raise ValueError("No matching release rows")
            record["rows"] = len(releases)
            return evidence, _merge(
                event["releases"], releases, now, confirmed, infer_cancellations=infer_cancellations,
                prior_cancellations=event.get("cancelled_periods", ()), official=index == 0)
        except FEED_ERRORS as exc:
            record["error"] = str(exc)
    return evidence, None


def _next_month(period):
    return (period.replace(day=28) + timedelta(days=4)).replace(day=1)


def _merge(old, releases, now, confirmed=(), *, infer_cancellations=False,
           prior_cancellations=(), official=True):
    today = to_ny_time(now).date()
    recent = today - timedelta(days=105)
    merged = {date.fromisoformat(row["period"]): calendar._aware(row["release_at"]) for row in old}
    original = dict(merged)
    prior = {date.fromisoformat(period) for period in prior_cancellations}
    blocked = set() if official else prior
    cancelled = {release.period for release in releases if isinstance(release, calendar.CancelledRelease)}
    supplied = {release.period: release.release_at for release in releases
                if isinstance(release, calendar.Release)}
    if cancelled.intersection(supplied):
        raise ValueError("Source both schedules and cancels one reference period")
    supplied = {period: stamp for period, stamp in supplied.items() if period not in blocked}
    if infer_cancellations:
        # BLS tables can omit a cancelled month. Require both adjacent months
        # and a matching earlier release to distinguish an omission from a truncated table.
        for period, stamp in original.items():
            previous = (period - timedelta(days=1)).replace(day=1)
            following = _next_month(period)
            if (period not in supplied and stamp.date() >= recent and previous in supplied
                    and supplied[previous] == original.get(previous) and following in supplied
                    and supplied[following].date() >= today):
                cancelled.add(period)
    for period in cancelled:
        previous = merged.get(period)
        if previous is not None and previous.date().isoformat() in confirmed:
            raise ValueError("Source conflicts with a recorded live release")
        merged.pop(period, None)

    last_original = max(original)
    updates = {}
    for release in releases:
        if isinstance(release, calendar.CancelledRelease) or release.period in blocked:
            continue
        period, stamp = release.period, release.release_at
        previous = merged.get(period)
        if stamp.date() < today:
            # A restart may miss the first release beyond the stored schedule.
            # Only direct agency evidence may bridge that gap, never an internal omission.
            if stamp.date() < recent:
                continue
            if previous is None:
                if not official or period <= last_original:
                    continue
            elif stamp <= previous:
                continue
        lag = (stamp.date() - period).days
        if not 28 <= lag <= 105:
            raise ValueError("Release date does not match its reference period")
        if previous is not None and stamp != previous and previous.date().isoformat() in confirmed:
            raise ValueError("Source conflicts with a recorded live release")
        if updates.setdefault(period, stamp) != stamp:
            raise ValueError("Conflicting dates for one reference period")
    cancellations = (prior | cancelled) - updates.keys()
    if not updates and merged == original and cancellations == prior:
        raise ValueError("No upcoming releases")
    affected = set(updates) | (cancelled & original.keys())
    if affected:
        earliest, latest = min(affected), max(affected)
        for period, stamp in merged.items():
            if stamp.date() >= today and earliest <= period <= latest and period not in updates:
                raise ValueError("An existing upcoming period is missing from the source")
        merged.update(updates)
        period = max((p for p in merged if p < earliest), default=earliest)
        while period <= latest:
            if (period not in merged and period not in cancellations
                    and not (period < last_original and period not in original)):
                raise ValueError("Gap in upcoming reference periods")
            period = _next_month(period)
    rows = [{"period": period.isoformat(), "release_at": stamp.isoformat()} for period, stamp in sorted(merged.items())]
    calendar._parse_releases(rows)
    return rows, max(merged.values()).date(), sorted(period.isoformat() for period in cancellations)


def _confirmed_dates(root):
    database = root / "radar.sqlite3"
    if not database.is_file():
        return {}
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        placeholders = ", ".join("?" for _ in MONTHLY_KEYS)
        dates = {}
        for table in ("metric_eod", "metric_monthly"):
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                continue
            rows = db.execute(f"""SELECT metric, session FROM {table}
                                  WHERE metric IN ({placeholders}) AND quality IN ('close', 'release')""",
                              tuple(MONTHLY_KEYS))
            for metric, day in rows:
                dates.setdefault(metric, set()).add(day)
        return dates


def sync(root, now, *, force=False, fetch=None):
    """Attempt once per New York day. Failed sources retain their previous coverage."""
    fetch = http.get if fetch is None else fetch
    root.mkdir(parents=True, exist_ok=True)
    today = to_ny_time(now).date()
    database = root / calendar.SYNC_DB
    with closing(sqlite3.connect(database, timeout=1, autocommit=False)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS calendar_versions
                   (id INTEGER PRIMARY KEY, version TEXT NOT NULL, document TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS calendar_sync_runs
                   (id INTEGER PRIMARY KEY, local_day TEXT NOT NULL, checked_at TEXT NOT NULL,
                    version TEXT NOT NULL, results TEXT NOT NULL)""")
        db.commit()
        # Serialize manual and scheduled syncs on this database alone.
        db.execute("UPDATE calendar_sync_runs SET id=id WHERE 0")
        if not force and db.execute("SELECT 1 FROM calendar_sync_runs WHERE local_day=? LIMIT 1",
                                    (today.isoformat(),)).fetchone():
            return None
        active = db.execute("SELECT document FROM calendar_versions ORDER BY id DESC LIMIT 1").fetchone()
        old = calendar.active_document(db, recover_cancellations=True)
        candidate = json.loads(json.dumps(old))
        coverage = candidate.setdefault("event_valid_through", {})
        results = {}
        confirmed = _confirmed_dates(root)
        events = [event for event in candidate["events"] if event["id"] in PROVIDERS]
        with ThreadPoolExecutor(max_workers=len(PROVIDERS)) as executor:
            downloads = {
                event["id"]: executor.submit(
                    _download, PROVIDERS[event["id"]], fetch, event, now,
                    set().union(*(confirmed.get(key, ()) for key in event["series"])),
                    infer_cancellations=event["id"] in {"cpi", "employment"})
                for event in events
            }
            downloaded = {key: job.result() for key, job in downloads.items()}
        with calendar.publication_lock(root):
            confirmed = _confirmed_dates(root)
            for event in events:
                key = event["id"]
                evidence, merged = downloaded[key]
                report = results[key] = {"sources": evidence}
                if merged is None:
                    report.update(status="rejected", error=evidence[-1]["error"])
                    continue
                rows, through, cancelled = merged
                retained = {(row["period"], row["release_at"]) for row in rows}
                live_days = set().union(*(confirmed.get(series, ()) for series in event["series"]))
                if any((row["period"], row["release_at"]) not in retained
                       and row["release_at"][:10] in live_days for row in event["releases"]):
                    report.update(status="rejected", error="Source conflicts with a recorded live release")
                    continue
                old_through = date.fromisoformat(coverage.get(key, old["valid_through"]))
                through = max(through, old_through)
                changed = (rows != event["releases"] or through > old_through
                           or cancelled != event.get("cancelled_periods", []))
                if changed:
                    event["releases"] = rows
                    if cancelled:
                        event["cancelled_periods"] = cancelled
                    else:
                        event.pop("cancelled_periods", None)
                    coverage[key] = through.isoformat()
                report.update(status="updated" if changed else "unchanged",
                              valid_through=through.isoformat(), releases=len(rows))

            previous_version = json.loads(active[0])["version"] if active else None
            if previous_version != old["version"]:
                db.execute("INSERT INTO calendar_versions(version, document) VALUES (?, ?)",
                           (old["version"], json.dumps(old)))
            if any(report["status"] == "updated" for report in results.values()):
                candidate["version"] = calendar.sync_version(candidate)
                calendar.parse(candidate)
                db.execute("INSERT INTO calendar_versions(version, document) VALUES (?, ?)",
                           (candidate["version"], json.dumps(candidate)))
            db.execute("INSERT INTO calendar_sync_runs(local_day, checked_at, version, results) VALUES (?, ?, ?, ?)",
                       (today.isoformat(), now.isoformat(), candidate["version"], json.dumps(results)))
            db.commit()
        return {"version": candidate["version"], "results": results}
