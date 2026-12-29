"""Cboe quotes, dated closing files, and verified market-wide daily P/C ratios."""
import csv
from datetime import date, datetime, time, timedelta
import json
import re

from radar.core.market_sessions import (
    is_completed_baseline_fresh, is_nyse_trading_day, latest_completed_session_date, session_close, to_ny_time,
)
from radar.data import http
from .observations import (
    FEED_ERRORS, missing, number, previous_sessions, read_state, reading, write_state,
)


_BOUNDS = {"VIX": (0.01, 500), "VIX3M": (0.01, 500), "SKEW": (80, 220), "VVIX": (50, 300)}


def current_quote(now, stamp):
    try:
        quote = datetime.fromisoformat(stamp)
        if quote.tzinfo is None or now.tzinfo is None:
            return False
        local = to_ny_time(quote)
        day = local.date()
        return (day == to_ny_time(now).date() and is_nyse_trading_day(day)
                and time(9, 30) <= local.time() <= session_close(day, "cash_regular")
                and timedelta(0) <= now - quote <= timedelta(minutes=30))
    except (TypeError, ValueError, OverflowError):
        return False


def synchronized(now, vix, term):
    if any(m.get("status") != "fresh" for m in (vix, term)):
        return False
    left, right = vix.get("observed_at"), term.get("observed_at")
    if left == right == latest_completed_session_date(now):
        return is_completed_baseline_fresh(left, now)
    return (current_quote(now, left) and current_quote(now, right)
            and abs(datetime.fromisoformat(left) - datetime.fromisoformat(right)) <= timedelta(minutes=5))


def volatility_pair(now, *, close_only=False, baselines=None):
    if close_only:
        return tuple(index(symbol, now, close_only=True) for symbol in ("VIX", "VIX3M"))
    symbols = ("VIX", "VIX3M")
    pair = tuple(index(symbol, now) if baselines is None else
                 index(symbol, now, baseline=baselines.get(symbol, missing("Cboe")))
                 for symbol in symbols)
    if synchronized(now, *pair):
        return pair
    if baselines is not None:
        daily = tuple(baselines.get(symbol, missing("Cboe")) for symbol in symbols)
        return daily if synchronized(now, *daily) else pair
    if all(m["status"] == "fresh" for m in pair):
        try:
            daily = tuple(m if len(m["observed_at"]) == 10 else _daily(symbol, now)
                          for symbol, m in zip(("VIX", "VIX3M"), pair))
            if synchronized(now, *daily):
                return daily
        except FEED_ERRORS:
            pass
    return pair


def _index_reading(symbol, now, source, observed, raw, change):
    spot = number(raw, *_BOUNDS[symbol])
    regime = None
    if symbol == "SKEW":
        regime = "NORMAL" if spot <= 130 else "ELEVATED" if spot <= 145 else "HIGH_RISK"
    if symbol == "VVIX":
        regime = "SUBDUED" if spot < 85 else "VOL_JUMP_ALERT" if spot > 110 else "NORMAL"
    return reading(now, source, observed, spot, regime, require_latest=True,
                   change=round(number(change), 2) if change is not None else None)


def _delayed(symbol, now):
    url = f"https://cdn-api.cboe.com/api/global/delayed_quotes/quotes/_{symbol}.json"
    payload = json.loads(http.get(url))
    item = payload["data"]
    for row in (payload, item):
        if "symbol" in row and row["symbol"].lstrip("_^") != symbol:
            raise ValueError("wrong_symbol")
    observed = item.get("last_trade_time") or payload.get("timestamp") or payload["asof"]
    if symbol in ("VIX", "VIX3M") and not current_quote(now, observed):
        raise ValueError("invalid_quote_time")
    raw = item.get("current_price", item.get("close"))
    change = item.get("price_change", item.get("net_change", item.get("change")))
    return _index_reading(symbol, now, "Cboe delayed quote", observed, raw, change)


def daily_rows(symbol, *, tail=None):
    url = f"https://cdn.cboe.com/api/global/us_indices/daily_prices/{symbol}_History.csv"
    lines = http.get(url).decode("utf-8-sig").splitlines()
    rows = csv.DictReader(lines if tail is None else [lines[0], *lines[max(1, len(lines) - tail):]])
    by_date = {}
    for row in rows:
        day = datetime.strptime(row["DATE"], "%m/%d/%Y").date().isoformat()
        raw = row.get(symbol, row.get("CLOSE"))
        if raw not in ("", None):
            try:
                by_date[day] = number(raw, *_BOUNDS[symbol])
            except ValueError:
                continue
    return by_date


def _daily(symbol, now):
    completed = latest_completed_session_date(now)
    by_date = {day: value for day, value in daily_rows(symbol, tail=10).items() if day <= completed}
    day = max(by_date)
    prev = previous_sessions(date.fromisoformat(day), 2)[0]
    change = by_date[day] - by_date[prev] if prev in by_date else None
    return _index_reading(symbol, now, "Cboe daily close", day, by_date[day], change)


def index(symbol, now, *, close_only=False, baseline=None):
    result = missing("Cboe")
    fetches = (_daily,) if close_only else (_delayed,) if baseline is not None else (_delayed, _daily)
    for fetch in fetches:
        try:
            candidate = fetch(symbol, now)
        except FEED_ERRORS:
            continue
        if candidate["status"] == "fresh":
            return candidate
        result = candidate
    return baseline if baseline is not None and baseline["status"] == "fresh" else result


def _regime(ratio, prior):
    """Keep the original same-session VIX hysteresis bands."""
    if ratio >= 1.05 or (prior == "BACKWARDATION" and ratio >= 0.98):
        return "BACKWARDATION"
    if ratio < 0.90 or (prior == "CONTANGO" and ratio < 0.95):
        return "CONTANGO"
    return "NEUTRAL"


def ratio(now, cache_dir, vix, term):
    source = "Cboe VIX / VIX3M"
    if not synchronized(now, vix, term):
        return missing(source, "quote_mismatch")
    observed = vix["observed_at"]
    if len(observed) > 10:
        observed = min(to_ny_time(datetime.fromisoformat(m["observed_at"])) for m in (vix, term)).isoformat()
    path = cache_dir / "vix-regime.json"
    old = read_state(path)
    previous = old.get("observed_at")
    prior = None
    if previous == observed or (current_quote(now, previous) and len(observed) > 10
                                and datetime.fromisoformat(previous) <= datetime.fromisoformat(observed)):
        prior = old.get("regime")
    value = vix["value"] / term["value"]
    regime = _regime(value, prior)
    write_state(path, {"observed_at": observed, "regime": regime})
    return reading(now, source, observed, value, regime)


def _report(day):
    url = f"https://www.cboe.com/us/options/market_statistics/daily/?dt={day}"
    html = http.get(url).decode("utf-8")
    chunks = re.findall(r'__next_f\.push\(\[\s*1\s*,\s*("(?:\\.|[^"\\])*")\s*]\)', html)
    stream = "".join(json.loads(chunk) for chunk in chunks) if chunks else html
    dates = re.findall(r'"selectedDate"\s*:\s*"(\d{4}-\d{2}-\d{2})"', stream)
    if set(dates) != {day}:
        raise ValueError("report_date_mismatch")
    matches = re.findall(r'"name"\s*:\s*"TOTAL PUT/CALL RATIO"\s*,\s*"value"\s*:\s*"([\d.]+)"', stream)
    if len(set(matches)) != 1:
        raise ValueError("ambiguous_report")
    return number(matches[0], 0.4, 2.5)


def put_call(now, cache_dir):
    """Ten consecutive NYSE reports. A gap never shifts the sample window."""
    source = "Cboe daily volume"
    path = cache_dir / "put-call.json"
    saved = read_state(path)
    days = previous_sessions(date.fromisoformat(latest_completed_session_date(now)), 10)
    verified = {}
    for day in days:
        try:
            previous = saved.get(day)
            if isinstance(previous, dict) and previous.get("source") == source and previous.get("day") == day:
                value = number(previous["value"], 0.4, 2.5)
            else:
                value = _report(day)
            verified[day] = dict(day=day, value=value, source=source)
        except FEED_ERRORS:
            continue
    write_state(path, verified)
    if len(verified) != 10:
        return missing(source, "incomplete_10_session_window")
    value = round(sum(row["value"] for row in verified.values()) / 10, 4)
    regime = "EXTREME_FEAR" if value >= 1.20 else "FEAR" if value >= 1.02 else "NEUTRAL" if value >= .80 else "GREED"
    return reading(now, source, days[-1], value, regime, require_latest=True, total=verified[days[-1]]["value"])

