"""Route deterministic Demo intents into the common catalog state updater."""
import re

from electronics import respond
from spec_dialogue import CATEGORIES, demo_price_patch, handle, price_update, replacement_price


PRODUCTS = {
    **CATEGORIES,
    'computers': r'computers?|laptops?|desktops?|notebooks?|pcs?',
    'cameras': r'cameras?',
    'television_video': r'televisions?|tvs?',
    'wearables': r'wearables?|smartwatch(?:es)?',
    'gps': r'gps',
}
SIMPLE_SEARCH = re.compile(
    r'\s*(?:please\s+)?(?:find(?: me)?|show(?: me)?|switch to|search for)\s+'
    r'(?:(?:a|an|some)\s+)?(?P<product>' + '|'.join(
        '(?:'+pattern+')' for pattern in PRODUCTS.values()
    ) + r')\s+(?P<price>.+?)\s*[.!]?\s*', re.I)
SEARCH_START = re.compile(r"^\s*(?:(?:please|actually)[, ]+)?(?:find|show|search for|look for|looking for|switch to|new search for|i['’]d like|i['’]m after|i['’]m looking for|could you (?:find|show))\b", re.I)
KEEP = re.compile(r'\b(?:keep|retain|reuse)\s+(?:only\s+)?(?:(?:the|my|same|previous|original)\s+)*(budget|price range|model|use case|preferences|specifications|requirements|number pad)\b', re.I)


def retained_fields(message, previous, category):
    if not previous:
        return {}
    requested = {m.group(1).lower() for m in KEEP.finditer(message)}
    result = {}
    if requested & {'budget','price range'}:
        result.update({k:previous.get(k) for k in ('budget_usd','budget_op','min_price_usd','min_price_op')})
    if category == previous.get('category'):
        for phrase,key in (('model','required_model'),('use case','scenario'),('preferences','preferences')):
            if phrase in requested and key in previous:
                result[key] = previous[key]
        if requested & {'specifications','requirements'}:
            result.update({k:previous[k] for k in ('must','spec_state','unsupported_requirements') if k in previous})
        elif 'number pad' in requested:
            result['must'] = [c for c in previous.get('must',[]) if c['field']=='number_pad']
        if 'preferences' in requested and 'spec_state' not in result:
            old_spec = previous.get('spec_state') or {}
            soft = {k:v for k,v in old_spec.get('features',{}).items() if v == 'preference'}
            if soft:
                result['spec_state'] = dict(old_spec, features=soft, must=[])
    return result


def route(message, previous, catalog, complete, *, query_patch=None, fallback_patch=None, **options):
    state = previous
    spec = None
    if query_patch is None:
        if previous and re.fullmatch(r'\s*(?:(?:something|anything|a bit|a little)\s+)?cheaper(?:\s*,?\s*maybe)?[.!?]?\s*',message,re.I):
            return previous, dict(status='clarification', cards=[],
                                  explanation='What new maximum price would you like?')
        named = {k for k,v in PRODUCTS.items() if re.search(r'(?<!\w)(?:'+v+r')(?!\w)',message,re.I)}
        new_category = next(iter(named)) if SEARCH_START.search(message) and len(named)==1 else None
        if new_category is not None:
            state = dict(category=new_category,must=[],preferences=[],scenario='',unsupported_requirements=[])
            state.update(retained_fields(message,previous,new_category))
        spec_text = re.sub(r'(?:,\s*(?:and\s+)?|\band\b\s*)'+KEEP.pattern+r'\s*[.!]?\s*$', '', message, flags=re.I) if new_category else message
        search = SIMPLE_SEARCH.fullmatch(spec_text)
        price = demo_price_patch(search['price']) if search else {}
        # Only take the shortcut if the tail contains nothing but a supported price expression.
        if search and price and (replacement_price(search['price']) or
                                 re.fullmatch(r'(?:with )?no (?:price limit|budget)',search['price'],re.I)):
            category = next((k for k,v in PRODUCTS.items() if re.fullmatch(v,search['product'],re.I)),None)
            if category in catalog['categories']:
                query_patch = dict(category=category, **price)
        if query_patch is None and not new_category and previous and previous.get('category') and not previous.get('pending_budget'):
            query_patch = price_update(message,previous)
        if query_patch is None:
            # Retention is already applied to the draft; do not parse it as a new requirement.
            outcome = handle(spec_text, state, catalog, None, unified=True)
            if outcome is not None:
                proposed, reply = outcome
                if reply is not None:
                    return outcome
                spec = proposed['spec_state']
                query_patch = {k:proposed.get(k) for k in ('category','budget_usd','budget_op',
                    'min_price_usd','min_price_op','preferences','scenario','unsupported_requirements')}
        if query_patch is None and not new_category and fallback_patch and previous and previous.get('category') and not previous.get('pending_budget'):
            query_patch = fallback_patch(message,previous)
    result = respond(message,state,catalog,complete,query_patch=query_patch,verified_spec=spec,**options)
    if state is not previous and result[1]['status'] in ('unavailable','model_error','price_conflict','ranking_error','clarification'):
        return previous,result[1]
    return result
