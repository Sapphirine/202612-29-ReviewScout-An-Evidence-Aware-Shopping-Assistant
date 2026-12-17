"""Run paired shopping replay and export a pooled list for independent judging."""
from collections import defaultdict
from pathlib import Path
import argparse
import json
import time

import numpy as np
import psutil

from review_retrieval import B2, HERE, MODES, Experiment, checks, evidence_scope, sha


def identity(result):
    return [(item['item_id'], item['evidence_ids']) for item in result['items']]


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def evaluate(experiment, out, task_path=None):
    if experiment.index_error:
        raise RuntimeError(f'Review index unavailable: {experiment.index_error}')
    base = experiment.base
    development = task_path is None
    task_path = task_path or B2 / 'results/query_tasks_frozen.json'
    tasks = json.loads(task_path.read_text(encoding='utf-8'))['tasks']
    # Reuse real training profiles for the same three shopping contexts across every arm.
    tasks = tasks + ([
        dict(case_id=f'{task["case_id"]}_{profile_id}', kind='training_profile_replay',
             query=task['query'], profile=dict(kind='demo', profile_id=profile_id))
        for task in tasks[:3] for profile_id in list(base.profiles)[:3]
    ] if development else [])
    rows, pools = [], {}
    process = psutil.Process()
    rss = process.memory_info().rss
    for task in tasks:
        query, profile = task['query'], task['profile']
        _, seen, _ = base.feedback(profile)
        case = {}
        for mode in MODES:
            start = time.perf_counter()
            result = experiment.rank(query, profile, mode)
            elapsed = (time.perf_counter() - start) * 1000
            assert not result['degraded'], (task['case_id'], mode, result['degraded'])
            rss = max(rss, process.memory_info().rss)
            ids = [item['item_id'] for item in result['items']]
            assert len(ids) == len(set(ids)) == min(20, result['eligible_count'])
            for item in result['items']:
                product = base.products[item['item_id']]
                assert item['item_id'] not in seen
                assert all(v == 'satisfied' for v in checks(product, query).values())
                for eid in item['evidence_ids']:
                    evidence = base.evidence[eid]
                    assert evidence['item_id'] == item['item_id'] and evidence['quote']
                    assert evidence_scope(product, evidence)['allowed_claim_scope'] != 'none'
            case[mode] = dict(result, elapsed_ms=elapsed, ordered_ids=ids)
        assert len({result['eligible_count'] for result in case.values()}) == 1
        for mode in ('als', 'itemknn'):
            if profile['kind'] == 'anonymous':
                assert identity(case[mode]) == identity(case['lexical'])
        rows.append(dict(task=task, modes=case))
        pools[task['case_id']] = dict(
            query=query, profile=profile,
            item_ids=sorted({i for r in case.values() for i in r['ordered_ids']}))
        print(task['case_id'], 'passed', flush=True)

    sample = next(row for row in rows if row['modes']['review_semantic']['active'])
    task = sample['task']
    for row in rows:
        task_check = row['task']
        assert identity(experiment.rank(task_check['query'], task_check['profile'], 'review_semantic')) == identity(
            row['modes']['review_semantic']), task_check['case_id']
    index_error = experiment.index_error
    experiment.index_error = 'simulated_unavailable'
    try:
        fallback = experiment.rank(task['query'], task['profile'], 'review_semantic')
        assert fallback['degraded'] == ['review_semantic']
        assert identity(fallback) == identity(sample['modes']['lexical'])
    finally:
        experiment.index_error = index_error

    summaries = {}
    for kind in ('all', 'anonymous', 'with_profile'):
        cohort = [r for r in rows if kind == 'all' or
                  (r['task']['profile']['kind'] == 'anonymous') == (kind == 'anonymous')]
        by_mode = defaultdict(dict)
        for mode in MODES:
            times = [r['modes'][mode]['elapsed_ms'] for r in cohort]
            by_mode[mode] = dict(
                cases=len(cohort), active=sum(r['modes'][mode]['active'] for r in cohort),
                changes_top3=sum(r['modes'][mode]['ordered_ids'][:3] !=
                                 r['modes']['lexical']['ordered_ids'][:3] for r in cohort),
                evidence_top3=sum(bool(item['evidence_ids']) for r in cohort
                                  for item in r['modes'][mode]['items'][:3]),
                returned_top3=sum(len(r['modes'][mode]['items'][:3]) for r in cohort),
                p50_ms=float(np.percentile(times, 50)), p95_ms=float(np.percentile(times, 95)))
        summaries[kind] = by_mode
    out.mkdir(parents=True, exist_ok=True)
    write(out / 'runs.json', rows)
    write(out / 'judging_pool.json', pools)
    report = dict(
        task_sha256=sha(task_path), development_replay=development, reviewed_excerpts=len(experiment.index.keys),
        covered_products=len(set(experiment.index.items)), cohort_metrics=summaries,
        structural_checks=dict(passed=len(rows)*len(MODES), deterministic_review_runs=len(rows), fallback_passed=True),
        sampled_process_rss_mib=rss/(1024**2), human_relevance_metrics=None,
        historical_existing=json.loads((B2 / 'results/historical_metrics.json').read_text(encoding='utf-8'))['test'])
    write(out / 'summary.json', report)
    print(json.dumps(report, indent=2), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--build-index', action='store_true')
    parser.add_argument('--index-dir', type=Path, default=HERE / 'index')
    parser.add_argument('--out', type=Path, default=HERE / 'results')
    parser.add_argument('--tasks', type=Path)
    args = parser.parse_args()
    # Keep model loading out of hot latency samples.
    experiment = Experiment(args.index_dir, build=args.build_index)
    experiment.base.models.encode(['review retrieval warmup'])
    experiment.base.models.rerank('warmup', ['headset'])
    evaluate(experiment, args.out, args.tasks)

