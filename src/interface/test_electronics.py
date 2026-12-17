import unittest
from electronics import load_catalog, respond


class ElectronicsFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = load_catalog()

    def turn(self, patch, previous=None):
        def complete(task, payload):
            if task == 'parse':
                return patch
            raise ValueError('Use verified excerpts in this test')
        return respond('test', previous, self.catalog, complete)

    def test_catalog_and_all_categories(self):
        self.assertEqual(len(self.catalog['categories']), 21)
        self.assertEqual(len(self.catalog['products']), 18329)
        for category in self.catalog['categories']:
            state, reply = self.turn({'category': category})
            self.assertEqual(state['category'], category)
            self.assertLessEqual(len(reply['cards']), 3)
            self.assertTrue(all(c['category'] == category for c in reply['cards']))

    def test_switch_and_confirm_budget(self):
        state, _ = self.turn({'category':'keyboard','budget_usd':60,'budget_op':'lt','number_pad':True,'preferences':['quiet']})
        state, reply = self.turn({'category':'headphones'}, state)
        self.assertEqual(reply['status'], 'clarification')
        self.assertEqual(reply['cards'], [])
        self.assertEqual(state['must'], [])
        self.assertEqual(state['preferences'], [])
        state, reply = self.turn({'budget_action':'keep'}, state)
        self.assertEqual(state['budget_usd'], 60)
        self.assertEqual(state['budget_op'], 'lt')
        self.assertTrue(all(c['price_usd'] < 60 for c in reply['cards']))
        self.assertNotIn('pending_budget', state)

    def test_explicit_new_budget_and_no_coverage(self):
        state, _ = self.turn({'category':'keyboard','budget_usd':60,'budget_op':'lte'})
        state, reply = self.turn({'category':'speakers','budget_usd':100,'budget_op':'lte'}, state)
        self.assertNotEqual(reply['status'], 'clarification')
        self.assertEqual(state['budget_usd'],100)
        _, reply = self.turn({'category':'gps'})
        self.assertEqual(reply['status'], 'no_coverage')

    def test_unknown_hard_requirement(self):
        _, reply = self.turn({'category':'speakers','unsupported_requirements':['waterproof']})
        self.assertEqual(reply['status'], 'clarification')
        self.assertEqual(reply['cards'], [])

    def test_reject_and_remove_pending_budget(self):
        state, _ = self.turn({'category':'keyboard','budget_usd':60,'budget_op':'lte'})
        state, _ = self.turn({'category':'headphones'}, state)
        state, reply = self.turn({'budget_action':'reject'}, state)
        self.assertEqual(reply['status'], 'clarification')
        state, reply = self.turn({'budget_action':'remove'}, state)
        self.assertIsNone(state['budget_usd'])
        self.assertNotIn('pending_budget',state)
        self.assertNotEqual(reply['status'],'clarification')

    def test_real_evidence_and_null_fields(self):
        _, reply = self.turn({'category':'earbuds','budget_usd':100,'budget_op':'lte'})
        for card in reply['cards']:
            self.assertIsNotNone(card['price_usd'])
            if card['quote']:
                evidence = self.catalog['evidence'][card['evidence_id']]
                self.assertEqual(evidence['item_id'],card['item_id'])
                self.assertEqual(evidence['raw_text'][evidence['start']:evidence['end']],card['quote'])
                if card['detail_asin']:
                    self.assertEqual(evidence['variant_asin'],card['detail_asin'])

    def test_short_explanation_and_evidence_separation(self):
        def complete(task,payload):
            if task == 'parse':
                return {'category':'keyboard','budget_usd':100,'budget_op':'lt'}
            return {'claims':[dict(item_id=r['item_id'],evidence_id=r['evidence_id'],scope=r['scope'],supports_user=True,
                                   reason='A review of this product reports a useful experience.') for r in payload['evidence']]}
        _, result=respond('keyboard',None,self.catalog,complete)
        self.assertEqual(len(result['recommendations']),len(result['cards']))
        for rec,card in zip(result['recommendations'],result['cards']):
            self.assertLessEqual(len(rec['reason'].split()),45)
            self.assertEqual(rec['item_id'],card['item_id'])
            self.assertTrue(card['evidence'])
            self.assertNotIn(card['evidence_id'], result['explanation'])

    def test_ranker_failure_is_not_empty_search(self):
        def broken(*args,**kwargs):
            raise TimeoutError('unavailable')
        state, result=respond('keyboard',None,self.catalog,lambda *a:{'category':'keyboard'}, ranker=broken)
        self.assertEqual(result['status'],'ranking_error')
        self.assertEqual(result['cards'],[])
