"""
Gamma Exposure (GEX) option-wall view.

Spec owner: Finacial expert (option wall discussion). Pure computation, no network.
- Forward: per-expiry implied forward F = median over the 3 strikes nearest spot of
  K + e^{rT}(C_mid - P_mid); falls back to S*e^{rT} (flagged "forward_fallback") when
  no valid pair exists or F fails the sanity band (F<=0 or |F/(S e^{rT})-1| > 2% + 5%*T).
  Dividends/carry are reflected in F; the q argument is ignored.
- IV: Black-76 on F, solved once per strike from the OTM side (K>=F call, K<F put),
  ITM side as retry; the IV is shared by the call and put at that strike.
- Gamma: Gamma_F = e^{-rT} phi(d1) / (F sigma sqrt(T)); Gamma_S = Gamma_F (F/S)^2.
- GEX per contract = sign * Gamma_S * OI * 100 * S^2 * 0.01 (calls +, puts -: dealer
  long calls / short puts ASSUMPTION, not observed positioning).
- Exclusions (only when neither side of a strike solves): no valid quote, below the
  F-based no-arbitrage floor, IV unsolved (no root / outside [1%, 500%]). NO 0.25 fallback.
- Gamma flip: spot +/-20% grid in 0.5% steps, F' = F*S'/S, IV and T held fixed.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

from .market_sessions import session_close

NY_TZ = ZoneInfo("America/New_York")
CONTRACT_MULTIPLIER = 100
MOVE_PCT = 0.01
IV_MIN = 0.01
IV_MAX = 5.0
T_FLOOR_YEARS = 1.0 / (24.0 * 365.0)
DEFAULT_EXPIRY_WINDOW_DAYS = 45
FLIP_RANGE_PCT = 0.20
FLIP_STEP_PCT = 0.005
ASSUMPTION = "dealer_long_calls_short_puts"
# Forward sanity band (Finacial expert): reject implied F if F <= 0 or
# |F / (S e^{rT}) - 1| > BASE + PER_YEAR * T, and fall back to S e^{rT}.
FORWARD_SANITY_BASE_TOL = 0.02
FORWARD_SANITY_PER_YEAR_TOL = 0.05


@dataclass(frozen=True)
class GexContract:
    cp: str
    strike: float
    iv: float
    t: float
    oi: int
    expiry: str
    fwd_ratio: Optional[float] = None  # F/S for Black-76 contracts; None -> legacy BS path
    r: Optional[float] = None


def bs_gamma(spot: float, strike: float, sigma: float, t: float, r: float, q: float) -> float:
    if spot <= 0 or strike <= 0 or sigma <= 0 or t <= 0:
        return 0.0
    ratio = spot / strike
    if ratio <= 0.0 or math.isinf(ratio):
        return 0.0
    vs = sigma * math.sqrt(t)
    d1 = (math.log(ratio) + (r - q + 0.5 * sigma * sigma) * t) / vs
    pdf = math.exp(-0.5 * d1 * d1) / math.sqrt(2.0 * math.pi)
    return math.exp(-q * t) * pdf / (spot * vs)


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def black76_price(cp: str, fwd: float, strike: float, sigma: float, t: float, r: float) -> float:
    df = math.exp(-r * t)
    vs = sigma * math.sqrt(t)
    ratio = fwd / strike
    if ratio <= 0.0 or math.isinf(ratio):
        return 0.0
    d1 = (math.log(ratio) + 0.5 * sigma * sigma * t) / vs
    d2 = d1 - vs
    if (cp or "").upper() == "C":
        return df * (fwd * _norm_cdf(d1) - strike * _norm_cdf(d2))
    return df * (strike * _norm_cdf(-d2) - fwd * _norm_cdf(-d1))


def black76_gamma_spot(spot: float, fwd: float, strike: float, sigma: float, t: float, r: float) -> float:
    """Gamma w.r.t. spot: Γ_F = e^{-rT} φ(d1) / (F σ √T); Γ_S = Γ_F (F/S)^2."""
    if spot <= 0 or fwd <= 0 or strike <= 0 or sigma <= 0 or t <= 0:
        return 0.0
    ratio = fwd / strike
    if ratio <= 0.0 or math.isinf(ratio):
        return 0.0
    vs = sigma * math.sqrt(t)
    d1 = (math.log(ratio) + 0.5 * sigma * sigma * t) / vs
    gamma_f = math.exp(-r * t) * math.exp(-0.5 * d1 * d1) / math.sqrt(2.0 * math.pi) / (fwd * vs)
    return gamma_f * (fwd / spot) ** 2


def solve_black76_iv(price: float, fwd: float, strike: float, t: float, r: float, cp: str) -> Tuple[Optional[float], str]:
    """Black-76 IV by bisection on [1e-4, 10]. Returns (iv, reason); reason in
    converged / below_no_arb_floor / iv_unsolved. Never returns a default IV."""
    if not all(math.isfinite(x) for x in (price, fwd, strike, t, r)) or fwd <= 0 or strike <= 0 or t <= 0:
        return None, "iv_unsolved"
    df = math.exp(-r * t)
    is_call = (cp or "").upper() == "C"
    floor = df * max(fwd - strike, 0.0) if is_call else df * max(strike - fwd, 0.0)
    cap = df * fwd if is_call else df * strike
    if price < floor - 1e-9:
        return None, "below_no_arb_floor"
    if price >= cap or price <= floor:
        return None, "iv_unsolved"
    lo, hi = 1e-4, 10.0
    f_lo = black76_price(cp, fwd, strike, lo, t, r) - price
    f_hi = black76_price(cp, fwd, strike, hi, t, r) - price
    if f_lo > 0 or f_hi < 0:
        return None, "iv_unsolved"
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if black76_price(cp, fwd, strike, mid, t, r) - price > 0:
            hi = mid
        else:
            lo = mid
        if hi - lo < 1e-7:
            break
    return 0.5 * (lo + hi), "converged"


def implied_forward(rows: Iterable[Any], spot: float, t: float, r: float) -> Tuple[float, bool]:
    """Median of K + e^{rT}(C_mid - P_mid) over the 3 strikes nearest spot with valid C and P quotes.
    Falls back to S e^{rT} (q = 0) when no pair exists; second value flags the fallback."""
    by_k: Dict[float, Dict[str, float]] = {}
    for rw in rows:
        mid = _valid_quote(rw.bid, rw.ask)
        cp = (rw.cp or "").upper()
        if mid is None or cp not in ("C", "P"):
            continue
        try:
            k = float(rw.strike)
        except (TypeError, ValueError):
            continue
        by_k.setdefault(k, {})[cp] = mid
    pairs = sorted((k for k, v in by_k.items() if "C" in v and "P" in v), key=lambda k: (abs(k - spot), k))[:3]
    f0 = spot * math.exp(r * t)
    if not pairs:
        return f0, True
    vals = sorted(k + math.exp(r * t) * (by_k[k]["C"] - by_k[k]["P"]) for k in pairs)
    n = len(vals)
    fwd = vals[n // 2] if n % 2 else 0.5 * (vals[n // 2 - 1] + vals[n // 2])
    if fwd <= 0 or abs(fwd / f0 - 1.0) > FORWARD_SANITY_BASE_TOL + FORWARD_SANITY_PER_YEAR_TOL * t:
        return f0, True  # garbage quotes -> sanity fallback, flagged like a missing pair
    return fwd, False


def contract_gex(cp: str, spot: float, strike: float, sigma: float, t: float, oi: float,
                 r: float, q: float) -> float:
    sign = 1.0 if (cp or "").upper() == "C" else -1.0
    return sign * bs_gamma(spot, strike, sigma, t, r, q) * oi * CONTRACT_MULTIPLIER * spot * spot * MOVE_PCT


def year_fraction_to_expiry(expiry: str, now: datetime) -> Optional[float]:
    """Calendar years from now to the NYSE close on expiry (16:00 ET, 13:00 on early-close days); None if expired."""
    try:
        d = datetime.strptime(str(expiry)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None
    if now.tzinfo is None:
        now = now.replace(tzinfo=NY_TZ)
    close = datetime.combine(d, session_close(d, "options_regular"), tzinfo=NY_TZ).astimezone(timezone.utc)
    secs = (close - now).total_seconds()
    if secs <= 0:
        return None  # expired (past the expiry-day NYSE close)
    return max(secs / (365.0 * 86400.0), T_FLOOR_YEARS)


def _parse_date(val: Any) -> bool:
    try:
        datetime.strptime(str(val)[:10], "%Y-%m-%d")
        return True
    except (TypeError, ValueError):
        return False


def _valid_quote(bid: Any, ask: Any) -> Optional[float]:
    try:
        b = float(bid)
        a = float(ask)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(b) and math.isfinite(a)) or b <= 0 or a <= 0 or a < b:
        return None
    return (a + b) / 2.0


def _oi(val: Any) -> int:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return 0
    return int(f) if math.isfinite(f) and f > 0 else 0


def _pick_wall(values: Dict[float, float], spot: float, key: Callable[[float], float]) -> Tuple[Optional[float], float]:
    best: Optional[float] = None
    best_val = 0.0
    for k in sorted(values):
        v = values[k]
        if key(v) <= 0:
            continue
        if best is None or key(v) > key(best_val) or (
            key(v) == key(best_val) and abs(k - spot) < abs(best - spot)
        ):
            best, best_val = k, v
    return best, best_val


def _gex_of(c: GexContract, s: float, r_of: Callable[[float], float], q: float) -> float:
    if c.fwd_ratio is None:
        return contract_gex(c.cp, s, c.strike, c.iv, c.t, c.oi, r_of(c.t), q)
    # Black-76: F' = F * S'/S, IV and T fixed
    sign = 1.0 if c.cp.upper() == "C" else -1.0
    rr = c.r if c.r is not None else r_of(c.t)
    g = black76_gamma_spot(s, c.fwd_ratio * s, c.strike, c.iv, c.t, rr)
    return sign * g * c.oi * CONTRACT_MULTIPLIER * s * s * MOVE_PCT


def _total_gex_at(contracts: Iterable[GexContract], s: float, r_of: Callable[[float], float], q: float) -> float:
    return sum(_gex_of(c, s, r_of, q) for c in contracts)


def summarize(contracts: List[GexContract], spot: float, r: Any = 0.0, q: float = 0.0) -> Dict[str, Any]:
    r_of = r.get_rate if hasattr(r, "get_rate") else (lambda _t, _r=float(r): _r)
    calls: Dict[float, float] = {}
    puts: Dict[float, float] = {}
    for c in contracts:
        g = _gex_of(c, spot, r_of, q)
        bucket = calls if c.cp.upper() == "C" else puts
        bucket[c.strike] = bucket.get(c.strike, 0.0) + g
    by_strike = []
    for k in sorted(set(calls) | set(puts)):
        cg, pg = calls.get(k, 0.0), puts.get(k, 0.0)
        by_strike.append({"strike": k, "call_gex": round(cg, 2), "put_gex": round(pg, 2), "net_gex": round(cg + pg, 2)})
    total = sum(calls.values()) + sum(puts.values())

    cw, cwv = _pick_wall(calls, spot, lambda v: v)
    pw, pwv = _pick_wall(puts, spot, abs)

    return {
        "spot": spot,
        "by_strike": by_strike,
        "total_gex": round(total, 2),
        "call_wall": {"strike": cw, "gex": round(cwv, 2)} if cw is not None else None,
        "put_wall": {"strike": pw, "gex": round(pwv, 2)} if pw is not None else None,
        "gamma_flip": find_gamma_flip(contracts, spot, r_of, q),
    }


def find_gamma_flip(contracts: List[GexContract], spot: float, r_of: Callable[[float], float], q: float) -> Dict[str, Any]:
    if not contracts or spot <= 0:
        return {"status": "no_data", "price": None, "grid_sign": None}
    n = int(round(FLIP_RANGE_PCT / FLIP_STEP_PCT))
    grid = [spot * (1.0 + i * FLIP_STEP_PCT) for i in range(-n, n + 1)]
    vals = [_total_gex_at(contracts, s, r_of, q) for s in grid]
    zeros: List[float] = []
    for i in range(len(grid) - 1):
        a, b = vals[i], vals[i + 1]
        if a < 0 <= b:
            zeros.append(grid[i] + (grid[i + 1] - grid[i]) * (-a) / (b - a))
    if zeros:
        price = min(zeros, key=lambda z: abs(z - spot))
        return {"status": "found", "price": round(price, 4), "grid_sign": "crosses_neg_to_pos"}
    if all(v >= 0 for v in vals):
        sign = "all_positive"
    elif all(v <= 0 for v in vals):
        sign = "all_negative"
    else:
        sign = "pos_to_neg_only"
    return {"status": "no_neg_to_pos", "price": None, "grid_sign": sign}


EXCLUSION_KEYS = ("no_valid_quote", "below_no_arb_floor", "iv_unsolved")


def _evaluate(rows: List[Any], spot: float, now: Optional[datetime], r: Any, expiry: Optional[str]) -> Dict[str, Any]:
    if now is None or r is None:
        raise ValueError("Explicit observation time and rates required")
    rates = r
    r_of = rates.get_rate if hasattr(rates, "get_rate") else (lambda _t, _r=float(rates): _r)
    # Same expiries as the OI view: the selected one, else every listed non-expired expiry.
    # 0-45 calendar-day window (from row.dte) only when no row lists an expiry at all.
    has_listed = any(_parse_date(getattr(rw, "expiry", None)) for rw in rows)
    mode = "selected" if expiry else ("all" if has_listed else "fallback_0_45")
    groups: Dict[Any, Tuple[float, List[Any]]] = {}
    for rw in rows:
        exp = getattr(rw, "expiry", None)
        if mode == "fallback_0_45":
            try:
                dte = float(rw.dte)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(dte) or dte < 0 or dte > DEFAULT_EXPIRY_WINDOW_DAYS:
                continue
            key, t = ("dte", dte), max(dte / 365.0, T_FLOOR_YEARS)
        else:
            if expiry and exp != expiry:
                continue
            t = year_fraction_to_expiry(exp, now)
            if t is None:
                continue
            key = exp
        groups.setdefault(key, (t, []))[1].append(rw)

    counts = {"included": 0, "no_valid_quote": 0, "below_no_arb_floor": 0, "iv_unsolved": 0}
    contracts: List[GexContract] = []
    excluded: List[Dict[str, Any]] = []
    forwards: List[Dict[str, Any]] = []
    expiries = set()
    for key, (t, grp) in sorted(groups.items(), key=lambda kv: str(kv[0])):
        exp = key if isinstance(key, str) else ""
        rt = r_of(t)
        fwd, fallback = implied_forward(grp, spot, t, rt)
        forwards.append({"expiry": exp or None, "forward": round(fwd, 4), "fallback": fallback})
        by_k: Dict[float, Dict[str, Any]] = {}
        for rw in grp:
            try:
                k = float(rw.strike)
            except (TypeError, ValueError):
                continue
            cp = (rw.cp or "").upper()
            if cp in ("C", "P") and math.isfinite(k) and k > 0:
                by_k.setdefault(k, {})[cp] = rw
        for k in sorted(by_k):
            sides = by_k[k]
            live = {cp: rw for cp, rw in sides.items() if _oi(rw.open_interest) > 0}
            if not live:
                continue  # zero-OI contracts carry no exposure and are not counted
            reasons: Dict[str, str] = {}
            iv = None
            otm = "C" if k >= fwd else "P"
            for cp in (otm, "P" if otm == "C" else "C"):  # OTM side first, then ITM
                rw = sides.get(cp)
                mid = _valid_quote(rw.bid, rw.ask) if rw is not None else None
                if mid is None:
                    reasons[cp] = "no_valid_quote"
                    continue
                cand, why = solve_black76_iv(mid, fwd, k, t, rt, cp)
                if cand is not None and math.isfinite(cand) and IV_MIN <= cand <= IV_MAX:
                    iv = cand
                    break
                reasons[cp] = "iv_unsolved" if cand is not None else why
            if iv is not None:
                for cp, rw in live.items():
                    counts["included"] += 1
                    contracts.append(GexContract(cp=cp, strike=k, iv=iv, t=t, oi=_oi(rw.open_interest),
                                                 expiry=exp, fwd_ratio=fwd / spot, r=rt))
                if exp:
                    expiries.add(exp)  # listed only if a contract survives exclusions
            else:
                for cp, rw in live.items():
                    why = reasons.get(cp, "iv_unsolved")
                    counts[why] += 1
                    excluded.append({"expiry": exp, "strike": k, "cp": cp, "reason": why,
                                     "bid": rw.bid, "ask": rw.ask, "oi": _oi(rw.open_interest)})
    return {"rates": rates, "mode": mode, "counts": counts, "contracts": contracts,
            "excluded": excluded, "forwards": forwards, "expiries": expiries}


def excluded_contracts(rows: List[Any], spot: float, now: Optional[datetime] = None, r: Any = None,
                       expiry: Optional[str] = None) -> List[Dict[str, Any]]:
    return _evaluate(rows, spot, now, r, expiry)["excluded"]


def included_keys(rows: List[Any], spot: float, now: Optional[datetime] = None, r: Any = None,
                  expiry: Optional[str] = None) -> set:
    return {(c.expiry, c.strike, c.cp) for c in _evaluate(rows, spot, now, r, expiry)["contracts"]}


def compute_gex(rows: List[Any], spot: float, now: Optional[datetime] = None, r: Any = None,
                q: float = 0.0, expiry: Optional[str] = None) -> Dict[str, Any]:
    """Compute the GEX view (Black-76 on a per-expiry implied forward F).

    Dividends (and any other carry) are reflected in the implied forward F taken from
    put-call parity; there is no separate dividend yield. The ``q`` argument is IGNORED
    and kept only so existing callers do not break.
    """
    ev = _evaluate(rows, spot, now, r, expiry)
    expiries = ev["expiries"]
    out = summarize(ev["contracts"], spot, ev["rates"], 0.0)
    out.update({
        "counts": ev["counts"],
        "included_sides": sorted({contract.cp for contract in ev["contracts"]}),
        "expiries": sorted(expiries),
        "expiry_scope": {
            "mode": ev["mode"],
            "count": len(expiries),
            "first": min(expiries) if expiries else None,
            "last": max(expiries) if expiries else None,
            "expiries": sorted(expiries),
        },
        "forwards": ev["forwards"],
        "forward_fallback_expiries": [f["expiry"] for f in ev["forwards"] if f["fallback"] and f["expiry"]],
        "model": "black76_implied_forward",
        "assumption": ASSUMPTION,
        "oi_asof_note": "delayed_t1",
        "unit": "usd_per_1pct_move",
    })
    return out
