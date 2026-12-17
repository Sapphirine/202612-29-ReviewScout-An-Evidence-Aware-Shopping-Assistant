import unittest
from electronics import respond
from supporting_evidence import informative


class SupportingEvidence(unittest.TestCase):
    def setUp(self):
        quotes=['too bad','Quiet keys work well in my shared office.','Comfortable for long typing sessions.','Not quiet in the office.']
        evidence={str(i):dict(evidence_id=str(i),item_id='p',variant_asin='child',quote=q,raw_text=q,start=0,end=len(q)) for i,q in enumerate(quotes)}
        self.catalog=dict(release_id='v',categories=['keyboard'],labels={},
                          products={'p':dict(item_id='p',category='keyboard',title='Keyboard',price_usd=50,attributes={},detail_asin='child')},
                          evidence=evidence,by_item={'p':list(evidence)})

    def test_multiple_supporting_excerpts_and_user_context(self):
        profile={'kind':'session','ratings':[{'item_id':'p','rating':5}]}
        def model(task,payload):
            self.assertEqual(payload['profile'],profile)
            self.assertEqual(payload['query']['preferences'],['quiet','comfortable typing'])
            self.assertNotIn('too bad',[e['quote'] for e in payload['evidence']])
            return {'claims':[dict(item_id='p',evidence_id=eid,scope='confirmed_variant',supports_user=True,
                                   reason=reason) for eid,reason in [('1','Supports your quiet-office preference.'),('2','Supports your preference for comfortable typing.')]]}
        _,result=respond('',None,self.catalog,model,query_patch={'category':'keyboard','preferences':['quiet','comfortable typing']},profile=profile)
        self.assertEqual(result['status'],'ok')
        self.assertEqual([e['evidence_id'] for e in result['cards'][0]['evidence']],['1','2'])
        self.assertEqual(len(result['recommendations'][0]['claims']),2)
        self.assertNotIn('Not quiet',str(result['cards']))
        self.assertEqual(len(self.catalog['evidence']),4)

    def test_empty_selection_and_timeout_do_not_promote_raw_reviews(self):
        for model in (lambda *args:{'claims':[]},lambda *args: (_ for _ in ()).throw(TimeoutError())):
            _,result=respond('',None,self.catalog,model,query_patch={'category':'keyboard'})
            self.assertEqual(result['cards'][0]['evidence'],[])
            self.assertEqual(result['cards'][0]['quote'],'')

    def test_generic_or_negative_id_cannot_be_cited(self):
        for eid in ['0','3']:
            def rank(*args,**kwargs):
                return dict(release_id='v',eligible_count=1,personalization_status='anonymous',fallback_reason=None,
                            items=[dict(item_id='p',evidence_ids=['0','1','3'],evidence_status='supported',evidence_direction={'3':'negative'})])
            model=lambda *args:{'claims':[dict(item_id='p',evidence_id=eid,scope='confirmed_variant',supports_user=True,reason='Fits your needs.')]}
            _,result=respond('',None,self.catalog,model,query_patch={'category':'keyboard'},ranker=rank)
            self.assertEqual(result['status'],'explanation_fallback')
            self.assertEqual(result['cards'][0]['evidence'],[])

    def test_generic_comment_is_not_an_evidence_candidate(self):
        for text in ['Too bad!!!','too BAD','Great.','five stars']:
            self.assertFalse(informative(text))
        self.assertTrue(informative('Comfortable keys for long typing sessions.'))

    def test_category_and_budget_can_show_product_references(self):
        def model(task,payload):
            self.assertEqual(payload['query']['preferences'],[])
            return {'claims':[dict(item_id='p',evidence_id='1',scope='confirmed_variant',
                                   supports_user=False,support_kind='product_reference',
                                   reason='A reviewer reports quiet keys in a shared office.')]}
        _,result=respond('',None,self.catalog,model,query_patch={'category':'keyboard','budget_usd':100,'budget_op':'lt'})
        card=result['cards'][0]
        self.assertEqual(len(card['evidence']),1)
        self.assertEqual(card['evidence'][0]['support_kind'],'product_reference')
        self.assertEqual(card['evidence_status'],'reference')
        self.assertEqual(result['evidence_diagnostics']['selected_count'],1)

    def test_bad_claim_does_not_discard_other_valid_claims(self):
        def model(*args):
            return {'claims':[
                dict(item_id='p',evidence_id='missing',scope='confirmed_variant',supports_user=True,reason='Bad ID.'),
                dict(item_id='p',evidence_id='1',scope='confirmed_variant',supports_user=True,reason='Supports quiet office use.')
            ]}
        _,result=respond('',None,self.catalog,model,query_patch={'category':'keyboard','preferences':['quiet']})
        self.assertEqual(result['status'],'explanation_partial')
        self.assertEqual([e['evidence_id'] for e in result['cards'][0]['evidence']],['1'])
        self.assertEqual(result['evidence_diagnostics']['rejected_count'],1)
