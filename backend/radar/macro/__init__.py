"""Public macro collector. Feed failures are isolated per observation."""
from datetime import date, datetime, time, timedelta
from pathlib import Path

from radar.core.market_sessions import (
    is_completed_baseline_fresh, is_nyse_trading_day, latest_completed_session_date, session_close, to_ny_time,
)
from radar.core.rates import RateCurve
from . import cboe, markets
from .observations import FEED_ERRORS, missing, read_state, write_state


def extreme_fear(metrics: dict) -> bool | None:
    """Report a negative result only when all three signals are observed."""
    signals = []
    for key, threshold in (("vix", 30), ("pc", 1.20)):
        metric = metrics.get(key, {})
        if metric.get("status") == "fresh" and metric.get("value") is not None:
            signals.append(metric["value"] >= threshold)
    ratio = metrics.get("ratio", {})
    if ratio.get("status") == "fresh" and ratio.get("regime") in ("BACKWARDATION", "NEUTRAL", "CONTANGO"):
        signals.append(ratio["regime"] == "BACKWARDATION")
    if any(signals):
        return True
    return False if len(signals) == 3 else None


def market_window(now):
    """Return whether quotes can change and whether today's close is ready to check."""
    local = to_ny_time(now)
    day = local.date()
    if not is_nyse_trading_day(day):
        return False, True
    close = session_close(day, "cash_regular")
    return time(9, 30) <= local.time() < close, (
        local.time() < close or latest_completed_session_date(now) == day.isoformat()
    )


class FeedSchedule:
    def __init__(self):
        self.attempts = {}
        self.curve = None
        self.snapshot_signature = None
        self.cboe_closes = None
        self.research_attempt = None

    def daily_due(self, key, now, current):
        if current or not daily_window(key, now):
            return False
        day = latest_completed_session_date(now)
        previous_day, previous_time = self.attempts.get(key, (None, None))
        if previous_day == day and (
            not is_nyse_trading_day(to_ny_time(now).date())
            or now - previous_time < timedelta(hours=1)
        ):
            return False
        self.attempts[key] = day, now
        return True


# First-check buffers for public endpoints without a guaranteed release clock.
CLOSE_DELAYS = {"cboe": 45, "pc": 90, "hv20": 20, "move": 45, "spy": 30, "pool": 15}


def daily_window(key, now):
    local = to_ny_time(now)
    today = local.date()
    if not is_nyse_trading_day(today):
        return False
    day = date.fromisoformat(latest_completed_session_date(now))
    if key == "hy":
        return day < today and time(10, 45) <= local.time() < time(15, 30)
    if day < today:
        return time(8) <= local.time() < time(12)
    if key in ("rate10", "tips"):
        return time(18) <= local.time() < time(21)
    close = datetime.combine(day, session_close(day, "cash_regular"), local.tzinfo)
    return close + timedelta(minutes=CLOSE_DELAYS[key]) <= local < local.replace(hour=21, minute=0, second=0, microsecond=0)


def cboe_closes(now, cache_dir, schedule, previous):
    path = cache_dir / "cboe-closes.json"
    if schedule.cboe_closes is None:
        schedule.cboe_closes = read_state(path)
    closes = schedule.cboe_closes
    session = latest_completed_session_date(now)
    changed = False
    symbols = ("VIX", "VIX3M", "SKEW", "VVIX")
    for symbol in symbols:
        old = previous.get(symbol.lower(), {})
        cached = closes.get(symbol, {})
        if cached.get("observed_at") != session and old.get("observed_at") == session and (
            old.get("source") == "Cboe daily close" and old.get("status") == "fresh"
        ):
            closes[symbol] = old
            changed = True
    pending = [symbol for symbol in symbols if closes.get(symbol, {}).get("observed_at") != session]
    if pending and schedule.daily_due("cboe", now, False):
        for symbol in pending:
            item = cboe.index(symbol, now, close_only=True)
            if item.get("status") == "fresh" and item.get("observed_at") == session:
                closes[symbol] = item
                changed = True
    if changed:
        write_state(path, closes)
    return {symbol: item for symbol, item in closes.items() if item.get("observed_at") == session}


def collect(now: datetime, cache_dir: Path, *, schedule=None, previous=None) -> tuple[RateCurve, dict]:
    if now.tzinfo is None:
        raise ValueError("Collection requires an aware timestamp")
    metrics = {}
    previous = previous or {}
    session = latest_completed_session_date(now)
    intraday, close_ready = market_window(now)

    def current(key):
        item = previous.get(key, {})
        stamp = item.get("observed_at") or ""
        if key == "move" and item.get("eod") is not True:
            return False
        return item.get("status") == "fresh" and stamp[:10] == session

    def daily(key):
        return schedule is None or schedule.daily_due(key, now, current(key))

    curve = schedule.curve if schedule else None
    if schedule is None or schedule.daily_due("rate10", now, curve is not None and (
        not curve.is_fallback and curve.asof == session
    )):
        try:
            curve, metrics["rate10"], metrics["spread"] = markets.rates(now)
        except FEED_ERRORS:
            curve = RateCurve(asof="", is_fallback=True, is_frozen=True)
            for key in ("rate10", "spread"):
                metrics[key] = missing("US Treasury")
        if schedule is not None:
            schedule.curve = curve

    if curve is None or (not curve.is_fallback and not is_completed_baseline_fresh(curve.asof, now)):
        curve = RateCurve(asof="", is_fallback=True, is_frozen=True)

    closes = cboe_closes(now, cache_dir, schedule, previous) if schedule is not None else {}
    if schedule is None:
        metrics["vix"], metrics["vix3m"] = cboe.volatility_pair(now)
    elif intraday:
        metrics["vix"], metrics["vix3m"] = cboe.volatility_pair(now, baselines=closes)
    elif close_ready:
        for symbol, item in closes.items():
            key = symbol.lower()
            if item != previous.get(key):
                metrics[key] = item
    if "vix" in metrics or "vix3m" in metrics:
        readings = previous | metrics
        try:
            if "vix" in readings and "vix3m" in readings:
                metrics["ratio"] = cboe.ratio(now, cache_dir, readings["vix"], readings["vix3m"])
        except FEED_ERRORS:
            metrics["ratio"] = missing("Cboe VIX / VIX3M")
    for symbol in ("SKEW", "VVIX"):
        if schedule is None:
            metrics[symbol.lower()] = cboe.index(symbol, now)
        elif intraday:
            metrics[symbol.lower()] = cboe.index(symbol, now, baseline=closes.get(symbol, missing("Cboe")))

    feeds = {
        "pc": ("Cboe daily volume", cboe.put_call, (cache_dir,)),
        "tips": ("US Treasury TIPS", markets.real_rate, ()),
        "hy": ("FRED BAMLH0A0HYM2", markets.credit, ()),
        "move": ("Yahoo Finance MOVE", markets.move, ()),
        "hv20": ("Yahoo Finance SPY", markets.volatility, ()),
    }
    for key, (source, fetch, args) in feeds.items():
        if not (key == "move" and intraday) and not daily(key):
            continue
        try:
            metrics[key] = fetch(now, *args)
        except FEED_ERRORS:
            metrics[key] = missing(source)
    readings = previous | metrics
    vix = closes.get("VIX", readings.get("vix", {}))
    hv = readings.get("hv20", {})
    if schedule is None and hv.get("observed_at") == session and vix.get("observed_at") != session:
        vix = cboe.index("VIX", now, close_only=True)
    if all(item.get("observed_at") == session and item.get("status") == "fresh" for item in (vix, hv)):
        premium = markets.premium(now, vix, hv)
        if premium != previous.get("vrp"):
            metrics["vrp"] = premium
    elif schedule is None and "vrp" not in previous:
        metrics["vrp"] = missing("Cboe VIX / SPY HV20", "missing_same_session_close")
    return curve, metrics

