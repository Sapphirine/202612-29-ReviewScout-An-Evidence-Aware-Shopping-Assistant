import hashlib
import json
import io
import zipfile
from pathlib import Path

def read_json(path):return json.loads(Path(path).read_text(encoding='utf-8'))
def write_json(path, obj):
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(obj,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8')
def read_rows(path):
    p=Path(path)
    if p.suffix=='.parquet':
        import pyarrow.parquet as pq
        return pq.read_table(p).to_pylist()
    if p.suffix=='.jsonl':return [json.loads(s) for s in p.read_text().splitlines() if s.strip()]
    return read_json(p)
def write_rows(path, rows):
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    if p.suffix=='.parquet':
        import pyarrow as pa
        import pyarrow.parquet as pq
        pq.write_table(pa.Table.from_pylist(rows),p)
    else:p.write_text(''.join(json.dumps(r,ensure_ascii=False,allow_nan=False)+'\n' for r in rows))
def row_count(path):
    if Path(path).suffix=='.parquet':
        import pyarrow.parquet as pq
        return pq.ParquetFile(path).metadata.num_rows
    return len(read_rows(path))
def normalize_release(release):
    release=dict(release)
    for key,pkg in release.get('packages',{}).items():release[key+'_package_id']=pkg['package_id']
    return release
def normalize_split(split):
    split=dict(split)
    if 'train_end_ms_exclusive' in split:
        split['train_end_ms']=split['train_end_ms_exclusive'];split['valid_end_ms']=split['valid_end_ms_exclusive'];split['boundary_rule']='train_lt_valid_lt_test'
    return split
def normalize_products(products):
    for x in products:
        attrs=x.get('attributes') or {}
        if isinstance(attrs,str):attrs=json.loads(attrs)
        if isinstance(attrs,list):attrs=dict(attrs)
        x['attributes']={k:v for k,v in attrs.items() if v is not None}
    return products
def category_mapping(catalog_dir):
    path=Path(catalog_dir)/'category_mapping.json'
    if not path.exists():return dict(version='legacy-two-category',allowed_values=['earbuds','keyboard'])
    mapping=read_json(path);values=mapping.get('allowed_values')
    if not isinstance(values,list) or not values or any(not isinstance(v,str) or not v for v in values) or len(set(values))!=len(values):
        raise ValueError('invalid category_mapping allowed_values')
    if not isinstance(mapping.get('version'),str):raise ValueError('category_mapping missing version')
    return mapping
def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()
def safe_file(root, relative):
    root=Path(root).resolve();p=(root/relative).resolve()
    if not p.is_relative_to(root):raise ValueError('manifest path escapes package')
    return p
def verify_package(root):
    root=Path(root);m=read_json(root/'manifest.json')
    for k in ['schema_version','package_id','parent_package_ids','commit','files']:
        if k not in m:raise ValueError(f'manifest missing {k}')
    fs=m['files']
    if isinstance(fs,dict):fs=[dict(v,path=k) for k,v in fs.items()]
    if not fs:raise ValueError('empty manifest')
    paths=set()
    for f in fs:
        path=f['path']
        if path in paths:raise ValueError('duplicate manifest path')
        paths.add(path);p=safe_file(root,path)
        if not p.is_file() or p.stat().st_size!=f['bytes'] or sha(p)!=f['sha256']:raise ValueError(f'checksum mismatch: {p}')
        if 'records' in f and p.suffix in ('.jsonl','.parquet') and row_count(p)!=f['records']:raise ValueError('record count mismatch')
    return m
def manifest(root, package_id, parents, config, synthetic=False):
    root=Path(root);files=[]
    for p in sorted(root.rglob('*')):
        if p.is_file() and p.name!='manifest.json':
            f=dict(path=p.relative_to(root).as_posix(),bytes=p.stat().st_size,sha256=sha(p))
            if p.suffix in ('.parquet','.jsonl'):f['records']=row_count(p)
            files.append(f)
    code=Path(__file__).parent.parent;buffer=io.BytesIO()
    with zipfile.ZipFile(buffer,'w',compression=zipfile.ZIP_DEFLATED) as z:
        for sub in ['ranking','evaluation','tools','tests']:
            for p in sorted((code/sub).glob('*.py')):
                info=zipfile.ZipInfo(p.relative_to(code).as_posix(),date_time=(2026,12,8,0,0,0));info.compress_type=zipfile.ZIP_DEFLATED;z.writestr(info,p.read_bytes())
    archive=buffer.getvalue();digest=hashlib.sha256(archive).hexdigest();versions=code/'source_versions';versions.mkdir(exist_ok=True)
    (versions/f'B_source_{digest}.zip').write_bytes(archive)
    m=dict(schema_version='1.0',package_id=package_id,parent_package_ids=parents,commit=digest,version_kind='archive',source_archive=f'source_versions/B_source_{digest}.zip',build_config=config,synthetic=synthetic,files=files)
    write_json(root/'manifest.json',m);return m
def table(root, stem):
    for ext in ['parquet','jsonl','json']:
        p=Path(root)/f'{stem}.{ext}'
        if p.exists():return read_rows(p)
    raise FileNotFoundError(f'missing table {stem} in {root}')
def data_inputs(root):
    root=Path(root);cm=verify_package(root/'catalog');tm=verify_package(root/'training');release=normalize_release(read_json(root/'release.json'))
    for sub in ['catalog','training']:
        pkg=release.get('packages',{}).get(sub)
        if pkg and sha(root/pkg['manifest'])!=pkg['sha256']:raise ValueError('manifest digest mismatch')
    if release['catalog_package_id']!=cm['package_id'] or release['training_package_id']!=tm['package_id']:raise ValueError('release lineage mismatch')
    p=normalize_products(table(root/'catalog','products'));e=table(root/'catalog','evidence');r=table(root/'training','ratings');mapping=table(root/'training','mapping');split=normalize_split(read_json(root/'training'/'split.json'))
    ids={x['item_id'] for x in p}
    if len(ids)!=len(p):raise ValueError('duplicate product ID')
    taxonomy=category_mapping(root/'catalog')
    if any(x['category'] not in taxonomy['allowed_values'] for x in p):raise ValueError('category outside source taxonomy')
    for x in p:
        attrs=x.get('attributes') or {}
        if isinstance(attrs,str):attrs=json.loads(attrs)
        x['attributes']={k:v for k,v in attrs.items() if v is not None}
        price=x.get('price_usd')
        if price is not None and (not __import__('math').isfinite(price) or price<0):raise ValueError('invalid price')
    if len({x['evidence_id'] for x in e})!=len(e):raise ValueError('duplicate evidence ID')
    for x in e:
        if x['item_id'] not in ids:raise ValueError('orphan evidence')
        if not 0<=x['start']<x['end']<=len(x['raw_text']) or x['raw_text'][x['start']:x['end']]!=x['quote']:raise ValueError('invalid evidence quote')
    cold=set(split.get('cold_user_ids',[]))
    fit=[x for x in r if x['timestamp_ms']<split['train_end_ms'] and x['user_id'] not in cold]
    for kind in ['user','item']:
        rows=[x for x in mapping if x['kind']==kind]
        if len({x['external_id'] for x in rows})!=len(rows) or len({x['int_id'] for x in rows})!=len(rows):raise ValueError('mapping not bijective')
        if any(not isinstance(x['int_id'],int) or x['int_id']<0 or x['int_id']>2147483647 for x in rows):raise ValueError('invalid ALS integer mapping')
        mapped={x['external_id'] for x in rows}
        if any(x[kind+'_id'] not in mapped for x in fit):raise ValueError('training rating unmapped')
    for x in r:
        if not 1<=x['rating']<=5 or not isinstance(x['timestamp_ms'],int):raise ValueError('invalid rating/time')
    if split.get('boundary_rule')!='train_lt_valid_lt_test' or not split['train_end_ms']<split['valid_end_ms']:raise ValueError('unsupported split; see DATA_CONTRACT.md')
    return release,cm,tm,p,e,r,mapping,split
def dedup(rows):
    latest={}
    for r in sorted(rows,key=lambda x:(x['timestamp_ms'],x['user_id'],x['item_id'],x['rating'])):latest[r['user_id'],r['item_id']]=r
    return list(latest.values())
