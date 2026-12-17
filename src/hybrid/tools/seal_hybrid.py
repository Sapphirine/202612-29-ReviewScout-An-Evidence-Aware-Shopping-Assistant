"""Seal a new release, with explicit new sentinels after intentional algorithm changes."""
import argparse
import copy
from pathlib import Path
import shutil
from ranking import load_ranker
from ranking.io import manifest, sha, read_json, write_json


def stable(response):
    response=copy.deepcopy(response)
    response.pop('latency_ms',None)
    return response


def seal(root):
    root=Path(root).resolve();code=root.parents[1];models=code/'models'
    for cache in models.rglob('.cache'):
        if cache.is_dir():shutil.rmtree(cache)
    model_manifest=manifest(models,'b-hybrid-20261210-v1-models',[],dict(pretrained=read_json(models/'models.json')))
    cfg=read_json(root/'serving/config.json');cfg['model_manifest_sha256']=sha(models/'manifest.json')
    write_json(root/'serving/config.json',cfg)
    release=read_json(root/'release.json')
    parents=[release['catalog_package_id'],release['training_package_id'],cfg['supplement_id']]
    # Refresh file checks before loading the newly bound configuration.
    sm=manifest(root/'serving',root.name+'-serving',parents,cfg)
    release['packages']['serving']['sha256']=sha(root/'serving/manifest.json')
    release['commit']=sm['commit'];release['source_archive']=sm['source_archive']
    write_json(root/'release.json',release)
    rank=load_ranker(root);cases=[]
    for category in sorted(rank.allowed_categories):
        q=dict(category=category,budget_usd=100,budget_op='lte',scenario='',preferences=[],must=[])
        for mode in ['text','semantic','semantic_rerank','hybrid']:
            cases.append((q,dict(kind='anonymous'),mode))
    smoke=read_json(code/'results/query_tasks_frozen.json')['tasks']
    for task in [smoke[0],smoke[8],*smoke[24:]]:
        cases.append((task['query'],task['profile'],'hybrid'))
    if rank.profiles:
        cases.append((smoke[5]['query'],dict(kind='demo',profile_id=next(iter(rank.profiles))),'hybrid'))
    sent=[dict(query=q,profile=p,config=m,expected=stable(rank(q,p,m,limit=3))) for q,p,m in cases]
    if any(s['expected']['degraded_components'] for s in sent):raise RuntimeError('Cannot seal degraded neural runs')
    write_json(root/'serving/sentinel_hybrid.json',sent)
    sm=manifest(root/'serving',root.name+'-serving',parents,cfg)
    release['packages']['serving']['sha256']=sha(root/'serving/manifest.json')
    release['commit']=sm['commit'];release['source_archive']=sm['source_archive']
    write_json(root/'release.json',release)
    write_json(code/'results/seal_receipt.json',dict(release_id=root.name,sentinels=len(sent),
            sentinel_purpose='Deterministic package regression, not relevance evaluation',
            intentional_changes=['new algorithms','scene keywords changed from hard filtering to soft ranking'],
            old_monitor_rule='Existing monitor-part exclusion retained; old frozen expectations not edited',
            serving_manifest_sha256=sha(root/'serving/manifest.json'),models_manifest_sha256=sha(models/'manifest.json')))
    print('SEALED',len(sent))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--release',required=True);a=p.parse_args();seal(a.release)
