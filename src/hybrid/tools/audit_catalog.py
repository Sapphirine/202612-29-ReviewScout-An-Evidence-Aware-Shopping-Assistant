"""Independent B-side incoming-package audit. Reads A without modifying it."""
from collections import Counter,defaultdict
from pathlib import Path
import json,math
import pyarrow.parquet as pq
from ranking.io import verify_package,read_json,write_json,sha,category_mapping

def audit(root,out):
 root=Path(root);out=Path(out);out.mkdir(parents=True,exist_ok=True)
 cm=verify_package(root/'catalog');tm=verify_package(root/'training');release=read_json(root/'release.json')
 for key,m in [('catalog',cm),('training',tm)]:
  p=release['packages'][key]
  assert p['package_id']==m['package_id'] and p['sha256']==sha(root/p['manifest'])
 p=pq.read_table(root/'catalog/products.parquet').to_pylist();ev=pq.read_table(root/'catalog/evidence.parquet').to_pylist();mp=pq.read_table(root/'training/mapping.parquet').to_pylist();split=read_json(root/'training/split.json')
 cut=split['train_end_ms_exclusive'];valid=split['valid_end_ms_exclusive'];cold=set(split['cold_user_ids']);ids={x['item_id'] for x in p};cats={x['item_id']:x['category'] for x in p};priced={x['item_id'] for x in p if x['price_usd'] is not None};verified={x['item_id'] for x in p if x['detail_asin'] and x['product_url']};evitems={x['item_id'] for x in ev}
 checks={};checks['product_id_duplicates']=len(p)-len(ids);checks['evidence_id_duplicates']=len(ev)-len({e['evidence_id'] for e in ev});checks['orphan_evidence']=sum(e['item_id'] not in ids for e in ev);checks['bad_quotes']=sum(not (0<=e['start']<e['end']<=len(e['raw_text']) and e['raw_text'][e['start']:e['end']]==e['quote']) for e in ev)
 taxonomy=category_mapping(root/'catalog');checks['category_outside_taxonomy']=sum(x['category'] not in taxonomy['allowed_values'] for x in p)
 checks['invalid_price']=sum(x['price_usd'] is not None and (not math.isfinite(x['price_usd']) or x['price_usd']<0) for x in p)
 maps={k:{r['external_id']:r['int_id'] for r in mp if r['kind']==k} for k in ['user','item']}
 for k in maps:
  rows=[r for r in mp if r['kind']==k];checks[f'{k}_mapping_duplicate_external']=len(rows)-len(maps[k]);checks[f'{k}_mapping_duplicate_integer']=len(rows)-len(set(maps[k].values()));checks[f'{k}_mapping_noncontiguous']=int(set(maps[k].values())!=set(range(len(rows))))
 checks['cold_users_in_mapping']=len(cold&set(maps['user']))
 all_users=set();train_users=set();fit_users=set();fit_items=set();train_counts=Counter();fit_counts=Counter();windows=Counter();bad_rating=bad_time=0;unmapped_fit=0;fit=0;duplicates=0;keys=set();future=[];history=defaultdict(set);cold_seq=defaultdict(list);fit_item_raters=defaultdict(set)
 table=pq.read_table(root/'training/ratings.parquet')
 for batch in table.to_batches(max_chunksize=50000):
  for r in batch.to_pylist():
   u=r['user_id'];i=r['item_id'];t=r['timestamp_ms'];rating=r['rating'];all_users.add(u)
   w='train' if t<cut else ('valid' if t<valid else 'test');windows[w]+=1
   key=(w,u,i);duplicates+=key in keys;keys.add(key)
   bad_rating+=not math.isfinite(rating) or not 1<=rating<=5;bad_time+=not isinstance(t,int)
   if w=='train':
    train_users.add(u);train_counts[u]+=1
    if u not in cold:
     fit+=1;fit_users.add(u);fit_items.add(i);fit_counts[u]+=1;fit_item_raters[i].add(u)
     unmapped_fit+=u not in maps['user'] or i not in maps['item']
   if t<valid:history[u].add(i)
   elif rating>=4:future.append((u,i,t))
   if u in cold:cold_seq[u].append(r)
 checks.update(invalid_ratings=bad_rating,invalid_timestamp_types=bad_time,duplicate_user_item_within_window=duplicates,unmapped_fit_rows=unmapped_fit)
 checks['fit_users_mapping_difference']=len(fit_users^set(maps['user']));checks['fit_items_mapping_difference']=len(fit_items^set(maps['item']))
 checks['window_counts_disagreement']=int(dict(windows)!=split['rows']);checks['fit_count_disagreement']=int(fit!=split['fit_rows'])
 warm_catalog=set();warm_global=set();warm_catalog_targets=0;test_positive_users=set();warm_factor_users=set()
 for u,i,t in future:
  if u in cold:continue
  test_positive_users.add(u)
  if i in fit_items and i not in history[u]:
   warm_global.add(u)
   if u in fit_users:warm_factor_users.add(u)
   if i in ids:warm_catalog.add(u);warm_catalog_targets+=1
 cold_catalog_common=[];cold_global_common=[];cold_ge5=0;cf=Counter();cold_partial=Counter()
 for u,seq in cold_seq.items():
  # Preserve earliest per-item exposure, then latest rating for the exposed item.
  first={}
  for r in sorted(seq,key=lambda r:(r['timestamp_ms'],r['item_id'])):first.setdefault(r['item_id'],r)
  s=sorted(first.values(),key=lambda r:(r['timestamp_ms'],r['item_id']));cold_ge5+=len(s)>=5
  if len(s)<5:continue
  from evaluation.offline import cold_window
  early,tail=cold_window(seq,valid)
  if len(early)<5:continue
  exclude={r['item_id'] for r in early};future_pos={r['item_id'] for r in tail if r['rating']>=4 and r['item_id'] in fit_items and r['item_id'] not in exclude}
  n=sum(r['item_id'] in fit_items for r in early);cf[n]+=1
  if future_pos:cold_global_common.append(u)
  if future_pos&ids:cold_catalog_common.append(u)
 strict_evidence=[e for e in ev if e['item_id'] in verified and next(x for x in p if x['item_id']==e['item_id'])['detail_asin']==e['variant_asin']]
 result=dict(release_id=release['release_id'],taxonomy_version=taxonomy['version'],allowed_categories=taxonomy['allowed_values'],observed_categories=sorted(set(cats.values())),categories_without_catalog_data=sorted(set(taxonomy['allowed_values'])-set(cats.values())),cold_protocol='pretest_feedback_global_test_targets_v2',checks=checks,all_checks_pass=not any(checks.values()),rows=dict(products=len(p),evidence=len(ev),ratings=table.num_rows,mapping=len(mp),fit=fit),
  counts=dict(all_users=len(all_users),training_users=len(train_users),fit_users=len(fit_users),fit_items=len(fit_items),cold_users=len(cold),catalog_with_evidence=len(evitems),catalog_priced=len(priced),catalog_verified_models=len(verified),catalog_train_seen=len(ids&fit_items),catalog_priced_evidence_factors=len(ids&priced&evitems&fit_items),catalog_priced_evidence_factors_verified=len(ids&priced&evitems&fit_items&verified),strict_variant_evidence_rows=len(strict_evidence),catalog_with_strict_variant_evidence=len({e['item_id'] for e in strict_evidence}),test_positive_non_cold_users=len(test_positive_users),warm_global_train_seen_target_users=len(warm_global),warm_global_factor_target_users=len(warm_factor_users),warm_catalog_target_users=len(warm_catalog),warm_catalog_targets=warm_catalog_targets,cold_users_at_least5=cold_ge5,cold_global_common_target_users=len(cold_global_common),cold_catalog_common_target_users=len(cold_catalog_common)),
  fit_interactions_distribution={str(k):v for k,v in Counter(fit_counts.values()).items()},cold_first5_valid_factor_distribution={str(k):v for k,v in cf.items()},categories={})
 for c in sorted(set(cats.values())):
  s={i for i in ids if cats[i]==c};result['categories'][c]=dict(items=len(s),priced=len(s&priced),evidence=len(s&evitems),train_seen=len(s&fit_items),priced_evidence_factors=len(s&priced&evitems&fit_items),verified=len(s&verified))
 write_json(out/'incoming_audit.json',result);print(json.dumps({k:v for k,v in result.items() if k not in ['fit_interactions_distribution']},ensure_ascii=False,indent=2))
 return result
if __name__=='__main__':
 import argparse
 p=argparse.ArgumentParser();p.add_argument('--root',required=True);p.add_argument('--out',required=True);a=p.parse_args();audit(a.root,a.out)
