"""Compare greedy plans against an independent exhaustive discrete-fuel model."""
import random
import unittest
from routes.engine import NoFuelPlan, optimize


def exhaustive(distance, prices):
    # One unit = 100 miles = 10 gallons. State: (position, fuel) -> cost.
    states = {(0, 5): 0}
    for pos in range(distance):
        current = {fuel: cost for (where, fuel), cost in states.items() if where == pos}
        for fuel, cost in current.items():
            max_buy = 5-fuel if pos in prices else 0
            for buy in range(max_buy+1):
                if fuel+buy == 0:
                    continue
                key = (pos+1, fuel+buy-1)
                new_cost = cost + buy*10*prices.get(pos, 0)
                states[key] = min(states.get(key, float('inf')), new_cost)
    return min((cost for (where, _), cost in states.items() if where == distance), default=None)


class OptimalityTests(unittest.TestCase):
    def test_greedy_against_exhaustive_plans(self):
        checked = 0
        rng = random.Random(713)
        for distance in range(6, 10):
            for _ in range(1500):
                values = [rng.choice((0, 2, 3, 5)) for _ in range(distance-1)]
                prices = {i+1: price for i, price in enumerate(values) if price}
                expected = exhaustive(distance, prices)
                stations = [{'mile': p*100, 'price': price} for p, price in prices.items()]
                if expected is None:
                    with self.assertRaises(NoFuelPlan):
                        optimize(distance*100, stations, 3)
                else:
                    _, cost, _ = optimize(distance*100, stations, 3)
                    self.assertEqual(cost, 150+expected, (distance, prices))
                checked += 1
        self.assertEqual(checked, 6000)


def minimum_unrounded_cost(distance, stations):
    """Price each mile independently for a prepaid departure at $3.399/gallon.

    After mile 500, only purchases within the previous 500 miles can supply
    a mile of travel. Assigning every mile its cheapest such source respects
    capacity since carried fuel can cover at most the next 500 miles. The
    eligible set changes only at a station or 500 miles after one.
    """
    from itertools import pairwise
    boundaries = {500, distance}
    for station in stations:
        for mile in (station['mile'], station['mile'] + 500):
            if 500 < mile < distance:
                boundaries.add(mile)
    total = 50 * 3.399
    for start, end in pairwise(sorted(boundaries)):
        midpoint = (start + end) / 2
        price = min((s['price'] for s in stations if midpoint - 500 <= s['mile'] <= midpoint),
                    default=None)
        if price is None:
            return None
        total += price * (end - start) / 10
    return total


class FractionalOptimalityTests(unittest.TestCase):
    def test_fractional_distances_and_prices(self):
        from routes.engine import _optimize
        rng = random.Random(31)
        for case in range(10_000):
            distance = rng.uniform(501, 3500)
            stations = [{'mile': rng.uniform(.01, distance - .01), 'price': rng.randint(25, 47) / 10}
                        for _ in range(rng.randint(1, 47))]
            expected = minimum_unrounded_cost(distance, stations)
            if expected is None:
                with self.assertRaises(NoFuelPlan, msg=f'case {case}'):
                    optimize(distance, stations, 3.399)
                continue
            stops, total, left = optimize(distance, stations, 3.399)
            self.assertEqual(left, 0)
            receipts = 16995 + sum(round(s['cost'] * 100) for s in stops)
            self.assertEqual(round(total * 100), receipts)
            actual = 169.95 + sum(s['price'] * s['gallons'] for s in stops)
            if abs(actual - expected) > 1e-7:
                # Omitting a zero-cent receipt may change the unrounded cost.
                raw, before, _ = _optimize(distance, stations, 3.399)
                self.assertLess(len(stops), len(raw))
                self.assertLessEqual(total, before)
                self.assertTrue(any(s['cost'] == 0 for s in raw))
                actual = 169.95 + sum(s['price'] * s['gallons'] for s in raw)
            self.assertAlmostEqual(actual, expected, delta=1e-7, msg=f'case {case}')
