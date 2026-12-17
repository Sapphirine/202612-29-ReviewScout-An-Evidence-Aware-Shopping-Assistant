import argparse,time
from pathlib import Path
from ranking import load_ranker
from ranking.io import read_rows,read_json,write_rows,write_json,sha
from .offline import evaluate

def replay(release,tasks,out,split):
    rank=load_ranker(release);rows=[];headers=[];cases=[]
    for task in tasks:
        # Relevance answers and rubrics are never copied to model cases.
        q=task['query'];profile=task.get('profile',{'kind':'anonymous'});qid=task['query_id'];pid=task.get('profile_id','anonymous')
        for config in ['text','text_review','text_als','full']:
            start=time.perf_counter();r=rank(q,profile,config,limit=20);elapsed=time.perf_counter()-start
            headers.append(dict(query_id=qid,profile_id=pid,config=config,request=q,profile=profile,solvable=task.get('solvable'),runtime_seconds=elapsed,response=r))
            for j,i in enumerate(r['items'],1):rows.append(dict(query_id=qid,profile_id=pid,config=config,rank=j,**i))
            ids=[i['item_id'] for i in r['items'][:2]];eids=sorted({e for i in r['items'][:2] for e in i['evidence_ids']})
            cases.append(dict(case_id=f"{r['release_id']}:{split}:{qid}:{pid}:system:explanation:{config}",method_id='system',stage='explanation',release_id=r['release_id'],query_id=qid,profile_id=pid,config=config,pool_id=f'{qid}:{config}',candidate_ids=ids,evidence_ids=eids,query=q,profile=profile,input_text=task.get('input_text',''),seed=rank.config.get('seed',7)))
    write_rows(out/'runs.jsonl',rows);write_rows(out/'requests.jsonl',headers);write_rows(out/'cases.jsonl',cases)
    write_json(out/'task_snapshot.json',dict(split=split,tasks=tasks,synthetic=rank.config['synthetic']))
    return headers

def main():
    p=argparse.ArgumentParser();p.add_argument('--release',required=True);p.add_argument('--split',choices=['historical','dev','blind'],default='historical');p.add_argument('--tasks');p.add_argument('--out')
    a=p.parse_args();root=Path(a.release);out=Path(a.out) if a.out else root/'eval'/a.split
    if out.exists():raise FileExistsError('Use a fresh evaluation output path; never overwrite frozen runs')
    load_ranker(root)
    tasks=None
    if a.split!='historical':
        if not a.tasks:raise ValueError('--tasks required; B never invents real blind questions')
        tasks=read_rows(a.tasks)
        if len({t['query_id'] for t in tasks})!=len(tasks):raise ValueError('duplicate query_id')
    out.mkdir(parents=True)
    if tasks is not None:replay(root,tasks,out,a.split)
    else:
        evaluate(root,out)
        from .paired import comparisons
        comparisons(out)
    import hashlib
    digest=hashlib.sha256()
    for p in sorted(Path(__file__).parent.glob('*.py')):digest.update(p.name.encode());digest.update(p.read_bytes())
    write_json(out/'run_manifest.json',dict(release=read_json(root/'release.json'),serving_manifest_sha256=sha(root/'serving/manifest.json'),tasks_sha256=sha(a.tasks) if a.tasks else None,split=a.split,synthetic=read_json(root/'serving/config.json')['synthetic'],evaluation_source_sha256=digest.hexdigest(),cold_protocol='pretest_feedback_global_test_targets_v2',metric_aggregation='user_macro_over_category_episodes'))
    print(f'Wrote {out}')
if __name__=='__main__':main()
