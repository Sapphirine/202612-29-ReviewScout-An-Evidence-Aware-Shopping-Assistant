import unittest
from data_pipeline.supplement import judge,eligible

class SupplementTests(unittest.TestCase):
    def test_parent_child_and_quote(self):
        p={'item_id':'parent','detail_asin':'child'}
        e={'item_id':'parent','variant_asin':'child','raw_text':'好🙂abc','start':1,'end':3,'quote':'🙂a'}
        self.assertEqual(judge(p,e)['allowed_claim_scope'],'displayed_variant')
        self.assertEqual(judge(dict(p,detail_asin=None),e)['allowed_claim_scope'],'parent_product_only')
        self.assertEqual(judge(p,dict(e,variant_asin='other'))['allowed_claim_scope'],'none')
        self.assertFalse(judge(p,dict(e,item_id='other'))['owner_match'])
        self.assertFalse(judge(p,dict(e,start=-1))['quote_match'])
        self.assertFalse(judge(p,dict(e,quote='changed'))['quote_match'])
    def test_decimal_missing_and_unknown_attribute(self):
        p={'price_usd':19.99,'attributes':{}}
        self.assertTrue(eligible(p,'<=','19.99')[0])
        self.assertFalse(eligible(p,'<','19.99')[0])
        self.assertFalse(eligible(dict(p,price_usd=None),'<=','999')[0])
        self.assertFalse(eligible(p,'<=','999',{'number_pad':True})[0])

if __name__=='__main__':unittest.main()
