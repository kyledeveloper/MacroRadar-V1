import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event
from unittest.mock import patch

from radar.application import dashboard
from radar.collector import run
from radar.core.rates import RateCurve
from radar.data.store import writer, publish
from radar.macro import markets

NOW = datetime.fromisoformat('2026-10-09T19:55:00Z')


def quote(value, stamp, regime=None):
    return dict(source='fixture', value=value, observed_at=stamp, status='fresh', regime=regime)


class AuditTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_old_publication_cannot_bypass_quality(self):
        with writer(self.root) as db:
            publish(db, NOW, dict(vix=quote(25,'2026-10-09T09:31:00-04:00'),
                vix3m=quote(20,'2026-10-09T15:54:00-04:00'),
                ratio=quote(1.25,NOW.isoformat(),'BACKWARDATION'),
                ivr=quote(75,'2026-10-08'),spread=quote(50,'2026-10-08','INVERTED')),
                pool=dict(eligible=450,max_days=90))
        view=dashboard(self.root,NOW)
        data=view['metrics']
        self.assertEqual(data['spread']['regime'],'STEEP')
        self.assertEqual(data['vix']['status'],'stale')
        self.assertNotEqual(data['ratio']['status'],'fresh')
        self.assertIsNone(view['vix_structure']['vix_ratio'])
        self.assertIsNone(data['ivr']['value'])
        self.assertEqual(view['pool']['eligible'],0)

    def test_lifetime_and_completion_are_independent(self):
        stop = Event()
        def state():
            return dashboard(self.root,datetime.now(timezone.utc))['collector']
        self.assertEqual(state()['status'],'stopped')
        def during(*args,**kwargs):
            self.assertEqual(state()['status'],'running')
            self.assertIsNone(state()['last_completed_at'])
        def sleeping(interval):
            info=state()
            self.assertEqual(info['status'],'waiting')
            self.assertIsNotNone(info['last_completed_at'])
            self.assertIsNotNone(info['next_run_at'])
            stop.set()
        with patch('radar.collector.refresh',side_effect=during), \
             patch.object(stop, 'wait', side_effect=sleeping), \
             patch('radar.collector.Thread'):
            run(self.root,None,900,stop=stop)
        last=state()['last_completed_at']
        with writer(self.root) as db:
            publish(db,NOW,{})
            self.assertEqual(state()['status'],'stopped')
        with patch('radar.collector.refresh',side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                run(self.root,None,900,once=True)
        self.assertEqual(state()['last_completed_at'],last)
        self.assertEqual(state()['status'],'stopped')
        self.assertIsNone(state()['next_run_at'])

    def test_curve_and_unsynchronized_recent_legs(self):
        curve = RateCurve({.25:.04, 2:.03, 10:.035}, asof="2026-10-08")
        with writer(self.root) as db:
            publish(db, NOW, dict(vix=quote(25, (NOW-timedelta(minutes=6)).isoformat()),
                                  vix3m=quote(20, NOW.isoformat()),
                                  ratio=quote(1.25, NOW.isoformat(), "BACKWARDATION")), curve=curve)
        view = dashboard(self.root, NOW)
        self.assertFalse(view["yield_curve"]["is_inverted"])
        self.assertTrue(view["yield_curve"]["is_inverted_10y_3m"])
        self.assertEqual(view["metrics"]["ratio"]["reason"], "quote_mismatch")
        self.assertIsNone(view["vix_structure"]["is_extreme_fear"])

    def test_published_treasury_yields_are_the_source_tenors(self):
        fields = dict(BC_1MONTH="4", BC_3MONTH="4", BC_2YEAR="3", BC_7YEAR="4.5", BC_10YEAR="2.9")
        with patch.object(markets, "_treasury", return_value=("2026-10-08", fields)):
            curve, rate, spread = markets.rates(NOW)
        self.assertGreater(curve.get_rate(10), curve.get_rate(2))
        with writer(self.root) as db:
            publish(db, NOW, dict(rate10=rate, spread=spread), curve=curve)
        view = dashboard(self.root, NOW)
        self.assertEqual(view["metrics"]["rate10"]["value"], 2.9)
        self.assertEqual(view["metrics"]["spread"]["regime"], "INVERTED")
        self.assertEqual(view["yield_curve"]["spread_10y_2y_bps"], -10)
        self.assertNotIn("5Y", view["yield_curve"]["rates"])

    def test_overdue_and_exclusive_lifetime(self):
        from radar.data.store import collector_lifetime
        with collector_lifetime(self.root) as record:
            record(NOW)
            with self.assertRaises(BlockingIOError), collector_lifetime(self.root):
                pass
            self.assertTrue(dashboard(self.root, NOW+timedelta(minutes=31))["collector"]["overdue"])
            record(NOW, NOW, 900)
            self.assertFalse(dashboard(self.root, NOW+timedelta(minutes=15))["collector"]["overdue"])
            self.assertTrue(dashboard(self.root, NOW+timedelta(minutes=17))["collector"]["overdue"])
