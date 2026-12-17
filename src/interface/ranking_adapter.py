"""C-side callable boundary for B. The default backend is explicitly a mock."""
from copy import deepcopy
import math
from typing import Protocol
from supporting_evidence import candidate_ids
from model_filter import matches_model


class Ranker(Protocol):
    def __call__(self, request: dict, profile: dict, config: str, *, limit: int) -> dict: ...


def price_matches(price, request):
    lower, upper = request.get('min_price_usd'), request.get('budget_usd')
    if lower is None and upper is None:
        return True
    if price is None or not math.isfinite(price):
        return False
    if lower is not None and (price < lower or (price == lower and request['min_price_op'] == 'gt')):
        return False
    if upper is not None and (price > upper or (price == upper and request['budget_op'] == 'lt')):
        return False
    return True


def eligible(product, request, wireless_source=None):
    if (product['category'] != request['category'] or not price_matches(product['price_usd'], request)
            or not matches_model(product, request.get('required_model'))):
        return False
    if is_camera_controller(product, request):
        return False
    for condition in request['must']:
        field = condition['field']
        if condition['op'] != 'eq':
            return False
        if field == 'wireless':
            if condition['value'] is not True or not wireless_source or not wireless_source(product):
                return False
        elif product['attributes'].get(field, {}).get('value') != condition['value']:
            return False
    return True


def is_camera_controller(product, request):
    title = (product.get('title') or '').casefold()
    return (request['category'] == 'cameras' and 'controller' in title
            and ('joystick' in title or 'keyboard controller' in title))


class MockRanker:
    def __init__(self, catalog):
        self.catalog = catalog

    def __call__(self, request, profile, config, *, limit=3):
        candidates = [p for p in self.catalog['products'].values() if eligible(p,request)]
        candidates.sort(key=lambda p: (not bool(self.catalog['by_item'].get(p['item_id'])),p['item_id']))
        return dict(release_id=self.catalog['release_id'], backend='mock',
                    eligible_count=len(candidates), personalization_status='anonymous',
                    fallback_reason='mock_backend', items=[dict(
                        item_id=p['item_id'], sources=['mock'], component_scores={},
                        evidence_ids=candidate_ids(self.catalog,p['item_id'],request),
                        evidence_status='insufficient', evidence_direction={}) for p in candidates[:limit]])


def _validated_rank(ranker, request, profile, config, catalog):
    clean_request = {key: deepcopy(request[key]) for key in
                     ('category','budget_usd','budget_op','must','preferences','scenario')}
    if request.get('required_model'):
        clean_request['required_model'] = request['required_model']
    features = (request.get('spec_state') or {}).get('features')
    if features:
        clean_request['catalog_features'] = deepcopy(features)
    if request.get('min_price_usd') is not None:
        clean_request.update(min_price_usd=request['min_price_usd'], min_price_op=request['min_price_op'])
    result = ranker(clean_request, deepcopy(profile), config, limit=3)
    if result['release_id'] != catalog['release_id']:
        raise ValueError('Ranking/catalog version mismatch')
    if not isinstance(result['personalization_status'], str) or not result['personalization_status']:
        raise ValueError('Invalid personalization status')
    if result['fallback_reason'] is not None and not isinstance(result['fallback_reason'], str):
        raise ValueError('Invalid fallback reason')
    items, count = result['items'], result['eligible_count']
    if not isinstance(items,list) or type(count) is not int or count < len(items) or len(items) > 3:
        raise ValueError('Invalid candidate count')
    if len({item['item_id'] for item in items}) != len(items):
        raise ValueError('Duplicate candidates')
    for item in items:
        product = catalog['products'][item['item_id']]
        if not eligible(product, clean_request, getattr(ranker, 'wireless_source', None)):
            raise ValueError('Ineligible ranked item')
        if features:
            from spec_dialogue import catalog_feature_matches
            verified = catalog_feature_matches(product, features)
            if any(mode == 'required' and key not in verified for key,mode in features.items()):
                raise ValueError('Unverified required specification')
        ids = item['evidence_ids']
        if not isinstance(ids,list) or len(set(ids)) != len(ids):
            raise ValueError('Invalid evidence list')
        status = item['evidence_status']
        if status not in ('supported','conflicting','insufficient'):
            raise ValueError('Invalid evidence status')
        if len(ids) < {'supported':1,'conflicting':2,'insufficient':0}[status]:
            raise ValueError('Incomplete evidence')
        for eid in ids:
            evidence = catalog['evidence'][eid]
            if evidence['item_id'] != product['item_id']:
                raise ValueError('Evidence owner mismatch')
            if product['detail_asin'] and evidence['variant_asin'] != product['detail_asin']:
                raise ValueError('Evidence variant mismatch')
            start,end = evidence['start'],evidence['end']
            if not 0 <= start < end <= len(evidence['raw_text']) or evidence['raw_text'][start:end] != evidence['quote']:
                raise ValueError('Invalid quote')
    return dict(result, ranking_request=clean_request)


def validated_rank(ranker, request, profile, config, catalog):
    """Normalize malformed backend responses without masking service timeouts."""
    try:
        return _validated_rank(ranker, request, profile, config, catalog)
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ValueError('Malformed ranking response') from exc


class FilterRanker:
    """Paginated ordinary filtering without relevance or evidence-based ordering."""
    def __init__(self, catalog, page=1):
        if type(page) is not int or page<1:
            raise ValueError('Invalid result page')
        self.catalog,self.page=catalog,page

    def __call__(self, request, profile, config, *, limit=3):
        candidates=sorted((p for p in self.catalog['products'].values() if eligible(p,request)),key=lambda p:p['item_id'])
        start=(self.page-1)*limit
        return dict(release_id=self.catalog['release_id'],backend='filters',eligible_count=len(candidates),
                    personalization_status='anonymous',fallback_reason=None,
                    items=[dict(item_id=p['item_id'],sources=['filters'],component_scores={},
                                evidence_ids=self.catalog['by_item'].get(p['item_id'],[]),
                                evidence_status='insufficient') for p in candidates[start:start+limit]])
