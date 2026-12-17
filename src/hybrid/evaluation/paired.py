"""Paired differences keep the original per-user outcomes and denominators."""
from collections import defaultdict
from pathlib import Path
from ranking.io import read_rows,write_rows,write_json

def comparisons(out):
 out=Path(out);all_deltas=[]
 specs=[('warm_per_user.jsonl','als','popularity','warm_als_vs_popularity'),('warm_per_user.jsonl','als','smoothed_mean','warm_als_vs_smoothed'),('profile_permutation_per_user.jsonl','correct','anonymous','correct_vs_anonymous'),('profile_permutation_per_user.jsonl','correct','mismatched','correct_vs_mismatched')]
 for filename,hi,lo,name in specs:
  groups=defaultdict(dict)
  for r in read_rows(out/filename):
   if filename.startswith('warm') and r['cohort']!='all_with_fallback':continue
   groups[r['user_id'],r['category']][r['method']]=r
  for (u,c),d in groups.items():
   if hi in d and lo in d:
    all_deltas.append(dict(comparison=name,user_id=u,category=c,recall_at_10_delta=d[hi]['recall_at_10']-d[lo]['recall_at_10'],ndcg_at_10_delta=d[hi]['ndcg_at_10']-d[lo]['ndcg_at_10']))
 write_rows(out/'paired_user_deltas.jsonl',all_deltas)
 user_groups=defaultdict(list)
 for r in all_deltas:user_groups[r['comparison'],r['user_id']].append(r)
 user_deltas=[dict(comparison=name,user_id=u,category_episodes=len(rs),recall_at_10_delta=sum(r['recall_at_10_delta'] for r in rs)/len(rs),ndcg_at_10_delta=sum(r['ndcg_at_10_delta'] for r in rs)/len(rs)) for (name,u),rs in sorted(user_groups.items())]
 write_rows(out/'paired_user_macro_deltas.jsonl',user_deltas)
 summary=[]
 for name in sorted({r['comparison'] for r in all_deltas}):
  rs=[r for r in all_deltas if r['comparison']==name]
  us=[r for r in user_deltas if r['comparison']==name]
  summary.append(dict(comparison=name,episodes=len(rs),users=len(us),aggregation='user_macro_over_category_episodes',wins=sum(r['recall_at_10_delta']>0 for r in us),ties=sum(r['recall_at_10_delta']==0 for r in us),losses=sum(r['recall_at_10_delta']<0 for r in us),mean_recall_delta=sum(r['recall_at_10_delta'] for r in us)/len(us),mean_ndcg_delta=sum(r['ndcg_at_10_delta'] for r in us)/len(us)))
 write_json(out/'paired_comparison_summary.json',summary)
 return summary
