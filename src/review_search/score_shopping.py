"""Score the method-masked catalog judgments. No external data or calls."""
import csv
import json
import re
from pathlib import Path
from statistics import mean
from hashlib import sha256
import numpy as np

root=Path(__file__).resolve().parent
out=root.parents[1]/'experiments'/'shopping'
def read(path):
    return path.read_text(encoding='utf-8-sig')

def save(name, rows):
    with (out/name).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

def digest(name):
    return sha256((out/name).read_bytes()).hexdigest()

cases=json.loads(read(out/'replay.json'))
labels={x['code']:x['grade'] for x in csv.DictReader(read(out/'labels.csv').splitlines())}
assert len(cases)==48 and set(labels)=={c for r in cases for c in r['codes'].values()}
methods=['M0','M1','M2','M3']
scenes=[r for r in cases if r['stratum']=='scenario']
assert len(scenes)==24
def score(r,ids,universe):
    def grade(i):
        return labels[r['codes'][i]]
    def relevance(i):
        return {'2':2,'1':1,'0':0,'hard_unknown':0,'hard_violation':0}[grade(i)]
    def dcg(items):
        return sum((2**relevance(i)-1)/np.log2(k+2) for k,i in enumerate(items))
    ideal=dcg(sorted(universe,key=relevance,reverse=True)[:3])
    hits=sum(grade(i)=='2' for i in ids)
    return dict(hit=int(hits>0),precision=hits/len(ids) if ids else 0,
                ndcg=dcg(ids)/ideal if ideal else 0,positive_pool=int(ideal>0),
                violation=sum(grade(i)=='hard_violation' for i in ids),
                unknown=sum(grade(i)=='hard_unknown' for i in ids),cards=len(ids))

per=[]; summary=[]; sensitivity=[]; paired=[]
timing=list(csv.DictReader(read(out/'timing.csv').splitlines()))
records=list(csv.DictReader(read(out/'rankings.csv').splitlines()))
assert len(timing)==576 and len(records)==192
assert sum(x['prior_top3_equal']=='True' for x in records)==96
for r in cases:
    q=r['case']
    docs={i for items in r['top'].values() for i in items}
    for m,ids in r['top'].items():
        assert len(set(ids))==len(ids)==min(3,len(r['pool'])) and set(ids)<=r['pool'].keys()
        record=next(x for x in records if x['method']==m and x['case']==q)
        assert record['top3']=='|'.join(ids)
        per.append(dict(case=q,stratum=r['stratum'],method=m,
                        grades='|'.join(labels[r['codes'][i]] for i in ids),
                        **score(r,ids,docs)))
save('per_request.csv',per)
def agg(rows):
    return dict(n=len(rows),hits=sum(x['hit'] for x in rows),qhit3=mean(x['hit'] for x in rows),
                precision3=mean(x['precision'] for x in rows),pooled_ndcg3=mean(x['ndcg'] for x in rows))

values={}
for m in methods:
    rows=[x for x in per if x['method']==m]
    scored=[x for x in rows if x['stratum']=='scenario']
    values[m]=np.array([[x[k] for k in ('hit','precision','ndcg')] for x in scored])
    ms=[float(t['ms']) for t in timing if t['method']==m and t['case'] in {x['case'] for x in scored}]
    cards=sum(x['cards'] for x in scored)
    summary.append(dict(method=m,**agg(scored),cards=cards,structured_filter_violations=0,
        request_conflicts=sum(x['violation'] for x in scored),unverified_requirements=sum(x['unknown'] for x in scored),
        rank_p50_ms=np.median(ms),rank_p95_ms=np.percentile(ms,95),
        exact_fully_supported_of_16=sum(x['hit'] for x in rows if x['stratum']=='exact'),
        correct_empty_of_8=sum(x['cards']==0 for x in rows if x['stratum']=='no_solution_or_uncertain')))
    for name,group in [('positive_ge3',lambda n:n>=3),('positive_1_2',lambda n:0<n<3),
                       ('positive_0',lambda n:n==0),('nonzero',lambda n:n>0),
                       ('mapped_only',lambda n:n>0),('mapped_ge3',lambda n:n>=3)]:
        rows=[]
        for r in scenes:
            if not group(sum(v>0 for v in r['pool'].values())):continue
            arms=r['mapped'] if name.startswith('mapped') else r['top']
            rows.append(score(r,arms[m],set().union(*arms.values())))
        sensitivity.append(dict(method=m,subset=name,**agg(rows)))
save('main.csv',summary)
save('coverage.csv',sensitivity)
draws=np.random.default_rng(7).integers(0,24,(10000,24))
for a,b in [('M3','M0'),('M1','M0'),('M2','M0'),('M2','M1'),('M3','M2')]:
    for j,metric in enumerate(['qhit3','precision3','pooled_ndcg3']):
        delta=values[a][:,j]-values[b][:,j]
        lo,hi=np.percentile(delta[draws].mean(axis=1),[2.5,97.5])
        paired.append(dict(comparison=a+' minus '+b,metric=metric,wins=sum(delta>0),ties=sum(delta==0),
                           losses=sum(delta<0),difference=delta.mean(),lower95=lo,upper95=hi))
save('paired.csv',paired)
tie=[]
for n in range(100):
    hits=[any(labels[r['codes'][i]]=='2' for i in r['draws'][n]) for r in scenes]
    tie.append(dict(draw=n,hits=sum(hits),qhit3=mean(hits)))
save('ties.csv',tie)
prior=root/'blind'/'model_fix_run'
old=json.loads(read(prior/'private.json'))
judges={k:v['verdict'] for n in range(1,4) for k,v in json.loads(read(prior/f'judge{n}.json'))['cards'].items()}
compare=[]
for r in cases:
    prev=next(c for c in old if c['case_id']==r['case'])
    for token,i in prev['decoder'].items():
        if i in r['codes']:
            code=r['codes'][i]
            compare.append(dict(code=code,prior=judges[token],current=labels[code],qualified_agree=int((judges[token]=='2')==(labels[code]=='2'))))
save('label_check.csv',compare)
# Post-hoc sensitivity only. Reference items are examples, not exhaustive judgments.
tasks={t['case_id']:t for t in json.loads(read(root/'blind/ai48_run/sealed.json'))['tasks']}
old_grade={x['code']:x['prior'] for x in compare}
checks=[]
for r in scenes:
    refs=set(re.findall(r'\b[A-Z0-9]{10}\b',tasks[r['case']]['verification_note']))
    assert refs and refs<=r['pool'].keys()
    for m,ids in r['top'].items():
        codes=[r['codes'][i] for i in ids]
        checks.append(dict(case=r['case'],method=m,reference_items='|'.join(sorted(refs)),
            reference_hit=int(bool(refs.intersection(ids))),
            current_hit=int(any(labels[c]=='2' for c in codes)),
            conservative_hit=int(any(labels[c]==old_grade.get(c,'2')=='2' for c in codes)),
            top1_qualified=int(labels[codes[0]]=='2')))
save('reference_check.csv',checks)
for m in methods:
    print(m, {k:sum(x[k] for x in checks if x['method']==m)
              for k in ('reference_hit','current_hit','conservative_hit','top1_qualified')})
audit=dict(unique_labels=len(labels),prior_overlap=len(compare),qualified_agree=sum(x['qualified_agree'] for x in compare),
           prior_rankings_matched=96,scenario_count=24,exact_count=16,empty_count=8,
           ties_hit_range=[min(x['hits'] for x in tie),max(x['hits'] for x in tie)],
           ties_mean_qhit3=mean(x['qhit3'] for x in tie),ranking_calls=576,
           hashes={p.name:digest(p.name) for p in out.iterdir() if p.suffix in ('.csv','.json') and p.name!='audit.json'})
(out/'audit.json').write_text(json.dumps(audit,indent=2),encoding='utf-8')
print({k:v for k,v in audit.items() if k!='hashes'})
