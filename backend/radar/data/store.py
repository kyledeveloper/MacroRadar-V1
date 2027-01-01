"""Single-writer SQLite publication. Readers see one immutable JSON document."""
from contextlib import closing, contextmanager
import fcntl
from datetime import datetime, timedelta, timezone
import json
import sqlite3

from radar.core.rates import precedes_valuation
from radar.core.study import publication_window

from . import history


@contextmanager
def writer(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / "collector.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with closing(sqlite3.connect(root / "radar.sqlite3")) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("CREATE TABLE IF NOT EXISTS publication(id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL)")
            yield db


def _read(db):
    row = db.execute("SELECT body FROM publication WHERE id=1").fetchone()
    return json.loads(row[0]) if row else {"metrics": {}}


def _capture(db, now, item):
    spot_only = item.get("spot_only") is True
    in_window = publication_window(now)
    if spot_only and not in_window:
        return
    if not spot_only and (item.get("status") != "fresh" or item.get("value") is None or not item.get("method")):
        return
    stamp = datetime.fromisoformat(item["valuation_at"])
    if stamp.tzinfo is None or now.tzinfo is None or stamp > now:
        return
    if not spot_only and "rate_asof" in item and not precedes_valuation(item["rate_asof"], stamp):
        return
    db.execute("""CREATE TABLE IF NOT EXISTS spy_observations(
        source TEXT NOT NULL, method TEXT NOT NULL, valuation_at TEXT NOT NULL,
        published_at TEXT NOT NULL, evidence TEXT NOT NULL,
        spot_only INTEGER NOT NULL, in_window INTEGER NOT NULL,
        PRIMARY KEY(source,method,valuation_at,spot_only))""")
    db.execute("CREATE INDEX IF NOT EXISTS spy_publication_time ON spy_observations(in_window,published_at)")
    db.execute("""INSERT INTO spy_observations VALUES(?,?,?,?,?,?,?)
                  ON CONFLICT(source,method,valuation_at,spot_only) DO NOTHING""",
               (item["source"], item["method"], stamp.astimezone(timezone.utc).isoformat(),
                now.astimezone(timezone.utc).isoformat(), json.dumps(item, allow_nan=False), spot_only, in_window))


def capture_spot(db, now, item):
    """A validated SIP outcome remains observable even if the option request fails."""
    with db:
        _capture(db, now, item)


def capture_study(db, now, item):
    """Record a dedicated research sample without changing the dashboard snapshot."""
    with db:
        _capture(db, now, item)


def _history(db, now):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='spy_observations'").fetchone():
        return [], 0
    cutoff = now.astimezone(timezone.utc).isoformat()
    outside = db.execute("SELECT count(*) FROM spy_observations WHERE in_window=0 AND published_at<=?",
                         (cutoff,)).fetchone()[0]
    # Drop the oldest UTC day if the cap cuts it. The NY study window never spans UTC dates.
    rows = db.execute("""SELECT published_at, evidence FROM spy_observations
                         WHERE in_window=1 AND published_at<=? ORDER BY published_at DESC, rowid DESC LIMIT 50001""",
                      (cutoff,))
    records = []
    for published, body in rows:
        if len(records) == 50000:
            while records and records[-1]["published_at"][:10] == published[:10]:
                records.pop()
            break
        item = json.loads(body)
        for key in ("american", "analysis", "atm_by_expiry"):
            item.pop(key, None)
        records.append(dict(item, published_at=published))
    records.reverse()
    return records, outside


def read(root, *, history_at=None):
    path = root / "radar.sqlite3"
    if not path.is_file():
        return {"metrics": {}}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        state = _read(db) if db.execute("SELECT 1 FROM sqlite_master WHERE name='publication'").fetchone() else {"metrics": {}}
        if history_at is not None:
            state["observations"], state["outside"] = _history(db, history_at)
            state["metrics"].update(history.dashboard_closes(db, history_at, state["metrics"]))
        return state


def publish(db, now, metrics, *, pool=None, curve=None):
    with db:
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        state = _read(db)
        _capture(db, now, metrics.get("gex", {}))
        history.save(db, history.publication_rows(now, metrics))
        new_gex = metrics.get("gex", {}).get("value") is not None
        for key, value in metrics.items():
            previous = state["metrics"].get(key, {})
            new_search = key == "flip" and (
                new_gex or value.get("reason") in {"no_crossing", "reverse_only", "search_incomplete"}
            )
            if (value["value"] is None and previous.get("value") is not None
                    and key not in ("ivr", "breadth") and not new_search):
                value = dict(previous, status="stale", reason=value.get("reason") or "source_error")
            state["metrics"][key] = value
        if pool is not None:
            state["pool"] = pool
        if curve is not None and not curve.is_fallback:
            maturities = {"1M": .0833, "3M": .25, "6M": .5, "1Y": 1, "2Y": 2, "5Y": 5, "10Y": 10, "30Y": 30}
            state["rates"] = {k: round(curve.curve[v]*100, 3) for k, v in maturities.items()
                              if v in curve.curve}
            state["rate_asof"] = curve.asof
            state["rate_tenors"] = dict(curve.curve)
        state["timestamp"] = now.isoformat()
        db.execute("INSERT OR REPLACE INTO publication VALUES(1, ?)", (json.dumps(state, allow_nan=False),))



def _progress(root):
    try:
        data = json.loads((root / "collector-status.json").read_text())
        result = {}
        for key in ("started_at", "last_completed_at", "next_run_at", "last_success_at"):
            value = data.get(key)
            if value is not None and datetime.fromisoformat(value).tzinfo is None:
                return {}
            result[key] = value
        return result
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def _save_progress(root, progress):
    path = root / "collector-status.tmp"
    path.write_text(json.dumps(progress))
    path.replace(root / "collector-status.json")


@contextmanager
def collector_lifetime(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / "collector.run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        progress = _progress(root)

        def record(started, completed=None, interval=None, *, success=False):
            progress.update(started_at=started.isoformat(), next_run_at=None)
            if completed is not None:
                progress["last_completed_at"] = completed.isoformat()
                if success:
                    progress["last_success_at"] = completed.isoformat()
                if interval is not None:
                    progress["next_run_at"] = (completed + timedelta(seconds=interval)).isoformat()
            _save_progress(root, progress)

        yield record


def collector_status(root, now):
    status = "stopped"
    try:
        with (root / "collector.run.lock").open("rb") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                status = "running"
    except FileNotFoundError:
        pass
    except OSError:
        status = "unknown"
    data = _progress(root)
    started = data.get("started_at") if status == "running" else None
    due = data.get("next_run_at") if started else None
    overdue = False
    if due:
        status = "waiting"
        overdue = now - datetime.fromisoformat(due) > timedelta(minutes=1)
    elif started:
        overdue = now - datetime.fromisoformat(started) > timedelta(minutes=30)
    elif status == "running":
        status = "unknown"
    return dict(status=status, started_at=started, last_completed_at=data.get("last_completed_at"),
                next_run_at=due, overdue=overdue, last_success_at=data.get("last_success_at"))
