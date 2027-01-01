"""Read-only operational checks. Never contact market providers from a request."""
from collections import Counter
from datetime import date, datetime, time, timedelta

from .core.market_sessions import NY_TZ, is_nyse_trading_day, session_close, to_ny_time
from .data import history
from .data.store import collector_status
from .macro import catalog, release_calendar, CLOSE_DELAYS
from .macro.observations import previous_sessions, read_state, write_state


def collector_health(root, now, mode):
    if mode != "live":
        return {"status": "disabled", "mode": mode}
    state = collector_status(root, now)
    healthy = state["status"] in ("running", "waiting") and not state["overdue"]
    return {"status": "ok" if healthy else "degraded", "collector": state}


def deadline(key, day):
    if key in {"hy", "igoas", "ffr"}:
        day += timedelta(days=1)
        while not is_nyse_trading_day(day):
            day += timedelta(days=1)
        return datetime.combine(day, time(12 if key == "ffr" else 15, 30), NY_TZ)
    group = {"vix":"cboe", "vix3m":"cboe", "skew":"cboe", "vvix":"cboe", "ratio":"cboe",
             "vrp":"cboe", "breadth":"pool", "ivr":"pool", "gex":"spy", "flip":"spy"}.get(key, key)
    if group in CLOSE_DELAYS:
        close = datetime.combine(day, session_close(day, "cash_regular"), NY_TZ)
        return close + timedelta(minutes=CLOSE_DELAYS[group] + 60)
    return datetime.combine(day, time(19), NY_TZ)


def data_health(root, now, snapshot):
    if snapshot["mode"] == "demo":
        return {"status":"disabled"}
    local = to_ny_time(now)
    days = previous_sessions(local.date(), 4)
    details = {}
    for key, item in snapshot["metrics"].items():
        status, reason = item["status"], item.get("reason")
        expected = None
        if reason == "quality_review":
            state = "review"
        elif reason in {"missing_credentials", "entitlement_denied", "insufficient_history",
                        "no_crossing", "reverse_only"}:
            state = "limited"
        elif key in catalog.RELEASE_KEYS:
            state = "ok" if status == "fresh" else "missing"
            boundary = item.get("next_release_at")
            if reason == "release_overdue" and boundary and now < datetime.fromisoformat(boundary) + timedelta(hours=1):
                state = "waiting"
        elif key in ("gex", "flip"):
            state = "ok" if status in ("fresh", "reference") else "missing"
            if not (is_nyse_trading_day(local.date()) and time(9,30) <= local.time() < session_close(local.date(), "cash_regular")) and status == "stale":
                state = "waiting"
        else:
            expected = next(d for d in reversed(days) if deadline(key, date.fromisoformat(d)) <= now)
            stamp = (item.get("observed_at") or "")[:10]
            if key in ("breadth", "ivr") and not snapshot["pool"].get("total") and reason in ("collecting", "offline"):
                state = "limited"
            elif stamp < expected:
                state = "missing"
            elif status != "fresh" and reason not in {"history_close", "stale", "observation_not_current_session"}:
                state = "missing"
            elif status != "fresh" or stamp < days[-1]:
                state = "waiting"
            else:
                state = "ok"
        details[key] = dict(state=state, expected=expected, source=item.get("source"), reason=reason,
                            verification=item.get("verification"))
    counts = Counter(item["state"] for item in details.values())
    backup = read_state(root / "backup-check.json")
    sources = {}
    for key, check in details.items():
        name = check["source"] or "unknown"
        sources.setdefault(name, []).append(key)
    failed = counts["review"] or counts["missing"] or "failed" in (backup.get("status"), backup.get("mirror"))
    return dict(status="degraded" if failed else "ok",
                counts=dict(counts), metrics=details, sources=sources, audit=read_state(root / "history-audit.json"),
                backup=backup)


def audit(root, now):
    calendar = release_calendar.load_for(root)
    gaps = {}
    for key in history.KEYS:
        report = history.read_history(root, now, key, 30)
        sessions = report["sessions"]
        if key in catalog.MONTHLY_KEYS:
            expected = [r.release_date for r in calendar.event_for(key).releases
                        if r.release_date in sessions and r.release_at + timedelta(hours=1) <= now]
        elif key in catalog.WEEKLY_KEYS:
            weekday = {"nfci":4, "claims":5, "fedbal":2}[key]
            start = date.fromisoformat(report["start"]) - timedelta(days=14)
            days = (start + timedelta(days=i) for i in range(44))
            stamps = [calendar.weekly_release(key, d) for d in days if d.weekday() == weekday]
            expected = [s.date().isoformat() for s in stamps if s.date().isoformat() in sessions
                        and s + timedelta(hours=1) <= now]
        else:
            expected = [d for d in sessions if deadline(key, date.fromisoformat(d)) <= now]
        missing = Counter(expected) - Counter(r["session"] for r in report["rows"])
        if missing:
            gaps[key] = dict(days=sorted(missing.elements()), reason="requires_evidence"
                             if key in ("ivr","breadth","gex","flip") else "no_valid_record")
    return dict(checked_at=now.isoformat(), days=30, gaps=gaps, missing=sum(len(v["days"]) for v in gaps.values()))


def notify(root, now, health):
    """Persist changes locally. Never send a snapshot or credentials to another service."""
    import logging
    import os
    import subprocess
    import sys

    path = root / "alerts.json"
    issues = sorted(k for k, v in health["metrics"].items() if v["state"] in {"missing", "review"})
    if "failed" in (health["backup"].get("status"), health["backup"].get("mirror")):
        issues.append("backup")
    if read_state(path).get("issues") == issues:
        return
    write_state(path, dict(checked_at=now.isoformat(), issues=issues))
    message = "Check " + ", ".join(issues) if issues else "Data checks recovered"
    logging.getLogger(__name__).log(logging.WARNING if issues else logging.INFO, message)
    if sys.platform == "darwin" and os.getenv("RADAR_LOCAL_ALERTS") == "1":
        # Only fixed internal metric identifiers appear in this notification.
        try:
            subprocess.run(["/usr/bin/osascript", "-e",
                            'display notification "' + message + '" with title "MacroRadar"'],
                           check=True, timeout=3, capture_output=True)
        except (OSError, subprocess.SubprocessError):
            logging.getLogger(__name__).warning("Local notification unavailable")
