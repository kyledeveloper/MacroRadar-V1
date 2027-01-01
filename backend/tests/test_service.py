import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, current_thread
import unittest
from unittest.mock import MagicMock, patch

from radar.api import response
from radar.collector import _research_lifetime, refresh, pool_due, research_timing, run, spy_due
from radar.core.rates import RateCurve
from radar.data.store import capture_study, writer
from radar.macro import FeedSchedule, collect, daily_window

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

    def test_collect_once_never_serves_old_skew_vvix_as_current(self):
        at = datetime.fromisoformat("2026-10-09T18:00:00-04:00")
        quote = dict(value=120.0, source="Cboe delayed quote",
                     observed_at="2026-10-09T15:55:00-04:00", status="fresh")
        with patch("radar.collector.datetime", wraps=datetime) as wall_clock, \
             patch("radar.collector.macro.collect", return_value=(RateCurve(asof="", is_fallback=True),
                   {key: quote for key in ("skew", "vvix")})), \
             patch("radar.collector.collect_spy", return_value={}):
            wall_clock.now.return_value = at
            run(self.root, None, 900, once=True, macro_only=True)
        metrics = json.loads(response('/api/v1/macro', self.root, at, 'live')[1])['metrics']
        self.assertEqual([metrics[key]['status'] for key in ('skew', 'vvix')], ['stale', 'stale'])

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

    def test_daily_feeds_skip_completed_reads_and_retry_missing_feeds(self):
        schedule = FeedSchedule()
        schedule.curve = RateCurve({2: .03, 10: .04}, asof="2026-10-09")
        close = dict(status="fresh", observed_at="2026-10-09", value=20, source="Cboe daily close")
        cached = {key: close for key in ("vix", "vix3m", "skew", "vvix", "pc", "tips", "hv20")}
        cached["move"] = dict(close, eod=True)
        monday = datetime.fromisoformat("2026-10-12T10:45:00-04:00")
        stub = MagicMock(return_value={})
        v2 = {name: stub for name in (
            "breakeven", "ig_oas", "fx", "commodity", "fed_funds", "reverse_repo",
            "nfci", "initial_claims", "fed_balance", "sahm", "unemployment", "payrolls",
            "cpi_yoy", "core_cpi_yoy", "pce_yoy", "core_pce_yoy", "industrial_production",
            "sentiment", "shiller_cape", "equity_risk_premium")}
        with patch("radar.data.http.get", side_effect=AssertionError("unexpected request")), \
             patch("radar.macro.markets.move", return_value=cached["move"]), \
             patch("radar.macro.cboe._delayed", side_effect=TimeoutError), \
             patch("radar.macro.markets.credit", side_effect=TimeoutError) as credit, \
             patch.multiple("radar.macro.markets", **v2):
            _, first = collect(monday, self.root, schedule=schedule, previous=cached)
            self.assertIn("hy", first)
            _, skipped = collect(monday + timedelta(minutes=15), self.root, schedule=schedule, previous=cached)
            self.assertNotIn("hy", skipped)
            collect(monday + timedelta(hours=1), self.root, schedule=schedule, previous=cached)
            collect(monday + timedelta(hours=4, minutes=45), self.root, schedule=schedule, previous=cached)
            self.assertEqual(credit.call_count, 2)
        self.assertTrue((self.root / "cboe-closes.json").exists())

    def test_daily_windows_track_close_and_vendor_release(self):
        for key, first in (("hv20", "16:20"), ("spy", "16:30"), ("cboe", "16:45"),
                           ("move", "16:45"), ("pc", "17:30"), ("rate10", "18:00"), ("tips", "18:00")):
            start = datetime.fromisoformat(f"2026-10-09T{first}:00-04:00")
            self.assertFalse(daily_window(key, start - timedelta(minutes=1)), key)
            self.assertTrue(daily_window(key, start), key)
            self.assertFalse(daily_window(key, NOW.replace(hour=2) + timedelta(days=1)), key)
        self.assertTrue(daily_window("cboe", datetime.fromisoformat("2026-11-27T13:45:00-05:00")))
        self.assertFalse(daily_window("hy", NOW))

    def test_research_wakes_at_window_start_and_retries_until_success(self):
        before = datetime.fromisoformat("2026-10-09T15:29:00-04:00")
        due, reserve_end = research_timing(before, None)
        self.assertEqual(due, before + timedelta(minutes=1))
        self.assertEqual(reserve_end, due + timedelta(minutes=15))
        retry, _ = research_timing(due, (due, False))
        self.assertEqual(retry, due + timedelta(minutes=3))
        next_day, _ = research_timing(due, (due, True))
        self.assertEqual(next_day.date().isoformat(), "2026-10-12")

    def test_calendar_sync_does_not_block_regular_collection(self):
        sync_started = Event()
        release_sync = Event()
        stop = Event()
        workers = []

        def sync(*args):
            workers.append(current_thread())
            sync_started.set()
            release_sync.wait(5)

        def regular(*args, **kwargs):
            self.assertTrue(sync_started.wait(2))
            self.assertTrue(workers[0].is_alive())
            stop.set()

        with patch("radar.collector.datetime", wraps=datetime) as wall_clock, \
             patch("radar.collector.calendar_sync.sync", side_effect=sync), \
             patch("radar.collector.research_enabled", return_value=False), \
             patch("radar.collector.refresh", side_effect=regular) as refresh_job:
            wall_clock.now.return_value = NOW
            try:
                run(self.root, None, 900, stop=stop)
            finally:
                release_sync.set()
                for worker in workers:
                    worker.join(2)
        refresh_job.assert_called_once()

    def test_research_can_archive_while_regular_collector_holds_writer_lock(self):
        now = datetime.fromisoformat("2026-10-09T15:30:00-04:00")
        done = Event()
        sample = dict(status="fresh", value=1, source="fixture", method="black76-v1",
                      valuation_at=now.isoformat())

        def record(*args):
            capture_study(*args)
            done.set()

        with writer(self.root) as regular_db, \
             patch("radar.collector.datetime", wraps=datetime) as wall_clock, \
             patch("radar.collector.collect_spy", return_value={"gex": sample}), \
             patch("radar.collector.eligible_sample", return_value=True), \
             patch("radar.collector.capture_study", side_effect=record):
            wall_clock.now.return_value = now
            with _research_lifetime(self.root, True):
                self.assertTrue(done.wait(3))
                self.assertEqual(regular_db.execute("SELECT COUNT(*) FROM spy_observations").fetchone()[0], 1)
                self.assertIsNone(regular_db.execute("SELECT body FROM publication").fetchone())

    def test_spy_snapshot_retries_after_failure_and_stops_after_success(self):
        path = self.root / "snapshot.json"
        path.write_text("{}")
        schedule = FeedSchedule()
        nope = dict(value=None, status="unavailable", reason="rates_unavailable")
        okay = dict(value=1, status="fresh")
        with writer(self.root) as db, patch.dict("os.environ", {"RADAR_SPY_FILE": str(path)}), \
             patch("radar.collector.macro.collect", return_value=(RateCurve(), {})), \
             patch("radar.collector.collect_spy", side_effect=[{"gex": nope}, {"gex": okay}]) as spy:
            for minutes in (0, 15, 30):
                refresh(db, self.root, NOW + timedelta(minutes=minutes), include_pool=False, schedule=schedule)
        self.assertEqual(spy.call_count, 2)

    def test_nasdaq_checks_once_after_close_even_with_same_day_intraday_snapshot(self):
        schedule = FeedSchedule()
        snapshot = dict(source="Nasdaq public delayed", status="fresh", value=1,
                        source_asof="2026-10-09", source_date_conflict=False,
                        fetched_at="2026-10-09T15:55:00-04:00")
        with patch.dict("os.environ", {}, clear=True):
            self.assertTrue(spy_due(schedule, NOW, snapshot, None))
            self.assertFalse(spy_due(schedule, NOW + timedelta(minutes=15), snapshot, None))
            closed = dict(snapshot, fetched_at=NOW.isoformat(), valuation_at="2026-10-09T16:00:00-04:00")
            self.assertFalse(spy_due(schedule, NOW + timedelta(hours=2), closed, None))
