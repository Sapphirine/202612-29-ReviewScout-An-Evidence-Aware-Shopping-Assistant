"""Replay before/after arms, then export a provenance-free combined judging pool."""
import argparse
from collections import Counter
from pathlib import Path
import random
from uuid import uuid4

from blind_eval import read, verified_seal, write
from ai_rule_replay import MODELS, checks, evidence_scope, respond
from exact_rank import ExactExperiment, matches_model
from review_retrieval import HERE, sha

RUN = HERE / 'blind/ai48_run'


def replay(out):
    seal = verified_seal(RUN)
    frozen = read(RUN/'private.json')
    old_rules = {(x['case_id'],x['mode']):x for x in read(RUN/'interface_rule_replay.json')['rows']}
    assert frozen['seal_sha256'] == sha(RUN/'sealed.json')
    experiment = ExactExperiment(HERE/'index')
    if experiment.index_error:
        raise RuntimeError(experiment.index_error)
    b = experiment.base
    catalog = dict(products=b.products, evidence=b.evidence, by_item=b.evidence_by_item,
                   release_id=b.config['release_id'], categories=b.allowed_categories, labels={})
    out.mkdir(exist_ok=False, parents=True)
    write(out/'protocol_lock.json', dict(seal_sha256=sha(RUN/'sealed.json'),
        before_sha256=sha(RUN/'private.json'), model_requirements=MODELS, thresholds=seal['protocol'],
        code_hashes={path.name:sha(path) for path in [Path(__file__), HERE/'exact_rank.py',
            Path(respond.__code__.co_filename), HERE.parent/'interface/model_filter.py']}))
    arm_names = seal['protocol']['arms']
    cases, packets, rule_rows = [], [], []
    rng = random.SystemRandom()
    for task, prev in zip(seal['tasks'], frozen['details'], strict=True):
        case_id = task['case_id']
        assert prev['case_id'] == case_id
        query = dict(task['query'])
        model = MODELS.get(case_id)
        if model:
            query['required_model'] = model
        patch = {k:v for k,v in query.items() if k!='must'}
        for condition in query['must']:
            patch[condition['field']] = condition['value']
        items_by_arm = {}
        for arm in arm_names:
            old = prev['ranking'][arm]['items'][:3]
            ranked = experiment.rank(query, {'kind':'anonymous'}, arm)
            assert not ranked['degraded'], (case_id, arm)
            invoked = []
            def backend(request, profile, config, *, limit):
                invoked.append(True)
                assert all(request.get(k)==query.get(k) for k in ('category','budget_usd','budget_op','must','required_model'))
                return dict(ranked, items=[dict(i, evidence_status='insufficient') for i in ranked['items'][:limit]],
                            release_id=catalog['release_id'], backend='external',
                            personalization_status='anonymous', fallback_reason=None)
            _, resp = respond(task['request'], None, catalog, None, ranker=backend, query_patch=patch)
            assert resp['status'] in {'ok','no_matches'}, (case_id, arm, resp)
            shown = [i['item_id'] for i in resp['cards']]
            assert shown == [i['item_id'] for i in ranked['items'][:3]], (case_id, arm, resp)
            assert all(matches_model(b.products[i], model) for i in shown), (case_id, arm)
            assert all(all(v=='satisfied' for v in checks(b.products[i],query).values()) for i in shown)
            budget_count = sum(checks(b.products[i],query).get('budget','satisfied')!='satisfied' for i in shown)
            wrong = sum(evidence_scope(b.products[i['item_id']], b.evidence[e])['allowed_claim_scope']=='none'
                        for i in ranked['items'][:3] for e in i['evidence_ids'][:1])
            rule_rows.append(dict(case_id=case_id,mode=arm,budget_violating_cards=budget_count,
                model_mismatch_cards=sum(not matches_model(b.products[i],model) for i in shown),
                wrong_source_count=wrong, no_solution=task['solution_status']=='verified_no_solution',
                after_items=shown, after_status=resp['status'], after_text=resp['explanation'],
                backend_invoked=bool(invoked), before=old_rules[case_id,arm]))
            items_by_arm['before_'+arm]=old
            items_by_arm['after_'+arm]=ranked['items'][:3]

        tokens, cites, arms, evidence_arms = {}, {}, {}, {}
        need=', '.join(filter(None,[query['scenario'],*query['preferences']])) or task['request']
        for mode, items in items_by_arm.items():
            arms[mode], evidence_arms[mode] = [], []
            for row in items:
                i=row['item_id']
                p=b.products[i]
                if i not in tokens:
                    tokens[i]=dict(card_id=uuid4().hex[:16], title=p['title'], category=p['category'],
                        price_usd=p['price_usd'], model_or_variant=p.get('detail_asin'), attributes=p.get('attributes'),
                        product_text=(p.get('product_text') or '')[:1300], citations=[])
                arms[mode].append(tokens[i]['card_id'])
                for eid in row['evidence_ids'][:1]:
                    key=(i,eid)
                    if key not in cites:
                        e=b.evidence[eid]
                        cites[key]=dict(citation_id=uuid4().hex[:16], claim=f'This review supports the following need: {need}',
                            quote=e['quote'], claim_scope=evidence_scope(p,e)['allowed_claim_scope'],
                            displayed_variant=p.get('detail_asin'),cited_variant=e.get('variant_asin'))
                        tokens[i]['citations'].append(cites[key])
                    evidence_arms[mode].append(cites[key]['citation_id'])
        cards=list(tokens.values())
        rng.shuffle(cards)
        for card in cards:
            rng.shuffle(card['citations'])
        if cards:
            packets.append(dict(case_id=case_id,request=task['request'],query=task['query'],cards=cards))
        cases.append(dict(case_id=case_id,solution_status=task['solution_status'],stratum=task['stratum'],
            arms=arms,citations=evidence_arms, decoder={c['card_id']:i for i,c in tokens.items()}))
    rng.shuffle(packets)
    for n in range(1,4):
        write(out/f'batch{n}.json',packets[n-1::3])
    write(out/'private.json',cases)
    write(out/'rule_rows.json',rule_rows)
    print('cases',len(cases),'arm pairs',len(rule_rows),'unique cards',sum(len(c['cards']) for c in packets),
          'unique citations',sum(len(x['citations']) for c in packets for x in c['cards']))


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('out',type=Path)
    replay(cli.parse_args().out)
