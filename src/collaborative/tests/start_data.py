import unittest
from data_pipeline import build_catalog


class DataStart(unittest.TestCase):
    def test_accessory_excluded(self):
        metadata = [
            {"parent_asin": "a", "title": "Bluetooth wireless earbuds", "price": 79},
            {"parent_asin": "b", "title": "Protective case for wireless earbuds", "price": 12},
        ]
        catalog = build_catalog(metadata, [])
        self.assertEqual(["a"], [p["parent_asin"] for p in catalog["products"]])
