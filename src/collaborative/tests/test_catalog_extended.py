import copy,json
from pathlib import Path
import pytest
import numpy as np
from ranking.core import Ranker,checks,BM25,evidence_tags,fold_in
from ranking.io import write_json,manifest,verify_package,normalize_products,normalize_split
from evaluation.offline import cold_sequence
from evaluation.blind import claim_metrics,explanation_pool
from tests.test_ranking_core import product,evidence,Q

@pytest.mark.parametrize('category',['keyboard','earbuds'])
@pytest.mark.parametrize('budget',[None,0,49.99,50,60])
@pytest.mark.parametrize('config',['text','text_review','text_als','full'])
@pytest.mark.parametrize('kind',['anonymous','session'])
def test_b_80_combinations(category,budget,config,kind):
    p=[product('a',50),product('b',60)];p[1]['category']='earbuds'
    rr=Ranker(p,[evidence('a','Not quiet in our shared office.')],{'a':[1,0],'b':[0,1]},config={'popularity':{'a':1,'b':2},'reg_param':1})
    q=dict(category=category,budget_usd=budget,budget_op='lt' if budget is not None else None,must=[],preferences=['quiet'],scenario='shared office')
    profile={'kind':kind,'ratings':[]}
    a=rr(q,profile,config,limit=20);b=rr(copy.deepcopy(q),copy.deepcopy(profile),config,limit=20)
    assert a==b
    for i in a['items']:
        assert rr.products[i['item_id']]['category']==category
        assert all(v=='satisfied' for v in i['hard_checks'].values())
        assert 'als' not in i['sources']
        if 'review' not in config and config!='full':assert i['evidence_ids']==[]

def test_manifest_corruption(tmp_path):
    write_json(tmp_path/'data.json',{'a':1});manifest(tmp_path,'p',[],{})
    verify_package(tmp_path);write_json(tmp_path/'data.json',{'a':2})
    with pytest.raises(ValueError,match='checksum'):verify_package(tmp_path)

def test_map_arrow_and_split_normalization():
    p=product('a');p['attributes']=list(p['attributes'].items())
    assert checks(normalize_products([p])[0],Q)['number_pad']=='satisfied'
    assert normalize_split({'train_end_ms_exclusive':1,'valid_end_ms_exclusive':2})['train_end_ms']==1

def test_cold_never_moves_early_feedback_to_future():
    rs=[dict(item_id='a',timestamp_ms=1,rating=1),dict(item_id='b',timestamp_ms=2,rating=3),dict(item_id='a',timestamp_ms=9,rating=5)]
    assert [(r['item_id'],r['rating']) for r in cold_sequence(rs)]==[('a',1),('b',3)]

def test_review_dedup_and_conflict():
    es=[evidence('a','Quiet in our shared office.')]
    es.append(dict(es[0],evidence_id='other',quote='Not quiet in our shared office.'))
    rr=Ranker([product('a')],es)
    assert len(rr(Q,{},'full')['items'][0]['evidence_ids'])==1
    es[1]['review_id']='different';rr=Ranker([product('a')],es)
    assert rr(Q,{},'full')['items'][0]['evidence_status']=='conflicting'

def test_unknown_variant_neutral():
    e=evidence('a','Quiet in our shared office.');e['variant_asin']='other'
    rr=Ranker([product('a')],[e]);i=rr(Q,{},'full')['items'][0]
    assert i['evidence_direction']['ea']=='neutral' and i['evidence_status']=='insufficient'

def test_bm25_preserves_not():
    assert BM25({'a':'not quiet','b':'quiet'}).scores('not')['a']>0

def test_blind_explanation_gate(tmp_path):
    with pytest.raises(ValueError,match='locked'):explanation_pool('unused',tmp_path,'unused','unused')

def test_zero_claims_not_perfect(tmp_path):
    p=tmp_path/'labels.jsonl';p.write_text('')
    assert claim_metrics(p,3)['support_rate'] is None

def test_invalid_numeric_inputs():
    with pytest.raises(ValueError):fold_in([{'item_id':'a','rating':float('nan')}],{'a':[1]},.1)
    with pytest.raises(ValueError):checks(product('a'),dict(Q,budget_usd=float('nan')))
