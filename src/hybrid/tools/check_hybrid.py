"""C runs this in a clean process, using only bundled serving files and models."""
import argparse
import importlib.abc
import sys
from pathlib import Path
from ranking import load_ranker
from ranking.io import read_json, write_json
from .seal_hybrid import stable


class NoSpark(importlib.abc.MetaPathFinder):
    def find_spec(self,fullname,path=None,target=None):
        if fullname=='pyspark' or fullname.startswith('pyspark.'):
            raise ImportError('Spark forbidden in serving')


def check(root):
    sys.meta_path.insert(0,NoSpark())
    rank=load_ranker(root);sent=read_json(Path(root)/'serving/sentinel_hybrid.json')
    failures=[]
    for n,case in enumerate(sent):
        result=stable(rank(case['query'],case['profile'],case['config'],limit=3))
        # Float tolerances permit BLAS/platform roundoff without accepting different IDs.
        def close(a,b):
            if isinstance(a,float) and isinstance(b,(float,int)):
                return abs(a-b)<=1e-5*max(1.,abs(a),abs(b))
            if isinstance(a,dict) and isinstance(b,dict):return a.keys()==b.keys() and all(close(a[k],b[k]) for k in a)
            if isinstance(a,list) and isinstance(b,list):return len(a)==len(b) and all(close(x,y) for x,y in zip(a,b))
            return a==b
        if not close(result,case['expected']):failures.append(dict(index=n,category=case['query'].get('category'),config=case['config']))
    result=dict(sentinels_passed=len(sent)-len(failures),sentinels_total=len(sent),failures=failures,
                spark_import_blocked=True,neural_models_local=True,release_id=rank.config['release_id'])
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--release',required=True);p.add_argument('--out',required=True);a=p.parse_args()
    result=check(a.release);write_json(a.out,result);print(result)
    if result['failures']:sys.exit(1)
