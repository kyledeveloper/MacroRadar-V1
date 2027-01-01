import csv
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse

from radar.core.market_sessions import NY_TZ, is_nyse_trading_day, session_close
from radar.core.rates import RateCurve
from radar.equities import collect, import_csv, summary
from radar.equities.reference import rank, solve_reference

DAY = date(2026, 10, 7)
NOW = datetime(2026, 10, 7, 17, tzinfo=NY_TZ)
RATES = RateCurve({0.1: 0.04}, asof=str(DAY))


def sessions(n):
    d = DAY
    result = []
    while len(result) < n:
        if is_nyse_trading_day(d):
            result.append(d)
        d -= timedelta(days=1)
    return result


def leg(d=DAY, ticker='AAPL', days=30, bid=3):
    close = datetime.combine(d, session_close(d, 'cash_regular'), NY_TZ)
    expiry = d + timedelta(days=days)
    return dict(symbol=ticker, session=str(d), contract=f'{ticker}{expiry:%y%m%d}C00100000',
                bid=bid, ask=bid+.1, quote_at=(close-timedelta(minutes=1)).isoformat(),
                close_symbol=ticker, bar_at=close.replace(hour=0).isoformat(),
                spot=100, rate=.04, rate_date=str(d), dividend_yield=0,
                retrieved_at=(close+timedelta(minutes=30)).isoformat(),
                feed='alpaca-opra-sip', method='call30-v1')


class EquityTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'quotes.csv'

    def ingest(self, rows):
        with self.path.open('w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
        return import_csv(self.db, self.path, NOW)

    def test_threshold_replay_and_conflict(self):
        history = [leg(d, bid=4 if d == DAY else 3) for d in sessions(180)
                   if is_nyse_trading_day(d+timedelta(days=30))][:90]
        self.assertEqual(self.ingest(history[1:]), 89)
        self.assertIsNone(summary(self.db, NOW, ['AAPL'])['ivr'])
        self.assertEqual(self.ingest(history), 1)
        self.assertEqual(self.ingest(history), 0)
        self.assertEqual(summary(self.db, NOW, ['AAPL','aapl'])['ivr'], 100)
        self.assertEqual(summary(self.db, NOW, ['AAPL','MSFT'])['eligible'], 1)
        self.assertIsNone(summary(self.db, NOW, ['AAPL','MSFT'])['ivr'])
        self.assertIsNone(summary(self.db, NOW+timedelta(days=7), ['AAPL'])['ivr'])
        self.assertEqual(self.ingest([leg(bid=5)]), 0)
        self.assertIsNone(summary(self.db, NOW, ['AAPL'])['ivr'])

    def test_conflict_invalidates_current_and_subsequent_history(self):
        from radar import backfill, collector
        from radar.application import dashboard
        from radar.data.history import read_history, save
        from radar.data.store import writer
        root = self.path.parent
        days = [d for d in sessions(180) if is_nyse_trading_day(d+timedelta(days=30))][:90]
        with patch.object(collector, "datetime", wraps=datetime) as clock:
            clock.now.return_value = NOW
            self.ingest([leg(d, bid=4 if d == DAY else 3) for d in days])
            collector.ingest(root, self.path, ["AAPL"])
            self.assertEqual(read_history(root, NOW, "ivr", 30)["rows"][0]["value"], 100)
            with writer(root) as db, db:
                save(db, [("ivr", str(days[1]), 50, "Custom", "close")])
            self.ingest([leg(days[1], bid=5)])
            collector.ingest(root, self.path, ["AAPL"])
            self.assertIsNone(dashboard(root, NOW)["metrics"]["ivr"]["value"])
            self.assertEqual(read_history(root, NOW, "ivr", 30)["rows"], [])
            with patch.object(backfill, "_public", return_value=[]):
                backfill.run(root, NOW, 30, ["AAPL"])
            self.assertEqual(read_history(root, NOW, "ivr", 30)["rows"], [])

    def test_conflict_recomputes_rank_when_coverage_remains(self):
        from radar import equities
        from radar.data.history import save
        from radar.equities import store
        days = sessions(91)
        store.initialize(self.db)
        store.pool_record(self.db, "Custom", DAY, ["AAPL"], NOW, None)
        with self.db:
            for index, day in enumerate(days):
                iv = .3 if index == 0 else .4 if index == 1 else .2
                store.save_iv(self.db, dict(symbol="AAPL", session=str(day), iv=iv, legs=[{"iv": iv}]))
            save(self.db, [("ivr", str(DAY), 50, "Custom", "close")])
            store.save_iv(self.db, dict(symbol="AAPL", session=str(days[1]), iv=.5, legs=[{"iv": .5}]))
            equities.reconcile_ivr(self.db, through=str(days[1]))
            self.assertEqual(self.db.execute("SELECT value FROM metric_eod").fetchone()[0], 50)
            equities.reconcile_ivr(self.db)
            self.assertEqual(self.db.execute("SELECT value FROM metric_eod").fetchone()[0], 100)

    def test_rank_window(self):
        self.assertIsNone(rank([1]*89))
        self.assertEqual(rank([1]*90), .5)
        self.assertAlmostEqual(rank([.1, .2]+[.101]*88), .01)
        self.assertEqual(rank([.1]*89+[.2]), 1)
        self.assertAlmostEqual(rank([.1]+[.2]*250+[.15]), .5)
        self.assertEqual(rank([.1]+[.2]*251+[.15]), 0)

    def test_minimum_coverage_and_custom_membership(self):
        names = ['AAPL', 'MSFT', 'NVDA', 'META', 'AMZN']
        days = [d for d in sessions(180) if is_nyse_trading_day(d+timedelta(days=30))][:90]
        self.ingest([leg(d, name) for name in names[:4] for d in days])
        self.assertEqual(summary(self.db, NOW, names)['ivr'], 50)
        self.assertIsNone(summary(self.db, NOW, names+['IBM'])['ivr'])

    def test_malformed_header_and_invalid_publication_time(self):
        with self.assertRaises(ValueError):
            self.ingest([{'symbol':'AAPL', 'iv':.22}])
        with self.assertRaises(ValueError):
            self.ingest([dict(leg(), retrieved_at='2026-10-07T16:14:59-04:00')])

    def test_release_clock_takes_precedence_over_date_string(self):
        with self.assertRaises(ValueError):
            self.ingest([dict(leg(), quote_at='2026-10-07T16:00:00.000000001-04:00')])

    @patch.dict(os.environ, {'APCA_API_KEY_ID':'example', 'APCA_API_SECRET_KEY':'fixture'})
    def test_opra_denial_preserves_all_breadth_batches(self):
        names = ['T'+chr(65+i//26)+chr(65+i%26) for i in range(51)]
        def partial(url, headers=None):
            if 'snapshots' in url:
                raise HTTPError(url, 403, 'denied', {}, None)
            if 'bars' in url:
                tickers = parse_qs(urlparse(url).query)['symbols'][0].split(',')
                series = json.loads(self.response(url))['bars']['AAPL']
                return json.dumps({'bars': {ticker:series for ticker in tickers}}).encode()
            return self.response(url)
        with patch('radar.data.http.get', side_effect=partial), patch('time.sleep'):
            collect(self.db, NOW, RATES, names)
        result = summary(self.db, NOW, names)
        self.assertEqual(result['reason'], 'entitlement_denied')
        self.assertEqual(result['breadth_count'], 51)

    def test_import_rollback_evidence_time_and_identity(self):
        for key, bad in [('close_symbol','TSLA'),('feed','indicative'),('method','other'),
                         ('spot','NaN'),('quote_at','2026-10-07T15:58:00'),
                         ('retrieved_at','2026-10-10T00:00:00Z'),('bar_at','2026-10-06T04:00:00Z'),
                         ('quote_at','2026-10-07T15:54:59-04:00'),('contract','TSLA261106C00100000')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.ingest([leg(sessions(2)[1]), dict(leg(), **{key: bad})])
        self.assertEqual(summary(self.db, NOW, ['AAPL'])['max_days'], 0)

    def test_early_close_and_holiday(self):
        d = date(2025, 11, 28)
        self.assertEqual(self.ingest([leg(d,days=28),leg(d,days=35)]), 1)
        with self.assertRaises(ValueError):
            self.ingest([dict(leg(d,days=28), quote_at='2025-11-28T15:59:00-05:00'),leg(d,days=35)])
        with self.assertRaises(ValueError):
            self.ingest([leg(date(2025, 11, 27))])

    def test_interpolation_and_alignment(self):
        left, right = leg(days=28), leg(days=36, bid=5)
        result = solve_reference([left, right], NOW)
        self.assertGreater(result['iv'], .25)
        self.assertLess(result['iv'], .42)
        with self.assertRaises(ValueError):
            solve_reference([left], NOW)
        with self.assertRaises(ValueError):
            solve_reference([left, dict(right, quote_at='2026-10-07T15:57:00-04:00')], NOW)

    def test_offline_reads_and_missing_entitlement(self):
        def yahoo(url, headers=None):
            symbol = urlparse(url).path.split('/')[-1]
            self.assertNotIn('alpaca', url)
            bars = {'meta': {'symbol': symbol}, 'timestamp': [
                datetime.combine(d, session_close(d, 'cash_regular'), NY_TZ).timestamp()
                for d in reversed(sessions(50))],
                'indicators': {'quote': [{'close': list(range(1, 51))}]}}
            return json.dumps({'chart': {'result': [bars]}}).encode()
        with patch.dict(os.environ, {}, clear=True), patch('radar.data.http.get', side_effect=yahoo):
            collect(self.db, NOW, RATES, ['BRK-B','BRK.B','BRK.A'])
        with patch('radar.data.http.get', side_effect=AssertionError):
            state = summary(self.db, NOW, ['BRK-B','BRK.B','BRK.A'])
        self.assertEqual(state['total'], 2)
        self.assertEqual(state['breadth'], 100)
        self.assertEqual(state['reason'], 'missing_credentials')

    def response(self, url, headers=None):
        query = parse_qs(urlparse(url).query)
        if '/stocks/bars' in url:
            return json.dumps({'bars': {'AAPL': [
                {'t': leg(d)['bar_at'], 'c': 100-i} for i,d in enumerate(sessions(50))
            ]}}).encode()
        if '/corporate-actions' in url:
            return b'{"corporate_actions": {}}'
        self.assertEqual(query['feed'], ['opra'])
        sample = leg()
        quote = {'bp':3, 'ap':3.1, 't':sample['quote_at']}
        return json.dumps({'snapshots': {sample['contract']: {'latestQuote':quote}}}).encode()

    @patch.dict(os.environ, {'APCA_API_KEY_ID':'example', 'APCA_API_SECRET_KEY':'fixture'})
    def test_live_adapter_and_checkpoint(self):
        with patch('radar.data.http.get', side_effect=self.response) as fetch:
            collect(self.db, NOW, RATES, ['AAPL'])
            state = summary(self.db, NOW, ['AAPL'])
            self.assertEqual(state['breadth'], 100)
            self.assertEqual(state['max_days'], 1)
            calls = fetch.call_count
            collect(self.db, NOW, RATES, ['AAPL'])
            self.assertEqual(fetch.call_count, calls)

    @patch.dict(os.environ, {'APCA_API_KEY_ID':'example', 'APCA_API_SECRET_KEY':'fixture'})
    def test_partial_pages_do_not_count(self):
        def broken(url, headers=None):
            page = json.loads(self.response(url, headers))
            if 'snapshots' in page:
                page['next_page_token'] = 'loop'
            return json.dumps(page).encode()
        with patch('radar.data.http.get', side_effect=broken):
            collect(self.db, NOW, RATES, ['AAPL'])
        state = summary(self.db, NOW, ['AAPL'])
        self.assertEqual(state['max_days'], 0)
        self.assertEqual(state['breadth'], 100)

    @patch.dict(os.environ, {'APCA_API_KEY_ID':'example', 'APCA_API_SECRET_KEY':'fixture'})
    def test_individual_timeout_retries_only_missing_work(self):
        from radar.collector import pool_due

        def outage(url, headers=None):
            if '/options/snapshots/' in url:
                raise TimeoutError()
            return self.response(url, headers)

        with patch('radar.data.http.get', side_effect=outage), patch('time.sleep'):
            collect(self.db, NOW, RATES, ['AAPL'])
        state = summary(self.db, NOW, ['AAPL'])
        self.assertEqual((state['breadth_count'], state['max_days']), (1, 0))
        self.assertFalse(pool_due(state, NOW + timedelta(minutes=30)))
        self.assertTrue(pool_due(state, NOW + timedelta(hours=2)))
        with patch('radar.data.http.get', side_effect=self.response) as resumed, patch('time.sleep'):
            collect(self.db, NOW + timedelta(hours=2), RATES, ['AAPL'])
        self.assertFalse(any('adjustment=split' in call.args[0] for call in resumed.call_args_list))
        state = summary(self.db, NOW + timedelta(hours=2), ['AAPL'])
        self.assertEqual(state['max_days'], 1)
        self.assertIsNone(state['collection_reason'])


    def test_public_window_is_ascending_at_adapter_and_latest_first_in_breadth(self):
        prices = list(range(1, 51))
        with patch.dict(os.environ, {}, clear=True), patch('time.sleep'), \
                patch('radar.data.daily.closes', return_value=(prices, 'verified feed')) as read:
            collect(self.db, NOW, RATES, ['AAPL'])
        read.assert_called_once_with('AAPL', sessions(50)[::-1])
        pool = summary(self.db, NOW, ['AAPL'])
        self.assertEqual(pool['breadth'], 100)
        self.assertEqual(pool['breadth_source'], 'verified feed')
        self.assertIsNone(pool['ivr'])

    def test_public_failure_preserves_progress_and_stops_a_prolonged_outage(self):
        first = (list(range(1, 51)), 'verified')
        symbols = ['A','B','C','D','E']
        with patch.dict(os.environ, {}, clear=True), patch('time.sleep'), \
                patch('radar.data.daily.closes', side_effect=[first]+[TimeoutError()]*4) as feed:
            collect(self.db, NOW, RATES, symbols)
        self.assertEqual(feed.call_count, 4)
        state = summary(self.db, NOW, symbols)
        self.assertEqual(state['breadth_count'], 1)
        self.assertEqual(state['reason'], 'provider_error')
        with patch.dict(os.environ, {}, clear=True), patch('time.sleep'), \
                patch('radar.data.daily.closes', return_value=first) as resumed:
            collect(self.db, NOW, RATES, symbols)
        self.assertEqual([c.args[0] for c in resumed.call_args_list], symbols[1:])
        self.assertEqual(summary(self.db, NOW, symbols)['breadth_count'], 5)

    def test_public_throttling_ends_pass(self):
        symbols = ['MSFT', 'SPY']
        with patch.dict(os.environ, {}, clear=True), patch('time.sleep'), \
                patch('radar.data.daily.closes', side_effect=HTTPError('https://example.org',429,'',{},None)) as feed:
            collect(self.db, NOW, RATES, symbols)
        self.assertEqual(feed.call_count, 1)
        self.assertEqual(summary(self.db, NOW, symbols)['reason'], 'rate_limit')

    def test_atm_limits_before_selection_and_import(self):
        far = dict(leg(), contract='AAPL261106C00130000')
        wide = dict(leg(), bid=2.69, ask=3.31)
        for row in (far, wide):
            with self.assertRaises(ValueError):
                solve_reference([row], NOW)
            with self.assertRaises(ValueError):
                self.ingest([row])
        edge = dict(leg(), contract='AAPL261106C00105000', bid=2.7, ask=3.3)
        self.assertEqual(solve_reference([wide,edge],NOW)['legs'][0]['strike'],105)
        self.assertEqual(self.ingest([wide,edge]),1)
        series = self.db.execute("SELECT series FROM equity_iv").fetchone()[0]
        self.assertNotEqual(series,'alpaca-opra-sip:call30-v1')
        self.db.execute("UPDATE equity_iv SET series='alpaca-opra-sip:call30-v1'")
        self.assertEqual(summary(self.db,NOW,['AAPL'])['max_days'],0)
