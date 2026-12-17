"""Selection and explanation pools have independent decoders and release gates."""
import argparse,random
from pathlib import Path
from ranking import load_ranker
from ranking.io import read_rows,write_rows,write_json,read_json
from .metrics import recall_ndcg,aggregate_attempts

def selection_pool(release,run_dir,out,seed=7):
    rank=load_ranker(release);runs=read_rows(Path(run_dir)/'requests.jsonl');out=Path(out)
    if out.exists():raise FileExistsError(out)
    rng=random.Random(seed);pairs=set();requests={};materials=[];decode=[]
    for r in runs:
        requests[r['query_id']]=dict(query=r['request'],profile=r['profile'])
        for i in r['response']['items'][:5]:pairs.add((r['query_id'],i['item_id']))
    pairs=sorted(pairs);rng.shuffle(pairs)
    for j,(qid,i) in enumerate(pairs,1):
        bid=f'I{j:05d}';p=rank.products[i]
        # Uniform evidence, independent of model retrieval and ranking.
        es=sorted(rank.evidence_by_item.get(i,[]),key=lambda e:(e['timestamp_ms'],e['review_id'],e['evidence_id']))
        by_review={}
        for e in es:by_review.setdefault(e['review_id'],dict(variant_asin=e['variant_asin'],raw_text=e['raw_text'],timestamp_ms=e['timestamp_ms']))
        materials.append(dict(query_id=qid,blind_item_id=bid,task=requests[qid],product={k:p.get(k) for k in ['title','price_usd','attributes','detail_asin']},reviews=list(by_review.values())))
        decode.append(dict(query_id=qid,item_id=i,blind_item_id=bid))
    write_rows(out/'selection_materials.jsonl',materials);write_rows(out/'_private/selection_decoder.jsonl',decode)
    for judge in ['A','C']:write_rows(out/f'choice_labels_{judge}_blank.jsonl',[dict(query_id=r['query_id'],blind_item_id=r['blind_item_id'],judge=judge,label=None,reason='') for r in materials])
    write_json(out/'pool_manifest.json',dict(seed=seed,choice_candidates=len(pairs),choice_status='awaiting_independent_labels',explanation_status='locked_until_choice_signed',synthetic=rank.config['synthetic']))
    return len(pairs)

def choice_metrics(run_dir,pool,labels_path,out):
    pool=Path(pool);decode={(r['query_id'],r['blind_item_id']):r['item_id'] for r in read_rows(pool/'_private/selection_decoder.jsonl')};labels={}
    for r in read_rows(labels_path):
        if r['label'] not in (0,1,2):raise ValueError('only locked adjudicated 0/1/2 labels accepted')
        key=(r['query_id'],decode[r['query_id'],r['blind_item_id']])
        if key in labels:raise ValueError('duplicate adjudicated label')
        labels[key]=r['label']
    runs=read_rows(Path(run_dir)/'requests.jsonl');rows=[]
    for r in runs:
        q=r['query_id'];items=r['response']['items'];solvable=r.get('solvable')
        ids=[i['item_id'] for i in items];required=ids[:2]
        if any((q,i) not in labels for i in required):
            rows.append(dict(query_id=q,config=r['config'],status='missing_top2_labels',top2_relevance=None));continue
        positive={i for (qid,i),v in labels.items() if qid==q and v==2}
        complete=all((q,i) in labels for i in ids[:5])
        _,ndcg=recall_ndcg(ids,positive,5) if complete and positive else (None,None)
        rows.append(dict(query_id=q,config=r['config'],status='ok' if solvable is not None else 'solvability_unknown',solvable=solvable,
          top2_relevance=sum(labels[q,i]==2 for i in required)/2 if solvable else None,top2_slots=2 if solvable else 0,
          known_relevant_hit_at_20=len(set(ids[:20])&positive)/len(positive) if positive else None,
          ndcg_at_5_complete_subset=ndcg,empty_slots=max(0,2-len(required))))
    by={(r['query_id'],r['config']):r for r in rows};deltas=[]
    for q in sorted({r['query_id'] for r in rows}):
        for name,hi,lo in [('review_B_minus_A','text_review','text'),('review_D_minus_C','full','text_als'),('als_C_minus_A','text_als','text'),('als_D_minus_B','full','text_review')]:
            a=by.get((q,hi),{}).get('top2_relevance');b=by.get((q,lo),{}).get('top2_relevance')
            deltas.append(dict(query_id=q,comparison=name,delta=None if a is None or b is None else a-b))
    write_rows(Path(out)/'choice_per_query.jsonl',rows);write_rows(Path(out)/'paired_deltas.jsonl',deltas)
    write_json(pool/'choice_lock.json',dict(status='signed',adjudicated_labels=len(labels),labels_sha256=__import__('ranking.io',fromlist=['sha']).sha(labels_path)))
    return rows

def explanation_pool(release,pool,model_runs,out,planned_path=None):
    pool=Path(pool);out=Path(out)
    if not (pool/'choice_lock.json').exists():raise ValueError('Choice labels must be adjudicated and locked before explanation material release')
    rank=load_ranker(release);rows=read_rows(model_runs)
    plan=None
    if planned_path:
        plan=[(r['run_id'],r['case_id']) for r in read_rows(planned_path)]
    attempts=aggregate_attempts(rows,plan);claims=[];decoder=[];rng=random.Random(17)
    raw=[]
    for r in attempts['selected']:
        for c in r.get('claims',[]):raw.append((r,c))
    rng.shuffle(raw)
    for j,(r,c) in enumerate(raw,1):
        bid=f'C{j:05d}';i=c['item_id'];es=[rank.evidence[e] for e in c['evidence_ids'] if e in rank.evidence]
        claims.append(dict(blind_claim_id=bid,claim=c.get('text',c.get('claim')),product=rank.products.get(i),evidence=es,
          citation_structural_error=any(e not in rank.evidence or rank.evidence[e]['item_id']!=i for e in c['evidence_ids'])))
        decoder.append(dict(blind_claim_id=bid,case_id=r['case_id'],claim_id=c['claim_id'],run_id=r['run_id']))
    write_rows(out/'explanation_materials.jsonl',claims);write_rows(out/'_private/explanation_decoder.jsonl',decoder)
    for judge in ['A','C']:write_rows(out/f'claim_labels_{judge}_blank.jsonl',[dict(blind_claim_id=c['blind_claim_id'],judge=judge,supported=None,error_type=None) for c in claims])
    write_json(out/'attempt_metrics.json',{k:v for k,v in attempts.items() if k!='selected'})

def claim_metrics(labels,planned_claims):
    rows=read_rows(labels);ids={r['blind_claim_id'] for r in rows}
    if len(ids)!=len(rows):raise ValueError('duplicate adjudicated claim label')
    if any(type(r['supported']) is not bool for r in rows):raise ValueError('missing adjudicated boolean')
    n=len(rows);return dict(reviewed_claims=n,supported_claims=sum(r['supported'] for r in rows),support_rate=sum(r['supported'] for r in rows)/n if n else None,planned_claims=planned_claims,missing_claims=planned_claims-n,error_counts={t:sum(r.get('error_type')==t for r in rows) for t in ['wrong_item','wrong_variant','wrong_direction','unknown_asserted','contradiction']})

def main():
    p=argparse.ArgumentParser();p.add_argument('--release',required=True);p.add_argument('--runs',required=True);p.add_argument('--out',required=True);a=p.parse_args();print(selection_pool(a.release,a.runs,a.out))
if __name__=='__main__':main()
