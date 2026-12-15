import tempfile
import unittest
from pathlib import Path
from routes.engine import _price_medians, _price_rows


class MedianTests(unittest.TestCase):
    def test_national_median_excludes_non_us_rows_and_duplicates(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'prices.csv'
            file.write_text('State,Retail Price\nCA,4\nCA,6\nIL,2\nCA,4\nON,100\n', encoding='utf-8')
            rows, unmatched = _price_rows(file)
            self.assertEqual(unmatched, 0)
            states, national = _price_medians(rows, {'CA', 'IL'})
            self.assertEqual(states['CA'], 5)
            self.assertEqual(national, 4)
            self.assertNotIn('ON', states)
