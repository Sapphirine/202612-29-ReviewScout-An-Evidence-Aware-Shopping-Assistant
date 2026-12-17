"""Replay frozen results through the actual offline C reply builder and audit hard rules."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
import re
import sys

from blind_eval import read, verified_seal, write
from review_retrieval import HERE, RELEASE, load_ranker, sha, checks, evidence_scope

C = HERE.parent / 'interface'
sys.path.insert(0, str(C))
from electronics import respond

# Product identifiers extracted from the frozen request, before inspecting arm results.
MODELS = dict(Q04='JBL E30', Q05='HASR185A', Q06='Xtrainerz',
              Q10='KZ ZS10 Pro', Q11='Galaxy Buds Pro', Q12='W240TN',
              Q16='Keluowan', Q17='KBIN87KB', Q18='99201',
              Q22='38BN95C-W', Q23='PD3205U', Q24='EX3210U',
              Q28='SAT-BK', Q29='PDWR35WT', Q30='Jamo 8.5CS',
              Q34='WDBP6A0040BBK-WESE', Q35='Gamerking', Q36='WDBVBZ0120JCH-NESN',
              Q40='C3000-100NAS', Q41='Meshforce M3s', Q42='GS724TS',
              Q46='PowerShot D10', Q47='Nikon D3200', Q48='Nikon D800E')


def model_match(title, token):
    pattern = r'[^a-z0-9]*'.join(re.findall(r'[a-z0-9]+', token.lower()))
    return bool(re.search(r'(?<![a-z0-9])' + pattern + r'(?![a-z0-9])', title.lower()))


def run(root):
    seal = verified_seal(root)
    private = read(root / 'private.json')
    assert private['seal_sha256'] == sha(root / 'sealed.json')
    b = load_ranker(RELEASE)
    cat = dict(products=b.products, evidence=b.evidence, by_item=b.evidence_by_item,
               release_id=b.config['release_id'], categories=b.allowed_categories, labels={})
    rows = []
    for task, case in zip(seal['tasks'], private['details'], strict=True):
        case_id = task['case_id']
        assert case_id == case['case_id']
        query = task['query']
        token = MODELS.get(case_id)
        if token:
            assert all(model_match(b.products[i]['title'], token) for i in task.get('reference_item_ids', [])), case_id
        strict_candidates = [
            p for p in b.products.values()
            if p['category'] == query['category'] and token and model_match(p['title'], token)]
        satisfiable_in_rules = [p['item_id'] for p in strict_candidates
                                if all(v == 'satisfied' for v in checks(p, query).values())]
        for mode, result in case['ranking'].items():
            items = result['items'][:3]
            budget = [i['item_id'] for i in items
                      if checks(b.products[i['item_id']], query).get('budget', 'satisfied') != 'satisfied']
            model = [i['item_id'] for i in items if token and not model_match(b.products[i['item_id']]['title'], token)]
            wrong_source = [(i['item_id'], eid) for i in items for eid in i['evidence_ids']
                            if evidence_scope(b.products[i['item_id']], b.evidence[eid])['allowed_claim_scope'] == 'none']

            def frozen_backend(request, profile, config, *, limit):
                assert all(request[k] == query[k] for k in ('category', 'budget_usd', 'budget_op', 'must'))
                return dict(release_id=cat['release_id'], backend='external',
                            personalization_status='anonymous', fallback_reason=None,
                            eligible_count=result['eligible_count'], items=[
                                dict(deepcopy(i), evidence_status='insufficient') for i in items[:limit]])
            patch = {k:v for k,v in query.items() if k != 'must'}
            for condition in query['must']:
                assert condition['field'] in {'number_pad', 'wireless'}
                patch[condition['field']] = condition['value']
            _, reply = respond(task['request'], None, cat, None, ranker=frozen_backend,
                               config='text_review', query_patch=patch)
            display = [i['item_id'] for i in reply['cards']]
            assert reply['status'] in {'ok', 'no_matches'}, (case_id, mode, reply)
            assert display == [i['item_id'] for i in items], (case_id, mode, reply)
            rows.append(dict(case_id=case_id, mode=mode, budget_violations=budget,
                             model_identifier=token, model_mismatch=model, wrong_source=wrong_source,
                             matching_model_within_budget=satisfiable_in_rules,
                             no_solution=task['solution_status']=='verified_no_solution',
                             display=display, c_status=reply['status'], c_text=reply['explanation']))
    summary = {}
    for m in seal['protocol']['arms']:
        part = [r for r in rows if r['mode']==m]
        nosol = [r for r in part if r['no_solution']]
        summary[m] = dict(requests=len(part), budget_violating_cards=sum(len(r['budget_violations']) for r in part),
                          model_mismatch_cards=sum(len(r['model_mismatch']) for r in part),
                          model_mismatch_requests=sum(bool(r['model_mismatch']) for r in part),
                          wrong_source_count=sum(len(r['wrong_source']) for r in part),
                          no_solution_requests=len(nosol),
                          no_solution_with_display=sum(bool(r['display']) for r in nosol),
                          no_solution_rule_conflict=sum(bool(r['matching_model_within_budget']) for r in nosol),
                          no_solution_reply_status=dict(Counter(r['c_status'] for r in nosol)))
    write(root/'interface_rule_replay.json', dict(scope='offline C electronics.respond; frozen structured input; app renders reply cards; no online parsing or live price', summary=summary, rows=rows))
    print(summary)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    run(parser.parse_args().root)
