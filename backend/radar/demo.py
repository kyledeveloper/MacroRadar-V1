"""Explicit, isolated example. Only the GEX figures come from the pinned replay."""
from datetime import datetime

from .macro import release_calendar

ASOF = datetime.fromisoformat("2026-10-09T21:00:00Z")


def example():
    values = {
        "rate10": (4.03, None), "spread": (-17, "INVERTED"), "vix": (21, None),
        "ratio": (1.05, "BACKWARDATION"), "pc": (1.03, "FEAR"), "skew": (139, "ELEVATED"),
        "vvix": (111, "VOL_JUMP_ALERT"), "vrp": (4.73, "RICH_PREMIUM"), "ivr": (42.6, "NEUTRAL"),
        "hy": (391, "CAUTION"), "tips": (1.84, "MODERATE"), "move": (93.2, "NORMAL"),
        "breadth": (62.5, "BREADTH_EXPANSION"), "gex": (3.0373, "POSITIVE_GAMMA"),
        "flip": (776.36, None), "hv20": (16.27, None), "vix3m": (20, None),
        # V2 P0
        "be10": (2.30, None), "be5y5y": (2.25, None), "igoas": (126.0, None),
        "nfci": (-0.42, None), "dxy": (98.40, "DOLLAR_STRENGTHENING"),
        "wti": (72.50, "OIL_NORMAL"), "gold": (2650.0, "RISING"),
        "copper": (4.52, "FALLING"),
        # V2 P1
        "sahm": (0.10, None), "unrate": (4.2, None), "claims": (221.0, None),
        "ffr": (4.00, "RESTRICTIVE"), "fedbal": (6.70, "BALANCE_SHEET_CONTRACTING"),
        "rrp": (320.0, None), "nfp": (159210, None),
        # V2 P2
        "cpi": (2.70, None), "corecpi": (3.10, None), "pce": (2.50, None),
        "corepce": (2.70, None), "ip": (1.30, None), "sent": (76.5, None),
        "cape": (38.30, None), "erp": (-1.42, None),
    }
    metrics = {}
    release_keys = {"sahm", "unrate", "nfp", "cpi", "corecpi", "pce", "corepce",
                    "ip", "sent", "cape", "erp", "nfci", "claims", "fedbal"}
    weekly = {"nfci": "2026-10-02", "claims": "2026-10-03", "fedbal": "2026-10-07"}
    try:
        calendar = release_calendar.load()
    except (OSError, ValueError):
        calendar = None
    for key, (value, label) in values.items():
        metrics[key] = dict(value=value, regime=label, reason=None, observed_at="2026-10-09",
                            status="fresh", source="Demo")
    for key in ("dxy", "wti", "gold", "copper", "nfp"):
        metrics[key]["change"] = {
            "dxy": 0.25, "wti": -1.20, "gold": 14.30, "copper": -0.02, "nfp": 210,
        }[key]
    metrics["dxy"]["momentum_50d"] = 1.35
    for key in release_keys:
        if calendar is None:
            continue
        if key in weekly:
            day = weekly[key]
            metrics[key].update(observed_at=calendar.weekly_release(key, day).date().isoformat(),
                                reference_period=day,
                                next_release_at=calendar.weekly_next(key, day).isoformat(),
                                calendar_version=calendar.version)
            continue
        current, following = calendar.release_for(key, ASOF)
        metrics[key].update(observed_at=current.release_date,
                            reference_period=current.period.isoformat(),
                            next_release_at=following.release_at.isoformat(),
                            calendar_version=calendar.version)
    metrics["gex"].update(included=3257, spot=778.57)
    return dict(timestamp=ASOF.isoformat(), metrics=metrics, rate_asof="2026-10-09",
                rates={"3M": 4.0, "2Y": 4.2, "10Y": 4.03},
                pool=dict(name="S&P 500", total=503, eligible=452, breadth_count=496, max_days=90,
                          required_days=90, session="2026-10-09"))
