"""Paired scene benchmark and blinded publication of top-three candidates."""
from collections import Counter
from pathlib import Path
from random import SystemRandom, Random
from time import perf_counter
from uuid import uuid4

import numpy as np

from exact_rank import ExactExperiment, serving_factory
from blind_eval import read, write
from review_retrieval import HERE, sha
from ai_rule_replay import MODELS
from electronics import load_catalog, respond
from rank_explanation import rank_with_trace
from ranking_adapter import price_matches
from model_filter import matches_model
from scene_evidence import LABELS, verdict

OUT = HERE/'blind/scene_acceptance'
TASKS = HERE/'blind/scene_independent_tasks.json'
ARMS = ('lexical','current_b3','gated_b3')


def main():
    source = read(TASKS)
    tasks = source['tasks']
    assert source['author_saw_development_rankings'] is False
    assert len(tasks)==len({t['request'] for t in tasks})==24
    assert Counter(t['aspect'] for t in tasks)=={'quiet_typing':12,'call_microphone':12}
    OUT.mkdir(exist_ok=False)
    write(OUT/'freeze.json',dict(tasks_sha256=sha(TASKS), arms=ARMS, thresholds=dict(
        min_gain_vs_b3=.05,min_support=.90,max_hard_failures=0),
        policy_sha256=sha(HERE/'scene_evidence.py'), scene_rank_sha256=sha(HERE/'scene_rank.py')))
    catalog = load_catalog()
    exp = ExactExperiment(HERE/'index')
    assert not exp.index_error
    before = serving_factory(catalog,scene_gate=False,experiment=exp)
    gated = serving_factory(catalog,scene_gate=True,experiment=exp)
    exp.base.models.encode(['warm query'])
    frozen = read(HERE/'blind/ai48_run/sealed.json')['tasks']

    def response(task, arm, model=None):
        query=task['query']
        patch={k:v for k,v in query.items() if k!='must'}
        if model:
            patch['required_model']=model
        for cond in query['must']:
            patch[cond['field']]=cond['value']
        config='text_review' if arm=='lexical' else 'review_semantic'
        engine=gated if arm=='gated_b3' else before
        measured=[]
        def backend(request, profile, config, *, limit):
            start=perf_counter()
            result=rank_with_trace(engine,catalog,request,profile,config,limit)
            measured.append((perf_counter()-start)*1000)
            return result
        backend.wireless_source=engine.wireless_source
        _,result=respond(task['request'],None,catalog,None,query_patch=patch,ranker=backend,config=config)
        assert result['status'] in ('ok','no_matches'),(task['case_id'],arm,result['status'])
        for card in result['cards']:
            assert price_matches(card['price_usd'],query) and matches_model(card,model)
            for excerpt in card['evidence']+([card['retrieved_excerpt']] if card.get('retrieved_excerpt') else []):
                assert excerpt['item_id']==card['item_id']
                assert not card['detail_asin'] or excerpt['variant_asin']==card['detail_asin']
                assert excerpt['raw_text'][excerpt['start']:excerpt['end']]==excerpt['quote']
        return result, measured[0] if measured else None

    cases, packets, timings = [], [], {arm:[] for arm in ARMS}
    rng=SystemRandom()
    for n, task in enumerate(tasks):
        cards, arm_results, quotes, output = {}, {}, {}, {}
        ordered = list(ARMS)
        Random(n+11).shuffle(ordered)
        for arm in ordered:
            result,elapsed=response(task,arm)
            timings[arm].append(elapsed)
            output[arm]=[]
            for card in result['cards']:
                item=card['item_id']
                entry=cards.setdefault(item,dict(card_id=uuid4().hex[:16], title=card['title'],
                    product_text=(card.get('product_text') or '')[:1000],price_usd=card['price_usd'],
                    subtype=card.get('detail_asin'),citations=[]))
                excerpt=(card.get('evidence') or [card.get('retrieved_excerpt')])[0]
                cid=None
                if excerpt:
                    key=(item,excerpt['evidence_id'])
                    if key not in quotes:
                        quotes[key]=uuid4().hex[:16]
                        entry['citations'].append(dict(id=quotes[key], quote=excerpt['quote'],
                            scope='exact_variant' if card['detail_asin'] else 'parent_product'))
                    cid=quotes[key]
                output[arm].append(dict(card=entry['card_id'],citation=cid, item=item,
                                        scores=card['component_scores']))
                if arm=='gated_b3' and excerpt:
                    assert verdict(task['aspect'],excerpt['quote'])=='supports'
            arm_results[arm]=dict(status=result['status'],ranking_ms=elapsed,explanation=result['explanation'])
        p=list(cards.values())
        rng.shuffle(p)
        for card in p:
            rng.shuffle(card['citations'])
        packets.append(dict(case_id=task['case_id'],request=task['request'],
                            aspect=LABELS[task['aspect']],cards=p))
        cases.append(dict(case_id=task['case_id'],aspect=task['aspect'],arms=output, diagnostics=arm_results))
    for n in (1,2):
        write(OUT/f'batch{n}.json',packets[n-1::2])
    write(OUT/'private.json',cases)
    write(OUT/'latency.json',{m:dict(p50=float(np.percentile(ts,50)),p95=float(np.percentile(ts,95)),n=len(ts))
                            for m,ts in timings.items()})
    print('Blind packets ready',len(cases),sum(len(t['cards']) for t in packets),flush=True)
    results=Counter()
    for task in frozen:
        for arm in ARMS:
            result,_=response(task,arm,MODELS.get(task['case_id']))
            if task['solution_status']=='verified_no_solution':
                assert result['status']=='no_matches' and not result['cards']
                results[arm+'_clean_no_solution']+=1
            results[arm+'_cases']+=1
            results[arm+'_cards']+=len(result['cards'])
    write(OUT/'frozen_regression.json',results)
    print('Frozen regression',results,flush=True)


if __name__=='__main__':
    main()
