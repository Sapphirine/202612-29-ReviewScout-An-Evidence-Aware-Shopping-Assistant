"""Filter both review paths before their positive ranking contributions."""
from collections import defaultdict
from copy import copy

import numpy as np

from scene_evidence import request_aspect, verdict


class SceneReview:
    def __init__(self, base, aspect, eligible):
        self.base, self.aspect, self.eligible = base, aspect, eligible

    def scores(self, text):
        return {eid:score for eid,score in self.base.review.scores(text).items()
                if self.base.evidence[eid]['item_id'] in self.eligible
                and verdict(self.aspect,self.base.evidence[eid]['quote'])=='supports'}


class SceneIndex:
    def __init__(self, index, evidence, aspect):
        self.index, self.evidence, self.aspect = index, evidence, aspect

    def search(self, vector, eligible):
        x = self.index
        rows = np.fromiter((n for n,item in enumerate(x.items) if item in eligible
                            and verdict(self.aspect,self.evidence[x.keys[n]]['quote'])=='supports'),dtype=int)
        values = x.matrix[rows] @ vector
        if not np.all(np.isfinite(values)):
            raise ValueError('Invalid semantic scene scores')
        best, documents, seen = {}, defaultdict(list), defaultdict(set)
        for k in np.argsort(-values,kind='stable'):
            row = rows[k]
            item, review = x.items[row],x.review_ids[row]
            if review not in seen[item] and len(documents[item])<3:
                seen[item].add(review)
                documents[item].append(x.keys[row])
                best.setdefault(item,float(values[k]))
        return best, documents


def scene_rank(experiment, query, profile, mode, limit):
    aspect = request_aspect(query)
    if not aspect:
        return experiment.rank(query,profile,mode,limit=limit)
    view = copy(experiment)
    view.base = copy(experiment.base)
    base = experiment.base
    allowed = query.get('_eligible_ids')
    from ranking.core import checks
    from model_filter import matches_model
    eligible = {i for i,p in base.products.items()
                if (allowed is None or i in allowed) and matches_model(p,query.get('required_model'))
                and all(v=='satisfied' for v in checks(p,query).values())}
    view.base.review = SceneReview(base,aspect,eligible)
    view.index = SceneIndex(experiment.index,base.evidence,aspect)
    result = view.rank(query,profile,mode,limit=limit)
    result['scene_evidence_aspect'] = aspect
    return result
