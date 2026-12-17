"""A-side quality audit, denominators and controlled coverage comparison."""
import argparse
from collections import Counter
import json
from pathlib import Path
from .build import read_jsonl,write_json,sha
from .transform import normalize_rating,review_key

def coverage_in_source(path,products):
    seen=set();parents=set();display=set();reviews=0;valid=0;raw=0
    for r in read_jsonl(path):
        raw+=1;n=normalize_rating(r)
        if not n:continue
        valid+=1;rid=review_key(r)
        if rid in seen:continue
        seen.add(rid)
        if n['item_id'] in products:
            parents.add(n['item_id'])
            child=products[n['item_id']]['detail_asin']
            if not child or r.get('asin')==child:
                if isinstance(r.get('text'),str) and r['text'].strip():display.add(n['item_id']);reviews+=1
    return dict(raw_review_rows=raw,valid_review_rows=valid,parent_matched_items=len(parents),display_eligible_items_with_text=len(display),display_eligible_reviews=reviews,catalog_denominator=len(products))

def report(config,release,previous_reviews,previous_release):
    import pyarrow.parquet as pq
    cfg_path=Path(config);cfg=json.loads(cfg_path.read_text());root=Path(release)
    ps={r['item_id']:r for r in pq.read_table(root/'catalog/products.parquet').to_pylist()}
    es=pq.read_table(root/'catalog/evidence.parquet').to_pylist()
    quality={r['item_id']:r for r in json.loads((cfg_path.parent/cfg['quality_audit']).read_text(encoding='utf-8'))}
    resolution=json.loads((cfg_path.parent/cfg['model_resolution']).read_text(encoding='utf-8'))
    records=[];rejects={r['item_id']:r for r in resolution['rejected_link_candidates']}
    for pid,p in sorted(ps.items()):
        raw=quality[pid];binding=resolution['verified_variants'].get(pid)
        state='confirmed_from_source_and_product_page' if binding else 'mismatch_hide_link' if pid in rejects else 'unknown_hide_link'
        reason=binding['basis'] if binding else rejects[pid]['reason'] if pid in rejects else 'No observed review child ASIN in bounded slice' if not raw['review_variants'] else 'Child ASIN(s) exist, but no sufficient matching model/color/bundle corroboration'
        records.append(dict(item_id=pid,category=p['category'],historical_price=p['price_usd'],metadata_model=raw['model'],metadata_color=raw['color'],detail_asin=p['detail_asin'],product_url=p['product_url'],model_link_status=state,decision_basis=reason,source_url=binding['source_url'] if binding else rejects.get(pid,{}).get('source_url'),image_url=p['image_url'],image_http_status=raw['image_check']['status'],image_visual_status=binding['image_status'] if binding else 'not_visually_confirmed',raw_review_variants=raw['review_variants'],published_review_count=len({e['review_id'] for e in es if e['item_id']==pid}),metadata_issues=raw['issues']))
    write_json(root/'audit/final_catalog_audit.json',records)
    new_source=(cfg_path.parent/cfg['reviews']).resolve()
    comparison=dict(current_release=root.name,previous_release=Path(previous_release).name,previous_published_summary=json.loads((Path(previous_release)/'audit/summary.json').read_text()),same_current_catalog_old_reviews=coverage_in_source(previous_reviews,ps),same_current_catalog_new_reviews=coverage_in_source(new_source,ps),policy='Same current catalog and exact-child policy on both raw review slices; isolates review scan expansion from classifier changes.')
    write_json(root/'audit/coverage_comparison.json',comparison)
    # Contract comparison is structural, not just a schema_version string.
    schema_checks={}
    for folder,names in [('catalog',['products','evidence']),('training',['ratings','mapping'])]:
        for name in names:
            old=pq.read_schema(Path(previous_release)/folder/(name+'.parquet'))
            new=pq.read_schema(root/folder/(name+'.parquet'))
            schema_checks[name]=old.equals(new,check_metadata=False)
    assert all(schema_checks.values()),'Output table contract changed'
    oldsplit=json.loads((Path(previous_release)/'training/split.json').read_text());newsplit=json.loads((root/'training/split.json').read_text())
    assert oldsplit['train_end_ms_exclusive']==newsplit['train_end_ms_exclusive'] and oldsplit['valid_end_ms_exclusive']==newsplit['valid_end_ms_exclusive']
    write_json(root/'audit/interface_check.json',dict(table_schemas_identical=schema_checks,time_boundaries_unchanged=True,shared_contracts_modified=False))
    summary=json.loads((root/'audit/summary.json').read_text())
    proof_count=sum(r['model_link_status']=='confirmed_from_source_and_product_page' for r in records)
    txt=f'''# 数据质量审计结果

发布版本：{root.name}。仅覆盖 A 线；尚未获得 B/C 接收回执。

## 处理规模与覆盖

- 扫描商品 {summary['raw_metadata_rows']:,} 行，评论 {summary['raw_review_rows']:,} 行。
- 目录 {len(ps)} 件：{summary['categories']}；证据 {summary['counts']['evidence']:,} 段，评分 {summary['counts']['ratings']:,} 条。
- 旧发布目录有评论商品 {comparison['previous_published_summary']['catalog_items_with_evidence']} / {comparison['previous_published_summary']['counts']['products']}；新版 {summary['catalog_items_with_evidence']} / {len(ps)}。分类规则也有修正，不能把全部差异归因于扩量。
- 固定新版目录后，旧评论切片可支持 {comparison['same_current_catalog_old_reviews']['display_eligible_items_with_text']} 件，新评论切片可支持 {comparison['same_current_catalog_new_reviews']['display_eligible_items_with_text']} 件。详见 coverage_comparison.json。

## 型号、图片与链接

全目录记录了源型号、颜色、评论子 ASIN、价格缺失及元数据冲突。主图 HTTP 图片响应通过 {summary['reachable_image_urls']} / {len(ps)}；这不等于逐件视觉型号核验。

{proof_count} 件已核对具体型号、颜色/套装、原始评论子 ASIN及浏览器展示的主图，可填写 detail_asin/product_url。其余 {len(ps)-proof_count} 件保持链接为空；final_catalog_audit.json 区分缺少子 ASIN、证据不足和已发现冲突。未核验不代表死链，也不能报告为已通过。

- Verbatim 99201：键盘本体与键鼠套装混在同一父商品；只采用已确认的单键盘型号及对应评论。
- ERGOGUYS CD-1038：核对黄色按键、黑色字符和同名型号链接。
- JBL Tune 130NC：核对黑色 JBLT130NCTWSBAM 型号及其子 ASIN。
- SoundPEATS Q30：页面为 HD+，历史记录为 HD，规格不同，隐藏链接。
- Tempo 30 / EDJO：遇到颜色不一致的候选链接，不将其与历史展示记录拼接。

网页核验可包含搜索工具缓存；保留历史价格，不声称实时在售。图片仅访问原始 URL，没有重新上传或改写。

## 清洗修正及风险处理

排除误标分类里的轴体、线材、PCB 泡棉、脚踏控制器、替换键盘等；允许真正耳机自带充电盒，避免误删。商品文本不再纳入全时期 Best Sellers Rank / Customer Reviews 等聚合信息；发现规格冲突保留审计记录，不据此生成肯定属性。

已确认具体展示型号的商品，其他子型号的评论不进入其证据表（本次排除 {summary['excluded_other_variant_reviews']} 条）。未确认型号的商品保留 variant_asin，B/C 必须避免将其作为型号专属体验证据；父商品 ALS 只能视作系列信号。

## 验证与边界

四张表与上一版字段、类型完全一致，时间切点保持不变。引用字符区间、外键、冷用户隔离、稳定映射、来源校验和原始数据重放均单独验证。

这仍是有界前缀，不是全量或随机样本；训练评分池比展示目录宽。缺价保留为空；缺证据不伪造。ALS 因子覆盖由 B 回传，盲评标签等待正式材料。核验工作的结果包含“无法确认”，不将未知数计入通过数。
'''
    (root/'audit/质量审计结果.md').write_text(txt,encoding='utf-8')
    print(json.dumps(dict(release=root.name,models_confirmed=proof_count,images_reachable=summary['reachable_image_urls'],schema_checks=schema_checks,coverage_old_fixed_catalog=comparison['same_current_catalog_old_reviews'],coverage_new_fixed_catalog=comparison['same_current_catalog_new_reviews']),indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--config',required=True);p.add_argument('--release',required=True);p.add_argument('--previous-reviews',required=True);p.add_argument('--previous-release',required=True)
    a=p.parse_args();report(a.config,a.release,a.previous_reviews,a.previous_release)
