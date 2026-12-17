"""A-only, immutable supplement. Never changes catalog or training records."""
import argparse,copy,csv,json,math,time,zipfile
from collections import Counter,defaultdict
from datetime import datetime,timezone
from decimal import Decimal
from pathlib import Path
from .build import sha,write_json

def judge(p,e):
    owner=p['item_id']==e['item_id']
    quote=0<=e['start']<e['end']<=len(e['raw_text']) and e['raw_text'][e['start']:e['end']]==e['quote']
    variant=e['variant_asin']==p['detail_asin'] if p['detail_asin'] else None
    scope='none' if not owner or not quote or variant is False else ('displayed_variant' if variant else 'parent_product_only')
    return dict(owner_match=owner,variant_match=variant,quote_match=quote,allowed_claim_scope=scope)

def eligible(p,op,budget,required=None):
    value=p['price_usd']
    if value is None or not math.isfinite(value) or value<0:return False,'missing_or_invalid_price'
    value,budget=Decimal(str(value)),Decimal(str(budget))
    if not (value<budget if op=='<' else value<=budget):return False,'over_budget_or_excluded_boundary'
    attrs=dict(p['attributes'])
    for name,want in (required or {}).items():
        if name not in attrs:return False,'required_attribute_unknown'
        if attrs[name]['value']!=want:return False,'required_attribute_mismatch'
    return True,None

def generate(root,out,attempts):
    import pyarrow.parquet as pq
    started=time.perf_counter();root,out=Path(root).resolve(),Path(out).resolve()
    if out.exists():raise FileExistsError(out)
    out.mkdir(parents=True);audit=out/'audit';audit.mkdir()
    def read(p):return json.loads(p.read_text(encoding='utf-8'))
    release=read(root/'release.json');rid=release['release_id'];sid='a-supplement-20261209-v3'
    manifest=read(root/'catalog/manifest.json');mapping=read(root/'catalog/category_mapping.json')
    for f in manifest['files']:assert sha(root/'catalog'/f['path'])==f['sha256']
    delivery=root.parents[2]/'output/Electronics_Data_Engineering'
    missing=[];checked=[]
    inventory=read(delivery/'checksums.json') if (delivery/'checksums.json').exists() else {}
    if not inventory:missing.append('original delivery checksums.json and optional ZIP inventory unavailable; catalog manifest still verified')
    for name,digest in inventory.items():
        p=delivery/name
        if p.exists():assert sha(p)==digest;checked.append(name)
        else:missing.append(name)
    ps=pq.read_table(root/'catalog/products.parquet').to_pylist();es=pq.read_table(root/'catalog/evidence.parquet').to_pylist()
    pd={p['item_id']:p for p in ps};ed={e['evidence_id']:e for e in es}
    assert len(pd)==len(ps) and len(ed)==len(es)
    pa=read(root/'audit/product_audit.json');assert len(pa)==len(pd) and {a['item_id'] for a in pa}==set(pd)
    resolution=read(root/'audit/model_resolution.json');quality={a['item_id']:a for a in read(root/'audit/catalog_quality.json')}
    verified=resolution['verified_variants'];rejected={a['item_id']:a for a in resolution['rejected_link_candidates']}
    by=defaultdict(list)
    for e in es:
        assert e['item_id'] in pd
        result=judge(pd[e['item_id']],e);assert result['owner_match'] and result['quote_match']
        by[e['item_id']].append(e)
    write_json(audit/'input_check.json',dict(base_release_id=rid,products=len(ps),evidence=len(es),items_with_evidence=len(by),unique_audit=True,checked_files=checked,missing_files=missing,schemas={n:str(pq.read_schema(root/'catalog'/f'{n}.parquet')) for n in ['products','evidence']},training_required_for_this_supplement=False))
    write_json(audit/'product_audit.json',pa);write_json(audit/'model_resolution.json',resolution)
    states=[]
    for p in ps:
        pid=p['item_id'];v=verified.get(pid);q=quality.get(pid,{})
        if v:
            assert p['detail_asin']==v['detail_asin'] and p['image_url']==v.get('display_image_url',v['expected_image_url'])
            assert p['product_url']=='https://www.amazon.com/dp/'+v['detail_asin']
        states.append(dict(item_id=pid,model='confirmed' if v else 'unverified',image_access='reachable' if q.get('image_check',{}).get('status')=='reachable_image' else 'unchecked',image_consistency='consistent' if v else 'unchecked',product_link='confirmed' if v else 'unchecked',price_scope='parent_product' if p['price_usd'] is not None else 'unknown',price_applicable_to_displayed_variant=False,price_observed_at=None,identity_checked_at=v.get('checked_at') if v else None,identity_checked_on=v.get('checked_on',resolution.get('checked_on')) if v else None,image_access_checked_at=q.get('checked_at_utc'),method=v.get('image_method',resolution['method']) if v else 'no identity corroboration',source_url=v.get('source_url') if v else None,rejected_candidate=rejected.get(pid),reason='Historical price belongs to parent-keyed metadata; no timestamp or child-specific price binding. Rejected candidate does not prove the whole parent product is a mismatch.'))
    sd={s['item_id']:s for s in states};write_json(audit/'verification_status.json',dict(schema_version='1.0',release_id=rid,records=states))
    write_json(audit/'status_mapping.json',dict(schema_version='1.0',dimensions={'model':['confirmed','unverified','mismatch'],'image_access':['reachable','unavailable','unchecked'],'image_consistency':['consistent','mismatch','unchecked'],'product_link':['confirmed','mismatch','unavailable','unchecked'],'price_scope':['displayed_variant','parent_product','unknown']},legacy={'variant_status':{'verified':'confirmed','unverified':'unverified','unresolved_no_verified_child':'unverified'},'image_check.status':{'reachable_image':'reachable'},'image_status':{'visually_consistent_with_model_color_and_bundle':'consistent','metadata_MAIN_unchecked':'unchecked','missing':'unchecked','confirmed_child_page_MAIN_asset':'consistent'},'link_status':{'identity_confirmed_from_cached_product_page; live_stock_unverified':'confirmed','hidden_unverified_model':'unchecked'}},semantics={'unverified':'Insufficient identity evidence, not a negative finding','unchecked':'No check for this dimension; not equivalent to unavailable','mismatch':'Specific candidate contradicted by evidence; see rejected_candidate','confirmed':'Identity only, no live stock or price promise','price_observed_at':'null when unknown; never substitute download date','parent_product':'Price field is on parent-keyed metadata, not proof of specific child price'},rejected_candidate_status={'model_revision_mismatch':'mismatch','color_mismatch':'mismatch','color_mismatch_secondary_source':'mismatch'}))
    # Real positive examples and clearly isolated negative fixtures.
    p=next(p for p in ps if p['detail_asin'] and p['detail_asin']!=p['item_id'] and by[p['item_id']] and verified.get(p['item_id'],{}).get('excluded_variant'));e=by[p['item_id']][0]
    cases=[]
    def case(name,p,e,kind='real',operation=None):
        cases.append(dict(case_id=name,fixture_kind=kind,product_item_id=p['item_id'],evidence_id=e['evidence_id'],inputs=dict(product={k:p[k] for k in ['item_id','detail_asin']},evidence=e),construction=operation,expected=judge(p,e),reason='Check ownership, child identity and exact Unicode slice independently.'))
    case('confirmed_child',p,e);case('exact_quote',p,e)
    wrong=copy.deepcopy(e);wrong['variant_asin']=resolution['verified_variants'][p['item_id']].get('excluded_variant',next(x['variant_asin'] for x in es if x['variant_asin']!=p['detail_asin']))
    case('wrong_child',p,wrong,'constructed_negative','Replace variant_asin with another observed real child; this is NOT a catalog evidence record.')
    other=next(x for x in es if x['item_id']!=p['item_id']);case('wrong_owner',p,other,'constructed_negative','Pair two real records from different parents.')
    bad=copy.deepcopy(e);bad['quote']+=' altered';case('altered_quote',p,bad,'constructed_negative','Append text to the quote only.')
    pp=next(x for x in ps if not x['detail_asin'] and by[x['item_id']]);case('parent_only',pp,by[pp['item_id']][0])
    write_json(audit/'integration_cases.json',dict(schema_version='1.0',release_id=rid,cases=cases))
    def flags(p):
        s=sd[p['item_id']];ee=by[p['item_id']]
        return dict(valid_price=p['price_usd'] is not None and math.isfinite(p['price_usd']) and p['price_usd']>=0,with_parent_evidence=bool(ee),confirmed_variant=s['model']=='confirmed',confirmed_variant_evidence=s['model']=='confirmed' and any(judge(p,x)['variant_match'] is True for x in ee),price_scope_clear=s['price_scope'] in ['parent_product','displayed_variant'],image_verified=s['image_access']=='reachable' and s['image_consistency']=='consistent',link_confirmed=s['product_link']=='confirmed')
    ff={p['item_id']:flags(p) for p in ps};rows=[];gaps=Counter()
    required=['valid_price','confirmed_variant','confirmed_variant_evidence','price_scope_clear','image_verified','link_confirmed']
    for f in ff.values():
        for k in required:
            if not f[k]:gaps[k]+=1
    for cat in mapping['allowed_values']:
        fs=[ff[p['item_id']] for p in ps if p['category']==cat]
        rows.append(dict(category=cat,products=len(fs),**{k:sum(f[k] for f in fs) for k in ['valid_price','with_parent_evidence','confirmed_variant','confirmed_variant_evidence']},price_and_evidence=sum(f['valid_price'] and f['with_parent_evidence'] for f in fs),demo_ready=sum(all(f[k] for k in required) for f in fs)))
    with (audit/'joint_coverage.csv').open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    write_json(audit/'demo_gaps.json',dict(required_conditions=required,missing_condition_counts=dict(gaps),overlapping_counts=True,demo_ready=sum(r['demo_ready'] for r in rows)))
    selected=[]
    for cat in ['earbuds','speakers','networking']:
        eligible_ps=sorted([p for p in ps if p['category']==cat and p['item_id'] in resolution['demo_ids'] and ff[p['item_id']]['valid_price'] and by[p['item_id']]],key=lambda p:(not bool(p['detail_asin']),-len(by[p['item_id']])))[:3]
        for p in eligible_ps:
            selected.append(dict(release_id=rid,category=cat,item_id=p['item_id'],detail_asin=p['detail_asin'],evidence_ids=[e['evidence_id'] for e in by[p['item_id']]][:3],english_request=f"Find {cat.replace('_',' ')} and explain the review evidence; distinguish parent-level feedback from a verified model.",demo_ready=all(ff[p['item_id']][k] for k in required),verified_conditions=ff[p['item_id']],missing_conditions=[k for k in required if not ff[p['item_id']][k]],audit_reference='verification_status.json#'+p['item_id'],selection='manually targeted categories, deterministic evidence-rich candidates; not an evaluation sample'))
    write_json(audit/'demo_items.json',dict(schema_version='1.0',release_id=rid,target=dict(categories=3,items_per_category=3),status='verified_offline_historical_price_demo',price_display_requirement='Show Historical parent-product price; date unknown; not live or child-specific price. Same qualifier required in budget explanations.',image_validation_method='Legacy visual check OR confirmed child-page MAIN asset attribution plus HTTP image response; new images not visually inspected.',items=selected))
    write_json(audit/'external_checks.json',read(Path(attempts)))
    # True catalog values, explicit three-product subset; no ranking claim.
    subset=sorted([p for p in ps if p['item_id'] in ['B003EGY6Y8','B09KT4P3M1','B0BBDQRTWY']],key=lambda p:Decimal(str(p['price_usd'])))
    assert len(subset)==3 and len({p['price_usd'] for p in subset})==3
    boundary=str(subset[-1]['price_usd']);low=str(Decimal(str(subset[0]['price_usd']))-Decimal('0.01'));budget_cases=[]
    for name,op,amount in [('strict_boundary','<',boundary),('inclusive_boundary','<=',boundary),('below_all','<=',low)]:
        ok=[];excluded=[]
        for p in subset:
            yes,why=eligible(p,op,amount)
            if yes:ok.append(p['item_id'])
            else:excluded.append(dict(item_id=p['item_id'],reason=why))
        all_ids=[p['item_id'] for p in ps if eligible(p,op,amount)[0]]
        budget_cases.append(dict(case_id=name,release_id=rid,scope='explicit_subset',item_ids=[p['item_id'] for p in subset],category=None,english_request=f'Show products priced {"under" if op=="<" else "at most"} ${amount} in this fixed test set.',operator=op,budget_usd=amount,hard_conditions={},expected_eligible_ids=ok,excluded_items=excluded,full_catalog_expected_eligible_ids=all_ids,price_basis='Historical parent metadata price only; filter test, not child-price or demo-ready certification'))
    assert [len(c['expected_eligible_ids']) for c in budget_cases]==[2,3,0]
    write_json(audit/'budget_cases.json',dict(schema_version='1.0',release_id=rid,amount_semantics='Decimal(str(price_usd)); USD',cases=budget_cases))
    # Freeze catalog; expose exact leaves needing a coordinated mapping update.
    reviewed=[a for a in pa if a['category'] in ['keyboard','earbuds','speakers','wearables','networking','accessories']]
    suspects=[a for a in reviewed if any(any(word in str(label).lower() for word in ['band','strap','replacement','case','cover','cable']) for label in a['source_categories'])]
    write_json(audit/'classification_review.json',dict(status='exact_wristband_leaf_fixed_in_electronics_v2',reviewed_items=len(reviewed),categories=['keyboard','earbuds','speakers','wearables','networking','accessories'],source_label_candidates=suspects,decision='Clips, Arm & Wristbands now maps to accessories. Other source-path/title ambiguity remains documented; never reclassify by title.',demo_candidate_paths=[a for a in pa if a['item_id'] in {x['item_id'] for x in selected}]))
    previous=root.parent/'a-electronics-20261209-v1'
    old={p['item_id']:p for p in pq.read_table(previous/'catalog/products.parquet').to_pylist()}
    changes=[dict(item_id=p['item_id'],old_category=old[p['item_id']]['category'],new_category=p['category'],basis='Exact source label Clips, Arm & Wristbands') for p in ps if old[p['item_id']]['category']!=p['category']]
    assert len(changes)==50 and all(c['old_category']=='wearables' and c['new_category']=='accessories' for c in changes)
    write_json(audit/'category_changes.json',dict(previous_version='electronics-v1',version=mapping['version'],changes=changes))
    ready=sum(x['demo_ready'] for x in selected)
    assert ready==9 and Counter(x['category'] for x in selected)==dict(earbuds=3,speakers=3,networking=3)
    write_json(audit/'demo_acceptance.json',dict(selected_ready=ready,all_catalog_ready=sum(r['demo_ready'] for r in rows),price_semantics='historical parent-product price; observed date unknown; not child or live price',date_required=False,image_checks='page-asset attribution and HTTP reachability; new visual inspection unavailable',B_C_display_checks='pending'))
    # Copy generator and tests so recipients can reproduce offline from catalog.
    source=out/'code/data_pipeline';source.mkdir(parents=True)
    import shutil
    for name in ['__init__.py','supplement.py','build.py','transform.py','taxonomy.py','validate_supplement.py']:
        shutil.copy2(Path(__file__).parent/name,source/name)
    tests=out/'code/tests';tests.mkdir();(tests/'__init__.py').write_text('')
    shutil.copy2(Path(__file__).parents[1]/'tests/test_supplement.py',tests/'test_supplement.py')
    elapsed=time.perf_counter()-started
    write_json(audit/'execution.json',dict(command=f'python -m data_pipeline.supplement --release {root} --out NEW_SUPPLEMENT --attempts {attempts}',seconds=elapsed,python=__import__('platform').python_version(),pyarrow=__import__('pyarrow').__version__,local_validation='pending independent validator',B_receipt='pending',C_receipt='pending',base_catalog_only=True))
    (out/'说明.md').write_text('''# A 线补充核验材料

绑定 a-electronics-20261209-v2 / electronics-v2。本补充包须配新版 catalog，不能配旧版。C 不需要 training。分类修正 50 件配件；商品身份和部分主图已更新，B 必须重建索引。

- audit/verification_status.json 与 status_mapping.json：统一状态。已确认身份不代表实时库存/价格；拒绝某个子型号不代表整个父商品是错误商品。
- audit/product_audit.json、model_resolution.json：原始审计依据与型号依据。
- audit/integration_cases.json：父子型号、错商品和篡改引用案例。constructed_negative 仅测试，严禁写入正式证据。
- audit/joint_coverage.csv：21 类联合统计，包括零样本类别。
- audit/demo_items.json、demo_gaps.json：耳机、音箱、网络设备各 3 款，满足文档规定的离线演示条件。价格明确为历史父商品价格，日期未知；不能称为当前售价或指定子型号价格。新图按已确认子型号页面 MAIN 资产绑定并检查 HTTP，未做人眼视觉检查。
- audit/budget_cases.json：3 件真实商品的历史父商品价格产生 2→3→0，另附全目录合格 ID；只测试过滤，不宣称 B 的排序结果。
- audit/classification_review.json：分类抽查；category_changes.json 列出 50 件配件的逐项修正，不按标题偷偷修改。
- audit/external_checks.json：网页尝试及限制。新页面不能补证历史价格观测日期。

复验：安装 pyarrow，进入 code，运行 python -m data_pipeline.validate_supplement --catalog 原版本目录 --supplement 本补充目录。原版本目录下面应有 catalog/products.parquet 和 catalog/evidence.parquet，不需要 training。运行 python -m unittest tests.test_supplement 检查边界逻辑。
离线重生成：python -m data_pipeline.supplement --release 原版本目录 --out 新目录 --attempts 本包/audit/external_checks.json；生成器还核查原本地发布包的 checksums，如果接收方未带源发布文件，应使用独立验证器，不把缺失 ZIP 当成 Parquet 损坏。

后续仅需 B/C 接入签收。必须展示价格范围和历史性质，引用只用匹配子型号评论。不能宣称实时库存、价格日期已知或所有商品均已核验。整机与配件的源分类歧义列入审计，不作为已核验演示候选。

B 签收：分类版本、索引、候选过滤、证据范围、因子覆盖。C 签收：状态显示、父子引用、卡片及预算逻辑。当前均待签收。
''',encoding='utf-8')
    write_json(out/'supplement_manifest.json',dict(schema_version='1.0',supplement_id=sid,base_release_id=rid,base_catalog_manifest_sha256=sha(root/'catalog/manifest.json'),category_mapping_version=mapping['version'],created_at=datetime.now(timezone.utc).isoformat(),files=[dict(path=p.relative_to(out).as_posix(),sha256=sha(p),bytes=p.stat().st_size) for p in sorted(out.rglob('*')) if p.is_file()],validation_status='awaiting_independent_validation',unfinished=['B_and_C_receipts'],limitations=['Unknown price observation dates remain null','Price scope is parent_product, not live or child-specific','New image checks are source attribution, not visual inspection']))
    print(json.dumps(dict(output=str(out),seconds=elapsed,products=len(ps),selected_demo_ready=ready),indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--release',required=True);p.add_argument('--out',required=True);p.add_argument('--attempts',required=True)
    a=p.parse_args();generate(a.release,a.out,a.attempts)
