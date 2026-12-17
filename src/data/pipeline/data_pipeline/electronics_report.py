"""Compare released artifacts and document the approved category expansion."""
import argparse
import json
from pathlib import Path
from collections import Counter
from .build import sha,write_json

def report(root,previous):
    import pyarrow.parquet as pq
    root,previous=Path(root),Path(previous)
    summary=json.loads((root/'audit/summary.json').read_text(encoding='utf-8'))
    checks={}
    for package,names in [('catalog',['products','evidence']),('training',['ratings','mapping'])]:
        for name in names:
            a,b=root/package/(name+'.parquet'),previous/package/(name+'.parquet')
            checks[name+'_schema_unchanged']=pq.read_schema(a).equals(pq.read_schema(b))
            if package=='training':checks[name+'_bytes_unchanged']=sha(a)==sha(b)
    checks['split_bytes_unchanged']=sha(root/'training/split.json')==sha(previous/'training/split.json')
    assert all(checks.values()),checks
    write_json(root/'audit/interface_check.json',checks)
    products=pq.read_table(root/'catalog/products.parquet').to_pylist()
    evidence=pq.read_table(root/'catalog/evidence.parquet',columns=['item_id','review_id']).to_pylist()
    supported={r['item_id'] for r in evidence}
    dist=[]
    for cat,n in sorted(Counter(p['category'] for p in products).items()):
        rows=[p for p in products if p['category']==cat]
        dist.append(dict(category=cat,products=n,with_evidence=sum(p['item_id'] in supported for p in rows),missing_price=sum(p['price_usd'] is None for p in rows)))
    write_json(root/'audit/category_distribution.json',dist)
    table='\n'.join(f"| {r['category']} | {r['products']} | {r['with_evidence']} | {r['missing_price']} |" for r in dist)
    text=f'''# Electronics 数据工程与质量审计

版本：{root.name}。A 线发布包，本地验证通过不等于 B/C 已签收。

## 范围与规模

覆盖 Electronics 源文件的全部品类范围，包含配件；使用有界前缀数据，不是完整 Electronics 数据集，也不保证每个细分类都有样本。
扫描商品 {summary['raw_metadata_rows']:,} 行、评论 {summary['raw_review_rows']:,} 行；输出 {len(products):,} 件商品，其中 {len(supported):,} 件有评论证据，共 {summary['counts']['evidence']:,} 段证据。评分 {summary['counts']['ratings']:,} 条。

| category | 商品数 | 有评论证据 | 缺价格 |
|---|---:|---:|---:|
{table}

## 接口和接入

这是团队同意的 category 允许值扩展，完整取值与精确源标签见 catalog/category_mapping.json；最深层匹配优先，未映射归 other_electronics。不使用标题猜分类。逐商品原始分类和理由见 audit/product_audit.json。
四张 Parquet 表字段及类型不变。ratings、mapping、split 与上一版逐字节相同，验证见 interface_check.json。B 需要重建商品和评论索引，检查新增目录商品是否已有因子；不能把训练池不变解释为每个新增商品都具有因子。C 需要扩展 category 处理。
attributes 保持证据支持的布尔结构，当前仅 keyboard 的 number_pad 有提取规则，其他属性未知时为空。容量、尺寸等数值规格仅保留原文本，不能声称已支持结构化硬过滤。

## 质量边界

本版确认 11 件具体型号，其中 3 件沿用先前视觉核验，8 件为子型号页面身份和 MAIN 资产归属核验；它们的图片 HTTP 检查均通过，不能把资产归属检查说成人工视觉检查。其他商品仍按各自状态处理。全部实际检查数见 summary.json 与补充状态。
已确认型号只使用对应子 ASIN 的证据。其他商品是父商品聚合证据，须参考 variant_asin，不能作型号专属断言。
历史价格非实时价格，缺价为 null。缺评论不补造。B 做历史评测时必须按时间过滤证据，拟合 ALS 必须执行 split 的训练窗口和冷用户排除。
本包不包含 B/C 实现或全组演示结果。评测回执、因子覆盖与盲评仍待组员回传。
'''
    (root/'audit/质量审计结果.md').write_text(text,encoding='utf-8')
    print(json.dumps(dict(summary=summary,compatibility=checks),ensure_ascii=False,indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--release',required=True);p.add_argument('--previous',required=True)
    a=p.parse_args();report(a.release,a.previous)
