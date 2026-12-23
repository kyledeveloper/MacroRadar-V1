import json
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from radar.core.gex import compute_gex, year_fraction_to_expiry
from radar.core.rates import DEFAULT_RATE_CURVE, RateCurve
from radar.data.spy import read_chain, calculate, collect


class SpyTests(unittest.TestCase):
    def test_original_black76_replay(self):
        sample = json.loads(Path(__file__).with_name('spy_chain.json').read_text())
        rows = [SimpleNamespace(**dict(zip(sample['fields'], r))) for r in sample['rows']]
        result = compute_gex(rows, spot=sample['spot'], now=datetime.fromisoformat(sample['asof_iso']),
                             r=RateCurve(dict(DEFAULT_RATE_CURVE)))
        self.assertEqual(result['total_gex'], 3037297012.56)
        self.assertEqual(result['counts'], dict(included=3257, no_valid_quote=32, below_no_arb_floor=25, iv_unsolved=0))
        self.assertEqual(result['gamma_flip']['price'], 776.3522)
        self.assertEqual(result['forward_fallback_expiries'], [])
        self.assertEqual(result['expiry_scope']['count'], 14)
        self.assertEqual(result['unit'], 'usd_per_1pct_move')

    def test_expiry_close(self):
        self.assertIsNone(year_fraction_to_expiry('2026-11-27', datetime(2026,11,27,18,tzinfo=timezone.utc)))

    def setUp(self):
        self.now = datetime.fromisoformat('2026-10-09T19:00:00+00:00')
        self.rates = RateCurve({1: .04},asof="2026-10-08")
        self.data = {'timestamp': self.now.isoformat(), 'data': {'current_price': 600,
                     'options': [dict(option=f'SPY{exp}{side}00600000', bid=8, ask=9, open_interest=1000)
                                 for exp in ['261012', '261023', '261120','261218'] for side in 'CP']}}
        self.data.update(contracts=[item['option'] for item in self.data['data']['options']],
                         open_interest_date='2026-10-08')

    def test_silent_truncation_and_oi_provenance(self):
        for change in [dict(contracts=None), dict(open_interest_date=None),
                       dict(open_interest_date='2026-10-07'), dict(open_interest_date='2026-10-09'),
                       dict(data=dict(self.data['data'], options=self.data['data']['options'][:2]
                                      + self.data['data']['options'][4:]))]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                read_chain(dict(self.data, **change), self.now)

    def test_authenticated_chain_preserves_oi_date(self):
        with patch.dict('os.environ', {'APCA_API_KEY_ID':'test', 'APCA_API_SECRET_KEY':'test'}), \
             patch('radar.data.opra.fetch',return_value=(self.data, '2026-10-08')) as fetch:
            result = collect(self.now,self.rates)
        fetch.assert_called_once()
        self.assertEqual(result['gex']['open_interest_date'], '2026-10-08')
        self.assertIn('OPRA',result['gex']['source'])

    def test_balanced_is_zero(self):
        chain = read_chain(self.data,self.now)
        result = calculate(chain, self.rates)
        self.assertEqual(result['gex']['value'], 0)
        self.assertEqual(result['gex']['regime'], 'NEUTRAL_GAMMA')
        self.assertEqual(result['gex']['included'], 6)
        self.assertIsNone(result['flip']['value'])

    def test_invalid_or_incomplete_snapshot(self):
        for ts in [None, '2026-10-09T19:00', '2026-10-10T17:00:00Z', '2026-09-01T15:00:00Z']:
            with self.assertRaises(ValueError):
                read_chain(dict(self.data,timestamp=ts),self.now)
        data = self.data['data']
        for change in [dict(current_price=False), dict(options=data['options'][::2]),
                       dict(options=data['options'][:2]),dict(next_page_token='x'),
                       dict(options=data['options']+[dict(data['options'][0],bid=10)])]:
            with self.assertRaises(ValueError):
                read_chain(dict(self.data,data=dict(data,**change)),self.now)

    def test_missing_book_cannot_be_zero(self):
        for row in self.data['data']['options']:
            row['open_interest']=0
        with self.assertRaises(ValueError):
            calculate(read_chain(self.data,self.now),self.rates)

