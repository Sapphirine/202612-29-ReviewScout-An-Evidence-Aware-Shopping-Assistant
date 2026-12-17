import unittest
from decisions import comparison_rows, save_choice


class Decisions(unittest.TestCase):
    def test_choice_update_and_snapshot(self):
        query = {'category':'keyboard','budget_usd':60,'budget_op':'lt','must':[]}
        reply = {'cards':[{'item_id':'p','title':'Product','price_usd':50,'attributes':{},'evidence':[], 'detail_asin':None}],
                 'release_id':'v1','backend':'mock','config':'full'}
        records = {}
        save_choice(records, 'turn1', query, reply, 'p', 'My choice')
        query['budget_usd'] = 10
        self.assertEqual(records['turn1']['query']['budget_usd'],60)
        save_choice(records, 'turn1', query, reply, None, 'None fit')
        self.assertEqual(len(records),1)
        self.assertIsNone(records['turn1']['selected_item_id'])
        with self.assertRaises(ValueError):
            save_choice(records,'turn1',query,reply,'other','')

    def test_comparison_budget_boundary(self):
        cards=[{'item_id':'p','title':'P','price_usd':60,'attributes':{},'evidence':[], 'detail_asin':None}]
        query={'budget_usd':60,'budget_op':'lt','must':[{'field':'number_pad','value':True}]}
        rows=comparison_rows(query,cards)
        self.assertEqual(rows[0]['Budget'],'Outside budget')
        self.assertEqual(rows[0]['number_pad'],'Unknown')
        self.assertEqual(rows[0]['Preference matching'],'Not evaluated')
