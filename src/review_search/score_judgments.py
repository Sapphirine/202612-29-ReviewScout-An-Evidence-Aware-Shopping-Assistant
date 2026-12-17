"""Score the pooled candidates once independent 0/1/2 judgments are supplied."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import mean


def score(rows, labels, evidence_labels=None):
    grouped = defaultdict(list)
    evidence_counts = defaultdict(lambda: [0, 0])
    no_qualifying_item = []
    for row in rows:
        task = row['task']
        case_id = task['case_id']
        judgments = labels[case_id]
        pool = {item for r in row['modes'].values() for item in r['ordered_ids']}
        if set(judgments) != pool or any(type(v) is not int or v not in (0, 1, 2)
                                         for v in judgments.values()):
            raise ValueError(f'{case_id} requires one 0/1/2 label per pooled item')
        qualified = {i for i, label in judgments.items() if label == 2}
        if evidence_labels is not None:
            citations = evidence_labels[case_id]
            for mode, result in row['modes'].items():
                for item in result['items'][:3]:
                    for evidence_id in item['evidence_ids']:
                        valid = citations[evidence_id]
                        if type(valid) is not bool:
                            raise ValueError(f'{case_id}/{evidence_id} requires a boolean verdict')
                        evidence_counts[mode][0] += valid
                        evidence_counts[mode][1] += 1
        if not qualified:
            no_qualifying_item.append(case_id)
            continue
        for mode, result in row['modes'].items():
            ids = result['ordered_ids']
            grouped[mode].append(dict(
                case_id=case_id,
                recall_at_20=len(qualified.intersection(ids[:20])) / len(qualified),
                top3_relevance=len(qualified.intersection(ids[:3])) / min(3, len(qualified))))
    baseline = {r['case_id']: r['top3_relevance'] for r in grouped.get('lexical', [])}
    comparisons = {}
    for mode, results in grouped.items():
        deltas = [r['top3_relevance'] - baseline[r['case_id']] for r in results]
        if deltas:
            comparisons[mode] = dict(wins=sum(d > 0 for d in deltas),
                                     ties=sum(d == 0 for d in deltas), losses=sum(d < 0 for d in deltas))
    return dict(no_qualifying_item=no_qualifying_item, paired_top3_vs_lexical=comparisons,
                evidence_support={mode: dict(supported=n, judged=d, rate=n/d)
                                  for mode, (n, d) in evidence_counts.items()}, methods={
        mode: dict(cases=len(results), recall_at_20=mean(v['recall_at_20'] for v in results),
                   top3_relevance=mean(v['top3_relevance'] for v in results), per_case=results)
        for mode, results in grouped.items()})


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('runs', type=Path)
    parser.add_argument('labels', type=Path)
    parser.add_argument('--evidence-labels', type=Path)
    args = parser.parse_args()
    result = score(json.loads(args.runs.read_text(encoding='utf-8')),
                   json.loads(args.labels.read_text(encoding='utf-8')),
                   json.loads(args.evidence_labels.read_text(encoding='utf-8'))
                   if args.evidence_labels else None)
    print(json.dumps(result, indent=2))
