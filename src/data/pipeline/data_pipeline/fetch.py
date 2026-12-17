"""Bounded, revision-pinned official source acquisition; raw files stay on A."""
import argparse
import hashlib
import json
import time
import urllib.request
from pathlib import Path

REPO='https://huggingface.co/datasets/McAuley-Lab/Amazon-Reviews-2023'

def download(out, meta_mib=64, reviews_mib=128):
    out=Path(out); out.mkdir(parents=True,exist_ok=True)
    revision=json.load(urllib.request.urlopen('https://huggingface.co/api/datasets/McAuley-Lab/Amazon-Reviews-2023',timeout=60))['sha']
    sources=[]
    for label,remote,mib in [('metadata','meta_categories/meta_Electronics.jsonl',meta_mib),('reviews','review_categories/Electronics.jsonl',reviews_mib)]:
        target=out/(label+'.jsonl'); info=out/(label+'.source.json')
        if target.exists():
            raise FileExistsError('Use a new raw directory; never overwrite a source snapshot')
        url=f'{REPO}/resolve/{revision}/raw/{remote}'
        count=mib*1024*1024; started=time.perf_counter()
        req=urllib.request.Request(url,headers={'Range':f'bytes=0-{count-1}'})
        with urllib.request.urlopen(req,timeout=120) as response:
            data=response.read(count)
            content_range=response.headers.get('Content-Range')
        data=data[:data.rfind(b'\n')+1]
        if not data: raise ValueError('No complete source records')
        target.write_bytes(data)
        record=dict(source=url,revision=revision,requested_bytes=count,bytes=len(data),rows=data.count(b'\n'),sha256=hashlib.sha256(data).hexdigest(),content_range=content_range,seconds=time.perf_counter()-started,sampling='bounded complete-record prefix, not representative',downloaded_utc=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
        info.write_text(json.dumps(record,indent=2),encoding='utf-8')
        sources.append(record); print(json.dumps({'file':label,**record}),flush=True)
    return sources

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--out',required=True);p.add_argument('--meta-mib',type=int,default=64);p.add_argument('--reviews-mib',type=int,default=128)
    a=p.parse_args();download(a.out,a.meta_mib,a.reviews_mib)
