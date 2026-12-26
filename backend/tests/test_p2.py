import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from radar.application import dashboard
from radar.core.rates import RateCurve
from radar.data.spy import Chain, Row, calculate
from radar.data.store import publish, read, writer

NOW = datetime.fromisoformat("2026-10-09T19:31:00Z")


class P2Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "cash.json"
        self.chain = Chain([Row("2026-11-20", side, 100, 3, 3.1, oi)
                            for side, oi in [("C", 10000), ("P", 5000)]],
                           100, NOW, "fixture", "2026-10-08")
        self.rates = RateCurve({1:.04}, asof="2026-10-08")
        self.calendar = dict(symbol="SPY", known_at="2026-10-08T12:00:00Z", source="fixture",
                             covered_from="2026-10-08", covered_through="2026-11-20", events=[])
        env = patch.dict(os.environ, {"RADAR_SPY_DIVIDENDS": str(self.path)})
        env.start()
        self.addCleanup(env.stop)

    def test_calendar_fails_closed_and_baseline_is_unchanged(self):
        baseline = calculate(self.chain, self.rates)
        self.assertEqual(baseline["gex"]["american"]["status"], "invalid_calendar")
        for change in (dict(known_at="2026-10-10T00:00:00Z"), dict(covered_from="2026-10-10"),
                       dict(covered_through="2026-11-19"), dict(events=None), dict(source=""),
                       dict(events=[dict(ex_date="2026-10-14", payable_date="2026-10-13", amount=1)])):
            self.path.write_text(json.dumps(dict(self.calendar, **change)))
            self.assertEqual(calculate(self.chain, self.rates), baseline)
        self.path.write_text(json.dumps(self.calendar))
        result = calculate(self.chain, self.rates)
        model = result["gex"].pop("american")
        baseline["gex"].pop("american")
        self.assertEqual(result, baseline)
        self.assertEqual(model["matched"], 2)
        self.assertEqual(model["black76"], result["gex"]["value"])
        self.assertIsNotNone(model["difference"])

    def test_same_sides_only(self):
        self.path.write_text(json.dumps(dict(self.calendar, events=[
            dict(ex_date="2026-10-14", payable_date="2026-10-22", amount=.7)])))
        self.chain.rows[1] = Row("2026-11-20", "P", 100, None, None, 5000)
        model = calculate(self.chain, self.rates)["gex"]["american"]
        self.assertEqual((model["matched"], model["total"]), (1, 2))
        self.assertEqual(model["excluded"]["no_quote"], 1)

    def test_publication_is_atomic_and_first_availability_is_immutable(self):
        book = calculate(self.chain, self.rates)
        self.assertEqual(dashboard(self.root, NOW)["study"]["observations"], 0)
        later = NOW + timedelta(minutes=2)
        with writer(self.root) as db:
            publish(db, NOW, book)
            publish(db, later, book)
            publish(db, later, {"gex":dict(status="unavailable", value=None)})
            self.assertEqual(dashboard(self.root, later)["study"]["observations"], 1)
            self.assertEqual(dashboard(self.root, later, "demo")["study"]["observations"], 0)
            self.assertEqual(db.execute("SELECT published_at FROM spy_observations").fetchone()[0], NOW.isoformat())
            before = read(self.root)
            db.execute("CREATE TRIGGER fail BEFORE INSERT ON publication BEGIN SELECT RAISE(ABORT,'fail'); END")
            with self.assertRaises(sqlite3.IntegrityError):
                publish(db, later, {"gex":dict(book["gex"], observed_at=later.isoformat(), valuation_at=later.isoformat())})
            self.assertEqual(read(self.root), before)
            self.assertEqual(db.execute("SELECT count(*) FROM spy_observations").fetchone()[0], 1)

    def test_sip_price_survives_failed_option_inventory(self):
        from radar.collector import refresh
        day2 = NOW + timedelta(days=3)
        book = calculate(self.chain, self.rates)
        book["gex"]["source"] = "Alpaca OPRA / SIP"
        quote = {"SPY": {"bp": 101, "ap": 103, "t": day2.isoformat()}}
        with writer(self.root) as db:
            publish(db, NOW, book)
            with patch.dict(os.environ, RADAR_SPY_SOURCE="opra", APCA_API_KEY_ID="test",
                            APCA_API_SECRET_KEY="test"), patch("radar.collector.macro.collect",
                            return_value=(self.rates, {})), patch("radar.data.http.get",
                            side_effect=[json.dumps({"quotes": quote}).encode(), TimeoutError()]):
                refresh(db, self.root, day2, include_pool=False)
        result = dashboard(self.root, day2 + timedelta(minutes=1))
        self.assertEqual(result["metrics"]["gex"]["status"], "stale")
        self.assertEqual(result["study"]["groups"][0]["positive"], 1)

    def test_reader_during_publication_and_outside_window(self):
        book = calculate(self.chain, self.rates)
        with writer(self.root) as db:
            publish(db, NOW, {})
            self.assertEqual(dashboard(self.root, NOW)["study"]["observations"], 0)
            views = []
            def check_reader():
                views.append(dashboard(self.root, NOW)["study"]["observations"])
                return 1
            db.create_function("observer", 0, check_reader)
            db.execute("CREATE TRIGGER observe BEFORE INSERT ON publication BEGIN SELECT observer(); END")
            publish(db, NOW, book)
            self.assertEqual(views, [0])
            later = NOW + timedelta(hours=1)
            publish(db, later, {"gex":dict(book["gex"], valuation_at=later.isoformat())})
        study = dashboard(self.root, later)["study"]
        self.assertEqual(study["excluded"]["outside_window"], 1)
        self.assertEqual(study["observations"], 2)
