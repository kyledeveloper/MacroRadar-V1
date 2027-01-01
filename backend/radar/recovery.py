"""Prepare startup recovery while the live collector continues to publish."""
from contextlib import closing
from datetime import timezone
import sqlite3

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


def prepare(root, now, stop):
    backup(root, now, stop)
    start, end, sessions = history.window(now, 30)
    if stop.is_set():
        return None
    rows = backfill._public(root, start, sessions, now=now, stop=stop)
    return now, start, end, sessions, rows
