"""Portable ranking; no Spark import or network access in the serving path."""
from collections import Counter, defaultdict
import math
import re
import numpy as np
from .supplement import PRICE_LABEL, display_metadata, evidence_scope

CONFIGS={'text':(False,False),'text_review':(True,False),'text_als':(False,True),'full':(True,True)}

def tokens(text):
    return re.findall(r"[a-z0-9]+(?:'[a-z]+)?", str(text).lower())

class BM25:
    def __init__(self, docs, k1=1.2, b=.75):
        self.keys=list(docs);self.lengths=[];self.postings=defaultdict(list)
        for j,key in enumerate(self.keys):
            counts=Counter(tokens(docs[key]));self.lengths.append(sum(counts.values()))
            for term,count in counts.items():self.postings[term].append((j,count))
        self.n=len(self.keys);self.avg=sum(self.lengths)/max(1,self.n);self.k1=k1;self.b=b
    def to_payload(self):
        return dict(format='bm25-postings-v1',keys=self.keys,lengths=self.lengths,postings=dict(self.postings),k1=self.k1,b=self.b)
    @classmethod
    def from_payload(cls,payload):
        if payload.get('format')!='bm25-postings-v1':raise ValueError('unknown BM25 index format')
        obj=cls.__new__(cls);obj.keys=payload['keys'];obj.lengths=payload['lengths'];obj.postings=payload['postings'];obj.k1=payload['k1'];obj.b=payload['b']
        obj.n=len(obj.keys)
        if len(obj.lengths)!=obj.n or len(set(obj.keys))!=obj.n:raise ValueError('invalid BM25 keys')
        obj.avg=sum(obj.lengths)/max(1,obj.n)
        return obj
    @classmethod
    def from_file(cls, path):
        from array import array
        from itertools import chain
        import ijson

        payload = {}
        for key in ('format', 'keys', 'lengths', 'k1', 'b'):
            with path.open('rb') as source:
                payload[key] = next(ijson.items(source, key, use_float=True))
        with path.open('rb') as source:
            payload['postings'] = {
                term: array('I', chain.from_iterable(pairs))
                for term, pairs in ijson.kvitems(source, 'postings', use_float=True)
            }
        return cls.from_payload(payload)

    def scores(self, query):
        out=defaultdict(float)
        for term in sorted(set(tokens(query))):
            postings=self.postings.get(term,[])
            if not postings:continue
            if not isinstance(postings, list):
                count = len(postings) // 2
                values = iter(postings)
                pairs = zip(values, values)
            else:
                count, pairs = len(postings), postings
            idf=math.log(1+(self.n-count+.5)/(count+.5))
            for j,f in pairs:
                out[j]+=idf*f*(self.k1+1)/(f+self.k1*(1-self.b+self.b*self.lengths[j]/max(self.avg,1)))
        return {self.keys[j]:score for j,score in out.items() if score>0}

def fold_in(ratings, factors, reg_param):
    latest={}
    for r in ratings:
        value=float(r['rating'])
        if not math.isfinite(value) or not 1<=value<=5: raise ValueError('rating must be finite, 1..5')
        # Session list is chronological; last occurrence wins.
        if r['item_id'] in factors: latest[r['item_id']]=value
    if not latest: return None,0
    y=np.asarray([factors[k] for k in latest],dtype=float); r=np.asarray(list(latest.values()))
    n=len(r)
    return np.linalg.solve(y.T@y+float(reg_param)*n*np.eye(y.shape[1]), y.T@r),n

def fuse(lists, weights, constant=60):
    out=defaultdict(dict)
    for source,ids in lists.items():
        for rank,i in enumerate(ids,1): out[i][source]=weights.get(source,1)/(constant+rank)
    return dict(out)

ASPECTS={
 'quiet':{'quiet','silent','noise','noisy','loud'},
 'noise_cancellation':{'cancellation','cancelling','anc'},
 'call_quality':{'call','calls','callers','voice','microphone'},
 'battery':{'battery','hours','charge'},'fit':{'fit','secure','ears','ear'},
}
ENV={'office':{'office','coworkers','colleagues'},'train':{'train','commute','subway'},
     'street':{'street','traffic','outdoors'},'workout':{'workout','gym','running'}}

AUDIO = {'headphones', 'earbuds'}
COMMUTE = re.compile(r'\b(?:commut(?:e|es|er|ers|ing)|subway|public (?:transport|transit)|train ride)\b', re.I)
SLEEP = re.compile(r'\b(?:sleep(?:ing|phones)?|bedtime|side sleepers?)\b', re.I)
SPECIALIZED = re.compile(r'\b(?:kids?|child(?:ren)?|classroom|school|students?|beanie|headband headphones|tv watching|television|pillow|swimming)\b', re.I)
PORTABLE = re.compile(r'\b(?:travell?ing|travel|portable|foldable|folding|folds?|airplanes?|flights?|active noise cancel\w*|anc)\b', re.I)
WORKOUT = re.compile(r'\b(?:work(?:ing)?\s*out|workouts?|gym|running|jogging|sports?|sweat[ -]?(?:proof|resistant)|exercis(?:e|ing))\b', re.I)
CALLS = re.compile(r'\b(?:conference|meetings?|call cent(?:er|re)|business|office|microsoft teams|zoom|(?:video|phone|work) calls?)\b', re.I)
CALL_INTENT = re.compile(r'\b(?:conference|meetings?|call cent(?:er|re)|microsoft teams|zoom|calls)\b', re.I)
WORKOUT_INTENT = re.compile(r'\b(?:work(?:ing)?\s*out|workouts?|gym|running|jogging|exercis(?:e|ing))\b', re.I)
WIRELESS = re.compile(r'\b(?:bluetooth|wireless)\b', re.I)
WIRELESS_EXCLUDED = re.compile(
    r'\b(?:not|non|without)\s*[- ]?\s*(?:wireless|bluetooth)\b|'
    r'\b(?:wireless|bluetooth)[ -]+(?:adapter|transmitter|receiver|compatible)\b', re.I
)


def scene_key(scenario):
    if COMMUTE.search(scenario):
        return 'commuting'
    if SLEEP.search(scenario):
        return 'sleep'
    if WORKOUT_INTENT.search(scenario):
        return 'workout'
    if CALL_INTENT.search(scenario):
        return 'calls'
    return None


def audio_scene_basis(product, scene):
    title = product['title']
    if scene == 'sleep':
        return 'Designed for sleep' if SLEEP.search(title) and 'pillow' not in title.lower() else None
    # A generic travel mention does not qualify a dedicated sleep, classroom or TV product.
    if SLEEP.search(title) or SPECIALIZED.search(title):
        return None
    if scene in ('workout', 'calls'):
        hint = (WORKOUT if scene == 'workout' else CALLS).search(title)
        return hint.group(0).capitalize() if hint else None
    if COMMUTE.search(title) or COMMUTE.search(product.get('product_text', '')):
        return 'Commute or public transit mentioned'
    match = PORTABLE.search(title)
    return match.group(0).capitalize() if match else None


def scene_review_match(quote, scene):
    if scene == 'sleep':
        return bool(SLEEP.search(quote))
    if scene == 'workout':
        return bool(WORKOUT.search(quote) and not SLEEP.search(quote))
    if scene == 'calls':
        return bool(CALLS.search(quote) and not SLEEP.search(quote))
    return bool((COMMUTE.search(quote) or PORTABLE.search(quote)) and not SLEEP.search(quote))


def wireless_source(product):
    title = product['title']
    if product['category'] in AUDIO and WIRELESS.search(title) and not WIRELESS_EXCLUDED.search(title):
        if re.search(r'\b(?:wired only|no bluetooth|no wireless)\b', title, re.I):
            return None
        return title
    return None


def evidence_tags(e, query):
    words=tokens(e['quote']); ws=set(words)
    prefs=query.get('preferences',[])
    aspects={p:bool(ws & ASPECTS.get(p,set(tokens(p)))) for p in prefs}
    scenario=set(tokens(query.get('scenario','')))
    wanted=[v for k,v in ENV.items() if scenario&v]
    scene = scene_key(query.get('scenario', '')) if query.get('category') in AUDIO else None
    env = scene_review_match(e['quote'], scene) if scene else not wanted or any(ws & v for v in wanted)
    matched=not prefs or any(aspects.values())
    neg=False
    # Conservative heuristic: local negation/polarity is a diagnostic, never a semantic guarantee.
    for j,w in enumerate(words):
        if w in {'quiet','silent','secure','clear','clearly','cancellation','fit','battery'}:
            if set(words[max(0,j-3):j])&{'not','no','never',"isn't","wasn't","doesn't",'poor','bad'}: neg=True
    if ws&{'loud','noisy','drowned','uncomfortable','terrible','broken'}: neg=True
    direction='negative' if neg and matched else ('positive' if matched and env else 'neutral')
    # Only exact, explicitly identified variants can support a display judgment.
    return dict(direction=direction,aspects=aspects,environment_match=env)

MONITOR_PART = re.compile(
    r'\b(?:ac power cord|power (?:cord|cable|adapter|supply)|ac adapter|'
    r'replacement (?:lcd |led |touch )?screen)\b', re.I
)


def is_monitor_part(title):
    main, target = re.split(r'\bfor\b', title, maxsplit=1, flags=re.I) if re.search(
        r'\bfor\b', title, re.I) else (title, '')
    return bool(target and MONITOR_PART.search(main) and not re.search(r'\b(?:monitor|display)\s+with\b', main, re.I))


def checks(product, query):
    out={}
    if query.get('category') is not None:
        out['category']='satisfied' if product['category']==query['category'] else 'failed'
    if query.get('category') == 'monitors' and product['category'] == 'monitors' and is_monitor_part(product['title']):
        out['product_type'] = 'failed'
    lower, upper = query.get('min_price_usd'), query.get('budget_usd')
    lower_op, upper_op = query.get('min_price_op'), query.get('budget_op')
    for amount, op, operators in [(lower, lower_op, ('gt', 'gte')), (upper, upper_op, ('lt', 'lte'))]:
        if amount is not None and (op not in operators or not math.isfinite(float(amount)) or amount < 0):
            raise ValueError('invalid price bound')
    if lower is not None and upper is not None and (
        lower > upper or (lower == upper and (lower_op, upper_op) != ('gte', 'lte'))
    ):
        raise ValueError('conflicting price bounds')
    if lower is not None or upper is not None:
        price = product.get('price_usd')
        if price is None or not math.isfinite(price):
            out['budget'] = 'unknown'
        else:
            meets_lower = lower is None or price > lower or (price == lower and lower_op == 'gte')
            meets_upper = upper is None or price < upper or (price == upper and upper_op == 'lte')
            out['budget'] = 'satisfied' if meets_lower and meets_upper else 'failed'
    for c in query.get('must',[]):
        if c.get('op')!='eq' or not isinstance(c.get('value'),bool): raise ValueError('must supports boolean eq only')
        if c['field'] == 'wireless':
            out['wireless'] = 'satisfied' if c['value'] is True and wireless_source(product) else 'unknown'
            continue
        a=product.get('attributes',{}).get(c['field'])
        known=isinstance(a,dict) and isinstance(a.get('value'),bool) and bool(a.get('source_field')) and bool(a.get('source_text'))
        out[c['field']]='unknown' if not known else ('satisfied' if a['value']==c['value'] else 'failed')
    return out

class Ranker:
    def __init__(self, products,evidence,factors=None,profiles=None,config=None,*,text_index=None,review_index=None,verification_status=None):
        self.products={p['item_id']:p for p in products}; self.evidence={e['evidence_id']:e for e in evidence}
        self.factors=factors or {}; self.profiles=profiles or {}; self.config=config or {}
        self.verification_status=verification_status
        self.evidence_by_item=defaultdict(list)
        for e in sorted(evidence,key=lambda e:e['evidence_id']):self.evidence_by_item[e['item_id']].append(e)
        self.text=text_index if text_index is not None else BM25({k:p['product_text'] for k,p in self.products.items()})
        self.review=review_index if review_index is not None else BM25({k:e['quote'] for k,e in self.evidence.items()})
        self.allowed_categories=set(self.config.get('allowed_categories',{p['category'] for p in products}))
        if set(self.text.keys)!=set(self.products) or set(self.review.keys)!=set(self.evidence):raise ValueError('index/catalog key mismatch')
    def vector(self, profile):
        kind=profile.get('kind','anonymous')
        if kind=='anonymous': return None,'anonymous',0,set()
        if kind=='demo':
            p=self.profiles.get(profile.get('profile_id'))
            if not p:return None,'unknown_profile',0,set()
            return np.asarray(p['factor']),'historical',len(p.get('rated_items',[])),set(p.get('rated_items',[]))
        if kind!='session':raise ValueError('unknown profile kind')
        rs=profile.get('ratings',[]); x,n=fold_in(rs,self.factors,self.config.get('reg_param',.1))
        return x,'session' if n else 'no_valid_feedback',n,{r['item_id'] for r in rs}
    def __call__(self,query,profile=None,config='full',*,limit=2):
        if config not in CONFIGS:raise ValueError('unknown config')
        if not isinstance(limit,int) or limit<0:raise ValueError('limit must be nonnegative integer')
        profile=profile or {'kind':'anonymous'}; use_review,use_als=CONFIGS[config]
        x,status,n,seen=self.vector(profile)
        hard={i:checks(p,query) for i,p in self.products.items()}
        eligible={i for i,c in hard.items() if all(v=='satisfied' for v in c.values()) and i not in seen}
        result=dict(release_id=self.config.get('release_id','unversioned'),items=[],personalization_status=status,fallback_reason=None,
                    valid_feedback_count=n,eligible_count=len(eligible))
        if self.verification_status is not None:
            result['price_filter_basis']=PRICE_LABEL
        if query.get('category') is not None and query['category'] not in self.allowed_categories:
            result['fallback_reason']='unsupported_category';return result
        scene = scene_key(query.get('scenario', '')) if query.get('category') in AUDIO else None
        scene_basis = {}
        if scene:
            result['hard_eligible_count'] = len(eligible)
            scene_basis = {i: basis for i in eligible if (basis := audio_scene_basis(self.products[i], scene))}
            eligible = set(scene_basis)
            result.update(scene=scene, eligible_count=len(eligible))
        if not eligible: result['fallback_reason']='no_eligible_item'; return result
        scene_terms = {
            'commuting': 'commute commutes commuting commuter commuters subway transit transport train travel traveling travelling portable fold folds foldable folding airplane airplanes flight flights active noise canceling cancelling cancellation anc',
            'sleep': 'sleep sleeping sleepphones bedtime side sleepers',
            'workout': 'workout workouts working out gym running jogging sports sweatproof sweat resistant exercise exercising',
            'calls': 'conference meeting meetings call center centre business office microsoft teams zoom video phone work calls',
        }
        search_scenario = scene_terms.get(scene, query.get('scenario', ''))
        text=' '.join([str(query.get('category') or ''),search_scenario]+query.get('preferences',[])+[c['field'] for c in query.get('must',[])])
        ts={i:s for i,s in self.text.scores(text).items() if i in eligible}
        order=lambda scores:sorted(scores,key=lambda i:(-scores[i],i))
        lists={'text':order(ts)}; raw={}; review_scores=defaultdict(float); per=defaultdict(list)
        if use_review:
            used=defaultdict(set)
            review_text = ' '.join([search_scenario, *query.get('preferences', [])]) if scene else text
            for eid,score in sorted(self.review.scores(review_text).items(),key=lambda x:(-x[1],x[0])):
                e=self.evidence[eid]; i=e['item_id']
                if i not in eligible or e['review_id'] in used[i] or len(per[i])>=3:continue
                if scene and not scene_review_match(e['quote'], scene):
                    continue
                used[i].add(e['review_id']); review_scores[i]+=score; per[i].append(eid)
            lists['review']=order(review_scores)
        if use_als and x is not None:
            raw={i:float(np.dot(x,self.factors[i])) for i in eligible if i in self.factors}
            lists['als']=order(raw)
        weights=dict(self.config.get('weights',{'text':1,'review':1,'als':1}))
        if status=='session':weights['als']=weights.get('als',1)*self.config.get('feedback_weights',{}).get(str(min(n,5)),.5)
        fused=fuse(lists,weights,self.config.get('rrf_k',60))
        pop=self.config.get('popularity',{})
        # Anonymous/invalid-feedback prior resolves uncovered or equally ranked items.
        candidates=set(fused)|eligible
        def meta(i):
            tags={eid:evidence_tags(self.evidence[eid],query) for eid in per[i]}
            verified={eid:t for eid,t in tags.items() if self.evidence[eid].get('variant_asin') and self.evidence[eid]['variant_asin']==self.products[i].get('detail_asin')}
            dirs={eid:t['direction'] if eid in verified else 'neutral' for eid,t in tags.items()}
            for eid,t in tags.items():
                t['retrieval_direction']=t['direction'];t['direction']=dirs[eid];t['variant_verified']=eid in verified
                if self.verification_status is not None:
                    t.update(evidence_scope(self.products[i],self.evidence[eid]))
                    if t['allowed_claim_scope']!='displayed_variant':t['direction']='neutral';dirs[eid]='neutral'
            pos=sum(d=='positive' for d in dirs.values()); neg=sum(d=='negative' for d in dirs.values())
            state='conflicting' if pos and neg else ('supported' if pos or neg else 'insufficient')
            return tags,dirs,state,pos-neg
        info={i:meta(i) for i in candidates}
        ids=sorted(candidates,key=lambda i:(-sum(fused.get(i,{}).values()),-info[i][3],-pop.get(i,0),i))[:limit]
        for i in ids:
            components=fused.get(i,{})
            item=dict(item_id=i,sources=list(components) or ['popularity'],component_scores=components,
              als_score=raw.get(i),evidence_ids=per[i],evidence_status=info[i][2],evidence_direction=info[i][1],
              evidence_annotations=info[i][0],hard_checks=hard[i],score=sum(components.values()))
            if scene:
                item['scene_basis'] = scene_basis[i]
            if self.verification_status is not None:
                item['display_metadata']=display_metadata(self.products[i],self.verification_status.get(i,{}))
            result['items'].append(item)
        if use_als and x is None and status!='anonymous':result['fallback_reason']=status
        return result
