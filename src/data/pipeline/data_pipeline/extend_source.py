"""Extend a pinned raw review prefix without downloading the existing bytes twice."""
import argparse
import json
import shutil
import time
import urllib.request
from pathlib import Path
from .build import sha,write_json

def extend(source,out,total_mib):
    source=Path(source);out=Path(out)
    out.mkdir(parents=True,exist_ok=True)
    for name in ['metadata.jsonl','metadata.source.json']:
        if not (out/name).exists():shutil.copy2(source/name,out/name)
    info=json.loads((source/'reviews.source.json').read_text())
    target=out/'reviews.jsonl';partial=out/'reviews.partial'
    if target.exists():raise FileExistsError(target)
    if not partial.exists():shutil.copy2(source/'reviews.jsonl',partial)
    start=time.perf_counter();requested=total_mib*1024*1024
    while partial.stat().st_size<requested:
        offset=partial.stat().st_size;end=min(offset+32*1024*1024,requested)-1
        req=urllib.request.Request(info['source'],headers={'Range':f'bytes={offset}-{end}'})
        with urllib.request.urlopen(req,timeout=120) as r:
            content_range=r.headers.get('Content-Range','')
            if not content_range.startswith(f'bytes {offset}-'):raise ValueError('Server did not honor range: '+content_range)
            data=r.read(end-offset+1)
        if len(data)!=end-offset+1:raise ValueError('Incomplete HTTP range')
        with partial.open('ab') as f:f.write(data)
        print(json.dumps({'downloaded_bytes':partial.stat().st_size,'target_bytes':requested}),flush=True)
    with partial.open('r+b') as f:
        f.seek(max(0,partial.stat().st_size-1024*1024));position=f.tell();tail=f.read();end=tail.rfind(b'\n')
        if end<0:raise ValueError('No complete record boundary')
        f.truncate(position+end+1)
    partial.rename(target)
    rows=0
    with target.open('rb') as f:
        for _ in f:rows+=1
    record=dict(info,requested_bytes=requested,bytes=target.stat().st_size,rows=rows,sha256=sha(target),seconds=time.perf_counter()-start,content_range=f'bytes 0-{target.stat().st_size-1} (assembled contiguous ranges)',downloaded_utc=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),sampling='bounded complete-record prefix extended at pinned revision; not representative')
    write_json(out/'reviews.source.json',record);print(json.dumps(record),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',required=True);p.add_argument('--out',required=True);p.add_argument('--reviews-mib',type=int,default=512)
    a=p.parse_args();extend(a.source,a.out,a.reviews_mib)
