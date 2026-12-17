from pathlib import Path
import hashlib
import json
import runpy
import shutil
import sys
import tempfile

root = Path(__file__).resolve().parent
index = root / 'review_search/index/reviews.npy'
if not index.exists():
    parts = sorted(index.parent.glob('reviews.part-*'))
    if not parts:
        raise FileNotFoundError(index)
    with tempfile.NamedTemporaryFile(dir=index.parent, suffix='.tmp', delete=False) as output:
        pending = Path(output.name)
        for part in parts:
            with part.open('rb') as source:
                shutil.copyfileobj(source, output)
    try:
        pending.replace(index)
    finally:
        pending.unlink(missing_ok=True)
evidence = root / 'cloud_evidence'
manifest = json.loads((evidence / 'manifest.json').read_text(encoding='utf-8'))
paths = [root / path for path in manifest['paths']]
if not all(path.is_file() for path in paths):
    with tempfile.NamedTemporaryFile(dir=paths[0].parent, suffix='.tmp', delete=False) as output:
        pending = Path(output.name)
        for part in sorted(evidence.glob('part-*')):
            with part.open('rb') as source:
                shutil.copyfileobj(source, output)
    try:
        with pending.open('rb') as source:
            if hashlib.file_digest(source, 'sha256').hexdigest() != manifest['sha256']:
                raise ValueError('Bundled evidence checksum mismatch')
        pending.replace(paths[0])
    finally:
        pending.unlink(missing_ok=True)
    for path in paths[1:]:
        if not path.exists():
            try:
                path.hardlink_to(paths[0])
            except FileExistsError:
                pass

entry = root / 'interface/app.py'
sys.path.insert(0, str(entry.parent))
runpy.run_path(str(entry), run_name='__main__')
