"""Deterministic, side-specific reference IV selection from solved executable quotes."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable, Optional


@dataclass(frozen=True)
class IVReferenceSelection:
    series_definition_id: str
    strategy: str
    side: str
    tenor_days: int
    iv: float
    lower_expiry: str
    upper_expiry: str
    lower_symbol: str
    upper_symbol: str


_SERIES_POLICY = {"cc": ("C", 30, 21, 45)}


def _read(quote: Any, *names: str) -> Any:
    for name in names:
        if isinstance(quote, dict) and name in quote:
            return quote[name]
        if hasattr(quote, name):
            return getattr(quote, name)
    return None


def eligible_atm_quote(spot, strike, bid, ask):
    if not all(math.isfinite(v) and v > 0 for v in (spot, strike, bid, ask)) or ask < bid:
        return False
    distance = abs(strike - spot) / spot
    spread = (ask - bid) / ((ask + bid) / 2)
    return (distance <= .05 or math.isclose(distance, .05, rel_tol=1e-12)) and (
        spread <= .20 or math.isclose(spread, .20, rel_tol=1e-12))


def _usable_quote(quote: Any, *, expected_side: str, spot: float, asof: date):
    try:
        strike = float(_read(quote, "strike"))
        bid = float(_read(quote, "bid"))
        ask = float(_read(quote, "ask"))
        iv = float(_read(quote, "iv"))
        expiry = date.fromisoformat(str(_read(quote, "expiry", "expiry_date", "expiration_date")))
        side = str(_read(quote, "side", "cp")).upper()
        source = str(_read(quote, "iv_source") or "unknown")
    except (TypeError, ValueError):
        return None
    if side != expected_side or source != "solved":
        return None
    if not all(math.isfinite(value) for value in (strike, bid, ask, iv)):
        return None
    if not eligible_atm_quote(spot, strike, bid, ask) or iv <= 0:
        return None
    dte = (expiry - asof).days
    if dte <= 0:
        return None
    symbol = str(_read(quote, "symbol") or "")
    return dte, abs(math.log(strike / spot)), strike, symbol, iv, expiry.isoformat()


def select_reference_iv(
    quotes: Iterable[Any], *, spot: float, asof: date, strategy: str, side: str, tenor_days: int
) -> Optional[IVReferenceSelection]:
    """Select/interpolate a target-tenor ATM IV without extrapolation or fallback IV."""
    strategy_key = str(strategy).lower()
    policy = _SERIES_POLICY.get(strategy_key)
    if policy is None:
        return None
    expected_side, expected_tenor, min_dte, max_dte = policy
    normalized_side = str(side).upper()
    if normalized_side != expected_side or tenor_days != expected_tenor:
        return None
    try:
        spot_value = float(spot)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(spot_value) or spot_value <= 0:
        return None

    by_dte = {}
    for quote in quotes or ():
        row = _usable_quote(quote, expected_side=expected_side, spot=spot_value, asof=asof)
        if row is None:
            continue
        dte, distance, strike, symbol, iv, expiry = row
        if not min_dte <= dte <= max_dte:
            continue
        candidate = (round(distance, 12), strike, symbol, iv, expiry)
        if dte not in by_dte or candidate[:3] < by_dte[dte][:3]:
            by_dte[dte] = candidate

    if tenor_days in by_dte:
        exact = by_dte[tenor_days]
        lower = upper = (tenor_days, exact)
    else:
        lower_dtes = [dte for dte in by_dte if dte < tenor_days]
        upper_dtes = [dte for dte in by_dte if dte > tenor_days]
        if not lower_dtes or not upper_dtes:
            return None
        lower_dte, upper_dte = max(lower_dtes), min(upper_dtes)
        lower = (lower_dte, by_dte[lower_dte])
        upper = (upper_dte, by_dte[upper_dte])

    lower_dte, lower_row = lower
    upper_dte, upper_row = upper
    lower_iv, upper_iv = lower_row[3], upper_row[3]
    if lower_dte == upper_dte:
        reference_iv = lower_iv
    else:
        lower_variance = lower_iv * lower_iv * lower_dte / 365.25
        upper_variance = upper_iv * upper_iv * upper_dte / 365.25
        weight = (tenor_days - lower_dte) / (upper_dte - lower_dte)
        target_variance = lower_variance + weight * (upper_variance - lower_variance)
        reference_iv = math.sqrt(target_variance / (tenor_days / 365.25))
    if not math.isfinite(reference_iv) or reference_iv <= 0:
        return None

    series_id = f"{strategy_key}:{expected_side.lower()}:{tenor_days}d:v1"
    return IVReferenceSelection(
        series_definition_id=series_id, strategy=strategy_key, side=expected_side,
        tenor_days=tenor_days, iv=reference_iv,
        lower_expiry=lower_row[4], upper_expiry=upper_row[4],
        lower_symbol=lower_row[2], upper_symbol=upper_row[2],
    )
