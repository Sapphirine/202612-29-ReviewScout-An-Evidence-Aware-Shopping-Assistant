from ranking.core import Ranker, checks


def product(item, title, description=''):
    return dict(item_id=item, category='headphones', title=title,
                product_text=title + ' ' + description, price_usd=40, attributes={})


def evidence(item, quote):
    return dict(evidence_id=item, review_id=item, item_id=item, quote=quote, variant_asin=None)


def test_scene_pool_is_shared_and_generic_reviews_do_not_score():
    products = [product('portable', 'Foldable Headphones'), product('sleep', 'Sleep Headphones for Travel'),
                product('school', 'School Headphones for Travel'), product('unknown', 'Headphones')]
    rank = Ranker(products, [evidence('portable', 'These headphones sound fine'),
                            evidence('sleep', 'I wear these headphones to sleep')])
    query = dict(category='headphones', scenario='commuting')
    for mode in ('text', 'text_review', 'text_als', 'full'):
        result = rank(query, config=mode)
        assert result['hard_eligible_count'] == 4
        assert result['eligible_count'] == 1
        assert [x['item_id'] for x in result['items']] == ['portable']
        assert result['items'][0]['evidence_ids'] == []
    result = rank(dict(query, scenario='sleep'), config='text_review')
    assert result['items'][0]['item_id'] == 'sleep'
    assert 'review' in result['items'][0]['component_scores']


def test_wireless_must_be_supported_by_product_title():
    query = dict(must=[dict(field='wireless', op='eq', value=True)])
    assert checks(product('a', 'Bluetooth Headphones'), query)['wireless'] == 'satisfied'
    assert checks(product('b', 'Wired Headphones', 'Works with a Bluetooth adapter'), query)['wireless'] == 'unknown'
    assert checks(product('c', 'Headphones without Bluetooth'), query)['wireless'] == 'unknown'


def test_fold_flat_comment_can_contribute_as_portability_evidence():
    rank = Ranker([product('portable', 'Foldable headphones')], [evidence('portable', 'They fold flat.')])
    result = rank(dict(category='headphones', scenario='daily commute'), config='text_review')
    assert result['items'][0]['evidence_ids'] == ['portable']
    assert 'review' in result['items'][0]['component_scores']


def test_workout_and_calls_do_not_recommend_sleep_products_or_generic_reviews():
    rank = Ranker([
        product('gym', 'Sports headphones'), product('calls', 'Office headset for conference calls'),
        product('sleep', 'Sleep headphones for sports and calls'), product('plain', 'Headphones')
    ], [evidence('gym', 'I use them at the gym'), evidence('calls', 'I use them in video calls')])
    for query_scene, expected in [('working out', 'gym'), ('conference calls', 'calls')]:
        for mode in ('text', 'text_review', 'text_als', 'full'):
            result = rank(dict(category='headphones', scenario=query_scene), config=mode)
            assert result['hard_eligible_count'] == 4
            assert [x['item_id'] for x in result['items']] == [expected]
            if mode in ('text_review', 'full'):
                assert result['items'][0]['evidence_ids'] == [expected]


def test_monitor_parts_are_excluded_from_all_four_modes():
    items = [
        dict(product('cord', 'Brand New AC Power Cord for 19-inch Touch Monitor'), category='monitors'),
        dict(product('panel', 'HP New Replacement LCD Screen for Laptop'), category='monitors'),
        dict(product('monitor', 'Dell Monitor with Power Cord for Desktop Use'), category='monitors'),
    ]
    rank = Ranker(items, [])
    for mode in ('text', 'text_review', 'text_als', 'full'):
        result = rank(dict(category='monitors', scenario='gaming'), config=mode)
        assert result['eligible_count'] == 1
        assert [item['item_id'] for item in result['items']] == ['monitor']
