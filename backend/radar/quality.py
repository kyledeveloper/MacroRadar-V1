"""Hold suspect observations outside publications and history, retaining the evidence."""
from datetime import date, timedelta
import json
import math

# Conservative review triggers, not forecasts or hard limits on market movement.
RELATIVE = {"gold": .25, "copper": .35, "dxy": .15, "wti": .50, "vix": 1.0, "vix3m": .8}
ABSOLUTE = {"rate10": 1.5, "tips": 1.5, "be10": 1.5, "be5y5y": 1.5}
DEPENDENTS = {"rate10": ("spread",), "vix": ("ratio", "vrp"), "vix3m": ("ratio",)}


def suspect(key, day, value, baseline):
    if not isinstance(value, (float, int)) or isinstance(value, bool) or not math.isfinite(value):
        return True
    if not baseline or key not in RELATIVE and key not in ABSOLUTE:
        return False
    previous_day, previous = baseline
    try:
        gap = date.fromisoformat(day[:10]) - date.fromisoformat(previous_day[:10])
    except (ValueError, TypeError):
        return True
    if not timedelta() <= gap <= timedelta(days=7):
        return False
    limit = ABSOLUTE[key] if key in ABSOLUTE else abs(previous) * RELATIVE[key]
    return abs(value - previous) > limit


def quarantine(db, now, key, item, reason):
    db.execute("""CREATE TABLE IF NOT EXISTS quality_events(
        id INTEGER PRIMARY KEY, checked_at TEXT, metric TEXT, reason TEXT, evidence TEXT)""")
    db.execute("INSERT INTO quality_events(checked_at,metric,reason,evidence) VALUES(?,?,?,?)",
               (now.isoformat(), key, reason, json.dumps(item, default=str)))


def screen(db, now, metrics, previous):
    result = dict(metrics)
    held = set()
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS quality_holds(
            metric TEXT, session TEXT, reason TEXT, PRIMARY KEY(metric, session))""")
        for key, item in metrics.items():
            if item.get("status") != "fresh":
                continue
            prior = previous.get(key, {})
            baseline = ((prior["observed_at"], prior["value"]) if prior.get("observed_at")
                        and prior.get("value") is not None else None)
            reason = item.get("review_reason")
            stamp = item.get("observed_at") or ""
            if len(stamp) == 10 and item.get("verification") != "matched":
                conflict = db.execute("""SELECT 1 FROM quality_holds
                    WHERE metric=? AND session=? AND reason='source_conflict'""", (key, stamp)).fetchone()
                if conflict:
                    reason = "source_conflict"
            if not reason and item.get("verification") != "matched" and suspect(
                    key, item.get("observed_at"), item.get("value"), baseline):
                reason = "unusual_change"
            if reason:
                quarantine(db, now, key, item, reason)
                held.add(key)
                if len(stamp) == 10:
                    db.execute("INSERT OR REPLACE INTO quality_holds VALUES (?,?,?)", (key, stamp, reason))
            elif len(stamp) == 10:
                db.execute("DELETE FROM quality_holds WHERE metric=? AND session=?", (key, stamp))
        for key in list(held):
            held.update(DEPENDENTS.get(key, ()))
        for key in held:
            result[key] = dict(value=None, observed_at=None, source=metrics.get(key, {}).get("source", ""),
                               status="unavailable", reason="quality_review", regime="UNAVAILABLE")
    return result, held


def screen_history(db, now, rows):
    """Use earlier accepted closes only. Never let a held close seed derived history."""
    if not rows:
        return rows
    points = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='metric_eod'").fetchone():
        first = date.fromisoformat(min(row[1] for row in rows)) - timedelta(days=7)
        for key, day, value in db.execute("SELECT metric, session, value FROM metric_eod WHERE session>=?",
                                          (first.isoformat(),)):
            points[key, day] = value
    blocked = set()
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='quality_holds'").fetchone():
        for key, day in db.execute("SELECT metric, session FROM quality_holds"):
            blocked.add((key, day))
            blocked.update((dep, day) for dep in DEPENDENTS.get(key, ()))
    for row in sorted(rows, key=lambda r: r[1]):
        key, day, value = row[:3]
        if (key, day) in blocked or (key not in RELATIVE and key not in ABSOLUTE):
            continue
        baseline = None
        for offset in range(8):
            past = (date.fromisoformat(day) - timedelta(days=offset)).isoformat()
            if (key, past) in points:
                baseline = past, points[key, past]
                break
        if suspect(key, day, value, baseline):
            quarantine(db, now, key, row, "unusual_history_change")
            blocked.add((key, day))
            blocked.update((dep, day) for dep in DEPENDENTS.get(key, ()))
        else:
            points[key, day] = value
    return [row for row in rows if row[:2] not in blocked]
