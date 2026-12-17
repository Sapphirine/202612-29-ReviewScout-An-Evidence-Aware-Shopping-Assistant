import streamlit as st
import os
import json
import logging
import time
from copy import deepcopy
from html import escape
from uuid import uuid4
from pathlib import Path
from router import complete, MODEL, begin_metrics, get_metrics
from chat import respond
from electronics import load_catalog, respond as respond_catalog
from decisions import budget_label, comparison_rows, save_choice
from serving import load_backend, load_demo_backend, session_profile
from ranking_adapter import FilterRanker


DEMO_LAYOUT = r"""
<style>
html {
    font-size: calc(16px / var(--demo-browser-zoom, 1));
}
[data-testid="stMainBlockContainer"],
[data-testid="stBottomBlockContainer"] {
    width: 90%;
    max-width: none;
    margin-inline: auto;
    padding-inline: 0;
}
[data-testid="stMainBlockContainer"] {
    padding-top: 12vh;
}
[data-testid="stBottomBlockContainer"] {
    padding-block: 1vh 3vh;
}
[data-testid="stChatInput"] textarea {
    field-sizing: content;
    height: auto !important;
    min-height: 2.5rem !important;
    max-height: 8rem;
}
@media (min-width: 769px) {
    [data-testid="stSidebar"][aria-expanded="true"] {
        width: 23vw !important;
        min-width: 0;
        max-width: none;
    }
}
[class*="st-key-products_"] [data-testid="stHorizontalBlock"] {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 17rem), 1fr));
    gap: 1.25rem;
    align-items: start;
}
[class*="st-key-products_"] [data-testid="stColumn"] {
    width: 100%;
    min-width: 0;
    overflow-wrap: anywhere;
}
[class*="st-key-products_"] [data-testid="stImage"] img {
    width: 5.5rem;
    max-width: 100%;
}
.demo-card-media {
    display: grid;
    place-items: center;
    height: 7rem;
    margin-bottom: .75rem;
    border-radius: .5rem;
    background: rgba(128, 128, 128, .08);
    font-size: .875rem;
}
.demo-card-media img {
    width: 100%;
    height: 7rem;
    object-fit: contain;
}
.demo-card-title {
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 3;
    overflow: hidden;
    height: 3.75rem;
    line-height: 1.25rem;
    font-weight: 650;
}
.demo-card-price {
    margin-top: .5rem;
    line-height: 1.15rem;
    font-size: .875rem;
}
.demo-card-price span {
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    overflow: hidden;
    height: 2.3rem;
    opacity: .75;
}
</style>
<script>
(() => {
    if (!/Chrome\//.test(navigator.userAgent) || /Mobile/.test(navigator.userAgent)) return;
    const root = document.documentElement;
    const levels = [.25, .33, .5, .67, .75, .8, .9, 1, 1.1, 1.25, 1.5, 1.75, 2, 2.5, 3, 4, 5];
    function fitDemo() {
        const ratio = window.outerWidth / window.innerWidth;
        if (!Number.isFinite(ratio) || ratio <= 0) return;
        const zoom = levels.reduce((best, level) =>
            Math.abs(Math.log(level / ratio)) < Math.abs(Math.log(best / ratio)) ? level : best, 1);
        if (root.style.getPropertyValue('--demo-browser-zoom') !== String(zoom)) {
            root.style.setProperty('--demo-browser-zoom', zoom);
        }
    }
    window.reviewScoutResize?.abort();
    window.reviewScoutResize = new AbortController();
    window.addEventListener('resize', fitDemo, {signal: window.reviewScoutResize.signal});
    clearInterval(window.reviewScoutZoomTimer);
    window.reviewScoutZoomTimer = setInterval(fitDemo, 150);
    fitDemo();
})();
</script>
"""


@st.cache_resource
def catalog_data():
    return load_catalog()


@st.cache_resource
def backend_data(revision):
    if revision == 'ranking-demo-v2':
        return load_demo_backend(catalog_data())
    return load_backend(catalog_data())


def reset_search():
    st.session_state['turns'] = []
    st.session_state['choices'] = {}
    st.session_state.pop('query', None)
    st.session_state.pop('ratings', None)
    st.session_state.pop('editing_budget', None)
    st.session_state.pop('queued_search', None)
    st.session_state.pop('last_parsed_demo_search', None)
    st.session_state['task_started_at'] = time.time()
    st.session_state['search_generation'] = st.session_state.get('search_generation', 0) + 1
    for key in list(st.session_state):
        if key.startswith(('choice_', 'reason_')):
            del st.session_state[key]


def show_criteria(query):
    criteria = []
    if query.get('category'):
        criteria.append(query['category'].replace('_', ' ').capitalize())
    budget = query.get('pending_budget') or query
    if budget.get('budget_usd') is not None or budget.get('min_price_usd') is not None:
        criteria.append(budget_label(budget) + (' (confirm)' if query.get('pending_budget') else ''))
    criteria.extend(f"{c['field'].replace('_', ' ')}: {c['value']}" for c in query.get('must', []))
    criteria.extend(query.get('preferences', []))
    if query.get('scenario'):
        criteria.append(query['scenario'])
    if criteria:
        st.caption(' · '.join(criteria))


def queue_search(message, patch):
    st.session_state['queued_search'] = (message, patch)


def budget_controls(pending):
    keep, change = st.columns(2)
    keep.button('Keep budget', on_click=queue_search, args=('Keep the same budget', {'budget_action': 'keep'}))
    if change.button('Change budget'):
        st.session_state['editing_budget'] = True
    if st.session_state.get('editing_budget'):
        max_options = ['Strictly under', 'Up to and including', 'No maximum']
        min_options = ['No minimum', 'Strictly over', 'At least']
        with st.form('change_budget'):
            lower_op = pending.get('min_price_op')
            lower = st.selectbox('Minimum price', min_options, index={None: 0, 'gt': 1, 'gte': 2}[lower_op])
            min_amount = st.number_input('Minimum in USD', min_value=0.0, value=float(pending.get('min_price_usd') or 0))
            upper_op = pending.get('budget_op')
            boundary = st.selectbox('Budget boundary', max_options, index={None: 2, 'lt': 0, 'lte': 1}[upper_op])
            amount = st.number_input('New budget in USD', min_value=0.0, value=float(pending.get('budget_usd') or 0))
            if st.form_submit_button('Apply budget'):
                patch = {'budget_usd': None if boundary == max_options[2] else amount,
                         'budget_op': dict(zip(max_options, ('lt', 'lte', None)))[boundary],
                         'min_price_usd': None if lower == min_options[0] else min_amount,
                         'min_price_op': dict(zip(min_options, (None, 'gt', 'gte')))[lower]}
                queue_search('Set price: ' + budget_label(patch), patch)
                st.rerun()


def show_card(card, reason, real, interface, original=None):
    with st.container(border=True):
        if real and card.get('image_url'):
            st.image(card['image_url'], width=88)
        title = card['title']
        short = title.split(' | ', 1)[0]
        if len(short) > 88:
            short = short[:85].rsplit(' ', 1)[0] + '…'
        st.markdown('**' + short + '**')
        price = card['price_usd']
        verification = card.get('verification', {})
        if price is None:
            st.caption('Historical price unavailable')
        elif verification.get('price_scope') == 'parent_product':
            st.caption(f'${price:.2f} · Historical parent-product price · Date unknown')
        else:
            st.caption(f'${price:.2f} · Historical price')
        if reason:
            st.text(reason)
        if card['quote'] or original:
            label = 'Original reviews' if interface == 'Ordinary filters' or original else 'Read review excerpts'
            with st.expander(label):
                st.caption('Confirmed variant' if card.get('detail_asin') else 'Parent-product review' if real else 'Sample review')
                if original:
                    st.caption('Catalog excerpt · Relevance to your needs has not been assessed')
                for evidence in ([original] if original else card.get('evidence', [{'quote': card['quote']}])):
                    if evidence.get('support_kind'):
                        st.caption('Matches your needs' if evidence['support_kind'] == 'user_match' else 'Product reference')
                    st.text(evidence['quote'])
                    if evidence.get('evidence_id'):
                        st.caption('Evidence ID: ' + evidence['evidence_id'])
        if real and (verification or short != title):
            with st.expander('Product details'):
                if short != title:
                    st.text(title)
                if verification:
                    st.caption(f"Model identity: {verification['model']} · Image match: {verification['image_consistency']}")
        if real and card.get('product_url') and verification.get('product_link') == 'confirmed':
            st.link_button('View on Amazon', card['product_url'])


def show_demo_card(card, turn_id):
    title = card['title']
    verification = card.get('verification', {})
    image_url = card.get('image_url') or ''
    photo = (f'<img src="{escape(image_url, quote=True)}" alt="{escape(title, quote=True)}">'
             if image_url.startswith(('https://', 'http://')) else 'Image unavailable')
    price = card['price_usd']
    price_value = f'${price:.2f}' if price is not None else 'Price unavailable'
    price_note = ('Historical parent-product price · Date unknown'
                  if verification.get('price_scope') == 'parent_product' else 'Historical catalog price')
    evidence = card.get('evidence') or []
    original = card.get('retrieved_excerpt') if not evidence else None
    review_match = next((row for row in evidence if row.get('support_kind') == 'user_match'), None)
    spec_quotes = card.get('spec_quotes') or []
    summary = []
    if spec_quotes:
        summary.append(('Catalog specification', spec_quotes[0]))
    elif 'spec_quotes' in card:
        summary.append(('Specification unconfirmed', ''))
    elif card.get('scene_basis'):
        summary.append(('Catalog use-case signal', card['scene_basis']))
    if review_match:
        summary.append(('Matching review', review_match.get('support_reason') or review_match['quote']))
    elif card.get('scene_evidence_label'):
        summary.append(('Review evidence not found', card['scene_evidence_label']))
    else:
        summary.append(('No matching review evidence', ''))
    trace = card.get('ranking_trace')
    if trace and trace['signals']:
        summary.append(('Ranking signal', trace['signals'][0]))
    evidence_summary = ''.join(
        f'<div><strong>{label}</strong><span>{escape(fact)}</span></div>' for label, fact in summary
    )
    with st.container(border=True, key=f"demo_card_{turn_id}_{card['item_id']}"):
        st.html(
            f'<div class="demo-card-media">{photo}</div>'
            f'<div class="demo-card-title">{escape(title)}</div>'
            f'<div class="demo-card-price"><strong>{price_value}</strong><span>Historical price</span></div>'
            f'<div class="demo-card-evidence">{evidence_summary}</div>'
        )
        if trace:
            with st.expander(f"Why this ranked #{trace['position']}"):
                category = trace['category'].replace('_', ' ')
                price = f"${trace['price_usd']:g} (historical)" if trace['price_usd'] is not None else 'unknown price'
                st.text(f'Eligible result: {category}, {price}')
                if trace['required_model']:
                    st.text('Matches required model: ' + trace['required_model'])
                for feature in trace['verified_specs']:
                    st.text('Catalog confirms: ' + feature)
                for signal in trace['signals']:
                    st.text(signal)
                if trace['knn_seeds']:
                    st.text('Contributing ratings: ' + '; '.join(trace['knn_seeds']))
                if trace['semantic_excerpt']:
                    st.caption('Retrieved review excerpt. Suitability requires separate evidence.')
                    st.text(trace['semantic_excerpt'])
        if 'spec_quotes' in card:
            if card['spec_quotes']:
                with st.expander('Catalog specification'):
                    for quote in card['spec_quotes']:
                        st.text(quote)
        with st.expander('Review evidence'):
            excerpts = evidence or ([original] if original else [])
            if not excerpts:
                st.caption('No review evidence was shown for this result.')
            else:
                st.caption('Confirmed variant' if card.get('detail_asin') else 'Parent-product review')
                if original:
                    st.caption('Catalog excerpt · Relevance to your needs has not been assessed')
                for row in excerpts:
                    if row.get('support_kind'):
                        st.caption('Matches your needs' if row['support_kind'] == 'user_match' else 'Product reference')
                    if row.get('support_reason'):
                        st.text(row['support_reason'])
                    st.text(row['quote'])
                    if row.get('evidence_id'):
                        st.caption('Evidence ID: ' + row['evidence_id'])
        with st.expander('Product details'):
            st.text(title)
            st.caption(price_note)
            if card.get('scene_basis'):
                st.caption('Catalog use-case signal: ' + card['scene_basis'])
            if card.get('wireless_source'):
                st.caption('Wireless or Bluetooth is stated in the catalog product title.')
            if verification:
                st.caption(f"Model identity: {verification['model']} · Image match: {verification['image_consistency']}")
            if card.get('product_url') and verification.get('product_link') == 'confirmed':
                st.link_button('View on Amazon', card['product_url'])
            else:
                st.caption('Verified product link unavailable')


def show_decision(result):
    cards = result['cards']
    turn_id = result['turn_id']
    with st.expander('Compare these products'):
        st.dataframe(comparison_rows(result.get('query_snapshot') or {},cards), hide_index=True)
        st.caption('Budget checks use historical catalog prices. When a price is for the parent product, its observation date is unknown and it does not establish the price of a specific variant.')
    with st.form('decision_' + turn_id):
        index = st.radio('Your choice', list(range(len(cards)+1)),
                         format_func=lambda i: 'None of these' if i == 0 else f"{i}. {cards[i-1]['title']}",
                         key='choice_' + turn_id)
        reason = st.text_input('Why? (optional)', max_chars=1000, key='reason_' + turn_id)
        saved = st.form_submit_button('Save choice')
    if saved:
        selected = cards[index-1]['item_id'] if index else None
        save_choice(st.session_state['choices'],turn_id,result.get('query_snapshot'),result,selected,reason)
    record = st.session_state['choices'].get(turn_id)
    if record:
        label = next((c['title'] for c in cards if c['item_id'] == record['selected_item_id']), 'None of these')
        st.text('Saved choice: ' + label)
        st.caption('Recorded as a shopping preference for this turn.')



def manual_controls(catalog):
    current = st.session_state.get('query') or {}
    version = str(st.session_state.get('search_generation',0)) + '_' + str(len(st.session_state.get('turns',[])))
    with st.expander('Edit search conditions', expanded=not bool(current)):
        with st.form('conditions_' + version):
            categories = catalog['categories']
            category = st.selectbox('Product category',categories,index=categories.index(current.get('category')) if current.get('category') in categories else 0)
            options = ['No limit','Strictly under','Up to and including']
            budget = current.get('pending_budget') or current
            default = 0 if budget.get('budget_usd') is None else (1 if budget.get('budget_op') == 'lt' else 2)
            boundary = st.selectbox('Budget boundary',options,index=default)
            amount = st.number_input('Budget in USD',min_value=0.0,value=float(budget.get('budget_usd') or 60),step=1.0)
            pad_value = next((c['value'] for c in current.get('must',[]) if c['field']=='number_pad'),None)
            pad = st.selectbox('Number pad (keyboards only)', ['No requirement','Required','Must be absent'], index=0 if pad_value is None else (1 if pad_value else 2))
            preferences = st.text_input('Preferences (comma separated)',value=', '.join(current.get('preferences',[])))
            scenario = st.text_input('Shopping scenario',value=current.get('scenario',''))
            unsupported = st.text_input('Unverified required specifications (comma separated)',value=', '.join(current.get('unsupported_requirements',[])))
            submitted = st.form_submit_button('Apply conditions')
        st.caption('Applying explicitly confirms these conditions and budget. Clear a field to remove it. Unsupported requirements block recommendations.')
    if not submitted:
        return None
    switched = current.get('category') not in (None,category)
    return dict(category=category,budget_usd=None if boundary==options[0] else amount,
                budget_op=None if boundary==options[0] else ('lt' if boundary==options[1] else 'lte'),
                number_pad=None if category!='keyboard' or pad=='No requirement' else pad=='Required',
                preferences=[] if switched else [x.strip() for x in preferences.split(',') if x.strip()],
                scenario='' if switched else scenario,
                unsupported_requirements=[] if switched else [x.strip() for x in unsupported.split(',') if x.strip()])


def load_model_settings():
    if os.getenv('APP_OFFLINE') == '1':
        return
    env_file = Path(__file__).with_name('.env')
    if env_file.exists():
        for line in env_file.read_text(encoding='utf-8-sig').splitlines():
            name, separator, value = line.partition('=')
            if separator and name.strip() == 'OPENROUTER_API_KEY':
                os.environ[name.strip()] = value.strip().strip('"').strip("'")


def show_chat():
    st.set_page_config(page_title="ReviewScout", layout="wide", initial_sidebar_state="collapsed")
    st.html(DEMO_LAYOUT, unsafe_allow_javascript=True)
    st.title("ReviewScout")
    load_model_settings()
    mode = st.sidebar.selectbox('Data source', ['Real Electronics catalog', 'Synthetic keyboard golden example'])
    if st.session_state.get('mode') != mode:
        reset_search()
        st.session_state['mode'] = mode
    real = mode.startswith('Real')
    catalog = catalog_data() if real else None
    try:
        backend, demo_profiles, backend_label = backend_data('evidence-v3') if real else (None, {}, 'Synthetic')
    except (ValueError, KeyError, OSError, ImportError, AttributeError):
        st.error('Cannot load the configured serving package. Verify its version and factory configuration.')
        st.stop()
    turns = st.session_state.setdefault('turns', [])
    st.session_state.setdefault('choices', {})
    with st.sidebar:
        st.sidebar.caption(f"{catalog['release_id']} · {backend_label}" if real else 'Synthetic catalog and reviews')
        available = bool(os.getenv("OPENROUTER_API_KEY"))
        online = st.toggle("Use Qwen4 35B A3B via OpenRouter", value=available, disabled=not available)
        st.caption(MODEL if online else "Offline mode · No API calls")
        interface = st.radio('Shopping interface', ['Assistant','Ordinary filters']) if real else 'Assistant'
        filter_page = int(st.number_input('Filter result page',min_value=1,value=1,step=1)) if real and interface=='Ordinary filters' else 1
        study = st.checkbox('Enable decision study')
        with st.expander('Decision study setup'):
            st.caption('Use anonymous IDs. Set these before starting a task; choice records preserve the setup used for each search.')
            participant = st.text_input('Anonymous participant ID')
            task = st.text_input('Task ID')
            order = st.selectbox('Interface order',['Not assigned','Filters first','Assistant first'])
            if st.button('Start task timer'):
                st.session_state['task_started_at'] = time.time()
        profile = {'kind':'anonymous'}
        config = 'full'
        replay = False
        if real:
            with st.expander('Personalization and comparison'):
                st.caption('Ratings are explicit preferences, separate from shopping choices. Mock B does not use them; factor coverage and personalization require B.')
                ratings = st.session_state.setdefault('ratings',{})
                known = sorted({c['item_id'] for _,r in turns for c in r['cards'] if c['category'] == (st.session_state.get('query') or {}).get('category')})
                if known:
                    item = st.selectbox('A product you know',known,format_func=lambda i: catalog['products'][i]['title'])
                    stars = st.selectbox('Your rating',['Skip',1,2,3,4,5])
                    if st.button('Save rating') and stars != 'Skip':
                        ratings[item] = stars
                if st.button('Clear ratings'):
                    ratings.clear()
                profile_mode = st.selectbox('Profile',['Anonymous','Session ratings']+list(demo_profiles))
                if profile_mode == 'Session ratings':
                    profile = session_profile(ratings)
                elif profile_mode in demo_profiles:
                    profile = deepcopy(demo_profiles[profile_mode])
                config = st.selectbox('Ranking configuration',['full','text','text_review','text_als'])
                st.caption('Configuration and profile schemas must be confirmed with B before external serving acceptance.')
                replay = st.button('Replay current conditions',disabled=not bool(st.session_state.get('query')))
        query_patch = manual_controls(catalog) if real else None
    if replay:
        query_patch = {'category':st.session_state['query']['category']}
    question = st.chat_input("Ask about electronics or change your budget", disabled=real and interface=='Ordinary filters')
    if query_patch is not None:
        question = 'Search with edited conditions'
    queued = st.session_state.pop('queued_search', None)
    if queued is not None:
        question, query_patch = queued
    if question:
        st.session_state.pop('editing_budget', None)
    begin_metrics()
    started = time.perf_counter()
    if question:
        previous = st.session_state.get('query')
        with st.spinner('Checking your request and review evidence…'):
            if real:
                query, reply = respond_catalog(question, previous, catalog, complete if online and interface=='Assistant' else None, query_patch=query_patch,ranker=backend if interface=='Assistant' else FilterRanker(catalog,filter_page),profile=profile,config=config if interface=='Assistant' else 'filters')
            else:
                query, reply = respond(question, st.session_state.get("query"), complete=complete if online else None)
        st.session_state["query"] = query
        reply['query_snapshot'] = deepcopy(query)
        reply['turn_id'] = uuid4().hex
        reply['request_id'] = reply['turn_id']
        reply['interface'] = interface
        reply['profile_snapshot'] = deepcopy(profile)
        reply['experiment'] = dict(participant_id=participant,task_id=task,order=order)
        reply['task_started_at'] = st.session_state.setdefault('task_started_at',time.time())
        reply['elapsed_seconds'] = round(time.perf_counter()-started,4)
        reply['model_calls'] = get_metrics()
        reply['offline'] = not online
        if interface == 'Ordinary filters':
            reply['recommendations'] = []
            reply['filter_page'] = filter_page
            if reply.get('backend') == 'filters':
                reply['explanation'] += ' Filter page ' + str(filter_page) + '. Products are ordered by catalog ID.'
        turns.append((question, reply))
        if real and query != previous:
            st.rerun()
    if turns:
        st.button('Start new search', on_click=reset_search)
    else:
        st.write('Find electronics that fit your needs and check the reviews behind each result.')
        if real:
            first, second = st.columns(2)
            for column, label, category, amount in [
                (first, 'Find a keyboard under $60', 'keyboard', 60),
                (second, 'Find earbuds under $100', 'earbuds', 100),
            ]:
                column.button(label, on_click=queue_search, args=(label, {
                    'category': category, 'budget_usd': amount, 'budget_op': 'lt'
                }))
        else:
            st.button('Try a quiet keyboard under $60', on_click=queue_search,
                      args=('A quiet keyboard under $60 for a shared office. It must have a number pad.', None))
    show_criteria(st.session_state.get('query') or {})
    for question, reply in turns:
        with st.chat_message('user'):
            st.text(question)
        with st.chat_message('assistant'):
            explanation = reply['explanation']
            if reply.get('backend') == 'mock':
                explanation = explanation.replace(' These are filter matches; personalized ordering is not connected yet.', '')
            st.text(explanation)
            reasons = {r['item_id']: r['reason'] for r in reply.get('recommendations', [])}
            cards = reply['cards']
            columns = st.container(key='products_' + reply['turn_id']).columns(len(cards)) if cards else []
            for column, card in zip(columns, cards):
                evidence = card.get('evidence') or []
                reason = evidence[0].get('support_reason') if evidence else reasons.get(card.get('item_id'))
                original = None
                if real and reply.get('offline') and reply.get('backend') == 'mock' and not evidence:
                    ids = catalog['by_item'].get(card['item_id'], [])
                    if ids:
                        original = catalog['evidence'][ids[0]]
                with column:
                    show_card(card, reason, real, reply['interface'], original)
    current = st.session_state.get('query') or {}
    if real and current.get('pending_budget'):
        budget_controls(current['pending_budget'])
    elif real and len(turns) == 1 and current.get('category') == 'keyboard' and interface == 'Assistant':
        st.button('Switch to headphones', on_click=queue_search,
                  args=('What about headphones?', {'category': 'headphones'}))
    if real:
        st.caption(f'Demo mode · {backend_label} · Historical prices')
    if study and real and turns:
        with st.sidebar:
            with st.expander('Record a shopping choice'):
                for _, reply in turns:
                    if reply['status'] in ('ok', 'explanation_fallback', 'explanation_partial', 'no_matches'):
                        show_decision(reply)
    if turns:
        latest = turns[-1][1]
        with st.sidebar.expander('Request details'):
            st.json({key: latest[key] for key in ('request_id', 'status', 'backend', 'release_id', 'elapsed_seconds', 'model_calls', 'evidence_diagnostics') if key in latest})
        st.sidebar.download_button('Download request metrics',json.dumps([dict(request_id=r['request_id'],status=r.get('status'),elapsed_seconds=r['elapsed_seconds'],model_calls=r['model_calls']) for _,r in turns],indent=2),file_name='request_metrics.json')
    if st.session_state['choices']:
        st.sidebar.download_button('Download choices (JSON)',
                           json.dumps(list(st.session_state['choices'].values()),ensure_ascii=False,indent=2),
                           file_name='reviewscout_choices.json',mime='application/json')
        st.sidebar.caption('Choices are stored in this browser session. Download before starting a new search.')

DEMO_MODES = {
    'Base Agent': 'text',
    '+ Product Reviews': 'text_review',
    '+ ALS': 'text_als',
    '+ Reviews & Item-KNN': 'itemknn',
    '+ Review Semantic Search': 'review_semantic',
}
PERSONALIZED_MODES = {'text_als': 'ALS', 'itemknn': 'Item-KNN'}
DEMO_RATING_ITEMS = {
    'B07S764D9V': 'Panasonic ErgoFit wired earbuds',
    'B079ZNCN64': 'JLab JBuds Pro Bluetooth earbuds',
    'B003MB0YDC': 'Sony PIIQ headphones',
    'B01ARN28SQ': 'Retekess V115 portable radio',
}
DEMO_REQUEST = 'Find headphones for commuting under $80.'
DEMO_FOLLOWUP = 'Make it under $60.'
DEMO_PATCH = {'category': 'headphones', 'scenario': 'commuting', 'budget_usd': 80, 'budget_op': 'lt',
              'min_price_usd': None, 'min_price_op': None, 'wireless': None, 'unsupported_requirements': []}
DEMO_LOGGER = logging.getLogger('reviewscout.demo')


def show_demo_criteria(query):
    with st.container(border=True):
        st.subheader('Current search')
        if not query or not query.get('category'):
            st.caption('Start a conversation to set your search conditions.')
            return
        category = query['category'].replace('_', ' ').capitalize()
        st.markdown(f"**{category}**")
        pending = query.get('pending_budget')
        if query.get('price_conflict'):
            st.text('Price pending: ' + query['price_conflict'])
            if query.get('min_price_usd') is not None or query.get('budget_usd') is not None:
                st.text('Last valid price: ' + budget_label(query))
        else:
            st.text(('Confirm price: ' if pending else 'Price: ') + budget_label(pending or query))
        if query.get('scenario'):
            st.text('Use case: ' + query['scenario'])
        if query.get('required_model'):
            st.text('Required model: ' + query['required_model'])
        if query.get('must'):
            st.text('Must have: ' + ', '.join(
                c['field'].replace('_', ' ') if c['value'] else 'no ' + c['field'].replace('_', ' ')
                for c in query['must']
            ))
        if query.get('preferences'):
            st.text('Preferences: ' + ', '.join(query['preferences']))
        if query.get('unsupported_requirements'):
            st.text('Cannot verify: ' + ', '.join(query['unsupported_requirements']))


def demo_ratings(catalog, rating_items, query):
    st.subheader('Rate products you’ve used')
    ratings = st.session_state.setdefault('ratings', {})
    choices = ['Skip', 1, 2, 3, 4, 5]
    generation = st.session_state.get('search_generation', 0)
    with st.form('demo_ratings'):
        draft = {}
        for item_id, label in DEMO_RATING_ITEMS.items():
            if item_id in rating_items and item_id in catalog['products']:
                value = st.selectbox(label, choices, index=choices.index(ratings.get(item_id, 'Skip')),
                                     key=f'demo_star_{generation}_{item_id}')
                if value != 'Skip':
                    draft[item_id] = value
        submitted = st.form_submit_button('Apply ratings', disabled=not (rating_items & DEMO_RATING_ITEMS.keys()))
    count = len(ratings)
    st.caption(f'{count} saved rating' + ('' if count == 1 else 's'))
    if submitted:
        st.session_state['ratings'] = draft
        if query and query.get('category') and not query.get('pending_budget') and not query.get('price_conflict'):
            label = 'Apply my ratings to this search' if draft else 'Clear my ratings and repeat this search'
            queue_search(label, {'category': query['category']})
        st.rerun()


def demo_update_feedback(previous, current):
    if not current:
        return ''
    previous = previous or {}
    price_fields = ('budget_usd', 'budget_op', 'min_price_usd', 'min_price_op')
    price_changed = any(previous.get(field) != current.get(field) for field in price_fields)
    old_features = (previous.get('spec_state') or {}).get('features', {})
    new_features = (current.get('spec_state') or {}).get('features', {})
    changes = []
    if previous.get('category') != current.get('category'):
        changes.append('Product category updated: ' + current['category'].replace('_', ' ').capitalize())
    if previous.get('required_model') != current.get('required_model'):
        changes.append('Required model: ' + current['required_model'] if current.get('required_model') else 'Model requirement removed')
    if previous.get('scenario') != current.get('scenario'):
        changes.append('Use case updated: ' + (current.get('scenario') or 'Any use'))
    if previous.get('must', []) != current.get('must', []):
        changes.append('Required filters updated')
    if previous.get('preferences', []) != current.get('preferences', []):
        changes.append('Preferences updated')
    if price_changed:
        changes.append('Budget updated: ' + budget_label(current))
    if old_features != new_features:
        from spec_dialogue import FIELDS
        for feature, strength in new_features.items():
            if old_features.get(feature) != strength:
                label = 'preferred' if strength == 'preference' else 'required'
                changes.append(f'{FIELDS[feature]} is now {label}')
        for feature in old_features.keys() - new_features.keys():
            changes.append(f'{FIELDS[feature]} removed')
    if changes:
        if not price_changed and current.get('budget_usd') is not None:
            changes.append('Budget unchanged')
        if current.get('scenario') and previous.get('scenario') == current['scenario']:
            changes.append(current['scenario'].capitalize() + ' retained')
        if new_features and old_features == new_features:
            changes.append('Specification requirements retained')
    return ' · '.join(changes) or 'Search conditions unchanged'


WORKSPACE_STYLE = r'''<style>
.stApp,[data-testid=stHeader],[data-testid=stBottom] {background:#191b1a;color:#f1f0eb}
[data-testid=stSidebar]{background:#222624;color:#f1f0eb;border-right:1px solid #383d39}
[data-testid=stMainBlockContainer],[data-testid=stBottomBlockContainer]{max-width:1320px;margin:auto;width:100%;padding-inline:clamp(16px,3.5vw,48px)}
[data-testid=stBottomBlockContainer]{padding-bottom:max(16px,env(safe-area-inset-bottom))}
[data-testid=stMainBlockContainer]{padding-top:4rem}
.stApp :is(h1,h2,h3,p,label,[data-testid=stText]){color:#f1f0eb;overflow-wrap:anywhere}
.stApp [data-testid=stCaptionContainer] p{color:#b6bfb8}
.stApp :is(button,[data-testid=stChatInput]){background:#282e2a;color:#f1f0eb;border-color:#4a544d;border-radius:10px}
.stApp button:hover{border-color:#a9d4bf;color:#d3eddf;background:#313c35}
.stApp :is(button,textarea,a):focus-visible{outline:2px solid #b1e1c8;outline-offset:2px}
.stApp [data-testid=stChatInput] div:has(textarea){background:#282e2a!important;color:#f1f0eb}
.stApp [data-testid=stChatInput] textarea{color:#f1f0eb!important;-webkit-text-fill-color:#f1f0eb;caret-color:#c6e7d6;min-height:48px;max-height:120px;background:#282e2a!important}
.stApp [data-testid=stChatInput] textarea::selection{background:#b1e1c8;color:#172019;-webkit-text-fill-color:#172019}
.stApp [data-testid=stChatInput] textarea::placeholder{-webkit-text-fill-color:#bcc4be;opacity:1}
.stApp [data-testid=stChatInput] button:not(:disabled){background:#b1e1c8;color:#172019}
.stApp [data-testid=stChatInput] button:disabled{opacity:.55}
.stApp [data-testid=stChatInput] textarea::placeholder{color:#bcc4be}
[data-testid=stChatMessage]{background:transparent;padding-inline:0;min-width:0}
[data-testid=stChatMessage] pre{white-space:pre-wrap;overflow-wrap:anywhere;min-width:0}
[class*=st-key-demo_card_] [data-testid=stExpander] :is(pre,p){white-space:pre-wrap;overflow-wrap:anywhere;min-width:0}
[class*=st-key-products_] [data-testid=stHorizontalBlock]{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;align-items:stretch}
[class*=st-key-products_] [data-testid=stColumn]{width:100%;min-width:0}
[class*=st-key-demo_card_]{background:#222624;border:1px solid #3d473f;border-radius:14px}
.demo-card-media{display:grid;place-items:center;background:#ecece6;color:#414943;min-height:120px;border-radius:9px;margin-bottom:12px;overflow:hidden}
.demo-card-media img{width:100%;height:132px;object-fit:contain}
.demo-card-title{color:#f1f0eb;font-weight:650;line-height:1.35;min-height:2.7em;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;overflow-wrap:anywhere}
.demo-card-price strong{display:block;font-size:1.45rem;font-variant-numeric:tabular-nums;color:#c6e7d6;margin-top:8px}
.demo-card-price span{font-size:.75rem;color:#b6bfb8}
.shop-home{text-align:center;padding-block:clamp(32px,14vh,136px) 22px}
.shop-home h1{font-size:clamp(1.85rem,4vw,3.25rem);letter-spacing:-.045em;margin:0}
.shop-home p{color:#bcc4be;margin:.65rem 0 0}
[data-testid=stExpander] details{background:#222624;border-color:#46534b}
[data-testid=stExpander] details > summary{background:#282e2a!important;color:#f1f0eb}
[data-testid=stExpander] details > summary :is(p,span,svg){color:#f1f0eb}
[data-testid=stExpander] details > summary:hover,
[data-testid=stExpander] details[open] > summary{background:#313c35!important}
[data-testid=stExpander] details > summary:focus-visible{outline:2px solid #b1e1c8;outline-offset:-2px}
.demo-user-turn{display:flex;justify-content:flex-end;margin-block:8px 4px}
.demo-user-bubble{box-sizing:border-box;max-width:min(76%,760px);background:#293d34;color:#f1f0eb;border:1px solid #465e51;border-radius:16px 16px 4px 16px;padding:11px 16px;white-space:pre-wrap;overflow-wrap:anywhere}
.demo-agent-label{color:#c6e7d6;font-size:.8rem;font-weight:650}


/* Streamlit also sets colors on the text leaves and the bottom gradient layer. */
.stApp [data-testid=stText],.stApp [data-testid=stText] :is(pre,div,span),
.stApp [data-testid=stMarkdownContainer] :is(p,li,strong){color:#f1f0eb}
[data-testid=stBottom], [data-testid=stBottom] > div,
[data-testid=stBottomBlockContainer]{background:#191b1a !important}
.stApp [data-testid=stChatInput] {border:1px solid #69776d;box-shadow:none!important}
.stApp [data-testid=stChatInput]:focus-within{border-color:#b1e1c8;box-shadow:0 0 0 1px #b1e1c8!important}
.stApp [data-testid=stChatInput] div:has(textarea){border-color:transparent!important;box-shadow:none!important}
.stApp [data-testid=stChatInput] textarea:focus{outline:none}
.demo-card-evidence{display:grid;gap:6px;margin:12px 0 0;font-size:.82rem;color:#c6d1c9}
.demo-card-evidence strong{display:block;color:#e6eee9;font-weight:600}
.demo-card-evidence span{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden}
.demo-card-evidence > div{min-height:4.5em}
.demo-card-evidence strong{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.demo-update{color:#c6e7d6;border-inline-start:2px solid #9ac9ae;padding:6px 10px;margin-bottom:6px}
[data-testid=stSidebar] [data-testid=stText] :is(pre,div,span){color:#c6d1c9}
@media(max-width:760px){
 .demo-user-bubble{max-width:90%}
 [data-testid=stMainBlockContainer]{padding-top:3.4rem}
 [class*=st-key-products_] [data-testid=stHorizontalBlock],[class*=st-key-shop_examples] [data-testid=stHorizontalBlock]{display:grid;grid-template-columns:minmax(0,1fr)}
 [class*=st-key-shop_examples] [data-testid=stColumn]{width:100%;min-width:0}
}
</style>'''


def direct_filter_patch(message, previous):
    import re
    from spec_dialogue import CATEGORIES

    text = message.strip().lower().rstrip('.!?')
    switch = re.fullmatch(
        r'(?:switch|change) to (.+?)(?: instead)?(?:[.,] keep (?:the )?same budget)?', text)
    if switch:
        for category, pattern in CATEGORIES.items():
            if re.fullmatch(pattern + 's?', switch[1]):
                patch = {'category': category}
                if 'keep' in text:
                    patch['budget_action'] = 'keep'
                return patch
    if (previous or {}).get('category') == 'keyboard':
        if re.fullmatch(r'(?:a )?(?:number pad|numpad) is required', text):
            return {'number_pad': True}
        if re.fullmatch(r'(?:remove|drop) the (?:number pad|numpad) requirement(?:[.,] keep .+ required)?', text):
            return {'number_pad': None}
    return None


def show_demo():
    st.set_page_config(page_title='ReviewScout', layout='wide', initial_sidebar_state='auto')
    st.html(WORKSPACE_STYLE)
    load_model_settings()
    catalog = catalog_data()
    try:
        backend, _, backend_label = backend_data('ranking-demo-v2')
    except (ValueError, KeyError, OSError, ImportError, AttributeError):
        logging.getLogger(__name__).exception('Recommendation service startup failed')
        st.error('Cannot load the configured recommendation service.')
        st.stop()

    if backend_label == 'Mock B':
        st.error('Connect the B serving package to run this demo.')
        st.stop()
    online = os.getenv('APP_OFFLINE') != '1' and bool(os.getenv('OPENROUTER_API_KEY'))
    turns = st.session_state.setdefault('turns', [])
    previous = st.session_state.get('query')
    with st.sidebar:
        st.subheader('ReviewScout')
        st.button('New search', on_click=reset_search, use_container_width=True)
        show_demo_criteria(previous)
        if previous and previous.get('spec_state'):
            from spec_dialogue import FIELDS
            for feature, strength in previous['spec_state']['features'].items():
                st.text(f'{"Preferred" if strength == "preference" else "Required"}: {FIELDS[feature]}')
        with st.expander('Ranking options'):
            mode = st.radio('Ranking mode', list(DEMO_MODES), key='demo_ranking_mode')
            config = DEMO_MODES[mode]
            if config in PERSONALIZED_MODES:
                items = backend.knn_rating_items if config == 'itemknn' else backend.rating_items
                demo_ratings(catalog, items, previous)
            if (previous and previous.get('category') and not previous.get('pending_budget')
                    and not previous.get('price_conflict')):
                st.button('Run this ranking', on_click=queue_search,
                          args=('Run this ranking for my current search', {'category': previous['category']}))
    if turns and turns[-1][0] == DEMO_REQUEST and previous and not previous.get('pending_budget'):
        with st.bottom:
            st.button('Make it under $60', on_click=queue_search,
                      args=(DEMO_FOLLOWUP, {'budget_usd': 60, 'budget_op': 'lt'}))
    question = st.chat_input('Ask about products or change your budget', key='demo_message')
    query_patch = None
    queued = st.session_state.pop('queued_search', None)
    last_search = st.session_state.get('last_parsed_demo_search')
    parsed_query_reusable = bool(previous and not previous.get('pending_budget') and not previous.get('price_conflict'))
    if queued is not None:
        question, query_patch = queued
    elif question and question.strip().casefold() == DEMO_REQUEST.casefold():
        query_patch = DEMO_PATCH
    elif question and parsed_query_reusable and last_search == (question.strip(), previous):
        # Rank the same validated request again when comparing modes.
        query_patch = {'category': previous['category']}
    elif question and not online and previous and question.strip().casefold() == DEMO_FOLLOWUP.casefold():
        query_patch = {'budget_usd': 60, 'budget_op': 'lt'}

    if question:
        st.session_state.pop('editing_budget', None)
        request_id = uuid4().hex
        begin_metrics()
        profile = session_profile(st.session_state.get('ratings', {}))
        with st.spinner('Searching…'):
            from demo_query import route
            query, reply = route(question, previous, catalog, complete if online else None,
                                 query_patch=query_patch, fallback_patch=direct_filter_patch,
                                 ranker=backend, profile=profile, config=config)
        if (online and query_patch is None and reply['status'] in
                {'ok', 'no_matches', 'explanation_fallback', 'explanation_partial'}):
            st.session_state['last_parsed_demo_search'] = (question.strip(), deepcopy(query))
        st.session_state['query'] = query
        reply['mode'] = mode
        if question == 'Run this ranking for my current search' and turns and reply.get('cards'):
            latest = turns[-1][1]
            reply['top_three_unchanged'] = [c['item_id'] for c in reply['cards']] == [c['item_id'] for c in latest['cards']]
        reply['turn_id'] = request_id
        if reply['status'] in {'ok', 'no_matches', 'explanation_fallback', 'explanation_partial'}:
            reply['update_feedback'] = demo_update_feedback(previous, query)
        elif reply['status'] in {'clarification','price_conflict','model_error','update_unavailable','ranking_error'}:
            reply['update_feedback'] = 'No new results. Earlier cards are from the previous search.'
        if reply['status'] == 'model_error':
            details = reply['model_failure']
            parse_call = next((call for call in get_metrics() if call['task'] == 'parse'), {})
            DEMO_LOGGER.warning('model_search_failed %s', json.dumps({
                'request_id': request_id, 'model': MODEL, 'config': config,
                'elapsed_seconds': parse_call.get('elapsed_seconds'), **details,
            }))
        turns.append((question, reply))
        if query != previous:
            st.rerun()

    if not turns:
        st.html('<section class="shop-home"><h1>What are you shopping for?</h1><p>Compare electronics by budget, use and the specs that matter.</p></section>')
        with st.container(key='shop_examples'):
            commute, calls, display = st.columns(3)
            with commute:
                st.button(DEMO_REQUEST, on_click=queue_search, args=(DEMO_REQUEST, DEMO_PATCH), use_container_width=True)
            with calls:
                label = 'For conference calls I need headphones with a boom mic or microphone mute, priced under $95.'
                st.button('Meeting headset with mic mute', on_click=queue_search, args=(label, None), use_container_width=True, disabled=not online)
            with display:
                label = 'Find monitors under $165. An IPS panel is a must.'
                st.button('IPS monitor under $165', on_click=queue_search, args=(label, None), use_container_width=True, disabled=not online)
        if config == 'itemknn':
            label = 'Find audio gear for listening to music at home under $100.'
            st.button(label, on_click=queue_search, args=(label, {
                'category': 'audio', 'scenario': 'listening to music at home',
                'budget_usd': 100, 'budget_op': 'lt'}))
        if not online:
            st.caption('The sample conversation works offline. Free-form requests require the online model.')
        return

    for index, (message, reply) in enumerate(turns):
        st.html(
            '<div class="demo-user-turn" role="group" aria-label="Your message">'
            f'<div class="demo-user-bubble">{escape(message)}</div></div>'
        )
        with st.chat_message('assistant'):
            st.html('<div class="demo-agent-label">ReviewScout</div>')
            if reply.get('update_feedback'):
                st.html(f'<div class="demo-update">{escape(reply["update_feedback"])}</div>')
            st.markdown(reply['explanation'].replace('$', r'\$'))
            if reply['status'] in {'model_error', 'update_unavailable'} and index == len(turns) - 1:
                st.button('Retry', key='retry_' + reply['turn_id'],
                          on_click=queue_search, args=(message, None))
            algorithm = reply.get('config')
            state = reply.get('algorithm_status')
            if reply.get('executed_mode'):
                labels = {value: label.removeprefix('+ ') for label,value in DEMO_MODES.items()}
                st.caption('Ranking used: ' + labels[reply['executed_mode']])
            if reply.get('top_three_unchanged'):
                st.caption('Top 3 unchanged after reranking.')
            if algorithm == 'itemknn' and state:
                st.caption({'active': 'Item-KNN contributed to these results.',
                            'no_matching_neighbors': 'Item-KNN found no neighbors in the displayed results.',
                            'inactive': 'Item-KNN inactive · No usable positive ratings.'}[state])
            elif algorithm == 'review_semantic' and state:
                st.caption({'active': 'Review Semantic Search contributed to these results.',
                            'unavailable': 'Review Semantic Search unavailable · Using lexical search.',
                            'inactive': 'No semantic review matches in the displayed results.'}[state])
            elif algorithm == 'text_als' and not reply.get('valid_feedback_count'):
                st.caption('ALS inactive · No usable ratings')
            cards = reply['cards']
            columns = st.container(key='products_' + reply['turn_id']).columns(len(cards)) if cards else []
            for column, card in zip(columns, cards):
                with column:
                    show_demo_card(card, reply['turn_id'])

    current = st.session_state.get('query') or {}
    if current.get('pending_budget'):
        budget_controls(current['pending_budget'])


if os.getenv('APP_VIEW') == 'tools':
    show_chat()
else:
    show_demo()
