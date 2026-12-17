"""HEAD only: check bound image MIME without downloading or displaying images."""
import json,urllib.request
from pathlib import Path
from datetime import datetime,timezone
from concurrent.futures import ThreadPoolExecutor

def main():
    resolution=json.loads(Path('configs/model_resolution_v2.json').read_text(encoding='utf-8'))
    old=json.loads(Path('../local_work/a_quality_v2/catalog_audit.json').read_text(encoding='utf-8'));rows={r['item_id']:r for r in old}
    def check(pair):
        pid,v=pair;url=v.get('display_image_url') or v['expected_image_url']
        req=urllib.request.Request(url,method='HEAD',headers={'User-Agent':'Mozilla/5.0'})
        with urllib.request.urlopen(req,timeout=20) as response:
            mime=response.headers.get('Content-Type','');assert mime.startswith('image/'),mime
            return pid,dict(item_id=pid,image_url=url,image_check=dict(status='reachable_image',http_status=response.status,content_type=mime,final_url=response.url),checked_at_utc=datetime.now(timezone.utc).isoformat())
    with ThreadPoolExecutor(max_workers=4) as pool:
        for pid,result in pool.map(check,resolution['verified_variants'].items()):rows[pid]={**rows.get(pid,{}),**result}
    out=Path('../local_work/a_quality_v3');out.mkdir(exist_ok=True)
    (out/'catalog_audit.json').write_text(json.dumps(list(rows.values()),ensure_ascii=False,indent=2),encoding='utf-8')
    print('HTTP image checks passed:',len(resolution['verified_variants']))

if __name__=='__main__':main()
