"""
Interest rate curve and term structure interpolation module.
Interpolates risk-free rates across maturities with offline fallback table.
Adheres to Defensive Clause 1 and Defensive Clause 11.
"""
from datetime import date
from types import MappingProxyType
from typing import Dict, Mapping, Optional, Tuple

from .market_sessions import to_ny_time


MIN_FORWARD_RATE = 0.0001


# Default fallback term structure (Treasury / SOFR baseline)
DEFAULT_RATE_CURVE: Dict[float, float] = {
    0.083: 0.0470,  # 1M
    0.25: 0.0460,   # 3M
    0.50: 0.0445,   # 6M
    1.00: 0.0420,   # 1Y
    2.00: 0.0400,   # 2Y
    3.00: 0.0390,   # 3Y
    5.00: 0.0385,   # 5Y
    10.00: 0.0380,  # 10Y
    30.00: 0.0395   # 30Y
}


def precedes_valuation(asof, valuation):
    """A date-only closing curve has no verified same-day availability time."""
    try:
        return date.fromisoformat(asof) < to_ny_time(valuation).date()
    except (TypeError, ValueError):
        return False


class RateCurve:
    def __init__(
        self,
        curve: Optional[Dict[float, float]] = None,
        asof: str = "2026-09-15",
        is_fallback: bool = False,
        is_frozen: bool = False
    ):
        raw_curve = dict(curve or DEFAULT_RATE_CURVE)
        super().__setattr__("is_frozen", False)
        self.is_fallback = is_fallback or (curve is None)
        self.asof = asof
        self.curve: Mapping[float, float] = MappingProxyType(raw_curve) if is_frozen else raw_curve
        self._sorted_tenors = sorted(raw_curve.keys())
        accumulations = []
        previous_tenor = 0.0
        previous_accumulation = 0.0
        for tenor in self._sorted_tenors:
            accumulation = max(
                previous_accumulation + MIN_FORWARD_RATE * (tenor - previous_tenor),
                raw_curve[tenor] * tenor,
            )
            accumulations.append(accumulation)
            previous_tenor = tenor
            previous_accumulation = accumulation
        self._effective_accumulations = tuple(accumulations)
        super().__setattr__("is_frozen", is_frozen)

    def __setattr__(self, name, value):
        if getattr(self, "is_frozen", False) and name in ("curve", "asof", "is_fallback"):
            raise AttributeError(f"RateCurve snapshot is frozen and immutable (DC-11). Cannot set {name}.")
        super().__setattr__(name, value)

    def get_rate(self, t_years: float) -> float:
        """
        Interpolate cumulative log-discount A(T) linearly, then return A(T)/T.
        Effective edge zero rates extend beyond the observed tenor range.
        """
        if t_years <= 0 or t_years <= self._sorted_tenors[0]:
            return self._effective_accumulations[0] / self._sorted_tenors[0]
        if t_years >= self._sorted_tenors[-1]:
            last = len(self._sorted_tenors) - 1
            return self._effective_accumulations[last] / self._sorted_tenors[last]

        for index, (t1, t2) in enumerate(zip(self._sorted_tenors, self._sorted_tenors[1:])):
            if t1 <= t_years <= t2:
                a1, a2 = self._effective_accumulations[index:index + 2]
                accumulation = a1 + ((t_years - t1) / (t2 - t1)) * (a2 - a1)
                return accumulation / t_years
        return self._effective_accumulations[-1] / self._sorted_tenors[-1]

    def get_forward_rate(self, t_years: float) -> float:
        """
        Return the right derivative of cumulative log-discount A(T)=-ln(D(T)).
        Effective edge zero rates extend outside the observed tenor range.
        """
        if t_years <= 0 or t_years <= self._sorted_tenors[0]:
            return self._effective_accumulations[0] / self._sorted_tenors[0]
        if t_years >= self._sorted_tenors[-1]:
            last = len(self._sorted_tenors) - 1
            return self._effective_accumulations[last] / self._sorted_tenors[last]

        for index, (t1, t2) in enumerate(zip(self._sorted_tenors, self._sorted_tenors[1:])):
            if t1 <= t_years < t2:
                a1, a2 = self._effective_accumulations[index:index + 2]
                return (a2 - a1) / (t2 - t1)
        return self._effective_accumulations[-1] / self._sorted_tenors[-1]

    def create_session_snapshot(self) -> "RateCurve":
        """
        DC-11: Freeze an immutable snapshot for the entire scan session to prevent cross-ticker drift.
        """
        return RateCurve(
            curve=dict(self.curve),
            asof=self.asof,
            is_fallback=self.is_fallback,
            is_frozen=True
        )
