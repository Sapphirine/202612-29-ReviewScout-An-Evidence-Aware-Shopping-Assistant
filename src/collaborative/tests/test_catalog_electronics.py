import copy,json,math
import pytest
from ranking.io import category_mapping,write_json
from ranking.core import Ranker,BM25,checks
from ranking.build import verify_model_reuse
from ranking.io import manifest
from evaluation.offline import summarize,cold_window
from tests.test_ranking_core import product,evidence,Q

CATEGORIES=['earbuds','keyboard','headphones','speakers','computers','monitors','mobile_phones','cameras','networking','storage','accessories','computer_components','computer_peripherals','television_video','audio','wearables','camera_photo','gps','car_electronics','ebook_readers','other_electronics']

def test_source_taxonomy_authority(tmp_path):
    write_json(tmp_path/'category_mapping.json',dict(version='test-v1',allowed_values=CATEGORIES))
    m=category_mapping(tmp_path)
    assert m['allowed_values']==CATEGORIES
    assert len(m['allowed_values'])==21

@pytest.mark.parametrize('values',[[],['storage','storage'],['storage',1]])
def test_bad_taxonomy_refused(tmp_path,values):
    write_json(tmp_path/'category_mapping.json',dict(version='bad',allowed_values=values))
    with pytest.raises(ValueError):category_mapping(tmp_path)

@pytest.mark.parametrize('category',CATEGORIES)
@pytest.mark.parametrize('config',['text','text_review','text_als','full'])
def test_every_category_has_own_pool(category,config):
    p=product('match',49);p['category']=category
    other=product('other',1);other['category']='keyboard' if category!='keyboard' else 'storage'
    q=dict(category=category,budget_usd=50,budget_op='lt',must=[],preferences=[],scenario='')
    r=Ranker([p,other],[],config={'allowed_categories':CATEGORIES})(q,{},config,limit=20)
    assert [i['item_id'] for i in r['items']]==['match']

def test_known_empty_vs_unsupported_category():
    r=Ranker([product('a')],[],config={'allowed_categories':CATEGORIES})
    assert r(dict(Q,category='gps'),{},'full')['fallback_reason']=='no_eligible_item'
    assert r(dict(Q,category='toys'),{},'full')['fallback_reason']=='unsupported_category'

def test_generic_category_does_not_prove_wireless_or_capacity():
    p=product('wired');p['category']='earbuds';p['attributes']={}
    assert checks(p,dict(Q,category='earbuds',must=[dict(field='wireless',op='eq',value=True)]))['wireless']=='unknown'
    p['category']='storage'
    with pytest.raises(ValueError): checks(p,dict(Q,category='storage',must=[dict(field='capacity_gb',op='gte',value=512)]))

def test_bm25_saved_postings_and_no_full_corpus_iteration(tmp_path):
    b=BM25({'a':'quiet quiet office','b':'loud office','c':'storage'})
    original=b.scores('quiet office not')
    path=tmp_path/'index.json';write_json(path,b.to_payload())
    restored=BM25.from_payload(json.loads(path.read_text()))
    assert restored.scores('quiet office not')==original
    assert 'postings' in restored.to_payload()
    # Querying a token without matches should touch no document records.
    assert restored.scores('absent')=={}

def test_bm25_independent_formula():
    docs={'a':'quiet quiet office','b':'loud office','c':'storage'};b=BM25(docs)
    # N=3, df(quiet)=1, tf=2, |a|=3, avgdl=2.
    expected=math.log(1+(3-1+.5)/(1+.5))*2*2.2/(2+1.2*(.25+.75*3/2))
    assert b.scores('quiet')['a']==pytest.approx(expected)

def test_multicategory_metrics_do_not_overweight_users():
    rows=[dict(user_id='u1',method='als',recall_at_10=1,ndcg_at_10=1),dict(user_id='u1',method='als',recall_at_10=1,ndcg_at_10=1),dict(user_id='u2',method='als',recall_at_10=0,ndcg_at_10=0)]
    r=summarize(rows,['method'])[0]
    assert r['recall_at_10']==.5 and r['episode_mean_recall_at_10']==pytest.approx(2/3)

def test_cold_feedback_and_targets_obey_global_clock():
    rows=[dict(user_id='u',item_id=str(j),rating=5,timestamp_ms=j) for j in range(8)]
    early,targets=cold_window(rows,4)
    assert len(early)==4 and all(r['timestamp_ms']<4 for r in early)
    assert all(r['timestamp_ms']>=4 for r in targets)

def reuse_fixture(tmp_path):
    current=tmp_path/'new';old=tmp_path/'old'
    for root in [current,old]:
        for name in ['ratings.parquet','mapping.parquet','split.json']:write_json(root/'training'/name,dict(dummy=1))
        # Dummy files use .parquet names; build minimal manifests without row counts.
        from ranking.io import sha
        files=[dict(path=name,bytes=(root/'training'/name).stat().st_size,sha256=sha(root/'training'/name)) for name in ['ratings.parquet','mapping.parquet','split.json']]
        write_json(root/'training/manifest.json',dict(schema_version='1',package_id='t',parent_package_ids=[],commit='test',files=files))
    write_json(old/'release.json',dict(release_id='old',training_package_id='t'))
    write_json(old/'model_private/factors.json',{'a':[1]});manifest(old/'model_private','m',['t'],{})
    cfg=dict(rank=2,iterations=5,reg_param=.1,seed=7)
    write_json(old/'serving/config.json',cfg);write_json(old/'serving/prediction_parity.json',dict(max_abs_error=0,pairs=[dict(user_id='u',item_id='a',spark_prediction=1)]));manifest(old/'serving','s',['t'],{})
    return current,old,cfg

def test_reuse_requires_identical_training_and_parameters(tmp_path):
    current,old,cfg=reuse_fixture(tmp_path)
    assert verify_model_reuse(current,old,cfg)['reused']
    with pytest.raises(ValueError,match='parameter'):verify_model_reuse(current,old,dict(cfg,seed=8))
    write_json(current/'training/split.json',dict(dummy=2))
    with pytest.raises(ValueError):verify_model_reuse(current,old,cfg)
