from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from radar.api import response
from radar.data.history import read_history
from radar.data.history import publication_rows
from radar.data.store import publish, writer


NOW = datetime.fromisoformat("2026-12-24T13:20:00-05:00")
DAY = "2026-12-24"


def point(value, observed=DAY, **extra):
    return dict(dict(value=value, source="Test feed", observed_at=observed, status="fresh"), **extra)


class MetricHistoryTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def read(self, key):
        return read_history(self.root, NOW, key, 30)["rows"]

    def test_persists_only_completed_eod_rows_and_no_missing_overwrite(self):
        with writer(self.root) as db:
            publish(db, NOW.replace(minute=5), {"vix": point(20)})
            publish(db, NOW, {"ratio": point(1, DAY + "T12:00:00-05:00"),
                              "vrp": point(1, eod=False), "vix3m": point(18),
                              "move": point(100, eod=True), "spread": point(0),
                              "vix": point(22, DAY + "T13:05:00-05:00")})
            publish(db, NOW, {"vix3m": point(None, status="unavailable")})
        self.assertEqual(self.read("vix3m")[0]["value"], 18)
        self.assertEqual(self.read("move")[0]["session"], DAY)
        self.assertEqual(self.read("spread")[0]["value"], 0)
        for key in ("vix", "ratio", "vrp"):
            self.assertEqual(self.read(key), [])

    def test_spy_estimate_has_distinct_quality_and_cannot_replace_close(self):
        close = DAY + "T13:00:00-05:00"
        with writer(self.root) as db:
            estimate = point(655, observed=None, valuation_at=close, source_asof=DAY,
                             source_date_conflict=False, quality="estimated", coverage_limited=True)
            publish(db, NOW, {"flip": estimate})
            self.assertEqual(self.read("flip")[0]["quality"], "estimated_limited")
            publish(db, NOW, {"flip": point(654, close, coverage_limited=False)})
            publish(db, NOW, {"flip": estimate})
        self.assertEqual(self.read("flip")[0], dict(session=DAY, value=654, source="Test feed", quality="close"))

    def test_strict_opra_intraday_sample_is_not_eod_history(self):
        at = datetime.fromisoformat("2026-10-09T16:05:00-04:00")
        sample = point(1.2, "2026-10-09T15:59:00-04:00", coverage_limited=False)
        self.assertEqual(list(publication_rows(at, {"gex": sample})), [])

    def test_read_only_endpoint_empty_range_and_demo_isolation(self):
        self.assertEqual(response("/api/v1/history", self.root, NOW, "live", "metric=unknown")[0], 400)
        self.assertEqual(response("/api/v1/history", self.root, NOW, "live", "metric=vix&days=0")[0], 400)
        self.assertEqual(response("/api/v1/history", self.root, NOW, "offline", "metric=vix")[0], 200)
        self.assertFalse((self.root / "radar.sqlite3").exists())
        with writer(self.root) as db:
            publish(db, NOW, {"vix": point(20)})
        _, body = response("/api/v1/history", self.root, NOW, "demo", "metric=vix&days=90")
        data = json.loads(body)
        self.assertIn(DAY, data["sessions"])
        self.assertEqual(data["rows"], [])
