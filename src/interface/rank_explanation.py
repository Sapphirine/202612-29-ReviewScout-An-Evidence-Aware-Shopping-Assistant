"""Use verified specifications for eligibility and preserve actual ranking provenance."""
from ranking_adapter import eligible, is_camera_controller
from spec_dialogue import FIELDS, catalog_feature_matches


SIGNALS = {
    'text': 'Product text matched your search.',
    'review': 'Review wording matched your search.',
    'review_semantic': 'A review matched the meaning of your search.',
    'itemknn': 'Products you rated positively contributed through Item-KNN.',
    'als': 'Your rating profile contributed through ALS.',
}


def rank_with_trace(backend, catalog, request, profile, config, limit):
    features = request.get('catalog_features', {})
    specs = {}
    query = dict(request)
    if request['category'] == 'cameras':
        query['_eligible_ids'] = {i for i,p in catalog['products'].items()
                                  if not is_camera_controller(p, request)}
    if features:
        specs = {i: catalog_feature_matches(p,features) for i,p in catalog['products'].items()
                 if eligible(p, request, backend.wireless_source)}
        query['_eligible_ids'] = {i for i,matches in specs.items()
            if all(mode != 'required' or f in matches for f,mode in features.items())}
        query['preferences'] = list(dict.fromkeys([
            *request['preferences'], *(FIELDS[f] for f,mode in features.items() if mode == 'preference')]))
    result = backend(query,profile,config,limit=limit)
    result['executed_mode'] = config
    if result.get('algorithm_status') == 'unavailable':
        result['executed_mode'] = 'text_review'
    aspect = result.get('scene_evidence_aspect')
    if aspect:
        from scene_evidence import LABELS
        result['scene_evidence_label'] = LABELS[aspect]
    if features and not result['items'] and not query['_eligible_ids']:
        result['fallback_reason'] = 'no_verified_spec_match'
    for position,item in enumerate(result['items'],1):
        product = catalog['products'][item['item_id']]
        matched = specs.get(item['item_id'],{})
        if matched:
            item['spec_quotes'] = list(dict.fromkeys(q for quotes in matched.values() for q in quotes))
        contributions = {key:float(value) for key,value in item['component_scores'].items() if value > 0}
        signals = [SIGNALS[key] for key in sorted(contributions,key=contributions.get,reverse=True) if key in SIGNALS]
        if aspect and ('review' in contributions or 'review_semantic' in contributions):
            signals.insert(0,'A review supports '+result['scene_evidence_label']+'.')
        if item.get('scene_basis'):
            signals.insert(0,'Catalog indicators made this product eligible for the requested use case.')
        if not contributions and 'popularity' in item.get('sources',[]):
            signals.append('Filled an available result slot using catalog popularity.')
        seeds = [catalog['products'][i]['title'] for i in item.get('knn_seed_ids',[]) if i in catalog['products']]
        semantic_id = item.get('semantic_evidence_id')
        excerpt = catalog['evidence'].get(semantic_id)
        item['ranking_trace'] = dict(
            position=position, mode=result['executed_mode'], signals=signals,
            contributions=contributions, verified_specs=[FIELDS[f] for f in matched],
            category=product['category'], price_usd=product['price_usd'],
            required_model=request.get('required_model'), knn_seeds=seeds,
            semantic_excerpt=excerpt['quote'] if excerpt and semantic_id in item['evidence_ids']
                and excerpt['item_id']==item['item_id'] else None)
    return result
