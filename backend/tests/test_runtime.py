import unittest
from datetime import datetime
from unittest.mock import patch
from urllib.error import HTTPError

from radar.core.market_sessions import latest_completed_session_date, NY_TZ
from radar.core.rates import RateCurve
from radar.data.http import get


class RuntimeTests(unittest.TestCase):
    def test_early_close_and_independence(self):
        self.assertEqual(latest_completed_session_date(datetime(2026,11,27,13,15,tzinfo=NY_TZ)), '2026-11-27')
        self.assertEqual(latest_completed_session_date(datetime(2026,11,27,13,14,tzinfo=NY_TZ)), '2026-11-25')
        curve = RateCurve({1: .03, 2: .04})
        frozen = curve.create_session_snapshot()
        curve.curve[1] = .08
        self.assertEqual(frozen.get_rate(1), .03)

    def test_no_plain_http_or_excess_retries(self):
        with self.assertRaises(ValueError):
            get('http://example.invalid')
        for status, attempts in [(403, 1), (429, 3), (503, 3)]:
            error = HTTPError('https://example.invalid', status, 'error', {}, None)
            with patch('radar.data.http._cooldowns', {}), \
                    patch('radar.data.http._open', side_effect=error) as fetch, patch('time.sleep'):
                with self.assertRaises(HTTPError):
                    get('https://example.invalid')
                self.assertEqual(fetch.call_count, attempts)

