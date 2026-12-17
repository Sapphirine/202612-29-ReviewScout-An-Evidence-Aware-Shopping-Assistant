"""Actual pretrained query runs and structural diagnostics; no invented relevance scores."""
import argparse
from collections import defaultdict
from pathlib import Path
import statistics
import time
import numpy as np
from ranking import load_ranker
from ranking.io import read_json, write_json, sha
from ranking.core import checks
from ranking.supplement import evidence_scope


def run(root):
    root=Path(root).resolve();code=root.parents[1]
    plan=read_json(code/'results/query_tasks_frozen.json')
    rank=load_ranker(root)
    rows=[]
    for task in plan['tasks']:
        for mode in plan['modes']:
            begin=time.perf_counter()
            response=rank(task['query'],task['profile'],mode,limit=3)
            elapsed=(time.perf_counter()-begin)*1000
            hard_ok=all(all(v=='satisfied' for v in checks(rank.products[i['item_id']],task['query']).values()) for i in response['items'])
            evidence_ok=all(evidence_scope(rank.products[i['item_id']],rank.evidence[eid])['allowed_claim_scope']!='none'
                            for i in response['items'] for eid in i['evidence_ids'])
            rows.append(dict(case_id=task['case_id'],kind=task['kind'],mode=mode,query=task['query'],
                             elapsed_ms=round(elapsed,3),hard_constraints_ok=hard_ok,evidence_structure_ok=evidence_ok,
                             response=response,titles=[rank.products[i['item_id']]['title'] for i in response['items']]))
        print('QUERY_DONE',task['case_id'],flush=True)
    # Real known demo histories from training; no hand-authored preference ratings.
    for profile_id in list(rank.profiles)[:3]:
        query=dict(category='earbuds',budget_usd=100,budget_op='lt',scenario='commuting',must=[],preferences=[])
        profile=dict(kind='demo',profile_id=profile_id)
        response=rank(query,profile,'hybrid',limit=3)
        _,seen,_=rank.feedback(profile)
        rows.append(dict(case_id='PROFILE_'+profile_id,kind='real_training_demo_profile',mode='hybrid',query=query,
                         response=response,seen_exclusion_ok=not bool(seen & {i['item_id'] for i in response['items']}),
                         titles=[rank.products[i['item_id']]['title'] for i in response['items']]))
    # Repeated warm queries include every hard-filter and neural stage, not an API or UI.
    timing=[]
    q=plan['tasks'][0]['query']
    for _ in range(10):
        begin=time.perf_counter(); rank(q,config='hybrid',limit=3); timing.append((time.perf_counter()-begin)*1000)
    bymode={}
    for mode in plan['modes']:
        part=[r for r in rows if r['mode']==mode and 'elapsed_ms' in r]
        bymode[mode]=dict(cases=len(part),hard_pass=sum(r['hard_constraints_ok'] for r in part),
                          evidence_structure_pass=sum(r['evidence_structure_ok'] for r in part),
                          no_result_cases=[r['case_id'] for r in part if not r['response']['items']],
                          neural_degraded_cases=[r['case_id'] for r in part if r['response']['degraded_components']],
                          elapsed_median_ms=float(np.median([r['elapsed_ms'] for r in part])),
                          elapsed_p95_ms=float(np.percentile([r['elapsed_ms'] for r in part],95)))
    changes={}
    for mode in plan['modes'][1:]:
        total=changed=0
        for task in plan['tasks']:
            left=next(r for r in rows if r['case_id']==task['case_id'] and r['mode']=='text')
            right=next(r for r in rows if r['case_id']==task['case_id'] and r['mode']==mode)
            if left['response']['items'] or right['response']['items']:
                total+=1
                changed+=[i['item_id'] for i in left['response']['items']] != [i['item_id'] for i in right['response']['items']]
        changes[mode]=dict(changed_cases=changed,nonempty_cases=total,interpretation='Different ranking is not proof of better relevance')
    summary=dict(scope=plan['scope'],frozen_plan_sha256=sha(code/'results/query_tasks_frozen.json'),
                 protocol_version=plan['protocol_version'],components=plan['components'],
                 ranking_source_sha256={name:sha(code/'ranking'/name) for name in ['__init__.py','core.py','hybrid.py','neural.py']},
                 modes=bymode,changes_vs_text=changes,query_case_count=len(plan['tasks']),
                 real_training_profiles=3,profile_seen_exclusion_pass=sum(r.get('seen_exclusion_ok',False) for r in rows),
                 warm_latency=dict(n=10,p50_ms=float(np.median(timing)),p95_ms=float(np.percentile(timing,95)),samples_ms=timing),
                 human_relevance_metrics=None,real_llm_calls=0,
                 limitations=['No human relevance labels; do not infer ranking improvement from these checks.',
                              'English pretrained models; Chinese input is not validated.',
                              'Latency measured on B CPU, excludes UI and network/LLM.',
                              'Personalization profiles are old training histories, not independent new users.'])
    write_json(code/'results/query_runs.json',rows);write_json(code/'results/query_summary.json',summary)
    print(summary)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--release',required=True);a=p.parse_args();run(a.release)
