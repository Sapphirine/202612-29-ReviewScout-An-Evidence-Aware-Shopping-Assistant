"""Build immutable A catalog/training packages. No ranking, LLM or UI code."""
import argparse
from collections import Counter,defaultdict
import csv
import hashlib
import json
import platform
import time
from pathlib import Path
from .transform import product,evidence,normalize_rating,review_key,split_ratings,digest

def write_json(path,value):
    Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')

def read_jsonl(path,limit=None):
    with Path(path).open(encoding='utf-8') as f:
        for n,line in enumerate(f):
            if limit is not None and n>=limit:break
            yield json.loads(line)

def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()

def schemas():
    from pyspark.sql.types import StructType,StructField,StringType,DoubleType,LongType,BooleanType,MapType
    S=StringType();L=LongType();D=DoubleType()
    attr=StructType([StructField('value',BooleanType()),StructField('source_field',S),StructField('source_text',S)])
    def schema(fields):return StructType([StructField(n,t,True) for n,t in fields])
    return dict(products=schema([(n,S) for n in ['item_id','category','title','product_text']]+[('price_usd',D)]+[(n,S) for n in ['detail_asin','image_url','product_url']]+[('attributes',MapType(S,attr))]),
                evidence=schema([(n,S) for n in ['evidence_id','review_id','item_id','variant_asin']]+[('timestamp_ms',L),('raw_text',S),('start',L),('end',L),('quote',S)]),
                ratings=schema([('user_id',S),('item_id',S),('rating',D),('timestamp_ms',L)]),
                mapping=schema([('kind',S),('external_id',S),('int_id',L)]))

def build(config,out):
    started=time.perf_counter();out=Path(out)
    if out.exists():raise FileExistsError('Release paths are immutable; choose a new release_id/output')
    out.mkdir(parents=True);(out/'catalog').mkdir();(out/'training').mkdir();(out/'audit').mkdir()
    cfg=json.loads(Path(config).read_text(encoding='utf-8'));base=Path(config).resolve().parent
    if out.name != cfg['release_id']:raise ValueError('Output folder must equal release_id')
    quality={}
    if cfg.get('quality_audit'):
        quality={r['item_id']:r for r in json.loads((base/cfg['quality_audit']).read_text(encoding='utf-8'))}
        write_json(out/'audit/catalog_quality.json',list(quality.values()))
    if cfg.get('model_resolution'):
        resolution=json.loads((base/cfg['model_resolution']).read_text(encoding='utf-8'))
        cfg['verified_variants']=resolution['verified_variants']
        write_json(out/'audit/model_resolution.json',resolution)
    paths={k:(base/cfg[k]).resolve() for k in ['metadata','reviews']}
    sources={}
    for label,path in paths.items():
        sidecar=path.with_suffix('.source.json')
        sources[label]=json.loads(sidecar.read_text(encoding='utf-8'))
        if sources[label]['sha256']!=sha(path):raise ValueError('Raw source checksum mismatch')
    if len({s['revision'] for s in sources.values()})!=1:raise ValueError('Mixed source revisions')
    write_json(out/'catalog/source.json',sources)
    ps={};audits=[];raw_meta=0
    for raw in read_jsonl(paths['metadata'],cfg.get('metadata_limit')):
        raw_meta+=1;p,a=product(raw,cfg.get('verified_variants'),cfg.get('scope','initial'));audits.append(a)
        if p:
            if p['item_id'] in ps and ps[p['item_id']]!=p:raise ValueError('Conflicting metadata duplicate')
            ps[p['item_id']]=p
    erows={};rating_rows=[];raw_reviews=0;valid=0;duplicates=0;seen=set();missing_variant=0;variant_excluded=0
    for raw in read_jsonl(paths['reviews'],cfg.get('reviews_limit')):
        raw_reviews+=1;r=normalize_rating(raw)
        if not r:continue
        valid+=1;rid=review_key(raw)
        if rid in seen:duplicates+=1;continue
        seen.add(rid);rating_rows.append(r)
        if r['item_id'] in ps:
            missing_variant+=not bool(raw.get('asin'))
            # One display model per parent: only that child supplies its evidence.
            display_child=ps[r['item_id']]['detail_asin']
            if display_child and raw.get('asin')!=display_child:
                variant_excluded+=1;continue
            for e in evidence(raw,cfg.get('evidence_max_chars',600)):erows[e['evidence_id']]=e
    if not rating_rows:raise ValueError('No valid ratings')
    times=sorted({r['timestamp_ms'] for r in rating_rows})
    # Explicit boundaries preferred; automatic pilot quantiles do not select users.
    te=cfg.get('train_end_ms_exclusive',times[int((len(times)-1)*.7)])
    ve=cfg.get('valid_end_ms_exclusive',times[int((len(times)-1)*.85)])
    ratings,mapping,split=split_ratings(rating_rows,te,ve,cfg.get('cold_fraction',.2),cfg.get('seed',42))
    split['boundary_origin']='explicit config' if 'train_end_ms_exclusive' in cfg else 'pilot 70/85 percentiles of unique observed timestamps; freeze before B evaluates'
    write_json(out/'training/split.json',split)
    products=sorted(ps.values(),key=lambda p:p['item_id']);ev=sorted(erows.values(),key=lambda e:e['evidence_id'])
    preparation_seconds=time.perf_counter()-started
    from pyspark.sql import SparkSession
    spark=SparkSession.builder.master(cfg.get('spark_master','local[2]')).appName('A-data-engineering').config('spark.ui.enabled','false').config('spark.sql.session.timeZone','UTC').config('spark.sql.shuffle.partitions','2').getOrCreate()
    spark.sparkContext.setLogLevel('ERROR')
    tables=dict(products=products,evidence=ev,ratings=ratings,mapping=mapping)
    counts={};schema_defs={}
    try:
        types=schemas()
        import pyarrow as pa
        import pyarrow.parquet as pq
        from pyspark.sql import functions as F,Window
        # Spark independently implements the window dedup; compare with reference.
        raw_frame=spark.createDataFrame(rating_rows,'user_id string, item_id string, rating double, timestamp_ms long, stable_key string')
        windows=raw_frame.withColumn('_window',F.when(F.col('timestamp_ms')<te,0).when(F.col('timestamp_ms')<ve,1).otherwise(2))
        window=Window.partitionBy('_window','user_id','item_id').orderBy(F.col('timestamp_ms').desc(),F.col('stable_key').desc())
        spark_ratings=windows.withColumn('_n',F.row_number().over(window)).filter('_n = 1').select('user_id','item_id','rating','timestamp_ms')
        distributed=[r.asDict() for r in spark_ratings.collect()]
        if sorted(distributed,key=lambda r:(r['timestamp_ms'],r['user_id'],r['item_id']))!=ratings:raise ValueError('Spark and reference window dedup disagree')
        del distributed
        def arrow_type(t):
            from pyspark.sql.types import StringType,DoubleType,LongType,BooleanType,MapType,StructType
            if isinstance(t,StringType):return pa.string()
            if isinstance(t,DoubleType):return pa.float64()
            if isinstance(t,LongType):return pa.int64()
            if isinstance(t,BooleanType):return pa.bool_()
            if isinstance(t,MapType):return pa.map_(arrow_type(t.keyType),arrow_type(t.valueType))
            if isinstance(t,StructType):return pa.struct([pa.field(f.name,arrow_type(f.dataType),nullable=f.nullable) for f in t.fields])
            raise TypeError(t)
        for name,rows in tables.items():
            package='catalog' if name in ['products','evidence'] else 'training'
            frame=spark.createDataFrame(rows,types[name])
            target=out/package/(name+'.parquet')
            # Arrow writes the SAME Parquet contract on Windows without winutils.
            # Spark still runs time-window dedup and FK validation independently.
            arrow_schema=pa.schema([pa.field(f.name,arrow_type(f.dataType)) for f in types[name].fields])
            pq.write_table(pa.Table.from_pylist(rows,schema=arrow_schema),target,compression='snappy')
            counts[name]=pq.read_metadata(target).num_rows
            schema_defs[name]=json.loads(frame.schema.json())
            if counts[name]!=len(rows):raise ValueError('Parquet roundtrip row loss')
        # Distributed FK join checks the actual serialized tables, not only Python objects.
        ep=spark.createDataFrame(pq.read_table(out/'catalog/evidence.parquet').to_pylist(),types['evidence'])
        pp=spark.createDataFrame([(p['item_id'],) for p in pq.read_table(out/'catalog/products.parquet').to_pylist()],'item_id string')
        orphan_count=ep.join(pp.select('item_id'),'item_id','left_anti').count()
        if orphan_count:raise ValueError('Orphan evidence')
        environment=dict(python=platform.python_version(),platform=platform.platform(),spark=spark.version,java=spark.sparkContext._jvm.java.lang.System.getProperty('java.version'),spark_master=spark.sparkContext.master)
    finally:spark.stop()
    cold=set(split['cold_user_ids']);fit=[r for r in ratings if r['timestamp_ms']<te and r['user_id'] not in cold]
    train_items={r['item_id'] for r in fit};eids={e['item_id'] for e in ev}
    coverage=[]
    for category in sorted({p['category'] for p in products})+['all']:
        ids={p['item_id'] for p in products if category=='all' or p['category']==category}
        priced={i for i in ids if ps[i]['price_usd'] is not None};supported=priced&eids
        interactions=[r for r in ratings if r['item_id'] in ids]
        training=[r for r in fit if r['item_id'] in ids]
        per_user=Counter(r['user_id'] for r in training)
        later={r['user_id'] for r in interactions if r['timestamp_ms']>=te and r['rating']>=4}
        for metric,n,d,status in [('catalog_items',len(ids),len(products),'measured'),('priced_items',len(priced),len(ids),'measured'),('priced_with_evidence',len(supported),len(priced),'measured'),('with_review_any_price',len(ids&eids),len(ids),'measured'),('priced_evidence_train_item_intersection',len(supported&train_items),len(supported),'measured_not_factor_coverage'),('verified_image_and_model',sum(bool(ps[i]['detail_asin']) and cfg.get('verified_variants',{}).get(i,{}).get('image_status')=='visually_consistent_with_model_color_and_bundle' for i in supported),len(supported),'identity_checked_not_live_stock'),('image_url_reachable',sum(quality.get(i,{}).get('image_check',{}).get('status')=='reachable_image' for i in ids),len(ids),'http_image_mime_only'),('budget_lte_60_priced_evidence',sum(ps[i]['price_usd']<=60 for i in supported),len(supported),'measured'),('raw_observed_users',len({r['user_id'] for r in interactions}),len({r['user_id'] for r in ratings}),'measured'),('train_users_1',sum(n==1 for n in per_user.values()),len(per_user),'measured'),('train_users_2_4',sum(2<=n<=4 for n in per_user.values()),len(per_user),'measured'),('train_users_ge5',sum(n>=5 for n in per_user.values()),len(per_user),'measured'),('train_users_later_positive',len(set(per_user)&later),len(per_user),'measured'),('als_factor_intersection',None,len(supported),'pending_B'),('feedback_0_1_3_5_common_cohort',None,len(per_user),'pending_B')]:
            coverage.append(dict(category=category,metric=metric,numerator=n,denominator=d,status=status,release_id=cfg['release_id'],train_end_ms_exclusive=te,valid_end_ms_exclusive=ve))
    with (out/'audit/coverage.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(coverage[0]));w.writeheader();w.writerows(coverage)
    write_json(out/'audit/product_audit.json',audits)
    write_json(out/'audit/environment.json',environment)
    summary=dict(release_id=cfg['release_id'],status='local pilot; not signed off by B/C',raw_metadata_rows=raw_meta,raw_review_rows=raw_reviews,valid_review_rows=valid,exact_duplicate_reviews=duplicates,missing_review_variant=missing_variant,counts=counts,categories=dict(Counter(p['category'] for p in products)),catalog_items_with_evidence=len(eids),matched_review_count=len({e['review_id'] for e in ev}),unknown_display_variant_count=sum(p['detail_asin'] is None for p in products),fit_rows=len(fit),train_item_catalog_intersection=len(train_items&set(ps)),source_bytes=sum(s['bytes'] for s in sources.values()),preparation_seconds=preparation_seconds,total_seconds=time.perf_counter()-started,limitations=['Prefix samples are not representative; catalog and review slices are independent.','Full historical evidence is for frozen-catalog shopping only; B must filter timestamp_ms at historical prediction cutoff.','Unknown product variants are not suitable for variant-specific assertions; detail links remain null.','Image URLs are metadata MAIN records; reachability/model match not manually verified.','ALS factor coverage and real B/C loading receipts are pending.','Bounded Python extraction, Spark window dedup/foreign-key validation, Arrow Parquet IO; not a full distributed-scale ETL benchmark.'])
    write_json(out/'audit/summary.json',summary)
    summary.update(excluded_other_variant_reviews=variant_excluded,verified_display_models=sum(bool(p['detail_asin']) for p in products),reachable_image_urls=sum(quality.get(p['item_id'],{}).get('image_check',{}).get('status')=='reachable_image' for p in products))
    summary['limitations'][3]='Image HTTP reachability checked separately from visual identity; visual model/color/bundle corroboration is limited to resolved records.'
    write_json(out/'audit/summary.json',summary)
    root=Path(__file__).resolve().parents[1]
    if cfg.get('scope')=='electronics':
        from .taxonomy import contract
        write_json(out/'catalog/category_mapping.json',contract())
    codefiles=sorted((root/'data_pipeline').glob('*.py'))
    codehash=digest({p.name:sha(p) for p in codefiles})
    source_archive=out/'audit/data_pipeline_source.zip'
    import zipfile
    with zipfile.ZipFile(source_archive,'w',zipfile.ZIP_DEFLATED) as z:
        for p in codefiles:z.write(p,'data_pipeline/'+p.name)
    commit=sha(source_archive)
    release=dict(release_id=cfg['release_id'],schema_version='1.0',version_kind='archive',commit=commit,packages={})
    for package in ['catalog','training']:
        folder=out/package;files=[]
        for p in sorted(folder.rglob('*')):
            if not p.is_file() or p.name.startswith('.'):continue
            table=next((t for t in tables if t+'.parquet' in p.parts),None)
            record=dict(path=p.relative_to(folder).as_posix(),bytes=p.stat().st_size,sha256=sha(p))
            if table and p.suffix=='.parquet':record['records']=counts[table]
            files.append(record)
        package_id=cfg['release_id']+'-'+package
        manifest=dict(schema_version='1.0',package_id=package_id,parent_package_ids=[],version_kind='archive',commit=commit,build_config={k:v for k,v in cfg.items() if k not in ['metadata','reviews','quality_audit','model_resolution']},sources=sources,time_split=split,files=files,tables={t:dict(path=t+'.parquet',records=counts[t],schema=schema_defs[t]) for t in tables if (t in ['products','evidence'])==(package=='catalog')})
        # Keep held-out user IDs out of C's catalog package.
        if package=='catalog':manifest['time_split']={k:v for k,v in split.items() if k!='cold_user_ids'}
        write_json(folder/'manifest.json',manifest)
        release['packages'][package]=dict(package_id=package_id,manifest=package+'/manifest.json',sha256=sha(folder/'manifest.json'))
    write_json(out/'release.json',release)
    print(json.dumps(summary,ensure_ascii=False,indent=2))
    return summary

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--config',required=True);p.add_argument('--out',required=True)
    a=p.parse_args();build(a.config,a.out)
