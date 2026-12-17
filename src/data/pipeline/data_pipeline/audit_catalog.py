"""A-only model/variant and HTTP image audit. Never infer a child ASIN from popularity."""
import argparse
from collections import Counter,defaultdict
from concurrent.futures import ThreadPoolExecutor
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from .build import read_jsonl,write_json
from .transform import product,normalize_rating

def probe_image(url):
    if not url:return dict(status='missing')
    try:
        with urllib.request.urlopen(urllib.request.Request(url,method='HEAD'),timeout=15) as r:
            mime=r.headers.get('Content-Type','').split(';')[0]
            return dict(status='reachable_image' if mime.startswith('image/') else 'wrong_content_type',http_status=r.status,content_type=mime,bytes=r.headers.get('Content-Length'),final_url=r.url)
    except urllib.error.HTTPError as e:return dict(status='http_error',http_status=e.code)
    except Exception as e:return dict(status='network_error',error=type(e).__name__+': '+str(e)[:180])

def audit(raw,out,network=False):
    raw=Path(raw);out=Path(out);out.mkdir(parents=True,exist_ok=True)
    records={};rejected=[]
    cache={}
    if (out/'catalog_audit.json').exists():
        cache={r['image_url']:r['image_check'] for r in json.loads((out/'catalog_audit.json').read_text(encoding='utf-8')) if r.get('image_check',{}).get('status')=='reachable_image'}
    for r in read_jsonl(raw/'metadata.jsonl'):
        p,a=product(r)
        if p:
            details=r.get('details') or {}
            records[p['item_id']]=dict(item_id=p['item_id'],category=p['category'],title=p['title'],price_usd=p['price_usd'],image_url=p['image_url'],model=details.get('Item model number') or details.get('Model Name'),color=details.get('Color'),raw_details=details,selection_reason=a['selection_reason'],variant_status='unresolved_no_verified_child',detail_asin=None,product_url=None,image_source='same metadata record MAIN',image_check=dict(status='not_probed'),review_variants={},review_count=0,issues=[])
        elif 'keyboard' in str(r.get('title','')).lower() or 'earbud' in str(r.get('title','')).lower():rejected.append(a)
    variants=defaultdict(Counter)
    for r in read_jsonl(raw/'reviews.jsonl'):
        if r.get('parent_asin') in records and normalize_rating(r):variants[r['parent_asin']][r.get('asin') or '<missing>']+=1
    for pid,row in records.items():
        row['review_variants']=dict(variants[pid]);row['review_count']=sum(variants[pid].values())
        if len(variants[pid])>1:row['issues'].append('multiple_review_variants; do not transfer variant-specific claims')
        if row['price_usd'] is None:row['issues'].append('missing_historical_price')
        if not row['model']:row['issues'].append('no_model_number_in_metadata')
        details=row['raw_details'];title=row['title'].lower()
        if 'wired' in title and 'wireless' not in title and str(details.get('Connectivity Technology','')).lower() in ['rf','wireless','bluetooth']:row['issues'].append('title_vs_connectivity_conflict')
        try:
            if int(details.get('Number of Keys',999))<40 and ('full-size' in title or 'numeric keypad' in title):row['issues'].append('key_count_vs_title_conflict')
        except (ValueError,TypeError):pass
    if network:
        pairs=sorted(records.items())
        with ThreadPoolExecutor(max_workers=4) as pool:
            for (pid,row),check in zip(pairs,pool.map(lambda pair:cache.get(pair[1]['image_url']) or probe_image(pair[1]['image_url']),pairs)):
                row['image_check']=check
        print('Image probes complete',flush=True)
    stamp=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())
    for r in records.values():r['checked_at_utc']=stamp
    write_json(out/'catalog_audit.json',list(records.values()))
    write_json(out/'excluded_candidates.json',rejected)
    summary=dict(catalog_items=len(records),items_with_reviews=sum(bool(r['review_count']) for r in records.values()),review_rows=sum(r['review_count'] for r in records.values()),image_statuses=dict(Counter(r['image_check']['status'] for r in records.values())),variant_statuses=dict(Counter(r['variant_status'] for r in records.values())),issue_counts=dict(Counter(i for r in records.values() for i in r['issues'])),note='HTTP image checks establish reachability and image MIME only, not visual model identity. Links remain null until separately verified.')
    write_json(out/'summary.json',summary);print(json.dumps(summary,indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--raw',required=True);p.add_argument('--out',required=True);p.add_argument('--network',action='store_true')
    a=p.parse_args();audit(a.raw,a.out,a.network)
