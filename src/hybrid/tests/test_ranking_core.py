import copy
import numpy as np
import pytest
from ranking.core import Ranker, fold_in, fuse
from evaluation.metrics import recall_ndcg, aggregate_attempts

def product(i, price=50, pad=True):
    return dict(item_id=i, category='keyboard', title=i, product_text='keyboard number pad', price_usd=price,
                detail_asin=i, attributes={} if pad is None else {'number_pad': {'value':pad,'source_field':'features[0]','source_text':'Number pad included'}})

def evidence(i, text, rid=None):
    return dict(item_id=i, evidence_id='e'+i, review_id=rid or 'r'+i, variant_asin=i,
                timestamp_ms=1, raw_text=text, start=0,end=len(text),quote=text)

@pytest.fixture
def ranker():
    return Ranker([product('a',59.99),product('b',60),product('c',45,None),product('d',52)],
      [evidence('a','Quiet in our shared office.'),evidence('d','Not quiet in our shared office.')],
      {'a':[1,0],'d':[0,1]}, {'demo':{'factor':[1,0],'rated_items':[]}},
      {'release_id':'test','reg_param':1,'popularity':{'a':2,'d':1}})

Q=dict(category='keyboard',budget_usd=60,budget_op='lt',must=[dict(field='number_pad',op='eq',value=True)],preferences=['quiet'],scenario='shared office')

def test_fold_hand_calculation():
    x,n=fold_in([{'item_id':'a','rating':4},{'item_id':'d','rating':2}],{'a':[1,0],'d':[0,1]},1)
    np.testing.assert_allclose(x,[4/3,2/3]); assert n==2

def test_latest_and_unknown():
    x,n=fold_in([{'item_id':'a','rating':1},{'item_id':'a','rating':4},{'item_id':'missing','rating':5}],{'a':[1,0]},1)
    np.testing.assert_allclose(x,[2,0]); assert n==1

def test_golden(ranker):
    r=ranker(Q,{'kind':'anonymous'},'full'); assert [i['item_id'] for i in r['items']]==['a','d']
    assert r['items'][1]['evidence_direction']=={'ed':'negative'}
    assert all('als' not in i['sources'] for i in r['items'])

def test_budget_and_unknown(ranker):
    q=copy.deepcopy(Q); q['budget_op']='lte'
    assert 'b' in [i['item_id'] for i in ranker(q,{},'text',limit=20)['items']]
    q['budget_usd']=40; assert ranker(q,{},'full')['fallback_reason']=='no_eligible_item'

def test_rrf_tie():
    s=fuse({'text':['a','d'],'review':['d','a']},{'text':1,'review':1},60)
    assert sum(s['a'].values())==sum(s['d'].values())

def test_ablation_and_no_mutation(ranker):
    q=copy.deepcopy(Q)
    for c in ['text','text_review','text_als','full']:
        r=ranker(q,{'kind':'demo','profile_id':'demo'},c,limit=20)
        assert all(('review' in i['sources'])==('review' in c or c=='full') for i in r['items'])
    assert q==Q

def test_zero_feedback(ranker):
    r=ranker(Q,{'kind':'session','ratings':[{'item_id':'unknown','rating':5}]},'full')
    assert r['personalization_status']=='no_valid_feedback'
    assert all(i['als_score'] is None for i in r['items'])

def test_bad_config_and_rating(ranker):
    with pytest.raises(ValueError): ranker(Q,{},'wrong')
    with pytest.raises(ValueError): fold_in([{'item_id':'a','rating':6}],{'a':[1]},1)

def test_metrics():
    assert recall_ndcg(['a','b'],{'a'},10)==(1,1)
    assert recall_ndcg([],{'a'},10)==(0,0)
    assert recall_ndcg(['a'],set(),10)==(None,None)

def test_attempts_golden():
    rows=[dict(run_id='r',case_id='c',attempt_id=1,status='timeout'),dict(run_id='r',case_id='c',attempt_id=2,status='ok')]
    m=aggregate_attempts(rows,planned=[('r','c'),('r','missing')])
    assert m['planned_cases']==2 and m['attempts']==2 and m['success_cases']==1 and m['first_success_cases']==0
    assert aggregate_attempts(rows+rows,planned=[('r','c')])['attempts']==2
    with pytest.raises(ValueError): aggregate_attempts(rows+[dict(rows[0],status='ok')])
