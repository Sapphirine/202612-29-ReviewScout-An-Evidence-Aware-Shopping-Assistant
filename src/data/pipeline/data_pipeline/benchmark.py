"""Measure bounded source scans and item/review joins at two scales (A only)."""
import argparse
import json
import time
from pathlib import Path
from .transform import product,normalize_rating
from .build import write_json

def scan(path,limit,fn):
    rows=0;size=0
    with Path(path).open('rb') as f:
        for line in f:
            if limit is not None and rows>=limit:break
            rows+=1;size+=len(line);fn(json.loads(line))
    return rows,size

def benchmark(raw):
    result=[];raw=Path(raw)
    for label,ml,rl in [('small',2274,22088),('pilot',None,None)]:
        start=time.perf_counter();products={};matches=[]
        def add_product(r):
            p,_=product(r)
            if p:products[p['item_id']]=p
        def add_review(r):
            v=normalize_rating(r)
            if v and v['item_id'] in products:matches.append(v['item_id'])
        mr,mb=scan(raw/'metadata.jsonl',ml,add_product)
        rr,rb=scan(raw/'reviews.jsonl',rl,add_review)
        elapsed=time.perf_counter()-start
        result.append(dict(scale=label,metadata_rows=mr,review_rows=rr,bytes_scanned=mb+rb,seconds=elapsed,selected_products=len(products),matched_review_rows=len(matches),matched_items=len(set(matches)),method='Python bounded scan and exact parent-key join; excludes Spark startup, Parquet writing and network'))
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--raw',required=True);p.add_argument('--out',required=True)
    a=p.parse_args();results=benchmark(a.raw);write_json(a.out,results);print(json.dumps(results,indent=2))
