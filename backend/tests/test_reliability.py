from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from radar import api, backfill, collector, monitor, quality, recovery
from radar.core.rates import RateCurve
from radar.data import history
from radar.data.store import writer, publish, read, collector_lifetime

NOW = datetime.fromisoformat("2026-10-09T19:45:00-04:00")


def reading(value, day="2026-10-09"):
    return dict(status="fresh", value=value, observed_at=day, source="fixture", reason=None)


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_hold_and_recover_without_poisoning_curve_or_history(self):
        old = {"rate10": reading(4.25, "2026-10-08")}
        curve = RateCurve({10: .00425}, asof="2026-10-09")
        bad = {"rate10": reading(.425), "spread": reading(-380), "gold": reading(3100)}
        with writer(self.root) as db, patch.object(collector, "collect_spy", return_value={}) as spy, \
                patch.object(collector.macro, "collect", return_value=(curve, bad)):
            publish(db, NOW, old)
            collector.refresh(db, self.root, NOW, previous=old, include_pool=False)
            self.assertTrue(spy.call_args.args[2].is_fallback)
            metrics = read(self.root)["metrics"]
            self.assertEqual(metrics["rate10"]["value"], 4.25)
            self.assertEqual(metrics["spread"]["reason"], "quality_review")
            self.assertEqual(metrics["gold"]["status"], "fresh")
            self.assertEqual(db.execute("SELECT count(*) FROM quality_events").fetchone()[0], 1)
            self.assertEqual(len(history.read_history(self.root, NOW, "rate10", 30)["rows"]), 1)
            ok, held = quality.screen(db, NOW, {"rate10":reading(4.2)}, metrics)
            self.assertFalse(held)

    def test_backfill_does_not_bypass_checks(self):
        rows = [("gold", "2026-10-08", 3200, "test", "close"), ("gold", "2026-10-09", 1600, "test", "close")]
        with writer(self.root) as db:
            backfill.apply(self.root, db, NOW, "2026-10-08", ["2026-10-08","2026-10-09"], rows, None, v2_only=True)
        self.assertEqual([r["value"] for r in history.read_history(self.root, NOW, "gold", 30)["rows"]], [3200])

    def test_liveness_and_readiness_are_independent(self):
        self.assertEqual(api.response("/health", self.root, NOW, "live")[0], 200)
        self.assertEqual(api.response("/health/collector", self.root, NOW, "live")[0], 503)
        self.assertEqual(api.response("/health/data", self.root, NOW, "live")[0], 503)
        self.assertFalse(list(self.root.iterdir()))
        with collector_lifetime(self.root) as record:
            record(NOW)
            self.assertEqual(api.response("/health/collector", self.root, NOW, "live")[0], 200)

    def test_weekend_and_optional_data(self):
        now = datetime.fromisoformat("2026-10-10T14:00:00-04:00")
        report = dict(mode="live", pool={}, metrics={"gold":reading(3200), "hy":reading(300,"2026-10-08"),
            "ivr":dict(status="unavailable", reason="missing_credentials")})
        health = monitor.data_health(self.root, now, report)
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["metrics"]["ivr"]["state"], "limited")
        gaps = monitor.audit(self.root, now)["gaps"]
        self.assertNotIn("2026-10-10", gaps["gold"]["days"])
        self.assertNotIn("2026-10-09", gaps["hy"]["days"])
        self.assertLess(len(gaps["claims"]["days"]), 6)

    def test_restore_is_isolated_and_rejects_broken_snapshots(self):
        with writer(self.root) as db:
            publish(db, NOW, {"gold": reading(3200)})
        recovery.backup(self.root, NOW, Event())
        self.assertEqual(recovery.verify(self.root, NOW)["status"], "ok")
        next((self.root / "backups").glob("radar-*.sqlite3")).write_bytes(b"broken")
        import sqlite3
        with self.assertRaises(sqlite3.DatabaseError):
            recovery.prepare(self.root, NOW, Event())
        self.assertEqual(json.loads((self.root / "backup-check.json").read_text())["status"], "failed")
        self.assertEqual(read(self.root)["metrics"]["gold"]["value"], 3200)

    def test_local_alert_deduplication_and_recovery(self):
        state = {"metrics":{"gold":{"state":"review"}}, "backup":{}}
        with patch.dict("os.environ", {"RADAR_LOCAL_ALERTS":"0"}), patch("radar.monitor.write_state") as save:
            from radar.macro.observations import write_state
            save.side_effect = write_state
            monitor.notify(self.root, NOW, state)
            monitor.notify(self.root, NOW, state)
            state["metrics"]["gold"]["state"] = "ok"
            monitor.notify(self.root, NOW, state)
            self.assertEqual(save.call_count, 2)
            self.assertEqual(save.call_args.args[1]["issues"], [])

    def test_host_backoff_recovers_and_is_isolated(self):
        from radar.data import http
        from urllib.error import URLError
        with patch.object(http, "_cooldowns", {}), patch.object(http.time, "monotonic") as clock, \
                patch.object(http, "_fetch", side_effect=[TimeoutError(), b"other", TimeoutError(), b"ok"]) as fetch:
            clock.return_value = 100
            with self.assertRaises(TimeoutError):
                http.get("https://a.invalid/one")
            self.assertEqual(http.get("https://b.invalid/one"), b"other")
            with self.assertRaises(URLError):
                http.get("https://a.invalid/two")
            clock.return_value = 111
            with self.assertRaises(TimeoutError):
                http.get("https://a.invalid/one")
            clock.return_value = 130
            with self.assertRaises(URLError):
                http.get("https://a.invalid/two")
            clock.return_value = 131
            self.assertEqual(http.get("https://a.invalid/one"), b"ok")
            self.assertEqual(fetch.call_count, 4)

    def test_secondary_matching_conflicting_and_unavailable(self):
        from radar.macro import secondary
        with writer(self.root) as db, patch.object(secondary.markets, "fred_series") as series:
            series.return_value = {"2026-10-09":65}
            good = secondary.vix(NOW, reading(65))
            old = {"vix":reading(18, "2026-10-08")}
            self.assertEqual(quality.screen(db, NOW, {"vix":good}, old)[1], set())
            bad = secondary.vix(NOW, reading(64))
            self.assertEqual(quality.screen(db, NOW, {"vix":bad}, {})[1], {"vix", "ratio", "vrp"})
            rows = [("vix", "2026-10-09", 64, "fixture", "close")]
            self.assertEqual(quality.screen_history(db, NOW, rows), [])
            _, still_held = quality.screen(db, NOW, {"vix":reading(64)}, {})
            self.assertIn("vix", still_held)
            quality.screen(db, NOW, {"vix":good}, old)
            self.assertEqual(quality.screen_history(db, NOW, rows), rows)
            missing = dict(value=None, status="unavailable")
            series.return_value = {"2026-10-08": 16}
            self.assertIs(secondary.vix(NOW, missing), missing)
            series.side_effect = [{"2026-10-09": 4.2}, {"2026-10-09": 4.1}]
            ten, slope = secondary.treasury(NOW, missing, missing)
            self.assertEqual((ten["value"], slope["value"]), (4.2, 10))
            self.assertEqual(ten["verification"], "secondary")
            series.side_effect = TimeoutError()
            primary = reading(21)
            self.assertIs(secondary.vix(NOW, primary), primary)
            series.reset_mock()
            quote = reading(21, NOW.isoformat())
            self.assertIs(secondary.vix(NOW, quote), quote)
            series.assert_not_called()

    def test_resume_after_sleep_rechecks_schedule(self):
        from datetime import timedelta
        stop = Event()
        with patch.object(collector, "datetime", wraps=datetime) as clock, \
                patch.object(collector, "_sync_calendar"), patch.object(collector, "research_enabled", return_value=False), \
                patch.object(collector, "refresh") as refresh, patch.object(collector.monitor, "notify"):
            clock.now.return_value = NOW
            def wake(delay):
                self.assertLessEqual(delay, 30)
                if refresh.call_count == 1:
                    clock.now.return_value = NOW + timedelta(hours=10)
                else:
                    stop.set()
            with patch.object(stop, "wait", side_effect=wake):
                collector.run(self.root, None, 900, stop=stop)
            self.assertEqual(refresh.call_count, 2)
            self.assertIsNot(refresh.call_args_list[0].kwargs["schedule"], refresh.call_args.kwargs["schedule"])

    def test_optional_mirror_and_missing_mount(self):
        with writer(self.root) as db:
            publish(db, NOW, {"gold": reading(3200)})
        destination = self.root / "mirror"
        with patch.dict("os.environ", {"RADAR_BACKUP_DIR": str(destination)}), \
                patch.object(backfill, "_public", return_value=[]):
            recovery.prepare(self.root, NOW, Event())
            status = self.root / "backup-check.json"
            self.assertEqual(json.loads(status.read_text())["mirror"], "failed")
            self.assertFalse(destination.exists())
            destination.mkdir()
            recovery.prepare(self.root, NOW, Event())
            self.assertEqual(json.loads(status.read_text())["mirror"], "ok")
            file = next(destination.glob("radar-*.sqlite3"))
            self.assertEqual(file.read_bytes(), (self.root / "backups" / file.name).read_bytes())

    def test_success_is_separate_from_a_completed_empty_poll(self):
        from datetime import timedelta
        from radar.data.store import collector_status
        with collector_lifetime(self.root) as record:
            record(NOW, NOW, success=True)
            later = NOW + timedelta(hours=1)
            record(later, later)
            state = collector_status(self.root, later)
            self.assertEqual(state["last_completed_at"], later.isoformat())
            self.assertEqual(state["last_success_at"], NOW.isoformat())

    def test_provider_outage_and_recovery_through_collector(self):
        from radar.macro import markets
        from test_macro_feeds import Feeds
        feed = Feeds()
        feed.missing.add("treasury.gov")
        def request(url, headers=None):
            for series, value in {"DGS10":4.03,"DGS2":4.2,"VIXCLS":20}.items():
                if "id="+series+"&" in url:
                    return f"observation_date,{series}\n2026-10-09,{value}\n".encode()
            return feed(url, headers)
        with writer(self.root) as db, patch.object(markets.http, "get", side_effect=request), \
                patch.object(collector, "collect_spy", return_value={}) as spy:
            collector.refresh(db, self.root, NOW, include_pool=False)
            self.assertTrue(spy.call_args.args[2].is_fallback)
            first = read(self.root)["metrics"]
            self.assertEqual(first["rate10"]["source"], "FRED DGS10")
            self.assertEqual(first["spread"]["value"], -17)
            feed.missing.clear()
            collector.refresh(db, self.root, NOW, include_pool=False, previous=first)
            second = read(self.root)["metrics"]
            self.assertEqual(second["rate10"]["verification"], "matched")
            self.assertFalse(spy.call_args.args[2].is_fallback)
