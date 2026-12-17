import unittest
from copy import deepcopy
from ranking_adapter import MockRanker, validated_rank


class RankingAdapter(unittest.TestCase):
    def setUp(self):
        self.query={'category':'keyboard','budget_usd':60,'budget_op':'lt','must':[], 'preferences':[], 'scenario':''}
        self.catalog={'release_id':'v1','products':{
            'p':{'item_id':'p','category':'keyboard','price_usd':50,'detail_asin':'child','attributes':{}},
            'q':{'item_id':'q','category':'keyboard','price_usd':60,'detail_asin':None,'attributes':{}}},
            'evidence':{'e':{'item_id':'p','variant_asin':'child','quote':'Comfortable keys.','raw_text':'Comfortable keys.','start':0,'end':17}},
            'by_item':{'p':['e']}}

    def test_mock_contract(self):
        result=validated_rank(MockRanker(self.catalog),self.query,{'kind':'anonymous'},'full',self.catalog)
        self.assertEqual([i['item_id'] for i in result['items']],['p'])
        self.assertEqual(result['eligible_count'],1)
        self.assertEqual(result['backend'],'mock')

    def test_reject_invalid_results(self):
        base=MockRanker(self.catalog)(self.query,{'kind':'anonymous'},'full',limit=3)
        bad=[]
        for field,value in [('release_id','old'),('eligible_count',0)]:
            result=deepcopy(base); result[field]=value; bad.append(result)
        result=deepcopy(base); result['items']*=2; bad.append(result)
        result=deepcopy(base); result['items'][0]['item_id']='q'; bad.append(result)
        result=deepcopy(base); result['items'][0]['evidence_ids']=['missing']; bad.append(result)
        for result in bad:
            with self.subTest(result=result), self.assertRaises(ValueError):
                validated_rank(lambda *a,**k:result,self.query,{},'full',self.catalog)

    def test_wrong_variant_rejected(self):
        self.catalog['evidence']['e']['variant_asin']='wrong'
        with self.assertRaises(ValueError):
            validated_rank(MockRanker(self.catalog),self.query,{},'full',self.catalog)
