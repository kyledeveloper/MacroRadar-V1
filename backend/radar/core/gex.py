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
- Gamma flip: bounded adaptive search over spot +/-20%, F' = F*S'/S, IV and T held fixed.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, Iterator, List, NamedTuple, Optional, Tuple
from zoneinfo import ZoneInfo

from .market_sessions import session_close

NY_TZ = ZoneInfo("America/New_York")
CONTRACT_MULTIPLIER = 100
MOVE_PCT = 0.01
IV_MIN = 0.01
IV_MAX = 5.0
DEFAULT_EXPIRY_WINDOW_DAYS = 45
FLIP_RANGE_PCT = 0.20
FLIP_STEP_PCT = 0.005
FLIP_EVAL_BUDGET = 4096
FLIP_LOG_TOL = 4e-15
FLIP_TAIL_FRACTION = 1e-12
FLIP_SIGN_FRACTION = 1e-12
FLIP_RESIDUAL_FRACTION = 1e-9
FLIP_FEATURE_WIDTHS = 8.0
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
    return secs / (365.0 * 86400.0)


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


def _attribution(legs: List[Tuple[GexContract, float]], now: datetime, total: float) -> Optional[dict]:
    """Partition the same signed dollar contributions used for the headline."""
    if not legs:
        return None
    today = (now.astimezone(NY_TZ) if now.tzinfo else now).date()
    groups = {key: [] for key in ("same_day", "days_1_7", "days_8_45", "excluding_same_day")}
    for contract, amount in legs:
        if not contract.expiry:
            return None
        day = datetime.strptime(str(contract.expiry)[:10], "%Y-%m-%d").date()
        days = (day - today).days
        if not 0 <= days <= DEFAULT_EXPIRY_WINDOW_DAYS:
            return None
        key = "same_day" if days == 0 else "days_1_7" if days <= 7 else "days_8_45"
        groups[key].append(amount)
        if days:
            groups["excluding_same_day"].append(amount)
    gross = math.fsum(abs(amount) for _, amount in legs)
    return {
        "buckets": {key: dict(value=math.fsum(values) if values else None, included=len(values))
                    for key, values in groups.items()},
        "scenarios": dict(base=total, reverse=-total, long_both=gross, short_both=-gross),
    }


def summarize(contracts: List[GexContract], spot: float, r: Any = 0.0, q: float = 0.0,
              *, valuation: Optional[datetime] = None) -> Dict[str, Any]:
    r_of = r.get_rate if hasattr(r, "get_rate") else (lambda _t, _r=float(r): _r)
    calls: Dict[float, float] = {}
    puts: Dict[float, float] = {}
    legs = []
    for c in contracts:
        g = _gex_of(c, spot, r_of, q)
        legs.append((c, g))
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
        "analysis": _attribution(legs, valuation, round(total, 2)) if valuation else None,
        "call_wall": {"strike": cw, "gex": round(cwv, 2)} if cw is not None else None,
        "put_wall": {"strike": pw, "gex": round(pwv, 2)} if pw is not None else None,
        "gamma_flip": find_gamma_flip(contracts, spot, r_of, q),
    }


class _FlipKernel(NamedTuple):
    center: float
    width: float
    net: float
    gross: float


class _FlipSample(NamedTuple):
    net: float
    gross: float
    slope: float

    def sign(self, tail_floor: float) -> int:
        if self.gross <= tail_floor or abs(self.net) <= self.gross * FLIP_SIGN_FRACTION:
            return 0
        return 1 if self.net > 0 else -1


class _FlipSearchIncomplete(Exception):
    pass


def _flip_kernels(contracts: Iterable[GexContract], spot: float, r_of: Callable[[float], float],
                  q: float) -> List[_FlipKernel]:
    # Gamma GEX divided by its common positive spot and normalization factors is
    # a signed Gaussian mixture in log(spot / observed spot). Pair identical legs
    # before multiplication so exact cancellations do not manufacture a sign.
    inventory: Dict[Tuple[float, float, float], List[int]] = {}
    for c in contracts:
        if min(c.strike, c.iv, c.t, c.oi) <= 0:
            continue
        width = c.iv * math.sqrt(c.t)
        if c.fwd_ratio is None:
            carry = (r_of(c.t) - q) * c.t
            discount = math.exp(-q * c.t)
        else:
            carry = math.log(c.fwd_ratio)
            rate = c.r if c.r is not None else r_of(c.t)
            discount = c.fwd_ratio * math.exp(-rate * c.t)
        center = math.log(c.strike / spot) - carry - width * width / 2
        amounts = inventory.setdefault((center, width, discount / width), [0, 0])
        amounts[c.cp.upper() != 'C'] += c.oi
    return [_FlipKernel(center, width, scale * (calls - puts), scale * (calls + puts))
            for (center, width, scale), (calls, puts) in inventory.items()]


class _FlipSearch:
    def __init__(self, kernels: List[_FlipKernel], lo: float, hi: float):
        self.kernels = kernels
        self.samples: Dict[float, _FlipSample] = {}
        # Reference the strongest individual gross peak inside the search range.
        # The tail floor measures exposure support; the local sign floor handles cancellation.
        self.tail_floor = FLIP_TAIL_FRACTION * max(
            gross * math.exp(-.5 * ((min(max(center, lo), hi) - center) / width) ** 2)
            for center, width, _, gross in kernels
        )

    def sample(self, x: float) -> _FlipSample:
        if x in self.samples:
            return self.samples[x]
        if len(self.samples) >= FLIP_EVAL_BUDGET:
            raise _FlipSearchIncomplete
        net, gross, slopes = [], [], []
        for center, width, weight, total in self.kernels:
            distance = (x - center) / width
            shape = math.exp(-.5 * distance * distance)
            amount = weight * shape
            net.append(amount)
            gross.append(total * shape)
            slopes.append(-amount * distance / width)
        result = _FlipSample(math.fsum(net), math.fsum(gross), math.fsum(slopes))
        self.samples[x] = result
        return result


def _refine_flip_mesh(left: float, right: float, features: List[Tuple[float, float, float]]) -> Iterator[float]:
    nearby = [(start, end, spacing) for start, end, spacing in features
              if start < right and end > left and right - left > spacing]
    if not nearby:
        yield right
        return
    if right - left <= FLIP_LOG_TOL:
        raise _FlipSearchIncomplete
    middle = (left + right) / 2
    yield from _refine_flip_mesh(left, middle, nearby)
    yield from _refine_flip_mesh(middle, right, nearby)


def _brent_flip(function: Callable[[float], float], a: float, b: float, fa: float, fb: float) -> float:
    """Refine a strict sign bracket with inverse quadratic interpolation or bisection."""
    if abs(fa) < abs(fb):
        a, b, fa, fb = b, a, fb, fa
    c, fc, d = a, fa, a
    bisected = True
    for _ in range(96):
        if fb == 0 or abs(b - a) <= FLIP_LOG_TOL:
            return b
        if fa != fc and fb != fc:
            step = (a * (fb / (fa - fb)) * (fc / (fa - fc))
                    + b * (fa / (fb - fa)) * (fc / (fb - fc))
                    + c * (fa / (fc - fa)) * (fb / (fc - fb)))
        else:
            step = b - (b - a) * (fb / (fb - fa))
        limit = (3 * a + b) / 4
        previous = abs(b - c) if bisected else abs(c - d)
        bisected = (not min(limit, b) < step < max(limit, b)
                    or abs(step - b) >= previous / 2 or previous <= FLIP_LOG_TOL)
        if bisected:
            step = (a + b) / 2
        value = function(step)
        if value == 0:
            return step
        d, c, fc = c, b, fb
        if (fa > 0) != (value > 0):
            b, fb = step, value
        else:
            a, fa = step, value
        if abs(fa) < abs(fb):
            a, b, fa, fb = b, a, fb, fa
    raise _FlipSearchIncomplete


def _flip_probe_points(search: _FlipSearch, coarse: List[float]) -> List[float]:
    features = [(center - FLIP_FEATURE_WIDTHS * width, center + FLIP_FEATURE_WIDTHS * width, width / 2)
                for center, width, net, _ in search.kernels if net != 0]
    points = [coarse[0]]
    search.sample(coarse[0])
    for left, right in zip(coarse, coarse[1:]):
        for point in _refine_flip_mesh(left, right, features):
            search.sample(point)
            points.append(point)
    # Separate close crossings when a lobe has the same sign at both mesh ends.
    extrema = []
    for left, right in zip(points, points[1:]):
        a, b = search.sample(left), search.sample(right)
        if (a.sign(search.tail_floor) == b.sign(search.tail_floor)
                and max(a.gross, b.gross) > search.tail_floor
                and min(a.slope, b.slope) < 0 < max(a.slope, b.slope)):
            extrema.append(_brent_flip(lambda x: search.sample(x).slope, left, right, a.slope, b.slope))
    return sorted(points + extrema)


def _validate_flip(search: _FlipSearch, root: float, left: float, right: float, right_sign: int) -> bool:
    at_root = search.sample(root)
    if at_root.gross <= search.tail_floor:
        return False
    if abs(at_root.net) > FLIP_RESIDUAL_FRACTION * at_root.gross:
        raise _FlipSearchIncomplete
    for edge, expected in ((left, -right_sign), (right, right_sign)):
        for power in range(7, -1, -1):
            sign = search.sample(root + (edge - root) / (2 ** power)).sign(search.tail_floor)
            if sign:
                break
        if sign != expected:
            raise _FlipSearchIncomplete
    return True


def find_gamma_flip(contracts: List[GexContract], spot: float, r_of: Callable[[float], float], q: float) -> Dict[str, Any]:
    """Find material sign changes within the search range and select the nearest upward crossing."""
    result: Dict[str, Any] = {"status": "no_data", "price": None, "grid_sign": None, "crossings": []}
    if not math.isfinite(spot) or spot <= 0:
        return result
    kernels = _flip_kernels(contracts, spot, r_of, q)
    if not kernels:
        return result
    steps = round(FLIP_RANGE_PCT / FLIP_STEP_PCT)
    coarse = [math.log1p(i * FLIP_STEP_PCT) for i in range(-steps, steps + 1)]
    search = _FlipSearch(kernels, coarse[0], coarse[-1])
    crossings = result['crossings']
    previous = None
    signs = set()
    try:
        for x in _flip_probe_points(search, coarse):
            sample = search.sample(x)
            sign = sample.sign(search.tail_floor)
            if not sign:
                continue
            signs.add(sign)
            if previous and previous[2] != sign:
                left, net, _ = previous
                root = _brent_flip(lambda pos: search.sample(pos).net, left, x, net, sample.net)
                if _validate_flip(search, root, left, x, sign):
                    crossings.append({"price": spot * math.exp(root),
                                      "direction": "neg_to_pos" if sign > 0 else "pos_to_neg"})
            previous = (x, sample.net, sign)
    except _FlipSearchIncomplete:
        result['status'] = 'search_incomplete'
        return result
    upward = [row['price'] for row in crossings if row['direction'] == 'neg_to_pos']
    if upward:
        price = min(upward, key=lambda p: abs(p - spot))
        return dict(result, status="found", price=round(price, 4) or price, grid_sign="crosses_neg_to_pos")
    signs_to_label = {(): "all_zero", (1,): "all_positive", (-1,): "all_negative", (-1, 1): "mixed"}
    grid_sign = "pos_to_neg_only" if crossings else signs_to_label[tuple(sorted(signs))]
    return dict(result, status="no_neg_to_pos", grid_sign=grid_sign)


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
            if not math.isfinite(dte) or dte <= 0 or dte > DEFAULT_EXPIRY_WINDOW_DAYS:
                continue
            key, t = ("dte", dte), dte / 365.0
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


def solved_legs(rows, spot, now, rates):
    """Return baseline contract, signed dollar exposure and signed gamma multiplier."""
    contracts = _evaluate(rows, spot, now, rates, None)["contracts"]
    return {(c.expiry, c.strike, c.cp): (
        c, _gex_of(c, spot, rates.get_rate, 0.0),
        (1 if c.cp == "C" else -1) * c.oi * CONTRACT_MULTIPLIER * spot * spot * MOVE_PCT,
    ) for c in contracts}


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
    out = summarize(ev["contracts"], spot, ev["rates"], 0.0, valuation=now)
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
