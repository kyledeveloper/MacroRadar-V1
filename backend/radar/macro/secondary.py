"""Compare only dated closes. FRED is a separate delivery path, not a live feed."""
from radar.core.market_sessions import latest_completed_session_date
from . import markets
from .observations import FEED_ERRORS, reading


def _close(series, day, high):
    try:
        return markets.fred_series(series, day, low=0, high=high).get(day)
    except FEED_ERRORS:
        return None


def _check(now, item, day, other, tolerance, source, regime=None):
    if other is None:
        return item
    if item.get("observed_at") != day or item.get("status") != "fresh":
        return reading(now, source, day, other, regime, verification="secondary")
    if abs(item["value"] - other) > tolerance + 1e-8:
        return dict(item, review_reason="source_conflict", comparison_source=source, comparison_value=other)
    return dict(item, verification="matched", comparison_source=source)


def treasury(now, ten, spread):
    day = latest_completed_session_date(now)
    long = _close("DGS10", day, 30)
    if long is None:
        return ten, spread
    short = _close("DGS2", day, 30)
    nominal = _check(now, ten, day, long, .01, "FRED DGS10")
    if short is None:
        if nominal.get("verification") == "secondary":
            spread = dict(value=None, status="unavailable", source="FRED DGS2", observed_at=None,
                          reason="missing_verified_observation")
        return nominal, spread
    slope = round((long - short) * 100, 1)
    return nominal, _check(now, spread, day, slope, 2, "FRED DGS10 / DGS2", markets.spread_regime(slope))


def vix(now, item):
    if len(item.get("observed_at") or "") > 10:
        return item
    day = latest_completed_session_date(now)
    close = _close("VIXCLS", day, 500)
    return _check(now, item, day, close if close else None, .05, "FRED VIXCLS")
