"""Historical preference evaluation of the ACTUAL saved KNN graph, not query relevance."""
import argparse
from collections import defaultdict
from pathlib import Path
import time
import numpy as np
import scipy.sparse as sp
import pyarrow.parquet as pq
from ranking.io import read_json, write_json, sha


def run(source, release, out):
    start=time.perf_counter();source=Path(source);release=Path(release);out=Path(out)
    split=read_json(source/'training/split.json');cut=split['train_end_ms_exclusive'];test_start=split['valid_end_ms_exclusive'];cold=set(split['cold_user_ids'])
    cats={r['item_id']:r['category'] for r in pq.read_table(source/'catalog/products.parquet',columns=['item_id','category']).to_pylist()}
    mapping=pq.read_table(source/'training/mapping.parquet').to_pylist()
    um={r['external_id']:r['int_id'] for r in mapping if r['kind']=='user'};im={r['external_id']:r['int_id'] for r in mapping if r['kind']=='item'}
    targets=sorted(cats.keys()&im.keys());ti={i:j for j,i in enumerate(targets)}
    bycat={c:np.array([j for j,i in enumerate(targets) if cats[i]==c],dtype=int) for c in set(cats.values())}
    xr=[];xc=[];seen_train=defaultdict(set);seen_test=defaultdict(set);valid=defaultdict(set);test=defaultdict(set)
    for batch in pq.ParquetFile(source/'training/ratings.parquet').iter_batches(batch_size=50000):
        for row in batch.to_pylist():
            u,i,t=row['user_id'],row['item_id'],row['timestamp_ms']
            if u in cold:continue
            if t<cut:
                seen_train[u].add(i)
                if row['rating']>=4:xr.append(um[u]);xc.append(im[i])
            if t<test_start:seen_test[u].add(i)
            if row['rating']>=4 and i in ti:
                if cut<=t<test_start:valid[u,cats[i]].add(i)
                elif t>=test_start:test[u,cats[i]].add(i)
    x=sp.csr_matrix((np.ones(len(xr),dtype=np.float32),(xr,xc)),shape=(max(um.values())+1,max(im.values())+1))
    graph=read_json(release/'serving/itemknn.json')['neighbors_by_seed'];gr=[];gc=[];gv=[]
    for seed,neighbors in graph.items():
        for target,value in neighbors:
            gr.append(ti[target]);gc.append(im[seed]);gv.append(value)
    s=sp.csr_matrix((gv,(gr,gc)),shape=(len(targets),x.shape[1]),dtype=np.float32)
    factors=read_json(source/'serving/factors.json');users=read_json(source/'model_private/user_factors.json')
    y=np.array([factors[i] for i in targets]);popcfg=read_json(source/'serving/config.json')['popularity'];pop=np.array([popcfg.get(i,0) for i in targets])
    methods=['popularity','explicit_als','itemknn']
    def evaluate(raw,seen):
        user_values={m:defaultdict(list) for m in methods};episodes=0;cache={}
        for (u,c),positives in sorted(raw.items()):
            cols=np.array([j for j in bycat[c] if targets[j] not in seen[u]],dtype=int)
            positives=positives&{targets[j] for j in cols}
            if not positives:continue
            episodes+=1
            if u not in cache:
                cache[u]=(y@np.array(users[u]) if u in users else None,(x[um[u]]@s.T).toarray().ravel() if u in um else None)
            als,knn=cache[u]
            for method in methods:
                score=pop if method=='popularity' else als if method=='explicit_als' else knn
                if score is None or (method=='itemknn' and not np.any(score[cols]>0)):score=pop
                ordered=sorted(cols,key=lambda j:(-float(score[j]),-float(pop[j]) if method=='itemknn' else 0,targets[j]))[:10]
                positions=[n for n,j in enumerate(ordered) if targets[j] in positives]
                recall=len(positions)/len(positives)
                ideal=sum(1/np.log2(n+2) for n in range(min(10,len(positives))))
                ndcg=sum(1/np.log2(n+2) for n in positions)/ideal
                user_values[method][u].append((recall,ndcg))
        macro={m:{u:np.mean(v,axis=0) for u,v in per.items()} for m,per in user_values.items()}
        summary=[dict(method=m,users=len(macro[m]),episodes=episodes,recall_at_10=float(np.mean(list(macro[m].values()),axis=0)[0]),ndcg_at_10=float(np.mean(list(macro[m].values()),axis=0)[1])) for m in methods]
        return summary,macro
    val,vm=evaluate(valid,seen_train)
    write_json(out/'historical_selection_frozen.json',dict(validation=val,selected=max(val,key=lambda r:r['ndcg_at_10'])['method'],
                criterion='validation user-macro nDCG@10; no new hyperparameter search',graph_sha256=sha(release/'serving/itemknn.json'),test_previously_seen=True))
    results,tm=evaluate(test,seen_test)
    rng=np.random.default_rng(7);ci=[]
    for baseline in ['explicit_als','popularity']:
        ids=sorted(tm['itemknn'].keys()&tm[baseline].keys());delta=np.array([tm['itemknn'][u]-tm[baseline][u] for u in ids])
        means=np.array([np.mean(delta[rng.integers(len(ids),size=len(ids))],axis=0) for _ in range(2000)])
        ci.append(dict(comparison='itemknn - '+baseline,paired_users=len(ids),recall_delta=float(delta[:,0].mean()),
                       recall_ci95=np.percentile(means[:,0],[2.5,97.5]).tolist(),ndcg_delta=float(delta[:,1].mean()),ndcg_ci95=np.percentile(means[:,1],[2.5,97.5]).tolist()))
    result=dict(scope='Historical same-category preference ranking, not query relevance or agent quality',validation=val,test=results,paired_bootstrap=ci,
                graph_sha256=sha(release/'serving/itemknn.json'),positive_train_rows=len(xr),positive_sparse_entries=x.nnz,edges=s.nnz,
                freeze_sha256=sha(out/'historical_selection_frozen.json'),seconds=time.perf_counter()-start,
                limitations=['Test split was already viewed in earlier project runs: exploratory, not a fresh confirmatory test.',
                             'Evaluate only warm users and catalog items with train mappings; not all-catalog cold-item performance.',
                             'All models use identical category pool and seen exclusions; test seen exclusions include validation interactions but model history remains training-only.',
                             'Semantic retrieval and reranking need query labels and are not assigned historical Recall/nDCG here.'])
    write_json(out/'historical_metrics.json',result);print(result)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',required=True);p.add_argument('--release',required=True);p.add_argument('--out',required=True)
    args=p.parse_args();run(args.source,args.release,args.out)
