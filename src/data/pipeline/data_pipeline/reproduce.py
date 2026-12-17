"""Rebuild logical records from raw inputs and compare with a frozen release."""
import argparse
import json
from pathlib import Path
from .build import read_jsonl,write_json
from .transform import product,evidence,normalize_rating,review_key,split_ratings,digest

def reproduce(config,release):
    import pyarrow.parquet as pq
    config=Path(config);cfg=json.loads(config.read_text(encoding='utf-8'));root=Path(release)
    if cfg.get('model_resolution'):
        cfg['verified_variants']=json.loads((config.parent/cfg['model_resolution']).read_text(encoding='utf-8'))['verified_variants']
    ps={}
    for r in read_jsonl(config.parent/cfg['metadata'],cfg.get('metadata_limit')):
        p,_=product(r,cfg.get('verified_variants'),cfg.get('scope','initial'))
        if p:ps[p['item_id']]=p
    es={};rs=[];seen=set()
    for r in read_jsonl(config.parent/cfg['reviews'],cfg.get('reviews_limit')):
        row=normalize_rating(r)
        if row is None:continue
        rid=review_key(r)
        if rid in seen:continue
        seen.add(rid);rs.append(row)
        if row['item_id'] in ps:
            child=ps[row['item_id']]['detail_asin']
            if child and r.get('asin')!=child:continue
            for e in evidence(r,cfg.get('evidence_max_chars',600)):es[e['evidence_id']]=e
    split=json.loads((root/'training/split.json').read_text())
    ratings,mapping,_=split_ratings(rs,split['train_end_ms_exclusive'],split['valid_end_ms_exclusive'],cfg['cold_fraction'],cfg['seed'])
    expected=dict(products=sorted(ps.values(),key=lambda p:p['item_id']),evidence=sorted(es.values(),key=lambda e:e['evidence_id']),ratings=ratings,mapping=mapping)
    hashes={}
    for name,rows in expected.items():
        package='catalog' if name in ['products','evidence'] else 'training'
        actual=pq.read_table(root/package/(name+'.parquet')).to_pylist()
        if name=='products':
            for p in actual:p['attributes']=dict(p['attributes'])
        assert actual==rows,'Raw source replay differs: '+name
        hashes[name]=digest(rows)
    return dict(status='passed',release_id=split.get('release_id',cfg['release_id']),logical_sha256=hashes,checks=['raw-to-product transformation','raw-review identity and quote lineage','source-record duplicate elimination','latest rating per window','stable cold split and mapping'])

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--config',required=True);p.add_argument('--release',required=True);p.add_argument('--out',required=True)
    a=p.parse_args();r=reproduce(a.config,a.release);write_json(a.out,r);print(json.dumps(r,indent=2))
