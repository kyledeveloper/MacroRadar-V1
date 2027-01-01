"""Prepare startup recovery while the live collector continues to publish."""
from contextlib import closing
from datetime import timezone
import os
import sqlite3
from pathlib import Path
import shutil
from tempfile import NamedTemporaryFile, TemporaryDirectory

from .macro.observations import write_state

from . import backfill
from .data import history
from .macro.release_calendar import SYNC_DB


def backup(root, now, stop):
    """Keep seven dated, standalone SQLite snapshots per database."""
    directory = root / "backups"
    day = now.astimezone(timezone.utc).date().isoformat()

    def check_stop(*_):
        if stop.is_set():
            raise InterruptedError("Collector is stopping")

    for name in ("radar.sqlite3", SYNC_DB):
        check_stop()
        source = root / name
        target = directory / f"{source.stem}-{day}.sqlite3"
        if not source.is_file() or target.exists():
            continue
        directory.mkdir(mode=0o700, exist_ok=True)
        temporary = directory / f".{name}.tmp"
        temporary.unlink(missing_ok=True)
        try:
            with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as db, \
                    closing(sqlite3.connect(temporary)) as snapshot:
                snapshot.execute("PRAGMA synchronous=FULL")
                db.backup(snapshot, pages=128, progress=check_stop)
                snapshot.execute("PRAGMA journal_mode=DELETE")
                if snapshot.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise sqlite3.DatabaseError(f"Backup of {name} failed validation")
            check_stop()
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
        versions = sorted(directory.glob(f"{source.stem}-????-??-??.sqlite3"))
        for old in versions[:-7]:
            old.unlink()


def verify(root, now):
    """Restore a matching backup set in isolation and exercise the read-only API."""
    from .api import response
    directory = root / "backups"
    candidates = sorted(directory.glob("radar-????-??-??.sqlite3"))
    if not candidates:
        raise ValueError("No radar backup")
    latest = candidates[-1]
    suffix = latest.name.removeprefix("radar-")
    calendar = directory / ("release-calendar-" + suffix)
    with TemporaryDirectory() as folder:
        restored = Path(folder)
        files = [(latest, "radar.sqlite3")]
        if calendar.exists() or (root / SYNC_DB).exists():
            files.append((calendar, SYNC_DB))
        for source, name in files:
            target = restored / name
            shutil.copyfile(source, target)
            with closing(sqlite3.connect(target)) as db:
                if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise ValueError("Backup integrity check failed")
                if name == "radar.sqlite3":
                    db.execute("SELECT body FROM publication WHERE id=1").fetchone()
                else:
                    db.execute("SELECT document FROM calendar_versions LIMIT 1").fetchone()
        for path, query in [("/api/v1/macro", ""), ("/api/v1/history", "metric=vix"),
                            ("/api/v1/history", "metric=cpi")]:
            if response(path, restored, now, "offline", query)[0] != 200:
                raise ValueError("Restored API check failed")
    return dict(status="ok", checked_at=now.isoformat(), date=suffix[:10], databases=len(files))


def mirror(root, result, destination):
    """Copy a verified set to an explicitly configured, already mounted directory."""
    directory = Path(destination).expanduser()
    if not directory.is_absolute() or not directory.is_dir() or directory.samefile(root / "backups"):
        raise ValueError("RADAR_BACKUP_DIR must be a separate existing absolute directory")
    for stem in ("radar", "release-calendar")[:result["databases"]]:
        name = f"{stem}-{result['date']}.sqlite3"
        source = root / "backups" / name
        with NamedTemporaryFile(dir=directory, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                with source.open("rb") as original:
                    shutil.copyfileobj(original, stream)
                stream.flush()
                os.fsync(stream.fileno())
                with closing(sqlite3.connect(temporary.as_uri() + "?mode=ro", uri=True)) as db:
                    if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                        raise ValueError("Mirror validation failed")
                temporary.replace(directory / name)
            finally:
                temporary.unlink(missing_ok=True)


def prepare(root, now, stop):
    try:
        backup(root, now, stop)
        if stop.is_set():
            return None
        result = verify(root, now)
        if destination := os.getenv("RADAR_BACKUP_DIR"):
            try:
                mirror(root, result, destination)
                result["mirror"] = "ok"
            except (OSError, ValueError, sqlite3.Error):
                result["mirror"] = "failed"
    except (OSError, ValueError, sqlite3.Error):
        if not stop.is_set():
            write_state(root / "backup-check.json", dict(status="failed", checked_at=now.isoformat()))
        raise
    write_state(root / "backup-check.json", result)
    start, end, sessions = history.window(now, 30)
    if stop.is_set():
        return None
    rows = backfill._public(root, start, sessions, now=now, stop=stop)
    return now, start, end, sessions, rows
