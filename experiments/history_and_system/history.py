from common import *
from collections import Counter,defaultdict
import numpy as np
import pyarrow.parquet as pq
from math import ceil
a=ROOT/'src/data'
train=next((a/'training').glob('*/training'))
catalog=next((a/'catalog').glob('*/catalog'))
P={r['item_id']:r['category'] for r in pq.read_table(catalog/'products.parquet',columns=['item_id','category']).to_pylist()}
b1=ROOT/'src/collaborative/artifacts/b-reviewed-20261210-v1'
b2=ROOT/'src/hybrid/artifacts/b-hybrid-20261210-v1'
uf=read(b1/'model_private/user_factors.json')
f=read(b1/'serving/factors.json')
pop=read(b1/'serving/config.json')['popularity']
g=read(b2/'serving/itemknn.json')['neighbors_by_seed']
s=read(train/'split.json')
cold=set(s['cold_user_ids'])
seen=defaultdict(set)
likes=defaultdict(list)
targets=defaultdict(set)
freq=Counter()
hist=Counter()
for batch in pq.ParquetFile(train/'ratings.parquet').iter_batches(30000):
    for r in batch.to_pylist():
        i,v,t=r['item_id'],r['user_id'],r['timestamp_ms']
        if v in cold:continue
        if t<s['train_end_ms_exclusive']:
            hist[v]+=1
            freq[i]+=1
            if r['rating']>=4:likes[v].append(i)
        if i not in f:continue
        if t<s['valid_end_ms_exclusive']:seen[v].add(i)
        elif r['rating']>=4:targets[v,P[i]].add(i)
assert set(hist)==set(uf) and set(freq)&P.keys()==f.keys()
assert all(freq[i]==pop[i] for i in P) and sum(hist.values())==s['fit_rows']
def band(n):
    return '0' if not n else '1-2' if n<=2 else '3-5' if n<=5 else '6-10' if n<=10 else '11+'
cats=defaultdict(set)
for i in f:cats[P[i]].add(i)
episodes=[]
test=Counter()
for (v,c),tar in sorted(targets.items()):
    tar=tar-seen[v]
    if not tar:continue
    test.update(tar)
    pool=cats[c]-seen[v]
    kn=Counter()
    for seed in likes[v]:
        for i,w in g.get(seed,[]):kn[i]+=w
    linked=sum(kn[i]>0 for i in pool)
    base=sorted(pool,key=lambda i:(-pop[i],i))[:10]
    als=sorted(pool,key=lambda i:(-np.dot(uf[v],f[i]),i))[:10] if v in uf else base
    knn=sorted(pool,key=lambda i:(-kn[i],-pop[i],i))[:10] if linked else base
    row=dict(user=v,category=c,history=hist[v],band=band(hist[v]),candidates=len(pool),
        target_ids='|'.join(sorted(tar)),positive_seeds=len(likes[v]),knn_linked=linked,
        als_active=int(v in uf),knn_active=int(linked>0),als_changed=int(als!=base),knn_changed=int(knn!=base))
    for m,ids in zip(['pop','als','knn'],[base,als,knn]):
        gains=[1/np.log2(j+2) for j,i in enumerate(ids) if i in tar]
        row[m+'_ids']='|'.join(ids)
        row[m+'_recall']=len(gains)/len(tar)
        row[m+'_ndcg']=sum(gains)/sum(1/np.log2(j+2) for j in range(min(10,len(tar))))
    episodes.append(row)
save('episodes.csv',episodes)
write('training.json',dict(users=len(hist),items=len(freq),ratings=sum(hist.values()),
    sparsity=1-sum(hist.values())/(len(hist)*len(freq)),mean_history=np.mean(list(hist.values())),
    median_history=np.median(list(hist.values())),catalog_items=len(P),mapped_items=len(f),
    test_targets=sum(test.values()),distinct_test_items=len(test),cold_reserved=len(cold),
    training_cutoff=s['train_end_ms_exclusive'],test_start=s['valid_end_ms_exclusive'],
    bootstrap='10000 paired user-macro resamples, seed 7, percentile 95% CI; exploratory',
    cutoff_policy='ceil(p*N), popularity descending then item ID; inclusive column includes all ties'))
save('training_history.csv',[dict(history=k,users=v) for k,v in sorted(Counter(hist.values()).items())])
heads=[]
for scope,items in [('all_fit',freq),('catalog_mapped',f),('catalog_all',P)]:
    ranked=sorted(items,key=lambda i:(-freq[i],i))
    x=np.array([freq[i] for i in ranked])
    y=np.array([test[i] for i in ranked])
    cx=x.cumsum()/x.sum()
    cy=y.cumsum()/y.sum()
    for pct in [1,5,10,20,50]:
        k=ceil(len(x)*pct/100)
        end=int((x>=x[k-1]).sum())
        heads.append(dict(scope=scope,top_pct=pct,n_items=len(x),n_train=x.sum(),n_targets=y.sum(),k=k,
            threshold=x[k-1],train_share=cx[k-1],target_share=cy[k-1],including_ties_n=end,
            inclusive_train_share=cx[end-1],inclusive_target_share=cy[end-1]))
    if scope=='catalog_mapped':
        save('catalog_curve.csv',[dict(item=i,rank=j+1,train=x[j],targets=y[j],train_cdf=cx[j],target_cdf=cy[j])
                                  for j,i in enumerate(ranked)])
    if scope=='all_fit':
        save('long_tail.csv',[dict(train_users=n,items=count) for n,count in sorted(Counter(x).items(),reverse=True)])
save('concentration.csv',heads)
methods=['pop','als','knn']
byuser=defaultdict(list)
for r in episodes:byuser[r['user']].append(r)
stats=[];intervals=[];activation=[];user_rows=[]
for u,rows in byuser.items():
    user_rows.append(dict(user=u,band=band(hist[u]),history=hist[u],episodes=len(rows),
        **{m+'_'+k:np.mean([r[m+'_'+k] for r in rows]) for m in methods for k in ['recall','ndcg']}))
save('user_metrics.csv',user_rows)
for name in ['all','history','0','1-2','3-5','6-10','11+']:
    def selected(r):
        return name=='all' or (name=='history' and r['history']>0) or name==r['band']
    users=list(filter(selected,user_rows))
    group=list(filter(selected,episodes))
    n=len(users)
    if not n:continue
    for m in methods[1:]:
        active=sum(r[m+'_active'] for r in group)
        changed=sum(r[m+'_changed'] for r in group)
        activation.append(dict(group=name,method=m,users=n,episodes=len(group),active=active,
            fallback=len(group)-active,changed=changed,active_rate=active/len(group),fallback_rate=1-active/len(group),
            changed_rate=changed/len(group),users_ever_active=len({r['user'] for r in group if r[m+'_active']})))
    data=np.array([[u[m+'_'+k] for m in methods for k in ['recall','ndcg']] for u in users])
    rng=np.random.default_rng(7)
    boot=np.concatenate([data[rng.integers(n,size=(200,n))].mean(axis=1) for _ in range(50)])
    for j,m in enumerate(methods):
        row=dict(group=name,method=m,users=n,episodes=len(group))
        for k,label in enumerate(['recall','ndcg']):
            idx=2*j+k
            row[label]=data[:,idx].mean()
            row[label+'_lo'],row[label+'_hi']=np.percentile(boot[:,idx],[2.5,97.5])
        stats.append(row)
    for j,l in [(1,0),(2,0),(2,1)]:
        for k,label in enumerate(['recall','ndcg']):
            diff=data[:,2*j+k]-data[:,2*l+k]
            lo,hi=np.percentile(boot[:,2*j+k]-boot[:,2*l+k],[2.5,97.5])
            intervals.append(dict(group=name,contrast=methods[j]+' minus '+methods[l],metric=label,
                users=n,delta=diff.mean(),lo=lo,hi=hi,wins=sum(diff>0),ties=sum(diff==0),losses=sum(diff<0)))
save('history.csv',stats)
save('paired.csv',intervals)
save('activation.csv',activation)
ref=read(ROOT/'src/review_search/historical/historical_metrics.json')['test']
for actual,expected in zip(stats[:3],ref):
    assert actual['users']==expected['users'] and actual['episodes']==expected['episodes']
    for metric in ('recall','ndcg'): assert abs(actual[metric]-expected[metric+'_at_10'])<1e-10
print('Historical scores reproduced')
