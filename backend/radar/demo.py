"""Explicit, isolated example. Only the GEX figures come from the pinned replay."""
from datetime import datetime

ASOF = datetime.fromisoformat("2026-10-09T21:00:00Z")


def example():
    values = {
        "rate10": (4.03, None), "spread": (-17, "INVERTED"), "vix": (21, None),
        "ratio": (1.05, "BACKWARDATION"), "pc": (1.03, "FEAR"), "skew": (139, "ELEVATED"),
        "vvix": (111, "VOL_JUMP_ALERT"), "vrp": (4.73, "RICH_PREMIUM"), "ivr": (42.6, "NEUTRAL"),
        "hy": (391, "CAUTION"), "tips": (1.84, "MODERATE"), "move": (93.2, "NORMAL"),
        "breadth": (62.5, "BREADTH_EXPANSION"), "gex": (3.0373, "POSITIVE_GAMMA"),
        "flip": (776.36, None), "hv20": (16.27, None), "vix3m": (20, None),
    }
    metrics = {key: dict(value=v, regime=label, reason=None, observed_at="2026-10-09",
                         status="fresh", source="Demo") for key,(v,label) in values.items()}
    metrics["gex"].update(included=3257,spot=778.57)
    return dict(timestamp=ASOF.isoformat(), metrics=metrics, rate_asof="2026-10-09",
                rates={"3M":4.0,"2Y":4.2,"10Y":4.03},
                pool=dict(name="S&P 500",total=503,eligible=452,breadth_count=496,max_days=90,
                          required_days=90,session="2026-10-09"))

