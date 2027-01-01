"""Offline checks for restart recovery and shutdown of an active write."""
from contextlib import closing, ExitStack
from datetime import datetime, timedelta
from pathlib import Path
import selectors
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from radar import backfill, collector, recovery
from radar.data import history
from radar.data.store import collector_lifetime, writer
from radar.macro.release_calendar import SYNC_DB


NOW = datetime.fromisoformat("2026-10-09T22:00:00+00:00")


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_backup_includes_committed_wal_rows_and_keeps_seven_versions(self):
        with closing(sqlite3.connect(self.root / SYNC_DB)) as calendar, calendar:
            calendar.execute("CREATE TABLE sample (value INTEGER)")
            calendar.execute("INSERT INTO sample VALUES (2)")
        with writer(self.root) as db, closing(sqlite3.connect(self.root / "radar.sqlite3")) as reader:
            reader.execute("BEGIN")
            reader.execute("SELECT * FROM publication").fetchall()
            with db:
                db.execute("INSERT INTO publication VALUES (1, '{\"metrics\": {}}')")
            self.assertGreater((self.root / "radar.sqlite3-wal").stat().st_size, 0)
            for offset in range(8):
                recovery.backup(self.root, NOW + timedelta(days=offset), Event())

        directory = self.root / "backups"
        self.assertEqual(len(list(directory.iterdir())), 14)
        self.assertFalse((directory / "radar-2026-10-09.sqlite3").exists())
        with closing(sqlite3.connect(directory / "radar-2026-10-10.sqlite3")) as snapshot:
            self.assertEqual(snapshot.execute("SELECT id FROM publication").fetchall(), [(1,)])
            self.assertEqual(snapshot.execute("PRAGMA journal_mode").fetchone(), ("delete",))
        with closing(sqlite3.connect(directory / "release-calendar-2026-10-10.sqlite3")) as snapshot:
            self.assertEqual(snapshot.execute("SELECT value FROM sample").fetchall(), [(2,)])

    def test_recovery_fills_missing_rows_without_replacing_live_history(self):
        start, _, sessions = history.window(NOW, 2)
        with writer(self.root) as db, patch.object(backfill, "_archived", return_value=[]):
            with db:
                history.save(db, [("vix", sessions[-1], 20, "live", "close")])
            public = [("vix", day, 10, "historical", "close") for day in sessions]
            for expected in (1, 0):
                _, inserted = backfill.apply(self.root, db, NOW, start, sessions, public, None, missing_only=True)
                self.assertEqual(inserted, expected)
            self.assertEqual([tuple(row) for row in db.execute(
                "SELECT value, source FROM metric_eod ORDER BY session"
            )], [(10, "historical"), (20, "live")])

    def test_live_collector_applies_prepared_recovery_once(self):
        start, end, sessions = history.window(NOW, 2)
        stop = Event()
        prepared = Event()
        applied = Event()
        original_apply = backfill.apply

        def prepare(*args):
            prepared.set()
            return NOW, start, end, sessions, [("vix", end, 20, "historical", "close")]

        def apply(*args, **kwargs):
            result = original_apply(*args, **kwargs)
            applied.set()
            return result

        def halt_when_applied(_delay):
            self.assertTrue(prepared.wait(2))
            if applied.is_set():
                stop.set()

        with patch.object(collector, "datetime", wraps=datetime) as clock, \
                patch.object(collector, "_sync_calendar"), \
                patch.object(collector, "research_enabled", return_value=False), \
                patch.object(collector, "refresh") as live, \
                patch.object(recovery, "prepare", side_effect=prepare) as prepare_job, \
                patch.object(backfill, "apply", side_effect=apply) as apply_job, \
                patch.object(stop, "wait", side_effect=halt_when_applied):
            clock.now.return_value = NOW
            collector.run(self.root, None, 900, recover_history=True, stop=stop)
        live.assert_called_once()
        prepare_job.assert_called_once()
        apply_job.assert_called_once()
        self.assertEqual(history.read_history(self.root, NOW, "vix", 2)["rows"][0]["value"], 20)

    def test_collector_retries_busy_writer_but_once_fails_fast(self):
        stop = Event()
        with ExitStack() as busy, patch.object(collector, "_sync_calendar"), \
                patch.object(collector, "research_enabled", return_value=False), \
                patch.object(collector, "refresh") as refresh:
            busy.enter_context(writer(self.root))
            with self.assertRaises(BlockingIOError):
                collector.run(self.root, None, 900, once=True)

            def release_or_stop(delay):
                if refresh.called:
                    stop.set()
                else:
                    self.assertEqual(delay, 10)
                    busy.close()

            with patch.object(stop, "wait", side_effect=release_or_stop) as wait:
                collector.run(self.root, None, 900, stop=stop)
            self.assertEqual(wait.call_count, 2)
            refresh.assert_called_once()

    def test_sigterm_rolls_back_open_write_and_releases_collector_lock(self):
        script = """
import sys
import time
from radar import collector
from radar.__main__ import main

def refresh(db, *args, **kwargs):
    with db:
        db.execute("INSERT INTO publication VALUES (1, '{}')")
        print('writing', flush=True)
        time.sleep(60)

collector.refresh = refresh
collector._sync_calendar = lambda *args: None
collector.research_enabled = lambda: False
sys.argv = ['radar', '--data', sys.argv[1], 'collect']
main()
"""
        with subprocess.Popen([sys.executable, "-c", script, str(self.root)],
                              cwd=Path(__file__).resolve().parents[1], stdout=subprocess.PIPE) as process:
            try:
                with selectors.DefaultSelector() as ready:
                    ready.register(process.stdout, selectors.EVENT_READ)
                    self.assertTrue(ready.select(5), "collector did not begin writing")
                self.assertEqual(process.stdout.readline().strip(), b"writing")
                process.terminate()
                self.assertEqual(process.wait(5), 0)
            finally:
                if process.poll() is None:
                    process.kill()
        with writer(self.root) as db, collector_lifetime(self.root):
            self.assertEqual(db.execute("SELECT id FROM publication").fetchall(), [])


if __name__ == "__main__":
    unittest.main()
