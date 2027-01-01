from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from radar import reconcile, macro, quality
from radar.data import history
from radar.data.store import writer, read, publish

NOW = datetime.fromisoformat("2027-01-01T18:00:00-05:00")
DAY = "2026-12-31"


class CatchupTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_existing_closes_promoted_once_and_derived_from_matching_legs(self):
        with writer(self.root) as db, db:
            history.save(db, [(k,DAY,v,"Cboe daily volume" if k=="pc" else "Cboe daily close","close")
                              for k,v in (("vix",18),("vix3m",20),("pc",.81),("skew",148))])
            history.save(db, [("hv20", DAY, 21, "Yahoo daily close SPY", "close")])
            data = reconcile.promote(db, NOW)
            self.assertEqual(data["ratio"]["value"], .9)
            self.assertEqual(data["vrp"]["value"], -3)
            self.assertEqual(data["pc"]["regime"], "NEUTRAL")
            self.assertEqual(data["skew"]["regime"], "HIGH_RISK")
            self.assertEqual(reconcile.promote(db, NOW), {})
            self.assertEqual(read(self.root)["metrics"]["vix"]["observed_at"], DAY)

    def test_no_intraday_regression_or_hold_bypass(self):
        with writer(self.root) as db, db:
            quote = dict(value=22, observed_at="2027-01-04T10:00:00-05:00", status="fresh", source="quote")
            publish(db, NOW, {"vix":quote})
            quality.screen(db, NOW, {"skew":dict(quote, observed_at=DAY, review_reason="source_conflict")}, {})
            history.save(db, [(k,DAY,v,"Cboe daily close","close") for k,v in (("vix",18),("skew",148))])
            self.assertEqual(reconcile.promote(db, NOW + timedelta(days=3, hours=-8)), {})

    def test_closed_market_catchup_only_missing_and_hourly(self):
        schedule = macro.FeedSchedule()
        for key in ("pc", "cboe", "hv20", "rate10"):
            self.assertTrue(schedule.daily_due(key, NOW, False))
            self.assertFalse(schedule.daily_due(key, NOW + timedelta(minutes=59), False))
            self.assertTrue(schedule.daily_due(key, NOW + timedelta(hours=1), False))
            self.assertFalse(schedule.daily_due(key, NOW + timedelta(hours=2), True))
            self.assertFalse(macro.daily_window(key, NOW.replace(hour=21)))
            self.assertTrue(macro.daily_window(key, NOW + timedelta(days=1)))
        for key in ("pool", "spy", "hy", "igoas", "ffr"):
            self.assertFalse(macro.daily_window(key, NOW))

    def test_delayed_series_retry_and_deduplicate_across_restart(self):
        data = {"DGS10":{DAY:5.21}, "DGS2":{}, "VIXCLS":{"2026-12-30":16.82}}
        with patch.object(macro.markets, "fred_series", side_effect=lambda name,*a,**kw:data[name]) as fetch:
            with writer(self.root) as db:
                with db:
                    history.save(db, [("rate10",DAY,5.21,"US Treasury","close"),
                                      ("spread",DAY,23,"US Treasury","close"),
                                      ("vix",DAY,17.69,"Cboe daily close","close")])
                reconcile.promote(db,NOW)
                self.assertEqual(reconcile.recheck(db,NOW), {"rate10":"matched","spread":"pending","vix":"pending"})
            with writer(self.root) as db:
                fetch.reset_mock()
                self.assertEqual(reconcile.recheck(db,NOW+timedelta(minutes=59)), {})
                fetch.assert_not_called()
                data["DGS2"][DAY]=4.98
                data["VIXCLS"][DAY]=17.69
                self.assertEqual(reconcile.recheck(db,NOW+timedelta(hours=1)), {"spread":"matched","vix":"matched"})
                self.assertEqual(reconcile.recheck(db,NOW+timedelta(hours=3)), {})
                self.assertEqual(read(self.root)["metrics"]["spread"]["verification"],"matched")

    def test_conflict_quarantines_derived_history_and_requires_confirmation(self):
        with writer(self.root) as db, patch.object(macro.markets, "fred_series") as feed:
            with db:
                history.save(db, [(key,DAY,val,"Cboe daily close","close") for key,val in (("vix",18),("vix3m",20))])
            reconcile.promote(db, NOW)
            feed.return_value = {DAY:25}
            self.assertEqual(reconcile.recheck(db,NOW), {"vix":"conflict"})
            for key in ("vix","ratio"):
                self.assertEqual(read(self.root)["metrics"][key]["status"], "stale")
                self.assertFalse(history.read_history(self.root,NOW,key,30)["rows"])
            feed.side_effect=TimeoutError
            self.assertEqual(reconcile.recheck(db,NOW+timedelta(hours=1)), {"vix":"conflict"})
            self.assertFalse(reconcile.promote(db,NOW))
            feed.side_effect=None
            feed.return_value={DAY:18}
            self.assertEqual(reconcile.recheck(db,NOW+timedelta(hours=2)), {"vix":"matched"})
            self.assertEqual(read(self.root)["metrics"]["ratio"]["status"],"fresh")
            self.assertTrue(history.read_history(self.root,NOW,"ratio",30)["rows"])

    def test_late_historical_conflict_does_not_replace_current_quote(self):
        with writer(self.root) as db, patch.object(macro.markets, "fred_series") as feed:
            with db:
                history.save(db,[("vix",DAY,18,"Cboe daily close","close")])
            quote = dict(value=22, observed_at="2027-01-04T10:00:00-05:00", status="fresh", source="quote")
            publish(db,NOW,{"vix":quote})
            feed.return_value={DAY:20}
            monday = NOW+timedelta(days=3)
            reconcile.recheck(db,monday)
            self.assertEqual(read(self.root)["metrics"]["vix"], quote)
            self.assertFalse(history.read_history(self.root,monday,"vix",30)["rows"])
