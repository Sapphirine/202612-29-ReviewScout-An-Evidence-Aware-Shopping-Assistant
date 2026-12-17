"""C receives catalog + portable serving + source, no training or private model."""
import argparse,shutil,zipfile
from pathlib import Path
from ranking.io import read_json,sha,write_json

def package(release,out):
    release=Path(release);out=Path(out)
    if out.exists():raise FileExistsError(out)
    stage=out.parent/(out.stem+'_contents')
    if stage.exists():raise FileExistsError(stage)
    stage.mkdir(parents=True)
    for sub in ['catalog','serving']:shutil.copytree(release/sub,stage/'release'/sub)
    if (release/'supplement').exists():shutil.copytree(release/'supplement',stage/'release/supplement')
    shutil.copy2(release/'release.json',stage/'release/release.json')
    (stage/'ranking').mkdir()
    for p in Path('ranking').glob('*.py'):shutil.copy2(p,stage/'ranking'/p.name)
    (stage/'tools').mkdir();shutil.copy2('tools/check_serving.py',stage/'tools/check_serving.py')
    shutil.copy2('requirements-serving.txt',stage/'requirements-serving.txt')
    (stage/'docs').mkdir()
    for name in ['DATA_CONTRACT.md','B_RUNBOOK.md','C_INTEGRATION.md']:shutil.copy2(Path('docs')/name,stage/'docs'/name)
    m=read_json(release/'serving/manifest.json');archive=Path(m['source_archive'])
    (stage/'source_versions').mkdir();shutil.copy2(archive,stage/'source_versions'/archive.name)
    n=len(read_json(release/'serving/sentinel.json'))
    (stage/'README.md').write_text(f'''# C 线 Electronics 接入包

对应 B 发布 {read_json(release/'release.json')['release_id']}。含目录、核验补充包、服务因子、倒排索引和源码，没有 training 或 model_private；尚未取得 C 机签收。

安装 requirements-serving.txt，然后运行：

```bash
python -m tools.check_serving --release release --out C_local_receipt.json
```

应用使用 from ranking import load_ranker，再调用 load_ranker("release")。本版 21 个允许品类值、19 个实际有商品；按 docs/C_INTEGRATION.md 更新选项和约束处理。请回传 release、{n} 条哨兵通过数及错误；B 机验证不代替 C 签收。

价格必须标注 Historical parent-product price; date unknown，不代表实时库存或展示子型号售价。父子引用和核验状态见 release/supplement；一致的图片来源资产不等于人工视觉核验。insufficient 或 neutral 不能写成有支持的正向型号判断。不要用本包覆盖已完成的 agent/ 或 app.py。
''',encoding='utf-8')
    with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
        for p in sorted(stage.rglob('*')):
            if p.is_file():z.write(p,p.relative_to(stage))
    write_json(out.with_suffix('.sha256.json'),dict(file=out.name,bytes=out.stat().st_size,sha256=sha(out),excluded=['training','model_private'],release_id=read_json(release/'release.json')['release_id']))
    return stage
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--release',required=True);p.add_argument('--out',required=True);a=p.parse_args();print(package(a.release,a.out))
