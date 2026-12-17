"""Score the frozen three-arm replay from anonymous AI judgments."""
from collections import Counter
import numpy as np

from blind_eval import read, write
from scene_benchmark import OUT, ARMS, TASKS
from review_retrieval import sha


def main():
    freeze=read(OUT/'freeze.json')
    assert freeze['tasks_sha256']==sha(TASKS)
    cases=read(OUT/'private.json')
    grades={'cards':{},'citations':{}}
    hashes={}
    for n in (1,2):
        source=OUT/f'batch{n}.json'
        verdict=OUT/f'judge{n}.json'
        cards=[card for c in read(source) for card in c['cards']]
        expected={'cards':{c['card_id'] for c in cards},
                  'citations':{e['id'] for c in cards for e in c['citations']}}
        scored=read(verdict)
        hashes[str(n)]=dict(packet=sha(source),labels=sha(verdict))
        for kind,ids in expected.items():
            assert set(scored[kind])==ids and not (set(grades[kind])&ids),(n,kind)
            for key,value in scored[kind].items():
                assert value['verdict'] in ('yes','no','unknown') and value['note'].strip(),(n,key)
                grades[kind][key]=value['verdict']
    stats, hit = {}, {}
    for arm in ARMS:
        grades_by_case={}
        overall=Counter()
        groups={group:Counter() for group in ('quiet_typing','call_microphone')}
        for case in cases:
            rows=case['arms'][arm]
            citations=[grades['citations'][r['citation']] for r in rows if r['citation']]
            qualifies=any(grades['cards'][r['card']]=='yes' for r in rows)
            stats_in_case=Counter(requests=1, cards=len(rows),scenes_with_qualified_top3=int(qualifies),
                 citation_slots=len(citations),supported_citations=citations.count('yes'),
                 unsupported_citations=citations.count('no'),uncertain_citations=citations.count('unknown'),
                 requests_with_citation=bool(citations), requests_with_supported_citation='yes' in citations)
            grades_by_case[case['case_id']]=int(qualifies)
            overall.update(stats_in_case)
            groups[case['aspect']].update(stats_in_case)
        stats[arm]=dict(overall=dict(overall),by_aspect={k:dict(v) for k,v in groups.items()},
            supported_citation_rate=overall['supported_citations']/overall['citation_slots'] if overall['citation_slots'] else None,
            request_supported_citation_coverage=overall['requests_with_supported_citation']/len(cases),
            request_qualified_top3_rate=overall['scenes_with_qualified_top3']/len(cases))
        hit[arm]=grades_by_case
    delta=np.array([hit['gated_b3'][i]-v for i,v in hit['current_b3'].items()])
    rng=np.random.default_rng(7)
    ci=np.percentile(rng.choice(delta,(10000,len(delta))).mean(axis=1),[2.5,97.5]).tolist()
    gain=float(delta.mean())
    support=stats['gated_b3']['supported_citation_rate']
    floors=freeze['thresholds']
    results=dict(
        ranking_and_citation_status='pass' if gain>=floors['min_gain_vs_b3'] and ci[0]>0
            and support is not None and support>=floors['min_support'] else 'not_passed',
        stats=stats, gain_vs_current_b3=gain,paired_ci95=ci,wins=int((delta>0).sum()),
        ties=int((delta==0).sum()),losses=int((delta<0).sum()),latency_ms=read(OUT/'latency.json'),
        frozen_regression=read(OUT/'frozen_regression.json'),judger_inputs=hashes,
        scope='Top-three candidate pool with a common AI grade per product. Citation first review slot as seen in offline Demo, no live generated claims.')
    write(OUT/'report.json',results)
    print(results)


if __name__=='__main__':
    main()
