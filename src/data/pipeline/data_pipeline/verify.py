"""A-side independent package checks, without Spark and without training a model."""
import argparse
import json
from pathlib import Path
from .build import sha,write_json

def verify(root):
    import pyarrow.parquet as pq
    root=Path(root);release=json.loads((root/'release.json').read_text(encoding='utf-8'))
    tables={};checks=0
    for package,entry in release['packages'].items():
        manifest_path=root/entry['manifest']
        assert sha(manifest_path)==entry['sha256'],'Manifest hash mismatch'
        manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
        assert manifest['package_id']==entry['package_id']
        for f in manifest['files']:
            path=(root/package/f['path']).resolve()
            assert path.is_relative_to((root/package).resolve())
            assert path.stat().st_size==f['bytes'] and sha(path)==f['sha256']
            checks+=1
        for name,t in manifest['tables'].items():
            table=pq.read_table(root/package/t['path']);rows=table.to_pylist()
            assert len(rows)==t['records']
            assert set(table.column_names)=={f['name'] for f in t['schema']['fields']}
            tables[name]=rows
    products={p['item_id']:p for p in tables['products']};assert len(products)==len(tables['products'])
    category_file=root/'catalog/category_mapping.json'
    allowed=json.loads(category_file.read_text(encoding='utf-8'))['allowed_values'] if category_file.exists() else ['earbuds','keyboard']
    for p in products.values():
        assert p['category'] in allowed
        assert p['price_usd'] is None or p['price_usd']>=0
        assert p['product_url'] is None or p['product_url']==f"https://www.amazon.com/dp/{p['detail_asin']}"
    ids=set()
    for e in tables['evidence']:
        assert e['evidence_id'] not in ids;ids.add(e['evidence_id'])
        assert e['item_id'] in products
        owner=products[e['item_id']]
        assert not owner['detail_asin'] or e['variant_asin']==owner['detail_asin'],'Evidence belongs to another display variant'
        assert 0<=e['start']<e['end']<=len(e['raw_text'])
        assert e['quote']==e['raw_text'][e['start']:e['end']]
    split=json.loads((root/'training/split.json').read_text(encoding='utf-8'))
    te,ve=split['train_end_ms_exclusive'],split['valid_end_ms_exclusive'];assert te<ve
    cold=set(split['cold_user_ids']);seen=set();fit=[]
    for r in tables['ratings']:
        assert 1<=r['rating']<=5 and isinstance(r['timestamp_ms'],int)
        w=0 if r['timestamp_ms']<te else 1 if r['timestamp_ms']<ve else 2
        key=(w,r['user_id'],r['item_id']);assert key not in seen;seen.add(key)
        if w==0 and r['user_id'] not in cold:fit.append(r)
    for kind,field in [('user','user_id'),('item','item_id')]:
        rows=[r for r in tables['mapping'] if r['kind']==kind]
        assert len({r['external_id'] for r in rows})==len(rows)
        assert sorted(r['int_id'] for r in rows)==list(range(len(rows)))
        assert {r['external_id'] for r in rows}=={r[field] for r in fit}
        assert [(r['external_id'],r['int_id']) for r in sorted(rows,key=lambda r:r['external_id'])]==[(x,i) for i,x in enumerate(sorted({r[field] for r in fit}))]
    result=dict(status='passed_local_validation_not_BC_receipt',release_id=release['release_id'],file_checks=checks,counts={k:len(v) for k,v in tables.items()},checked=['file hashes and sizes','manifest table schema and row counts','unique IDs and evidence ownership','Unicode quote offsets','valid categories/prices','window-level user-item uniqueness','cold users excluded from fit mappings','deterministic consecutive training-only mappings'])
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--release',required=True);p.add_argument('--out')
    a=p.parse_args();result=verify(a.release)
    if a.out:write_json(a.out,result)
    print(json.dumps(result,indent=2))
