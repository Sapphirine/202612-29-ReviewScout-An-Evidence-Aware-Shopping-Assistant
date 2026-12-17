"""Apply the shared exact-model filter before either B3 retrieval arm."""
from copy import copy
import sys

from review_retrieval import HERE, Experiment

sys.path.insert(0, str(HERE.parent / 'interface'))
from model_filter import matches_model


class ExactExperiment(Experiment):
    def rank(self, query, profile, mode, limit=20):
        required = query.get('required_model')
        allowed = query.get('_eligible_ids')
        if not required and allowed is None:
            return super().rank(query, profile, mode, limit=limit)
        view = copy(self)
        view.base = copy(self.base)
        view.base.products = {i:p for i,p in self.base.products.items()
                              if (allowed is None or i in allowed) and matches_model(p, required)}
        return super(ExactExperiment, view).rank(query, profile, mode, limit=limit)


def serving_factory(catalog, *, scene_gate=True, experiment=None):
    experiment = experiment or ExactExperiment(HERE / 'index')

    def rank(request, profile, config, *, limit):
        mode = {'text': 'lexical', 'text_review': 'lexical', 'full': 'review_semantic',
                'itemknn': 'itemknn', 'review_semantic': 'review_semantic'}[config]
        if scene_gate and mode == 'review_semantic':
            from scene_rank import scene_rank
            result = scene_rank(experiment, request, profile, mode, limit)
        else:
            result = experiment.rank(request, profile, mode, limit=limit)
        likes, _, status = experiment.base.feedback(profile)
        feedback_count = len(likes) if mode == 'itemknn' else 0
        for item in result['items']:
            target = item['item_id']
            if 'itemknn' in item['component_scores']:
                item['knn_seed_ids'] = [seed for seed, _ in likes
                    if any(other == target and weight > 0 for other,weight in experiment.base.knn[seed])]
            if 'review_semantic' in item['component_scores'] and item['evidence_ids']:
                item['semantic_evidence_id'] = item['evidence_ids'][0]
        algorithm_status = ('unavailable' if result['degraded'] else 'active' if result['active']
                            else 'no_matching_neighbors' if feedback_count else 'inactive')
        return dict(result, release_id=catalog['release_id'], backend='external',
                    personalization_status=status if mode == 'itemknn' else 'anonymous',
                    valid_feedback_count=feedback_count, algorithm_status=algorithm_status, fallback_reason=(
                        'review_semantic_unavailable' if result['degraded'] else None),
                    items=[dict(i, evidence_status='insufficient') for i in result['items']])

    if set(catalog['products']) != set(experiment.base.products):
        raise ValueError('B3 and C catalog product IDs differ')
    rank.wireless_source = experiment.base.wireless_source
    rank.rating_items = experiment.base.rating_items
    return rank
