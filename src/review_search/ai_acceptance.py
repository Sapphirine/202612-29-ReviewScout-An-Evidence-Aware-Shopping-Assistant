"""Combine anonymous AI judgments with deterministic release gates."""
import argparse
from collections import Counter
from pathlib import Path
from statistics import mean

import numpy as np

from blind_eval import read, verified_seal, write
from review_retrieval import sha


def run(root):
    seal = verified_seal(root)
    protocol = seal['protocol']
    private = read(root/'private.json')
    assert private['seal_sha256'] == sha(root/'sealed.json')
    rules = read(root/'interface_rule_replay.json')
    by_rule = {(r['case_id'], r['mode']):r for r in rules['rows']}
    assert len(by_rule) == len(seal['tasks']) * len(protocol['arms'])
    values = dict(cards={}, citations={})
    allowed = dict(cards={'2','1','0','hard_violation','hard_unknown'},
                   citations={'support','unsupported','unknown','wrong_attribution'})
    judge_files = []
    for n in range(1, 4):
        packet_path, judge_path = root/f'ai_judge_input/batch{n}.json', root/f'judge{n}.json'
        packet, grades = read(packet_path), read(judge_path)
        judge_files.append(dict(input_sha256=sha(packet_path), output_sha256=sha(judge_path)))
        cards = [i for case in packet for i in case['cards']]
        expected = dict(cards={i['card_id'] for i in cards},
                        citations={e['citation_id'] for i in cards for e in i['citations']})
        for kind, ids in expected.items():
            assert set(grades[kind]) == ids and not (values[kind].keys() & ids), (n, kind)
            for key, grade in grades[kind].items():
                assert grade['verdict'] in allowed[kind] and grade['note'].strip(), (n, key)
                values[kind][key] = grade['verdict']

    methods, per_case = {}, {}
    for mode in protocol['arms']:
        hits, exact, cite, ai_hard, ai_unknown, cite_cards = {}, [], [], 0, 0, 0
        for case, item_details in zip(private['cases'], private['details'], strict=True):
            case_id = case['case_id']
            assert case_id == item_details['case_id']
            rule = by_rule[case_id,mode]
            reject = set(rule['budget_violations']) | set(rule['model_mismatch'])
            ids = case['arms'][mode]
            assert [item_details['sku_decoder'][i] for i in ids] == rule['display']
            grades = [values['cards'][i] for i in ids]
            ai_hard += grades.count('hard_violation')
            ai_unknown += grades.count('hard_unknown')
            cite_cards += len(case['citations'][mode])
            evidence = [values['citations'][e] for e in case['citations'][mode]]
            cite.extend(evidence)
            if case['solution_status']=='verified_solvable':
                hit = any(values['cards'][i]=='2' and item_details['sku_decoder'][i] not in reject for i in ids)
                hits[case_id] = int(hit)
                if case['stratum']=='exact':
                    exact.append(int(hit))
        per_case[mode] = hits
        methods[mode] = dict(rules['summary'][mode], qualified_hits=sum(hits.values()),
                             solvable_cases=len(hits), qualified_rate=mean(hits.values()),
                             exact_hits=sum(exact), exact_cases=len(exact), exact_rate=mean(exact),
                             ai_hard_violation_cards=ai_hard, ai_hard_unknown_cards=ai_unknown,
                             citation_cards=cite_cards, citation_verdicts=dict(Counter(cite)),
                             citation_support_rate=cite.count('support')/len(cite) if cite else None)
    a,b = [methods[m] for m in protocol['arms']]
    x,y = [per_case[m] for m in protocol['arms']]
    delta=np.array([y[i]-x[i] for i in x])
    gain=float(delta.mean())
    rng=np.random.default_rng(protocol['paired_bootstrap_seed'])
    lo,hi=map(float,np.percentile(rng.choice(delta,(protocol['paired_bootstrap_draws'],len(delta))).mean(axis=1),[2.5,97.5]))
    gates=dict(gain=gain>=protocol['primary_min_absolute_gain'],
               interval=lo>protocol['min_ci_lower_bound_exclusive'],
               hard=b['budget_violating_cards']==0 and b['model_mismatch_cards']==0 and b['ai_hard_violation_cards']==0,
               no_solution=b['no_solution_with_display']==0,
               exact=b['exact_rate']>=a['exact_rate']+protocol['min_exact_case_gain'],
               citation=a['citation_support_rate'] is not None and b['citation_support_rate'] is not None
                        and b['citation_support_rate']>=a['citation_support_rate']-protocol['max_citation_support_drop'],
               attribution=b['wrong_source_count']==0 and b['citation_verdicts'].get('wrong_attribution',0)==0)
    status='pass' if all(gates.values()) else 'insufficient' if all(v for k,v in gates.items() if k!='interval') else 'fail'
    result=dict(status=status,gates=gates,methods=methods,gain=gain,paired_ci95=[lo,hi],
                wins=int((delta>0).sum()),ties=int((delta==0).sum()),losses=int((delta<0).sum()),
                ai_primary_per_case=per_case,blind_judge_inputs=judge_files,
                scope='Single independent AI verdict per unique item/citation, split across three blind agents. Hard model/price rules override AI. C offline response with frozen structured query.')
    write(root/'ai_acceptance_report.json',result)
    print(result)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('root',type=Path)
    run(parser.parse_args().root)
