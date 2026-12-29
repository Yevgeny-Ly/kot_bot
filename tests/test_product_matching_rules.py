import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from product_matching_rules import expand_station_colors, matching_key


class StationMatchingTests(unittest.TestCase):
    def test_duo_max_orange_means_beige(self):
        names = expand_station_colors("Дуо Макс - ⚫️🟠")
        self.assertEqual(len(names), 2)
        self.assertIn(matching_key("Яндекс Станция Дуо Макс Бежевая"),
                      [matching_key(name) for name in names])
        self.assertIn(matching_key("Яндекс Станция Дуо Макс Черная"),
                      [matching_key(name) for name in names])
