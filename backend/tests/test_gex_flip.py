import math
import unittest
from unittest.mock import patch

from radar.core.gex import GexContract, contract_gex, find_gamma_flip


class GammaFlipTests(unittest.TestCase):
    def setUp(self):
        self.t = 1 / 8760
        self.iv = .1
        self.width = self.iv * math.sqrt(self.t)

    def book(self, sides, iv=None):
        return [GexContract(cp, strike, iv or self.iv, self.t, oi, '2026-12-24')
                for cp, strike, oi in sides]

    @staticmethod
    def scan(contracts, spot=100):
        return find_gamma_flip(contracts, spot, lambda _: 0, 0)

    @staticmethod
    def exposure(contracts, price):
        legs = [contract_gex(c.cp, price, c.strike, c.iv, c.t, c.oi, 0, 0) for c in contracts]
        return math.fsum(legs), math.fsum(map(abs, legs))

    def assert_crossing(self, contracts, crossing, expected_price, direction):
        self.assertEqual(crossing['direction'], direction)
        price = crossing['price']
        self.assertAlmostEqual(price, expected_price, places=7)
        net, gross = self.exposure(contracts, price)
        self.assertGreater(gross, 0)
        self.assertLess(abs(net) / gross, 1e-9)
        left, _ = self.exposure(contracts, price - 1e-5)
        right, _ = self.exposure(contracts, price + 1e-5)
        signs = (-1, 1) if direction == 'neg_to_pos' else (1, -1)
        self.assertGreater(left * signs[0], 0)
        self.assertGreater(right * signs[1], 0)

    def test_distant_underflow_keeps_only_the_downward_crossing(self):
        iv = .2
        contracts = self.book([('C', 99, 100), ('P', 101, 100)], iv=iv)
        self.assertEqual(self.exposure(contracts, 115), (0, 0))
        result = self.scan(contracts)
        self.assertEqual(result['status'], 'no_neg_to_pos')
        self.assertEqual(result['grid_sign'], 'pos_to_neg_only')
        self.assertIsNone(result['price'])
        self.assertEqual(len(result['crossings']), 1)
        expected = math.sqrt(99 * 101) * math.exp(-iv ** 2 * self.t / 2)
        self.assert_crossing(contracts, result['crossings'][0], expected, 'pos_to_neg')

    def test_two_crossings_inside_one_coarse_interval(self):
        strike = 100.25
        half_gap = .0025
        contracts = self.book([('P', strike * math.exp(-half_gap), 100),
                               ('C', strike, 100), ('P', strike * math.exp(half_gap), 100)])
        offset = self.width ** 2 / half_gap * math.acosh(math.exp(half_gap ** 2 / (2 * self.width ** 2)) / 2)
        center = strike * math.exp(-self.width ** 2 / 2)
        result = self.scan(contracts)
        self.assertEqual(result['status'], 'found')
        self.assertEqual(result['price'], round(center * math.exp(-offset), 4))
        self.assertEqual(len(result['crossings']), 2)
        self.assert_crossing(contracts, result['crossings'][0], center * math.exp(-offset), 'neg_to_pos')
        self.assert_crossing(contracts, result['crossings'][1], center * math.exp(offset), 'pos_to_neg')

    def test_flat_and_insignificant_tail_regions_have_no_flip(self):
        balanced = self.scan(self.book([('C', 100, 100), ('P', 100, 100)]))
        self.assertEqual(balanced['grid_sign'], 'all_zero')
        self.assertEqual(balanced['crossings'], [])
        for iv in (.1, .01):
            separated = self.scan(self.book([('P', 99, 100), ('C', 101, 100)], iv=iv))
            self.assertEqual(separated['status'], 'no_neg_to_pos')
            self.assertIsNone(separated['price'])
            self.assertEqual(separated['crossings'], [])

    def test_extremum_exposes_a_shallow_lobe_between_mesh_points(self):
        width = .05
        iv = width / math.sqrt(self.t)
        center = 100.25
        strike = center * math.exp(width ** 2 / 2)
        half_gap = width * math.sqrt(2 * math.log(2))
        puts = [('P', strike * math.exp(delta), 1_000_000) for delta in (-half_gap, half_gap)]
        tangent = self.scan(self.book([*puts, ('C', strike, 1_000_000)], iv=iv))
        self.assertEqual(tangent['crossings'], [])

        contracts = self.book([*puts, ('C', strike, 1_000_001)], iv=iv)
        offset = width ** 2 / half_gap * math.acosh(1.000001)
        result = self.scan(contracts)
        self.assertEqual(len(result['crossings']), 2)
        self.assert_crossing(contracts, result['crossings'][0], center * math.exp(-offset), 'neg_to_pos')
        self.assert_crossing(contracts, result['crossings'][1], center * math.exp(offset), 'pos_to_neg')

    def test_nearest_upward_crossing_is_selected(self):
        sides = [('P', 97, 100), ('C', 98, 100), ('P', 101, 100), ('C', 102, 100)]
        result = self.scan(self.book(sides, iv=.25))
        self.assertEqual([row['direction'] for row in result['crossings']],
                         ['neg_to_pos', 'pos_to_neg', 'neg_to_pos'])
        self.assertEqual(result['price'], round(result['crossings'][-1]['price'], 4))

    def test_evaluation_budget_withholds_price(self):
        contracts = self.book([('P', 99, 100), ('C', 101, 100)], iv=.3)
        self.assertEqual(self.scan(contracts)['status'], 'found')
        with patch('radar.core.gex.FLIP_EVAL_BUDGET', 81):
            result = self.scan(contracts)
        self.assertEqual(result['status'], 'search_incomplete')
        self.assertIsNone(result['price'])
