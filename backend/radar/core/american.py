"""American option gamma from a recombining log-price cash-dividend tree."""

import math


_MIN_IV = .01
_MAX_IV = 5.0
_GRIDS = (40, 80)
_GAMMA_REL_TOL = .12


def _schedule(dividends, rate, expiry):
    events = {}
    for ex, paid, amount in dividends:
        if not all(map(math.isfinite, (ex, paid, amount))) or not 0 < ex <= expiry or paid < ex or amount <= 0:
            raise ValueError("invalid dividend event")
        events[ex] = events.get(ex, 0.0) + amount * math.exp(-rate * (paid - ex))
    return sorted(events.items())


def _segments(events, expiry, steps, width, volatility, rate):
    result = []
    start = 0.0
    for end, cash in events + ([] if events and events[-1][0] == expiry else [(expiry, 0.0)]):
        count = max(1, math.ceil(steps * (end - start) / expiry))
        dt = (end - start) / count
        jump_mass = volatility**2 * dt / width**2
        # Center each layer so the discounted stock remains a martingale.
        drift = rate * dt - math.log1p(2 * jump_mass * math.sinh(width / 2)**2)
        result.append((end, cash, count, dt, drift, jump_mass / 2, math.exp(-rate * dt)))
        start = end
    return result


def _cash_jump(values, stocks, cash, width, sign, strike, zero_value):
    pre_values = []
    for stock in stocks:
        after = stock - cash
        if after <= stocks[0]:
            continuation = zero_value + max(0.0, after) / stocks[0] * (values[0] - zero_value)
        else:
            i = min(len(stocks) - 2, int(math.log(after / stocks[0]) / width))
            weight = (after - stocks[i]) / (stocks[i + 1] - stocks[i])
            continuation = values[i] + weight * (values[i + 1] - values[i])
        pre_values.append(max(continuation, sign * (stock - strike)))
    return pre_values


def _tree(sign, spot, strike, expiry, rate, events, volatility, steps):
    width = volatility * math.sqrt(3 * expiry / steps)
    radius = math.ceil(8 * math.sqrt(steps / 3)) + 4
    segments = _segments(events, expiry, steps, width, volatility, rate)
    log_center = math.log(spot) + sum(count * drift for _, _, count, _, drift, _, _ in segments)
    offsets = [math.exp(j * width) for j in range(-radius, radius + 1)]
    stocks = [math.exp(log_center) * x for x in offsets]
    values = [max(0.0, sign * (stock - strike)) for stock in stocks]

    for end, cash, count, dt, drift, jump, discount in reversed(segments):
        if cash:
            zero_value = strike * math.exp(max(0.0, -rate) * (expiry - end)) if sign < 0 else 0.0
            values = _cash_jump(values, stocks, cash, width, sign, strike, zero_value)
        tail_weight = jump * discount
        center_weight = (1 - 2 * jump) * discount
        for step in range(1, count + 1):
            log_center -= drift
            center = math.exp(log_center)
            continuation = [
                tail_weight * (up + down) + center_weight * here
                for down, here, up in zip(values, values[1:], values[2:])
            ]
            if sign < 0 or rate < 0:
                continuation = [
                    max(value, sign * (center * offset - strike))
                    for value, offset in zip(continuation, offsets[1:])
                ]
            # The outer tails are at least eight total standard deviations away.
            remaining = expiry - end + step * dt
            if sign > 0:
                lower = 0.0
                strike_floor = strike * math.exp(-max(0.0, rate) * remaining)
                upper = max(0.0, center * offsets[-1] - strike_floor)
            else:
                strike_ceiling = strike * math.exp(max(0.0, -rate) * remaining)
                lower = max(0.0, strike_ceiling - center * offsets[0])
                upper = 0.0
            values = [lower, *continuation, upper]
        if end != segments[0][0]:
            stocks = [math.exp(log_center) * x for x in offsets]

    center_value = values[radius]
    lower_step = -spot * math.expm1(-width)
    upper_step = spot * math.expm1(width)
    left_delta = (center_value - values[radius - 1]) / lower_step
    right_delta = (values[radius + 1] - center_value) / upper_step
    return center_value, 2 * (right_delta - left_delta) / (lower_step + upper_step)


def _solve(mid, tolerance, evaluate, guess):
    lo, hi = _MIN_IV, _MAX_IV
    lo_price, _ = evaluate(lo)
    hi_price, _ = evaluate(hi)
    if not lo_price + tolerance < mid < hi_price - tolerance:
        raise ValueError("midpoint does not identify a bracketed American IV")
    for _ in range(30):
        price, curvature = evaluate(guess)
        error = price - mid
        if abs(error) <= tolerance:
            return guess, curvature
        if error < 0:
            lo, lo_price = guess, price
        else:
            hi, hi_price = guess, price
        # Safeguard the secant step when early exercise flattens the price.
        fraction = (mid - lo_price) / (hi_price - lo_price)
        guess = lo + (hi - lo) * min(.85, max(.15, fraction))
    raise ValueError("American IV solve did not converge")


def gamma(cp, spot, strike, t, r, mid, dividends):
    """Reprice a side at its own midpoint and return converged spot gamma.

    Each event is (ex time, payment time, amount), with times in years from
    valuation. Its ex-date jump uses the discounted value of the payment.
    """
    if cp not in ("C", "P") or not all(map(math.isfinite, (spot, strike, t, r, mid))):
        raise ValueError("invalid American option inputs")
    if min(spot, strike, t, mid) <= 0:
        raise ValueError("invalid American option inputs")
    sign = 1 if cp == "C" else -1
    tolerance = min(spot, strike) * 1e-7
    if mid <= max(0.0, sign * (spot - strike)) + tolerance:
        raise ValueError("midpoint at or below intrinsic")
    try:
        events = _schedule(dividends, r, t)
        if sum(cash * math.exp(-r * ex) for ex, cash in events) >= spot:
            raise ValueError("dividend schedule exhausts spot")
        if mid >= (spot if sign > 0 else strike * math.exp(max(0.0, -r) * t)):
            raise ValueError("midpoint at or above the American option bound")
        guess = .25
        results = []
        for steps in _GRIDS:
            def evaluate(volatility):
                return _tree(sign, spot, strike, t, r, events, volatility, steps)

            guess, curvature = _solve(mid, tolerance, evaluate, guess)
            results.append(curvature)
    except (OverflowError, ZeroDivisionError) as exc:
        raise ValueError("American tree exceeded its numeric range") from exc

    coarse, fine = results
    if not all(math.isfinite(value) and value > 0 for value in results):
        raise ValueError("nonpositive or nonfinite American gamma")
    if abs(fine - coarse) > _GAMMA_REL_TOL * max(fine, coarse):
        raise ValueError("American gamma did not converge across grids")
    return fine
