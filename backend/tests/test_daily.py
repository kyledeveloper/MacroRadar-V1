import json
import unittest
from unittest.mock import patch
from datetime import date, datetime
from radar.core.market_sessions import NY_TZ
from radar.data import daily, http


def ts(day):
    return datetime.fromisoformat(day + 'T10:00').replace(tzinfo=NY_TZ).timestamp()


class DailyTests(unittest.TestCase):
    def setUp(self):
        self.asof = datetime(2026, 12, 1, 14, tzinfo=NY_TZ)
        self.days = [date(2026, 11, x) for x in (24, 25, 27)]
        self.rows = [dict(t=str(d), c=100+i, a=1) for i,d in enumerate(self.days)]
        self.prices = [100, 101, None]
        self.next = '2026-11-30'
        self.previous = 102
        self.urls = []
        self.original = http.get
        stub = patch.object(http, 'get', side_effect=self.get)
        stub.start()
        self.addCleanup(stub.stop)

    def get(self, url):
        self.urls.append(url)
        if 'stockanalysis' in url:
            return json.dumps(dict(status=200, data=self.rows[::-1])).encode()
        item = dict(meta=dict(symbol='BRK-B'), timestamp=[ts(str(d)) for d in self.days],
                    indicators=dict(quote=[dict(close=self.prices)]))
        if 'range=1d' in url:
            item = dict(meta=dict(symbol='BRK-B', chartPreviousClose=self.previous,
                                  regularMarketTime=ts(self.next)), timestamp=[ts(self.next)])
        return json.dumps(dict(chart=dict(result=[item]))).encode()

    def test_verified_early_close_before_weekend(self):
        prices, source = daily.closes('BRK.B', self.days, asof=self.asof)
        self.assertEqual(prices, [100, 101, 102])
        self.assertIn('StockAnalysis', source)
        self.assertTrue(any('/s/BRK.B/' in url for url in self.urls))

    def test_no_secondary_on_complete_data(self):
        self.prices[-1] = 102
        self.assertEqual(daily.closes('BRK.B', self.days, asof=self.asof)[0], self.prices)
        self.assertEqual(len(self.urls), 1)

    def test_reject_unverified_windows(self):
        for attr, bad in [('previous', 105), ('next', '2026-12-01'), ('next', '2026-11-27'),
                          ('prices', [100, None, 102]), ('rows', self.rows + self.rows),
                          ('rows', [dict(self.rows[0], c=50), *self.rows[1:]]),
                          ('rows', self.rows[:-1])]:
            with self.subTest(attr=attr), patch.object(self, attr, bad), self.assertRaises(ValueError):
                daily.closes('BRK.B', self.days, asof=self.asof)

    def test_fred_default_user_agent_only(self):
        with patch.object(http, 'get', self.original), patch.object(http, '_open', side_effect=ValueError) as fetch:
            for host in ('fred.stlouisfed.org', 'query1.finance.yahoo.com'):
                with self.assertRaises(ValueError):
                    http.get('https://' + host + '/graph/fredgraph.csv')
                self.assertEqual(fetch.call_args.args[0].has_header('User-agent'), not host.startswith('fred.'))

    def test_half_cent_float32_representation(self):
        self.prices[0] = 347.7300109863281
        self.rows[0]['c'] = 347.725
        self.assertEqual(daily.closes('BRK.B', self.days, asof=self.asof)[0][0], self.prices[0])
        self.rows[0]['c'] = 347.7249
        with self.assertRaises(ValueError):
            daily.closes('BRK.B', self.days, asof=self.asof)

    def test_future_next_bar_is_not_proof(self):
        with self.assertRaises(ValueError):
            daily.closes('BRK.B', self.days, asof=datetime(2026, 11, 30, 9, 45, tzinfo=NY_TZ))

    def test_wrong_symbol_and_duplicate_primary(self):
        with self.assertRaises(ValueError):
            daily.closes('MSFT', self.days)
        sessions = self.days.copy()
        with patch.object(self, 'days', [sessions[0], sessions[0], sessions[2]]):
            with self.assertRaises(ValueError):
                daily.closes('BRK.B', sessions)
