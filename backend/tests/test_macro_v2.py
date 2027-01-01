"""V2 macro indicators: units, release timing, calendar and storage contracts."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from radar.application import dashboard
from radar.data.history import publication_rows, read_history, save
from radar.data.store import publish, writer
from radar.macro import FeedSchedule, collect, daily_window, release_calendar
from radar.macro import markets
from radar.macro.observations import release_reading
from radar.macro.release_calendar import DEFAULT_PATH

from test_macro_feeds import DATES, NOW, Feeds


def load_calendar():
    return release_calendar.load()


class FixtureCase(unittest.TestCase):
    def setUp(self):
        cache = TemporaryDirectory()
        self.addCleanup(cache.cleanup)
        self.directory = Path(cache.name)
        self.feed = Feeds()
        transport = patch("radar.data.http.get", side_effect=self.feed)
        transport.start()
        self.addCleanup(transport.stop)


class SeriesReaderTests(unittest.TestCase):
    def test_fred_reader_validates_header_dates_and_range(self):
        with patch("radar.data.http.get", return_value=b"observation_date,WRONG\n2026-10-01,1\n"):
            with self.assertRaises(ValueError):
                markets.fred_series("T10YIE", "2026-09-01")
        with patch("radar.data.http.get", return_value=b"observation_date,T10YIE\n2026-10-01,.\n2026-10-02,2.3\n"):
            self.assertEqual(markets.fred_series("T10YIE", "2026-09-01", low=0, high=10),
                             {"2026-10-02": 2.3})
        with patch("radar.data.http.get", return_value=b"observation_date,T10YIE\n2026-10-01,99\n"):
            with self.assertRaises(ValueError):
                markets.fred_series("T10YIE", "2026-09-01", low=0, high=10)
        with patch("radar.data.http.get", return_value=b"observation_date,T10YIE\n2026-10-01,1\n2026-10-01,2\n"):
            with self.assertRaises(ValueError):
                markets.fred_series("T10YIE", "2026-09-01")
        with patch("radar.data.http.get", return_value=b"observation_date,T10YIE\n10/01/2026,1\n"):
            with self.assertRaises(ValueError):
                markets.fred_series("T10YIE", "2026-09-01")

    def test_cape_reader_ignores_blank_pe10_and_rejects_wrong_header(self):
        csv = b"Date,SP500,PE10\n2026-10-01,7400,\n2026-11-01,7410,38.37\n"
        with patch("radar.data.http.get", return_value=csv):
            self.assertEqual(markets.cape_rows(), {"2026-11-01": 38.37})
        with patch("radar.data.http.get", return_value=b"Date,SP500\n2026-11-01,7410\n"):
            with self.assertRaises(ValueError):
                markets.cape_rows()

    def test_yahoo_chart_rejects_wrong_symbol_and_skips_null_bars(self):
        meta = {"symbol": "OTHER", "regularMarketPrice": 1}
        payload = {"chart": {"result": [{"meta": meta}]}}
        with patch("radar.data.http.get", return_value=json.dumps(payload).encode()):
            with self.assertRaises(ValueError):
                markets.yahoo_chart("DX-Y.NYB")
        stamp = int(datetime(2026, 10, 9, 20, tzinfo=timezone.utc).timestamp())
        chart = {"meta": {"symbol": "GC=F"}, "timestamp": [stamp - 86400, stamp],
                 "indicators": {"quote": [{"close": [2600, None]}]}}
        chart["indicators"]["quote"][0]["close"] = [None, None]
        with patch("radar.data.http.get", return_value=json.dumps({"chart": {"result": [chart]}}).encode()):
            with self.assertRaises(ValueError):
                markets.commodity(NOW, "gold")


class ReleaseReadingTests(unittest.TestCase):
    def test_fresh_until_next_release_and_stale_at_boundary(self):
        boundary = "2026-10-15T08:30:00-04:00"
        before = datetime.fromisoformat("2026-10-15T08:29:00-04:00")
        at = datetime.fromisoformat(boundary)
        item = release_reading(before, "test", "2026-10-03", 4.2, boundary)
        self.assertEqual(item["status"], "fresh")
        self.assertEqual(item["next_release_at"], boundary)
        self.assertEqual(release_reading(at, "test", "2026-10-03", 4.2, boundary)["status"], "stale")
        self.assertEqual(release_reading(at, "test", "2026-10-03", 4.2, boundary)["reason"],
                         "release_overdue")

    def test_release_dates_need_not_be_nyse_sessions_but_cannot_be_future(self):
        item = release_reading(NOW, "test", "2026-10-03", 4.2, "2026-10-15T08:30:00-04:00")
        self.assertEqual(item["status"], "fresh")  # Saturday release date is accepted
        with self.assertRaises(ValueError):
            release_reading(datetime(2026, 10, 2, tzinfo=timezone.utc), "test", "2026-10-03", 4.2,
                            "2026-10-15T08:30:00-04:00")
        self.assertIsNone(release_reading(NOW, "test", "2026-10-03", 4.2, None)["next_release_at"])

    def test_values_are_finite_numbers(self):
        with self.assertRaises(ValueError):
            release_reading(NOW, "test", "2026-10-03", float("nan"), "2026-10-15T08:30:00-04:00")
        with self.assertRaises(ValueError):
            release_reading(NOW, "test", "2026-10-03", True, "2026-10-15T08:30:00-04:00")


class CalendarTests(unittest.TestCase):
    def test_default_calendar_is_valid_and_ordered(self):
        calendar = load_calendar()
        self.assertTrue(calendar.version)
        self.assertEqual(calendar.valid_through.isoformat(), "2027-12-31")
        self.assertEqual(set(calendar.weekly), {"nfci", "claims", "fedbal"})
        current, following = calendar.release_for("unrate", NOW)
        self.assertEqual(current.period.isoformat(), "2026-09-01")
        self.assertEqual(current.release_date, "2026-10-02")
        self.assertEqual(following.release_at.isoformat(), "2026-11-06T08:30:00-05:00")

    def test_malformed_calendar_versions_are_rejected(self):
        valid = json.loads(DEFAULT_PATH.read_text(encoding="utf-8"))
        cases = []
        bad_version = deepcopy(valid)
        bad_version["version"] = ""
        cases.append(bad_version)
        bad_series = deepcopy(valid)
        bad_series["events"][0]["series"] = []
        cases.append(bad_series)
        bad_order = deepcopy(valid)
        bad_order["events"][0]["releases"][1], bad_order["events"][0]["releases"][2] = (
            bad_order["events"][0]["releases"][2], bad_order["events"][0]["releases"][1])
        cases.append(bad_order)
        naive = deepcopy(valid)
        naive["events"][0]["releases"][0]["release_at"] = "2026-01-09T08:30:00"
        cases.append(naive)
        missing_weekly = deepcopy(valid)
        del missing_weekly["weekly"]["claims"]
        cases.append(missing_weekly)
        unknown_series = deepcopy(valid)
        unknown_series["events"][0]["series"].append("ism")
        cases.append(unknown_series)
        with TemporaryDirectory() as folder:
            for index, case in enumerate(cases):
                path = Path(folder) / f"calendar-{index}.json"
                path.write_text(json.dumps(case), encoding="utf-8")
                with self.subTest(index=index):
                    with self.assertRaises(ValueError):
                        release_calendar.load(path)

    def test_weekly_next_release_uses_reference_date_and_cadence(self):
        calendar = load_calendar()
        self.assertEqual(calendar.weekly_next("claims", date(2026, 10, 3)).isoformat(),
                         "2026-10-15T08:30:00-04:00")
        self.assertEqual(calendar.weekly_next("nfci", date(2026, 10, 2)).isoformat(),
                         "2026-10-15T08:30:00-04:00")
        self.assertEqual(calendar.weekly_next("fedbal", date(2026, 10, 7)).isoformat(),
                         "2026-10-15T16:30:00-04:00")

    def test_release_schedule_does_not_fetch_before_release_and_retries_hourly(self):
        schedule = FeedSchedule()
        release = datetime.fromisoformat("2026-10-14T08:30:00-04:00")
        self.assertFalse(schedule.release_due("cpi", release - timedelta(minutes=1), False, release))
        self.assertTrue(schedule.release_due("cpi", release, False, release))
        self.assertFalse(schedule.release_due("cpi", release + timedelta(minutes=30), False, release))
        self.assertTrue(schedule.release_due("cpi", release + timedelta(hours=1), False, release))
        self.assertFalse(schedule.release_due("cpi", release + timedelta(hours=2), True, release))
        self.assertFalse(schedule.release_due("cpi", datetime.fromisoformat("2026-10-14T20:30:00-04:00"),
                                              False, release))


class MacroV2FeedTests(FixtureCase):
    def test_weekly_feed_cold_start_failure_is_throttled(self):
        schedule = FeedSchedule()
        with patch.object(markets, "nfci", side_effect=TimeoutError) as fetch:
            _, previous = collect(NOW, self.directory, schedule=schedule)
            self.assertEqual(previous["nfci"]["status"], "unavailable")
            collect(NOW + timedelta(minutes=15), self.directory, schedule=schedule, previous=previous)
        self.assertEqual(fetch.call_count, 1)

    def test_p0_indicators_units_sessions_and_regimes(self):
        _, m = collect(NOW, self.directory)
        self.assertEqual((m["be10"]["value"], m["be10"]["status"], m["be10"]["observed_at"]),
                         (2.30, "fresh", DATES[-1]))
        self.assertEqual(m["be5y5y"]["value"], 2.25)
        self.assertEqual(m["igoas"]["value"], 96.0)  # FRED percent converted to bp
        self.assertEqual((m["nfci"]["value"], m["nfci"]["status"]), (-0.42, "fresh"))
        self.assertEqual(m["nfci"]["next_release_at"], "2026-10-15T08:30:00-04:00")
        self.assertEqual(m["dxy"]["value"], 98.4)
        self.assertEqual(m["dxy"]["regime"], "DOLLAR_STRENGTHENING")
        self.assertGreater(m["dxy"]["momentum_50d"], 1)
        self.assertEqual(m["wti"]["regime"], "OIL_NORMAL")
        self.assertEqual(m["gold"]["regime"], "RISING")
        self.assertEqual(m["copper"]["regime"], "FALLING")
        self.assertEqual(m["ffr"]["regime"], "RESTRICTIVE")
        self.assertEqual(m["rrp"]["value"], 320.5)
        for key in ("be10", "be5y5y", "igoas", "nfci", "dxy", "wti", "gold", "copper", "ffr", "rrp"):
            self.assertIsNone(m[key]["reason"], key)

    def test_p1_p2_release_values_use_latest_published_period(self):
        _, m = collect(NOW, self.directory)
        expected = {
            "sahm": (0.10, "2026-10-02", "2026-09-01", "2026-11-06T08:30:00-05:00"),
            "unrate": (4.2, "2026-10-02", "2026-09-01", "2026-11-06T08:30:00-05:00"),
            "nfp": (159100, "2026-10-02", "2026-09-01", "2026-11-06T08:30:00-05:00"),
            "claims": (221.0, "2026-10-08", "2026-10-03", "2026-10-15T08:30:00-04:00"),
            "fedbal": (6.709, "2026-10-08", "2026-10-07", "2026-10-15T16:30:00-04:00"),
            "cpi": (3.74, "2026-09-11", "2026-08-01", "2026-10-14T08:30:00-04:00"),
            "corecpi": (3.99, "2026-09-11", "2026-08-01", "2026-10-14T08:30:00-04:00"),
            "pce": (3.99, "2026-09-30", "2026-08-01", "2026-10-29T08:30:00-04:00"),
            "corepce": (3.61, "2026-09-30", "2026-08-01", "2026-10-29T08:30:00-04:00"),
            "ip": (2.40, "2026-09-18", "2026-08-01", "2026-10-16T09:15:00-04:00"),
            "sent": (76.5, "2026-09-25", "2026-08-01", "2026-10-23T10:00:00-04:00"),
            "cape": (38.30, "2026-10-01", "2026-09-01", "2026-11-01T12:00:00-05:00"),
            "erp": (-1.41, "2026-10-01", "2026-09-01", "2026-11-01T12:00:00-05:00"),
        }
        for key, (value, observed, period, following) in expected.items():
            with self.subTest(key=key):
                self.assertEqual(m[key]["status"], "fresh")
                if value is not None:
                    self.assertAlmostEqual(m[key]["value"], value, places=2)
                self.assertEqual(m[key]["observed_at"], observed)
                self.assertEqual(m[key]["reference_period"], period)
                self.assertEqual(m[key]["next_release_at"], following)
                self.assertEqual(m[key]["calendar_version"], load_calendar().version)
        self.assertEqual(m["nfp"]["change"], 50)
        self.assertEqual(m["fedbal"]["regime"], "BALANCE_SHEET_CONTRACTING")
        self.assertEqual(m["fedbal"]["change_13w"], -0.091)
        self.assertEqual(m["erp"]["source"], "Shiller PE10 / FRED DGS10")
        self.assertEqual(m["erp"]["rate_asof"], "2026-09-30")

    def test_monthly_collector_waits_for_boundary_then_retries_delayed_source(self):
        schedule = FeedSchedule()
        _, previous = collect(NOW, self.directory)
        release = datetime.fromisoformat(previous["cpi"]["next_release_at"])
        with patch.object(markets, "cpi_yoy", wraps=markets.cpi_yoy) as fetch:
            for minutes in (-1, 0, 15, 60):
                at = release + timedelta(minutes=minutes)
                _, readings = collect(at, self.directory, schedule=schedule, previous=previous)
                if minutes in (0, 60):
                    self.assertEqual(readings["cpi"]["reason"], "release_not_published")
                else:
                    self.assertNotIn("cpi", readings)
            self.assertEqual([args.args[0] for args in fetch.call_args_list],
                             [release, release + timedelta(hours=1)])

    def test_missing_release_does_not_invent_a_fresh_value(self):
        original = self.feed.fred

        def missing_sent(series):
            if series == "UMCSENT":
                # Only the prior month is available: the calendar expects August.
                return b"observation_date,UMCSENT\n2026-07-01,70.0\n"
            return original(series)

        with patch.object(self.feed, "fred", side_effect=missing_sent):
            _, m = collect(NOW, self.directory)
        self.assertEqual(m["sent"]["status"], "unavailable")
        self.assertIsNone(m["sent"]["value"])
        self.assertEqual(m["sent"]["reason"], "release_not_published")
        self.assertEqual(m["unrate"]["status"], "fresh")

    def test_source_newer_than_calendar_is_suppressed_not_reused(self):
        original = self.feed.fred

        def ahead(series):
            if series == "CPIAUCSL":
                return (b"observation_date,CPIAUCSL\n2025-08-01,320\n"
                        b"2026-08-01,330\n2026-09-01,335\n")
            return original(series)

        with patch.object(self.feed, "fred", side_effect=ahead):
            _, m = collect(NOW, self.directory)
        self.assertEqual((m["cpi"]["status"], m["cpi"]["value"]), ("unavailable", None))
        self.assertEqual(m["cpi"]["reason"], "release_calendar_outdated")
        self.assertEqual(m["corecpi"]["status"], "fresh")

    def test_new_feeds_are_isolated_from_v1_and_each_other(self):
        original = self.feed.fred

        def broken(series):
            if series in ("T10YIE", "CPIAUCSL"):
                raise OSError("offline")
            return original(series)

        with patch.object(self.feed, "fred", side_effect=broken):
            _, m = collect(NOW, self.directory)
        for key in ("be10", "cpi"):
            self.assertEqual((m[key]["status"], m[key]["value"]), ("unavailable", None))
        self.assertEqual(m["be5y5y"]["value"], 2.25)
        self.assertEqual(m["hy"]["status"], "fresh")
        self.assertEqual(m["vix"]["status"], "fresh")

    def test_invalid_calendar_suppresses_release_metrics_only(self):
        with patch("radar.macro.release_calendar.load", side_effect=ValueError("bad")):
            _, m = collect(NOW, self.directory)
        self.assertEqual(m["unrate"]["reason"], "release_calendar_invalid")
        self.assertIsNone(m["unrate"]["value"])
        self.assertEqual(m["dxy"]["status"], "fresh")
        self.assertEqual(m["hy"]["status"], "fresh")

    def test_daily_windows_cover_new_daily_feeds(self):
        for key, at, expected in (
            ("be10", "2026-10-09T18:00:00-04:00", True),
            ("be10", "2026-10-09T17:59:00-04:00", False),
            ("ffr", "2026-10-09T18:00:00-04:00", True),
            ("rrp", "2026-10-09T20:59:00-04:00", True),
            ("dxy", "2026-10-09T16:30:00-04:00", True),
            ("dxy", "2026-10-09T16:29:00-04:00", False),
            ("igoas", "2026-10-12T10:45:00-04:00", True),
            ("igoas", "2026-10-12T10:44:00-04:00", False),
            ("igoas", "2026-10-12T15:30:00-04:00", False),
        ):
            with self.subTest(key=key, at=at):
                self.assertIs(daily_window(key, datetime.fromisoformat(at)), expected)

    def test_missing_daily_feed_can_bootstrap_once_outside_its_window(self):
        now = datetime.fromisoformat("2026-10-10T03:00:00-04:00")
        schedule = FeedSchedule()
        self.assertFalse(daily_window("dxy", now))
        with patch.object(markets, "fx", side_effect=TimeoutError) as fetch:
            _, first = collect(now, self.directory, schedule=schedule)
            _, second = collect(now + timedelta(minutes=15), self.directory,
                                schedule=schedule, previous=first)
        self.assertEqual(first["dxy"]["status"], "unavailable")
        self.assertNotIn("dxy", second)
        fetch.assert_called_once_with(now)


class MacroV2ApplicationTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_dashboard_uses_recent_daily_closes_only_when_publication_is_missing(self):
        with writer(self.root) as db, db:
            save(db, [("be10", "2026-10-08", 2.2, "FRED", "close"),
                      ("be10", "2026-10-09", 2.3, "FRED", "close"),
                      ("be10", "2026-10-12", 9.9, "future", "close"),
                      ("rrp", "2026-10-09", 0, "FRED", "close"),
                      ("dxy", "2026-08-31", 99, "expired", "close"),
                      ("cpi", "2026-10-09", 3, "FRED", "revised")])
        metrics = dashboard(self.root, NOW)["metrics"]
        self.assertEqual((metrics["be10"]["value"], metrics["be10"]["observed_at"],
                          metrics["be10"]["status"], metrics["be10"]["reason"]),
                         (2.3, "2026-10-09", "stale", "history_close"))
        self.assertEqual(metrics["rrp"]["value"], 0)
        self.assertIsNone(metrics["dxy"]["value"])
        self.assertIsNone(metrics["cpi"]["value"])

        with writer(self.root) as db:
            publish(db, NOW, {"be10": dict(value=2.4, source="live FRED", status="fresh",
                                           observed_at="2026-10-09")})
        current = dashboard(self.root, NOW)["metrics"]["be10"]
        self.assertEqual((current["value"], current["source"], current["status"]),
                         (2.4, "live FRED", "fresh"))

    def test_monthly_reading_stays_fresh_until_next_release_then_becomes_stale(self):
        calendar = load_calendar()
        current, following = calendar.release_for("unrate", NOW)
        item = dict(value=4.2, source="FRED UNRATE", observed_at=current.release_date, status="fresh",
                    reason=None, regime=None, next_release_at=following.release_at.isoformat(),
                    reference_period=current.period.isoformat(), calendar_version=calendar.version)
        with writer(self.root) as db:
            publish(db, NOW, {"unrate": item})
        self.assertEqual(dashboard(self.root, NOW)["metrics"]["unrate"]["status"], "fresh")
        before = following.release_at - timedelta(minutes=1)
        self.assertEqual(dashboard(self.root, before)["metrics"]["unrate"]["status"], "fresh")
        after = following.release_at + timedelta(minutes=1)
        stale = dashboard(self.root, after)["metrics"]["unrate"]
        self.assertEqual((stale["status"], stale["reason"], stale["regime"]), ("stale", "release_overdue", "UNAVAILABLE"))
        self.assertEqual(stale["value"], 4.2)
        # The missed release boundary stays visible; it is not replaced by the next one.
        self.assertEqual(stale["next_release_at"], following.release_at.isoformat())
        json.dumps(dashboard(self.root, after), allow_nan=False)

    def test_matching_release_stays_fresh_across_calendar_versions(self):
        calendar = load_calendar()
        current, following = calendar.release_for("cpi", NOW)
        item = dict(value=2.9, source="FRED CPIAUCSL", observed_at=current.release_date, status="fresh",
                    reason=None, regime=None, next_release_at=following.release_at.isoformat(),
                    reference_period=current.period.isoformat(), calendar_version="old")
        with writer(self.root) as db:
            publish(db, NOW, {"cpi": item})
        result = dashboard(self.root, NOW)["metrics"]["cpi"]
        self.assertEqual((result["status"], result["reason"]), ("fresh", None))
        self.assertEqual(result["calendar_version"], calendar.version)

    def test_expired_calendar_suppresses_release_metrics(self):
        calendar = load_calendar()
        current, following = calendar.release_for("cape", NOW)
        item = dict(value=38.3, source="Shiller PE10", observed_at=current.release_date, status="fresh",
                    reason=None, regime=None, next_release_at=following.release_at.isoformat(),
                    reference_period=current.period.isoformat(), calendar_version=calendar.version)
        with writer(self.root) as db:
            publish(db, NOW, {"cape": item})
        expired = dashboard(self.root, datetime(2028, 1, 5, 15, tzinfo=timezone.utc))["metrics"]["cape"]
        self.assertEqual((expired["status"], expired["reason"]), ("stale", "release_calendar_expired"))

    def test_demo_and_offline_include_v2_metrics_without_network(self):
        with patch("socket.socket.connect", side_effect=AssertionError("network")):
            demo = dashboard(self.root, NOW, "demo")
            offline = dashboard(self.root, NOW, "offline")
        self.assertEqual(demo["schema_version"], 2)
        for key in ("be10", "igoas", "dxy", "sahm", "ffr", "cpi", "cape", "erp"):
            with self.subTest(key=key):
                self.assertIsNotNone(demo["metrics"][key]["value"])
                self.assertEqual(offline["metrics"][key]["status"], "unavailable")
        self.assertTrue(demo["metrics"]["unrate"]["next_release_at"])
        self.assertEqual(demo["metrics"]["unrate"]["reference_period"], "2026-09-01")
        self.assertIn("tier4_macro", demo["extended_macro"])
        json.dumps(demo, allow_nan=False)

    def test_legacy_v1_shape_is_preserved(self):
        report = dashboard(self.root, NOW, "demo")
        for key in ("yield_curve", "vix_structure", "skew_index", "extended_macro"):
            self.assertIn(key, report)
        for tier in ("tier1_volatility", "tier2_liquidity", "tier3_breadth", "tier4_macro"):
            self.assertIn(tier, report["extended_macro"])
        self.assertAlmostEqual(report["metrics"]["rate10"]["value"], 4.03)


class MacroV2HistoryTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_monthly_history_uses_release_date_even_when_not_a_trading_day(self):
        item = release_reading(NOW, "test", "2026-10-03", 4.2, "2026-10-20T08:30:00-04:00",
                               reference_period="2026-09-01")
        rows = list(publication_rows(NOW, {"unrate": item}))
        self.assertEqual(rows, [("unrate", "2026-10-03", 4.2, "test", "revised", "2026-09-01")])
        bundled = json.loads(DEFAULT_PATH.read_text())
        employment = next(event for event in bundled["events"] if event["id"] == "employment")
        release = next(row for row in employment["releases"] if row["period"] == "2026-09-01")
        release["release_at"] = "2026-10-03T08:30:00-04:00"
        with writer(self.root) as db:
            publish(db, NOW, {"unrate": item})
        with patch.object(release_calendar, "load_for", return_value=release_calendar.parse(bundled)):
            history = read_history(self.root, NOW, "unrate", 30)
        self.assertIn("2026-10-03", history["sessions"])
        self.assertEqual(history["rows"][0]["session"], "2026-10-03")

    def test_weekly_history_exposes_publication_date(self):
        item = release_reading(NOW, "test", "2026-10-08", 221.0, "2026-10-15T08:30:00-04:00",
                               reference_period="2026-10-03")
        rows = list(publication_rows(NOW, {"claims": item}))
        self.assertEqual(rows, [("claims", "2026-10-08", 221.0, "test", "revised")])

    def test_unobserved_and_stale_release_values_never_enter_history(self):
        stale = release_reading(NOW, "test", "2026-10-03", 4.2, "2026-10-05T08:30:00-04:00")
        missing = dict(value=None, source="test", observed_at="2026-10-02", status="unavailable",
                       reason="release_not_published", regime="UNAVAILABLE")
        self.assertEqual(list(publication_rows(NOW, {"unrate": stale, "cpi": missing})), [])

    def test_duplicate_publication_is_idempotent(self):
        item = release_reading(NOW, "test", "2026-10-02", 4.2, "2026-10-20T08:30:00-04:00",
                               reference_period="2026-09-01")
        with writer(self.root) as db:
            publish(db, NOW, {"unrate": item})
            publish(db, NOW, {"unrate": dict(item, value=4.3)})
        rows = read_history(self.root, NOW, "unrate", 30)["rows"]
        self.assertEqual((len(rows), rows[0]["value"]), (1, 4.3))

    def test_revised_backfill_does_not_replace_live_value(self):
        with writer(self.root) as db, db:
            save(db, [("unrate", "2026-10-02", 4.2, "live", "close"),
                      ("claims", "2026-10-08", 221.0, "live", "release")])
            save(db, [("unrate", "2026-10-02", 4.3, "FRED", "revised"),
                      ("claims", "2026-10-08", 222.0, "FRED", "revised"),
                      ("claims", "2026-10-05", 222.0, "legacy reference day", "close")])
        for metric, value in (("unrate", 4.2), ("claims", 221.0)):
            rows = read_history(self.root, NOW, metric, 30)["rows"]
            self.assertEqual([(row["source"], row["value"]) for row in rows], [("live", value)])


class V2DeliveryReviewTests(unittest.TestCase):
    def test_bls_december_schedule_matches_cpi_and_employment_fixture(self):
        calendar = load_calendar()
        now = datetime.fromisoformat("2026-12-11T12:00:00-05:00")
        for key, day in (("cpi", 10), ("corecpi", 10), ("nfp", 4), ("unrate", 4)):
            with self.subTest(metric=key):
                current, _ = calendar.release_for(key, now)
                self.assertEqual(current.period, date(2026, 11, 1))
                self.assertEqual(current.release_at.isoformat(), f"2026-12-{day:02}T08:30:00-05:00")

    def test_sentiment_accepts_the_latest_period_available_from_fred(self):
        now = datetime.fromisoformat("2026-12-29T12:00:00-05:00")
        with patch.object(markets, "fred_series", return_value={"2026-11-01": 51.5}):
            reading = markets.sentiment(now, load_calendar())
        self.assertEqual((reading["status"], reading["reference_period"], reading["value"]),
                         ("fresh", "2026-11-01", 51.5))

    def test_nfci_next_release_follows_chicago_fed_holiday_schedule(self):
        next_release = load_calendar().weekly_next("nfci", "2027-01-08")
        self.assertEqual(next_release.isoformat(), "2027-01-21T08:30:00-05:00")

    def test_nfci_history_does_not_predate_the_public_release(self):
        now = datetime.fromisoformat("2026-12-23T17:00:00-05:00")
        with patch.object(markets, "fred_series", return_value={"2026-12-18": -0.438}):
            reading = markets.nfci(now, load_calendar())
        self.assertEqual(reading["reference_period"], "2026-12-18")
        rows = list(publication_rows(now, {"nfci": reading}))
        self.assertEqual([(row[1], row[4]) for row in rows], [("2026-12-23", "release")])

    def test_final_calendar_entry_still_publishes_its_actual(self):
        now = datetime.fromisoformat("2027-12-03T10:00:00-05:00")
        with patch.object(markets, "fred_series", return_value={"2027-11-01": 4.2}):
            reading = markets.unemployment(now, load_calendar())
        self.assertEqual((reading["observed_at"], reading["value"]), ("2027-12-03", 4.2))
