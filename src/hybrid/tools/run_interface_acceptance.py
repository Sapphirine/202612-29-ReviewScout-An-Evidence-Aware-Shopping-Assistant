"""Exercise actual C callable and Streamlit AppTest, with outbound HTTP blocked."""
import argparse
import os
from pathlib import Path
import sys
from ranking.io import write_json


def run(c_dir, release):
    c_dir=Path(c_dir).resolve();release=Path(release).resolve()
    os.environ['APP_CATALOG']=str(release/'catalog')
    os.environ['APP_B_RELEASE']=str(release)
    os.environ['OPENROUTER_API_KEY']=''
    os.environ['B_HYBRID_OFFLINE']='1'
    os.environ['APP_VIEW']='demo'
    sys.path.insert(0,str(c_dir))
    import requests
    calls=[]
    def forbidden(*args,**kwargs):
        calls.append(True)
        raise AssertionError('Outbound HTTP forbidden in offline acceptance')
    requests.sessions.Session.request=forbidden
    import electronics
    from serving import load_reviewed_backend
    catalog=electronics.load_catalog();backend,profiles,label=load_reviewed_backend(catalog,release)
    cases=[]
    state=None
    for name,patch in [('initial',dict(category='headphones',scenario='commuting',budget_usd=80,budget_op='lt')),
                       ('lower_budget',dict(budget_usd=60,budget_op='lt')),
                       ('no_matches',dict(budget_usd=0,budget_op='lt')),
                       ('wireless',dict(budget_usd=80,budget_op='lt',wireless=True))]:
        state,result=electronics.respond('',state,catalog,None,ranker=backend,config='full',query_patch=patch)
        assert result['status'] == ('no_matches' if name=='no_matches' else 'ok'),result
        assert all(p['category']=='headphones' and p['price_usd']<state['budget_usd'] for p in result['cards'])
        if name!='no_matches':assert result['model_status']['semantic']=='active' and result['model_status']['reranker']=='active'
        cases.append(dict(name=name,query=state.copy(),status=result['status'],cards=len(result['cards']),
                           titles=[p['title'] for p in result['cards']],result=result))
    from streamlit.testing.v1 import AppTest
    page=AppTest.from_file(str(c_dir/'app.py'),default_timeout=120).run()
    assert not page.exception,str(page.exception)
    if not any(r.label=='Ranking mode' for r in page.radio):
        raise AssertionError(dict(errors=[e.value for e in page.error],warnings=[e.value for e in page.warning],radios=[r.label for r in page.radio]))
    next(r for r in page.radio if r.label=='Ranking mode').set_value('+ Semantic, Reranker & Item-KNN').run()
    next(b for b in page.button if b.label=='Find headphones for commuting under $80.').click().run()
    assert not page.exception,str(page.exception)
    initial=page.session_state['turns'][-1][1]
    assert initial['status']=='ok' and len(initial['cards'])==3,initial
    assert initial['effective_config']=='hybrid' and not initial['degraded_components']
    # Empty history remains anonymous. The UI must never invent sample ratings.
    assert page.session_state.get('ratings',{})=={}
    next(b for b in page.button if b.label=='Make it under $60.').click().run()
    assert not page.exception,str(page.exception)
    followup=page.session_state['turns'][-1][1]
    assert followup['status']=='ok' and all(p['price_usd']<60 for p in followup['cards'])
    return dict(backend=label,callable_cases=cases,ui=dict(initial_status=initial['status'],initial_cards=len(initial['cards']),
                followup_status=followup['status'],followup_cards=len(followup['cards']),neural_degraded=False,
                anonymous_ratings_empty=True,exceptions=0,framework='Streamlit AppTest, not a manual browser session'),
                outbound_http_attempts=len(calls),real_llm_calls=0,
                limitation='B-machine offline acceptance only; C must rerun on its machine and verify real model/API separately.')


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--c-dir',required=True);p.add_argument('--release',required=True);p.add_argument('--out',required=True)
    a=p.parse_args();result=run(a.c_dir,a.release);write_json(a.out,result);print('C_ACCEPTANCE_PASSED')
