"""Optional B plugin boundary: a factory receives the verified C catalog."""
import importlib
import importlib.util
import hashlib
import json
import os
import sys
from pathlib import Path
from ranking_adapter import MockRanker


def load_reviewed_backend(catalog, release_path):
    release_path = Path(release_path).resolve()
    release = json.loads((release_path / 'release.json').read_text(encoding='utf-8'))
    data_id = release['upstream_data_release_id']
    serving_id = release['release_id']
    if data_id != catalog['release_id'] or release['packages']['catalog']['sha256'] != catalog['manifest_sha256']:
        raise ValueError('Reviewed B package and C catalog differ')
    ranking_path = release_path.parents[1] / 'ranking' / '__init__.py'
    if not ranking_path.is_file():
        raise FileNotFoundError(ranking_path)
    package = '_reviewscout_reviewed_ranking_' + hashlib.sha256(str(ranking_path).encode()).hexdigest()[:12]
    module = sys.modules.get(package)
    if module is None:
        spec = importlib.util.spec_from_file_location(package, ranking_path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[package] = module
        spec.loader.exec_module(module)
    ranker = module.load_ranker(release_path)

    def rank(request, profile, config, *, limit):
        result = ranker(request, profile, config, limit=limit)
        if result['release_id'] != serving_id:
            raise ValueError('Unexpected B serving release')
        return dict(result, release_id=data_id, serving_release_id=serving_id, backend='external')

    rank.wireless_source = importlib.import_module(package + '.core').wireless_source
    rank.rating_items = frozenset(getattr(ranker, 'rating_items', ranker.factors))
    profiles = {key: {'kind': 'demo', 'profile_id': key} for key in ranker.profiles}
    return rank, profiles, f'External B · {serving_id}'


def load_backend(catalog):
    target=os.getenv('B_RANKER_FACTORY')
    if not target:
        reviewed = os.getenv('APP_B_RELEASE')
        if reviewed:
            return load_reviewed_backend(catalog, reviewed)
        return MockRanker(catalog), {}, 'Mock B'
    module,name=target.split(':',1)
    manifest=json.loads(Path(os.environ['B_SERVING_MANIFEST']).read_text())
    if manifest['data_release_id']!=catalog['release_id']:
        raise ValueError('Serving and catalog versions differ')
    backend=getattr(importlib.import_module(module),name)(catalog)
    if not callable(backend):
        raise ValueError('B factory did not return a callable')
    profiles=manifest.get('demo_profiles',{})
    return backend,profiles,'External B'


def session_profile(ratings):
    if not ratings:
        return {'kind':'anonymous'}
    if any(type(v) is not int or not 1<=v<=5 for v in ratings.values()):
        raise ValueError('Ratings must be integer stars from 1 to 5')
    return {'kind':'session','ratings':[{'item_id':k,'rating':v} for k,v in sorted(ratings.items())]}
