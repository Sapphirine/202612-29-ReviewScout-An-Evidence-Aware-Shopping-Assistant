"""Presentation facts and session-only choice records."""
from copy import deepcopy
from datetime import datetime, timezone
import time
from ranking_adapter import price_matches


def budget_label(query):
    parts = []
    minimum, maximum = query.get('min_price_usd'), query.get('budget_usd')
    if minimum is not None:
        operator = 'Over' if query['min_price_op'] == 'gt' else 'At least'
        parts.append(f'{operator} ${minimum:g}')
    if maximum is not None:
        operator = 'Under' if query['budget_op'] == 'lt' else 'Up to and including'
        parts.append(f'{operator} ${maximum:g}')
    return ' · '.join(parts) or 'No price limit'


def comparison_rows(query, cards):
    rows = []
    for index,card in enumerate(cards,1):
        price = card['price_usd']
        has_limit = any(query.get(key) is not None for key in ('min_price_usd', 'budget_usd'))
        budget_status = 'No limit'
        if has_limit:
            budget_status = 'Unknown' if price is None else ('Within budget' if price_matches(price, query) else 'Outside budget')
        row = {'Product':f"{index}. {card['title']}",
               'Historical price':f'${price:.2f}' if price is not None else 'Unknown',
               'Budget':budget_status, 'Preference matching':'Not evaluated',
               'Review scope':'Confirmed variant' if card.get('detail_asin') else 'Parent product',
               'Review excerpts':len(card.get('evidence',[])),
               'Verified link':'Catalog link present' if card.get('product_url') else 'Unavailable'}
        for condition in query.get('must',[]):
            actual = card['attributes'].get(condition['field'],{}).get('value')
            row[condition['field']] = 'Unknown' if actual is None else ('Satisfied' if actual == condition['value'] else 'Not satisfied')
        rows.append(row)
    return rows


def save_choice(records, turn_id, query, result, selected_item_id, reason):
    candidates = [card['item_id'] for card in result['cards']]
    if selected_item_id is not None and selected_item_id not in candidates:
        raise ValueError('Choice is not in this turn')
    records[turn_id] = dict(turn_id=turn_id, query=deepcopy(query), candidate_ids=candidates,
                            selected_item_id=selected_item_id, reason=reason,
                            release_id=result.get('release_id'), backend=result.get('backend'),
                            config=result.get('config'),
                            selected_at=datetime.now(timezone.utc).isoformat(),
                            request_id=result.get('request_id',turn_id),
                            experiment=deepcopy(result.get('experiment',{})),
                            interface=result.get('interface','assistant'),
                            profile=deepcopy(result.get('profile_snapshot',{})),
                            filter_page=result.get('filter_page'),
                            task_elapsed_seconds=round(max(0,time.time()-result.get('task_started_at',time.time())),3),
                            result_status=result.get('status'),
                            system_elapsed_seconds=result.get('elapsed_seconds'))
