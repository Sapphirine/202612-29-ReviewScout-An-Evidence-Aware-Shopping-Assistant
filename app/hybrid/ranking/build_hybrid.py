"""Build from the reviewed B release: train-only graph and metadata-only semantic index."""
import argparse
from collections import defaultdict
from pathlib import Path
import json
import shutil
import time
import numpy as np
import scipy.sparse as sp
import pyarrow.parquet as pq
from .io import read_json, write_json, sha, manifest, verify_package, normalize_products
from .neural import LocalNeuralModels, product_document


def build(source, destination):
    start = time.perf_counter()
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if destination.exists():
        raise FileExistsError('Use a new immutable release directory')
    for name in ('catalog', 'training', 'serving'):
        verify_package(source / name)
    destination.mkdir(parents=True)
    for sub in ('catalog', 'supplement'):
        shutil.copytree(source / sub, destination / sub)
    serving = destination / 'serving'
    serving.mkdir()
    for name in ('text_index.json', 'review_index.json', 'category_options.json', 'taxonomy.json'):
        shutil.copy2(source / 'serving' / name, serving / name)
    products = normalize_products(pq.read_table(source / 'catalog/products.parquet').to_pylist())
    split = read_json(source / 'training/split.json')
    cold = set(split['cold_user_ids'])
    mapping = pq.read_table(source / 'training/mapping.parquet').to_pylist()
    users = {r['external_id']: r['int_id'] for r in mapping if r['kind'] == 'user'}
    items = {r['external_id']: r['int_id'] for r in mapping if r['kind'] == 'item'}
    reverse_items = {v: k for k, v in items.items()}
    catalog = {p['item_id'] for p in products}
    targets = sorted(catalog & items.keys())
    old_profiles = read_json(source / 'serving/demo_profiles.json')
    profile_users = {v['user_id']: k for k, v in old_profiles.items()}
    demo_ratings = defaultdict(list)
    xr, xc = [], []
    max_timestamp, train_rows = -1, 0
    for batch in pq.ParquetFile(source / 'training/ratings.parquet').iter_batches(batch_size=50000):
        for row in batch.to_pylist():
            if row['user_id'] in cold or row['timestamp_ms'] >= split['train_end_ms_exclusive']:
                continue
            train_rows += 1
            max_timestamp = max(max_timestamp, row['timestamp_ms'])
            if row['user_id'] in profile_users:
                demo_ratings[profile_users[row['user_id']]].append(dict(item_id=row['item_id'], rating=row['rating']))
            if row['rating'] >= 4:
                xr.append(users[row['user_id']])
                xc.append(items[row['item_id']])
    x = sp.csr_matrix((np.ones(len(xr), dtype=np.float32), (xr, xc)),
                      shape=(max(users.values()) + 1, max(items.values()) + 1))
    freq = np.asarray(x.sum(axis=0)).ravel()
    co = (x[:, [items[i] for i in targets]].T @ x).tocsr()
    inverse = defaultdict(list)
    for j, target in enumerate(targets):
        left, right = co.indptr[j:j+2]
        columns, counts = co.indices[left:right], co.data[left:right]
        keep = columns != items[target]
        columns, counts = columns[keep], counts[keep]
        weights = counts / np.sqrt(np.maximum(1, freq[items[target]]) * np.maximum(1, freq[columns])) * counts / (counts + 20.)
        # Stable seed ID breaks tied similarities; only train-derived positive edges.
        selected = sorted(range(len(columns)), key=lambda n: (-float(weights[n]), reverse_items[int(columns[n])]))[:50]
        for n in selected:
            inverse[reverse_items[int(columns[n])]].append([target, float(weights[n])])
    graph = dict(format='itemknn-cosine-shrink-v1', top_k=50, shrink=20,
                 positive_rating_threshold=4, neighbors_by_seed={k: v for k, v in sorted(inverse.items())})
    write_json(serving / 'itemknn.json', graph)
    profiles = {k: dict(ratings=v, provenance='real pre-cutoff training history; not a new user',
                        rated_items=[r['item_id'] for r in v]) for k, v in demo_ratings.items()}
    write_json(serving / 'demo_profiles.json', profiles)
    config = read_json(source / 'serving/config.json')
    config.update(release_id=destination.name, ranker_type='hybrid-itemknn-semantic-rerank-v1',
                  retrieval_top_k=80, cpu_threads=2, personalization_logit_margin=2.,
                  semantic_model='sentence-transformers/all-MiniLM-L6-v2',
                  reranker_model='cross-encoder/ms-marco-MiniLM-L6-v2',
                  scenario_policy='soft_relevance_only',
                  pretrained_no_finetuning=True, test_used_for_tuning=False)
    for key in ('rank', 'iterations', 'reg_param', 'feedback_weights', 'weights'):
        config.pop(key, None)
    write_json(serving / 'config.json', config)
    keys = sorted(catalog)
    write_json(serving / 'embedding_keys.json', keys)
    model_root = destination.parents[1] / 'models'
    models = LocalNeuralModels(model_root)
    by_id = {p['item_id']: p for p in products}
    vectors = []
    for left in range(0, len(keys), 256):
        batch_keys = keys[left:left+256]
        vectors.append(models.encode([product_document(by_id[i]) for i in batch_keys]))
        print('ENCODED', min(left+256, len(keys)), '/', len(keys), flush=True)
    np.save(serving / 'embeddings.npy', np.concatenate(vectors))
    release = read_json(source / 'release.json')
    release.update(release_id=destination.name, upstream_b_release_id=release['release_id'],
                   algorithm='Item-KNN + semantic retrieval + Cross-Encoder reranking')
    parents = [release['catalog_package_id'], release['training_package_id'], config['supplement_id']]
    sm = manifest(serving, destination.name+'-serving', parents, config, False)
    release['serving_package_id'] = sm['package_id']
    release['packages']['serving'] = dict(package_id=sm['package_id'], manifest='serving/manifest.json', sha256=sha(serving/'manifest.json'))
    # Training is an external upstream dependency, not a C runtime artifact.
    release['training_delivery'] = 'external upstream; not required for serving'
    write_json(destination / 'release.json', release)
    summary = dict(release_id=destination.name, train_rows=train_rows, positive_rows=len(xr),
                   sparse_positive_entries=x.nnz, train_max_timestamp_ms=max_timestamp,
                   train_end_ms_exclusive=split['train_end_ms_exclusive'],
                   cold_users_excluded=len(cold), catalog_items=len(keys),
                   collaborative_target_items=len(targets), seed_items=len(inverse),
                   catalog_rating_items=len(catalog & inverse.keys()),
                   neighbor_edges=sum(map(len, inverse.values())), demo_profiles=len(profiles),
                   embeddings_shape=[len(keys), 384], seconds=round(time.perf_counter()-start, 3),
                   source_catalog_manifest_sha256=sha(source/'catalog/manifest.json'),
                   source_training_manifest_sha256=sha(source/'training/manifest.json'),
                   source_ratings_sha256=sha(source/'training/ratings.parquet'),
                   models=read_json(model_root/'models.json'),
                   historical_price_not_live=True, human_relevance_evaluation=False)
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--receipt', required=True)
    args = parser.parse_args()
    result = build(args.source, args.out)
    write_json(args.receipt, result)
    print(json.dumps(result, indent=2))
