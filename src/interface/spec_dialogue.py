import re, json, math, os
import requests
from router import MODEL
import sys
from pathlib import Path

fold=r'\bfold(?:s|ed|able|ing)?\b|\bcompact\s+for\s+(?:travel|transport|portability)\b'
noise=r'\bactive noise cancel(?:l?ing|l?ation)\b|\bpassive noise isolat\w*\b|\bnoise[- ]isolat(?:ing|ion)\b.{0,50}\b(?:blocks?|reduc\w*)\b|\bblocks?\b.{0,30}\b(?:ambient|external|background) noise\b'
call=r'\b(?:call center|zoom|teams|skype|conferenc\w*|hands[- ]free calls?|phone calls?|voice calls?)\b'
mic=r'\b(?:mic|microphone)\b'
mute=r'\bboom mic(?:rophone)?\b|\bmute (?:button|switch|control)\b.{0,28}\b(?:mic|microphone|voice|call)\b|\b(?:mic|microphone)\b.{0,28}\b(?:mute button|mute switch|mute control|can be muted)\b|\bmute your voice during the call\b'
water=r'\b(?:water|sweat)[ -]?(?:proof|resistan[ct]\w*)\b|\bIP(?:X[1-9]|[1-6][1-9])\b'
requirement={
 'E01':('preference',[fold]),
 'E02':('preference',[noise]),
 'E03':('required',[mute]),
 'E04':('preference',[call,mic]),
 'E05':('required',[water]),
 'E06':('preference',[r'\bear[ -]?hooks?\b|\bear[ -]?wings?\b|\bwingtips?\b']),
 'E07':('preference',[noise]),
 'E08':('preference',[call,mic]),
 'E09':('preference',[r'\b(?:quiet|silent|low[ -]noise)\b.{0,30}\b(?:typ(?:ing|e)|keys?|keystrokes?|keyboard|switches)\b|\b(?:keys?|switches)\b.{0,18}\b(?:noise reduced|silent|quiet)\b']),
 'E10':('required',[r'\b(?:backlit|illuminated|backlight|RGB lighting)\b.{0,28}\b(?:keys?|keyboard|keycaps?)\b|\b(?:keys?|keyboard|keycaps?)\b.{0,25}\b(?:backlit|backlight|illuminated|backlighting)\b']),
 'E11':('required',[r'\bmechanical\s+(?:key\s*)?switch(?:es)?\b']),
 'E12':('required',[r'\bbluetooth\s*(?:[345]\.\d+|connection|connectivity|keyboard|wireless)\b|\bbluetooth\b.{0,24}\b(?:pairing|wirelessly|enabled)\b']),
 'E13':('preference',[r'\bbluetooth\b',r'\b(?:built[ -]in|internal)\b.{0,40}\brechargeable\b.{0,30}\bbattery\b|\brechargeable\b.{0,35}\b(?:built[ -]in|internal)\b.{0,40}\bbattery\b']),
 'E14':('required',[water]),
 'E15':('required',[r'\bwi[ -]?fi\s*6(?:e)?\b|\b802\.11ax\b']),
 'E16':('required',[r'\bmesh\s+(?:wi[ -]?fi\s+)?(?:system|router|node|satellite)\b|\borbi\b.{0,35}\b(?:add[ -]on satellite|mesh satellite)\b']),
 'E17':('required',[r'\bIPS\b.{0,25}\b(?:monitor|panel|display|screen)\b|\b(?:panel|display|monitor|screen)\b.{0,22}\bIPS\b']),
 'E18':('required',[r'\b(?:external|portable)\b.{0,28}\b(?:SSD|solid state drive)\b|\b(?:SSD|solid state drive)\b.{0,22}\b(?:external|portable)\b']),
}
NEG=re.compile(r"\b(?:not|no|without|doesn.t|does not|don.t|do not|non[- ])\b\s*(?:an?\s+|the\s+|any\s+|support(?:s|ed)?\s+|include(?:s|d)?\s+|have\s+){0,3}$",re.I)
INCOMPATIBLE=re.compile(r'\b(?:requires?|designed for use with|compatible with|for use with|not compatible with)\s*(?:an?\s+|the\s+)?$',re.I)
spec_patterns={k:(kind,[re.compile(x,re.I) for x in pats]) for k,(kind,pats) in requirement.items()}

def sections(product):
    yield 'title',product['title']
    for line in re.split(r'<[^>]+>|[\r\n]+|(?<=[!?])\s+|(?<=\.)\s+(?=[A-Z])',product.get('product_text') or ''):
        if line.strip():
            yield 'product_text',line.strip()

def proof(product,patterns,task):
    matches=[]
    for pattern in patterns:
        found=None
        for field,text in sections(product):
            for m in pattern.finditer(text):
                left=text[max(0,m.start()-72):m.start()]
                if NEG.search(left) or re.search(r'\bnot\s+compatible\s+with\b',left,re.I):
                    continue
                if task=='E15' and (INCOMPATIBLE.search(left) or re.search(r'\b(?:wi[ -]?fi\s+extender|ethernet switch)\b',product['title'],re.I)
                                     and not re.search(r'\bwi[ -]?fi\s*6(?:e)?\b|\b802\.11ax\b',product['title'],re.I)):
                    continue
                if task=='E18' and re.search(r'\b(?:enclosure|dock|adapter|case)\b',product['title'],re.I) and not re.search(r'\b(?:SSD included|with\s+\d+\s*(?:TB|GB)\s+SSD)\b',product['title'],re.I):
                    continue
                lo,hi=(0,len(text)) if len(text)<=280 else (max(0,m.start()-55),min(len(text),m.end()+85))
                if lo:
                    lo=text.find(' ',lo,m.start())+1 or lo
                if hi<len(text):
                    end=text.rfind(' ',m.end(),hi)
                    hi=end if end>m.end() else hi
                found=dict(field=field,quote=text[lo:hi].strip(),match=m.group())
                break
            if found:
                break
        matches.append(found)
    return [x for x in matches if x],all(matches)

def state(category,price,op,mode):
    wifi=category=='networking'
    return dict(category=category,price=price,op=op,scenario='' if wifi else 'calls',features={'wifi6' if wifi else 'mic_mute_or_boom':mode})
w=state('networking',115,'lt','required')
ws=state('networking',115,'lt','preference')
h=state('headphones',95,'lt','required')
schema=dict(type='object',additionalProperties=False,required=['action','category','price','op','scenario','feature','mode','quote'],properties={
'action':{'enum':['start','budget','soften','ask']},'category':{'enum':['headphones','networking',None]},'price':{'type':['number','null']},
'op':{'enum':['lt','lte',None]},'scenario':{'enum':['','calls',None]},'feature':{'enum':['wifi6','mic_mute_or_boom',None]},
'mode':{'enum':['required','preference',None]},'quote':{'type':'string'}})
prompt="""Shopping agent for two catalog use cases: networking equipment with Wi-Fi 6/802.11ax and meeting headphones with boom microphone OR microphone mute. Read active_state, pending_messages and latest. Output a proposed state change. When no active state, start only if category, budget amount and boundary, scenario, feature and strength can be determined from latest plus unresolved pending messages. If missing, ask and do not guess. On subsequent turns 'budget' changes only amount and boundary, 'soften' changes only the existing feature to preference. Use null for all inactive fields on budget and soften except feature and mode for soften. 'ask' on uncertainty about what to change or by how much; all fields null for ask. Decode spelled-out dollar amounts. Strictly below is lt; maximum is lte. A deal-breaker means required. The headset scenario is calls when for meetings; networking scenario is empty string. For an update, quote the exact supporting phrase in latest. For a start quote the latest phrase that supplies the budget. Do not invent new requirements. Output JSON only."""
NUMBERS=dict(zip("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(),range(20)))
NUMBERS.update(dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(),range(20,100,10))))
def amount(text):
    if text[0].isdigit(): return float(text)
    total=part=0
    for word in text.lower().replace('-',' ').split():
        if word in NUMBERS: part+=NUMBERS[word]
        elif word=='hundred': part*=100
        elif word=='thousand': total+=part*1000;part=0
    return total+part

number=r'(?:\d+(?:\.\d{1,2})?(?!\d|\.\d)|(?:'+ '|'.join(NUMBERS)+r'|hundred|thousand)(?:[ -](?:'+ '|'.join(NUMBERS)+r'|hundred|thousand))*)'
budget_pattern=re.compile(r'(?P<op>strictly below|less than|under|below|no more than|at most|up to|the most i can pay is|maximum(?: of)?)\s*(?:\$(?P<symbol>'+number+r')|(?P<words>'+number+r')\s+dollars?(?:\s+and\s+(?P<cents>'+number+r')\s+cents?)?)',re.I)
def read_budget(text):
    m=list(budget_pattern.finditer(text))
    if len(m)!=1 or re.search(r'\bor\s+\$?\d',text,re.I): return None
    b=m[0]
    return dict(price=amount(b['symbol'] or b['words'])+amount(b['cents'] or '0')/100,
                op='lt' if b['op'].lower() in ('strictly below','less than','under','below') else 'lte',quote=b[0])

class ParseUnavailable(ValueError):
    pass


def parse(active,pending,latest):
    explicit=read_budget(latest)
    if active is None and explicit is None and not any(read_budget(x) for x in pending):
        return {'action':'ask','reason':'missing_or_ambiguous_budget'}
    r=requests.post('https://openrouter.ai/api/v1/chat/completions',headers={'Authorization':'Bearer '+os.environ['OPENROUTER_API_KEY']},json={
    'model':MODEL,'temperature':0,'max_tokens':850,'response_format':{'type':'json_schema','json_schema':{'name':'search_patch','strict':True,'schema':schema}},
    'messages':[{'role':'system','content':prompt},{'role':'user','content':json.dumps(dict(active_state=active,pending_messages=pending,latest=latest,verified_budget=explicit))}]},timeout=(8,40))
    r.raise_for_status()
    raw=r.json()['choices'][0]['message']['content']
    try:
        patch=json.loads(raw) if isinstance(raw,str) else {}
    except ValueError:
        patch={}
    if not isinstance(patch, dict) or not patch:
        raise ParseUnavailable('The model returned no usable update.')
    quote = patch.get('quote')
    if active and patch.get('action') == 'ask' and isinstance(quote, str) and quote.strip():
        if quote not in latest and any(quote in earlier for earlier in pending):
            raise ParseUnavailable('The model answered a prior clarification turn.')

    if active is None and explicit:
        # Anchor the budget to the text even if the LLM drops it. Apply only
        # after the remaining fields pass the normal state validator.
        patch.update(explicit)
        context=' '.join(pending+[latest])
        if re.search(r'802\.11ax|wi.fi 6',context,re.I) and re.search(r'cannot use anything without|deal.breaker|only show|non.negotiable',context,re.I):
            patch.update(action='start',category='networking',scenario='',feature='wifi6',mode='required')
        elif re.search(r'boom mic|microphone mute|mic mute',context,re.I) and re.search(r'meeting|conference calls',context,re.I):
            patch.update(action='start',category='headphones',scenario='calls',feature='mic_mute_or_boom',mode='required')
    if active and patch.get('action')=='soften' and patch.get('price') is None and patch.get('op') is None:
        quote=patch.get('quote') or ''
        required=[key for key,val in active['features'].items() if val=='required']
        if (len(required)==1 and patch.get('field') in (None,required[0])
            and quote and quote in latest and re.search(r'live without|optional|bonus|prefer|nice.to.have|not required',quote,re.I)
            and patch.get('category') in (None,active['category']) and patch.get('scenario') in (None,active['scenario'])):
            return dict(action='soften',price=None,op=None,category=None,scenario=None,feature=required[0],mode='preference',quote=quote)
    if active and patch.get('action')=='budget':
        quote=patch.get('quote') or ''
        verified=read_budget(latest)
        if not verified and quote and quote in latest and re.search(r'is the most i can spend',quote,re.I):
            verified=read_budget('up to '+re.split(r'\s+is the most i can spend',quote,flags=re.I)[0])
        if verified and patch.get('feature') is None and patch.get('category') in (None,active['category']) and patch.get('scenario') in (None,active['scenario']):
            return dict(action='budget',price=verified['price'],op=verified['op'],category=None,scenario=None,feature=None,mode=None,quote=verified['quote'] if verified['quote'] in latest else quote)
    return patch or {'action':'ask'}

def apply(active,p,text):
    a=p['action']
    if a=='ask': return None
    if not p['quote'].strip() or p['quote'] not in text:
        return None
    fields={k for k in ('category','price','op','scenario','feature','mode') if p[k] is not None}
    budget=type(p['price']) in (int,float) and math.isfinite(p['price']) and p['price']>=0 and p['op'] in ('lt','lte')
    if a=='start' and active is None and len(fields)==6 and budget and p['mode'] in ('required','preference'):
        valid=(p['category'],p['scenario'],p['feature']) in [('networking','','wifi6'),('headphones','calls','mic_mute_or_boom')]
        if valid: return state(p['category'],p['price'],p['op'],p['mode'])
    if active is not None:
        if a=='budget' and fields=={'price','op'} and budget:
            return dict(active,price=p['price'],op=p['op'])
        if a=='soften' and fields=={'feature','mode'} and p['mode']=='preference' and active['features'].get(p['feature'])=='required':
            return dict(active,features={**active['features'],p['feature']:'preference'})
    return None


REACTION_FIELDS={'wifi6':'E15','mic_mute_or_boom':'E03'}
FIELDS={'wifi6':'Wi-Fi 6','mic_mute_or_boom':'boom microphone or microphone mute'}
def search(state, catalog, core, index, popularity):
    q=dict(category=state['category'],budget_usd=state['price'],budget_op=state['op'],min_price_usd=state.get('min_price_usd'),min_price_op=state.get('min_price_op'),
           scenario=state['scenario'],must=state.get('must',[]),preferences=state.get('preferences',[]))
    features=state['features']
    pool={}
    confirmed=0
    for i,p in catalog['products'].items():
        if any(v!='satisfied' for v in core.checks(p,q).values()):
            continue
        matches={f:proof(p,spec_patterns[REACTION_FIELDS[f]][1],REACTION_FIELDS[f]) for f in features}
        if any(mode=='required' and not matches[f][1] for f,mode in features.items()):
            continue
        score=sum(matches[f][1] for f in features)
        confirmed+=bool(score)
        pool[i]=dict(id=i,score=score,quotes=[e['quote'] for quotes,ok in matches.values() if ok for e in quotes])
    bm=index.scores(' '.join([state['category'],state['scenario'],*(FIELDS[f] for f in features),*q['preferences']]))
    ordered=sorted(pool,key=lambda i:(-pool[i]['score'],-bm.get(i,0),-popularity.get(i,0),i))
    return dict(eligible=len(pool), preference_unconfirmed=not confirmed and 'preference' in features.values(),
                cards=[pool[i] for i in ordered[:3]])


# Catalog claim rules reused from the Electronics evaluation.
EXTRA = {
 'quiet_typing': ('E09','quiet typing',r'\b(?:quiet|silent|low.noise)\b',('keyboard',)),
 'backlit_keys': ('E10','backlit keys',r'backli[gt]|illuminated keys',('keyboard',)),
 'mechanical_switches': ('E11','mechanical switches',r'\bmechanical\b',('keyboard',)),
 'bluetooth_keyboard': ('E12','Bluetooth',r'\bbluetooth\b',('keyboard',)),
 'ips_panel': ('E17','IPS panel',r'\bips\b',('monitors',)),
 'external_ssd': ('E18','external SSD',r'\b(?:external|portable)\s+(?:ssd|solid.state drive)\b',('storage',)),
 'mesh_wifi': ('E16','mesh Wi-Fi',r'\bmesh\b',('networking',)),
 'rechargeable_bluetooth': ('E13','Bluetooth and rechargeable battery',r'(?=.*bluetooth)(?=.*rechargeable)',('speakers',)),
 'water_resistance': ('E14','water resistance',r'waterproof|water.resistan|sweat.resistan|\bipx[1-9]',('speakers','earbuds')),
 'secure_fit': ('E06','ear hooks or wings',r'ear.hooks?|ear.wings?|wingtips?',('earbuds',)),
 'noise_isolation': ('E02','noise cancellation or isolation',r'\banc\b|noise.cancel|noise.isolat',('headphones','earbuds')),
 'portable_fold': ('E01','foldable design',r'\bfold(?:able|ing|s)?\b',('headphones',)),
}
REACTION_FIELDS.update({k:v[0] for k,v in EXTRA.items()})
FIELDS.update({k:v[1] for k,v in EXTRA.items()})


def catalog_feature_matches(product, features):
    matches = {}
    for feature in features:
        task = REACTION_FIELDS[feature]
        rows, verified = proof(product,spec_patterns[task][1],task)
        if verified:
            matches[feature] = [row['quote'] for row in rows]
    return matches
CATEGORIES={'keyboard':r'keyboard','monitors':r'monitor|display','storage':r'\bssd\b|storage|solid.state drive',
 'networking':r'network|router|mesh','speakers':r'speaker','earbuds':r'earbuds?', 'headphones':r'headphones?|headset'}
SOFT=re.compile(r'\b(?:prefer\w*|ideally|bonus|optional|nice.to.have|not required|best if)\b',re.I)
HARD=re.compile(r'\b(?:must|require\w*|only|mandatory|non.negotiable|has to|need)\b',re.I)

NUMBER_PAD = re.compile(r'\b(?:number pad|numeric keypad|numpad)\b', re.I)


def number_pad_update(clause):
    if not NUMBER_PAD.search(clause):
        return {}
    if re.match(r'(?:please )?(?:remove|drop|clear)\b', clause, re.I):
        return {'number_pad': None}
    if SOFT.search(clause):
        return {}
    if re.search(r'\b(?:without|no|must not have|do not want)\b', clause, re.I):
        return {'number_pad': False}
    if HARD.search(clause):
        return {'number_pad': True}
    return {}


def update_number_pad(state, value):
    conditions = [condition for condition in state.get('must', [])
                  if condition['field'] != 'number_pad']
    if value is not None:
        conditions.append({'field': 'number_pad', 'value': value, 'op': 'eq'})
    state['must'] = conditions


def extra_update(message, previous, active, pending, configured, *, unified=False):
    context=' '.join([*pending,message])
    prior=(active or {}).get('category') or previous.get('category')
    category=next((k for k,pattern in CATEGORIES.items() if re.search(pattern,context,re.I)),prior)
    hits=[k for k,(_,_,pattern,cats) in EXTRA.items() if category in cats and re.search(pattern,context,re.I)]
    if not hits and not (active and set(active['features']) & EXTRA.keys()):
        return False,None
    budget=read_budget(message)
    old=active or dict(category=prior,price=previous.get('budget_usd'),op=previous.get('budget_op'),
        scenario=previous.get('scenario',''),features={},must=previous.get('must',[]),preferences=previous.get('preferences',[]),
        min_price_usd=previous.get('min_price_usd'),min_price_op=previous.get('min_price_op'))
    if old['category'] and old['category']!=category:
        old=dict(category=category,price=None,op=None,scenario='',features={})
    new=dict(old,category=category,features=dict(old['features']))
    bounds = demo_price_patch(message) if unified else {}
    if re.search(r'\b(?:budget|price limit|cheaper)\b',message,re.I) and not (budget or bounds) and not re.search(r'\b(?:same|keep|unchanged)\b',message,re.I):
        return True,None
    if budget and not unified:
        new.update(price=budget['price'],op=budget['op'])
    if bounds:
        new.update(price=bounds.get('budget_usd',new['price']),op=bounds.get('budget_op',new['op']))
        new.update({k:v for k,v in bounds.items() if k.startswith('min_price')})
    if new['price'] is None and not unified:
        return True,None
    if hits:
        spec_context = re.sub(r'\b(?:without|no|must not have|do not want)\s+(?:a\s+)?'+NUMBER_PAD.pattern, '', context, flags=re.I) if unified else context
        if re.search(r'\b(?:must not|do not want|without|exclude)\b',spec_context,re.I):
            return True,None
        if len(hits) == 1:
            clause = spec_context
            if unified:
                clauses = re.split(r'[,;]|\band\b',spec_context,flags=re.I)
                clause = next((c for c in clauses if re.search(EXTRA[hits[0]][2],c,re.I)),spec_context)
            explicit = re.search(r'\b(?:must|required|require|only|mandatory|non.negotiable|has to)\b', clause,re.I)
            new['features'][hits[0]] = ('preference' if SOFT.search(clause) or (unified and not explicit)
                                        else 'required')
        else:
            # Bind strength to the feature in each independent clause.
            clauses = re.split(r'[,;]|\band\b|\.(?=\s|$)', context, flags=re.I)
            strengths = {}
            for clause in clauses:
                matches = [key for key in hits if re.search(EXTRA[key][2], clause, re.I)]
                if not matches:
                    continue
                soft, hard = bool(SOFT.search(clause)), bool(HARD.search(clause))
                if len(matches) != 1 or (soft == hard and (not unified or soft)) or matches[0] in strengths:
                    return True, None
                strengths[matches[0]] = 'required' if hard else 'preference'
            if strengths.keys() != set(hits):
                return True, None
            new['features'].update(strengths)
    elif SOFT.search(message) and len(new['features'])==1:
        new['features'][next(iter(new['features']))]='preference'
    elif not budget:
        return True,None
    if category == 'keyboard' and NUMBER_PAD.search(context):
        # The ordinary filter participates in the same update as the catalog specs.
        clauses = re.split(r'[,;]|\band\b|\.(?=\s|$)', context, flags=re.I)
        number_pad = [number_pad_update(clause) for clause in clauses]
        number_pad = [patch for patch in number_pad if patch]
        if not number_pad and len([clause for clause in clauses if NUMBER_PAD.search(clause)]) == 1:
            number_pad = [number_pad_update(context)]
        if unified and not any(number_pad) and re.search(r'\bwith\s+(?:a\s+)?'+NUMBER_PAD.pattern,context,re.I):
            number_pad = [{'number_pad': True}]
        if len(number_pad) != 1 or not number_pad[0]:
            return True, None
        update_number_pad(new, number_pad[0]['number_pad'])
    return True,new

FEATURE_WORDS = {
    'wifi6': r'wi[- ]?fi\s*6|802\.11ax',
    'mic_mute_or_boom': r'boom mic(?:rophone)?|mic(?:rophone)? mute|mute (?:button|switch)',
    **{key: value[2] for key, value in EXTRA.items()},
}
FEATURE_CATEGORIES = {
    'wifi6': ('networking',),
    'mic_mute_or_boom': ('headphones',),
    **{key: value[3] for key, value in EXTRA.items()},
}
BUDGET_ONLY = re.compile(
    r"(?:(?:please )?(?:change|set|lower|raise|make|reduce|increase|cap) (?:only )?"
    r"(?:(?:my |the )?(?:budget|maximum price|price limit|spending cap)|it) (?:to |at )?"
    r"|(?:my |the )?(?:new )?(?:budget|maximum price|price limit|spending cap)(?: is|:)? )?",
    re.I,
)
RETAIN = re.compile(r"\b(?:keep|leave|retain)\b.*\b(?:same|unchanged|as is)\b", re.I)
TO_SOFT = re.compile(r"\b(?:preferred|preference|optional|nice.to.have|bonus|not required)\b", re.I)
TO_HARD = re.compile(r"\b(?:required|mandatory|non.negotiable|must.have)\b", re.I)


LOWER_PRICE_PATTERN = re.compile(
    budget_pattern.pattern.replace(
        'strictly below|less than|under|below|no more than|at most|up to|the most i can pay is|maximum(?: of)?',
        'strictly above|more than|greater than|over|above|at least|no less than|minimum(?: of)?'),
    re.I,
)
PRICE_FIELDS = ('budget_usd', 'budget_op', 'min_price_usd', 'min_price_op')


def demo_price_patch(message):
    if re.search(r'\b(?:no (?:price limit|budget)|remove (?:the |my )?(?:price limit|budget))\b',message,re.I):
        return dict.fromkeys(PRICE_FIELDS)
    pair = re.search(r'\bbetween\s+\$(\d+(?:\.\d+)?)\s+and\s+\$(\d+(?:\.\d+)?)',message,re.I)
    if pair:
        return dict(min_price_usd=float(pair[1]),min_price_op='gte',budget_usd=float(pair[2]),budget_op='lte')
    result = {}
    upper, lower = read_budget(message), LOWER_PRICE_PATTERN.search(message)
    if upper and lower:
        start = message.index(upper['quote'])
        if lower.start() <= start < lower.end():
            upper = None
        elif start <= lower.start() < start + len(upper['quote']):
            lower = None
    if upper:
        result.update(budget_usd=upper['price'],budget_op=upper['op'])
    if lower:
        result.update(min_price_usd=amount(lower['symbol'] or lower['words'])+amount(lower['cents'] or '0')/100,
                      min_price_op='gte' if lower['op'].lower() in ('at least','no less than','minimum','minimum of') else 'gt')
    return result


def replacement_price(message):
    """Recognize a standalone request to replace the active price condition."""
    clause = message.strip().rstrip('.!?').strip()
    def valid_prefix(prefix):
        # Accept a stray trailing key only in a standalone budget command.
        prefix = re.sub(r'^(?P<verb>(?:please )?(?:make|set|change|raise|lower) )it[bt](?= (?:to |at )?$)',
                        r'\g<verb>it', prefix, flags=re.I)
        return BUDGET_ONLY.fullmatch(prefix)

    upper = read_budget(clause)
    lower = LOWER_PRICE_PATTERN.search(clause)
    if upper and lower:
        start = clause.index(upper['quote'])
        first, second = sorted(((start,start+len(upper['quote'])),lower.span()))
        if (first[1] <= second[0] and valid_prefix(clause[:first[0]])
                and re.fullmatch(r'\s*(?:and|but)\s*',clause[first[1]:second[0]],re.I)
                and not clause[second[1]:].strip()):
            return demo_price_patch(clause)
    if lower and (not upper or lower.start() < clause.index(upper['quote'])):
        op = 'gte' if lower['op'].lower() in ('at least', 'no less than', 'minimum', 'minimum of') else 'gt'
        price = amount(lower['symbol'] or lower['words']) + amount(lower['cents'] or '0') / 100
        value, quote = {'min_price_usd': price, 'min_price_op': op}, lower[0]
    elif upper:
        value, quote = {'budget_usd': upper['price'], 'budget_op': upper['op']}, upper['quote']
    else:
        return None
    prefix, _, suffix = clause.partition(quote)
    if not valid_prefix(prefix) or suffix.strip():
        return None
    return dict(dict.fromkeys(PRICE_FIELDS), **value)


def price_update(message, previous):
    replacement = replacement_price(message)
    if replacement is None:
        return None
    lower = previous.get('min_price_usd')
    upper = previous.get('budget_usd')
    if lower is not None and upper is not None:
        if replacement['min_price_usd'] is None:
            replacement.update(min_price_usd=lower, min_price_op=previous['min_price_op'])
        elif replacement['budget_usd'] is None:
            replacement.update(budget_usd=upper, budget_op=previous['budget_op'])
    return replacement


def explicit_update(active, latest):
    """Apply only updates whose changed fields and values are clear in this turn."""
    updated = dict(active, features=dict(active['features']))
    changed = set()
    clauses = re.split(
        r'[,;!?]+|\.(?=\s|$)|\s+(?:and\s+)?(?=(?:keep|leave|retain)\b)'
        r'|\s+and\s+(?=(?:change|set|lower|raise|make|remove|drop|prefer|require)\b)',
        latest, flags=re.I,
    )
    for raw in clauses:
        clause = raw.strip()
        if not clause or RETAIN.fullmatch(clause) or (
            re.match(r'(?:keep|leave|retain)\b', clause, re.I)
            and not read_budget(clause) and not LOWER_PRICE_PATTERN.search(clause)
        ):
            continue
        price = price_update(clause, dict(active, budget_usd=active['price'], budget_op=active['op']))
        if price:
            if 'price' in changed:
                return None
            updated.update(price=price['budget_usd'], op=price['budget_op'],
                           min_price_usd=price['min_price_usd'], min_price_op=price['min_price_op'])
            changed.add('price')
            continue
        if re.search(r'\b(?:do not change|don.t change|cancel|ignore|hate|dislike)\b', clause, re.I):
            return None
        if active['category'] == 'keyboard' and NUMBER_PAD.search(clause):
            patch = number_pad_update(clause)
            if not patch or 'number_pad' in changed or any(
                active['category'] in FEATURE_CATEGORIES[key] and re.search(pattern, clause, re.I)
                for key, pattern in FEATURE_WORDS.items()
            ):
                return None
            update_number_pad(updated, patch['number_pad'])
            changed.add('number_pad')
            continue
        hits = [key for key, pattern in FEATURE_WORDS.items()
                if active['category'] in FEATURE_CATEGORIES[key] and re.search(pattern, clause, re.I)]
        if len(hits) == 1 and re.match(r'(?:(?:please )?(?:remove|drop|clear)\b)', clause, re.I):
            key = hits[0]
            if key in changed or key not in updated['features']:
                return None
            updated['features'].pop(key)
            changed.add(key)
            continue
        if len(hits) != 1 or re.search(r'\b(?:without|exclude|remove|do not want|must not|or)\b', clause, re.I):
            # The microphone alternative is part of one catalog feature.
            if hits != ['mic_mute_or_boom'] or not re.search(r'boom mic.* or .*mic.*mute', clause, re.I):
                return None
        key = hits[0]
        if key in changed:
            return None
        target = re.search(r'\b(?:to|as)\s+(.+)$', clause, re.I)
        direction = target.group(1) if target else clause
        soft = bool(SOFT.search(direction) or TO_SOFT.search(direction))
        hard = bool(HARD.search(direction) or TO_HARD.search(direction))
        if re.search(r'\bnot required\b', direction, re.I):
            hard = False
        if soft == hard:
            return None
        updated['features'][key] = 'preference' if soft else 'required'
        changed.add(key)
    return updated if changed else None


def recover_clear_start(message, field):
    budget = read_budget(message)
    if not budget or not HARD.search(message) or SOFT.search(message):
        return None
    if field == 'wifi6' and re.search(CATEGORIES['networking'], message, re.I):
        return state('networking', budget['price'], budget['op'], 'required')
    if field == 'mic_mute_or_boom' and re.search(r'meeting|conference calls', message, re.I):
        return state('headphones', budget['price'], budget['op'], 'required')
    return None


def handle(message,previous,catalog,ranking_data,*,unified=False):
    previous=previous or {}
    from model_filter import model_request
    if previous.get('required_model') or model_request(message):
        return None
    if unified and re.search(r'\b(?:compatible with|compatibility|USB[- ]?C|Thunderbolt|layout|capacity|wattage|refresh rate|switch type)\b',message,re.I):
        # The general parser can preserve or explicitly flag constraints outside this spec vocabulary.
        return None
    active=previous.get('spec_state')
    pending=previous.get('spec_pending',[])
    field=('wifi6' if re.search(r'wi[- ]?fi\s*6|802\.11ax',message,re.I) else
           'mic_mute_or_boom' if re.search(r'boom mic|mic(?:rophone)? mute|mute (?:button|switch)',message,re.I) else None)
    parent = {'wifi6': 'networking', 'mic_mute_or_boom': 'headphones'}
    extended, updated = extra_update(message, previous, None, pending, catalog, unified=unified) if not active else (False, None)
    if not (active or pending or field or extended):
        return None
    if active:
        categories = {key for key, pattern in CATEGORIES.items() if re.search(pattern, message, re.I)}
        switching = re.search(r'\b(?:switch|change to|instead|find|show|looking for|search for)\b', message, re.I)
        if unified and switching and (not categories or len(categories) > 1):
            # The spec vocabulary covers only a subset of the catalog.
            return None
        if (unified and switching and categories == {active['category']} and demo_price_patch(message)):
            # A complete restatement starts a fresh search even within the current category.
            return handle(message, None, catalog, ranking_data, unified=True)
        if switching and len(categories) == 1 and active['category'] not in categories:
            target = next(iter(categories))
            # Use the same spec parser for an explicitly specified new product.
            if (read_budget(message) or (unified and demo_price_patch(message))) and (field or any(
                target in cats and re.search(pattern, message, re.I)
                for _, _, pattern, cats in EXTRA.values()
            )):
                return handle(message, None, catalog, ranking_data, unified=unified)
            return None
        if explicit_update(active, message) is None and not (unified and demo_price_patch(message)) and re.search(
            r'\b(?:number pad|numpad|wireless|wired|for sleeping|for workouts?|for gaming|'
            r'for commuting|for meetings|for calls|for running|for travel|quiet|compatib\w*|'
            r'remove (?:the |my )?(?:budget|price limit)|no (?:budget|price limit)|use case)\b', message, re.I
        ):
            return None
    unavailable = False
    try:
        if active:
            bounds = (price_update(message, previous) or {}) if unified else {}
            if unified and not bounds and re.fullmatch(
                    r'\s*(?:please\s+)?(?:no (?:budget|price limit)|remove (?:the |my )?(?:budget|price limit))[.!]?\s*',message,re.I):
                bounds = demo_price_patch(message)
            if bounds:
                updated = dict(active, price=bounds.get('budget_usd',active['price']),
                    op=bounds.get('budget_op',active['op']))
                updated.update({k:v for k,v in bounds.items() if k.startswith('min_price')})
            else:
                updated = explicit_update(active, message)
            if updated is None:
                patch = parse(active, pending, message)
                updated = apply(active, patch, message)
        elif extended:
            pass
        elif unified and field and re.search(CATEGORIES[parent[field]],message,re.I) and demo_price_patch(message):
            bounds=demo_price_patch(message)
            strength='required' if HARD.search(message) and not SOFT.search(message) else 'preference'
            updated=state(parent[field],bounds.get('budget_usd'),bounds.get('budget_op'),strength)
            updated.update({k:v for k,v in bounds.items() if k.startswith('min_price')})
        elif not active and field and previous.get('category')==parent[field] and previous.get('budget_usd') is not None and not previous.get('unsupported_requirements'):
            optional=re.search(r'\b(?:prefer|ideally|bonus|optional|nice.to.have|not required)\b',message,re.I)
            required=re.search(r'\b(?:must|need|required|only|mandatory|has to)\b',message,re.I)
            if not (optional or required):
                raise ValueError('Specify whether the feature is required.')
            limit=read_budget(message)
            updated=dict(category=previous['category'],price=limit['price'] if limit else previous['budget_usd'],
                op=limit['op'] if limit else previous['budget_op'],scenario=previous.get('scenario',''),
                features={field:'preference' if optional else 'required'},
                **{k:previous[k] for k in ('min_price_usd','min_price_op','must','preferences') if k in previous})
        else:
            updated=apply(active,parse(active,pending,message),message)
    except (requests.RequestException, ParseUnavailable, KeyError, TypeError, IndexError):
        updated = recover_clear_start(message, field) if not active and not pending else None
        unavailable = updated is None
    except ValueError:
        updated = None
    if unavailable:
        return previous, dict(status='update_unavailable',
            explanation='I could not process that update. Your current conditions are unchanged. Please retry.',
            cards=[])
    if updated is None:
        if unified and not active:
            return None
        query=dict(previous,spec_pending=[*pending,message])
        answer=('Which condition should change? Please specify the budget limit or the feature you want to make optional.'
                if active else 'Please confirm the product type, specification requirement and budget limit.')
        return query,dict(status='clarification',explanation=answer,cards=[])
    lower, upper = updated.get('min_price_usd'), updated['price']
    if lower is not None and upper is not None and (
        lower > upper or (lower == upper and (updated['min_price_op'], updated['op']) != ('gte', 'lte'))
    ):
        return previous, dict(status='price_conflict',
            explanation='The new price bound conflicts with the current range. Which limit should change?',
            cards=[])
    if unified:
        query = dict(previous, category=updated['category'], budget_usd=updated['price'],budget_op=updated['op'],
                    min_price_usd=updated.get('min_price_usd'),min_price_op=updated.get('min_price_op'),
                    must=updated.get('must',[]),preferences=updated.get('preferences',[]),
                    scenario=updated['scenario'],spec_state=updated,unsupported_requirements=[])
        for name in ('spec_pending','pending_budget','price_conflict','required_model'):
            query.pop(name,None)
        return query, None
    return render_spec_result(updated, catalog, ranking_data)


def render_spec_result(updated, catalog, ranking_data):
    result=search(updated,catalog,*ranking_data())
    query=dict(category=updated['category'],budget_usd=updated['price'],budget_op=updated['op'],
        scenario=updated['scenario'],spec_state=updated,must=updated.get('must',[]),
        preferences=updated.get('preferences',[]),min_price_usd=updated.get('min_price_usd'),
        min_price_op=updated.get('min_price_op'))
    answer=(f"{result['eligible']} eligible products." if result['eligible']
            else 'No products have verified specifications for all required conditions.')
    if result['preference_unconfirmed']:
        answer+=' '+', '.join(FIELDS[f] for f,m in updated['features'].items() if m=='preference')+' was not confirmed in the eligible catalog.'
    cards=[dict(catalog['products'][c['id']],spec_quotes=c['quotes']) for c in result['cards']]
    return query,dict(status='ok',explanation=answer,cards=cards)
