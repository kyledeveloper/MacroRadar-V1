"""Pair point-in-time SPY observations across adjacent NYSE sessions."""
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta, timezone
from math import isfinite
from statistics import median

from radar.core.market_sessions import NY_TZ, is_nyse_early_close, is_nyse_trading_day, session_close
from radar.core.rates import precedes_valuation

_WINDOW_START = time(15, 30)
_WINDOW_END = time(15, 45)
_MIN_PAIRS_PER_SIGN = 30
_METHOD = "black76-v1"


def _clock(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(NY_TZ) if stamp.utcoffset() is not None else None
    except (ValueError, OverflowError):
        return None


def _in_window(stamp, day):
    return stamp.date() == day and _WINDOW_START <= stamp.time() <= _WINDOW_END


def _adjacent_session(day, step):
    interval = timedelta(days=step)
    day += interval
    while not is_nyse_trading_day(day):
        day += interval
    return day


def _numeric(value):
    return type(value) in (int, float) and isfinite(value)


def _spot(value):
    return _numeric(value) and 0 < value <= 1e7


def _spot_time(record):
    if record.get("underlying_timestamp") is not None:
        return _clock(record["underlying_timestamp"])
    if record.get("quote_time_unknown") is False:
        return _clock(record.get("observed_at"))
    return None


def _baseline_exclusion(record, published, day):
    if record.get("quality") == "estimated":
        return "estimated"
    observed = _clock(record.get("observed_at"))
    if record.get("quote_time_unknown") is not False or observed is None:
        return "unverified_time"
    valuation = _clock(record.get("valuation_at", record.get("observed_at")))
    if valuation is None:
        return "invalid_valuation_time"
    if not _in_window(observed, day):
        return "outside_window"
    if not observed <= valuation <= published:
        return "timestamp_order"
    if "rate_asof" in record and not precedes_valuation(record["rate_asof"], valuation):
        return "invalid_rate_date"
    counts = record.get("counts", {})
    if (record.get("status") != "fresh" or record.get("coverage_limited") is not False
            or record.get("forward_fallback_expiries") or record.get("oi_empty_expiries")
            or not isinstance(counts, dict)
            or any(count for reason, count in counts.items() if reason != "included")):
        return "coverage_limited"
    if record.get("open_interest_date") != _adjacent_session(day, -1).isoformat():
        return "invalid_open_interest_date"
    spot_time = _spot_time(record)
    if not _spot(record.get("spot")) or spot_time is None:
        return "invalid_spot"
    if not _in_window(spot_time, day) or spot_time > valuation:
        return "invalid_spot_time"
    net = record.get("net_usd")
    if not _numeric(net):
        return "invalid_gex"
    if net == 0:
        return "zero_gex"
    return None


def publication_window(stamp):
    local = stamp.astimezone(NY_TZ)
    day = local.date()
    return is_nyse_trading_day(day) and not is_nyse_early_close(day) and _in_window(local, day)


def collection_window(day):
    if not is_nyse_trading_day(day) or is_nyse_early_close(day):
        return None
    return (datetime.combine(day, _WINDOW_START, NY_TZ), datetime.combine(day, _WINDOW_END, NY_TZ))


def eligible_sample(record, published):
    local = published.astimezone(NY_TZ)
    return publication_window(local) and _baseline_exclusion(record, local, local.date()) is None


def summarize(records, now, *, outside=0):
    """Summarize chronologically published records using only data available as of now."""
    now = now.astimezone(NY_TZ) if now.utcoffset() is not None else now.replace(
        tzinfo=timezone.utc).astimezone(NY_TZ)
    observations = outside
    excluded = Counter()
    if outside:
        excluded["outside_window"] = outside
    spots = {}
    baselines = {}
    for record in records:
        published = _clock(record.get("published_at"))
        if published is not None and published > now:
            continue
        if not record.get("spot_only"):
            observations += 1
        if published is None:
            excluded["invalid_publication_time"] += 1
            continue
        day = published.date()
        if not publication_window(published):
            excluded["outside_window"] += 1
            continue
        source = record.get("source")
        if not isinstance(source, str) or not source.strip():
            excluded["invalid_source"] += 1
            continue
        method = record.get("method")
        if method != _METHOD:
            excluded["unsupported_method"] += 1
            continue
        key = (source, method, day)
        spot_time = _spot_time(record)
        spot = record.get("spot")
        if _spot(spot) and spot_time is not None and _in_window(spot_time, day) and spot_time <= published:
            spots.setdefault(key, spot)
        if record.get("spot_only"):
            continue
        reason = _baseline_exclusion(record, published, day)
        if reason is not None:
            excluded[reason] += 1
            continue
        if key in baselines:
            excluded["duplicate"] += 1
            continue
        baselines[key] = (spot, record["net_usd"] > 0)

    groups = defaultdict(lambda: {"positive": [], "negative": [], "missing": 0})
    for (source, method, day), (spot, positive) in baselines.items():
        group = groups[(source, method)]
        next_day = _adjacent_session(day, 1)
        next_spot = spots.get((source, method, next_day))
        if next_spot is not None:
            sign = "positive" if positive else "negative"
            group[sign].append(100 * abs(next_spot - spot) / spot)
            continue
        shortened = is_nyse_early_close(next_day)
        cutoff = session_close(next_day, "cash_regular") if shortened else _WINDOW_END
        if now > datetime.combine(next_day, cutoff, NY_TZ):
            group["missing"] += 1
            excluded["shortened_next_session" if shortened else "missing_next_spot"] += 1

    results = []
    for (source, method), group in sorted(groups.items()):
        result = {"source": source, "method": method, "missing": group["missing"]}
        signs = ("positive", "negative")
        sufficient_sample = all(len(group[sign]) >= _MIN_PAIRS_PER_SIGN for sign in signs)
        for sign in signs:
            moves = group[sign]
            result[sign] = len(moves)
            result[f"{sign}_median_pct"] = median(moves) if sufficient_sample else None
        results.append(result)
    return {"observations": observations, "excluded": dict(excluded), "groups": results}
