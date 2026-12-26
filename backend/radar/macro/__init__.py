"""Public macro collector. Feed failures are isolated per observation."""
from datetime import datetime
from pathlib import Path

from radar.core.rates import RateCurve
from . import cboe, markets
from .observations import FEED_ERRORS, missing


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


def collect(now: datetime, cache_dir: Path) -> tuple[RateCurve, dict]:
    if now.tzinfo is None:
        raise ValueError("Collection requires an aware timestamp")
    metrics = {}
    try:
        curve, metrics["rate10"], metrics["spread"] = markets.rates(now)
    except FEED_ERRORS:
        curve = RateCurve(asof="", is_fallback=True, is_frozen=True)
        for key in ("rate10", "spread"):
            metrics[key] = missing("US Treasury")

    metrics["vix"], metrics["vix3m"] = cboe.volatility_pair(now)
    for symbol in ("SKEW", "VVIX"):
        metrics[symbol.lower()] = cboe.index(symbol, now)

    feeds = {
        "ratio": ("Cboe VIX / VIX3M", cboe.ratio, (cache_dir, metrics["vix"], metrics["vix3m"])),
        "pc": ("Cboe daily volume", cboe.put_call, (cache_dir,)),
        "tips": ("US Treasury TIPS", markets.real_rate, ()),
        "hy": ("FRED BAMLH0A0HYM2", markets.credit, ()),
        "move": ("Yahoo Finance MOVE", markets.move, ()),
        "hv20": ("Yahoo Finance SPY", markets.volatility, ()),
    }
    for key, (source, fetch, args) in feeds.items():
        try:
            metrics[key] = fetch(now, *args)
        except FEED_ERRORS:
            metrics[key] = missing(source)
    metrics["vrp"] = markets.premium(now, metrics["vix"], metrics["hv20"])
    return curve, metrics

