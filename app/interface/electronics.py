"""Real A catalog adapter, deterministic mock B, and category-aware conversation."""
import hashlib
import json
import math
import os
import re
from pathlib import Path

import pyarrow.parquet as pq
from requests import RequestException
from ranking_adapter import MockRanker, validated_rank, price_matches
from model_filter import matches_model, words
from supporting_evidence import informative
from decisions import budget_label
from router import ModelResponseError, model_failure_details


PRICE_PAIRS = (('min_price_usd', 'min_price_op', ('gt', 'gte')),
               ('budget_usd', 'budget_op', ('lt', 'lte')))
PRICE_KEYS = tuple(key for amount, op, _ in PRICE_PAIRS for key in (amount, op))

ROOT = Path(__file__).resolve().parent.parent / 'data'
CATALOG = Path(os.getenv('APP_CATALOG', str(ROOT / 'catalog/a-electronics-20261209-v2/catalog'))).resolve()


def load_catalog():
    manifest_bytes = (CATALOG / 'manifest.json').read_bytes()
    manifest = json.loads(manifest_bytes)
    for entry in manifest['files']:
        path = CATALOG / entry['path']
        with path.open('rb') as source:
            checksum = hashlib.file_digest(source, 'sha256').hexdigest()
        if checksum != entry['sha256']:
            raise ValueError('Catalog checksum mismatch: ' + entry['path'])
    mapping = json.loads((CATALOG / 'category_mapping.json').read_text(encoding='utf-8'))
    products = {}
    for product in pq.read_table(CATALOG / 'products.parquet').to_pylist():
        product['attributes'] = dict(product['attributes'] or {})
        if product['category'] not in mapping['allowed_values']:
            raise ValueError('Unknown catalog category')
        products[product['item_id']] = product
    release_id = manifest['build_config']['release_id']
    status_path = CATALOG.parents[2] / 'supplement/audit/verification_status.json' if len(CATALOG.parents) > 2 else None
    if status_path is not None and status_path.is_file():
        audit = json.loads(status_path.read_text(encoding='utf-8'))
        if audit['release_id'] != release_id:
            raise ValueError('Catalog and verification status versions differ')
        for record in audit['records']:
            products[record['item_id']]['verification'] = {
                field: record[field] for field in ('model', 'image_access', 'image_consistency', 'product_link', 'price_scope')
            }
    evidence = {}
    by_item = {}
    for row in pq.read_table(CATALOG / 'evidence.parquet').to_pylist():
        product = products.get(row['item_id'])
        if not product:
            raise ValueError('Evidence owner missing')
        if not (0 <= row['start'] < row['end'] <= len(row['raw_text'])):
            raise ValueError('Invalid evidence offsets')
        if row['raw_text'][row['start']:row['end']] != row['quote']:
            raise ValueError('Invalid evidence quote')
        if product['detail_asin'] and row['variant_asin'] != product['detail_asin']:
            raise ValueError('Evidence variant mismatch')
        evidence[row['evidence_id']] = row
        by_item.setdefault(row['item_id'], []).append(row['evidence_id'])
    return dict(products=products, evidence=evidence, by_item=by_item,
                categories=mapping['allowed_values'], labels=mapping['source_labels'],
                release_id=release_id, manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest())


def reply(text, status, cards=None):
    return dict(explanation=text, status=status, cards=cards or [])


def respond(message, previous, catalog, complete, *, ranker=None, profile=None, config="full", query_patch=None, spec_ranking_data=None, verified_spec=None):
    if complete is None and query_patch is None:
        return previous, reply('Enable the online model to search the Electronics catalog.', 'unavailable')
    stage = 'parse'
    try:
        patch = query_patch if query_patch is not None else complete('parse', dict(message=message, previous=previous,
                         allowed_categories=catalog['categories'], category_labels=catalog['labels']))
        stage = 'validation'
        if isinstance(patch, dict) and not patch:
            raise ModelResponseError('empty_response')
        allowed = {'category','budget_usd','budget_op','number_pad','preferences','quiet',
                   'scenario','wireless','budget_action','unsupported_requirements','required_model', *PRICE_KEYS}
        if not patch or not isinstance(patch, dict) or patch.keys() - allowed:
            raise ValueError('Invalid query patch')
        state = dict(previous or dict(category=None, budget_usd=None, budget_op=None,
                                     must=[], preferences=[], scenario='', unsupported_requirements=[]))
        state.setdefault('unsupported_requirements', [])
        original_price = {key: state.get(key) for key in PRICE_KEYS}
        for key, value in original_price.items():
            state.setdefault(key, value)
        category = patch.get('category', state['category'])
        if category not in catalog['categories']:
            return previous, reply('What type of electronic product are you looking for?', 'clarification')
        changed = state['category'] is not None and category != state['category']
        if changed:
            state.update(category=category, must=[], preferences=[], scenario='',
                         unsupported_requirements=[])
            state.update(dict.fromkeys(PRICE_KEYS))
            state.pop('pending_budget', None)
            state.pop('price_conflict', None)
            state.pop('spec_state', None)
            state.pop('spec_pending', None)
            state.pop('required_model', None)
            if any(original_price[key] is not None for key, _, _ in PRICE_PAIRS):
                state['pending_budget'] = original_price
        state['category'] = category
        action = patch.get('budget_action')
        if changed and action is None and re.search(
            r'\b(?:keep|reuse|retain) (?:the |my )?(?:same |previous )?(?:budget|price range)\b', message, re.I
        ):
            action = 'keep'
        if action not in (None, 'keep', 'remove', 'reject'):
            raise ValueError('Invalid budget action')
        price_changed = False
        if action == 'keep' and 'pending_budget' in state:
            state.update(state.pop('pending_budget'))
            price_changed = True
        elif action == 'remove':
            state.update(dict.fromkeys(PRICE_KEYS))
            state.pop('pending_budget', None)
            price_changed = True
        for amount_key, op_key, operators in PRICE_PAIRS:
            if amount_key not in patch and op_key not in patch:
                continue
            price, op = patch[amount_key], patch[op_key]
            if not ((price is None and op is None) or
                    (type(price) in (int, float) and math.isfinite(price) and price >= 0 and op in operators)):
                raise ValueError('Invalid price bound')
            state.update({amount_key: price, op_key: op})
            state.pop('pending_budget', None)
            price_changed = True
        lower, upper = state['min_price_usd'], state['budget_usd']
        if lower is not None and upper is not None and (
            lower > upper or (lower == upper and (state['min_price_op'], state['budget_op']) != ('gte', 'lte'))
        ):
            state['price_conflict'] = budget_label(state)
            state.update(original_price if not changed else dict.fromkeys(PRICE_KEYS))
        elif price_changed:
            state.pop('price_conflict', None)
        if 'required_model' in patch:
            model = patch['required_model']
            if model is not None and (not isinstance(model, str) or not words(model)
                                      or not matches_model({'title': message}, model)):
                raise ValueError('Invalid model requirement')
            state['required_model'] = model.strip() if model else None
            if model:
                state.pop('spec_state', None)
                state.pop('spec_pending', None)
        for name in ('preferences','unsupported_requirements'):
            if name in patch:
                if not isinstance(patch[name], list) or not all(isinstance(v,str) for v in patch[name]):
                    raise ValueError('Invalid requirements')
                state[name] = patch[name]
        if 'wireless' in patch:
            wireless = patch['wireless']
            if wireless is not None and (wireless is not True or category not in ('headphones', 'earbuds')):
                raise ValueError('Unsupported wireless condition')
            state['must'] = [c for c in state['must'] if c['field'] != 'wireless']
            if wireless:
                state['must'].append({'field': 'wireless', 'value': True, 'op': 'eq'})
        if 'number_pad' in patch:
            if patch['number_pad'] is not None and (type(patch['number_pad']) is not bool or category != 'keyboard'):
                raise ValueError('Unsupported attribute')
            state['must'] = [condition for condition in state['must'] if condition['field'] != 'number_pad']
            if patch['number_pad'] is not None:
                state['must'].append({'field':'number_pad','value':patch['number_pad'],'op':'eq'})
        if 'quiet' in patch:
            if type(patch['quiet']) is not bool:
                raise ValueError('Invalid preference')
            state['preferences'] = [value for value in state['preferences'] if value != 'quiet']
            if patch['quiet']:
                state['preferences'].append('quiet')
        if 'scenario' in patch:
            if not isinstance(patch['scenario'],str):
                raise ValueError('Invalid scenario')
            scenario = patch['scenario']
            if category in ('headphones', 'earbuds'):
                if re.search(r'\b(?:commut(?:e|es|er|ers|ing)|subway|public (?:transport|transit)|train ride)\b', scenario, re.I):
                    scenario = 'commuting'
                elif re.search(r'\b(?:sleep(?:ing|phones)?|bedtime|side sleepers?|in bed)\b', scenario, re.I):
                    scenario = 'sleep'
                elif re.search(r'\b(?:work(?:ing)?\s*out|workouts?|gym|running|jogging|exercis(?:e|ing))\b', scenario, re.I):
                    scenario = 'workout'
                elif re.search(r'\b(?:conference|meetings?|call cent(?:er|re)|microsoft teams|zoom|calls)\b', scenario, re.I):
                    scenario = 'calls'
            state['scenario'] = scenario
        if verified_spec is not None and not state.get('price_conflict'):
            state['must'] = verified_spec.get('must', [])
            state['spec_state'] = verified_spec
            state.pop('spec_pending', None)
    except (RequestException, TimeoutError, ValueError, KeyError, TypeError, IndexError) as exc:
        details = model_failure_details(exc, stage)
        messages = {
            'timeout': 'The model took too long to respond.',
            'network_error': 'The model could not be reached.',
            'http_error': 'The model service returned an error.',
            'empty_response': 'The model returned no search conditions.',
            'invalid_response': 'The model returned an unreadable response.',
            'invalid_fields': 'The model returned invalid search conditions.',
        }
        text = messages[details['code']]
        if previous and previous.get('category'):
            text += ' Your previous search is preserved.'
        return previous, dict(reply(text, 'model_error'), model_failure=details)


    if state.get('price_conflict'):
        return state, reply(f"The requested price range conflicts: {state['price_conflict']}. "
                            "Which price limit should I change or remove?", 'price_conflict')
    if 'pending_budget' in state:
        if action == 'reject':
            text = 'What price range would you like, or would you prefer no price limit?'
        else:
            pending = budget_label(state['pending_budget'])
            text = f"Would you like to keep your previous budget of {pending.lower()} for {category.replace('_',' ')}?"
        return state, reply(text, 'clarification')
    if not any(p['category'] == category for p in catalog['products'].values()):
        return state, reply(f"I understood you're looking for {category.replace('_', ' ')}. "
                            'This demo catalog has no products in that category. '
                            'Try a category with coverage, such as earbuds, headphones, or keyboards.',
                            'no_coverage')
    model = state.get('required_model')
    if model:
        matches = [p for p in catalog['products'].values()
                   if p['category'] == category and matches_model(p, model)]
        if not matches:
            return state, reply(f'I could not verify the exact model {model} in this catalog.', 'no_matches')
        if not any(price_matches(p['price_usd'], state) for p in matches):
            text = (f'The exact model {model} is in this catalog, but none has a verified price '
                    'within your budget. Would you like to change the budget or allow a different model?')
            return state, reply(text, 'no_matches')
    if state['unsupported_requirements']:
        return state, reply('This catalog cannot verify these required specifications: ' +
                            ', '.join(state['unsupported_requirements']) +
                            '. Would you like to remove these requirements?', 'clarification')
    if spec_ranking_data and state.get('spec_state') and not model:
        from spec_dialogue import render_spec_result
        active = dict(state['spec_state'], price=state['budget_usd'], op=state['budget_op'],
                      min_price_usd=state['min_price_usd'], min_price_op=state['min_price_op'],
                      scenario=state['scenario'], must=state['must'], preferences=state['preferences'])
        return render_spec_result(active, catalog, spec_ranking_data)
    if state.get('spec_state'):
        state['spec_state'] = dict(state['spec_state'], price=state['budget_usd'], op=state['budget_op'],
            min_price_usd=state['min_price_usd'],min_price_op=state['min_price_op'],
            scenario=state['scenario'],must=state['must'],preferences=state['preferences'])
    backend = ranker if ranker is not None else MockRanker(catalog)
    try:
        ranked = validated_rank(backend, state, profile or {'kind':'anonymous'}, config, catalog)
    except (RequestException, TimeoutError, OSError, ValueError, KeyError, TypeError, IndexError):
        return state, reply('Recommendation service unavailable or returned invalid data. Please retry.', 'ranking_error')
    metadata = dict(release_id=ranked['release_id'], backend=ranked.get('backend','external'),
                    config=config, personalization_status=ranked['personalization_status'],
                    fallback_reason=ranked['fallback_reason'],
                    valid_feedback_count=ranked.get('valid_feedback_count', 0))
    if 'algorithm_status' in ranked:
        metadata['algorithm_status'] = ranked['algorithm_status']
    if 'executed_mode' in ranked:
        metadata['executed_mode'] = ranked['executed_mode']
    if 'ranking_request' in ranked:
        metadata['ranking_request'] = ranked['ranking_request']
    scene = ranked.get('scene')
    if scene:
        metadata.update(scene=scene, hard_eligible_count=ranked['hard_eligible_count'])
    if not ranked['items']:
        text = 'No products meet your current filters and price limits.'
        if ranked['fallback_reason'] == 'no_verified_spec_match':
            text = 'No products meet your price limits and all verified required specifications.'
        if scene and ranked['hard_eligible_count']:
            text = (f"{ranked['hard_eligible_count']} products match the required filters, but the catalog "
                    f"does not provide enough evidence to recommend any for {scene}.")
        elif ranked['eligible_count']:
            text = 'No candidates were returned for this search; the catalog contains eligible products.' 
        return state, dict(reply(text, 'no_matches'), **metadata)
    cards, rows = [], []
    filtering = ranked.get('backend') == 'filters'
    scene_evidence_label = ranked.get('scene_evidence_label')
    for item in ranked['items']:
        product = catalog['products'][item['item_id']]
        sources = [catalog['evidence'][eid] for eid in item['evidence_ids']]
        # Ordinary filtering retains raw source access. Assistant evidence is opt-in:
        # only validated model-selected supporting excerpts become recommendation evidence.
        visible = sources if filtering else []
        card = dict(product, quote=visible[0]['quote'] if visible else '',
                    evidence_id=visible[0]['evidence_id'] if visible else None, evidence=visible,
                    evidence_status='insufficient',
                    sources=item.get('sources',[]), component_scores=item.get('component_scores',{}))
        if 'ranking_trace' in item:
            card['ranking_trace'] = item['ranking_trace']
        if item.get('spec_quotes'):
            card['spec_quotes'] = item['spec_quotes']
        if scene_evidence_label:
            card['scene_evidence_label'] = scene_evidence_label
            if sources:
                card['evidence'] = [dict(sources[0], support_kind='user_match',
                    support_reason='Review evidence for ' + scene_evidence_label + '.')]
                card['evidence_status'] = 'supported'
        if sources and ranked.get('backend') == 'external' and not filtering:
            card['retrieved_excerpt'] = sources[0]
        if any(condition['field'] == 'wireless' for condition in state['must']):
            card['wireless_source'] = backend.wireless_source(product)
        if scene:
            card['scene_basis'] = item['scene_basis']
        cards.append(card)
        for source in sources:
            if scene_evidence_label:
                # Present the checked original directly for targeted scenes.
                continue
            if item.get('evidence_direction',{}).get(source['evidence_id']) == 'negative':
                continue
            if not informative(source['quote']):
                continue
            rows.append(dict(item_id=product['item_id'], evidence_id=source['evidence_id'], quote=source['quote'],
                             scope='confirmed_variant' if product['detail_asin'] else 'parent_product'))
    count = ranked['eligible_count']
    if scene:
        intro = (f"{ranked['hard_eligible_count']} products match the required filters. "
                 f"{count} have catalog indicators for {scene}. Showing {len(cards)}.")
        if config in ('text_review', 'full') and not rows:
            intro += ' No matching review excerpts were found for these results.'
    else:
        intro = f'I found {count} products meeting the available filters. Showing {len(cards)}.'
        if state['scenario'] and ranked.get('backend') == 'external':
            intro += ' These are filter matches; suitability for the requested use case has not been verified.'
    if scene_evidence_label and not any(card['evidence'] for card in cards):
        intro += ' I did not find review evidence confirming ' + scene_evidence_label + ' for these products.'
    if ranked.get('backend') == 'mock':
        intro += ' These are filter matches; personalized ordering is not connected yet.'
    recommendations = [dict(item_id=c['item_id'], reference=i,
                            reason=c['evidence'][0]['support_reason'] if scene_evidence_label and c['evidence'] else
                            'Meets the verified filters. Supporting review evidence for your preferences is not available yet.')
                       for i,c in enumerate(cards,1)]
    status = 'ok'
    evidence_diagnostics = dict(candidate_count=len(rows), selected_count=0, rejected_count=0,
                                selection_status='offline' if complete is None else 'no_candidates')
    if rows and complete is not None and not filtering:
        try:
            output = complete('explain_catalog', dict(query=state, profile=profile or {'kind':'anonymous'},
                              personalization_status=ranked['personalization_status'], evidence=rows))
            claims = output['claims']
            if not isinstance(claims,list):
                raise ValueError('Invalid claims')
            allowed = {(r['item_id'],r['evidence_id']):r for r in rows}
            generated = {}; seen=set()
            evidence_diagnostics['selection_status'] = 'selected' if claims else 'no_useful_evidence'
            for claim in claims:
                try:
                    key=(claim['item_id'],claim['evidence_id'])
                    row=allowed[key]
                    if key in seen or claim['scope'] != row['scope']:
                        raise ValueError('Citation mismatch')
                    kind=claim.get('support_kind','user_match')
                    if kind not in ('user_match','product_reference'):
                        raise ValueError('Invalid evidence kind')
                    if claim['supports_user'] is not (kind == 'user_match'):
                        raise ValueError('Evidence kind and support flag differ')
                    reason=claim['reason']
                    if not isinstance(reason,str) or not reason.strip() or len(reason.split())>45 or len(re.findall(r'[.!?]+(?:\s|$)',reason))>2:
                        raise ValueError('Invalid or overlong reason')
                    if row['scope']=='parent_product' and 'parent' not in reason.lower():
                        reason='Parent-product review: '+reason
                    if len(reason.split())>45:
                        raise ValueError('Scoped reason exceeds word limit')
                    seen.add(key)
                    generated.setdefault(row['item_id'],[]).append(dict(reason=reason,evidence_id=row['evidence_id'],support_kind=kind))
                except (ValueError,KeyError,TypeError,IndexError):
                    evidence_diagnostics['rejected_count'] += 1
            if evidence_diagnostics['rejected_count']:
                status='explanation_partial' if generated else 'explanation_fallback'
                evidence_diagnostics['selection_status']='partial' if generated else 'invalid_claims'
            for recommendation,card in zip(recommendations,cards):
                selected=generated.get(card['item_id'],[])
                if not selected:
                    continue
                recommendation['claims']=selected
                combined=' '.join(c['reason'] for c in selected)
                recommendation['reason']=combined if len(combined.split())<=45 and len(re.findall(r'[.!?]+(?:\s|$)',combined))<=2 else 'See the review excerpts below for user matches and product information, labeled separately.'
                card['evidence']=[dict(catalog['evidence'][c['evidence_id']],support_reason=c['reason'],support_kind=c['support_kind']) for c in selected]
                card['quote']=card['evidence'][0]['quote']
                card['evidence_id']=selected[0]['evidence_id']
                card['evidence_status']='supported' if any(c['support_kind']=='user_match' for c in selected) else 'reference'
                evidence_diagnostics['selected_count'] += len(selected)
        except (RequestException, TimeoutError, ValueError, KeyError, TypeError, IndexError):
            evidence_diagnostics['selection_status']='model_or_response_error'
            status='explanation_fallback'
            intro += ' Supporting review evidence could not be confirmed; showing verified filter matches only.'
    return state, dict(reply(intro,status,cards),recommendations=recommendations,
                       eligible_count=count,evidence_diagnostics=evidence_diagnostics,**metadata)
