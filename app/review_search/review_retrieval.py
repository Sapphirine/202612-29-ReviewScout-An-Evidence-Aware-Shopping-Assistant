"""Offline B3 ranker. Reuses the verified B2 catalog, indexes and encoder."""
from collections import defaultdict
from pathlib import Path
import json
import sys

import numpy as np
from local_model import MiniLM

HERE = Path(__file__).resolve().parent
B2 = HERE.parent / 'hybrid'
RELEASE = B2 / 'artifacts' / 'b-hybrid-20261210-v1'
ALS = HERE.parent / 'collaborative' / 'artifacts' / 'b-reviewed-20261210-v1'
sys.path.insert(0, str(B2))

from ranking import load_ranker
from ranking.core import checks, fold_in, evidence_tags
from ranking.hybrid import order
from ranking.io import sha
from ranking.supplement import evidence_scope

MODES = ('lexical', 'product_semantic', 'review_semantic', 'als', 'itemknn', 'b2_full')


class ReviewIndex:
    def __init__(self, rank, root):
        self.rank = rank
        self.root = root
        self.keys = sorted(
            eid for eid, e in rank.evidence.items()
            if e['quote'].strip() and evidence_scope(
                rank.products[e['item_id']], e)['allowed_claim_scope'] != 'none'
        )
        self.items = [rank.evidence[eid]['item_id'] for eid in self.keys]
        self.review_ids = [rank.evidence[eid]['review_id'] for eid in self.keys]

    def lineage(self):
        return {
            'release': sha(RELEASE / 'release.json'),
            'evidence': sha(RELEASE / 'catalog/evidence.parquet'),
            'model_manifest': sha(B2 / 'models/manifest.json'),
            'index_code': sha(Path(__file__)), 'encoder_code': sha(HERE / 'local_model.py'),
            'shape': [len(self.keys), 384],
        }

    def build(self):
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / 'reviews.tmp.npy'
        matrix = np.lib.format.open_memmap(
            path, mode='w+', dtype=np.float32, shape=(len(self.keys), 384))
        for start in range(0, len(self.keys), 256):
            keys = self.keys[start:start + 256]
            matrix[start:start + len(keys)] = self.rank.models.encode(
                [self.rank.evidence[eid]['quote'] for eid in keys])
            if start % 2048 == 0:
                print(f'Encoded {start + len(keys)}/{len(self.keys)} excerpts', flush=True)
        matrix.flush()
        del matrix
        path.replace(self.root / 'reviews.npy')
        manifest = dict(self.lineage(), vectors=sha(self.root / 'reviews.npy'))
        pending = self.root / 'manifest.tmp.json'
        pending.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
        pending.replace(self.root / 'manifest.json')

    def load(self):
        path = self.root / 'reviews.npy'
        manifest = json.loads((self.root / 'manifest.json').read_text(encoding='utf-8'))
        if manifest != dict(self.lineage(), vectors=sha(path)):
            raise ValueError('review index lineage mismatch')
        self.matrix = np.load(path, mmap_mode='r')
        if self.matrix.shape != (len(self.keys), 384) or self.matrix.dtype != np.float32:
            raise ValueError('invalid review index dimensions')

    def search(self, vector, eligible):
        rows = np.fromiter((j for j, item in enumerate(self.items) if item in eligible), dtype=int)
        scores = self.matrix[rows] @ vector
        if not np.all(np.isfinite(scores)):
            raise ValueError('invalid review similarity scores')
        documents = defaultdict(list)
        used = defaultdict(set)
        best = {}
        for position in np.argsort(-scores, kind='stable'):
            row = rows[position]
            item, review = self.items[row], self.review_ids[row]
            if review in used[item] or len(documents[item]) >= 3:
                continue
            used[item].add(review)
            documents[item].append(self.keys[row])
            best.setdefault(item, float(scores[position]))
        return best, documents


class Experiment:
    def __init__(self, index_root, build=False, previous=None):
        indexes = {}
        if previous is not None:
            for key in ('text', 'review'):
                name = f'{key}_index.json'
                if sha(RELEASE / 'serving' / name) == sha(ALS / 'serving' / name):
                    indexes[key + '_index'] = getattr(previous, key)
        self.base = load_ranker(RELEASE, shared_indexes=indexes)
        self.base.models = MiniLM(B2 / 'models', self.base.config.get('cpu_threads', 2))
        if previous is None:
            previous = load_ranker(ALS)
        if previous.products != self.base.products:
            raise ValueError('ALS and Item-KNN must use the same catalog')
        self.factors = previous.factors
        self.reg = previous.config.get('reg_param', .1)
        self.index = ReviewIndex(self.base, index_root)
        if build:
            self.index.build()
        self.index_error = None
        try:
            self.index.load()
        except (OSError, ValueError) as exc:
            self.index_error = type(exc).__name__

    def rank(self, query, profile, mode, limit=20):
        if mode not in MODES:
            raise ValueError('unknown experiment mode')
        b = self.base
        likes, seen, _ = b.feedback(profile)
        eligible = {
            i for i, p in b.products.items()
            if i not in seen and all(v == 'satisfied' for v in checks(p, query).values())
        }
        if mode == 'b2_full':
            result = b(query, profile, 'full', limit=limit)
            return dict(result, active=result['personalization_active'],
                        degraded=result['degraded_components'])
        text = ' '.join([str(query.get('category') or '').replace('_', ' '),
                         query.get('scenario', ''), *query.get('preferences', []),
                         *(c['field'].replace('_', ' ') for c in query.get('must', []) if c['value'])]).strip()
        top = b.config.get('retrieval_top_k', 80)
        popularity = b.config.get('popularity', {})
        lexical = {i: score for i, score in b.text.scores(text).items() if i in eligible}
        reviews, documents = defaultdict(float), defaultdict(list)
        used = defaultdict(set)
        review_scores = b.review.scores(text)
        for eid in order(review_scores):
            e = b.evidence[eid]
            i, review = e['item_id'], e['review_id']
            if i not in eligible or review in used[i] or len(documents[i]) >= 3:
                continue
            if evidence_scope(b.products[i], e)['allowed_claim_scope'] == 'none':
                continue
            used[i].add(review)
            documents[i].append(eid)
            reviews[i] += review_scores[eid]
        scores = {'text': lexical, 'review': reviews}
        degraded = []
        semantic_documents = {}
        if mode in ('review_semantic', 'product_semantic') and eligible:
            try:
                if mode == 'review_semantic' and self.index_error:
                    raise ValueError(self.index_error)
                vector = b.models.encode([text])[0]
                if mode == 'review_semantic':
                    scores[mode], semantic_documents = self.index.search(vector, eligible)
                else:
                    items = sorted(eligible)
                    rows = [b.embedding_row[i] for i in items]
                    scores[mode] = dict(zip(items, map(float, b.embeddings[rows] @ vector)))
            except (OSError, ValueError, RuntimeError, ImportError):
                degraded.append(mode)
        if mode == 'als' and seen:
            ratings = profile['ratings'] if profile['kind'] == 'session' else b.profiles[profile['profile_id']]['ratings']
            vector, count = fold_in(ratings, self.factors, self.reg)
            if count:
                scores[mode] = {i: float(np.dot(vector, self.factors[i]))
                                for i in eligible if i in self.factors}
        if mode == 'itemknn':
            neighbors = defaultdict(float)
            for seed, value in likes:
                for item, weight in b.knn[seed]:
                    if item in eligible:
                        neighbors[item] += value * weight
            scores[mode] = neighbors
        fused = defaultdict(float)
        components = defaultdict(dict)
        for name, values in scores.items():
            weight = .15 if name in ('als', 'itemknn') else 1.
            for position, i in enumerate(order(values)[:top], 1):
                contribution = weight * 61 / (60 + position)
                fused[i] += contribution
                components[i][name] = contribution
        ranked = sorted(fused, key=lambda i: (-fused[i], -popularity.get(i, 0), i))
        if len(ranked) < limit:
            ranked.extend(sorted(eligible - fused.keys(), key=lambda i: (-popularity.get(i, 0), i)))
        items = []
        for i in ranked[:limit]:
            evidence = []
            review_ids = set()
            for eid in [*semantic_documents.get(i, []), *documents[i]]:
                review_id = b.evidence[eid]['review_id']
                if review_id not in review_ids and len(evidence) < 3:
                    evidence.append(eid)
                    review_ids.add(review_id)
            items.append(dict(item_id=i, score=fused.get(i, 0), sources=list(components[i]) or ['popularity'],
                              component_scores=components[i], evidence_ids=evidence,
                              evidence_annotations={eid: dict(evidence_tags(b.evidence[eid], query),
                                  **evidence_scope(b.products[i], b.evidence[eid])) for eid in evidence}))
        return dict(items=items, eligible_count=len(eligible), degraded=degraded,
                    active=any(mode in item['sources'] for item in items))


