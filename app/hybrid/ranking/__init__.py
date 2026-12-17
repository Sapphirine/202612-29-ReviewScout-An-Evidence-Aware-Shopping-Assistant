"""B-line API. C calls load_ranker(release_dir), then rank(query,profile,config)."""
from pathlib import Path
from .core import Ranker,BM25
from .io import read_json, verify_package, table,normalize_release,normalize_products,sha

def load_ranker(release_dir, *, shared_indexes=None):
    root=Path(release_dir);cm=verify_package(root/'catalog');sm=verify_package(root/'serving');release=normalize_release(read_json(root/'release.json'))
    for sub in ['catalog','serving']:
        pkg=release.get('packages',{}).get(sub)
        if pkg and sha(root/pkg['manifest'])!=pkg['sha256']:raise ValueError('manifest digest mismatch')
    if release['catalog_package_id']!=cm['package_id'] or release['serving_package_id']!=sm['package_id']:raise ValueError('release lineage mismatch')
    if cm['package_id'] not in sm['parent_package_ids'] or release['training_package_id'] not in sm['parent_package_ids']:raise ValueError('serving parent mismatch')
    cfg=read_json(root/'serving/config.json')
    if cfg['release_id']!=release['release_id']:raise ValueError('release ID mismatch')
    states=None
    if cfg.get('supplement_manifest_sha256'):
        from .supplement import verify_supplement
        m,states=verify_supplement(root,cfg['supplement_manifest_sha256'])
        if m['supplement_id']!=cfg['supplement_id'] or m['supplement_id'] not in sm['parent_package_ids']:raise ValueError('serving supplement lineage mismatch')
    indexes = dict(shared_indexes or {})
    for key in ['text','review']:
        if key + '_index' in indexes:
            continue
        path=root/'serving'/f'{key}_index.json'
        if path.exists():
            payload=read_json(path)
            if payload.get('format')=='bm25-postings-v1':indexes[key+'_index']=BM25.from_payload(payload)
    products=normalize_products(table(root/'catalog','products'))
    if states is not None and set(states)!={p['item_id'] for p in products}:raise ValueError('incomplete verification state coverage')
    if cfg.get('ranker_type') == 'hybrid-itemknn-semantic-rerank-v1':
        from .hybrid import load_hybrid
        return load_hybrid(root,products,table(root/'catalog','evidence'),cfg,states,indexes)
    return Ranker(products,table(root/'catalog','evidence'),read_json(root/'serving/factors.json'),read_json(root/'serving/demo_profiles.json'),cfg,verification_status=states,**indexes)

def rank(catalog, request):
    """Legacy fixture adapter only; new C code must use load_ranker."""
    products=[dict(p,item_id=p['parent_asin'],category='earbuds' if p['category']=='wireless_earbuds' else p['category'],attributes={}) for p in catalog['products']]
    evidence=[dict(e,item_id=e['parent_asin'],review_id=e['evidence_id'],raw_text=e['review_text'],variant_asin=e['asin']) for e in catalog['evidence']]
    for p in products:p['detail_asin']=next((e['variant_asin'] for e in evidence if e['item_id']==p['item_id']),None)
    q=dict(category='earbuds',budget_usd=request.get('budget_usd'),budget_op='lte',scenario=request.get('scenario',''),preferences=request.get('priority_aspects',[]),must=[])
    r=Ranker(products,evidence)(q,{},'text_review')
    for i in r['items']:i.update(parent_asin=i['item_id'],price_usd=next(p['price_usd'] for p in products if p['item_id']==i['item_id']))
    return r
