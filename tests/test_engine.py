import unittest
from routes.engine import NoFuelPlan, OriginPriceUnavailable, baseline_plan, validate_fuel_plan, estimated_consumed_cost, initial_fuel_price, optimize, project_stations


def station(mile, price, name='station'):
    return {'mile': mile, 'price': price, 'name': name, 'lat': 0, 'lon': 0}


class OptimizerTests(unittest.TestCase):
    def test_initial_price_uses_nearest_center_then_lowest_price(self):
        origin = {'lat': 40, 'lon': -88}
        samples = [
            {'lat': 40, 'lon': -88, 'price': 4.0, 'name': 'A', 'city': 'C', 'state': 'IL'},
            {'lat': 40, 'lon': -88, 'price': 3.0, 'name': 'B', 'city': 'C', 'state': 'IL'},
            {'lat': 41, 'lon': -88, 'price': 1.0, 'name': 'C', 'city': 'D', 'state': 'IL'},
        ]
        source = initial_fuel_price(origin, samples)
        self.assertEqual(source['station_name'], 'B')
        self.assertEqual(source['price_per_gallon'], 3.0)
        self.assertEqual(source['estimated_city_distance_miles'], 0)
        with self.assertRaises(NoFuelPlan):
            initial_fuel_price(origin, [])

    def test_consumed_value_distinguishes_initial_tank_purchase(self):
        self.assertEqual(estimated_consumed_cost(0, 3.399, 169.95), 0)
        self.assertEqual(estimated_consumed_cost(100, 3, 150), 30)
        self.assertEqual(estimated_consumed_cost(250, 3.399, 169.95), 84.98)
        self.assertEqual(estimated_consumed_cost(500, 3.399, 169.95), 169.95)
        self.assertEqual(estimated_consumed_cost(600, 3.399, 200.25), 200.25)

    def test_replay_accounts_for_explicit_access_legs(self):
        with self.assertRaises(NoFuelPlan):
            validate_fuel_plan(600, [{'mile': 498, 'approach_miles': 4, 'gallons': 10}])
        with self.assertRaises(NoFuelPlan):
            validate_fuel_plan(600, [{'mile': 400, 'gallons': 51}])
        self.assertAlmostEqual(validate_fuel_plan(600, [{'mile': 400, 'gallons': 10}]), 0)

    def test_baseline_is_feasible_and_reports_cost(self):
        candidates = [station(400, 4), station(800, 3)]
        self.assertEqual(baseline_plan(1100, candidates, 3), {'total_purchase_cost_usd': 370.0, 'stop_count': 2})

    def test_starting_price_is_bounded(self):
        far = [{'lat': 45, 'lon': -120, 'price': 3, 'name': 'far', 'city': 'far', 'state': 'OR'}]
        with self.assertRaises(OriginPriceUnavailable):
            initial_fuel_price({'lat': 21.3069, 'lon': -157.8583}, far)

    def test_origin_limit_near_25_mile_boundary(self):
        import math
        def at_distance(miles):
            return {'lat': math.degrees(miles / 3958.8), 'lon': 0, 'price': 3,
                    'name': 'station', 'city': 'City', 'state': 'IL'}
        self.assertLess(initial_fuel_price({'lat': 0, 'lon': 0}, [at_distance(24.999)])['estimated_city_distance_miles'], 25.01)
        with self.assertRaises(OriginPriceUnavailable):
            initial_fuel_price({'lat': 0, 'lon': 0}, [at_distance(25.001)])

    def test_fractional_mile_purchase_and_balance(self):
        stops, total, remaining = optimize(650.5, [station(400.25, 2)], 3)
        self.assertAlmostEqual(stops[0]['gallons'], 15.05, places=8)
        self.assertEqual(total, 180.1)
        self.assertEqual(remaining, 0)
        self.assertAlmostEqual(validate_fuel_plan(650.5, stops), 0, places=6)

    def test_decimal_gallons_round_half_up_at_exact_boundary(self):
        from decimal import Decimal
        stops, total, _ = optimize(550, [{'mile':400.2, 'price':Decimal('2.759')}], 3)
        self.assertEqual(stops[0]['gallons'], 5.0)
        self.assertEqual(stops[0]['cost'], 13.80)
        self.assertEqual(total, 163.80)

    def test_receipts_round_half_up(self):
        stops, total, _ = optimize(600, [station(400, 2.0005)], 3)
        self.assertEqual(stops[0]['cost'], 20.01)
        self.assertEqual(total, 170.01)

    def test_short_trip_counts_initial_tank(self):
        stops, cost, remaining = optimize(100, [], 3)
        self.assertEqual(stops, [])
        self.assertEqual(cost, 150)
        self.assertEqual(remaining, 40)

    def test_buy_enough_to_next_cheaper_then_destination(self):
        stops, cost, remaining = optimize(1100, [station(400, 4), station(800, 3)], 3)
        self.assertEqual([s['mile'] for s in stops], [400, 800])
        self.assertEqual([s['gallons'] for s in stops], [30, 30])
        self.assertEqual(cost, 360)
        self.assertEqual(remaining, 0)

    def test_fill_when_no_cheaper_is_reachable(self):
        stops, cost, remaining = optimize(1200, [station(400, 2), station(850, 4)], 3)
        self.assertEqual([s['gallons'] for s in stops], [40, 30])
        self.assertEqual(cost, 350)
        self.assertEqual(remaining, 0)

    def test_equal_price_same_location_tie_breaks_by_station_id(self):
        high = {**station(400, 3), 'id': '20'}
        low = {**station(400, 3), 'id': '10'}
        stops, _, _ = optimize(700, [high, low], 3)
        self.assertEqual(stops[0]['id'], '10')

    def test_range_boundaries(self):
        self.assertEqual(optimize(500, [], 3)[0], [])
        with self.assertRaises(NoFuelPlan):
            optimize(500.01, [], 3)
        stops, _, remaining = optimize(500.01, [station(500, 3)], 3)
        self.assertEqual(len(stops), 1)
        self.assertAlmostEqual(remaining, 0)

    def test_missing_reachable_station(self):
        with self.assertRaises(NoFuelPlan):
            optimize(1001, [station(501, 2)], 3)

    def test_same_location_uses_lowest_price(self):
        stops, cost, _ = optimize(700, [station(400, 2), station(400, 5)], 3)
        self.assertEqual(stops[0]['price'], 2)
        self.assertEqual(cost, 190)

    def test_projection_uses_along_route_and_excludes_far_cities(self):
        nearby = {'lat': 0, 'lon': 1, 'price': 3}
        far = {'lat': 2, 'lon': 1, 'price': 3}
        result = project_stations([[0, 0], [2, 0]], 200, [nearby, far])
        self.assertEqual(len(result), 1)
        self.assertAlmostEqual(result[0]['mile'], 100)

    def test_projection_preserves_city_location_and_route_point(self):
        city = {'lat': 40.04, 'lon': -99.5, 'price': 3}
        route = [[-100, 40], [-99, 40], [-99, 41]]
        stop, = project_stations(route, 150, [city])
        self.assertEqual(stop['route_point'], [-99.5, 40])
        self.assertEqual((stop['lon'], stop['lat']), (-99.5, 40.04))
        self.assertAlmostEqual(stop['offset_miles'], 2.76)


if __name__ == '__main__':
    unittest.main()
