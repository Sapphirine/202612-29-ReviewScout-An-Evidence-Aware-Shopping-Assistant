"""Optional B plugin boundary: a factory receives the verified C catalog."""
import importlib
import importlib.util
import json
import os
import sys
from copy import copy
from pathlib import Path
from ranking_adapter import MockRanker
from model_filter import matches_model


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
    package = '_reviewscout_reviewed_ranking'
    spec = importlib.util.spec_from_file_location(package, ranking_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[package] = module
    spec.loader.exec_module(module)
    ranker = module.load_ranker(release_path)

    def rank(request, profile, config, *, limit):
        active = ranker
        allowed = request.get('_eligible_ids')
        if request.get('required_model') or allowed is not None:
            active = copy(ranker)
            active.products = {i:p for i,p in ranker.products.items()
                               if (allowed is None or i in allowed) and matches_model(p, request.get('required_model'))}
        result = active(request, profile, config, limit=limit)
        if result['release_id'] != serving_id:
            raise ValueError('Unexpected B serving release')
        return dict(result, release_id=data_id, serving_release_id=serving_id, backend='external')

    rank.ranker = ranker
    rank.wireless_source = module.core.wireless_source
    rank.rating_items = frozenset(ranker.factors)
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


def load_demo_backend(catalog):
    root = Path(__file__).resolve().parents[1]
    release = root / 'collaborative/artifacts/b-reviewed-20261210-v1'
    lexical, profiles, _ = load_reviewed_backend(catalog, release)
    experiment_path = str(root / 'review_search')
    if experiment_path not in sys.path:
        sys.path.insert(0, experiment_path)
    from exact_rank import ExactExperiment, HERE, serving_factory
    experimental = serving_factory(catalog, experiment=ExactExperiment(HERE / 'index', previous=lexical.ranker))

    def rank(request, profile, config, *, limit):
        backend = experimental if config in ('itemknn', 'review_semantic') else lexical
        from rank_explanation import rank_with_trace
        return rank_with_trace(backend, catalog, request, profile, config, limit)

    rank.wireless_source = lexical.wireless_source
    rank.rating_items = lexical.rating_items
    rank.knn_rating_items = experimental.rating_items
    return rank, profiles, 'Reviewed ranking service'


def session_profile(ratings):
    if not ratings:
        return {'kind':'anonymous'}
    if any(type(v) is not int or not 1<=v<=5 for v in ratings.values()):
        raise ValueError('Ratings must be integer stars from 1 to 5')
    return {'kind':'session','ratings':[{'item_id':k,'rating':v} for k,v in sorted(ratings.items())]}
