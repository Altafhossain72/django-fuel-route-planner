"""Capture coverage of the selected policy on the five saved route examples."""
import unittest
from scripts.compare_corridors import compare


class CorridorTests(unittest.TestCase):
    def test_five_mile_policy_and_baseline_for_saved_routes(self):
        results = compare()
        self.assertEqual(len(results), 5)
        for result in results:
            with self.subTest(route=result['route']):
                policy = result['policies']['5']
                self.assertIsNotNone(policy)
                self.assertLessEqual(policy['cost_usd'], policy['baseline']['total_purchase_cost_usd'])
