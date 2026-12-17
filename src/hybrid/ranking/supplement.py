"""Bound A review states and structural citation checks; no network or LLM calls."""
from pathlib import Path
import copy
from .io import read_json,sha,safe_file,category_mapping,normalize_release

PRICE_LABEL='Historical parent-product price; date unknown'

def evidence_scope(product,evidence):
    owner=product['item_id']==evidence['item_id']
    text=evidence['raw_text'];start=evidence['start'];end=evidence['end']
    quote=0<=start<end<=len(text) and text[start:end]==evidence['quote']
    child=product.get('detail_asin')
    variant=None if child is None else child==evidence.get('variant_asin')
    scope='none' if not owner or not quote or variant is False else ('displayed_variant' if variant else 'parent_product_only')
    return dict(owner_match=owner,variant_match=variant,quote_match=quote,allowed_claim_scope=scope)

def display_metadata(product,state):
    state=copy.deepcopy(state)
    scope=state.get('price_scope','unknown')
    label=PRICE_LABEL if scope=='parent_product' else ('Historical price; date unknown' if product.get('price_usd') is not None else 'Price unavailable')
    method=str(state.get('method','')).lower()
    visual=state.get('image_visually_verified')
    if any(text in method for text in ['not human visual','not visually inspected','no human visual']):visual=False
    return dict(price_scope=scope,price_observed_at=state.get('price_observed_at'),
      price_applicable_to_displayed_variant=state.get('price_applicable_to_displayed_variant',False),price_label=label,
      live_price_verified=False,live_stock_verified=False,image_visually_verified=visual,verification=state)

def verify_supplement(root,expected_sha256=None):
    root=Path(root);folder=root/'supplement';path=folder/'supplement_manifest.json';m=read_json(path)
    if expected_sha256 and sha(path)!=expected_sha256:raise ValueError('supplement manifest digest mismatch')
    release=normalize_release(read_json(root/'release.json'));base=release.get('upstream_data_release_id',release['release_id'])
    if m['base_release_id']!=base or m['base_catalog_manifest_sha256']!=sha(root/'catalog/manifest.json'):
        raise ValueError('supplement/catalog release mismatch')
    if m['category_mapping_version']!=category_mapping(root/'catalog')['version']:raise ValueError('supplement taxonomy mismatch')
    seen=set()
    for f in m['files']:
        if f['path'] in seen:raise ValueError('duplicate supplement path')
        seen.add(f['path']);p=safe_file(folder,f['path'])
        if not p.is_file() or p.stat().st_size!=f['bytes'] or sha(p)!=f['sha256']:raise ValueError('supplement file checksum mismatch: '+f['path'])
    status=read_json(folder/'audit/verification_status.json')
    if status['release_id']!=m['base_release_id']:raise ValueError('verification state version mismatch')
    states={s['item_id']:s for s in status['records']}
    if len(states)!=len(status['records']):raise ValueError('duplicate verification state')
    dimensions=read_json(folder/'audit/status_mapping.json')['dimensions']
    for state in states.values():
        for key,allowed in dimensions.items():
            if state.get(key) not in allowed:raise ValueError('unrecognized verification status')
        if state.get('price_scope')=='parent_product' and state.get('price_applicable_to_displayed_variant'):
            raise ValueError('parent price mislabeled as displayed-variant price')
    return m,states
