import unittest

from electronics import respond
from ranking_adapter import eligible


def product(item_id, price):
    return dict(item_id=item_id, category='headphones', price_usd=price, title=item_id, attributes={})


class PriceRangeTest(unittest.TestCase):
    catalog = dict(products={str(i): product(str(i), price)
                            for i, price in enumerate((None, 99, 100, 101, 150, 151))},
                   evidence={}, by_item={}, categories=['headphones', 'keyboard'],
                   labels={}, release_id='test')

    def turn(self, patch, previous=None):
        state, result = respond('test', previous, self.catalog, None, query_patch=patch)
        return state, result

    def test_strict_and_inclusive_lower_boundary(self):
        for op, expected in [('gt', ['3', '4', '5']), ('gte', ['2', '3', '4'])]:
            with self.subTest(op=op):
                state, reply = self.turn(dict(category='headphones', min_price_usd=100, min_price_op=op))
                self.assertEqual(reply['status'], 'ok')
                actual = [c['item_id'] for c in reply['cards']]
                self.assertEqual(actual, expected)
                self.assertFalse(eligible(self.catalog['products']['0'], state))

    def test_range_conflict_preserves_prior_bounds(self):
        state, _ = self.turn(dict(category='headphones', scenario='commuting',
                                  min_price_usd=100, min_price_op='gt'))
        state, reply = self.turn(dict(budget_usd=150, budget_op='lte'), state)
        self.assertEqual([p['item_id'] for p in reply['cards']], ['3', '4'])
        conflict, reply = self.turn(dict(budget_usd=80, budget_op='lt'), state)
        self.assertEqual(reply['status'], 'price_conflict')
        self.assertEqual(reply['cards'], [])
        self.assertEqual((conflict['min_price_usd'], conflict['budget_usd'], conflict['scenario']),
                         (100, 150, 'commuting'))
        fixed, reply = self.turn(dict(budget_usd=130, budget_op='lte'), conflict)
        self.assertEqual(reply['status'], 'ok')
        self.assertEqual([p['item_id'] for p in reply['cards']], ['3'])
        self.assertNotIn('price_conflict', fixed)
