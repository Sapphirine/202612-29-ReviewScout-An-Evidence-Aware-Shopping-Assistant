"""Install only against the exact supplied C backup. Preserve modified teammates' code."""
import argparse
from pathlib import Path
import shutil
from ranking.io import read_json,sha


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--c-dir',required=True);args=parser.parse_args()
    target=Path(args.c_dir).resolve();patch=Path(__file__).parents[1]/'interface_patch'
    expected=read_json(patch/'base_sha256.json')
    changed=[name for name,value in expected.items() if not (target/name).is_file() or sha(target/name)!=value]
    if changed:raise SystemExit('C files differ from supplied baseline; merge interface_patch changes manually: '+', '.join(changed))
    backup=target/'before_b_hybrid_patch'
    if backup.exists():raise SystemExit('Existing backup found; do not apply twice')
    backup.mkdir()
    for name in expected:
        shutil.copy2(target/name,backup/name);shutil.copy2(patch/name,target/name)
    print('PATCH_APPLIED',target)
