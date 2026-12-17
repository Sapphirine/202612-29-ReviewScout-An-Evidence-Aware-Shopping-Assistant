"""Package A outputs locally; does not transmit files or alter a release."""
import argparse
import json
import shutil
import zipfile
from pathlib import Path
from .build import sha,write_json
from .verify import verify

def package(release,out):
    root=Path(release);out=Path(out)
    validation=verify(root)
    if out.exists():raise FileExistsError('Use new output folder')
    out.mkdir(parents=True)
    for name in ['catalog','training']:
        with zipfile.ZipFile(out/(name+'.zip'),'w',zipfile.ZIP_DEFLATED) as z:
            z.write(root/'release.json',root.name+'/release.json')
            for f in sorted((root/name).rglob('*')):
                if f.is_file() and not f.name.startswith('.'):
                    z.write(f,root.name+'/'+f.relative_to(root).as_posix())
    project=Path(__file__).resolve().parents[1]
    doc='ELECTRONICS_IMPLEMENTATION.md' if (root/'catalog/category_mapping.json').exists() else 'A_IMPLEMENTATION.md'
    with zipfile.ZipFile(out/'pipeline.zip','w',zipfile.ZIP_DEFLATED) as z:
        for folder in ['data_pipeline','configs']:
            for f in sorted((project/folder).glob('*')):
                if f.is_file():z.write(f,f.relative_to(project).as_posix())
        for name in [doc,'requirements-pipeline.txt','run_build.ps1','tests/test_pipeline.py','tests/test_taxonomy.py','tests/test_supplement.py']:
            z.write(project/name,name)
        z.writestr('tests/__init__.py','')
    shutil.copytree(root/'audit',out/'audit')
    shutil.copy2(project/doc,out/'说明.md')
    summary=json.loads((root/'audit/summary.json').read_text(encoding='utf-8'))
    readme=f'''# 数据工程与质量审计

版本：{root.name}。已完成本地校验，尚未获得 B/C 读取签收。

- catalog.zip：给 B 和 C，含商品、评论证据、来源和 manifest。
- training.zip：只给 B，含评分、训练映射、时间切分及冷用户名单。
- pipeline.zip：A 线源代码、测试、运行配置与说明。不含 B/C 实现。
- audit/：覆盖表、验证、原始数据重放结果及运行记录。
- 说明.md：运行方法、字段解释和当前限制。

解压数据包到同一父目录即可形成版本目录；两份 release.json 内容相同。
不得只把 ratings 全表交给 ALS 拟合，必须执行 split.json 的训练时间过滤并排除 cold_user_ids。
当前 {summary['counts']['products']} 件商品中，{summary['catalog_items_with_evidence']} 件关联到评论，证据共 {summary['counts']['evidence']} 段。已确认具体型号链接 {summary['verified_display_models']} 件，其余链接保留为空。主图可访问性与型号确认是两项独立检查。
详细核验结论以 audit/质量审计结果.md 为准；catalog_quality.json 是旧目录的自动检查记录，不代表新增商品均已核验。
如 catalog 内含 category_mapping.json，B/C 必须按其扩展 category 允许值，不能继续只允许 earbuds/keyboard。品类扩展已获团队同意。
四张表字段和类型、时间切点均与上一版一致；内容扩量、分类修正以及已确认型号的评论过滤会改变行数。请使用本版成套文件，不要混用旧 mapping 或旧数据。
尚无 serving 包。C 仅核对 catalog，不要求接收 training 的文件。
audit/data_pipeline_source.zip 的 SHA-256 是数据 manifest.commit 中记录的构建源码版本；pipeline.zip 另附构建后补充的独立复现和打包工具。
'''
    (out/'先读我.md').write_text(readme,encoding='utf-8')
    write_json(out/'validation.json',validation)
    hashes={f.relative_to(out).as_posix():sha(f) for f in sorted(out.rglob('*')) if f.is_file()}
    write_json(out/'checksums.json',hashes)
    for zpath in out.glob('*.zip'):
        with zipfile.ZipFile(zpath) as z:assert z.testzip() is None
    print(json.dumps({'folder':str(out),'files':len(hashes),'status':'validated_local_packages'},indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--release',required=True);p.add_argument('--out',required=True)
    a=p.parse_args();package(a.release,a.out)
