"""Historical evaluation uses training ratings/factors only, never snapshot text or price."""
from collections import defaultdict
import random
import numpy as np
from ranking.io import data_inputs,dedup,read_json,write_json,write_rows,verify_package
from ranking.core import fold_in
from .metrics import recall_ndcg

def mean(values):
    v=[x for x in values if x is not None]
    return float(np.mean(v)) if v else None

def cold_sequence(rows):
    first={}
    for r in sorted(rows,key=lambda r:(r['timestamp_ms'],r['item_id'])):first.setdefault(r['item_id'],r)
    return sorted(first.values(),key=lambda r:(r['timestamp_ms'],r['item_id']))

def cold_window(rows,test_start_ms):
    """Feedback precedes the global test window; targets come only from test."""
    earlier=cold_sequence([r for r in rows if r['timestamp_ms']<test_start_ms])
    return earlier[:5],dedup([r for r in rows if r['timestamp_ms']>=test_start_ms])

def summarize(rows, keys):
    groups=defaultdict(list)
    for r in rows:groups[tuple(r[k] for k in keys)].append(r)
    result=[]
    for key,rs in sorted(groups.items()):
        by_user=defaultdict(list)
        for r in rs:by_user[r['user_id']].append(r)
        result.append(dict(zip(keys,key),episodes=len(rs),unique_users=len(by_user),aggregation='user_macro_over_category_episodes',
          recall_at_10=mean([mean([r['recall_at_10'] for r in us]) for us in by_user.values()]),
          ndcg_at_10=mean([mean([r['ndcg_at_10'] for r in us]) for us in by_user.values()]),
          episode_mean_recall_at_10=mean([r['recall_at_10'] for r in rs]),episode_mean_ndcg_at_10=mean([r['ndcg_at_10'] for r in rs])))
    return result

def evaluate(release,out):
    from pathlib import Path
    release=Path(release);out=Path(out)
    if (release/'model_private/manifest.json').exists():verify_package(release/'model_private')
    rel,cm,tm,products,evidence,ratings,mapping,split=data_inputs(release)
    cfg=read_json(release/'serving/config.json')
    all_items=release/'model_private/all_item_factors.json'
    factors=read_json(all_items if all_items.exists() else release/'serving/factors.json')
    private=release/'model_private/user_factors.json'
    users=read_json(private if private.exists() else release/'serving/user_factors.json')
    cold=set(split.get('cold_user_ids',[]));cat={p['item_id']:p['category'] for p in products}
    train=dedup([r for r in ratings if r['timestamp_ms']<split['train_end_ms'] and r['user_id'] not in cold])
    past=dedup([r for r in ratings if r['timestamp_ms']<split['valid_end_ms']])
    future=dedup([r for r in ratings if r['timestamp_ms']>=split['valid_end_ms']])
    seen=defaultdict(set);hist=defaultdict(list);targets=defaultdict(set);raw_targets=defaultdict(set)
    for r in train:hist[r['user_id']].append(r)
    for r in past:seen[r['user_id']].add(r['item_id'])
    for r in future:
        if r['user_id'] not in cold and r['rating']>=4 and r['item_id'] in cat:raw_targets[r['user_id'],cat[r['item_id']]].add(r['item_id'])
    eligible_items=set(factors)&set(cat);rows=[];episodes=[]
    for (u,c),raw in sorted(raw_targets.items()):
        pool={i for i in eligible_items if cat[i]==c and i not in seen[u]};pos=raw&pool
        group='same_category_history' if any(cat.get(r['item_id'])==c for r in hist[u]) else 'cross_category_no_history'
        episodes.append(dict(user_id=u,category=c,raw_positive_items=len(raw),evaluable_positive_items=len(pos),unseen_or_already_rated_targets=len(raw-pos),has_factor=u in users))
        if not pos:continue
        def order(scores):return sorted(pool,key=lambda i:(-scores.get(i,float('-inf')),i))
        methods={'popularity':cfg['popularity'],'smoothed_mean':cfg['smoothed_mean']}
        methods['als']=({i:float(np.dot(users[u],factors[i])) for i in pool} if u in users else cfg['popularity'])
        for method,scores in methods.items():
            ranked=order(scores);rec,ndcg=recall_ndcg(ranked,pos)
            for cohort in ['all_with_fallback']+(['scorable'] if u in users else []):
                rows.append(dict(user_id=u,category=c,history_group=group,cohort=cohort,method=method,recall_at_10=rec,ndcg_at_10=ndcg,positive_items=len(pos),candidate_items=len(pool),fallback=u not in users and method=='als',ranked_ids=ranked[:10],target_ids=sorted(pos)))
    write_rows(out/'warm_per_user.jsonl',rows);write_rows(out/'warm_coverage.jsonl',episodes)
    warm=dict(synthetic=cfg['synthetic'],metrics=summarize(rows,['cohort','history_group','method']),overall_metrics=summarize(rows,['cohort','method']),
      per_category_metrics=summarize(rows,['category','cohort','method']),per_category_history_metrics=summarize(rows,['category','cohort','history_group','method']),
      all_test_users=len({r['user_id'] for r in future if r['user_id'] not in cold}),test_users_with_high_rating_catalog_targets=len({u for u,c in raw_targets}),
      evaluable_users=len({r['user_id'] for r in rows}),raw_target_user_category_episodes=len(episodes),episodes_without_evaluable_targets=sum(e['evaluable_positive_items']==0 for e in episodes),
      catalog_items=len(cat),catalog_train_seen_items=len(eligible_items),future_unseen_or_already_rated_targets=sum(e['unseen_or_already_rated_targets'] for e in episodes),
      note='Metrics condition on future high-rating train-seen unconsumed catalog targets. Primary metrics macro-average users after within-user averaging over category episodes; episode means also retained. Broad source categories do not define exact product suitability. Unrated items are not dislikes.')
    write_json(out/'warm_metrics.json',warm)
    # Held-out users never contribute to factors. Deduplicate before first-five split.
    cold_rows=[];cold_coverage=[];cold_by_user=defaultdict(list)
    for r in ratings:
        if r['user_id'] in cold:cold_by_user[r['user_id']].append(r)
    for u in sorted(cold):
        seq=cold_sequence(cold_by_user[u])
        early,tail=cold_window(cold_by_user[u],split['valid_end_ms']);excluded={r['item_id'] for r in early}
        pos_all={r['item_id'] for r in tail if r['rating']>=4 and r['item_id'] in eligible_items and r['item_id'] not in excluded}
        ok=len(early)==5 and bool(pos_all)
        cold_coverage.append(dict(user_id=u,total_distinct_items=len(seq),early_pretest_items=len(early),early_factor_coverage=sum(r['item_id'] in factors for r in early),eligible=ok,later_positive_items=len(pos_all)))
        if not ok:continue
        for c in sorted({cat[i] for i in pos_all}):
            pool={i for i in eligible_items if cat[i]==c and i not in excluded};pos=pos_all&pool
            for n in [0,1,3,5]:
                x,valid=fold_in(early[:n],factors,cfg['reg_param'])
                scores={i:float(np.dot(x,factors[i])) for i in pool} if x is not None else cfg['popularity']
                ranked=sorted(pool,key=lambda i:(-scores.get(i,0),i));rec,ndcg=recall_ndcg(ranked,pos)
                for cohort in ['all_eligible']+(['five_valid_feedback'] if all(r['item_id'] in factors for r in early) else []):
                    cold_rows.append(dict(user_id=u,category=c,cohort=cohort,feedback_count=n,valid_feedback_count=valid,recall_at_10=rec,ndcg_at_10=ndcg,target_ids=sorted(pos),ranked_ids=ranked[:10],excluded_first_five=sorted(excluded),unmapped_feedback_count=n-valid))
    write_rows(out/'cold_per_user.jsonl',cold_rows);write_rows(out/'cold_coverage.jsonl',cold_coverage)
    write_json(out/'cold_metrics.json',dict(synthetic=cfg['synthetic'],protocol='pretest_feedback_global_test_targets_v2',test_start_ms=split['valid_end_ms'],heldout_users=len(cold),eligible_users=sum(r['eligible'] for r in cold_coverage),excluded_users=sum(not r['eligible'] for r in cold_coverage),metrics=summarize(cold_rows,['cohort','feedback_count']),per_category_metrics=summarize(cold_rows,['category','cohort','feedback_count']),note='Feedback strictly precedes global test start; only global test-window targets, identical across 0/1/3/5. Training factors precede test. Primary metrics average users, not category episodes. First five items excluded at every level; unmapped feedback counted.'))
    # Predeclared stratum derangement, not selected for changed rankings.
    strata=defaultdict(list)
    for (u,c),raw in sorted(raw_targets.items()):
        if u in users:strata[c,len(hist[u])//5].append(u)
    donor={};rng=random.Random(cfg['seed'])
    for (c,b),us in sorted(strata.items()):
        us=sorted(set(us));rng.shuffle(us)
        if len(us)>1:
            for j,u in enumerate(us):donor[u,c]=us[(j+1)%len(us)]
    perm=[]
    for (u,c),d in sorted(donor.items()):
        pool={i for i in eligible_items if cat[i]==c and i not in seen[u]};pos=raw_targets[u,c]&pool
        if not pos:continue
        scores_by={'correct':{i:float(np.dot(users[u],factors[i])) for i in pool},'mismatched':{i:float(np.dot(users[d],factors[i])) for i in pool},'anonymous':cfg['popularity']}
        for method,scores in scores_by.items():
            ranked=sorted(pool,key=lambda i:(-scores.get(i,0),i));rec,ndcg=recall_ndcg(ranked,pos)
            perm.append(dict(user_id=u,category=c,donor_user_id=d,method=method,recall_at_10=rec,ndcg_at_10=ndcg,ranked_ids=ranked[:10]))
    write_rows(out/'profile_permutation_per_user.jsonl',perm)
    write_json(out/'profile_permutation_metrics.json',dict(synthetic=cfg['synthetic'],applicable_users=len({r['user_id'] for r in perm}),metrics=summarize(perm,['method']),excluded_episodes_no_donor=len(raw_targets)-len(donor),note='Deranged within target category and five-interaction history bins; original user targets and pool retained.'))
    return warm
