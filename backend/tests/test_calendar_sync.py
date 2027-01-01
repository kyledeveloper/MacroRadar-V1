"""Exercise source validation, version retention and the daily refresh gate."""
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from urllib.error import HTTPError
from unittest.mock import patch

from radar import backfill
from radar.application import dashboard
from radar.collector import refresh
from radar.core.rates import RateCurve
from radar.data.history import read_history, save, window
from radar.data.store import publish, writer

from radar.macro import calendar_sources as sources, calendar_sync, release_calendar
from radar.macro.observations import release_reading


class CalendarSyncTests(unittest.TestCase):
    def test_publisher_formats(self):
        bls = """<table><tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>
        <tr><td>November 2027</td><td>Dec. 10, 2027</td><td>08:30 AM</td></tr></table>"""
        self.assertEqual(sources.bls(bls)[0].release_at.isoformat(), "2027-12-10T08:30:00-05:00")
        bea = ("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nSUMMARY:Personal Income and Outlays\\, June\r\n"
               "  2027\r\nDTSTART:20270729T123000Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
        reading = sources.bea(bea)[0]
        self.assertEqual(reading.period.isoformat(), "2027-06-01")
        self.assertEqual(reading.release_at.isoformat(), "2027-07-29T08:30:00-04:00")

    def test_partial_sync_extends_validated_series_and_keeps_versions(self):
        now = datetime.fromisoformat("2027-12-29T12:00:00-05:00")
        during = datetime.fromisoformat("2028-01-04T12:00:00-05:00")
        calls = []

        def fetch(url):
            calls.append(url)
            if url == sources.FED:
                return b"<pre>\nJanuary 2028  14-January-2028\n</pre>"
            raise HTTPError(url, 403, "Forbidden", None, None)

        with TemporaryDirectory() as folder:
            root = Path(folder)
            result = calendar_sync.sync(root, now, fetch=fetch)
            self.assertEqual(result["results"]["industrial"]["status"], "updated")
            self.assertEqual(result["results"]["cpi"]["status"], "rejected")
            active = release_calendar.load_for(root)
            self.assertEqual(active.version, result["version"])
            self.assertFalse(active.expired(during, "ip"))
            self.assertTrue(active.expired(during, "cpi"))
            self.assertEqual(active.event_for("ip").releases[-1].release_date, "2028-01-14")
            self.assertIsNone(calendar_sync.sync(root, now, fetch=fetch))
            self.assertEqual(len(calls), sum(map(len, calendar_sync.PROVIDERS.values())))

            def gap(url):
                return b"<pre>\nMarch 2028  16-March-2028\n</pre>" if url == sources.FED else b""
            rejected = calendar_sync.sync(root, during, fetch=gap)
            self.assertEqual(rejected["results"]["industrial"]["status"], "rejected")
            self.assertEqual(release_calendar.load_for(root).version, active.version)
            with sqlite3.connect(root / release_calendar.SYNC_DB) as db:
                versions = db.execute("SELECT version FROM calendar_versions ORDER BY id").fetchall()
                audit = db.execute("SELECT results FROM calendar_sync_runs ORDER BY id").fetchall()
            self.assertEqual(versions, [("2027.2",), (active.version,)])
            self.assertEqual(len(audit), 2)
            self.assertEqual(len(json.loads(audit[0][0])["industrial"]["sources"][0]["sha256"]), 64)

    def test_restart_after_first_unrecorded_release_bridges_calendar(self):
        now = datetime.fromisoformat("2028-01-18T12:00:00-05:00")
        feed = b"<pre>\nJanuary 2028  14-January-2028\nFebruary 2028  15-February-2028\n</pre>"
        with TemporaryDirectory() as folder:
            root = Path(folder)
            result = calendar_sync.sync(root, now, fetch=lambda url: feed if url == sources.FED else b"")
            self.assertEqual(result["results"]["industrial"]["status"], "updated")
            calendar = release_calendar.load_for(root)
            self.assertFalse(calendar.expired(now, "ip"))
            current, following = calendar.release_for("ip", now)
            self.assertEqual((current.release_date, following.release_date), ("2028-01-14", "2028-02-15"))

    def test_delayed_cpi_uses_fallback_and_refreshes_dashboard_schedule(self):
        now = datetime.fromisoformat("2027-01-14T06:00:00-05:00")
        previous = datetime.fromisoformat("2027-01-12T06:00:00-05:00")
        bundled = release_calendar.load()
        fallback = sources.BLS_TEXT_READER + sources.BLS_CPI

        def fetch(url):
            if url != fallback:
                raise HTTPError(url, 403, "Forbidden", None, None)
            return (f"URL Source: {sources.BLS_CPI}\n\n"
                    "| Reference Month | Release Date | Release Time |\n"
                    "| --- | --- | --- |\n"
                    "| December 2026 | Jan. 15, 2027 | 08:30 AM |\n").encode()

        readings = {}
        for key in ("cpi", "cape"):
            actual, following = bundled.release_for(key, previous)
            readings[key] = release_reading(
                previous, "fixture", actual.release_date, 3.5, following.release_at,
                reference_period=actual.period.isoformat(), calendar_version=bundled.version)
        with TemporaryDirectory() as folder:
            root = Path(folder)
            with writer(root) as db:
                publish(db, previous, readings)
            result = calendar_sync.sync(root, now, fetch=fetch)
            cpi = result["results"]["cpi"]
            self.assertEqual(cpi["status"], "updated")
            self.assertIn("403", cpi["sources"][0]["error"])
            self.assertEqual(cpi["sources"][1]["url"], fallback)
            metrics = dashboard(root, now)["metrics"]
            self.assertEqual(metrics["cape"]["status"], "fresh")
            self.assertEqual(metrics["cpi"]["status"], "fresh")
            self.assertEqual(metrics["cpi"]["next_release_at"], "2027-01-15T08:30:00-05:00")
            after = dashboard(root, datetime.fromisoformat(metrics["cpi"]["next_release_at"]))["metrics"]["cpi"]
            self.assertEqual(after["status"], "stale")
            self.assertEqual(after["next_release_at"], metrics["cpi"]["next_release_at"])

    def test_confirmed_live_release_date_cannot_be_rescheduled(self):
        now = datetime.fromisoformat("2027-01-14T06:00:00-05:00")
        confirmed = now - timedelta(days=1)
        moved = release_calendar.Release(date(2026, 12, 1), now + timedelta(days=1))
        old = [{"period": "2026-12-01", "release_at": confirmed.isoformat()}]
        with self.assertRaisesRegex(ValueError, "recorded live release"):
            calendar_sync._merge(old, [moved], now, {confirmed.date().isoformat()})

    def test_deploying_a_new_bundle_replaces_old_rules_and_preserves_extensions(self):
        now = datetime.fromisoformat("2027-12-29T06:00:00-05:00")

        def fetch(url):
            return b"<pre>\nJanuary 2028  14-January-2028\n</pre>" if url == sources.FED else b""

        with TemporaryDirectory() as folder:
            root = Path(folder)
            calendar_sync.sync(root, now, fetch=fetch)
            old = release_calendar.load_for(root)
            bundle = json.loads(release_calendar.DEFAULT_PATH.read_text())
            bundle.update(version="2028.1", valid_through="2028-12-31")
            event = next(item for item in bundle["events"] if item["id"] == "cape")
            event["releases"].append({"period": "2027-12-01", "release_at": "2028-01-01T12:00:00-05:00"})
            path = root / "bundle.json"
            path.write_text(json.dumps(bundle))
            with patch.object(release_calendar, "DEFAULT_PATH", path):
                active = release_calendar.load_for(root)
                self.assertNotEqual(active.version, old.version)
                self.assertEqual(active.valid_through, date(2028, 12, 31))
                self.assertEqual(active.event_for("cape").releases[-1].release_date, "2028-01-01")
                self.assertEqual(active.event_for("ip").releases[-1].release_date, "2028-01-14")
                result = calendar_sync.sync(root, now, force=True, fetch=lambda url: b"")
                self.assertEqual(result["version"], active.version)
                self.assertEqual(release_calendar.load_for(root).version, active.version)

    def test_sync_rechecks_live_evidence_after_download(self):
        now = datetime.fromisoformat("2027-01-13T08:29:59-05:00")
        published = now + timedelta(seconds=1)
        live = release_reading(published, "FRED CPIAUCSL", "2027-01-13", 3,
                               datetime.fromisoformat("2027-02-11T08:30:00-05:00"),
                               reference_period="2026-12-01", calendar_version="2027.2")
        with TemporaryDirectory() as folder:
            root = Path(folder)

            def fetch(url):
                if url != sources.BLS_CPI:
                    return b""
                with writer(root) as db:
                    publish(db, published, {"cpi": live})
                return (b"<table><tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>"
                        b"<tr><td>December 2026</td><td>Jan. 15, 2027</td><td>08:30 AM</td></tr></table>")

            result = calendar_sync.sync(root, now, fetch=fetch)
            self.assertEqual(result["results"]["cpi"]["status"], "rejected")
            self.assertIn("recorded live release", result["results"]["cpi"]["error"])
            self.assertEqual(dashboard(root, published)["metrics"]["cpi"]["status"], "fresh")

    def test_collector_revalidates_a_reading_fetched_before_sync(self):
        previous = datetime.fromisoformat("2027-01-13T08:29:59-05:00")
        now = previous + timedelta(seconds=1)
        old = release_reading(now, "FRED CPIAUCSL", "2027-01-13", 3,
                              datetime.fromisoformat("2027-02-11T08:30:00-05:00"),
                              reference_period="2026-12-01", calendar_version="2027.2")

        def fetch(url):
            if url == sources.BLS_CPI:
                return (b"<table><tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>"
                        b"<tr><td>December 2026</td><td>Jan. 15, 2027</td><td>08:30 AM</td></tr></table>")
            return b""

        with TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertEqual(calendar_sync.sync(root, previous, fetch=fetch)["results"]["cpi"]["status"],
                             "updated")
            with writer(root) as db, patch("radar.collector.macro.collect",
                                           return_value=(RateCurve(), {"cpi": old})), \
                 patch("radar.collector.collect_spy", return_value={}):
                refresh(db, root, now, include_pool=False)
            self.assertEqual(read_history(root, now, "cpi", 30)["rows"], [])
            self.assertEqual(dashboard(root, now)["metrics"]["cpi"]["next_release_at"],
                             "2027-01-15T08:30:00-05:00")

    def test_bls_cancellation_advances_the_next_release(self):
        now = datetime.fromisoformat("2027-01-12T06:00:00-05:00")
        confirmed = release_calendar.load().event_for("cpi").releases
        previous, cancelled, following = [entry for entry in confirmed
                                          if date(2026, 11, 1) <= entry.period <= date(2027, 1, 1)]
        new_following = release_calendar.Release(following.period, following.release_at + timedelta(days=1))
        old = [{"period": item.period.isoformat(), "release_at": item.release_at.isoformat()}
               for item in (previous, cancelled, following)]
        explicit = sources.bls("""<table>
            <tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>
            <tr><td>December 2026</td><td colspan="2">Cancelled</td></tr>
            <tr><td>January 2027</td><td>Feb. 12, 2027</td><td>08:30 AM</td></tr></table>""")
        for releases in ([previous, new_following], explicit):
            rows, _, cancelled_periods = calendar_sync._merge(old, releases, now, infer_cancellations=True)
            self.assertEqual(cancelled_periods, ["2026-12-01"])
            self.assertEqual([row["period"] for row in rows], ["2026-11-01", "2027-01-01"])
            self.assertEqual(rows[-1]["release_at"], new_following.release_at.isoformat())
            with self.assertRaisesRegex(ValueError, "recorded live release"):
                calendar_sync._merge(old, releases, now, {cancelled.release_date}, infer_cancellations=True)
        partial, _, _ = calendar_sync._merge(old, [new_following], now, infer_cancellations=True)
        self.assertEqual(partial[1], old[1])

    def test_monthly_backfill_projects_one_row_after_release_moves(self):
        now = datetime.fromisoformat("2027-01-16T12:00:00-05:00")

        def fred(source, label, call, *args):
            return {"2025-12-01": 300, "2026-12-01": 309} if label == "CPIAUCSL" else {}

        def fetch(url):
            if url != sources.BLS_CPI:
                return b""
            return (b"<table><tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>"
                    b"<tr><td>December 2026</td><td>Jan. 15, 2027</td><td>08:30 AM</td></tr></table>")

        with TemporaryDirectory() as folder, patch.object(backfill, "_limited_fetcher", return_value=fred):
            root = Path(folder)
            # Simulate a database also carrying a legacy date-keyed row.
            with writer(root) as db, db:
                save(db, [("cpi", "2027-01-13", 3.0, "legacy", "revised")])
            backfill.run(root, now, 30, v2_only=True)
            self.assertEqual([r["session"] for r in read_history(root, now, "cpi", 30)["rows"]],
                             ["2027-01-13"])
            self.assertEqual(calendar_sync.sync(root, now, fetch=fetch)["results"]["cpi"]["status"],
                             "updated")
            self.assertEqual(read_history(root, now, "cpi", 30)["rows"], [])
            start, _, sessions = window(now, 30)
            rows = backfill._macro_rows(start, sessions, fred, now=now, calendar_root=root)
            with writer(root) as db:
                for expected in (1, 0):
                    _, added = backfill.apply(root, db, now, start, sessions, rows, None, missing_only=True)
                    self.assertEqual(added, expected)
            self.assertEqual([r["session"] for r in read_history(root, now, "cpi", 30)["rows"]],
                             ["2027-01-15"])
            _, _, _, counts = backfill.run(root, now, 30, v2_only=True)
            self.assertEqual(counts["cpi"], 1)
            self.assertEqual([r["session"] for r in read_history(root, now, "cpi", 30)["rows"]],
                             ["2027-01-15"])
            with sqlite3.connect(root / "radar.sqlite3") as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM metric_monthly WHERE metric='cpi'").fetchone()[0], 1)

    def test_older_fallback_cannot_restore_officially_cancelled_period(self):
        first = datetime.fromisoformat("2027-01-12T06:00:00-05:00")
        next_day = first + timedelta(days=1)
        cancelled = (b"<table><tr><th>Reference Month</th><th>Release Date</th><th>Release Time</th></tr>"
                     b"<tr><td>December 2026</td><td>Cancelled</td><td></td></tr>"
                     b"<tr><td>January 2027</td><td>Feb. 11, 2027</td><td>08:30 AM</td></tr></table>")
        restored = cancelled.replace(b"Cancelled</td><td></td>", b"Jan. 13, 2027</td><td>08:30 AM</td>")
        cached_text = (f"URL Source: {sources.BLS_CPI}\n\n"
                       "| Reference Month | Release Date | Release Time |\n"
                       "| --- | --- | --- |\n"
                       "| December 2026 | Jan. 13, 2027 | 08:30 AM |\n"
                       "| January 2027 | Feb. 11, 2027 | 08:30 AM |\n").encode()
        with TemporaryDirectory() as folder:
            root = Path(folder)
            calendar_sync.sync(root, first, fetch=lambda url: cancelled if url == sources.BLS_CPI else b"")
            fallback = sources.BLS_TEXT_READER + sources.BLS_CPI
            calendar_sync.sync(root, next_day, fetch=lambda url: cached_text if url == fallback else b"")
            self.assertEqual(release_calendar.load_for(root).release_for("cpi", next_day)[1].release_date,
                             "2027-02-11")

            # Remove the new metadata to exercise recovery from an older database.
            with sqlite3.connect(root / release_calendar.SYNC_DB) as db:
                version_id, encoded = db.execute(
                    "SELECT id, document FROM calendar_versions ORDER BY id DESC LIMIT 1").fetchone()
                raw = json.loads(encoded)
                for event in raw["events"]:
                    event.pop("cancelled_periods", None)
                db.execute("UPDATE calendar_versions SET document=? WHERE id=?", (json.dumps(raw), version_id))
            calendar_sync.sync(root, next_day, force=True, fetch=lambda url: cached_text if url == fallback else b"")
            self.assertEqual(release_calendar.load_for(root).release_for("cpi", next_day)[1].release_date,
                             "2027-02-11")

            bundle = json.loads(release_calendar.DEFAULT_PATH.read_text())
            bundle["version"] = "2027.3"
            path = root / "new-bundle.json"
            path.write_text(json.dumps(bundle))
            with patch.object(release_calendar, "DEFAULT_PATH", path):
                self.assertEqual(release_calendar.load_for(root).release_for("cpi", next_day)[1].release_date,
                                 "2027-02-11")

            # A publisher can confirm reinstatement by serving the row directly.
            calendar_sync.sync(root, next_day, force=True, fetch=lambda url: restored if url == sources.BLS_CPI else b"")
            self.assertEqual(release_calendar.load_for(root).release_for("cpi", next_day)[1].release_date,
                             "2027-01-13")
