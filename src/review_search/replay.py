"""Exact replay with an index covering the union of all eligible test items."""
import json

from evaluate import evaluate
from review_retrieval import B2, HERE, Experiment, checks, sha


def main():
    experiment = Experiment(HERE / 'replay_index')
    plan = B2 / 'results/query_tasks_frozen.json'
    tasks = json.loads(plan.read_text(encoding='utf-8'))['tasks']
    eligible = {
        item for item, product in experiment.base.products.items()
        if any(all(flag == 'satisfied' for flag in checks(product, task['query']).values())
               for task in tasks)
    }
    # Eligibility is a property of the request. Adding profiles only excludes more items.
    index = experiment.index
    rows = [row for row, item in enumerate(index.items) if item in eligible]
    index.keys = [index.keys[row] for row in rows]
    index.items = [index.items[row] for row in rows]
    index.review_ids = [index.review_ids[row] for row in rows]
    upstream = index.lineage
    index.lineage = lambda: dict(upstream(), replay_plan=sha(plan), scope_code=sha(HERE / 'replay.py'))
    if not (index.root / 'manifest.json').exists():
        index.build()
    index.load()
    experiment.index_error = None
    experiment.base.models.encode(['review retrieval warmup'])
    experiment.base.models.rerank('warmup', ['headset'])
    evaluate(experiment, HERE / 'results')


if __name__ == '__main__':
    main()
