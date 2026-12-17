import math
from collections import defaultdict

def recall_ndcg(ranked, positives, k=10):
    positives=set(positives)
    if not positives:return None,None
    ranked=list(dict.fromkeys(ranked))[:k]
    hits=[j for j,i in enumerate(ranked) if i in positives]
    dcg=sum(1/math.log2(j+2) for j in hits)
    idcg=sum(1/math.log2(j+2) for j in range(min(k,len(positives))))
    return len(hits)/len(positives),dcg/idcg

def aggregate_attempts(rows, planned=None):
    unique={}
    for r in rows:
        key=(r['run_id'],r['case_id'],r['attempt_id'])
        if key in unique and unique[key]!=r:raise ValueError('conflicting attempt contents')
        unique[key]=r
    cases=defaultdict(list)
    for r in unique.values():cases[(r['run_id'],r['case_id'])].append(r)
    plan=set(planned) if planned is not None else set(cases)
    if set(cases)-plan:raise ValueError('unplanned cases')
    selected=[]; first=0
    for key in plan:
        rs=sorted(cases[key],key=lambda r:r['attempt_id'])
        first+=bool(rs and rs[0]['status']=='ok')
        good=[r for r in rs if r['status']=='ok']
        if good:selected.append(good[0])
    return dict(planned_cases=len(plan),attempts=len(unique),success_cases=len(selected),first_success_cases=first,
      failed_or_missing_cases=len(plan)-len(selected),timeouts=sum(r['status']=='timeout' for r in unique.values()),
      success_rate=len(selected)/len(plan) if plan else None,selected=selected)
