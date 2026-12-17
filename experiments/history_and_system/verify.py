from common import *
import numpy as np
from collections import Counter,defaultdict
from math import log2
from statistics import mean
episodes=load('episodes.csv')
assert len(episodes)==1398
metrics={}; test=Counter()
for r in episodes:
    target=set(r['target_ids'].split('|'))
    test.update(target)
    for m in ['pop','als','knn']:
        ids=r[m+'_ids'].split('|')
        assert len(ids)==len(set(ids))==min(10,int(r['candidates']))
        dcg=sum(1/log2(j+2) for j,i in enumerate(ids) if i in target)
        ideal=sum(1/log2(j+2) for j in range(min(10,len(target))))
        assert abs(dcg/ideal-float(r[m+'_ndcg']))<1e-10
        assert abs(len(target.intersection(ids))/len(target)-float(r[m+'_recall']))<1e-10
        if m!='pop':
            active=int(r['history' if m=='als' else 'knn_linked'])>0
            assert active==bool(int(r[m+'_active']))
            if not active:assert r[m+'_ids']==r['pop_ids']
def group(rows,name):
    return [r for r in rows if name=='all' or r['band']==name or name=='history' and int(r['history'])>0]
def macro(rows,key):
    d=defaultdict(list)
    for r in rows:d[r['user']].append(float(r[key]))
    return mean(map(mean,d.values()))
for row in load('history.csv'):
    sub=group(episodes,row['group'])
    for k in ['recall','ndcg']:
        value=macro(sub,row['method']+'_'+k)
        metrics[row['group'],row['method'],k]=value
        assert abs(value-float(row[k]))<1e-10
for x in load('paired.csv'):
    m,b=x['contrast'].split(' minus ')
    delta=metrics[x['group'],m,x['metric']]-metrics[x['group'],b,x['metric']]
    assert abs(delta-float(x['delta']))<1e-10 and float(x['lo'])-1e-10<=delta<=float(x['hi'])+1e-10
    assert sum(int(x[k]) for k in ['wins','ties','losses'])==int(x['users'])
conditional=[]
for m in ['als','knn']:
    for active in ['0','1']:
        sub=[x for x in episodes if x[m+'_active']==active]
        for method in ['pop',m]:
            conditional.append(dict(signal=m,active=active,method=method,episodes=len(sub),
                users=len(set(x['user'] for x in sub)),recall=macro(sub,method+'_recall'),ndcg=macro(sub,method+'_ndcg')))
save('conditional.csv',conditional)
for a in load('activation.csv'):
    sub=group(episodes,a['group'])
    assert sum(int(x[a['method']+'_active']) for x in sub)==int(a['active'])==len(sub)-int(a['fallback'])
curve=load('catalog_curve.csv')
assert len(curve)==2977 and all(test[x['item']]==int(x['targets']) for x in curve)
assert sum(test.values())==1425==sum(int(x['targets']) for x in curve)
assert sum(int(x['train_users'])*int(x['items']) for x in load('long_tail.csv'))==552218
for r in load('concentration.csv'):
    if r['scope']=='catalog_mapped':
        for k,field in [('train','n_train'),('target','n_targets')]:
            assert abs(sum(int(x['train' if k=='train' else 'targets']) for x in curve[:int(r['k'])])/int(r[field])-float(r[k+'_share']))<1e-10
turns=load('turns.csv')
ui=load('ui_dialogue.csv')
assert len(turns)==len(ui)==75
for x,y in zip(turns,ui):
    assert all(x[k]==y[k] for k in ['case','turn','status','ids'])
    if x['errors']=='state_or_rank':
        assert y['delta']=='price_conflict' and y['ranking_request']=='0'
    x['filter_pass']=int(x['errors'] in ('','state_or_rank'))
report=[]
for d in load('dialogue.csv'):
    rows=[r for r in turns if d['group'] in ('all',r['group'])]
    failed={r['case'] for r in rows if not r['filter_pass']}
    report.append(dict(group=d['group'],scripts=d['scripts'],strict_pass=d['passed'],
        filter_and_status_pass=int(d['scripts'])-len(failed),turns=len(rows),
        strict_turns=d['turns_passed'],filter_and_status_turns=sum(x['filter_pass'] for x in rows)))
save('dialogue_audit.csv',report)
assert all(r['same_state']=='1' and r['status']=='ok' for r in load('mode_replay.csv'))
feedback=load('feedback.csv')
summary=[]
for m in ['text_als','itemknn']:
    bystar={s:{r['seed']:r for r in feedback if r['mode']==m and r['stars']==s} for s in ['1','5']}
    assert bystar['1'].keys()==bystar['5'].keys()
    for s,grouped in bystar.items():
        summary.append(dict(mode=m,stars=s,profiles=len(grouped),usable=sum(int(x['valid'])>0 for x in grouped.values()),
            top3_signal=sum(int(x['active']) for x in grouped.values()),changed_vs_baseline=sum(int(x['changed']) for x in grouped.values()),
            changed_1_vs_5=sum(bystar['1'][i]['ids']!=bystar['5'][i]['ids'] for i in grouped)))
save('feedback_summary.csv',summary)
lat=[]
for filename,fields in [('service_trials',['before_ms','ranking_ms','after_ms','total_ms']),('ui_trials',['ms'])]:
    data=load(filename+'.csv')
    assert len(data)==150 and all(x['status']=='ok' and x['cards']=='3' for x in data)
    assert len({(x['cycle'],x['query'],x['executed']) for x in data})==150
    for m in ['text','text_review','text_als','itemknn','review_semantic']:
        rows=[x for x in data if x['executed']==m and x['cycle']!='0']
        assert len(rows)==24
        for field in fields:
            values=[float(x[field]) for x in rows]
            lat.append(dict(layer=filename,mode=m,stage=field,n=len(values),p50_ms=np.median(values),p95_ms=np.percentile(values,95)))
save('latency.csv',lat)
quotes=[i for x in turns for i in x['quote_ids'].split('|') if i]
model_turns=load('model_turns.csv')
assert len(model_turns)==48 and len(set(x['case'] for x in model_turns))==16
complete=sum(all(x['passed']=='1' for x in model_turns if x['case']==case) for case in set(x['case'] for x in model_turns))
assert not any('filter' in x['errors'] or 'quote' in x['errors'] for x in turns)
audit=dict(historical_episodes=len(episodes),historical_users=len({x['user'] for x in episodes}),
    model_tasks=16,model_scripts_passed=complete,model_turns_passed=sum(int(x['passed']) for x in model_turns),
    model_token_retained=sum(int(x['preserved']) for x in model_turns),
    full_ui_service_agreement=len(turns),citation_appearances=len(quotes),unique_citations=len(set(quotes)),
    dialogue=report[0],service_warm_trials=120,ui_warm_trials=120,mode_replays=5,
    scope='Structural quote checks only. Status flag exception is post-hoc. Feedback uses 5 shared mapped seeds per category and synthetic single-star inputs.',
    hashes={f.name:digest(f) for f in OUT.iterdir() if f.suffix in ('.py','.json','.csv') and f.name!='audit.json'})
write('audit.json',audit)
print({k:v for k,v in audit.items() if k!='hashes'})
