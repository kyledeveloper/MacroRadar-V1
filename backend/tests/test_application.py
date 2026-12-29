from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

from radar.data.store import writer, publish, read
from radar.application import dashboard, equity_update
from radar.core.rates import RateCurve

NOW = datetime(2026, 10, 9, 21, tzinfo=timezone.utc)


def metric(value):
    return dict(value=value, source="test", observed_at="2026-10-09T19:00:00Z",
                status="fresh", reason=None)


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_empty_offline_read_does_not_start_jobs(self):
        with patch('socket.socket.connect', side_effect=AssertionError('network')):
            report = dashboard(self.root, NOW, 'offline')
        self.assertEqual(report['mode'], 'offline')
        self.assertIsNone(report['metrics']['gex']['value'])
        self.assertTrue(report['extended_macro']['tier3_breadth']['is_gex_fallback'])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_atomic_publish_lock_and_expiration(self):
        intraday = NOW - timedelta(minutes=105)
        with writer(self.root) as db:
            with self.assertRaises(BlockingIOError), writer(self.root):
                self.fail("competing writer")
            publish(db, intraday, {'gex':dict(metric(0), regime='NEUTRAL_GAMMA'), 'vix':metric(15)})
            with self.assertRaises(ValueError):
                publish(db,NOW,{'vix':metric(3),'gex':metric(float('nan'))})
            self.assertEqual(read(self.root)['metrics']['vix']['value'],15)
        report = dashboard(self.root,intraday)
        self.assertEqual(report['schema_version'],2)
        self.assertEqual(report['extended_macro']['tier3_breadth']['spy_net_gex_billions'],0)
        aged = dashboard(self.root,NOW+timedelta(days=5))
        self.assertEqual(aged['metrics']['gex']['status'],'stale')
        self.assertTrue(aged['vix_structure']['is_fallback'])
        self.assertEqual(aged['metrics']['vix']['observed_at'],'2026-10-09T19:00:00Z')

    def test_failed_refresh_preserves_observation_but_not_freshness(self):
        with writer(self.root) as db:
            publish(db,NOW,{'vix':metric(18)})
            publish(db,NOW+timedelta(hours=1),{'vix':dict(metric(None),status='unavailable',reason='source_error')})
        observed = dashboard(self.root,NOW+timedelta(hours=1))['metrics']['vix']
        self.assertEqual((observed['status'],observed['value']),('stale',18))

    def test_coverage_and_pool_changes_do_not_reuse_old_results(self):
        pool = dict(name='sample',total=5,eligible=4,breadth_count=4,max_days=91,
                    required_days=90,session='2026-10-09',ivr=1,breadth=50,reason=None)
        with writer(self.root) as db:
            equity_update(db,NOW,pool)
            report = dashboard(self.root,NOW)
            self.assertEqual(report['extended_macro']['tier1_volatility']['universe_median_iv_rank'],1)
            equity_update(db,NOW,dict(pool, name='new',ivr=None,eligible=0,reason='insufficient_history'))
        self.assertIsNone(dashboard(self.root,NOW)['metrics']['ivr']['value'])

    def test_breadth_coverage_is_independent_of_option_history(self):
        pool = dict(name='S&P 500',total=503,eligible=0,breadth_count=1,max_days=0,
                    required_days=90,session='2026-10-09',ivr=None,breadth=None)
        with writer(self.root) as db:
            for reason in ('missing_credentials', 'insufficient_history', 'rates_unavailable'):
                equity_update(db,NOW,dict(pool,reason=reason))
                metrics = dashboard(self.root,NOW)['metrics']
                self.assertEqual(metrics['ivr']['reason'],reason)
                self.assertEqual(metrics['breadth']['reason'],'insufficient_coverage')
                self.assertIsNone(metrics['breadth']['value'])

    def test_complete_legacy_shape(self):
        with writer(self.root) as db:
            publish(db,NOW,{'vix':metric(15),'pc':metric(1.1),'move':metric(80)},
                    curve=RateCurve({2:.04,10:.03},asof='2026-10-09'))
        report = dashboard(self.root,NOW)
        self.assertEqual(report['yield_curve']['rates']['10Y'],3)
        self.assertEqual(report['vix_structure']['pc_ratio_10dma'],1.1)
        self.assertEqual(report['extended_macro']['tier2_liquidity']['move_index'],80)
        json.dumps(report,allow_nan=False)

    def test_intraday_quote_cannot_regain_fresh_status_after_close(self):
        with writer(self.root) as db:
            publish(db,NOW,{'gex':dict(metric(1.2),regime='POSITIVE_GAMMA')})
        self.assertEqual(dashboard(self.root,NOW)['metrics']['gex']['status'],'stale')
        self.assertEqual(dashboard(self.root,NOW+timedelta(days=1))['metrics']['gex']['status'],'stale')

    def test_skew_vvix_persisted_intraday_quotes_expire(self):
        quoted = dict(metric(120), observed_at="2026-10-09T15:55:00-04:00")
        with writer(self.root) as db:
            publish(db, NOW, {key: quoted for key in ('skew', 'vvix')})
        for at in (datetime.fromisoformat("2026-10-09T18:00:00-04:00"),
                   datetime.fromisoformat("2026-10-12T09:00:00-04:00")):
            metrics = dashboard(self.root, at)['metrics']
            for key in ('skew', 'vvix'):
                self.assertEqual(metrics[key]['status'], 'stale')

