"""Do not guess when multiple Census places share a normalized name/state."""
import unittest
from scripts.build_census_places import build


class CensusPlacesTests(unittest.TestCase):
    def test_ambiguous_names_are_excluded(self):
        rows = [
            {'NAME':'Same town','USPS':'IL','INTPTLAT':'40','INTPTLONG':'-88'},
            {'NAME':'Same village','USPS':'IL','INTPTLAT':'41','INTPTLONG':'-89'},
            {'NAME':'Unique CDP','USPS':'IL','INTPTLAT':'42','INTPTLONG':'-90'},
        ]
        result = build(rows)
        self.assertEqual(result['ambiguous_keys_excluded'], 1)
        self.assertEqual(result['places'], [['unique', 'IL', 'Unique', 42.0, -90.0]])
