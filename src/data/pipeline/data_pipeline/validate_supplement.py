"""C-compatible offline checks: catalog plus supplement, no training needed."""
import argparse,csv,json,time
from collections import Counter
from decimal import Decimal
from pathlib import Path
from .build import sha,write_json

def validate(root,supplement):
    import pyarrow.parquet as pq
    started=time.perf_counter();root,out=Path(root),Path(supplement)
    def read(p):return json.loads(p.read_text(encoding='utf-8'))
    m=read(out/'supplement_manifest.json');assert sha(root/'catalog/manifest.json')==m['base_catalog_manifest_sha256']
    for f in m['files']:
        p=(out/f['path']).resolve();assert p.is_relative_to(out.resolve())
        assert p.stat().st_size==f['bytes'] and sha(p)==f['sha256']
    manifest=read(root/'catalog/manifest.json')
    for f in manifest['files']:assert sha(root/'catalog'/f['path'])==f['sha256']
    ps=pq.read_table(root/'catalog/products.parquet').to_pylist();es=pq.read_table(root/'catalog/evidence.parquet').to_pylist()
    pd={p['item_id']:p for p in ps};ed={e['evidence_id']:e for e in es};assert len(pd)==len(ps) and len(ed)==len(es)
    status=read(out/'audit/verification_status.json');sd={s['item_id']:s for s in status['records']};assert len(sd)==len(status['records']) and set(sd)==set(pd)
    supported=set();child_supported=set()
    for e in es:
        assert e['item_id'] in pd and 0<=e['start']<e['end']<=len(e['raw_text']) and e['raw_text'][e['start']:e['end']]==e['quote']
        supported.add(e['item_id'])
        if pd[e['item_id']]['detail_asin'] and pd[e['item_id']]['detail_asin']==e['variant_asin']:child_supported.add(e['item_id'])
    cases=read(out/'audit/integration_cases.json')['cases']
    for c in cases:
        p,e=c['inputs']['product'],c['inputs']['evidence'];assert p['item_id'] in pd and e['evidence_id'] in ed
        assert p=={k:pd[p['item_id']][k] for k in ['item_id','detail_asin']}
        if c['fixture_kind']=='real':assert e==ed[e['evidence_id']]
        own=p['item_id']==e['item_id'];quote=0<=e['start']<e['end']<=len(e['raw_text']) and e['raw_text'][e['start']:e['end']]==e['quote'];variant=None if p['detail_asin'] is None else p['detail_asin']==e['variant_asin']
        scope='none' if not own or not quote or variant is False else ('displayed_variant' if variant else 'parent_product_only')
        assert c['expected']==dict(owner_match=own,quote_match=quote,variant_match=variant,allowed_claim_scope=scope)
    assert {c['case_id'] for c in cases}=={'confirmed_child','wrong_child','wrong_owner','parent_only','exact_quote','altered_quote'}
    rows=list(csv.DictReader((out/'audit/joint_coverage.csv').open(encoding='utf-8')))
    mapping=read(root/'catalog/category_mapping.json');assert {r['category'] for r in rows}==set(mapping['allowed_values']) and len(rows)==len(mapping['allowed_values'])
    for r in rows:
        pp=[p for p in ps if p['category']==r['category']];priced={p['item_id'] for p in pp if p['price_usd'] is not None and p['price_usd']>=0};ids={p['item_id'] for p in pp};confirmed={i for i in ids if sd[i]['model']=='confirmed'}
        actual=dict(products=len(ids),valid_price=len(priced),with_parent_evidence=len(ids&supported),price_and_evidence=len(priced&supported),confirmed_variant=len(confirmed),confirmed_variant_evidence=len(confirmed&child_supported),demo_ready=sum(sd[i]['price_scope'] in ['parent_product','displayed_variant'] and sd[i]['image_access']=='reachable' and sd[i]['image_consistency']=='consistent' and sd[i]['product_link']=='confirmed' for i in confirmed&child_supported&priced))
        assert all(int(r[k])==v for k,v in actual.items())
    for c in read(out/'audit/budget_cases.json')['cases']:
        def fits(p):
            return p['price_usd'] is not None and p['price_usd']>=0 and (Decimal(str(p['price_usd']))<Decimal(c['budget_usd']) if c['operator']=='<' else Decimal(str(p['price_usd']))<=Decimal(c['budget_usd']))
        assert set(c['expected_eligible_ids'])=={i for i in c['item_ids'] if fits(pd[i])}
        assert set(c['full_catalog_expected_eligible_ids'])=={i for i,p in pd.items() if fits(p)}
        assert {x['item_id'] for x in c['excluded_items']}==set(c['item_ids'])-set(c['expected_eligible_ids'])
    for d in read(out/'audit/demo_items.json')['items']:
        assert d['category']==pd[d['item_id']]['category'] and d['detail_asin']==pd[d['item_id']]['detail_asin']
        assert all(ed[i]['item_id']==d['item_id'] for i in d['evidence_ids'])
        assert d['demo_ready']==(len(d['missing_conditions'])==0)
    result=dict(status='passed_local_supplement_validation',base_release_id=m['base_release_id'],supplement_manifest_sha256=sha(out/'supplement_manifest.json'),checks=['base and supplement hashes','catalog keys and exact quote ownership','complete unique state coverage','six integration fixtures','21-category joint coverage recomputed','subset and full catalog budgets recomputed','demo references and explicit historical-parent-price scope'],seconds=time.perf_counter()-started,selected_demo_ready=sum(d['demo_ready'] for d in read(out/'audit/demo_items.json')['items']),B_receipt='pending',C_receipt='pending')
    write_json(out/'validation_receipt.json',result);print(json.dumps(result,indent=2));return result

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--catalog',required=True);p.add_argument('--supplement',required=True);a=p.parse_args();validate(a.catalog,a.supplement)
