"""Freeze independently authored tasks, export blinded packets, and score locked judgments."""
import argparse
import csv
import json
import random
from pathlib import Path
from statistics import mean
from uuid import uuid4

import numpy as np

from review_retrieval import B2, HERE, RELEASE, Experiment, checks, evidence_scope, sha

PROTOCOL = HERE / 'blind/protocol.json'
INDEX = HERE / 'index'
QUERY_KEYS = {'category', 'budget_usd', 'budget_op', 'scenario', 'must', 'preferences'}


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write(path, value):
    with path.open('x', encoding='utf-8') as output:
        json.dump(value, output, ensure_ascii=False, indent=2)


def pins():
    files = [PROTOCOL, Path(__file__), HERE / 'review_retrieval.py', HERE / 'local_model.py',
             RELEASE / 'release.json', INDEX / 'manifest.json']
    files.extend(sorted((B2 / 'ranking').glob('*.py')))
    return {str(path.relative_to(HERE.parent)): sha(path) for path in files}


def freeze(source, output):
    from collections import Counter

    authored, protocol = read(source), read(PROTOCOL)
    if not str(authored.get('author', '')).strip() or authored.get('author_saw_development_rankings') is not False:
        raise ValueError('Independent author must identify themselves and attest they have not seen development rankings')
    tasks = authored['tasks']
    if Counter(t['stratum'] for t in tasks) != protocol['cases']:
        raise ValueError('Required strata: 24 scenario, 16 exact, 8 no_solution_or_uncertain')
    categories = Counter(t['query']['category'] for t in tasks)
    if len(categories) < protocol['min_categories'] or max(categories.values()) > protocol['max_per_category']:
        raise ValueError('Use at least four categories and at most twelve requests per category')

    def signature(query):
        return json.dumps(query, sort_keys=True, ensure_ascii=False)

    old = {signature(x['query']) for x in read(B2 / 'results/query_tasks_frozen.json')['tasks']}
    seen, texts = set(), set()
    for task in tasks:
        query = task['query']
        if set(query) != QUERY_KEYS or signature(query) in seen | old:
            raise ValueError('Each query must follow the ranking contract and be new')
        original = ' '.join(task['request'].lower().split())
        if not original or original in texts:
            raise ValueError('Each task needs a distinct natural-language request')
        texts.add(original)
        seen.add(signature(query))
        state = task['solution_status']
        if task['stratum'] == 'no_solution_or_uncertain':
            if state not in ('verified_no_solution', 'unconfirmed') or not task.get('verification_note'):
                raise ValueError('Specify independent catalog verification for no-solution tasks')
        elif state != 'verified_solvable' or not task.get('verification_note') or not task.get('reference_item_ids'):
            raise ValueError('Positive tasks require independently verified reference items and a verification note')

    output.mkdir(parents=True, exist_ok=False)
    write(output / 'sealed.json', {
        'protocol': protocol, 'dependencies': pins(), 'author_input_sha256': sha(source),
        'author': authored['author'], 'tasks': [dict(t, case_id=f'Q{n:02d}') for n, t in enumerate(tasks, 1)]
    })


def csv_form(path, keys, records):
    def cell(value):
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False)
        if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
            return "'" + value
        return value

    with path.open('x', encoding='utf-8-sig', newline='') as file:
        out = csv.writer(file)
        out.writerow([*keys, 'verdict', 'note'])
        out.writerows([*(cell(row.get(key)) for key in keys), '', ''] for row in records)


def verified_seal(root):
    seal = read(root / 'sealed.json')
    if seal['dependencies'] != pins() or seal['protocol'] != read(PROTOCOL):
        raise ValueError('Frozen code, release, index or protocol changed')
    return seal


def replay(root):
    seal = verified_seal(root)
    if (root / 'private.json').exists() or (root / '01_selection').exists():
        raise FileExistsError('This freeze already has a candidate packet')
    experiment = Experiment(INDEX)
    if experiment.index_error:
        raise RuntimeError(experiment.index_error)
    base, rng = experiment.base, random.SystemRandom()
    cases, cards, citations, details = [], [], [], []
    for task in seal['tasks']:
        query = task['query']
        case_id = task['case_id']
        results = {mode: experiment.rank(query, {'kind': 'anonymous'}, mode)
                   for mode in seal['protocol']['arms']}
        if any(r['degraded'] for r in results.values()) or len({r['eligible_count'] for r in results.values()}) != 1:
            raise ValueError(f'{case_id}: degraded run or unequal eligibility')
        for result in results.values():
            for row in result['items']:
                if any(value != 'satisfied' for value in checks(base.products[row['item_id']], query).values()):
                    raise ValueError(f'{case_id}: hard filter invariant failed')
        ordered = {m: [i['item_id'] for i in r['items']] for m, r in results.items()}
        left, right = ordered.values()
        top = set(left[:3]) | set(right[:3])
        deep_limit = seal['protocol']['max_extra_deep_candidates_per_arm']
        extra = set()
        for arm, other in ((left, right), (right, left)):
            pool = sorted(set(arm[3:20]) - set(other) - top)
            extra.update(rng.sample(pool, min(deep_limit, len(pool))))
        refs = set(task.get('reference_item_ids', []))
        for item in refs:
            if item not in base.products or any(
                    flag != 'satisfied' for flag in checks(base.products[item], query).values()):
                raise ValueError(f'{case_id}: reference item fails frozen catalog checks')
        tokens = {i: uuid4().hex[:16] for i in sorted(top | extra | refs)}
        packet = []
        for item, token in tokens.items():
            p = base.products[item]
            packet.append(dict(card_id=token, title=p['title'], category=p['category'],
                               model_or_variant=p.get('detail_asin'), price_usd=p.get('price_usd'),
                               attributes=p.get('attributes'), product_text=p.get('product_text')))
        rng.shuffle(packet)
        cards.append(dict(case_id=case_id, request=task['request'], query=query, cards=packet))

        # A common, deterministic claim format isolates the quality of the selected citation.
        # This scores evidence for the stated need, rather than generated shopping copy.
        evidence_map, by_arm = {}, {}
        need = ', '.join(filter(None, [query['scenario'], *query['preferences']])) or task['request']
        for mode, result in results.items():
            by_arm[mode] = []
            for row in result['items'][:3]:
                item = row['item_id']
                for eid in row['evidence_ids'][:1]:
                    e = base.evidence[eid]
                    scope = evidence_scope(base.products[item], e)
                    key = (item, eid)
                    if key not in evidence_map:
                        token = uuid4().hex[:16]
                        evidence_map[key] = token
                        citations.append(dict(citation_id=token, case_id=case_id, card_id=tokens[item],
                                              title=base.products[item]['title'], request=task['request'],
                                              claim=f'This review supports the following need: {need}',
                                              displayed_variant=base.products[item].get('detail_asin'),
                                              cited_variant=e.get('variant_asin'),
                                              claim_scope=scope['allowed_claim_scope'], quote=e['quote']))
                    by_arm[mode].append(evidence_map[key])
        cases.append(dict(case_id=case_id, solution_status=task['solution_status'], stratum=task['stratum'],
                          arms={m: [tokens[i] for i in ids[:3]] for m, ids in ordered.items()},
                          citations=by_arm, card_ids=list(tokens.values())))
        details.append(dict(case_id=case_id, sku_decoder={v:k for k,v in tokens.items()},
                            evidence_decoder={v:list(k) for k,v in evidence_map.items()}, ranking=results))
    rng.shuffle(cards)
    rng.shuffle(citations)
    packets = root / '01_selection'
    packets.mkdir()
    write(packets / 'candidate_cards.json', cards)
    csv_form(packets / 'selection_form.csv',
             ['card_id', 'case_id', 'request', 'query', 'title', 'category', 'model_or_variant',
              'price_usd', 'attributes', 'product_text'],
             [dict(i, case_id=c['case_id'], request=c['request'], query=c['query'])
              for c in cards for i in c['cards']])
    write(root / 'private.json', dict(seal_sha256=sha(root / 'sealed.json'), cases=cases,
                                    citations= citations, details=details))


def labels(files, key, expected, valid):
    def one(path, complete):
        values = {}
        with path.open(encoding='utf-8-sig', newline='') as file:
            for row in csv.DictReader(file):
                item, verdict = row[key], row['verdict'].strip()
                if item in values or verdict not in valid:
                    raise ValueError(f'{path}: duplicate item or invalid verdict on {item}')
                if not row.get('note', '').strip():
                    raise ValueError(f'{path}: missing justification on {item}')
                values[item] = verdict
        if complete and set(values) != expected:
            raise ValueError(f'{path}: missing or surplus judgments')
        return values

    if len({p.resolve() for p in files}) != len(files):
        raise ValueError('Supply separate reviewer and adjudicator files')
    left, right = (one(path, True) for path in files[:2])
    disagreements = {i for i in expected if left[i] != right[i]}
    resolution = one(files[2], False) if len(files) == 3 else {}
    if set(resolution) != disagreements:
        raise ValueError(f'Adjudication required for exactly {len(disagreements)} disagreements')
    return dict(left, **resolution), len(expected) - len(disagreements)


def lock_selection(root, files):
    private = read(root / 'private.json')
    valid = {'2', '1', '0', 'hard_violation', 'hard_unknown'}
    expected = {i for case in private['cases'] for i in case['card_ids']}
    verdicts, agreed = labels(files, 'card_id', expected, valid)
    write(root / 'selection_locked.json', dict(verdicts=verdicts, agreed=agreed, total=len(expected),
                                              source_hashes=[sha(p) for p in files],
                                              private_sha256=sha(root / 'private.json')))
    packets = root / '02_citations'
    packets.mkdir()
    write(packets / 'citation_cards.json', private['citations'])
    csv_form(packets / 'citation_form.csv',
             ['citation_id', 'case_id', 'card_id', 'request', 'title', 'claim', 'quote',
              'displayed_variant', 'cited_variant', 'claim_scope'], private['citations'])


def report(root, files):
    protocol = verified_seal(root)['protocol']
    private = read(root / 'private.json')
    locked = read(root / 'selection_locked.json')
    if locked['private_sha256'] != sha(root / 'private.json') or private['seal_sha256'] != sha(root / 'sealed.json'):
        raise ValueError('Ranking or selection lock lineage mismatch')
    evidence, agreed = labels(files, 'citation_id', {c['citation_id'] for c in private['citations']},
                              {'support', 'unsupported', 'unknown', 'wrong_attribution'})
    selection, by_arm, outcomes = locked['verdicts'], {}, {}
    for mode in protocol['arms']:
        hits, exact, hard, false, slots = {}, {}, 0, 0, 0
        citations = []
        for case in private['cases']:
            ids = case['arms'][mode]
            verdicts = [selection[i] for i in ids]
            slots += len(ids)
            hit = int('2' in verdicts)
            hard += verdicts.count('hard_violation')
            if case['solution_status'] == 'verified_solvable':
                hits[case['case_id']] = hit
                if case['stratum'] == 'exact':
                    exact[case['case_id']] = hit
            if case['solution_status'] == 'verified_no_solution':
                false += bool(ids)
            citations.extend(evidence[i] for i in case['citations'][mode])
        outcomes[mode] = hits
        by_arm[mode] = dict(hit_rate=mean(hits.values()), exact_hit_rate=mean(exact.values()),
                            hits=sum(hits.values()), exact_hits=sum(exact.values()),
                            solvable_cases=len(hits), exact_cases=len(exact),
                            hard_violations=hard, false_recommendations=false, card_slots=slots,
                            citations=len(citations), wrong_attribution=citations.count('wrong_attribution'),
                            citation_support=citations.count('support') / len(citations) if citations else None)
    a, b = (by_arm[m] for m in protocol['arms'])
    x, y = (outcomes[m] for m in protocol['arms'])
    differences = np.array([y[i] - x[i] for i in x])
    rng = np.random.default_rng(protocol['paired_bootstrap_seed'])
    sample = rng.choice(differences, (protocol['paired_bootstrap_draws'], len(differences)))
    low, high = map(float, np.percentile(sample.mean(axis=1), [2.5, 97.5]))
    gain = float(differences.mean())
    support_pass = (a['citation_support'] is not None and b['citation_support'] is not None
                    and a['citation_support'] - b['citation_support'] <= protocol['max_citation_support_drop'])
    gates = dict(
        gain=gain >= protocol['primary_min_absolute_gain'],
        interval=low > protocol['min_ci_lower_bound_exclusive'],
        hard=b['hard_violations'] <= protocol['max_treatment_hard_violations'],
        no_solution=b['false_recommendations'] <= protocol['max_treatment_false_recommendations_on_verified_no_solution'],
        exact=b['exact_hit_rate'] >= a['exact_hit_rate'] + protocol['min_exact_case_gain'],
        citation=support_pass,
        attribution=b['wrong_attribution'] <= protocol['max_treatment_wrong_attribution'])
    verified_no_solution = sum(c['solution_status'] == 'verified_no_solution' for c in private['cases'])
    missing = not verified_no_solution or a['citation_support'] is None or b['citation_support'] is None
    definite_failure = any(not gates[key] for key in ('gain', 'hard', 'no_solution', 'exact', 'attribution'))
    definite_failure |= not support_pass and all(r['citation_support'] is not None for r in (a,b))
    status = 'fail' if definite_failure else 'pass' if not missing and all(gates.values()) else 'insufficient'
    write(root / 'report.json', dict(status=status, gates=gates, methods=by_arm, gain=gain,
                                   paired_ci95=[low, high], verified_no_solution_cases=verified_no_solution,
                                   wins=int((differences > 0).sum()), ties=int((differences == 0).sum()),
                                   losses=int((differences < 0).sum()), per_case=outcomes,
                                   selection_agreement=[locked['agreed'], locked['total']],
                                   citation_agreement=[agreed, len(evidence)],
                                   citation_source_hashes=[sha(p) for p in files]))


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    commands = cli.add_subparsers(dest='command', required=True)
    p = commands.add_parser('freeze')
    p.add_argument('source', type=Path)
    p.add_argument('run', type=Path)
    for name in ('replay', 'lock-selection', 'report'):
        p = commands.add_parser(name)
        p.add_argument('run', type=Path)
        if name != 'replay':
            p.add_argument('reviews', type=Path, nargs='+')
    args = cli.parse_args()
    if args.command in ('lock-selection', 'report') and len(args.reviews) not in (2, 3):
        cli.error('Supply two reviewer files and, when verdicts disagree, one adjudication file')
    if args.command == 'freeze':
        freeze(args.source, args.run)
    elif args.command == 'replay':
        replay(args.run)
    elif args.command == 'lock-selection':
        lock_selection(args.run, args.reviews)
    else:
        report(args.run, args.reviews)
