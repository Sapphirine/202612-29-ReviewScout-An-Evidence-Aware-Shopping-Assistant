"""New safety and interface behavior; tiny stand-ins isolate boundary failures."""
import numpy as np
import pytest
from ranking.hybrid import HybridRanker


class Models:
    def encode(self, texts):
        return np.ones((len(texts), 384), dtype=np.float32) / np.sqrt(384)

    def rerank(self, query, documents):
        return np.arange(len(documents), dtype=float)


def make_ranker(models=Models()):
    products = [dict(item_id='p', category='headphones', title='Plain headphones', product_text='Plain headphones', price_usd=40., attributes={}),
                dict(item_id='q', category='headphones', title='Travel headphones', product_text='Travel headphones', price_usd=80., attributes={}),
                dict(item_id='r', category='keyboard', title='Keyboard', product_text='Keyboard', price_usd=20., attributes={})]
    return HybridRanker(products, [], {}, dict(release_id='test', popularity={}, allowed_categories=['headphones','keyboard','gps']),
                        embeddings=np.ones((3, 384), dtype=np.float32)/np.sqrt(384), embedding_keys=['p','q','r'],
                        knn=dict(neighbors_by_seed={'p':[['q',.2]], 'q':[['p',.2]]}), models=models)


def query(**kwargs):
    return dict(category='headphones', scenario='commuting', preferences=[], must=[], **kwargs)


def test_scene_unknown_is_retained_and_does_not_assert_suitability():
    result = make_ranker()(query(), config='full', limit=3)
    assert result['eligible_count'] == 2
    plain = next(i for i in result['items'] if i['item_id']=='p')
    assert plain['scene_relevance']['status']=='unknown'
    assert plain['scene_relevance']['suitability_verified'] is False


@pytest.mark.parametrize('mode', ['text','text_review','semantic','semantic_rerank','hybrid','full','text_als'])
def test_budget_category_and_unknown_must_are_never_relaxed(mode):
    rank=make_ranker()
    result=rank(query(budget_usd=80,budget_op='lt'),config=mode,limit=3)
    assert [i['item_id'] for i in result['items']]==['p']
    required=dict(query(),must=[dict(field='number_pad',op='eq',value=True)])
    assert rank(required,config=mode)['items']==[]


def test_low_rating_excludes_seen_without_activating_personalization():
    result=make_ranker()(query(),dict(kind='session',ratings=[dict(item_id='p',rating=1)]))
    assert result['valid_feedback_count']==0
    assert result['personalization_active'] is False
    assert [i['item_id'] for i in result['items']]==['q']


def test_liked_seed_activates_knn_and_excludes_seed():
    result=make_ranker()(query(),dict(kind='session',ratings=[dict(item_id='p',rating=5)]))
    assert result['valid_feedback_count']==1
    assert result['personalization_active'] is True
    assert result['items'][0]['item_id']=='q'
    assert 'itemknn' in result['items'][0]['sources']
    assert result['items'][0]['als_score'] is None


def test_missing_models_are_explicit_and_do_not_break_hard_filters():
    result=make_ranker(None)(query(budget_usd=80,budget_op='lt'))
    assert result['degraded_components']==['semantic','reranker']
    assert result['fallback_reason']=='neural_components_unavailable'
    assert [i['item_id'] for i in result['items']]==['p']


def test_anonymous_personalized_mode_equals_nonpersonalized_mode():
    rank=make_ranker()
    left=rank(query(),config='semantic_rerank');right=rank(query(),config='hybrid')
    assert [i['item_id'] for i in left['items']]==[i['item_id'] for i in right['items']]
    assert right['personalization_active'] is False


def test_negative_uncalibrated_logits_keep_reranker_order():
    class NegativeModels(Models):
        def rerank(self, query, documents):
            return [-3. if doc.startswith('Travel') else -4. for doc in documents]
    result=make_ranker(NegativeModels())(query(),config='hybrid',limit=2)
    assert result['items'][0]['item_id']=='q'


@pytest.mark.parametrize('rating',[True,0,6,float('nan')])
def test_malformed_ratings_rejected(rating):
    with pytest.raises(ValueError):make_ranker()(query(),dict(kind='session',ratings=[dict(item_id='p',rating=rating)]))


def test_empty_and_unsupported_category_remain_distinct():
    rank=make_ranker()
    assert rank(dict(query(),category='gps'))['fallback_reason']=='no_eligible_item'
    assert rank(dict(query(),category='made_up'))['fallback_reason']=='unsupported_category'
