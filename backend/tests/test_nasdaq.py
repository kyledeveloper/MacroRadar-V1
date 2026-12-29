"""Offline Nasdaq adapter, projection and estimate contracts."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from radar.application import _current, dashboard
from radar.data import nasdaq, spy
from radar.data.store import publish, writer
from radar.core.rates import RateCurve

NOW = datetime(2026,10,9,19,tzinfo=timezone.utc)


def sample(expiries=('261012','261023','261120')):
    rows = []
    for exp in expiries:
        rows.append(dict(strike=None, expirygroup=exp))
        for k in (590,600,610):
            rows.append(dict(strike=str(k),drillDownURL=f'/spy---{exp}c{k*1000:08}',
                             c_Bid='8',c_Ask='9',c_Openinterest='1,000',
                             p_Bid='8',p_Ask='9',p_Openinterest='900'))
    rows[1]['p_Openinterest'] = '--'
    return dict(data=dict(totalRecord=len(rows),lastTrade='LAST TRADE: $600.00 (AS OF OCT 9, 2026 3:00 PM ET)',
                          table=dict(asOf=None,rows=rows)),status=dict(rCode=200))


class NasdaqTests(unittest.TestCase):
    def setUp(self):
        self.payload = sample()
        self.rates = RateCurve({1:.04},asof='2026-10-08')

    def fetch(self):
        with patch('radar.data.http.get',return_value=json.dumps(self.payload).encode()) as get, \
             patch('radar.data.nasdaq.monotonic',side_effect=[0,0]):
            snapshot = nasdaq.fetch(NOW)
        self.assertIn('money=all',get.call_args.args[0])
        self.assertIn('callput=callput',get.call_args.args[0])
        return snapshot

    def test_unknown_oi_preserves_pairing_quote(self):
        snap = self.fetch()
        unknown = [r for r in snap.rows if r['open_interest'] is None]
        self.assertEqual(len(unknown),1)
        self.assertEqual(unknown[0]['bid'],8)
        self.assertEqual((snap.oi_known,snap.oi_total),(17,18))

    def test_no_credentials_selects_estimate(self):
        snap = self.fetch()
        with patch.dict('os.environ',{},clear=True), patch('radar.data.nasdaq.fetch',return_value=snap):
            report = spy.collect(NOW,self.rates)
        g=report['gex']
        self.assertIsNotNone(g['value'])
        self.assertEqual(g['quality'],'estimated')
        self.assertIsNone(g['observed_at'])
        self.assertIsNone(g['open_interest_date'])
        self.assertEqual(g['reason'],'nasdaq_estimate')
        self.assertEqual(g['oi_total'],18)
        self.assertEqual(_current('gex',g,NOW)['status'],'fresh')
        self.assertEqual(_current('gex',g,NOW+timedelta(minutes=46))['status'],'stale')
        self.assertEqual(_current('gex',g,NOW-timedelta(seconds=1))['status'],'stale')

    def test_reject_truncation_duplicate_wrong_root_and_missing_price(self):
        good=deepcopy(self.payload)
        for change in ('total','duplicate','root','spot','oi'):
            self.payload=deepcopy(good)
            d=self.payload['data']
            if change=='total': d['totalRecord']+=1
            if change=='duplicate': d['table']['rows'][2]=deepcopy(d['table']['rows'][1])
            if change=='root': d['table']['rows'][1]['drillDownURL']='/qqq---261012c00600000'
            if change=='spot': d['lastTrade']='--'
            if change=='oi': d['table']['rows'][1]['c_Openinterest']='-1'
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.fetch()

    def test_bad_quotes_never_use_last(self):
        self.payload['data']['table']['rows'][1].update(c_Bid='--',c_Last='123',p_Bid='20',p_Ask='10')
        snap=self.fetch()
        self.assertIsNone(snap.rows[0]['bid'])
        self.assertIsNone(snap.rows[1]['bid'])

    def test_unsolved_or_missing_expirations_cannot_publish_partial_window(self):
        snap=self.fetch()
        snap.rows[-1]['open_interest']=None
        snap.rows[-3]['open_interest']=None
        snap.rows[-5]['open_interest']=None
        with self.assertRaises(ValueError):
            spy.estimate(snap,self.rates)

    def test_zero_open_interest_book_is_not_zero_gex(self):
        snap=self.fetch()
        for r in snap.rows:
            r['open_interest']=0
        with self.assertRaises(ValueError):
            spy.estimate(snap,self.rates)

    def test_no_trusted_curve_cannot_calculate(self):
        with self.assertRaises(ValueError):
            spy.estimate(self.fetch(),RateCurve(is_fallback=True))

    def test_api_reads_keep_quality_and_never_request_network(self):
        import tempfile
        from pathlib import Path
        from radar.data.store import writer,publish
        from radar.api import response
        report=spy.estimate(self.fetch(),self.rates)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with writer(root) as db:
                publish(db,NOW,report)
            with patch('socket.getaddrinfo',side_effect=AssertionError('network')):
                status,body=response('/api/v1/macro',root,NOW,'live')
            g=json.loads(body)['metrics']['gex']
        self.assertEqual(status,200)
        self.assertEqual(g['quality'],'estimated')
        self.assertIsNone(g['observed_at'])
        self.assertEqual(g['oi_known'],17)
    def test_entire_unknown_expiry_is_disclosed_without_inventing_exposure(self):
        snap=self.fetch()
        for row in snap.rows[-6:]:
            row['open_interest']=None
        result=spy.estimate(snap,self.rates)
        self.assertEqual(result['gex']['oi_empty_expiries'],['2026-11-20'])
        self.assertEqual(result['gex']['quality'],'estimated')
    def test_explicit_nasdaq_overrides_other_feed_credentials(self):
        snap=self.fetch()
        with patch.dict('os.environ',{'RADAR_SPY_SOURCE':'nasdaq','APCA_API_KEY_ID':'test',
                                     'APCA_API_SECRET_KEY':'test'},clear=True), \
             patch('radar.data.nasdaq.fetch',return_value=snap) as free, \
             patch('radar.data.opra.fetch',side_effect=AssertionError('OPRA')):
            result=spy.collect(NOW,self.rates)
        free.assert_called_once()
        self.assertEqual(result['gex']['quality'],'estimated')

    def test_bad_source_configuration_never_silently_switches(self):
        with patch.dict('os.environ',{'RADAR_SPY_SOURCE':'typo'},clear=True), \
             patch('radar.data.nasdaq.fetch',side_effect=AssertionError('network')),self.assertRaises(ValueError):
            spy.collect(NOW,self.rates)
    def test_retrieval_timestamp_includes_request_duration(self):
        with patch('radar.data.http.get',return_value=json.dumps(self.payload).encode()), \
             patch('radar.data.nasdaq.monotonic',side_effect=[10,12]):
            result=nasdaq.fetch(NOW)
        self.assertEqual(result.fetched,NOW+timedelta(seconds=2))
    def test_known_zero_expiry_is_distinct_from_unknown_interest(self):
        snap=self.fetch()
        for row in snap.rows[-6:]:
            row['open_interest']=0
        result=spy.estimate(snap,self.rates)
        self.assertEqual(result['gex']['oi_empty_expiries'],[])
    def test_legacy_consumers_also_see_estimate_quality(self):
        import tempfile
        from pathlib import Path
        from radar.data.store import writer,publish
        from radar.application import dashboard
        report=spy.estimate(self.fetch(),self.rates)
        with tempfile.TemporaryDirectory() as tmp:
            with writer(Path(tmp)) as db:
                publish(db,NOW,report)
            view=dashboard(Path(tmp),NOW)['extended_macro']['tier3_breadth']
        self.assertTrue(view['is_gex_fallback'])
        self.assertIsNotNone(view['spy_net_gex_billions'])
        self.assertEqual(view['spy_gex_quality'],'estimated')
        self.assertIsNone(view['spy_gex_observed_at'])

    def test_fresh_complete_estimate_exposes_model_sign_without_legacy_signal(self):
        report = spy.estimate(self.fetch(), self.rates)
        self.assertEqual(report['gex']['regime'], 'UNAVAILABLE')
        report['gex']['regime'] = 'POSITIVE_GAMMA'
        report['flip'].update(value=600.5, status='fresh', reason='nasdaq_estimate')
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with writer(root) as db:
                publish(db, NOW, report)
            fresh = dashboard(root, NOW)
            stale = dashboard(root, NOW + timedelta(minutes=46))
        gex = fresh['metrics']['gex']
        self.assertEqual(gex['status'], 'fresh')
        self.assertFalse(gex['coverage_limited'])
        self.assertEqual(gex['regime'], 'UNAVAILABLE')
        self.assertEqual(gex['model_regime'], 'POSITIVE_GAMMA')
        self.assertEqual(fresh['metrics']['flip']['value'], 600.5)
        self.assertNotIn('model_regime', stale['metrics']['gex'])
        legacy = fresh['extended_macro']['tier3_breadth']
        self.assertEqual(legacy['spy_net_gex_billions'], gex['value'])
        self.assertTrue(legacy['is_gex_fallback'])
        self.assertEqual(legacy['spy_gamma_regime'], 'UNAVAILABLE')
        self.assertIsNone(legacy['spy_zero_gamma_level'])

    def test_each_known_expiry_needs_own_side_quotes(self):
        snap=self.fetch()
        for row in snap.rows[-6:]:
            if row['cp']=='P':row['bid']=row['ask']=None
        with self.assertRaises(ValueError):
            spy.estimate(snap,self.rates)

    def test_date_only_evidence_can_support_reference_without_a_current_signal(self):
        good_trade = self.payload['data']['lastTrade']
        for last_trade, table_asof, expected_date, expected_status in (
            (good_trade, None, '2026-10-09', 'fresh'),
            ('LAST TRADE: $600.00 (AS OF OCT 9, 2026)', None, '2026-10-09', 'reference'),
            ('LAST TRADE: $600.00 (AS OF OCT 9, 2026)', '2026-10-09T18:59:00Z', '2026-10-09', 'reference'),
            ('LAST TRADE: $600.00 (AS OF OCT 8, 2026)', None, '2026-10-08', 'stale'),
            ('LAST TRADE: $600.00 (AS OF OCT 12, 2026)', None, None, 'stale'),
            ('LAST TRADE: $600.00 (AS OF OCT 10, 2026)', None, None, 'stale'),
            ('LAST TRADE: $600.00 (AS OF SEP 31, 2026)', None, None, 'stale'),
            ('LAST TRADE: $600.00', '2026-10-09', None, 'stale'),
            (good_trade, '2026-10-08T19:00:00Z', '2026-10-09', 'stale'),
            (good_trade, '2026-10-09T18:14:00Z', '2026-10-09', 'stale'),
            (good_trade, '2026-10-09T19:01:00Z', '2026-10-09', 'stale'),
            (good_trade, '2026-10-09T18:59:00', '2026-10-09', 'stale'),
            (good_trade, '2026-10-09T18:16:00Z', '2026-10-09', 'fresh'),
        ):
            with self.subTest(last_trade=last_trade, table_asof=table_asof):
                self.payload['data']['lastTrade'] = last_trade
                self.payload['data']['table']['asOf'] = table_asof
                estimate = spy.estimate(self.fetch(), self.rates)['gex']
                current = _current('gex', estimate, NOW)
                self.assertEqual(current['status'], expected_status)
                self.assertEqual(current['source_asof'], expected_date)
                self.assertEqual(current['table_asof'], table_asof)
                self.assertTrue(current['quote_time_unknown'])
                self.assertIsNone(current['observed_at'])
                self.assertIsNotNone(current['value'])
                if expected_status != 'fresh':
                    self.assertEqual(current['regime'], 'UNAVAILABLE')
                    self.assertNotIn('model_regime', current)
                if table_asof == '2026-10-09T18:16:00Z':
                    self.assertEqual(_current('gex', estimate, NOW + timedelta(minutes=2))['status'], 'stale')
                if table_asof == '2026-10-09T19:01:00Z':
                    self.assertEqual(_current('gex', estimate, NOW + timedelta(minutes=2))['status'], 'stale')

    def test_nasdaq_underlying_time_is_separate_and_observes_et_offset_and_close(self):
        for label, downloaded, expiries, expected_stamp, expected_status in (
            ('OCT 9, 2026 12:00 PM ET', '2026-10-09T16:00:30+00:00',
             ('261012', '261023', '261120'), '2026-10-09T12:00:00-04:00', 'fresh'),
            ('OCT 9, 2026 12:00 AM ET', '2026-10-09T16:00:30+00:00',
             ('261012', '261023', '261120'), '2026-10-09T00:00:00-04:00', 'stale'),
            ('DEC 24, 2026 10:19 AM ET', '2026-12-24T15:19:30.877851+00:00',
             ('261228', '270108', '270129'), '2026-12-24T10:19:00-05:00', 'fresh'),
            ('DEC 24, 2026 12:59 PM ET', '2026-12-24T17:59:30+00:00',
             ('261228', '270108', '270129'), '2026-12-24T12:59:00-05:00', 'fresh'),
            ('DEC 24, 2026 1:00 PM ET', '2026-12-24T18:00:30+00:00',
             ('261228', '270108', '270129'), '2026-12-24T13:00:00-05:00', 'reference'),
            ('NOV 26, 2026 10:19 AM ET', '2026-11-26T15:19:30+00:00',
             ('261127', '261211', '261231'), None, 'stale'),
        ):
            with self.subTest(label=label):
                fetch_time = datetime.fromisoformat(downloaded)
                self.payload = sample(expiries)
                self.payload['data']['lastTrade'] = f'LAST TRADE: $600.00 (AS OF {label})'
                book = spy.estimate(nasdaq.parse(self.payload, fetch_time), self.rates)
                for key, metric in book.items():
                    current = _current(key, metric, fetch_time)
                    self.assertEqual(current['underlying_timestamp'], expected_stamp)
                    self.assertIsNone(current['observed_at'])
                    self.assertIsNone(current['open_interest_date'])
                    self.assertTrue(current['quote_time_unknown'])
                gex = _current('gex', book['gex'], fetch_time)
                self.assertEqual(gex['status'], expected_status)
                if label == 'DEC 24, 2026 12:59 PM ET':
                    self.assertEqual(_current('gex', gex, fetch_time + timedelta(seconds=30))['status'], 'reference')

    def test_nasdaq_underlying_time_must_be_supported_at_fetch_and_read(self):
        for label, expected in (
            ('OCT 9, 2026 3:00 PM ET', 'fresh'),
            ('OCT 9, 2026 2:15 PM ET', 'fresh'),
            ('OCT 9, 2026 2:14 PM ET', 'stale'),
            ('OCT 9, 2026 3:01 PM ET', 'stale'),
            ('OCT 8, 2026 3:00 PM ET', 'stale'),
            ('OCT 9, 2026 3:00 PM', 'stale'),
            ('OCT 9, 2026 3:00 PM UTC', 'stale'),
            ('OCT 9, 2026 3:60 PM ET', 'stale'),
            ('OCT 9, 2026 00:00 PM ET', 'stale'),
        ):
            with self.subTest(label=label):
                self.payload['data']['lastTrade'] = f'LAST TRADE: $600.00 (AS OF {label})'
                gex = spy.estimate(self.fetch(), self.rates)['gex']
                self.assertEqual(_current('gex', gex, NOW)['status'], expected)
                if label in ('OCT 9, 2026 3:01 PM ET', 'OCT 9, 2026 2:15 PM ET'):
                    self.assertEqual(_current('gex', gex, NOW + timedelta(minutes=2))['status'], 'stale')
                if label == 'OCT 9, 2026 3:00 PM ET':
                    future = dict(gex, underlying_timestamp=(NOW + timedelta(minutes=1)).isoformat())
                    self.assertEqual(_current('gex', future, NOW + timedelta(minutes=2))['status'], 'stale')
        after_open = NOW.replace(hour=13, minute=31)
        self.payload['data']['lastTrade'] = 'LAST TRADE: $600.00 (AS OF OCT 9, 2026 9:29 AM ET)'
        gex = spy.estimate(nasdaq.parse(self.payload, after_open), self.rates)['gex']
        self.assertEqual(_current('gex', gex, after_open)['status'], 'stale')

    def test_session_boundary_applies_to_estimated_and_verified_values(self):
        regular_close = datetime(2026, 10, 9, 20, tzinfo=timezone.utc)
        early_close = datetime(2026, 11, 27, 18, tzinfo=timezone.utc)
        for close in (regular_close, early_close):
            stamp = close - timedelta(minutes=2)
            for estimated in (True, False):
                with self.subTest(close=close, estimated=estimated):
                    fields = (dict(observed_at=None, fetched_at=stamp.isoformat(), quality='estimated',
                                   quote_time_unknown=True, coverage_limited=False,
                                   underlying_timestamp=stamp.isoformat(),
                                   source_asof=stamp.date().isoformat(), source_date_conflict=False)
                              if estimated else dict(observed_at=stamp.isoformat()))
                    metric = dict(fields, value=1, status='fresh', regime='POSITIVE_GAMMA')
                    self.assertEqual(_current('gex', metric, stamp)['status'], 'fresh')
                    expected = 'reference' if estimated else 'stale'
                    self.assertEqual(_current('gex', metric, close)['status'], expected)
                    self.assertEqual(_current('gex', metric, close)['value'], metric['value'])
                    after_close = dict(metric, fetched_at=close.isoformat()) if estimated else dict(
                        metric, observed_at=close.isoformat())
                    self.assertEqual(_current('gex', after_close, close)['status'], expected)
        before_open = datetime(2026, 10, 9, 13, 29, tzinfo=timezone.utc)
        for day in (before_open, before_open + timedelta(days=1, hours=1),
                    datetime(2026, 11, 26, 15, tzinfo=timezone.utc)):
            metric = dict(value=1, status='fresh', quality='estimated', quote_time_unknown=True,
                          source_date_conflict=False, coverage_limited=False,
                          observed_at=None, source_asof=day.date().isoformat(), fetched_at=day.isoformat())
            self.assertEqual(_current('gex', metric, day + timedelta(seconds=30))['status'], 'stale')

    def test_reference_survives_holiday_and_weekend_until_next_open(self):
        self.payload = sample(('261228', '270108', '270129'))
        self.payload['data']['lastTrade'] = 'LAST TRADE: $600.00 (AS OF DEC 24, 2026)'
        fetched = datetime.fromisoformat('2026-12-24T19:30:00-05:00')
        reopening = datetime.fromisoformat('2026-12-28T09:30:00-05:00')
        report = spy.estimate(nasdaq.parse(self.payload, fetched), self.rates)
        report['flip'].update(value=600.5, status='fresh')
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with writer(root) as db:
                publish(db, fetched, report)
            premarket = dashboard(root, reopening - timedelta(seconds=1))
            self.assertIsNone(premarket['extended_macro']['tier3_breadth']['spy_zero_gamma_level'])
            for key in ('gex', 'flip'):
                reading = premarket['metrics'][key]
                self.assertEqual(reading['status'], 'reference')
                self.assertEqual(reading['value'], report[key]['value'])
                self.assertNotIn('model_regime', reading)
                self.assertNotIn('crossings', reading)
                reloaded = dict(report[key], fetched_at=reopening.isoformat())
                self.assertEqual(_current(key, reloaded, reopening)['status'], 'stale')
                failed = dict(report[key], status='stale', reason='source_error')
                self.assertEqual(_current(key, failed, fetched)['reason'], 'source_error')

    def test_reference_valuation_and_inventory_do_not_follow_retrieval_clock(self):
        self.payload = sample(('261012', '261023', '261120', '261125'))
        self.payload['data']['lastTrade'] = 'LAST TRADE: $600.00 (AS OF OCT 9, 2026)'
        cases = (
            '2026-10-09T17:00:00-04:00',
            '2026-10-11T17:00:00-04:00',
            '2026-10-12T09:00:00-04:00',
        )
        results = []
        for clock in cases:
            fetched = datetime.fromisoformat(clock)
            with patch('radar.data.http.get', return_value=json.dumps(self.payload).encode()) as get, \
                    patch('radar.data.nasdaq.monotonic', side_effect=[0, 0]):
                snapshot = nasdaq.fetch(fetched)
            self.assertIn('fromdate=2026-10-09', get.call_args.args[0])
            self.assertEqual(snapshot.valuation.isoformat(), '2026-10-09T16:00:00-04:00')
            report = spy.estimate(snapshot, self.rates)
            self.assertEqual(report['gex']['fetched_at'], fetched.isoformat())
            self.assertEqual(_current('gex', report['gex'], fetched)['status'], 'reference')
            results.append((report['gex']['net_usd'], report['gex']['included'], report['flip']['value']))
        self.assertEqual(results, [results[0]] * len(cases))

    def test_pre_p0_snapshot_remains_visible_without_legacy_actionable_flip(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = dict(source='Nasdaq public delayed', observed_at=None, quality='estimated',
                       fetched_at=NOW.isoformat(), status='fresh', reason='nasdaq_estimate')
            with writer(root) as db:
                publish(db, NOW, dict(gex=dict(old, value=0.1, regime='POSITIVE_GAMMA'),
                                      flip=dict(old, value=600.5)))
            view = dashboard(root, NOW)
        self.assertEqual(view['metrics']['gex']['status'], 'stale')
        self.assertEqual(view['metrics']['flip']['value'], 600.5)
        self.assertTrue(view['metrics']['gex']['quote_time_unknown'])
        legacy = view['extended_macro']['tier3_breadth']
        self.assertEqual(legacy['spy_gamma_regime'], 'UNAVAILABLE')
        self.assertIsNone(legacy['spy_zero_gamma_level'])

    def test_coverage_counts_use_own_quotes_known_zero_and_nearest_per_expiry(self):
        snapshot = self.fetch()
        for row in snapshot.rows:
            if row['expiry'] == '2026-10-12' and row['strike'] == 600:
                if row['cp'] == 'C':
                    row['bid'] = row['ask'] = None
                else:
                    row['open_interest'] = 0
            elif row['expiry'] == '2026-10-23' and row['strike'] == 600:
                row['strike'] = 603
            elif row['expiry'] == '2026-11-20' and row['strike'] == 600:
                row['strike'] = 607
                row['open_interest'] = None
        model_flip = dict(status='found', price=600.5, grid_sign='crosses_neg_to_pos',
                          crossings=[dict(price=600.5, direction='neg_to_pos')])
        compute = spy.compute_gex
        def with_flip(*args, **kwargs):
            return dict(compute(*args, **kwargs), gamma_flip=model_flip)

        with patch.object(spy, 'compute_gex', side_effect=with_flip):
            book = spy.estimate(snapshot, self.rates)
        self.assertEqual(book['gex']['atm_by_expiry'], [
            dict(expiry='2026-10-12', atm_known=2, atm_total=2, atm_usable=1,
                 nearest_outside_band=False, atm_missing_sides=0),
            dict(expiry='2026-10-23', atm_known=2, atm_total=2, atm_usable=2,
                 nearest_outside_band=False, atm_missing_sides=0),
            dict(expiry='2026-11-20', atm_known=0, atm_total=2, atm_usable=0,
                 nearest_outside_band=True, atm_missing_sides=0),
        ])
        for item in book.values():
            self.assertEqual((item['atm_known'], item['atm_total'], item['atm_usable']), (4, 6, 3))
            self.assertTrue(item['coverage_limited'])
        self.assertEqual(book['flip']['value'], 600.5)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with writer(root) as db:
                publish(db, NOW, book)
            view = dashboard(root, NOW)
        self.assertEqual(view['metrics']['gex']['regime'], 'UNAVAILABLE')
        self.assertNotIn('model_regime', view['metrics']['gex'])
        self.assertEqual(view['metrics']['flip']['value'], 600.5)
        self.assertIsNone(view['extended_macro']['tier3_breadth']['spy_zero_gamma_level'])

    def test_new_search_outcomes_cannot_republish_prior_flip(self):
        snapshot = self.fetch()
        compute = spy.compute_gex
        for status, sign, crossings, reason in (
            ('no_neg_to_pos', 'pos_to_neg_only', [dict(price=605.5, direction='pos_to_neg')], 'reverse_only'),
            ('search_incomplete', None, [dict(price=600.5, direction='neg_to_pos')], 'search_incomplete'),
            ('no_neg_to_pos', 'all_positive', [], 'no_crossing'),
        ):
            with self.subTest(reason=reason), TemporaryDirectory() as tmp:
                root = Path(tmp)
                observed = spy.estimate(snapshot, self.rates)
                prior_flip = dict(observed['flip'], value=601.5, status='fresh', reason='nasdaq_estimate')
                outcome = dict(status=status, price=None, grid_sign=sign, crossings=crossings)
                with patch.object(spy, 'compute_gex', side_effect=lambda *a, **kw: dict(
                    compute(*a, **kw), gamma_flip=outcome
                )):
                    latest = spy.estimate(snapshot, self.rates)
                with writer(root) as db:
                    publish(db, NOW, dict(observed, flip=prior_flip))
                    publish(db, NOW, latest)
                flip = dashboard(root, NOW)['metrics']['flip']
                expired = dashboard(root, NOW + timedelta(minutes=46))['metrics']['flip']
                self.assertIsNone(flip['value'])
                self.assertEqual(flip['reason'], reason)
                self.assertEqual(flip['search_status'], status)
                self.assertEqual(flip['crossings'], crossings)
                self.assertEqual(expired['status'], 'stale')
                self.assertEqual(expired['reason'], 'stale')
                self.assertFalse(expired.get('crossings'))

    def test_verified_file_retains_strict_validation_and_discloses_weak_atm_coverage(self):
        options = []
        for expiry in ('261012', '261023', '261120'):
            for strike in (595, 600, 605):
                for side in 'CP':
                    options.append(dict(option=f'SPY{expiry}{side}{strike*1000:08}', bid=8, ask=9,
                                        open_interest=1000))
        options[2].update(bid=None, ask=None)
        payload = dict(timestamp=NOW.isoformat(), open_interest_date='2026-10-08',
                       contracts=[option['option'] for option in options],
                       data=dict(current_price=600, options=options))
        chain = spy.read_chain(payload, NOW)
        book = spy.calculate(chain, self.rates)
        self.assertIsNotNone(book['gex']['value'])
        self.assertFalse(book['gex']['quote_time_unknown'])
        self.assertTrue(book['gex']['coverage_limited'])
        self.assertEqual(book['gex']['atm_usable'], 17)
        self.assertEqual(book['gex']['regime'], 'UNAVAILABLE')
        with self.assertRaises(ValueError):
            spy.read_chain(dict(payload, contracts=payload['contracts'][:-1]), NOW)
        options.pop(2)
        payload['contracts'] = [option['option'] for option in options]
        book = spy.calculate(spy.read_chain(payload, NOW), self.rates)
        self.assertEqual(book['gex']['atm_usable'], book['gex']['atm_total'])
        self.assertEqual(book['gex']['atm_by_expiry'][0]['atm_missing_sides'], 1)
        self.assertTrue(book['gex']['coverage_limited'])
        self.assertEqual(book['gex']['regime'], 'UNAVAILABLE')

    def test_nearest_outside_the_band_limits_even_usable_coverage(self):
        snapshot = self.fetch()
        for row in snapshot.rows:
            if row['expiry'] == '2026-10-12' and row['strike'] == 600:
                row['strike'] = 607
        book = spy.estimate(snapshot, self.rates)
        gex = book['gex']
        self.assertEqual((gex['atm_known'], gex['atm_total'], gex['atm_usable']), (6, 6, 6))
        self.assertTrue(gex['atm_by_expiry'][0]['nearest_outside_band'])
        self.assertTrue(gex['coverage_limited'])
        self.assertEqual(gex['regime'], 'UNAVAILABLE')
