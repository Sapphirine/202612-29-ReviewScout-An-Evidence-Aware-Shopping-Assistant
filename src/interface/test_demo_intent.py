"""Regression for the actual Demo routing and ranking boundary."""
import unittest

from demo_query import route


class DemoIntentTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.catalog = dict(categories={'keyboard','computers','cameras'}, labels={}, release_id='test',
            products={k:dict(item_id=k,category=k,title=k,price_usd=40,attributes={},detail_asin=None)
                      for k in ('keyboard','computers','cameras')}, evidence={})

    def rank(self, request, profile, config, *, limit):
        self.calls.append(request)
        return dict(items=[],eligible_count=0,release_id='test',personalization_status='anonymous',fallback_reason=None)

    def send(self,text,previous=None,complete=None):
        return route(text,previous,self.catalog,complete,ranker=self.rank)

    def test_price_replacement_and_conflict(self):
        q,_=self.send('Find a quiet keyboard under $80')
        q,r=self.send('make itb more than $100',q)
        self.assertEqual((q['min_price_usd'],q['budget_usd']),(100,None))
        self.assertEqual(r['ranking_request']['catalog_features'],{'quiet_typing':'preference'})
        q,r=self.send('make it under $50',q)
        self.assertEqual((q['min_price_usd'],q['budget_usd']),(None,50))
        count=len(self.calls)
        last,r=self.send('more than $100 and under $80',q)
        self.assertEqual(r['status'],'price_conflict')
        self.assertEqual(last['budget_usd'],50)
        self.assertEqual(len(self.calls),count)

    def test_full_restatement_and_switch(self):
        q,_=self.send('Find a quiet keyboard under $80 with a number pad')
        self.assertTrue(q['must'])
        kept,r=self.send('Find a quiet keyboard under $50 and keep the number pad',q)
        self.assertTrue(kept['must'])
        self.assertTrue(r['ranking_request']['must'])
        fresh,r=self.send('Find a quiet keyboard under $50',q)
        self.assertEqual(fresh['must'],[])
        self.assertEqual(r['ranking_request']['must'],[])
        fresh,r=self.send('find me a computer under $1000',fresh)
        self.assertEqual((fresh['category'],fresh['budget_usd']),('computers',1000))
        self.assertNotIn('spec_state',fresh)
        self.assertNotIn('catalog_features',r['ranking_request'])

    def test_model_changes_are_local(self):
        def parsed(**patch):
            return lambda *_:patch
        q,r=self.send('Find the exact Nikon D800E camera under $600',None,parsed(category='cameras',required_model='D800E',budget_usd=600,budget_op='lt'))
        self.assertEqual((r['status'],r['cards']),('no_matches',[]))
        q,r=self.send('make it under $650',q)
        self.assertEqual(q['required_model'],'D800E')
        q,r=self.send('switch to D800',q,parsed(required_model='D800'))
        self.assertEqual((q['required_model'],q['budget_usd']),('D800',650))
        q,r=self.send('remove model',q,parsed(required_model=None))
        self.assertIsNone(q['required_model'])
        self.assertNotIn('required_model',r['ranking_request'])

    def test_colloquial_restatement_retention_and_ambiguous_budget(self):
        q,_=self.send("I'm after a quiet keyboard below $75 with a number pad.")
        q,r=self.send("I'd like a quiet keyboard under $55.",q)
        self.assertEqual(r['ranking_request']['must'],[])
        q,r=self.send('Find a keyboard below $70, and keep the same preferences.',q)
        self.assertEqual(r['ranking_request']['catalog_features'],{'quiet_typing':'preference'})
        count=len(self.calls)
        after,r=self.send('Something cheaper, maybe.',q)
        self.assertEqual((after,r['status'],len(self.calls)),(q,'clarification',count))

    def test_holdout_combined_edit_then_keep_only_and_answer_clarification(self):
        q,_=self.send('Show me a quiet keyboard under $72 with a numeric keypad.')
        q,r=self.send('Change the budget to under $64 and remove the number pad requirement.',q)
        self.assertEqual((q['budget_usd'],r['ranking_request']['must']),(64,[]))
        q,r=self.send('Find a keyboard under $58 and keep only the same preferences.',q)
        self.assertEqual(r['ranking_request']['catalog_features'],{'quiet_typing':'preference'})
        q,r=self.send('A little cheaper, maybe.',q)
        self.assertEqual((q['budget_usd'],r['status']),(58,'clarification'))
        self.assertNotIn('ranking_request',r)
        q,r=self.send('At most $46.',q)
        self.assertEqual((q['budget_usd'],q['budget_op']),(46,'lte'))
        self.assertEqual(r['ranking_request']['catalog_features'],{'quiet_typing':'preference'})
