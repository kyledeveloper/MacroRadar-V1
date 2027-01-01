"""Promote verified public closes without replaying stale or intraday snapshots."""

from datetime import date, datetime, timedelta
import json

from . import quality
from .core.market_sessions import latest_completed_session_date, is_completed_baseline_fresh
from .data.store import _read, publish
from .macro import cboe, markets
from .macro.catalog import DAILY_KEYS
from .macro.observations import FEED_ERRORS, number, reading

SERIES = {"rate10": ("DGS10",), "spread": ("DGS10", "DGS2"), "vix": ("VIXCLS",)}
TOLERANCE = {"rate10": .01, "spread": 2, "vix": .05}
PUBLIC = set(DAILY_KEYS) | {"rate10", "spread", "tips", "hy", "pc", "hv20", "move",
                            "vix", "vix3m", "skew", "vvix"}


def _eligible(old, day):
    stamp = old.get("observed_at") or ""
    if old.get("reason") == "quality_review" or stamp[:10] > day:
        return False
    return stamp != day or old.get("status") != "fresh" or old.get("value") is None


def promote(db, now):
    day = latest_completed_session_date(now)
    if not is_completed_baseline_fresh(day, now):
        return {}
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='metric_eod'").fetchone():
        return {}
    previous = _read(db)["metrics"]
    held = set()
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='quality_holds'").fetchone():
        for key, in db.execute("SELECT metric FROM quality_holds WHERE session=?", (day,)):
            held.add(key)
            held.update(quality.DEPENDENTS.get(key, ()))
    updates = {}
    for key, value, source in db.execute(
            "SELECT metric,value,source FROM metric_eod WHERE session=? AND quality='close'", (day,)):
        old = previous.get(key, {})
        if key not in PUBLIC or not source or key in held or not _eligible(old, day):
            continue
        try:
            baseline = (old["observed_at"], old["value"]) if old.get("observed_at") and old.get("value") is not None else None
            if quality.suspect(key, day, value, baseline):
                continue
            if key.upper() in cboe._BOUNDS:
                item = cboe._index_reading(key.upper(), now, source, day, value, None)
            elif key == "pc":
                item = cboe.pc_reading(now, day, number(value, .4, 2.5))
            else:
                regime = markets.spread_regime(value) if key == "spread" else None
                item = reading(now, source, day, value, regime, eod=True)
            updates[key] = dict(item, recovered=True)
        except FEED_ERRORS:
            continue
    current = previous | updates

    def ready(*keys):
        return all(k not in held and current.get(k, {}).get("observed_at") == day
                   and current[k]["status"] == "fresh" for k in keys)

    if ready("vix", "vix3m") and _eligible(previous.get("ratio", {}), day):
        vix, term = current["vix"], current["vix3m"]
        if term["value"] > 0:
            value = vix["value"] / term["value"]
            source = "FRED VIXCLS / Cboe VIX3M" if vix["source"] == "FRED VIXCLS" else "Cboe VIX / VIX3M"
            updates["ratio"] = reading(now, source, day, value, cboe._regime(value, None), recovered=True)
    if ready("vix", "hv20") and _eligible(previous.get("vrp", {}), day):
        updates["vrp"] = markets.premium(now, current["vix"], current["hv20"])
    if updates:
        publish(db, now, updates)
    return updates


def recheck(db, now):
    """Retry exact-date comparisons even after a newer session has opened."""

    end = latest_completed_session_date(now)
    start = (date.fromisoformat(end) - timedelta(days=14)).isoformat()
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='metric_eod'").fetchone():
        return {}
    db.execute("""CREATE TABLE IF NOT EXISTS close_checks(
        metric TEXT, session TEXT, value REAL, checked_at TEXT, status TEXT, comparison REAL,
        PRIMARY KEY(metric, session))""")
    pending = []
    for key, day, value, prior, stamp, status in db.execute("""
        SELECT e.metric,e.session,e.value,c.value,c.checked_at,c.status
        FROM metric_eod e LEFT JOIN close_checks c USING(metric,session)
        WHERE e.session BETWEEN ? AND ? AND e.quality='close'
          AND ((e.metric IN ('rate10','spread') AND e.source='US Treasury')
            OR (e.metric='vix' AND e.source='Cboe daily close'))""", (start, end)):
        if prior == value and (status == "matched" or now - datetime.fromisoformat(stamp) < timedelta(hours=1)):
            continue
        pending.append((key, day, value, status))
    if not pending:
        return {}
    # No write transaction during transport. One request per series, not per date.
    series = {}
    for key, _, _, _ in pending:
        for symbol in SERIES[key]:
            if symbol not in series:
                try:
                    series[symbol] = markets.fred_series(symbol, start, low=0, high=500 if symbol == "VIXCLS" else 30)
                except FEED_ERRORS:
                    series[symbol] = {}
    state = _read(db)
    metrics = state["metrics"]
    changed = False
    results = {}
    compared = {}
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS quality_holds(
            metric TEXT, session TEXT, reason TEXT, PRIMARY KEY(metric, session))""")
        for key, day, value, prior in pending:
            values = [series[s].get(day) for s in SERIES[key]]
            other = None
            if None not in values and (key != "vix" or values[0] > 0):
                other = round((values[0] - values[1])*100, 1) if key == "spread" else values[0]
            status = "conflict" if prior == "conflict" else "pending"
            if other is not None:
                status = "matched" if abs(value - other) <= TOLERANCE[key] + 1e-8 else "conflict"
            db.execute("INSERT OR REPLACE INTO close_checks VALUES(?,?,?,?,?,?)",
                       (key, day, value, now.isoformat(), status, other))
            if day == end:
                results[key] = status
                compared[key] = value
            if status == "conflict":
                if prior != "conflict":
                    quality.quarantine(db, now, key, dict(day=day, value=value, comparison=other), "source_conflict")
                db.execute("INSERT OR REPLACE INTO quality_holds VALUES(?,?,?)", (key, day, "source_conflict"))
            elif status == "matched" and prior == "conflict":
                db.execute("DELETE FROM quality_holds WHERE metric=? AND session=? AND reason='source_conflict'",
                           (key, day))
        # Apply all decisions together so a confirmed spread cannot override a disputed yield.
        held = {key for key, in db.execute("SELECT metric FROM quality_holds WHERE session=?", (end,))}
        for key in list(held):
            held.update(quality.DEPENDENTS.get(key, ()))
        for key in set(results) | held | {"ratio", "vrp", "spread"}:
            item = metrics.get(key, {})
            if item.get("observed_at") != end:
                continue
            update = dict(item)
            if key in held:
                update.update(status="stale", reason="quality_review", verification="conflict")
            elif item.get("verification") == "conflict" and (
                    key not in SERIES or (results.get(key) == "matched" and item.get("value") == compared[key])):
                update.update(status="fresh", reason=None)
                update.pop("verification")
            if key in results and key not in held and item.get("verification") != "secondary":
                if results[key] == "matched" and item["value"] == compared[key]:
                    update.update(verification="matched", comparison_source="FRED " + " / ".join(SERIES[key]))
                elif results[key] == "pending" and not item.get("verification"):
                    update["verification"] = "pending"
            if item != update:
                metrics[key] = update
                changed = True
        if changed:
            state["timestamp"] = now.isoformat()
            db.execute("UPDATE publication SET body=? WHERE id=1", (json.dumps(state, allow_nan=False),))
    return results
