"""
Bjerksund-Stensland American Call Option Pricing Engine.
Includes Black-Scholes closed-form model for European lower bound and no-dividend equality.
Adheres to Defensive Clause 1 and Defensive Clause 4 (bounds C <= S).
"""
import math
from typing import Optional


def _cnd(x: float) -> float:
    """Cumulative Normal Distribution function Phi(x)."""
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _npdf(x: float) -> float:
    """Standard normal probability density function."""
    return (1.0 / math.sqrt(2.0 * math.pi)) * math.exp(-0.5 * x * x)


def black_scholes_call(
    spot: float,
    strike: float,
    t: float,
    r: float,
    q: float,
    sigma: float
) -> float:
    """
    Standard Black-Scholes European Call option price with continuous dividend yield q.
    """
    if spot <= 0.0:
        return 0.0
    if strike <= 0.0:
        return spot * math.exp(-q * t)
    if t <= 0.0:
        return max(0.0, spot - strike)
    if sigma <= 0.0:
        return max(0.0, spot * math.exp(-q * t) - strike * math.exp(-r * t))

    ratio = spot / strike
    if ratio <= 0.0:
        return 0.0
    if math.isinf(ratio):
        return max(0.0, spot * math.exp(-q * t))

    b = r - q
    d1 = (math.log(ratio) + (b + 0.5 * sigma * sigma) * t) / (sigma * math.sqrt(t))
    d2 = d1 - sigma * math.sqrt(t)

    price = spot * math.exp(-q * t) * _cnd(d1) - strike * math.exp(-r * t) * _cnd(d2)
    return max(0.0, price)


def _bs_phi(
    s: float,
    gamma: float,
    h: float,
    i: float,
    r_t: float,
    b_t: float,
    variance: float
) -> float:
    """
    Auxiliary phi function for Bjerksund-Stensland.
    Computes discounted probability integral over early exercise boundary.
    """
    if variance <= 1e-8:
        return 0.0

    lambda_val = min(700.0, -r_t + gamma * b_t + 0.5 * gamma * (gamma - 1.0) * variance)
    sqrt_var = math.sqrt(variance)
    d = -(math.log(s / h) + (b_t + (gamma - 0.5) * variance)) / sqrt_var
    kappa = (2.0 * b_t) / variance + (2.0 * gamma - 1.0)

    ratio = max(1e-12, i / s)
    log_power = kappa * math.log(ratio)
    d_sub = d - (2.0 * math.log(ratio)) / sqrt_var

    # DC-BS-PHI: Joint asymptotic protection against overflow & precision collapse
    if log_power > 600.0 and d_sub < -8.0:
        second_term = 0.0
    elif log_power > 700.0:
        second_term = 0.0 if _cnd(d_sub) <= 0.0 else float('inf')
    elif log_power < -700.0:
        second_term = 0.0
    else:
        second_term = math.exp(log_power) * _cnd(d_sub)

    term = _cnd(d) - second_term
    res = math.exp(lambda_val) * term
    return res if math.isfinite(res) else 0.0


def bjerksund_stensland_1993(
    spot: float,
    strike: float,
    t: float,
    r: float,
    q: float,
    sigma: float
) -> float:
    """
    DC-DEF-05: Bjerksund-Stensland (1993) American Call Option Approximation Model.
    Prices American calls with early exercise boundary and continuous dividend yield
    using the single-boundary closed-form approximation and 5-term phi decomposition.
    (Maintained with bjerksund_stensland_2002 alias for full backward compatibility).
    """
    if not (math.isfinite(spot) and math.isfinite(strike) and math.isfinite(t) and math.isfinite(r) and math.isfinite(q) and math.isfinite(sigma)):
        if math.isfinite(spot) and math.isfinite(strike) and spot > 0.0 and strike > 0.0:
            return max(0.0, spot - strike)
        return 0.0

    if spot <= 0.0:
        return 0.0
    if strike <= 0.0:
        return spot
    if t <= 0.0:
        return max(0.0, spot - strike)

    eur_call = black_scholes_call(spot, strike, t, r, q, sigma)

    b = r - q
    r_t = r * t
    b_t = b * t

    # When cost of carry b >= r (i.e. q <= 0), or dividend yield is microscopic, early exercise is never optimal
    if b >= r or (q * t) <= 1e-7 or abs(r_t - b_t) <= 1e-7:
        return max(eur_call, spot - strike, 0.0)

    if sigma <= 1e-4:
        return max(eur_call, spot - strike, 0.0)

    variance = sigma * sigma * t
    if variance <= 1e-8:
        return max(eur_call, spot - strike, 0.0)

    disc = (b_t / variance - 0.5) ** 2 + (2.0 * r_t) / variance
    if disc < 0:
        return max(eur_call, spot - strike, 0.0)
    beta = (0.5 - b_t / variance) + math.sqrt(disc)

    if beta <= 1.0:
        return max(eur_call, spot - strike, 0.0)

    b_infinity = (beta / (beta - 1.0)) * strike
    b_0 = strike if b_t == r_t else max(strike, (r_t / (r_t - b_t)) * strike)

    if abs(b_infinity - b_0) < 1e-7:
        return max(eur_call, spot - strike, 0.0)

    ht = -(b_t + 2.0 * math.sqrt(variance)) * (b_0 / (b_infinity - b_0))
    ht = min(700.0, max(-700.0, ht))
    i_trigger = b_0 + (b_infinity - b_0) * (1.0 - math.exp(ht))

    # DC-AME-BOUND: Early exercise trigger validation & short circuit
    if not math.isfinite(i_trigger) or i_trigger <= strike or i_trigger <= 0.0:
        return max(eur_call, spot - strike, 0.0)

    # Immediate exercise check
    if spot >= i_trigger and spot >= strike:
        return max(eur_call, spot - strike, 0.0)

    fwd = spot * math.exp(b_t)
    q_val = math.log(i_trigger / fwd) / math.sqrt(variance)
    if q_val > 12.5:
        return max(eur_call, spot - strike, 0.0)

    # Valuation decomposition with overflow protection
    try:
        call_val = (
            (i_trigger - strike) * ((spot / i_trigger) ** beta) * (1.0 - _bs_phi(spot, beta, i_trigger, i_trigger, r_t, b_t, variance))
            + spot * _bs_phi(spot, 1.0, i_trigger, i_trigger, r_t, b_t, variance)
            - spot * _bs_phi(spot, 1.0, strike, i_trigger, r_t, b_t, variance)
            - strike * _bs_phi(spot, 0.0, i_trigger, i_trigger, r_t, b_t, variance)
            + strike * _bs_phi(spot, 0.0, strike, i_trigger, r_t, b_t, variance)
        )
    except (OverflowError, ValueError):
        return max(eur_call, spot - strike, 0.0)

    # Enforce strict physical bounds (DC-AME-BOUND)
    if not math.isfinite(call_val):
        call_val = max(eur_call, spot - strike, 0.0)
    # 1. Lower bound: American Call >= European Call >= Intrinsic
    call_val = max(call_val, eur_call, spot - strike, 0.0)
    # 2. Upper bound: American Call <= Spot
    call_val = min(call_val, spot)

    return call_val


# Backward-compatibility alias
bjerksund_stensland_2002 = bjerksund_stensland_1993
