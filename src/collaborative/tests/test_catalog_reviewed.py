import copy
import pytest
from ranking.supplement import evidence_scope,display_metadata,verify_supplement,PRICE_LABEL
from tests.test_ranking_core import product,evidence,Q
from ranking.core import Ranker

def test_exact_child_parent_and_unicode_scope():
    p=product('a');p['detail_asin']='v'
    e=dict(item_id='a',variant_asin='v',raw_text='好🙂abc',start=1,end=3,quote='🙂a')
    assert evidence_scope(p,e)['allowed_claim_scope']=='displayed_variant'
    assert evidence_scope(dict(p,detail_asin=None),e)['allowed_claim_scope']=='parent_product_only'
    for invalid in [dict(e,item_id='b'),dict(e,variant_asin='other'),dict(e,quote='changed'),dict(e,start=-1)]:
        assert evidence_scope(p,invalid)['allowed_claim_scope']=='none'

def test_price_scope_does_not_become_child_price_or_load_date():
    p=product('a');state=dict(item_id='a',model='confirmed',price_scope='parent_product',price_observed_at=None,price_applicable_to_displayed_variant=False,image_consistency='consistent',method='confirmed child-page MAIN asset plus HTTP; not visually inspected')
    meta=display_metadata(p,state)
    assert meta['price_label']==PRICE_LABEL
    assert meta['price_observed_at'] is None and not meta['price_applicable_to_displayed_variant']
    assert not meta['image_visually_verified']
    assert 'not visually inspected' in meta['verification']['method']

def test_rejected_child_is_not_rejected_parent():
    state=dict(model='unverified',rejected_candidate={'status':'mismatch'},price_scope='parent_product')
    assert display_metadata(product('a'),state)['verification']['model']=='unverified'

def test_reviewed_response_carries_verified_price_scope():
    p=product('a');p['detail_asin']='a';e=evidence('a','Quiet in our shared office.')
    state={'a':dict(model='confirmed',price_scope='parent_product',price_observed_at=None,price_applicable_to_displayed_variant=False)}
    r=Ranker([p],[e],verification_status=state)(Q,{},'full')
    assert r['price_filter_basis']==PRICE_LABEL
    # Structural child agreement does not prove the interpretation of a claim.
    assert r['items'][0]['display_metadata']['price_scope']=='parent_product'
    assert r['items'][0]['evidence_annotations']['ea']['allowed_claim_scope']=='displayed_variant'

def test_old_packages_keep_legacy_response_shape():
    r=Ranker([product('a')],[])(dict(Q,must=[]),{},'text')
    assert 'price_filter_basis' not in r

@pytest.mark.parametrize('value',[True,False])
def test_metadata_does_not_mutate_product_or_state(value):
    p=product('a');s={'model':'unverified','price_scope':'parent_product','price_applicable_to_displayed_variant':value}
    before=copy.deepcopy((p,s));display_metadata(p,s);assert (p,s)==before

def make_bound_supplement(tmp_path):
    from ranking.io import write_json,sha
    root=tmp_path/'release';folder=root/'supplement'
    write_json(root/'release.json',{'release_id':'a-new'})
    write_json(root/'catalog/manifest.json',{'package_id':'catalog'})
    write_json(root/'catalog/category_mapping.json',{'version':'v2','allowed_values':['keyboard']})
    state={'item_id':'a','model':'unverified','image_access':'unchecked','image_consistency':'unchecked','product_link':'unchecked','price_scope':'parent_product','price_applicable_to_displayed_variant':False}
    write_json(folder/'audit/verification_status.json',{'release_id':'a-new','records':[state]})
    write_json(folder/'audit/status_mapping.json',{'dimensions':{key:[state[key]] for key in ['model','image_access','image_consistency','product_link','price_scope']}})
    files=[dict(path='audit/'+name,bytes=(folder/'audit'/name).stat().st_size,sha256=sha(folder/'audit'/name)) for name in ['verification_status.json','status_mapping.json']]
    write_json(folder/'supplement_manifest.json',dict(base_release_id='a-new',base_catalog_manifest_sha256=sha(root/'catalog/manifest.json'),category_mapping_version='v2',supplement_id='s-new',files=files))
    return root

def test_supplement_accepts_exact_binding(tmp_path):
    root=make_bound_supplement(tmp_path)
    manifest,states=verify_supplement(root)
    assert manifest['supplement_id']=='s-new' and set(states)=={'a'}

def test_supplement_rejects_mixed_base_release(tmp_path):
    from ranking.io import write_json
    root=make_bound_supplement(tmp_path);write_json(root/'release.json',{'release_id':'a-old'})
    with pytest.raises(ValueError,match='release mismatch'):verify_supplement(root)

def test_supplement_rejects_changed_status_content(tmp_path):
    from ranking.io import write_json
    root=make_bound_supplement(tmp_path)
    write_json(root/'supplement/audit/verification_status.json',{'release_id':'a-new','records':[]})
    with pytest.raises(ValueError,match='checksum'):verify_supplement(root)
