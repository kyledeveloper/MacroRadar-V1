"""Offline end-to-end contracts for independent macro feeds."""
from datetime import date, datetime, timedelta, timezone
from http.client import IncompleteRead
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from radar.core.market_sessions import is_nyse_trading_day
from radar.core.rates import RateCurve
from radar.macro import FeedSchedule, collect


NOW = datetime(2026, 10, 9, 20, 15, tzinfo=timezone.utc)
DATES = ["2026-09-" + str(d) for d in (11, 14, 15, 16, 17, 18, 21, 22, 23, 24, 25, 28, 29, 30)]
DATES += ["2026-10-0" + str(d) for d in (1, 2, 5, 6, 7, 8, 9)]


def encoded(value):
    return json.dumps(value).encode()


def stamp(day):
    return datetime.fromisoformat(day + "T20:00:00+00:00").timestamp()


class Feeds:
    def __init__(self):
        self.calls = []
        self.prices = {"VIX": 21, "VIX3M": 20, "SKEW": 139.0, "VVIX": 111}
        self.missing = set()
        self.bars = DATES.copy()
        self.quote_dates = {}
        self.null_last_close = False
        self.wrong_report = False
        self.pc_value = None

    def __call__(self, url, headers=None):
        self.calls.append(url)
        if any(key in url for key in self.missing):
            raise OSError("offline")
        if "treasury.gov" in url:
            return (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><content><properties>'
                    b'<NEW_DATE>2026-10-09T00:00:00</NEW_DATE><BC_1MONTH>4.25</BC_1MONTH>'
                    b'<BC_2YEAR>4.2</BC_2YEAR><BC_10YEAR>4.03</BC_10YEAR>'
                    b'<BC_3MONTH>4</BC_3MONTH><TC_10YEAR>1.84</TC_10YEAR>'
                    b'</properties></content></entry></feed>')
        if "fredgraph" in url:
            series = url.split("id=")[1].split("&")[0]
            return self.fred(series)
        if "raw.githubusercontent.com/datasets/s-and-p-500" in url:
            return b"Date,SP500,PE10\n2026-09-01,7400,38.30\n"
        if "daily_prices" in url:
            if "SKEW" in url:
                return b"DATE,CLOSE\n10/08/2026,138\n10/09/2026,139"
            if "VVIX" in url:
                return b"DATE,CLOSE\n10/08/2026,110\n10/09/2026,111"
            return b"DATE,OPEN,HIGH,LOW,CLOSE\n10/08/2026,23,25,21,22\n10/09/2026,21,22,19,20"
        if "delayed_quotes" in url:
            symbol = url.split("_")[-1].split(".")[0]
            timestamp = self.quote_dates.get(symbol, "2026-10-09T20:00:00Z")
            return encoded({"symbol": "_" + symbol, "data": {
                "last_trade_time": timestamp, "current_price": self.prices[symbol], "price_change": 0}})
        if "market_statistics" in url:
            day = url.split("dt=")[1]
            if day > DATES[-1]:
                raise OSError("no newer report published")
            data = {"selectedDate": "2026-10-08" if self.wrong_report else day,
                    "ratios": [{"name": "TOTAL PUT/CALL RATIO",
                                "value": self.pc_value or ("1.21" if day == DATES[-1] else "1.01")}]}
            stream = json.dumps(data, separators=(",", ":"))
            return "".join(f"self.__next_f.push([1,{json.dumps(part)}])"
                           for part in (stream[:52], stream[52:])).encode()
        if "MOVE" in url:
            meta = {"symbol": "^MOVE", "regularMarketPrice": 93.22, "regularMarketTime": stamp(DATES[-1])}
            return encoded({"chart": {"result": [{"meta": meta}]}})
        for symbol in ("DX-Y.NYB", "CL%3DF", "GC%3DF", "HG%3DF"):
            if symbol in url:
                return encoded({"chart": {"result": [self.yahoo_bars(symbol)]}})
        if "/SPY" in url:
            prices = [500 * math.exp(i % 2 * .01) for i in range(len(self.bars))]
            if self.null_last_close:
                prices[-1] = None
            return encoded({"chart": {"result": [{"meta": {"symbol": "SPY", "regularMarketPrice": 499},
                "timestamp": list(map(stamp, self.bars)),
                "indicators": {"quote": [{"close": prices}], "adjclose": [{"adjclose": [1] * 21}]}}]}})
        raise AssertionError(url)

    def fred(self, series):
        if series == "BAMLH0A0HYM2":
            return b"observation_date,BAMLH0A0HYM2\n2026-10-08,3.91\n2026-10-09,.\n"
        daily = {
            "T10YIE": [(DATES[-1], "2.30")],
            "T5YIFR": [(DATES[-1], "2.25")],
            "BAMLC0A0CM": [(DATES[-1], "0.96")],
            "DFF": [(DATES[-1], "4.14")],
            "RRPONTSYD": [(DATES[-1], "320.5")],
            "NFCI": [("2026-10-02", "-0.42")],
            "ICSA": [("2026-10-03", "221000")],
            "DGS10": [("2026-09-30", "4.02"), ("2026-10-01", "4.03")],
        }
        if series in daily:
            rows = daily[series]
        elif series == "WALCL":
            days = []
            current = date(2026, 10, 7)
            while len(days) < 14:
                days.append(current.isoformat())
                current -= timedelta(days=7)
            days.reverse()
            rows = [(day, str(6_800_000 - index * 7_000)) for index, day in enumerate(days)]
        else:
            months = []
            ends = {
                "SAHMREALTIME": date(2026, 9, 1), "UNRATE": date(2026, 9, 1),
                "PAYEMS": date(2026, 9, 1), "UMCSENT": date(2026, 8, 1),
                "CPIAUCSL": date(2026, 8, 1), "CPILFESL": date(2026, 8, 1),
                "PCEPI": date(2026, 8, 1), "PCEPILFE": date(2026, 8, 1),
                "INDPRO": date(2026, 8, 1),
            }
            current = date(2025, 7, 1)
            while current <= ends[series]:
                months.append(current)
                current = (current.replace(day=28) + timedelta(days=4)).replace(day=1)
            bases = {
                "SAHMREALTIME": (0.10, 0.0), "UNRATE": (4.2, 0.0),
                "PAYEMS": (158400, 50), "CPIAUCSL": (320, 1),
                "CPILFESL": (300, 1), "PCEPI": (120, 0.4), "PCEPILFE": (116, 0.35),
                "INDPRO": (100, 0.2), "UMCSENT": (76.5, 0.0),
            }
            if series not in bases:
                raise AssertionError(series)
            base, step = bases[series]
            rows = [(day.isoformat(), str(base + index * step)) for index, day in enumerate(months)]
        return ("observation_date," + series + "\n" + "\n".join(
            day + "," + raw for day, raw in rows) + "\n").encode()

    def yahoo_bars(self, symbol):
        days = []
        current = date.fromisoformat(DATES[-1])
        while len(days) < 130:
            if current.weekday() < 5 and is_nyse_trading_day(current):
                days.append(current)
            current -= timedelta(days=1)
        days.reverse()
        specs = {
            "DX-Y.NYB": ("DX-Y.NYB", 94.0, 4.4 / 129),
            "CL%3DF": ("CL=F", 80.0, (72.5 - 80.0) / 129),
            "GC%3DF": ("GC=F", 2400.0, (2650.0 - 2400.0) / 129),
            "HG%3DF": ("HG=F", 5.0, (4.52 - 5.0) / 129),
        }
        name, base, step = specs[symbol]
        closes = [round(base + index * step, 4) for index in range(len(days))]
        return {"meta": {"symbol": name, "regularMarketPrice": closes[-1],
                         "regularMarketTime": stamp(DATES[-1])},
                "timestamp": [stamp(day.isoformat()) for day in days],
                "indicators": {"quote": [{"close": closes}]}}


class MacroFeeds(unittest.TestCase):
    def setUp(self):
        cache = TemporaryDirectory()
        self.addCleanup(cache.cleanup)
        self.directory = Path(cache.name)
        self.feed = Feeds()
        transport = patch("radar.data.http.get", side_effect=self.feed)
        transport.start()
        self.addCleanup(transport.stop)

    def test_live_schema_units_and_session_alignment(self):
        curve, m = collect(NOW, self.directory)
        self.assertFalse(curve.is_fallback)
        self.assertAlmostEqual(curve.get_rate(10), .0403)
        self.assertEqual(curve.asof, DATES[-1])
        expected = {"rate10": 4.03, "spread": -17, "tips": 1.84, "hy": 391, "vix": 21, "ratio": 1.05,
                    "pc": 1.03, "vvix": 111, "skew": 139, "move": 93.2,
                    "vrp": round(20 - math.sqrt(252 * 20 / 19), 2)}
        for key, value in expected.items():
            with self.subTest(key=key):
                self.assertEqual(m[key]["status"], "fresh")
                self.assertAlmostEqual(m[key]["value"], value)
                self.assertTrue(m[key]["observed_at"])
                self.assertIsNone(m[key]["reason"])
        self.assertEqual(m["skew"]["change"], 0)
        self.assertEqual(m["ratio"]["regime"], "BACKWARDATION")
        self.assertEqual(m["vvix"]["regime"], "VOL_JUMP_ALERT")
        self.assertEqual(m["vrp"]["regime"], "RICH_PREMIUM")
        self.assertEqual(m["hy"]["observed_at"], DATES[-2])
        self.assertEqual(m["tips"]["regime"], "MODERATE")
        self.assertEqual(m["hy"]["regime"], "CAUTION")

    def test_corrupt_or_missing_legs_are_isolated_and_strict(self):
        self.feed.bars[-4] = self.feed.bars[-5]
        self.feed.prices["VVIX"] = True
        self.feed.quote_dates["VIX3M"] = "2026-10-08T20:00:00Z"
        self.feed.missing.update(["daily_prices", "2026-10-07", "treasury.gov"])
        curve, m = collect(NOW, self.directory)
        self.assertTrue(curve.is_fallback)
        for key in ("rate10", "spread", "pc", "vrp", "ratio", "vvix"):
            self.assertIsNone(m[key]["value"], key)
            self.assertEqual(m[key]["status"], "unavailable")
            self.assertTrue(m[key]["reason"])
        self.assertEqual(m["vix"]["value"], 21)
        self.assertEqual(m["hy"]["value"], 391)

    def test_report_must_match_date_and_temporal_guards(self):
        self.feed.wrong_report = True
        self.feed.missing.update(["daily_prices"])
        self.feed.quote_dates["VIX"] = "2026-10-09T22:30:00Z"
        self.feed.quote_dates["SKEW"] = "2026-10-09T17:30:00"
        _, m = collect(NOW, self.directory)
        for key in ("pc", "vix", "skew", "ratio", "vrp"):
            self.assertEqual(m[key]["status"], "unavailable")

    def test_skew_vvix_old_quotes_fall_back_to_daily_close(self):
        for now in (datetime.fromisoformat("2026-10-19T09:00:00-04:00"),
                    datetime.fromisoformat("2026-10-16T18:00:00-04:00"),
                    datetime.fromisoformat("2026-10-17T12:00:00-04:00")):
            with self.subTest(now=now):
                for symbol in ("SKEW", "VVIX"):
                    self.feed.quote_dates[symbol] = "2026-10-16T15:55:00-04:00"
                _, metrics = collect(now, self.directory)
                for key in ("skew", "vvix"):
                    self.assertNotEqual(metrics[key]["source"], "Cboe delayed quote")


    def test_official_daily_close_backup_and_expired_readings(self):
        self.feed.missing.add("delayed_quotes")
        _, m = collect(NOW, self.directory)
        self.assertEqual(m["vix"]["value"], 20)
        self.assertEqual(m["vix"]["observed_at"], DATES[-1])
        _, later = collect(NOW + timedelta(days=6), self.directory)
        for key in ("rate10", "spread", "vix", "move", "tips", "hy", "pc"):
            self.assertNotEqual(later[key]["status"], "fresh", key)

    def test_scheduled_vrp_pairs_closes_and_survives_intraday_quotes_and_restart(self):
        schedule = FeedSchedule()
        schedule.curve = RateCurve({2: .03, 10: .04}, asof=DATES[-1])
        at_close = NOW + timedelta(minutes=30)
        _, close = collect(at_close, self.directory, schedule=schedule)
        self.assertEqual(close["vrp"]["observed_at"], DATES[-1])
        self.assertTrue(close["vrp"]["eod"])

        schedule = FeedSchedule()
        schedule.curve = RateCurve({2: .03, 10: .04}, asof=DATES[-1])
        monday = datetime.fromisoformat("2026-10-12T10:00:00-04:00")
        for symbol in self.feed.prices:
            self.feed.quote_dates[symbol] = monday.isoformat()
        self.feed.calls.clear()
        _, quotes = collect(monday, self.directory, schedule=schedule, previous=close)
        self.assertEqual(quotes["vix"]["source"], "Cboe delayed quote")
        self.assertNotIn("vrp", quotes)
        self.feed.missing.add("delayed_quotes")
        _, fallback = collect(monday + timedelta(minutes=15), self.directory, schedule=schedule,
                              previous=close | quotes)
        self.assertEqual(fallback["vix"]["source"], "Cboe daily close")
        self.assertNotIn("vrp", fallback)
        self.assertFalse(any("daily_prices" in url for url in self.feed.calls))

    def test_reuses_only_verified_reports_and_preserves_same_day_hysteresis(self):
        collect(NOW, self.directory)
        self.feed.calls.clear()
        self.feed.prices["VIX"] = 20
        _, m = collect(NOW, self.directory)
        self.assertFalse(any("market_statistics" in url for url in self.feed.calls))
        self.assertEqual(m["ratio"]["regime"], "BACKWARDATION")
        self.assertEqual(m["pc"]["value"], 1.03)

    def test_no_synthetic_quotes_on_outage(self):
        self.feed.missing.add("https:")
        curve, m = collect(NOW, self.directory)
        self.assertTrue(curve.is_fallback)
        self.assertTrue(all(metric["value"] is None for metric in m.values()))
        json.dumps(m, allow_nan=False)

    def test_pc_extreme_fear_contract_at_inclusive_threshold(self):
        self.feed.pc_value = "1.20"
        _, m = collect(NOW, self.directory)
        self.assertEqual(m["pc"]["regime"], "EXTREME_FEAR")
        self.assertEqual(m["pc"]["total"], 1.2)

    def test_extreme_fear_requires_fresh_evidence_for_each_signal(self):
        from radar.macro import extreme_fear
        self.assertIsNone(extreme_fear({}))
        m = {"vix": dict(value=29.99, status="fresh"), "ratio": dict(value=1, status="fresh", regime="NEUTRAL"),
             "pc": dict(value=1.19, status="fresh")}
        self.assertIs(extreme_fear(m), False)
        for key, signal in (("vix", {"value": 30}), ("ratio", {"regime": "BACKWARDATION"}), ("pc", {"value": 1.2})):
            with self.subTest(key=key):
                changed = {**m, key: {**m[key], **signal}}
                self.assertIs(extreme_fear(changed), True)
                changed[key]["status"] = "stale"
                self.assertIsNone(extreme_fear(changed))

    def test_incomplete_http_reads_do_not_abort_other_feeds(self):
        def partial(url, headers=None):
            if "fredgraph" in url:
                raise IncompleteRead(b"partial")
            return self.feed(url, headers)
        with patch("radar.data.http.get", side_effect=partial):
            _, m = collect(NOW, self.directory)
        self.assertEqual(m["hy"]["status"], "unavailable")
        self.assertEqual(m["pc"]["status"], "fresh")

    def test_limit_fred_history_and_never_substitute_spot_for_missing_close(self):
        self.feed.null_last_close = True
        _, m = collect(NOW, self.directory)
        self.assertIsNone(m["hv20"]["value"])
        self.assertIsNone(m["vrp"]["value"])
        self.assertTrue(any("cosd=2026-10-02" in url for url in self.feed.calls))


    def test_shared_window_provenance_flows_to_premium(self):
        prices = [500 * math.exp(i % 2 * .01) for i in range(21)]
        with patch('radar.data.daily.closes', return_value=(prices, 'verified feed')) as read:
            _, metrics = collect(NOW, self.directory)
        read.assert_called_once_with('SPY', [datetime.fromisoformat(d).date() for d in DATES])
        for name in ('hv20', 'vrp'):
            self.assertIn('verified feed', metrics[name]['source'])
            self.assertEqual(metrics[name]['status'], 'fresh')

    def test_spread_classification_uses_only_displayed_10y_minus_2y(self):
        from radar.macro import markets
        for two, expected, regime in (("4", 3, "STEEP"), ("4.0301", 0, "STEEP"), ("4.04", -1, "INVERTED")):
            xml = self.feed("treasury.gov").replace(b"4.2</BC_2", two.encode() + b"</BC_2")
            xml = xml.replace(b">4</BC_3", b">5</BC_3")
            with patch("radar.data.http.get", return_value=xml):
                _, _, spread = markets.rates(NOW)
            self.assertEqual((spread["value"], spread["regime"]), (expected, regime))

    def test_ratio_rejects_desynchronized_quotes_and_legacy_checkpoint(self):
        from radar.macro import cboe
        now = datetime.fromisoformat("2026-10-09T15:55:00-04:00")
        def leg(ts):
            return dict(value=20, status="fresh", observed_at=ts)
        term = leg("2026-10-09T19:54:00Z")
        cache = self.directory / "vix-regime.json"
        cache.write_text('{"day":"2026-10-09","regime":"BACKWARDATION"}')
        for ts in ("2026-10-09T09:31:00-04:00", "2026-10-09T19:48:59Z", "2026-10-09T19:55:01Z",
                   "2026-10-09T19:54:00", "2026-10-09", "2026-10-08"):
            self.assertIsNone(cboe.ratio(now, self.directory, leg(ts), term)["value"], ts)
        result = cboe.ratio(now, self.directory, leg("2026-10-09T15:49:00-04:00"), term)
        self.assertEqual(result["regime"], "NEUTRAL")
        self.assertEqual(result["observed_at"], "2026-10-09T15:49:00-04:00")

    def test_quote_session_and_age_limits(self):
        from radar.macro import cboe
        for now, stamp, ok in (("10-09T19:55", "10-09T19:25", True), ("10-09T19:55", "10-09T19:24", False),
                               ("10-09T13:35", "10-09T13:29", False), ("11-27T18:05", "11-27T18:01", False),
                               ("10-10T14:05", "10-10T14:00", False)):
            self.assertEqual(cboe.current_quote(datetime.fromisoformat("2026-" + now + "Z"),
                                                "2026-" + stamp + "Z"), ok)

    def test_misaligned_pair_falls_back_together_or_withholds_ratio(self):
        now = datetime.fromisoformat("2026-10-09T19:55:00Z")
        self.feed.quote_dates["VIX3M"] = "2026-10-09T19:54:00Z"
        for stamp in ("2026-10-09T19:48:00Z", "2026-10-09T13:31:00Z"):
            self.feed.quote_dates["VIX"] = stamp
            _, m = collect(now, self.directory)
            for key in ("vix", "vix3m", "ratio"):
                self.assertEqual(m[key]["observed_at"], "2026-10-08")
            self.assertEqual(m["ratio"]["value"], 1)
        self.feed.missing.add("daily_prices")
        _, m = collect(now, self.directory)
        self.assertIsNone(m["ratio"]["value"])
        self.assertNotEqual(m["vix"]["status"], "fresh")
