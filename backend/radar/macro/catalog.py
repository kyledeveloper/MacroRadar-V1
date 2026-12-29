"""Frequency metadata for the V2 macro indicators.

Daily series use the exchange-session reading path. Weekly and monthly
series use the dated release path, because their source dates are not tied
to the NYSE calendar.
"""

NEW_KEYS = (
    # P0: inflation expectations, credit, financial conditions, cross-assets
    "be10", "be5y5y", "igoas", "nfci", "dxy", "wti", "gold", "copper",
    # P1: labour, policy, liquidity
    "sahm", "unrate", "claims", "ffr", "fedbal", "rrp", "nfp",
    # P2: fundamentals and valuation
    "cpi", "corecpi", "pce", "corepce", "ip", "sent", "cape", "erp",
)

DAILY_KEYS = frozenset(("be10", "be5y5y", "igoas", "dxy", "wti", "gold", "copper", "ffr", "rrp"))
WEEKLY_KEYS = frozenset(("nfci", "claims", "fedbal"))
MONTHLY_KEYS = frozenset(("sahm", "unrate", "nfp", "cpi", "corecpi", "pce", "corepce",
                          "ip", "sent", "cape", "erp"))
RELEASE_KEYS = WEEKLY_KEYS | MONTHLY_KEYS

FREQUENCY = {key: "daily" for key in DAILY_KEYS}
FREQUENCY.update({key: "weekly" for key in WEEKLY_KEYS})
FREQUENCY.update({key: "monthly" for key in MONTHLY_KEYS})

# Monthly event ids are declared in release_calendar.json; the collector looks
# up the event by series name, so no second mapping is kept here.
