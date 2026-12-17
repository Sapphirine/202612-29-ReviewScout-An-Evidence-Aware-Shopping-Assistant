"""A-only transformations implementing EXECUTION_GUIDE and G1 table semantics."""
import hashlib
import json
import math
import re

def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def clean_price(value):
    if isinstance(value,bool): return None
    if isinstance(value,str):
        value=value.strip()
        if not re.fullmatch(r'\$?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?',value): return None
        value=value.replace('$','').replace(',','')
    try:
        x=float(value)
        return x if math.isfinite(x) and x>=0 else None
    except (ValueError,TypeError): return None

def flatten(x):
    if x is None:return ''
    if isinstance(x,dict):return ' '.join(f'{k}: {flatten(v)}' for k,v in sorted(x.items()))
    if isinstance(x,list):return ' '.join(flatten(v) for v in x)
    return str(x)

def classify(raw):
    title=str(raw.get('title') or '').lower()
    cats=flatten(raw.get('categories')).lower()
    # Exclude accessories and adjacent product classes before positive matching.
    accessory=r'keycaps?|keyboard (?:cover|skin|protector|stand|brush)|ear\s*(?:tips?|hooks?|pads?)|replacement (?:keyboard|cable)|charging case (?:for|compatible)|case (?:for|compatible|fit|with)|cleaner|cleaning kit|keyboard case|keyboard folio|replacement.*(?:tips|caps)|trackpoint|stickers?|travel case|case pouch|folio case'
    accessory_match=re.search(accessory,title)
    # Actual earbuds often include charging cases and spare tips; those are bundles,
    # not standalone accessories when the product title leads with the earbuds.
    actual_earbuds=re.search(r'earbuds?|earphones?|in[- ]ear',title)
    if accessory_match and not (actual_earbuds and actual_earbuds.start()<accessory_match.start() and re.search(r'with.*(?:case|tips)',title)):
        return None,'accessory_or_case'
    if re.search(r'keyboard (?:pcb|module|mat|cable)|(?:pcb|modular).*?(?:foam|dampener)|stabilizer set|switch puller|foot (?:switch|pedal)|workstation keyboard|arranger|battery replacement|earphone.*?(?:upgrade )?cable|charger.*?(?:cable|cord)|charging.*?(?:cable|cord)|music beanie|cassette player|car stereo|sleep headphones|sleeping headphones|eye mask|amplifier bluetooth|earbuds hook',title):return None,'component_or_adjacent_product'
    if re.search(r'\bswitch\b',title) and not re.search(r'\bkeyboard\b',title):return None,'standalone_switch'
    if re.search(r'(?:new )?laptop(?:/notebook)? keyboard|keyboard replacement|powerbook keyboard|keyboard for (?:lenovo|compaq|dell inspiron)|hp g\d+.*keyboard',title):return None,'replacement_or_standalone_keypad'
    if re.search(r'numeric keypad|numpad',title) and not re.search(r'keyboard|full[- ]size',title):return None,'standalone_keypad'
    if re.search(r'wireless numeric keypad.*portable',title):return None,'standalone_keypad'
    if any(s in cats for s in ['keyboard skins','keyboard covers','replacement keyboards','earbud headphone accessories']):return None,'accessory_category'
    leaves={str(c).lower() for c in (raw.get('categories') or [])}
    if leaves & {'keyboards','keyboard & mouse combos','computer keyboards'}:
        if re.search(r'\b(?:laptop pc|desktop tower|mp3 player|macbook.*case|tablet case)\b',title):return None,'adjacent_product'
        return 'keyboard','category_and_title'
    if re.search(r'bone conduction|open[- ]ear|mp3 player',title):return None,'outside_in_ear_scope'
    if re.search(r'earbuds?|earphones?|in[- ]ear',title) and re.search(r'wireless|bluetooth|wire-free',title):
        if re.search(r'smartwatch|watch bundle|headband',title):return None,'accessory_or_bundle'
        return 'earbuds','wireless_in_ear_title'
    return None,'outside_initial_scope'

def product(raw, verified=None, scope='initial'):
    pid=str(raw.get('parent_asin') or '')
    if scope=='electronics':
        from .taxonomy import classify_electronics
        category,reason=classify_electronics(raw)
    else:category,reason=classify(raw)
    audit=dict(item_id=pid,title=str(raw.get('title') or ''),category=category,selection_reason=reason)
    audit['source_categories']=raw.get('categories') or []
    if not pid or not category:return None,audit
    title=str(raw.get('title') or '').strip()
    if not title:return None,{**audit,'selection_reason':'missing_title'}
    attributes={}
    fields=[('title',title)]+[(f'features[{i}]',str(t)) for i,t in enumerate(raw.get('features') or [])]
    for field,text in fields:
        if category=='keyboard':
            negative=bool(re.search(r'without (?:a )?(?:number pad|numeric keypad)|tenkeyless|no (?:number pad|numeric keypad)',text,re.I))
            positive=bool(re.search(r'number pad|numeric keypad|numpad',text,re.I))
            if negative or positive:
                value=not negative
                previous=attributes.get('number_pad')
                if previous and previous['value']!=value:
                    attributes={}; audit['attribute_conflict']=True;break
                attributes['number_pad']=dict(value=value,source_field=field,source_text=text)
    # A parent key or one observed review variant is NOT proof of a display model.
    verified=verified or {}
    variant=verified.get(pid)
    detail=variant['detail_asin'] if variant else None
    main=next((x for x in (raw.get('images') or []) if isinstance(x,dict) and x.get('variant')=='MAIN'),{})
    image=main.get('hi_res') or main.get('large')
    if image and not str(image).startswith(('https://','http://')):image=None
    if variant:
        details=raw.get('details') or {}
        actual={'expected_model':details.get('Item model number') or details.get('Model Name'),'expected_color':details.get('Color'),'expected_image_url':image}
        for key,value in actual.items():
            if key in variant and variant[key]!=value:raise ValueError('Stale verified variant binding: '+pid+' '+key)
        if variant.get('display_image_url'):
            if not variant['display_image_url'].startswith('https://m.media-amazon.com/images/I/'):raise ValueError('Untrusted display image URL')
            image=variant['display_image_url']
    audit.update(variant_status='verified' if variant else 'unverified',variant_basis=variant.get('basis') if variant else None,image_status=variant.get('image_status','metadata_MAIN_unchecked') if variant else ('metadata_MAIN_unchecked' if image else 'missing'),link_status=variant.get('link_status','model_verified_availability_unchecked') if variant else 'hidden_unverified_model')
    safe_details={k:v for k,v in (raw.get('details') or {}).items() if k in ['Brand','Manufacturer','Item model number','Model Name','Color','Form Factor','Keyboard Description','Style','Compatible Devices']}
    p=dict(item_id=pid,category=category,title=title,product_text=' '.join(filter(None,[title,flatten(raw.get('features')),flatten(raw.get('description')),flatten(safe_details)])),price_usd=clean_price(raw.get('price')),detail_asin=detail,image_url=image,product_url=f'https://www.amazon.com/dp/{detail}' if detail else None,attributes=attributes)
    return p,audit

def review_key(raw):
    return 'r_'+digest({k:raw.get(k) for k in ['user_id','parent_asin','asin','rating','timestamp','title','text']})

def evidence(raw,max_chars=600):
    text=raw.get('text')
    if not isinstance(text,str) or not text.strip():return []
    rid=review_key(raw);result=[]
    # Character offsets always reference unmodified raw text, including Unicode.
    for m in re.finditer(r'[^.!?\n]+(?:[.!?]+|\n|$)',text):
        a,b=m.span()
        while a<b:
            end=min(b,a+max_chars)
            if text[a:end].strip():
                result.append(dict(evidence_id='e_'+digest([rid,a,end]),review_id=rid,item_id=str(raw['parent_asin']),variant_asin=raw.get('asin') or None,timestamp_ms=int(raw['timestamp']),raw_text=text,start=a,end=end,quote=text[a:end]))
            a=end
    return result

def normalize_rating(raw):
    try:
        rating=float(raw['rating']);ts=int(raw['timestamp'])
        if isinstance(raw['rating'],bool) or not math.isfinite(rating) or not 1<=rating<=5 or ts<=0:return None
        if not raw.get('user_id') or not raw.get('parent_asin'):return None
    except (KeyError,TypeError,ValueError,OverflowError):return None
    return dict(user_id='u_'+digest(['amazon2023',str(raw['user_id'])]),item_id=str(raw['parent_asin']),rating=rating,timestamp_ms=ts,stable_key=review_key(raw))

def split_ratings(rows,train_end,valid_end,cold_fraction=.2,seed=42):
    if train_end>=valid_end or not 0<=cold_fraction<1:raise ValueError('Invalid split configuration')
    latest={}
    for r in rows:
        window=0 if r['timestamp_ms']<train_end else 1 if r['timestamp_ms']<valid_end else 2
        key=(window,r['user_id'],r['item_id'])
        if key not in latest or (r['timestamp_ms'],r['stable_key'])>(latest[key]['timestamp_ms'],latest[key]['stable_key']):latest[key]=r
    train=[r for (w,_,_),r in latest.items() if w==0]
    users=sorted({r['user_id'] for r in train})
    cold=sorted(u for u in users if int(digest([seed,u])[:16],16)/2**64<cold_fraction)
    cold_set=set(cold)
    fit=[r for r in train if r['user_id'] not in cold_set]
    mapping=[]
    for kind,field in [('user','user_id'),('item','item_id')]:
        mapping.extend(dict(kind=kind,external_id=x,int_id=i) for i,x in enumerate(sorted({r[field] for r in fit})))
    ratings=[{k:r[k] for k in ['user_id','item_id','rating','timestamp_ms']} for r in sorted(latest.values(),key=lambda r:(r['timestamp_ms'],r['user_id'],r['item_id']))]
    split=dict(train_end_ms_exclusive=train_end,valid_end_ms_exclusive=valid_end,time_unit='UTC milliseconds',intervals=dict(train='timestamp_ms < train_end_ms_exclusive',valid='train_end_ms_exclusive <= timestamp_ms < valid_end_ms_exclusive',test='timestamp_ms >= valid_end_ms_exclusive'),cold_user_ids=cold,cold_selection_seed=seed,cold_fraction=cold_fraction,cold_selection='hash threshold among training-window users only; exclude ALL listed users from ALS fitting',mapping_scope='only non-cold training-window users/items; unknown held-out IDs intentionally absent',deduplication='latest user-item within each time window; tie resolved by maximum stable raw-record hash',rows=dict(train=sum(r['timestamp_ms']<train_end for r in ratings),valid=sum(train_end<=r['timestamp_ms']<valid_end for r in ratings),test=sum(r['timestamp_ms']>=valid_end for r in ratings)),fit_rows=len(fit),user_id_policy='SHA256 of namespaced original ID; pseudonymous, not reversible mapping')
    return ratings,mapping,split
