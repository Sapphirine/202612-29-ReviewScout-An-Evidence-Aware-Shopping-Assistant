"""Query relevance with optional train-only Item-KNN. No ALS in this ranker."""
from collections import defaultdict
from pathlib import Path
import math
import time
import numpy as np
from .core import Ranker, checks, evidence_tags, audio_scene_basis, scene_key, wireless_source
from .neural import LocalNeuralModels, product_document
from .supplement import evidence_scope, display_metadata, PRICE_LABEL


MODES = {
    'text': (False, False, False, False),
    'text_review': (False, False, False, True),
    'semantic': (True, False, False, True),
    'semantic_rerank': (True, True, False, True),
    'hybrid': (True, True, True, True),
    'full': (True, True, True, True),
    # Compatibility only. C must relabel this old choice; it never invokes ALS.
    'text_als': (True, True, True, False),
}


def order(scores):
    return sorted(scores, key=lambda i: (-scores[i], i))


class HybridRanker(Ranker):
    wireless_source = staticmethod(wireless_source)

    def __init__(self, products, evidence, profiles, config, *, embeddings, embedding_keys,
                 knn, models=None, **kwargs):
        super().__init__(products, evidence, {}, profiles, config, **kwargs)
        self.embeddings = embeddings
        self.embedding_keys = embedding_keys
        self.embedding_row = {i: n for n, i in enumerate(embedding_keys)}
        if set(embedding_keys) != set(self.products) or embeddings.shape != (len(embedding_keys), 384):
            raise ValueError('semantic index/catalog mismatch')
        self.knn = knn['neighbors_by_seed']
        self.rating_items = frozenset(self.knn) & self.products.keys()
        self.models = models
        self.documents = {i: product_document(p) for i, p in self.products.items()}

    def feedback(self, profile):
        kind = profile.get('kind', 'anonymous')
        if kind == 'anonymous':
            return [], set(), 'anonymous'
        if kind == 'demo':
            saved = self.profiles.get(profile.get('profile_id'))
            if saved is None:
                return [], set(), 'unknown_profile'
            ratings = saved['ratings']
        elif kind == 'session':
            ratings = profile.get('ratings', [])
        else:
            raise ValueError('unknown profile kind')
        latest = {}
        for row in ratings:
            value = row['rating']
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 1 <= value <= 5:
                raise ValueError('rating must be finite, 1..5')
            if not isinstance(row['item_id'], str):
                raise ValueError('invalid rated item')
            latest[row['item_id']] = float(value)
        seen = set(latest)
        # Low ratings are excluded from recommendations but never treated as likes.
        likes = [(i, value - 3.) for i, value in latest.items() if value >= 4 and i in self.knn]
        return likes, seen, ('historical' if kind == 'demo' else 'session') if likes else 'no_valid_feedback'

    def __call__(self, query, profile=None, config='full', *, limit=2):
        start = time.perf_counter()
        if config not in MODES:
            raise ValueError('unknown config')
        if type(limit) is not int or limit < 0:
            raise ValueError('limit must be nonnegative integer')
        use_semantic, use_rerank, use_knn, use_review = MODES[config]
        likes, seen, status = self.feedback(profile or {'kind': 'anonymous'})
        hard = {i: checks(p, query) for i, p in self.products.items()}
        eligible = {i for i, flags in hard.items() if all(v == 'satisfied' for v in flags.values()) and i not in seen}
        result = dict(release_id=self.config['release_id'], items=[], eligible_count=len(eligible),
                      hard_eligible_count=len(eligible), personalization_status=status,
                      valid_feedback_count=len(likes), personalization_active=False,
                      fallback_reason=None, requested_config=config,
                      effective_config='hybrid' if config == 'full' else 'hybrid_no_review' if config == 'text_als' else config,
                      algorithm={
                          'text':'bm25', 'text_review':'bm25+review_retrieval',
                          'semantic':'bm25+review_retrieval+minilm', 'semantic_rerank':'bm25+review_retrieval+minilm+cross_encoder',
                      }.get(config, 'bm25+minilm+cross_encoder+itemknn'), als_active=False,
                      price_filter_basis=PRICE_LABEL, degraded_components=[],
                      scene_filter_policy='soft_relevance_only', language_scope='English',
                      model_status={'semantic': 'disabled', 'reranker': 'disabled'})
        if query.get('category') is not None and query['category'] not in self.allowed_categories:
            result['fallback_reason'] = 'unsupported_category'
            return result
        if not eligible or limit == 0:
            result['fallback_reason'] = 'no_eligible_item' if not eligible else None
            return result
        query_text = ' '.join([str(query.get('category') or '').replace('_', ' '),
                               query.get('scenario', ''), *query.get('preferences', []),
                               *(c['field'].replace('_', ' ') for c in query.get('must', []) if c['value'])]).strip()
        substantive = bool(query.get('scenario', '').strip() or query.get('preferences') or query.get('must'))
        pool_size = self.config.get('retrieval_top_k', 80)
        pop = self.config.get('popularity', {})
        lexical = {i: v for i, v in self.text.scores(query_text).items() if i in eligible}
        rankings = {'text': order(lexical)[:pool_size]}
        review_candidates = defaultdict(list)
        review_retrieval = defaultdict(float)
        if use_review:
            used_reviews = defaultdict(set)
            for eid, value in sorted(self.review.scores(query_text).items(), key=lambda x: (-x[1], x[0])):
                e = self.evidence[eid]
                i = e['item_id']
                if i not in eligible or e['review_id'] in used_reviews[i] or len(review_candidates[i]) >= 3:
                    continue
                if evidence_scope(self.products[i], e)['allowed_claim_scope'] == 'none':
                    continue
                used_reviews[i].add(e['review_id'])
                review_candidates[i].append(eid)
                review_retrieval[i] += value
            rankings['review'] = order(review_retrieval)[:pool_size]
        semantic = {}
        knn = defaultdict(float)
        for seed, value in likes if use_knn else []:
            for target, weight in self.knn[seed]:
                if target in eligible:
                    knn[target] += value * weight
        if use_knn and knn:
            rankings['itemknn'] = order(knn)[:pool_size]
        if use_semantic:
            try:
                if self.models is None:
                    raise FileNotFoundError('local semantic model unavailable')
                vector = self.models.encode([query_text])[0]
                rows = np.array([self.embedding_row[i] for i in sorted(eligible)])
                values = self.embeddings[rows] @ vector
                semantic = dict(zip(sorted(eligible), map(float, values)))
                rankings['semantic'] = order(semantic)[:pool_size]
                result['model_status']['semantic'] = 'active'
            except (OSError, ImportError, RuntimeError, ValueError):
                result['degraded_components'].append('semantic')
                result['model_status']['semantic'] = 'unavailable'
        # Relevance retrieval forms the main pool; collaborative candidates join it.
        fused = defaultdict(float)
        for source, ids in rankings.items():
            weight = .15 if source == 'itemknn' else 1.
            for rank, i in enumerate(ids, 1):
                fused[i] += weight * 61 / (60 + rank)
        candidates = order(fused)[:pool_size]
        if len(candidates) < min(pool_size, len(eligible)):
            for i in sorted(eligible, key=lambda i: (-pop.get(i, 0), i)):
                if i not in candidates:
                    candidates.append(i)
                if len(candidates) >= min(pool_size, len(eligible)):
                    break
        retrieval_order = list(candidates)
        retrieval_rank = {i: n for n, i in enumerate(retrieval_order, 1)}
        ce = {}
        if use_rerank and substantive:
            try:
                if self.models is None:
                    raise FileNotFoundError('local reranker unavailable')
                values = self.models.rerank(query_text, [self.documents[i] for i in candidates])
                if len(values) != len(candidates) or not np.all(np.isfinite(values)):
                    raise ValueError('invalid reranker scores')
                ce = dict(zip(candidates, map(float, values)))
                result['model_status']['reranker'] = 'active'
            except (OSError, ImportError, RuntimeError, ValueError):
                result['degraded_components'].append('reranker')
                result['model_status']['reranker'] = 'unavailable'
        elif use_rerank:
            result['model_status']['reranker'] = 'not_needed_no_preferences'
        relevance = {}
        rerank_position = {i: n for n, i in enumerate(order(ce), 1)}
        for i in candidates:
            prior = 61 / (60 + retrieval_rank[i])
            # Cross-Encoder logits are uncalibrated. Fuse ranks on a common scale,
            # so negative logits cannot compress away the reranker's ordering.
            relevance[i] = .85 * 61 / (60 + rerank_position[i]) + .15 * prior if ce else prior
        # Personalization is capped and cannot overcome a large relevance-logit gap.
        cf_order = order(knn)
        cf_rank = {i: n for n, i in enumerate(cf_order, 1)}
        personal_weight = min(.15, .05 * len(likes)) if use_knn and knn else 0.
        best_ce = max(ce.values()) if ce else None
        contributions = {}
        for i in candidates:
            allowed = best_ce is None or ce[i] >= best_ce - self.config.get('personalization_logit_margin', 2.)
            contributions[i] = personal_weight * 61 / (60 + cf_rank[i]) if i in cf_rank and allowed else 0.
        final = {i: relevance[i] + contributions[i] for i in candidates}
        ids = sorted(candidates, key=lambda i: (-final[i], -pop.get(i, 0), i))[:limit]
        evidence_pool = {i: review_candidates[i] for i in ids}
        scene = scene_key(query.get('scenario', '')) if query.get('category') in ('earbuds', 'headphones') else None
        for i in ids:
            annotations, directions = {}, {}
            for eid in evidence_pool[i]:
                e = self.evidence[eid]
                tag = evidence_tags(e, query)
                tag.update(evidence_scope(self.products[i], e))
                tag['retrieval_direction'] = tag['direction']
                tag['variant_verified'] = tag['allowed_claim_scope'] == 'displayed_variant'
                if not tag['variant_verified']:
                    tag['direction'] = 'neutral'
                annotations[eid] = tag
                directions[eid] = tag['direction']
            positives = any(v == 'positive' for v in directions.values())
            negatives = any(v == 'negative' for v in directions.values())
            state = 'conflicting' if positives and negatives else 'supported' if positives or negatives else 'insufficient'
            sources = ['text'] if i in lexical else []
            if i in semantic:
                sources.append('semantic')
            if i in review_retrieval:
                sources.append('review')
            if i in ce:
                sources.append('reranker')
            if contributions[i]:
                sources.append('itemknn')
            components = dict(query_relevance=relevance[i], itemknn=contributions[i])
            item = dict(item_id=i, sources=sources or ['popularity'], component_scores=components,
                        score=final[i], als_score=None, itemknn_score=knn.get(i),
                        semantic_score=semantic.get(i), rerank_score=ce.get(i),
                        hard_checks=hard[i], evidence_ids=evidence_pool[i], evidence_status=state,
                        evidence_direction=directions, evidence_annotations=annotations,
                        display_metadata=display_metadata(self.products[i], (self.verification_status or {}).get(i, {})))
            if scene:
                basis = audio_scene_basis(self.products[i], scene)
                item['scene_relevance'] = dict(scene=scene, catalog_hint=basis, suitability_verified=False,
                                               status='catalog_hint_only' if basis else 'unknown')
            result['items'].append(item)
        result['personalization_active'] = any(contributions.values())
        result['personalization_weight'] = personal_weight
        result['retrieved_count'] = len(candidates)
        result['fallback_reason'] = 'neural_components_unavailable' if result['degraded_components'] else (
            status if use_knn and status in ('unknown_profile', 'no_valid_feedback') else None)
        result['latency_ms'] = round((time.perf_counter() - start) * 1000, 3)
        return result


def load_hybrid(root, products, evidence, config, states, indexes):
    from .io import read_json, verify_package, sha
    root = Path(root)
    models_root = root.parents[1] / 'models'
    if config.get('model_manifest_sha256'):
        if sha(models_root / 'manifest.json') != config['model_manifest_sha256']:
            raise ValueError('model manifest digest mismatch')
        verify_package(models_root)
    return HybridRanker(products, evidence, read_json(root / 'serving/demo_profiles.json'), config,
                        embeddings=np.load(root / 'serving/embeddings.npy', mmap_mode='r'),
                        embedding_keys=read_json(root / 'serving/embedding_keys.json'),
                        knn=read_json(root / 'serving/itemknn.json'),
                        models=LocalNeuralModels(models_root, config.get('cpu_threads', 2)),
                        verification_status=states, **indexes)
