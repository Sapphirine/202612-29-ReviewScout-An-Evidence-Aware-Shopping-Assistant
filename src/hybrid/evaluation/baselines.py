"""Prepare controlled cases for C; does not call an LLM or fabricate outputs."""
import argparse,hashlib,random
from pathlib import Path
from ranking import load_ranker
from ranking.core import Ranker
from ranking.io import read_rows,write_rows,write_json

def prepare(release,tasks_path,out,k=10,seed=7):
    rank=load_ranker(release);tasks=read_rows(tasks_path);out=Path(out)
    if out.exists():raise FileExistsError(out)
    cases=[];system=[]
    for t in tasks:
        q=t['query'];qid=t['query_id'];profile=t.get('profile',{'kind':'anonymous'})
        compatible=[i for i,p in rank.products.items() if q.get('category') is None or p['category']==q['category']]
        # Candidate sampling is independent of all participating rankings.
        fixed=sorted(compatible,key=lambda i:hashlib.sha256(f'{seed}:{qid}:{i}'.encode()).hexdigest())[:k]
        base=rank(q,profile,'text',limit=k)['items'];full=rank(q,profile,'full',limit=k)['items']
        pools={'fixed':fixed,'catalog_bm25':[x['item_id'] for x in base],'catalog_full':[x['item_id'] for x in full]}
        for pool_name,ids in pools.items():
            material=[];es=[]
            for i in ids:
                seen=set();picked=[]
                for e in rank.evidence_by_item.get(i,[]):
                    if e['item_id']==i and e['review_id'] not in seen:
                        seen.add(e['review_id']);picked.append(e)
                    if len(picked)==3:break
                es.extend(picked)
                material.append(dict(item_id=i,product={key:rank.products[i].get(key) for key in ['title','category','product_text','price_usd','attributes','detail_asin']},evidence=picked))
            for with_als in ([False,True] if pool_name=='fixed' and rank.vector(profile)[0] is not None else [False]):
                limited=Ranker([rank.products[i] for i in ids],es,{i:rank.factors[i] for i in ids if i in rank.factors},rank.profiles,dict(rank.config,popularity={}))
                conf='full' if with_als else 'text_review';response=limited(q,profile,conf,limit=2)
                als_scores={}
                if with_als:
                    x=rank.vector(profile)[0]
                    import numpy as np
                    als_scores={i:float(np.dot(x,rank.factors[i])) if i in rank.factors else None for i in ids}
                case_id=f"{rank.config['release_id']}:{qid}:direct_llm:selection:{pool_name}:als{int(with_als)}"
                payload=dict(case_id=case_id,method_id='direct_llm' if pool_name=='fixed' else 'retrieval_llm',stage='selection',query_id=qid,
                  query=q,profile=dict(profile,seen_item_ids=sorted(rank.vector(profile)[3])),input_text=t.get('input_text',''),pool_id=f'{qid}:{pool_name}',candidate_ids=ids,candidates=material,
                  als_scores=als_scores,als_score_meaning='Uncalibrated explicit-rating factor dot product; null means unavailable.' if with_als else None,
                  seed=seed,release_id=rank.config['release_id'],instruction='Return at most two candidate item IDs, or abstain. Exclude seen_item_ids. Check every hard condition; unknown does not satisfy. Distinguish negative evidence. Cite only provided evidence IDs.')
                cases.append(payload);system.append(dict(case_id=case_id.replace(':direct_llm:',':system:').replace(':retrieval_llm:',':system:'),pool_id=payload['pool_id'],with_als=with_als,query_id=qid,response=response))
    write_rows(out/'selection_cases_for_C.jsonl',cases);write_rows(out/'restricted_system_results.jsonl',system)
    write_json(out/'status.json',dict(status='awaiting_C_real_model_outputs',planned_cases=len(cases),k=k,seed=seed,synthetic=rank.config['synthetic'],limitations='Freeze model, prompt, token budget, subset and candidate/evidence order on development tasks before blind release. No model calls were made by B.'))
    return len(cases)

def validate_model_selection(case,raw_ids,ranker):
    from ranking.core import checks
    candidates=set(case['candidate_ids']);raw=list(raw_ids);valid=[];errors=[]
    for i in raw:
        if i not in candidates:errors.append(dict(item_id=i,error='outside_pool'));continue
        if i in case.get('profile',{}).get('seen_item_ids',[]):errors.append(dict(item_id=i,error='already_rated'));continue
        if i in valid:errors.append(dict(item_id=i,error='duplicate'));continue
        c=checks(ranker.products[i],case['query'])
        if not all(v=='satisfied' for v in c.values()):errors.append(dict(item_id=i,error='hard_condition',checks=c));continue
        valid.append(i)
    if len(raw)>2:errors.append(dict(error='more_than_two'))
    return dict(raw_ids=raw,validated_ids=valid[:2],violations=errors)
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--release',required=True);p.add_argument('--tasks',required=True);p.add_argument('--out',required=True);p.add_argument('--k',type=int,default=10);a=p.parse_args();print(prepare(a.release,a.tasks,a.out,a.k))
