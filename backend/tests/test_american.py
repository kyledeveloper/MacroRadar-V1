import math
import unittest

from radar.core.american import gamma


def _call(spot, strike, time, rate, vol):
    if spot <= 0:
        return 0.0
    width = vol * math.sqrt(time)
    d1 = (math.log(spot / strike) + rate * time) / width + width / 2
    cdf = lambda z: math.erfc(-z / math.sqrt(2)) / 2
    return spot * cdf(d1) - strike * math.exp(-rate * time) * cdf(d1 - width)


def _one_dividend_call(spot, strike, time, rate, vol, ex, pay, amount):
    # With a positive rate and one cash dividend, optimal exercise can only
    # occur immediately before ex-date or at expiry. Integrate over ex-date.
    cash = amount * math.exp(-rate * (pay - ex))
    dz = 0.002
    total = 0.0
    for j in range(-4000, 4000):
        z = (j + 0.5) * dz
        pre = spot * math.exp((rate - vol * vol / 2) * ex + vol * math.sqrt(ex) * z)
        continuation = _call(pre - cash, strike, time - ex, rate, vol)
        total += max(pre - strike, continuation) * math.exp(-z * z / 2)
    return total * dz * math.exp(-rate * ex) / math.sqrt(2 * math.pi)


def _reference_put(spot, strike, time, rate, vol, steps=1000):
    # Standard binomial rollback without a log-grid dividend interpolation.
    dt = time / steps
    up = math.exp(vol * math.sqrt(dt))
    down = 1 / up
    chance = (math.exp(rate * dt) - down) / (up - down)
    discount = math.exp(-rate * dt)
    prices = [spot * down**steps * (up / down)**j for j in range(steps + 1)]
    values = [max(0.0, strike - stock) for stock in prices]
    for layer in range(steps - 1, -1, -1):
        for j in range(layer + 1):
            prices[j] /= down
            hold = discount * ((1 - chance) * values[j] + chance * values[j + 1])
            values[j] = max(strike - prices[j], hold)
        if layer == 2:
            left = (values[1] - values[0]) / (prices[1] - prices[0])
            right = (values[2] - values[1]) / (prices[2] - prices[1])
            curvature = 2 * (right - left) / (prices[2] - prices[0])
    return values[0], curvature


class AmericanGammaTests(unittest.TestCase):
    def test_no_dividend_call_matches_closed_form(self):
        spot, strike, time, rate, vol = 100, 101, .20, .035, .24
        mid = _call(spot, strike, time, rate, vol)
        width = vol * math.sqrt(time)
        d1 = (math.log(spot / strike) + rate * time) / width + width / 2
        expected = math.exp(-d1 * d1 / 2) / (math.sqrt(2 * math.pi) * spot * width)
        self.assertAlmostEqual(gamma("C", spot, strike, time, rate, mid, []), expected, delta=.0007)

    def test_cash_dividend_call_matches_independent_quadrature(self):
        strike, time, rate, vol = 98, .24, .05, .25
        ex, pay, amount = .08, .18, 4.5

        def ref(spot):
            return _one_dividend_call(spot, strike, time, rate, vol, ex, pay, amount)

        mid = ref(100)
        expected = (ref(100.25) + ref(99.75) - 2 * mid) / .25**2
        result = gamma("C", 100, strike, time, rate, mid, [(ex, pay, amount)])
        self.assertAlmostEqual(result, expected, delta=.0014)

    def test_early_exercise_put_matches_independent_binomial_tree(self):
        spot, strike, time, rate, vol = 100, 105, .35, .08, .22
        mid, expected = _reference_put(spot, strike, time, rate, vol)
        self.assertAlmostEqual(gamma("P", spot, strike, time, rate, mid, []), expected, delta=.001)

    def test_rejects_curvature_that_changes_materially_with_resolution(self):
        with self.assertRaisesRegex(ValueError, "gamma did not converge"):
            gamma("P", 100, 115, .08, .04, 15.552069335814931, [(.032, .032, .7)])

    def test_put_gamma_uses_its_own_quote(self):
        narrow = gamma("P", 100, 100, .25, .04, 3.6, [])
        wide = gamma("P", 100, 100, .25, .04, 7.8, [])
        self.assertGreater(narrow, 1.7 * wide)

    def test_rejects_nonidentifiable_iv_and_invalid_events(self):
        for mid, dividends in [(10, []), (9.9, []), (float("nan"), []),
                               (12, [(.1, .09, 2)]), (12, [(.3, .31, 2)]),
                               (12, [(.1, .2, 120)])]:
            with self.subTest(mid=mid, dividends=dividends), self.assertRaises(ValueError):
                gamma("C", 100, 90, .25, .04, mid, dividends)
