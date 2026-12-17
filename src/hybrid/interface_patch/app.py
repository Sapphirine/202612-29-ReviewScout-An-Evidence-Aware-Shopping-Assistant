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
from serving import load_backend, session_profile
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


def show_demo_card(card):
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
    with st.container(border=True, key='demo_card_' + card['item_id']):
        st.html(
            f'<div class="demo-card-media">{photo}</div>'
            f'<div class="demo-card-title">{escape(title)}</div>'
            f'<div class="demo-card-price"><strong>{price_value}</strong><span>{price_note}</span></div>'
        )
        with st.popover('Review evidence', width='stretch'):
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
                    st.caption('Evidence ID: ' + row['evidence_id'])
        with st.popover('Product details', width='stretch'):
            st.text(title)
            if card.get('scene_relevance'):
                hint = card['scene_relevance'].get('catalog_hint')
                st.caption('Catalog use-case hint: ' + hint if hint else 'Use-case suitability is unverified.')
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
    if os.getenv('B_HYBRID_OFFLINE') == '1':
        os.environ['OPENROUTER_API_KEY'] = ''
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
                config = st.selectbox('Ranking configuration',['full','text','text_review','semantic','semantic_rerank'])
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
    '+ Semantic Retrieval': 'semantic',
    '+ Semantic & Reranker': 'semantic_rerank',
    '+ Semantic, Reranker & Item-KNN': 'full',
}
PERSONALIZED_MODES = {'full'}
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
    category = (query or {}).get('category')
    options = sorted(i for i in rating_items if i in catalog['products'] and
                     (category is None or catalog['products'][i]['category'] == category))
    selected = st.multiselect('Products you have actually used', options,
                             default=[i for i in ratings if i in options], max_selections=5,
                             format_func=lambda i: catalog['products'][i]['title'],
                             key=f'demo_known_products_{generation}_{category}')
    st.caption('Choose only products you know. Leaving ratings empty uses query relevance.')
    with st.form('demo_ratings'):
        draft = {}
        for item_id in selected:
            label = catalog['products'][item_id]['title']
            if item_id in rating_items and item_id in catalog['products']:
                value = st.selectbox(label, choices, index=choices.index(ratings.get(item_id, 'Skip')),
                                     key=f'demo_star_{generation}_{item_id}')
                if value != 'Skip':
                    draft[item_id] = value
        submitted = st.form_submit_button('Apply ratings', disabled=not bool(options) and not bool(ratings))
    count = sum(value >= 4 and item in rating_items for item, value in ratings.items())
    st.caption(f'Item-KNN profile: {count} usable positive ratings'
               if count else 'Item-KNN inactive: no usable positive ratings')
    if submitted:
        st.session_state['ratings'] = draft
        if query and query.get('category') and not query.get('pending_budget') and not query.get('price_conflict'):
            label = 'Apply my ratings to this search' if draft else 'Clear my ratings and repeat this search'
            queue_search(label, {'category': query['category']})
        st.rerun()


def show_demo():
    st.set_page_config(page_title='ReviewScout', layout='wide', initial_sidebar_state='expanded')
    st.html(DEMO_LAYOUT, unsafe_allow_javascript=True)
    load_model_settings()
    catalog = catalog_data()
    try:
        backend, _, backend_label = backend_data('reviewed-demo-v1')
    except (ValueError, KeyError, OSError, ImportError, AttributeError):
        logging.getLogger('reviewscout.backend').exception('Failed to load the recommendation backend')
        st.error('Cannot load the configured recommendation service.')
        st.stop()

    if backend_label == 'Mock B':
        st.error('Connect the B serving package to run this demo.')
        st.stop()
    online = bool(os.getenv('OPENROUTER_API_KEY'))
    st.title('ReviewScout')
    turns = st.session_state.setdefault('turns', [])
    previous = st.session_state.get('query')
    with st.sidebar:
        show_demo_criteria(previous)
        mode = st.radio('Ranking mode', list(DEMO_MODES), key='demo_ranking_mode')
        config = DEMO_MODES[mode]
        if config in PERSONALIZED_MODES:
            demo_ratings(catalog, getattr(backend, 'rating_items', ()), previous)
    question = st.chat_input('Ask about products or change your budget')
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
            query, reply = respond_catalog(question, previous, catalog, complete if online else None,
                                           query_patch=query_patch, ranker=backend,
                                           profile=profile, config=config)
        if (online and query_patch is None and reply['status'] in
                {'ok', 'no_matches', 'explanation_fallback', 'explanation_partial'}):
            st.session_state['last_parsed_demo_search'] = (question.strip(), deepcopy(query))
        st.session_state['query'] = query
        reply['mode'] = mode
        reply['turn_id'] = request_id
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
        st.button(DEMO_REQUEST, on_click=queue_search, args=(DEMO_REQUEST, DEMO_PATCH))
        if not online:
            st.caption('The sample conversation works offline. Free-form requests require the online model.')
        return

    st.button('New search', on_click=reset_search)
    for index, (message, reply) in enumerate(turns):
        with st.chat_message('user'):
            st.text(message)
        with st.chat_message('assistant'):
            st.caption('Mode: ' + reply['mode'])
            if reply.get('degraded_components'):
                st.warning('Ranking components unavailable: ' + ', '.join(reply['degraded_components']))
            st.text(reply['explanation'])
            if index != len(turns) - 1:
                continue
            if reply['status'] == 'model_error':
                st.button('Retry', key='retry_' + reply['turn_id'],
                          on_click=queue_search, args=(message, None))
                continue
            if reply.get('config') in PERSONALIZED_MODES and not reply.get('valid_feedback_count'):
                st.caption('Item-KNN inactive: no usable positive ratings')
            elif reply.get('config') in PERSONALIZED_MODES and reply.get('personalization_active') is False:
                st.caption('No collaborative matches for this search; using query relevance.')
            cards = reply['cards']
            columns = st.container(key='products_' + reply['turn_id']).columns(len(cards)) if cards else []
            for column, card in zip(columns, cards):
                with column:
                    show_demo_card(card)

    current = st.session_state.get('query') or {}
    if current.get('pending_budget'):
        budget_controls(current['pending_budget'])
    elif turns[-1][0] == DEMO_REQUEST:
        st.button(DEMO_FOLLOWUP, on_click=queue_search,
                  args=(DEMO_FOLLOWUP, {'budget_usd': 60, 'budget_op': 'lt'}))


if os.getenv('APP_VIEW') == 'tools':
    show_chat()
else:
    show_demo()
