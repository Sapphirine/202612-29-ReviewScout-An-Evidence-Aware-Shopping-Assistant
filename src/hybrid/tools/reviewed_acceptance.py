"""B-side checks for A supplement binding, budgets, and citation fixtures."""
import argparse,csv,time
from collections import Counter
from pathlib import Path
from ranking.io import read_json,read_rows,write_json,sha,category_mapping,normalize_products
from ranking.supplement import verify_supplement,evidence_scope,display_metadata,PRICE_LABEL
from ranking.core import checks,Ranker
from ranking import load_ranker

def accept(root,out,with_serving=False):
    root=Path(root);out=Path(out);start=time.perf_counter();manifest,states=verify_supplement(root)
    products=normalize_products(read_rows(root/'catalog/products.parquet'));evidence=read_rows(root/'catalog/evidence.parquet')
    pd={p['item_id']:p for p in products};ed={e['evidence_id']:e for e in evidence}
    if set(pd)!=set(states):raise ValueError('state coverage differs from catalog')
    fixtures=[]
    for case in read_json(root/'supplement/audit/integration_cases.json')['cases']:
        p,e=case['inputs']['product'],case['inputs']['evidence']
        if p!={k:pd[p['item_id']][k] for k in ['item_id','detail_asin']}:raise ValueError('fixture product is not canonical')
        if case['fixture_kind']=='real' and e!=ed[e['evidence_id']]:raise ValueError('real fixture evidence altered')
        actual=evidence_scope(p,e)
        if actual!=case['expected']:raise ValueError('citation fixture failed: '+case['case_id'])
        fixtures.append(dict(case_id=case['case_id'],fixture_kind=case['fixture_kind'],actual=actual,passed=True))
    valid_children={e['item_id'] for e in evidence if evidence_scope(pd[e['item_id']],e)['allowed_claim_scope']=='displayed_variant'}
    evitems={e['item_id'] for e in evidence};joint=[]
    rows=list(csv.DictReader((root/'supplement/audit/joint_coverage.csv').open()))
    if {r['category'] for r in rows}!=set(category_mapping(root/'catalog')['allowed_values']):raise ValueError('joint category coverage incomplete')
    for row in rows:
        ids={p['item_id'] for p in products if p['category']==row['category']};priced={i for i in ids if pd[i]['price_usd'] is not None and pd[i]['price_usd']>=0};confirmed={i for i in ids if states[i]['model']=='confirmed'}
        ready={i for i in confirmed&valid_children&priced if states[i]['price_scope'] in ['parent_product','displayed_variant'] and states[i]['image_access']=='reachable' and states[i]['image_consistency']=='consistent' and states[i]['product_link']=='confirmed'}
        actual=dict(products=len(ids),valid_price=len(priced),with_parent_evidence=len(ids&evitems),price_and_evidence=len(priced&evitems),confirmed_variant=len(confirmed),confirmed_variant_evidence=len(confirmed&valid_children),demo_ready=len(ready))
        if any(int(row[k])!=v for k,v in actual.items()):raise ValueError('joint coverage mismatch '+row['category'])
        joint.append(dict(category=row['category'],**actual))
    budgets=[];ranker=load_ranker(root) if with_serving else None
    for case in read_json(root/'supplement/audit/budget_cases.json')['cases']:
        q=dict(category=case['category'],budget_usd=float(case['budget_usd']),budget_op='lt' if case['operator']=='<' else 'lte',must=[],preferences=[],scenario='')
        actual={i for i,p in pd.items() if all(x=='satisfied' for x in checks(p,q).values())}
        if actual!=set(case['full_catalog_expected_eligible_ids']):raise ValueError('full-catalog budget mismatch')
        subset=actual&set(case['item_ids'])
        if subset!=set(case['expected_eligible_ids']):raise ValueError('fixed-subset budget mismatch')
        b=dict(case_id=case['case_id'],subset_count=len(subset),full_catalog_count=len(actual),subset_ids=sorted(subset),passed=True)
        if ranker:
            r=ranker(q,{},'text',limit=len(pd));returned={i['item_id'] for i in r['items']}
            if returned!=actual or r['price_filter_basis']!=PRICE_LABEL:raise ValueError('B full-catalog ranking eligibility mismatch')
            rr=Ranker([pd[i] for i in case['item_ids']],[],config=ranker.config,verification_status={i:states[i] for i in case['item_ids']})
            r2=rr(q,{},'full',limit=len(case['item_ids']))
            if {i['item_id'] for i in r2['items']}!=subset:raise ValueError('B subset ranking mismatch')
            b.update(serving_replayed=True,price_filter_basis=r['price_filter_basis'])
        budgets.append(b)
    demos=[]
    for d in read_json(root/'supplement/audit/demo_items.json')['items']:
        i=d['item_id'];p=pd[i]
        if d['category']!=p['category'] or d['detail_asin']!=p['detail_asin']:raise ValueError('demo identity mismatch')
        if not all(evidence_scope(p,ed[e])['allowed_claim_scope']=='displayed_variant' for e in d['evidence_ids']):raise ValueError('demo evidence mismatch')
        meta=display_metadata(p,states[i])
        if meta['price_scope']!='parent_product' or meta['price_observed_at'] is not None or meta['price_label']!=PRICE_LABEL:raise ValueError('demo price scope mismatch')
        if states[i]['model']!='confirmed' or states[i]['product_link']!='confirmed':raise ValueError('demo unconfirmed')
        demos.append(dict(item_id=i,category=p['category'],detail_asin=p['detail_asin'],evidence_ids=d['evidence_ids'],has_serving_factor=i in ranker.factors if ranker else None,price_label=meta['price_label'],image_visually_verified=meta['image_visually_verified'],passed=True))
    result=dict(status='B_passed_reviewed_acceptance',base_release_id=manifest['base_release_id'],supplement_id=manifest['supplement_id'],supplement_manifest_sha256=sha(root/'supplement/supplement_manifest.json'),status_rows=len(states),status_counts={k:dict(Counter(s[k] for s in states.values())) for k in ['model','image_access','image_consistency','product_link','price_scope']},citation_cases=fixtures,joint_coverage=joint,budget_cases=budgets,demo_items=demos,serving_replayed=with_serving,seconds=time.perf_counter()-start,C_machine_signed=False,semantic_claim_support_measured=False)
    write_json(out,result);print(dict(status=result['status'],citation_cases=len(fixtures),budget_cases=budgets,selected_demos=len(demos),serving_replayed=with_serving))
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--release',required=True);p.add_argument('--out',required=True);p.add_argument('--with-serving',action='store_true');a=p.parse_args();accept(a.release,a.out,a.with_serving)
