"""Exposure attribution stays tied to the priced book and its valuation clock."""
import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from radar.api import response
from radar.core.gex import compute_gex
from radar.core.rates import RateCurve
from radar.data.spy import Chain, Row, calculate
from radar.data.store import publish, writer

NOW = datetime.fromisoformat("2026-12-24T15:00:00Z")
RATES = RateCurve({1: .043}, asof="2026-12-23")


def pair(day, calls=2000, puts=1000):
    return [Row(day, side, 700, 1.9, 2.1, oi) for side, oi in [('C', calls), ('P', puts)]]


def evaluate(rows, now=NOW):
    return compute_gex(rows, 700, now, RATES)


class AttributionTests(unittest.TestCase):
    def test_calendar_boundaries_and_non_overlapping_contributions(self):
        dates = [(NOW + timedelta(days=n)).date().isoformat() for n in (0, 1, 7, 8, 45)]
        groups = [pair(day) for day in dates]
        singles = [evaluate(rows)['total_gex'] for rows in groups]
        book = evaluate(sum(groups, []))
        analysis = book['analysis']
        b = analysis['buckets']
        for key, indices in [('same_day',[0]), ('days_1_7',[1,2]), ('days_8_45',[3,4]),
                             ('excluding_same_day',[1,2,3,4])]:
            self.assertEqual(b[key]['included'], 2 * len(indices))
            self.assertAlmostEqual(b[key]['value'], sum(singles[i] for i in indices), delta=.025)
        s = analysis['scenarios']
        self.assertEqual(s['base'], book['total_gex'])
        self.assertEqual(s['reverse'], -s['base'])
        self.assertAlmostEqual(s['long_both'], 3 * s['base'], delta=.02)
        self.assertEqual(s['short_both'], -s['long_both'])

    def test_empty_is_not_balanced_and_exclusions_stay_excluded(self):
        rows = pair('2026-12-24', 1000, 1000) + pair('2026-12-28', None, 0)
        rows.append(Row('2026-12-31', 'C', 710, None, None, 100))
        a = evaluate(rows)['analysis']
        self.assertEqual(a['buckets']['same_day'], dict(value=0, included=2))
        self.assertGreater(a['scenarios']['long_both'], 0)
        for key in ('days_1_7','days_8_45','excluding_same_day'):
            self.assertEqual(a['buckets'][key], dict(value=None, included=0))

    def test_ny_date_early_close_and_unclassifiable_books(self):
        stamp = datetime.fromisoformat('2026-12-25T01:00:00Z')
        rows = pair('2026-12-24') + pair('2027-01-01', 100, 200)
        for clock in (stamp, datetime.fromisoformat('2026-12-24T18:00:00Z')):
            a = evaluate(rows, clock)['analysis']
            self.assertIsNone(a['buckets']['same_day']['value'])
            self.assertLess(a['buckets']['days_8_45']['value'], 0)
        undated = SimpleNamespace(expiry=None, dte=2, cp='C', strike=700,
                                  bid=1.9, ask=2.1, open_interest=100)
        for book in ([], [undated], rows + pair('2027-02-09')):
            self.assertIsNone(evaluate(book).get('analysis'))

    def test_projection_uses_billions_and_retains_parent_quality(self):
        rows = pair('2026-12-24') + pair('2026-12-31', 500, 1200)
        book = calculate(Chain(rows,700,NOW,'fixture','2026-12-23'), RATES)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with writer(root) as db:
                publish(db, NOW, book)
            status, body = response('/api/v1/macro', root, NOW + timedelta(hours=1), 'live')
        self.assertEqual(status, 200)
        metrics = json.loads(body)['metrics']
        g = metrics['gex']
        self.assertEqual(g['status'], 'stale')
        self.assertNotIn('analysis', metrics['flip'])
        self.assertEqual(g['analysis']['scenarios']['base'], g['value'])
        self.assertEqual(g['analysis']['buckets']['excluding_same_day']['value'],
                         round(evaluate(rows[2:])['total_gex']/1e9,4))
