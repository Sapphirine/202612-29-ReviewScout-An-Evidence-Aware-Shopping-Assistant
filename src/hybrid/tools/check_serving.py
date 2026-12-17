"""Clean-process serving check: intentionally blocks every pyspark import."""
import argparse,sys,importlib.abc
from ranking import load_ranker
from ranking.io import read_json,write_json
from pathlib import Path
class NoSpark(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname=='pyspark' or fullname.startswith('pyspark.'):raise ImportError('Spark forbidden in serving test')
sys.meta_path.insert(0,NoSpark())
def check(root):
 rank=load_ranker(root);sent=read_json(Path(root)/'serving/sentinel.json');checks=[]
 for s in sent:
  got=rank(s['query'],s['profile'],s['config']);checks.append(got==s['expected'])
 assert all(checks)
 q=dict(category='keyboard',budget_usd=60,budget_op='lt',must=[dict(field='number_pad',op='eq',value=True)],preferences=['quiet'],scenario='shared office')
 r=rank(q,{'kind':'anonymous'},'full')
 assert all(i['hard_checks']['budget']=='satisfied' for i in r['items'])
 return dict(spark_import_blocked=True,sentinels_passed=sum(checks),sentinels_total=len(checks),sample_request=q,sample_response=r)
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--release',required=True);p.add_argument('--out',required=True);a=p.parse_args();r=check(a.release);write_json(a.out,r);print(r)
