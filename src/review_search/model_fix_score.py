"""Score the shared blind judgments and keep repair and model adoption gates separate."""
from collections import Counter
from pathlib import Path
import argparse
import numpy as np

from blind_eval import read, write
from review_retrieval import sha

ALLOWED = dict(cards={'2','1','0','hard_violation','hard_unknown'},
               citations={'support','unsupported','unknown','wrong_attribution'})


def run(root):
    protocol = read(root/'protocol_lock.json')['thresholds']
    cases = read(root/'private.json')
    rows = read(root/'rule_rows.json')
    by_rule = {(r['case_id'],r['mode']):r for r in rows}
    assert len(cases)==48 and len(by_rule)==96
    grades = dict(cards={}, citations={})
    hashes = []
    for n in range(1,4):
        source, verdict = root/f'batch{n}.json', root/f'judge{n}.json'
        hashes.append(dict(packet=sha(source), judgment=sha(verdict)))
        packet, judgment = read(source),read(verdict)
        cards = [i for c in packet for i in c['cards']]
        expected = dict(cards={i['card_id'] for i in cards},
                        citations={e['citation_id'] for i in cards for e in i['citations']})
        for kind, ids in expected.items():
            assert set(judgment[kind])==ids and not (grades[kind].keys() & ids), (n, kind)
            for key, item in judgment[kind].items():
                assert item['verdict'] in ALLOWED[kind] and item['note'].strip(), (n, key)
                grades[kind][key] = item['verdict']

    results, hits, gate_rows = {}, {}, {}
    for period in ('before','after'):
        for arm in protocol['arms']:
            name = f'{period}_{arm}'
            tally = Counter()
            citations = Counter()
            hits[name] = {}
            for case in cases:
                row=by_rule[case['case_id'],arm]
                ids=case['arms'][name]
                displayed=[case['decoder'][i] for i in ids]
                if period=='before':
                    before=row['before']
                    assert displayed==before['display']
                    budget, model, wrong = map(len,(before['budget_violations'],before['model_mismatch'],before['wrong_source']))
                    reject=set(before['budget_violations'])|set(before['model_mismatch'])
                    status=before['c_status']
                else:
                    assert displayed==row['after_items']
                    budget,model,wrong=(row['budget_violating_cards'],row['model_mismatch_cards'],row['wrong_source_count'])
                    assert not (budget or model)
                    reject=set()
                    status=row['after_status']
                tally.update(budget=budget,model=model,wrong_source=wrong,cards=len(ids),
                             ai_hard=sum(grades['cards'][i]=='hard_violation' for i in ids),
                             ai_hard_unknown=sum(grades['cards'][i]=='hard_unknown' for i in ids))
                if case['solution_status']=='verified_no_solution':
                    tally.update(no_solution=1,no_solution_with_display=bool(ids),
                                 no_solution_status_ok=(status=='no_matches' and not ids))
                if case['solution_status']=='verified_solvable':
                    hit=int(any(grades['cards'][i]=='2' and case['decoder'][i] not in reject for i in ids))
                    hits[name][case['case_id']]=hit
                    tally.update(solvable=1,qualified=hit)
                    if case['stratum']=='exact':
                        tally.update(exact=1,exact_hits=hit)
                    else:
                        tally.update(scenario=1,scenario_hits=hit)
                citations.update(grades['citations'][i] for i in case['citations'][name])
            denominator=sum(citations.values())
            results[name]=dict(tally,qualified_rate=tally['qualified']/tally['solvable'],
                exact_rate=tally['exact_hits']/tally['exact'], citation_verdicts=dict(citations),
                citation_support_rate=citations['support']/denominator if denominator else None)
            gate_rows[name]=dict(budget=tally['budget'],model=tally['model'],
                no_solution=tally['no_solution'],no_solution_with_display=tally['no_solution_with_display'],
                no_solution_status_ok=tally['no_solution_status_ok'])
    a,b=[results['after_'+arm] for arm in protocol['arms']]
    x,y=[hits['after_'+arm] for arm in protocol['arms']]
    delta=np.array([y[i]-x[i] for i in x])
    gain=float(delta.mean())
    rng=np.random.default_rng(protocol['paired_bootstrap_seed'])
    low,high=map(float,np.percentile(rng.choice(delta,(protocol['paired_bootstrap_draws'],len(delta))).mean(axis=1),[2.5,97.5]))
    fix_pass=all(r['budget']==r['model']==r['no_solution_with_display']==0
                 and r['no_solution_status_ok']==r['no_solution']==8
                 for k,r in gate_rows.items() if k.startswith('after_'))
    cap=protocol['max_citation_support_drop']
    adoption=dict(gain=gain>=protocol['primary_min_absolute_gain'],
        interval=low>protocol['min_ci_lower_bound_exclusive'], repair_pass=fix_pass,
        hard=b['ai_hard']==0, exact=b['exact_rate']>=a['exact_rate'],
        citation=b['citation_support_rate'] is not None and a['citation_support_rate'] is not None
                 and b['citation_support_rate']>=a['citation_support_rate']-cap,
        attribution=b['wrong_source']==0 and not b['citation_verdicts'].get('wrong_attribution',0))
    result=dict(repair_status='pass' if fix_pass else 'fail', adoption_status='pass' if all(adoption.values()) else 'fail',
                adoption_gates=adoption, methods=results, rule_summary=gate_rows, paired_gain=gain,
                paired_ci95=[low,high],wins=int((delta>0).sum()),ties=int((delta==0).sum()),losses=int((delta<0).sum()),
                case_hits=hits,judge_hashes=hashes,
                scope='same rejudging for before and after; one independent AI per card/citation; offline C display payload with frozen structured query, not live parser')
    write(root/'report.json',result)
    print({k:v for k,v in result.items() if k not in ('case_hits','judge_hashes')})


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('root',type=Path)
    run(cli.parse_args().root)
