import os
import unittest
from copy import deepcopy
from unittest.mock import patch
from electronics import respond
from ranking_adapter import MockRanker,validated_rank
from evaluation import model_input,run_case
from decisions import save_choice


class Development(unittest.TestCase):
    def setUp(self):
        self.product=dict(item_id='p',category='keyboard',title='Keyboard',price_usd=60,
                          detail_asin=None,attributes={'number_pad':{'value':True}})
        self.catalog=dict(release_id='v1',categories=['keyboard','headphones'],labels={},
                          products={'p':self.product},evidence={},by_item={})
        self.query=dict(category='keyboard',budget_usd=60,budget_op='lte',must=[],preferences=[],scenario='')

    def test_manual_offline_and_remove_constraint(self):
        state,result=respond('',None,self.catalog,None,query_patch={'category':'keyboard','number_pad':True})
        self.assertEqual(len(result['cards']),1)
        state,result=respond('',state,self.catalog,None,query_patch={'number_pad':None})
        self.assertEqual(state['must'],[])
        _,result=respond('',state,self.catalog,None,query_patch={'budget_usd':60,'budget_op':'lt'})
        self.assertEqual(result['status'],'no_matches')

    def test_incomplete_backend_metadata_rejected(self):
        base=MockRanker(self.catalog)(self.query,{},'full',limit=3)
        del base['personalization_status']
        with self.assertRaises(ValueError):
            validated_rank(lambda *a,**k:base,self.query,{},'full',self.catalog)

    def test_multiple_evidence_sent_and_wrong_scope_fallback(self):
        for i,text in enumerate(['Quiet.','Not quiet.']):
            eid=str(i);self.catalog['evidence'][eid]=dict(evidence_id=eid,item_id='p',variant_asin='child',quote=text,raw_text=text,start=0,end=len(text))
        self.catalog['by_item']={'p':['0','1']}
        def rank(*a,**k):
            r=MockRanker(self.catalog)(*a,**k)
            r['items'][0].update(evidence_ids=['0','1'],evidence_status='conflicting')
            return r
        def model(task,payload):
            self.assertEqual(len(payload['evidence']),2)
            return {'claims':[dict(item_id=r['item_id'],evidence_id=r['evidence_id'],scope='confirmed_variant',reason='This is quiet.') for r in payload['evidence']]}
        _,result=respond('',None,self.catalog,model,query_patch={'category':'keyboard'},ranker=rank)
        self.assertEqual(result['status'],'explanation_fallback')
        self.assertEqual(result['cards'][0]['evidence'],[])
        self.assertNotIn('Conflicting',result['recommendations'][0]['reason'])

    def test_empty_choice_and_experiment_snapshot(self):
        records={};result=dict(cards=[],status='no_matches',experiment={'task_id':'a'})
        save_choice(records,'r',self.query,result,None,'Nothing fits')
        result['experiment']['task_id']='b'
        self.assertEqual(records['r']['experiment']['task_id'],'a')
        self.assertIsNone(records['r']['selected_item_id'])

    def test_baseline_label_exclusion_and_violation(self):
        case=dict(case_id='c',group='fixed_pool',request=self.query,profile={'kind':'anonymous'},
                  candidates=[dict(self.product,expected_answer='secret')],expected_answer='secret')
        payload=model_input(case)
        self.assertNotIn('secret',str(payload))
        rows=run_case(case,lambda *a:{'item_ids':['missing','p']})
        self.assertEqual(rows[0]['status'],'invalid_output')
        self.assertEqual(rows[0]['item_ids'],['p'])

    def test_baseline_retry_retains_failure(self):
        case=dict(case_id='c',group='fixed_pool',request=self.query,profile={},candidates=[self.product])
        calls=[]
        def model(*a):
            calls.append(1)
            if len(calls)==1: raise TimeoutError()
            return {'item_ids':[]}
        rows=run_case(case,model)
        self.assertEqual([r['status'] for r in rows],['network_error','ok'])
        self.assertEqual(rows[0]['run_id'],rows[1]['run_id'])


class OfflinePage(unittest.TestCase):
    def setUp(self):
        view = patch.dict(os.environ, {'APP_VIEW': 'tools'})
        view.start()
        self.addCleanup(view.stop)

    def test_manual_no_model_and_abstention(self):
        from pathlib import Path
        from streamlit.testing.v1 import AppTest
        page=AppTest.from_file(str(Path(__file__).with_name('app.py')),default_timeout=30).run()
        page.toggle[0].set_value(False).run()
        next(c for c in page.checkbox if c.label == 'Enable decision study').check().run()
        def choose(label,value):
            next(s for s in page.selectbox if s.label==label).select(value)
        choose('Product category','keyboard')
        choose('Budget boundary','Strictly under')
        next(n for n in page.number_input if n.label=='Budget in USD').set_value(0.0)
        next(b for b in page.button if b.label=='Apply conditions').click().run()
        self.assertFalse(page.exception)
        self.assertEqual(page.session_state['turns'][-1][1]['status'],'no_matches')
        next(b for b in page.button if b.label=='Save choice').click().run()
        self.assertIsNone(next(iter(page.session_state['choices'].values()))['selected_item_id'])
        next(b for b in page.button if b.label=='Start new search').click().run()
        self.assertEqual(page.session_state['choices'],{})

    def test_two_sessions_do_not_share_choices_or_ratings(self):
        from pathlib import Path
        from streamlit.testing.v1 import AppTest
        a=AppTest.from_file(str(Path(__file__).with_name('app.py')),default_timeout=30).run()
        b=AppTest.from_file(str(Path(__file__).with_name('app.py')),default_timeout=30).run()
        a.session_state['ratings']={'p':5}
        a.session_state['choices']={'one':{}}
        self.assertEqual(b.session_state['ratings'],{})
        self.assertEqual(b.session_state['choices'],{})


class ServingBoundary(unittest.TestCase):
    def setUp(self):
        view = patch.dict(os.environ, {'APP_VIEW': 'tools'})
        view.start()
        self.addCleanup(view.stop)

    def test_filter_pagination(self):
        from ranking_adapter import FilterRanker
        products={str(i):dict(item_id=str(i),category='keyboard',price_usd=1,attributes={}) for i in range(7)}
        catalog=dict(products=products,by_item={},release_id='v')
        query=dict(category='keyboard',budget_usd=None,must=[])
        ranker=FilterRanker(catalog,2)
        response=ranker(query,{},'filters')
        self.assertEqual(response['eligible_count'],7)
        self.assertEqual([p['item_id'] for p in response['items']],['3','4','5'])

    def test_session_ratings_and_bad_serving_version(self):
        import tempfile,json,os
        from serving import session_profile,load_backend
        self.assertEqual(session_profile({}),{'kind':'anonymous'})
        self.assertEqual(session_profile({'p':5})['ratings'],[{'item_id':'p','rating':5}])
        with self.assertRaises(ValueError): session_profile({'p':True})
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            manifest = Path(folder) / 'manifest.json'
            manifest.write_text(json.dumps({'data_release_id':'old'}), encoding='utf-8')
            with patch.dict(os.environ,{'B_RANKER_FACTORY':'missing:factory','B_SERVING_MANIFEST':str(manifest)}):
                with self.assertRaises(ValueError):load_backend({'release_id':'new'})

    def test_ordinary_filter_page_never_calls_model(self):
        from pathlib import Path
        from streamlit.testing.v1 import AppTest
        with patch('router.complete',side_effect=AssertionError('Model must not be called')):
            page=AppTest.from_file(str(Path(__file__).with_name('app.py')),default_timeout=30).run()
            next(r for r in page.radio if r.label=='Shopping interface').set_value('Ordinary filters').run()
            next(s for s in page.selectbox if s.label=='Product category').select('keyboard')
            next(b for b in page.button if b.label=='Apply conditions').click().run()
            self.assertFalse(page.exception)
            result=page.session_state['turns'][-1][1]
            self.assertEqual(result['backend'],'filters')
            self.assertEqual(result['model_calls'],[])
            self.assertEqual(result['recommendations'],[])
