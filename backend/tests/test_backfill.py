"""Offline backfill scheduling and persistence contracts."""
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
import time
import unittest
from unittest.mock import patch

from radar import backfill
from radar.data.history import read_history


NOW = datetime.fromisoformat("2026-10-09T18:00:00-04:00")
SESSIONS = ["2026-10-08", "2026-10-09"]


class BackfillTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_backfill_preserves_historical_membership(self):
        from radar.data.store import writer
        from radar.equities import store
        day = SESSIONS[-1]
        with writer(self.root) as db:
            store.initialize(db)
            store.pool_record(db, "Custom", day, ["AAPL", "MSFT"], NOW, None)
            store.save_breadth(db, "AAPL", day, [101] + [100]*49, "fixture")
            store.save_breadth(db, "MSFT", day, [99] + [100]*49, "fixture")
            store.save_breadth(db, "AAPL", SESSIONS[0], [101] + [100]*49, "fixture")
        with patch.object(backfill, "_public", return_value=[]):
            backfill.run(self.root, NOW, 2, ["AAPL"])
            backfill.run(self.root, NOW, 2, ["MSFT"])
        rows = read_history(self.root, NOW, "breadth", 2)["rows"]
        self.assertEqual([(row["session"], row["value"]) for row in rows], [(day, 50)])

    def test_source_limit_and_partial_failure(self):
        lock = Lock()
        active = {source: 0 for source in ("cboe", "treasury", "yahoo", "fred")}
        peak = active.copy()

        def fetch(label, call, *args):
            source = ("cboe" if label.startswith("P/C") or label in ("VIX", "VIX3M", "SKEW", "VVIX")
                      else "treasury" if label.startswith("daily_treasury")
                      else "fred" if label == "HY OAS" else "yahoo")
            with lock:
                active[source] += 1
                peak[source] = max(peak[source], active[source])
            try:
                time.sleep(.005)
                if source == "treasury":
                    return {}  # One source may fail without losing the others.
                if label.startswith("P/C"):
                    return 1.0
                if source == "cboe":
                    return {day: 20.0 for day in SESSIONS}
                return {}
            finally:
                with lock:
                    active[source] -= 1

        with patch.object(backfill, "_fetch", side_effect=fetch), \
             patch.object(backfill, "_archived", return_value=[]):
            _, _, _, counts = backfill.run(self.root, NOW, 2)
        self.assertTrue(all(count <= 2 for count in peak.values()), peak)
        self.assertGreaterEqual(peak["cboe"], 2)
        self.assertEqual(counts["vix"], 2)
        self.assertEqual(read_history(self.root, NOW, "vix", 2)["rows"][0]["value"], 20.0)
        self.assertEqual(read_history(self.root, NOW, "pc", 2)["rows"][0]["value"], 1.0)
        self.assertEqual(read_history(self.root, NOW, "rate10", 2)["rows"], [])

    def test_run_uses_completed_trading_sessions(self):
        monday = datetime.fromisoformat("2026-10-19T18:00:00-04:00")
        with patch.object(backfill, "_public", return_value=[]) as public, \
             patch.object(backfill, "_archived", return_value=[]):
            start, end, expected, counts = backfill.run(self.root, monday, 4)
        self.assertEqual((start, end, expected, counts), ("2026-10-16", "2026-10-19", 2, {}))
        self.assertEqual(public.call_args.args[2], ["2026-10-16", "2026-10-19"])

    def test_macro_v2_backfill_aligns_release_weekly_and_daily_sessions(self):
        sessions = ["2026-09-01", "2026-09-04", "2026-09-08", "2026-09-11",
                    "2026-10-02", "2026-10-09"]

        def fetch(source, label, call, *args):
            if label == "T10YIE":
                return {"2026-09-04": 2.3, "2026-10-09": 2.4}
            if label == "UNRATE":
                return {"2025-08-01": 4.1, "2026-08-01": 4.2, "2026-09-01": 4.2}
            if label == "ICSA":
                return {"2026-09-05": 220.0}
            if label == "NFCI":
                return {"2026-09-04": -0.4}
            if label == "DX-Y.NYB":
                return {date(2026, 9, 4): 95.0}
            return {}

        rows = backfill._macro_rows("2026-09-01", sessions, fetch, now=NOW)
        by_key = {}
        for key, day, value, source, quality, *reference in rows:
            if key == "unrate":
                self.assertTrue(reference)
            by_key.setdefault(key, {})[day] = (value, quality)
        self.assertEqual(by_key["be10"]["2026-09-04"][0], 2.3)
        self.assertEqual(by_key["be10"]["2026-10-09"][0], 2.4)
        self.assertEqual(by_key["unrate"]["2026-09-04"][0], 4.2)
        self.assertEqual(by_key["unrate"]["2026-10-02"][0], 4.2)
        self.assertNotIn("2026-10-14", by_key["unrate"])
        self.assertEqual(by_key["claims"], {"2026-09-10": (220.0, "revised")})
        self.assertEqual(by_key["nfci"], {"2026-09-10": (-0.4, "revised")})
        self.assertEqual(by_key["dxy"]["2026-09-04"][0], 95.0)


if __name__ == "__main__":
    unittest.main()
