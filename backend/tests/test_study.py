"""Prospective pairing through the public study entry point."""
import unittest
from datetime import date, datetime, time, timedelta

from radar.core.market_sessions import NY_TZ, is_nyse_trading_day
from radar.core.study import summarize


def record(day, *, minute=30, price=100, net=1e-6, **overrides):
    day = date.fromisoformat(day)
    prior = day - timedelta(days=1)
    while not is_nyse_trading_day(prior):
        prior -= timedelta(days=1)
    stamp = datetime.combine(day, time(15, minute), NY_TZ).isoformat()
    return dict({
        "source": "verified", "method": "black76-v1", "status": "fresh",
        "observed_at": stamp, "published_at": stamp,
        "open_interest_date": prior.isoformat(), "quote_time_unknown": False,
        "coverage_limited": False, "spot": price, "net_usd": net, "value": 0,
    }, **overrides)


def summary(records, as_of="2027-02-02T23:00:00Z"):
    return summarize(sorted(records, key=lambda row: row["published_at"]),
                     datetime.fromisoformat(as_of.replace("Z", "+00:00")))


class StudyTests(unittest.TestCase):
    def test_selects_first_eligible_sign_and_accepts_next_day_partial_book(self):
        first = record("2026-12-04")
        duplicate = record("2026-12-04", minute=35, net=-1)
        next_day = record("2026-12-07", price=98, coverage_limited=True, net=None,
                          open_interest_date=None)
        result = summary([first, duplicate, next_day])
        self.assertEqual(result["observations"], 3)
        self.assertEqual(result["excluded"], {"duplicate": 1, "coverage_limited": 1})
        self.assertEqual(result["groups"], [{
            "source": "verified", "method": "black76-v1",
            "positive": 1, "negative": 0, "missing": 0,
            "positive_median_pct": None, "negative_median_pct": None,
        }])

    def test_never_bridges_missing_or_shortened_exchange_sessions(self):
        result = summary([
            record("2026-12-23"),
            record("2026-12-28"),
            record("2026-12-30"),
        ])
        self.assertEqual(result["groups"][0]["missing"], 3)
        self.assertEqual(result["excluded"], {"shortened_next_session": 1, "missing_next_spot": 2})

    def test_outcome_requires_same_source_and_a_reliable_spot_clock(self):
        result = summary([
            record("2026-12-04"),
            record("2026-12-07", source="other", price=105, net=None),
            record("2026-12-07", method="other", price=102),
            record("2026-12-07", minute=31, price=100, quote_time_unknown=True),
            record("2026-12-07", minute=32, price=101, status="unavailable",
                   observed_at=None, underlying_timestamp="2026-12-07T15:31:00-05:00"),
        ])
        self.assertEqual(result["groups"][0]["positive"], 1)
        self.assertEqual(result["groups"][0]["missing"], 0)

    def test_rejects_estimates_cross_day_observations_and_bad_clock_order(self):
        result = summary([
            record("2026-12-04", source="Nasdaq public delayed", quality="estimated"),
            record("2026-12-04", minute=35, observed_at="2026-12-03T15:35:00-05:00"),
            record("2026-12-04", minute=36, valuation_at="2026-12-04T15:37:00-05:00"),
            record("2026-12-04", minute=46),
            record("2026-12-07", quote_time_unknown=True),
            record("2026-12-08", open_interest_date="2026-12-08"),
            record("2026-12-09", net=0),
        ])
        self.assertEqual(result["groups"], [])
        self.assertEqual(result["excluded"], {
            "estimated": 1, "outside_window": 2, "timestamp_order": 1,
            "unverified_time": 1, "invalid_open_interest_date": 1, "zero_gex": 1,
        })

    def test_future_observation_is_invisible_and_open_window_is_pending(self):
        records = [record("2026-12-04"), record("2026-12-07", minute=45, price=105)]
        result = summary(records, "2026-12-07T20:44:59Z")
        self.assertEqual(result["observations"], 1)
        self.assertEqual(result["groups"][0]["missing"], 0)
        self.assertEqual(result["groups"][0]["positive"], 0)
        result = summary(records, "2026-12-07T20:45:00Z")
        self.assertEqual(result["groups"][0]["positive"], 1)

    def test_unsupported_method_cannot_supply_the_next_spot(self):
        result = summary([
            record("2026-12-04"),
            record("2026-12-07", method="other", price=102),
        ])
        self.assertEqual(result["groups"][0]["positive"], 0)
        self.assertEqual(result["groups"][0]["missing"], 1)

    def test_forward_fallback_and_unpriced_legs_are_incomplete_baselines(self):
        result = summary([
            record("2026-12-04", forward_fallback_expiries=["2026-12-11"]),
            record("2026-12-07", counts={"included": 20, "iv_unsolved": 1}),
            record("2026-12-08", counts={"included": 20, "no_valid_quote": 0}),
        ])
        self.assertEqual(result["excluded"]["coverage_limited"], 2)
        self.assertEqual(result["excluded"]["missing_next_spot"], 1)

    def test_threshold_requires_both_signs_and_moves_are_absolute_percentage_points(self):
        days = []
        day = date(2026, 12, 28)
        while len(days) < 61:
            if is_nyse_trading_day(day):
                days.append(day.isoformat())
            day += timedelta(days=1)
        records = [record(day, price=100 if i % 2 == 0 else 96, net=1 if i % 2 == 0 else -1)
                   for i, day in enumerate(days)]
        as_of = records[-1]["published_at"]
        group = summary(records[:-1], as_of)["groups"][0]
        self.assertEqual((group["positive"], group["negative"]), (30, 29))
        self.assertIsNone(group["positive_median_pct"])
        self.assertIsNone(group["negative_median_pct"])
        group = summary(records, as_of)["groups"][0]
        self.assertEqual(group["negative"], 30)
        self.assertAlmostEqual(group["positive_median_pct"], 4)
        self.assertAlmostEqual(group["negative_median_pct"], 100 * 4 / 96)
