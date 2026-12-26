import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from radar.api import response
from radar.collector import refresh, pool_due
from radar.core.rates import RateCurve
from radar.data.store import writer

NOW = datetime(2026,10,9,22,tzinfo=timezone.utc)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_no_parent_and_no_io_in_core(self):
        root = Path(__file__).parents[1]/"radar"
        for path in root.rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node,(ast.Import,ast.ImportFrom)):
                    modules = [node.module or ''] if isinstance(node,ast.ImportFrom) else [a.name for a in node.names]
                    for name in modules:
                        self.assertFalse(name.startswith(('src.', 'leaps_scanner')),path)
                        if path.parent.name=='core':
                            self.assertNotIn(name.split('.')[0],['sqlite3','urllib','os','socket','requests'],path)
                            self.assertFalse(name.startswith(('radar.data','radar.api','radar.macro')),path)

    def test_read_only_api_and_demo(self):
        with patch('socket.socket.connect',side_effect=AssertionError('network')):
            for mode in ('demo','offline','live'):
                status, body = response('/api/v1/macro',self.root,NOW,mode)
                self.assertEqual(status,200)
                obj=json.loads(body)
                self.assertEqual(obj['mode'],mode)
                self.assertEqual(obj['metrics']['gex']['value'],3.0373 if mode=='demo' else None)
            self.assertEqual(response('/api/v1/ticker/diagnostics',self.root,NOW,'live')[0],404)
            self.assertEqual(list(self.root.iterdir()),[])

    def test_data_failure_cannot_erase_unrelated_readings(self):
        item = dict(status='fresh', observed_at='2026-10-09', value=18.7, source='test', reason=None)
        with writer(self.root) as db, patch('radar.collector.macro.collect',
                return_value=(RateCurve({1:.04},asof='2026-10-09'),{'vix':item})), patch(
                'radar.collector.spy.collect',side_effect=ValueError('partial chain')), patch(
                'radar.collector.equities.collect',side_effect=TimeoutError):
            refresh(db,self.root,NOW,['ABC'])
        obj=json.loads(response('/api/v1/macro',self.root,NOW,'live')[1])
        self.assertEqual(obj['metrics']['vix']['value'],18.7)
        self.assertIsNone(obj['metrics']['gex']['value'])
        self.assertEqual(obj['pool']['total'],1)

    def test_free_source_failure_never_fabricates_gex(self):
        with writer(self.root) as db, patch.dict("os.environ", {}, clear=True), \
             patch("radar.collector.macro.collect",return_value=(RateCurve({1:.04},asof='2026-10-09'),{})), \
             patch("radar.data.nasdaq.fetch",side_effect=TimeoutError) as public, \
             patch("socket.socket.connect",side_effect=AssertionError("unexpected SPY network request")), \
             patch("socket.getaddrinfo",side_effect=AssertionError("unexpected SPY DNS request")):
            refresh(db,self.root,NOW,include_pool=False)
        report = json.loads(response("/api/v1/macro",self.root,NOW,"live")[1])
        public.assert_called_once()
        self.assertEqual(report["metrics"]["gex"]["reason"],"source_error")
        self.assertIsNone(report["metrics"]["flip"]["value"])

    def test_pool_schedule_respects_session_and_backoff(self):
        self.assertTrue(pool_due({},NOW))
        recent = dict(session='2026-10-09',attempted_at=NOW.isoformat(),reason='provider_error')
        self.assertFalse(pool_due(recent,NOW+timedelta(minutes=1)))
        self.assertTrue(pool_due(recent,NOW+timedelta(hours=2)))
        self.assertFalse(pool_due(dict(recent,reason=None),NOW+timedelta(hours=2)))
        self.assertTrue(pool_due(recent,NOW+timedelta(days=3)))

    def test_slow_feed_does_not_backdate_following_jobs(self):
        curve = RateCurve({1:.04},asof="2026-10-09")
        with writer(self.root) as db, patch("radar.collector.macro.collect",return_value=(curve,{})), \
                patch("radar.collector.spy.collect",return_value={}) as spy, \
                patch("radar.collector.equities.collect") as pool, \
                patch("radar.collector.time.monotonic",side_effect=range(0,500,20)):
            refresh(db,self.root,NOW,["AAPL"])
        self.assertGreater(spy.call_args.args[0], NOW)
        self.assertGreater(pool.call_args.args[1],spy.call_args.args[0])
        body = json.loads(response("/api/v1/macro",self.root,NOW+timedelta(hours=1),"live")[1])
        self.assertGreater(datetime.fromisoformat(body["timestamp"]),pool.call_args.args[1])

    def test_public_breadth_retries_once_after_next_open(self):
        pool = dict(session='2026-10-09', attempted_at=NOW.isoformat(), reason='missing_credentials',
                    total=503, breadth_count=1)
        opened = datetime(2026, 10, 12, 14, tzinfo=timezone.utc)
        self.assertFalse(pool_due(pool, opened - timedelta(hours=1)))
        self.assertFalse(pool_due(pool, opened - timedelta(days=1)))
        self.assertTrue(pool_due(pool, opened))
        self.assertFalse(pool_due(dict(pool, attempted_at=opened.isoformat()), opened+timedelta(hours=2)))
        self.assertFalse(pool_due(dict(pool, breadth_count=503), opened))
