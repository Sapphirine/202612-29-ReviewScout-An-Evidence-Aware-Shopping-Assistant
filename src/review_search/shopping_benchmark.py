"""Offline, anonymous ranking replay. Run from the workspace with python -B."""
import csv
import json
import os
import random
import sys
from pathlib import Path
from time import perf_counter
from hashlib import sha256
from statistics import median

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / '.deps'))
os.environ.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1')
import numpy as np
from exact_rank import ExactExperiment, matches_model
from review_retrieval import checks, order, sha, RELEASE
from ai_rule_replay import MODELS

OUT = HERE.parents[1] / 'experiments' / 'shopping'
OUT.mkdir(exist_ok=True)
def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))

def save(name, obj):
    (OUT/name).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')

def csvout(name, rows):
    with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

def run():
    sealed=HERE/'blind/ai48_run/sealed.json'
    tasks=read(sealed)['tasks']
    prev={c['case_id']:c for c in read(HERE/'blind/model_fix_run/private.json')}
    assert len(tasks)==48
    save('protocol.json',dict(tasks_sha256=sha(sealed),release=sha(RELEASE/'release.json'),
        index=read(HERE/'index/manifest.json'),code=sha(Path(__file__)),
        primary='QHit@3, M3 vs M0, 24 scenarios; exploratory; practical difference 0.05',
        methods=['M0 training distinct users','M1 product BM25','M2 lexical product + reviews','M3 M2 + semantic reviews'],
        controls='shared eligible IDs, anonymous, frozen queries + model tokens; exact and empty controls separate',
        metrics='2 qualifies, 1 partial, 0/hard_unknown/hard_violation zero; pooled graded nDCG@3 (zero if no gain)',
        judging='single assistant catalog assessment, method and rank masked, no reviews or generated claims; not independent',
        latency='CPU rank only incl. common eligibility pass, excludes model load, UI and LLM, 3 warmed cycles',
        ties='item ID; 100 randomized popularity tie permutations',seed=7,bootstrap=10000))
    exp=ExactExperiment(HERE/'index')
    assert not exp.index_error
    b=exp.base
    pop=b.config['popularity']
    assert set(pop)==set(b.products) and sum(v>0 for v in pop.values())==2977
    for p in b.products.values():
        p['attributes']=dict(p['attributes'])
    def eligible(q):
        return sorted(i for i,p in b.products.items() if p['category']==q['category']
                      and matches_model(p,q.get('required_model'))
                      and all(v=='satisfied' for v in checks(p,q).values()))

    def rank(m,q,pool):
        if m in ('M2','M3'):
            response=exp.rank(dict(q,_eligible_ids=set(pool)),{'kind':'anonymous'},
                              'lexical' if m=='M2' else 'review_semantic',limit=3)
            assert not response['degraded'] and response['eligible_count']==len(pool)
            return [x['item_id'] for x in response['items']]
        items=sorted(pool,key=lambda i:(-pop[i],i))
        if m=='M0':
            return items[:3]
        # Same query, BM25 index and popularity fill as the B3 lexical arm.
        text=' '.join([q['category'].replace('_',' '),q['scenario'],*q['preferences'],
                       *(c['field'].replace('_',' ') for c in q['must'] if c['value'])]).strip()
        scores=b.text.scores(text)
        hits=order({i:scores[i] for i in pool if i in scores})[:3]
        return (hits+[i for i in items if i not in hits])[:3]

    results=[]; records=[]; packet=[]; timing=[]
    for t in tasks:
        case=t['case_id']
        q=dict(t['query'],required_model=MODELS.get(case))
        pool=eligible(q)
        assert (len(pool)==0)==(t['solution_status']=='verified_no_solution')
        methods=['M0','M1','M2','M3']
        if not results:
            for m in methods: rank(m,q,pool)
        top={}
        for rep in range(3):
            random.Random(case+str(rep)).shuffle(methods)
            for m in methods:
                start=perf_counter()
                current=eligible(q)
                ids=rank(m,q,current)
                ms=(perf_counter()-start)*1000
                assert pool==current and set(ids)<=set(pool) and len(set(ids))==len(ids)==min(3,len(pool))
                assert top.setdefault(m,ids)==ids
                timing.append(dict(case=case,method=m,cycle=rep+1,ms=round(ms,4)))
        mapped=[i for i in pool if pop[i]>0]
        restricted={m:rank(m,q,mapped) for m in sorted(methods)} if t['stratum']=='scenario' else {}
        draws=[]
        if t['stratum']=='scenario':
            for n in range(100):
                shuffled=pool[:]
                random.Random(f'7-{case}-{n}').shuffle(shuffled)
                draws.append(sorted(shuffled,key=lambda i:-pop[i])[:3])
        allids=sorted(set().union(*top.values(),*restricted.values(),*draws))
        random.Random('packet7'+case).shuffle(allids)
        codes={i:f'{case}-{j+1:02}' for j,i in enumerate(allids)}
        for i in allids:
            p=b.products[i]
            packet.append(dict(code=codes[i],request=t['request'],price=p['price_usd'],title=p['title'],
                               description=p['product_text'],attributes=p['attributes']))
        pool_hash=sha256(json.dumps(pool).encode()).hexdigest()
        previous=prev[case]
        for m in sorted(methods):
            key={'M2':'after_lexical','M3':'after_review_semantic'}.get(m)
            same=top[m]==[previous['decoder'][i] for i in previous['arms'][key]] if key else ''
            records.append(dict(case=case,stratum=t['stratum'],method=m,candidates=len(pool),positive=len(mapped),
                pool_sha256=pool_hash,top3='|'.join(top[m]),codes='|'.join(codes[i] for i in top[m]),
                prior_top3_equal=same,median_ms=median(x['ms'] for x in timing[-12:] if x['method']==m)))
        results.append(dict(case=case,stratum=t['stratum'],query=q,pool={i:pop[i] for i in pool},
                            top=top,mapped=restricted,draws=draws,codes=codes))
    save('replay.json',results)
    save('masked_pool.json',packet)
    csvout('rankings.csv',records)
    csvout('timing.csv',timing)
    print(len(records),len(packet),'prior mismatches',sum(r['prior_top3_equal'] is False for r in records))

if __name__=='__main__':
    run()
