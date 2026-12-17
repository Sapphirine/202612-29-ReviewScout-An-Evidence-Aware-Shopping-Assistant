from offline import *
from ranking_adapter import eligible
from copy import deepcopy
from collections import Counter
from statistics import mean
import numpy as np
from spec_dialogue import catalog_feature_matches

# Exact expected states set before replay. All 30 scripts use typed, unpatched input.
def step(text,cat,maxprice,op='lt',status='ok',quiet=False,pad=False,minimum=None,minop=None):
    return dict(text=text,category=cat,budget_usd=maxprice,budget_op=op,status=status,quiet=quiet,
                pad=pad,min_price_usd=minimum,min_price_op=minop)
def scripts():
    result=[]
    def add(group,*turns):
        result.append(dict(case=len(result)+1,group=group,turns=turns))
    k='keyboard'
    initial=step('Find a quiet keyboard under $80',k,80,quiet=True)
    pad=step('Find a quiet keyboard under $80 with a number pad',k,80,quiet=True,pad=True)
    for text,v,op in [('Make it under $60',60,'lt'),('At most $46.',46,'lte'),
                      ('Change the budget to under $64',64,'lt'),('Below $50',50,'lt'),('Up to $40',40,'lte')]:
        add('budget',initial,step(text,k,v,op,quiet=True))
    for term,cat,v in [('headphones','headphones',80),('a computer','computers',1000),
                       ('a camera','cameras',150),('earbuds','earbuds',50),('a monitor','monitors',140)]:
        add('category',pad,step(f'Find {term} under ${v}',cat,v))
    for v,phrase,keep in [(50,'and keep the number pad',True),(55,'',False),(65,'and keep my number pad',True)]:
        add('features',pad,step(f'Find a quiet keyboard under ${v} {phrase}'.strip(),k,v,quiet=True,pad=keep))
    add('features',pad,step('Change the budget to under $64 and remove the number pad requirement.',k,64,quiet=True))
    add('features',initial,step('A number pad is required',k,80,quiet=True,pad=True))
    for phrase in ['cheaper','Something cheaper, maybe.','A little cheaper, maybe.','Anything cheaper?','A bit cheaper']:
        add('clarify',initial,step(phrase,k,80,status='clarification',quiet=True),step('At most $46.',k,46,'lte',quiet=True))
    for phrase in ['more than $100 and under $80','above $90 and below $55','at least $90 and under $40',
                   'between $90 and $20','more than $60 and under $60']:
        add('conflict',initial,step(phrase,k,80,status='price_conflict',quiet=True),step('Make it under $50',k,50,quiet=True))
    for term,cat,v in [('headphones','headphones',80),('a keyboard',k,60),('a camera','cameras',100),
                       ('earbuds','earbuds',60),('a monitor','monitors',140)]:
        add('empty',step(f'Find {term} under ${v}',cat,v),
            step('Make it under $0.01',cat,0.01,status='no_matches'),step(f'Make it under ${v}',cat,v))
    return result

def inspect_cards(catalog,backend,q,z):
    bad=[]; evidence=[]
    for card in z['cards']:
        i=card['item_id']
        p=catalog['products'][i]
        if not eligible(p,q,backend.wireless_source):bad.append('filter')
        specs=(q.get('spec_state') or {}).get('features',{})
        if specs and any(v=='required' and k not in catalog_feature_matches(p,specs) for k,v in specs.items()):
            bad.append('required_spec')
        src={e['evidence_id']:e for e in card['evidence']}
        e=card.get('retrieved_excerpt')
        if e:src[e['evidence_id']]=e
        for key,displayed in src.items():
            row=catalog['evidence'][key]
            evidence.append(key)
            if (row['item_id']!=i or row['raw_text'][row['start']:row['end']]!=displayed['quote']
                or (p['detail_asin'] and p['detail_asin']!=row['variant_asin'])):bad.append('quote')
    return bad,evidence

def run():
    plan=scripts()
    write('cases.json',plan)
    cat,backend,init=start()
    turns=[]
    for script in plan:
        state=None
        for n,x in enumerate(script['turns'],1):
            before=deepcopy(state)
            state,z=ask(cat,backend,x['text'],state,'text_review')
            q=state or {}
            errors,quotes=inspect_cards(cat,backend,q,z)
            actual={k:q.get(k) for k in ('category','budget_usd','budget_op','min_price_usd','min_price_op')}
            actual.update(status=z['status'],quiet=(q.get('spec_state') or {}).get('features',{}).get('quiet_typing')=='preference',
                          pad=next((v['value'] for v in q.get('must',[]) if v['field']=='number_pad'),False))
            errors.extend(k for k,v in actual.items() if v!=x[k])
            if bool(z['cards'])!=(x['status']=='ok'):errors.append('cards')
            if x['status'] in ('clarification','price_conflict') and (before!=state or 'ranking_request' in z):
                errors.append('state_or_rank')
            turns.append(dict(case=script['case'],group=script['group'],turn=n,text=x['text'],**actual,
                passed=int(not errors),errors='|'.join(errors),ids='|'.join(i['item_id'] for i in z['cards']),
                quote_ids='|'.join(quotes)))
    save('turns.csv',turns)
    groups=[]
    for group in ['all']+sorted(set(x['group'] for x in turns)):
        batch=[x for x in turns if group=='all' or x['group']==group]
        cases=set(x['case'] for x in batch)
        failed=set(x['case'] for x in batch if not x['passed'])
        groups.append(dict(group=group,scripts=len(cases),passed=len(cases)-len(failed),turns=len(batch),
            turns_passed=sum(x['passed'] for x in batch),failures='|'.join(map(str,sorted(failed)))))
    save('dialogue.csv',groups)
    print(groups,flush=True)
    # Matched feedback replays. Identical seen items at 1 and 5 stars.
    feedback=[]
    for catname,phrase in [('headphones','headphones'),('earbuds','earbuds'),('keyboard','a keyboard'),('speakers','a speaker')]:
        seeds=sorted(i for i in backend.knn_rating_items & backend.rating_items if cat['products'][i]['category']==catname)[:5]
        for i in seeds:
            for stars in [1,5]:
                results={}
                for mode in ['text','text_review','text_als','itemknn']:
                    q,z=ask(cat,backend,f'Find {phrase} under $150',None,mode,{i:stars})
                    assert q['category']==catname and z['status']=='ok'
                    ids=[x['item_id'] for x in z['cards']]
                    assert i not in ids
                    results[mode]=ids
                    if mode in ('text_als','itemknn'):
                        signal='als' if mode=='text_als' else 'itemknn'
                        base='text' if signal=='als' else 'text_review'
                        active=any(x['component_scores'].get(signal,0)>0 for x in z['cards'])
                        feedback.append(dict(category=catname,seed=i,stars=stars,mode=mode,valid=z['valid_feedback_count'],
                            active=int(active),changed=int(ids!=results[base]),baseline=base,
                            ids='|'.join(ids),base_ids='|'.join(results[base])))
    save('feedback.csv',feedback)
    # Instrument real ranker boundary, excluding the post-run assertions.
    timings=[]
    def timed(*args,**kw):
        t=clock()
        result=backend(*args,**kw)
        timed.bounds=(t,clock())
        return result
    timed.wireless_source=backend.wireless_source
    def measure(msg,mode,cycle,patch=None):
        timed.bounds=None
        t=clock()
        q,z=ask(cat,timed,msg,None,mode,patch=patch)
        end=clock()
        if timed.bounds is None: raise ValueError((msg,z['status']))
        a,b=timed.bounds
        errors,eids=inspect_cards(cat,backend,q,z)
        assert not errors
        return dict(cycle=cycle,mode=mode,query=msg,status=z['status'],executed=z.get('executed_mode'),
            algorithm=z.get('algorithm_status'),cards=len(z['cards']),quotes=len(eids),
            before_ms=(a-t)*1000,ranking_ms=(b-a)*1000,after_ms=(end-b)*1000,total_ms=(end-t)*1000)
    modes=['text','text_review','text_als','itemknn','review_semantic']
    prompts=['Find headphones under $80','Find a keyboard under $50','Find earbuds under $60',
             'Find a monitor under $160','Find a speaker under $100','Find cameras under $120']
    import random
    rng=random.Random(7)
    for cycle in range(5):
        tasks=[(m,p) for m in modes for p in prompts]
        rng.shuffle(tasks)
        for mode,msg in tasks:timings.append(measure(msg,mode,cycle))
    save('service_trials.csv',timings)
    write('service_environment.json',dict(**init,python=sys.version,platform=platform.platform(),scope='cloud demo route to cards, offline, no LLM. Cycle 0 excluded. Anonymous.',
        source_hashes={p.name:digest(p) for p in c.glob('*.py')}))
if __name__=='__main__':run()
