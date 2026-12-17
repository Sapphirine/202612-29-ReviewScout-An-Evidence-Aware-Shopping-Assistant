"""Build immutable serving releases, with optional strictly verified ALS reuse."""
import argparse
from collections import Counter,defaultdict
import os
from pathlib import Path
import shutil,time
import numpy as np
from .core import Ranker
from .io import data_inputs,dedup,write_json,manifest,sha,read_json,verify_package,category_mapping,normalize_release
from .supplement import verify_supplement,PRICE_LABEL

ALS_KEYS=['rank','iterations','reg_param','seed']

def verify_model_reuse(data,previous,parameters):
    """Reuse requires byte-identical training inputs and identical ALS parameters."""
    data=Path(data);previous=Path(previous)
    fresh=verify_package(data/'training');old=verify_package(previous/'training')
    private=verify_package(previous/'model_private');verify_package(previous/'serving')
    rel=normalize_release(read_json(previous/'release.json'))
    if rel['training_package_id']!=old['package_id'] or old['package_id'] not in private['parent_package_ids']:
        raise ValueError('reuse model/training lineage mismatch')
    identities={}
    for name in ['ratings.parquet','mapping.parquet','split.json']:
        a,b=sha(data/'training'/name),sha(previous/'training'/name)
        if a!=b:raise ValueError(f'reuse refused: changed training input {name}')
        identities[name]=a
    cfg=read_json(previous/'serving/config.json')
    if any(cfg[k]!=parameters[k] for k in ALS_KEYS):raise ValueError('reuse refused: ALS parameter mismatch')
    parity=read_json(previous/'serving/prediction_parity.json')
    if not parity['pairs'] or parity['max_abs_error']>1e-4:raise ValueError('reuse source failed prediction parity')
    return dict(reused=True,source_release_id=rel['release_id'],source_private_manifest_sha256=sha(previous/'model_private/manifest.json'),
      source_serving_manifest_sha256=sha(previous/'serving/manifest.json'),training_identity_sha256=identities,
      new_training_package_id=fresh['package_id'],als_parameters={k:parameters[k] for k in ALS_KEYS})

def fit_spark(train,maps,rank,iterations,reg,seed,threads):
    if not os.environ.get('JAVA_HOME'):
        try:
            from jdk4py import JAVA_HOME
            os.environ['JAVA_HOME']=str(JAVA_HOME)
        except ImportError:pass
    os.environ.setdefault('SPARK_LOCAL_IP','127.0.0.1')
    from pyspark.sql import SparkSession
    from pyspark.ml.recommendation import ALS
    spark=SparkSession.builder.master(f'local[{threads}]').appName('B-ALS').config('spark.ui.enabled','false').config('spark.driver.bindAddress','127.0.0.1').config('spark.sql.shuffle.partitions',str(threads)).getOrCreate()
    spark.sparkContext.setLogLevel('ERROR')
    try:
        frame=spark.createDataFrame([(maps['user'][r['user_id']],maps['item'][r['item_id']],float(r['rating'])) for r in train],'user int, item int, rating float')
        model=ALS(userCol='user',itemCol='item',ratingCol='rating',implicitPrefs=False,rank=rank,maxIter=iterations,regParam=reg,seed=seed,coldStartStrategy='drop',numUserBlocks=threads,numItemBlocks=threads).fit(frame)
        ir={v:k for k,v in maps['item'].items()};ur={v:k for k,v in maps['user'].items()}
        factors={ir[r.id]:list(r.features) for r in model.itemFactors.collect()};users={ur[r.id]:list(r.features) for r in model.userFactors.collect()}
        pairs=[dict(user_id=ur[r.user],item_id=ir[r.item],spark_prediction=float(r.prediction)) for r in model.transform(frame.limit(100)).collect()]
    finally:spark.stop()
    return factors,users,pairs

def parity_check(factors,users,pairs):
    result=[]
    for pair in pairs:
        local=float(np.dot(np.asarray(users[pair['user_id']],dtype=np.float32),np.asarray(factors[pair['item_id']],dtype=np.float32)))
        result.append(dict(pair,numpy_prediction=local,abs_error=abs(local-pair['spark_prediction'])))
    maximum=max(p['abs_error'] for p in result)
    if maximum>1e-4:raise ValueError('Spark/NumPy prediction disagreement')
    return dict(tolerance=1e-4,max_abs_error=maximum,pairs=result)

def make_sentinels(ranker,taxonomy,profiles):
    sent=[]
    configs=['text','text_review','text_als','full']
    for category in taxonomy['allowed_values']:
        q=dict(category=category,budget_usd=100,budget_op='lte',must=[],preferences=[],scenario='')
        for config in configs:
            profile={'kind':'anonymous'}
            sent.append(dict(query=q,profile=profile,config=config,expected=ranker(q,profile,config)))
    q=dict(category='keyboard',budget_usd=60,budget_op='lt',must=[dict(field='number_pad',op='eq',value=True)],preferences=['quiet'],scenario='shared office')
    for config in configs:
        profile={'kind':'anonymous'};sent.append(dict(query=q,profile=profile,config=config,expected=ranker(q,profile,config)))
    if profiles:
        profile=dict(kind='demo',profile_id=next(iter(profiles)))
        for config in configs:sent.append(dict(query=q,profile=profile,config=config,expected=ranker(q,profile,config)))
    if ranker.factors:
        i=next(iter(sorted(ranker.factors)));q2=dict(category=ranker.products[i]['category'],budget_usd=None,budget_op=None,must=[],preferences=[],scenario='')
        for profile in [dict(kind='session',ratings=[]),dict(kind='session',ratings=[dict(item_id=i,rating=4)])]:
            sent.append(dict(query=q2,profile=profile,config='full',expected=ranker(q2,profile,'full')))
    return sent

def build(data,out,rank=16,iterations=5,reg=.1,seed=7,m=10.,threads=2,reuse_model=None):
    start=time.perf_counter();data=Path(data);out=Path(out)
    if out.exists():raise FileExistsError('Use a new immutable release directory')
    release,cm,tm,products,evidence,ratings,mapping,split=data_inputs(data)
    taxonomy=category_mapping(data/'catalog')
    supplement=None;states=None
    if (data/'supplement/supplement_manifest.json').exists():
        supplement,states=verify_supplement(data)
        if set(states)!={p['item_id'] for p in products}:raise ValueError('incomplete supplement status coverage')
        by_id={p['item_id']:p for p in products}
        for e in evidence:
            p=by_id[e['item_id']]
            if states[e['item_id']]['model']=='confirmed' and e['variant_asin']!=p['detail_asin']:
                raise ValueError('confirmed product contains another child evidence')
    release['upstream_data_release_id']=release['release_id'];release['release_id']=out.name
    cold=set(split.get('cold_user_ids',[]));cut=split['train_end_ms']
    train=dedup([r for r in ratings if r['timestamp_ms']<cut and r['user_id'] not in cold])
    if not train:raise ValueError('no training ratings')
    maps={k:{r['external_id']:r['int_id'] for r in mapping if r['kind']==k} for k in ['user','item']}
    model_parameters=dict(rank=rank,iterations=iterations,reg_param=reg,seed=seed)
    reuse=dict(reused=False)
    if reuse_model:
        reuse=verify_model_reuse(data,reuse_model,model_parameters);previous=Path(reuse_model)
        factors=read_json(previous/'model_private/all_item_factors.json');users=read_json(previous/'model_private/user_factors.json')
        pairs=read_json(previous/'serving/prediction_parity.json')['pairs']
    else:factors,users,pairs=fit_spark(train,maps,rank,iterations,reg,seed,threads)
    if set(factors)!=set(maps['item']) or set(users)!=set(maps['user']):raise ValueError('exported factors and training mapping differ')
    parity=parity_check(factors,users,pairs)
    out.mkdir(parents=True)
    for sub in ['catalog','training']:shutil.copytree(data/sub,out/sub)
    if supplement:shutil.copytree(data/'supplement',out/'supplement')
    serving=out/'serving';serving.mkdir();category={p['item_id']:p['category'] for p in products};catalog_ids=set(category)
    stat=defaultdict(lambda:dict(users=set(),sum=0.,n=0));cat=defaultdict(list);seen=defaultdict(set)
    for r in train:
        i=r['item_id'];seen[r['user_id']].add(i)
        if i not in category:continue
        stat[i]['users'].add(r['user_id']);stat[i]['sum']+=r['rating'];stat[i]['n']+=1;cat[category[i]].append(r['rating'])
    cat_mean={c:float(np.mean(values)) for c,values in cat.items()}
    pop={i:len(stat[i]['users']) for i in category}
    smooth={i:(stat[i]['sum']+m*cat_mean.get(category[i],3.))/(stat[i]['n']+m) for i in category}
    demo_users=sorted(users,key=lambda u:(-len(seen[u]&catalog_ids),u))[:20]
    profiles={f'demo_{j:02d}':dict(user_id=u,factor=users[u],rated_items=sorted(seen[u])) for j,u in enumerate(demo_users,1)}
    config=dict(release_id=release['release_id'],**model_parameters,rrf_k=60,weights=dict(text=1,review=1,als=1),
      feedback_weights={'1':.25,'2':.4,'3':.5,'4':.75,'5':1.},popularity=pop,smoothed_mean=smooth,smoothing_m=m,
      parameter_status='predeclared_not_tuned',train_end_ms=cut,valid_end_ms=split['valid_end_ms'],synthetic=bool(cm.get('synthetic') or tm.get('synthetic')),
      allowed_categories=taxonomy['allowed_values'],taxonomy_version=taxonomy['version'],model_reuse=reuse,
      supported_hard_attributes={'keyboard':['number_pad']},category_semantics={'earbuds':'Earbud Headphones; includes wired and wireless. Category alone does not verify wireless.'})
    if supplement:
        config.update(supplement_id=supplement['supplement_id'],supplement_manifest_sha256=sha(data/'supplement/supplement_manifest.json'),price_display_requirement=PRICE_LABEL)
    serving_factors={i:f for i,f in factors.items() if i in category}
    rr=Ranker(products,evidence,serving_factors,profiles,config,verification_status=states)
    write_json(serving/'config.json',config);write_json(serving/'factors.json',serving_factors);write_json(serving/'demo_profiles.json',profiles)
    write_json(serving/'taxonomy.json',taxonomy)
    counts=Counter(category.values())
    write_json(serving/'category_options.json',[dict(category=c,source_labels=taxonomy.get('source_labels',{}).get(c,[]),product_count=counts[c],has_catalog_data=bool(counts[c])) for c in taxonomy['allowed_values']])
    write_json(out/'model_private/user_factors.json',users);write_json(out/'model_private/all_item_factors.json',factors)
    write_json(out/'model_private/model_provenance.json',reuse)
    manifest(out/'model_private',release['release_id']+'-private-model',[cm['package_id'],tm['package_id']],dict(**model_parameters,model_reuse=reuse),config['synthetic'])
    write_json(serving/'item_mapping.json',{i:n for i,n in maps['item'].items() if i in category})
    write_json(serving/'baseline_config.json',dict(m=m,popularity='training distinct users',smoothing='(sum+m*category_mean)/(n+m)',category_training_means=cat_mean))
    write_json(serving/'text_index.json',rr.text.to_payload());write_json(serving/'review_index.json',rr.review.to_payload())
    write_json(serving/'index_keys.json',dict(text=rr.text.keys,review=rr.review.keys))
    write_json(serving/'prediction_parity.json',parity)
    coverage=dict(catalog_items=len(products),factor_items=len(factors),catalog_with_factors=len(serving_factors),cold_users_held_out=len(cold),fit_users=len(users),training_ratings=len(train),elapsed_seconds=time.perf_counter()-start,synthetic=config['synthetic'],categories={})
    evitems={e['item_id'] for e in evidence};priced={p['item_id'] for p in products if p['price_usd'] is not None}
    for c in taxonomy['allowed_values']:
        ids={i for i in category if category[i]==c}
        coverage['categories'][c]=dict(catalog_items=len(ids),with_factors=len(ids&set(factors)),priced_evidence_factors=len(ids&priced&evitems&set(factors)))
    write_json(serving/'coverage_delta.json',coverage)
    write_json(serving/'sentinel.json',make_sentinels(rr,taxonomy,profiles))
    parents=[cm['package_id'],tm['package_id']]+([supplement['supplement_id']] if supplement else [])
    sm=manifest(serving,release['release_id']+'-serving',parents,config,config['synthetic'])
    release['serving_package_id']=sm['package_id'];release['commit']=sm['commit'];release['version_kind']='archive'
    if supplement:release['supplement']=dict(supplement_id=supplement['supplement_id'],manifest='supplement/supplement_manifest.json',sha256=config['supplement_manifest_sha256'])
    if 'packages' in release:release['packages']['serving']=dict(package_id=sm['package_id'],manifest='serving/manifest.json',sha256=sha(serving/'manifest.json'))
    write_json(out/'release.json',release)
    return dict(release_id=release['release_id'],catalog_items=len(products),factor_items=len(factors),serving_factor_items=len(serving_factors),fit_users=len(users),reused_model=reuse['reused'],max_abs_error=parity['max_abs_error'],seconds=time.perf_counter()-start)

def main():
    p=argparse.ArgumentParser();p.add_argument('--data',required=True);p.add_argument('--out',required=True);p.add_argument('--reuse-model')
    p.add_argument('--rank',type=int,default=16);p.add_argument('--iterations',type=int,default=5);p.add_argument('--reg',type=float,default=.1);p.add_argument('--seed',type=int,default=7);p.add_argument('--m',type=float,default=10.);p.add_argument('--threads',type=int,default=2)
    a=p.parse_args();print(build(**vars(a)))
if __name__=='__main__':main()
