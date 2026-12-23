"""Single-writer SQLite publication. Readers see one immutable JSON document."""
from contextlib import closing, contextmanager
import fcntl
import json
import sqlite3


@contextmanager
def writer(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / "collector.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with closing(sqlite3.connect(root / "radar.sqlite3")) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS publication(id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL)")
            yield db


def _read(db):
    row = db.execute("SELECT body FROM publication WHERE id=1").fetchone()
    return json.loads(row[0]) if row else {"metrics": {}}


def read(root):
    path = root / "radar.sqlite3"
    if not path.is_file():
        return {"metrics": {}}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='publication'").fetchone():
            return _read(db)
        return {"metrics": {}}


def publish(db, now, metrics, *, pool=None, curve=None):
    with db:
        state = _read(db)
        for key, value in metrics.items():
            previous = state["metrics"].get(key, {})
            if (value["value"] is None and previous.get("value") is not None
                    and key not in ("ivr", "breadth") and value.get("reason") != "no_crossing"):
                value = dict(previous, status="stale", reason=value.get("reason") or "source_error")
            state["metrics"][key] = value
        if pool is not None:
            state["pool"] = pool
        if curve is not None and not curve.is_fallback:
            maturities = {"1M": .0833, "3M": .25, "6M": .5, "1Y": 1, "2Y": 2, "5Y": 5, "10Y": 10, "30Y": 30}
            state["rates"] = {k: round(curve.get_rate(v)*100, 3) for k, v in maturities.items()}
            state["rate_asof"] = curve.asof
        state["timestamp"] = now.isoformat()
        db.execute("INSERT OR REPLACE INTO publication VALUES(1, ?)", (json.dumps(state, allow_nan=False),))

