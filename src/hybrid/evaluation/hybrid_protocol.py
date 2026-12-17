"""Freeze smoke tasks before inspecting new-model results. Not human relevance labels."""
from pathlib import Path
import hashlib
from ranking.io import write_json


def tasks():
    specifications = [
        ('headphones','commuting',80,[]), ('headphones','daily train ride',80,['noise cancellation']),
        ('headphones','conference calls',100,['microphone']), ('headphones','working out',80,['secure fit']),
        ('headphones','sleeping on my side',60,[]), ('earbuds','commuting',60,['battery life']),
        ('earbuds','running at the gym',60,['secure fit']), ('earbuds','work phone calls',80,['microphone']),
        ('keyboard','shared office',60,['quiet']), ('keyboard','coding at a desk',100,['comfortable typing']),
        ('keyboard','travel with a laptop',50,['portable']), ('monitors','office spreadsheets',200,['large display']),
        ('monitors','gaming',250,['smooth motion']), ('speakers','desk in a small room',80,['clear sound']),
        ('speakers','outdoor picnic',80,['portable']), ('networking','WiFi in an apartment',100,['reliable connection']),
        ('storage','backing up family photos',100,['portable']), ('storage','speed up an old laptop',100,['fast']),
        ('cameras','video meetings',100,['clear picture']), ('wearables','tracking exercise',100,['battery']),
        ('computers','studying and writing essays',400,[]), ('ebook_readers','reading books while traveling',150,[]),
        ('computer_peripherals','comfortable desk work',60,['ergonomic mouse']), ('audio','listening to music at home',100,[]),
    ]
    result=[]
    for n,(category,scenario,budget,prefs) in enumerate(specifications,1):
        result.append(dict(case_id=f'Q{n:02}',kind='development_smoke_no_human_labels',
                           query=dict(category=category,scenario=scenario,budget_usd=budget,budget_op='lt',
                                      must=[],preferences=prefs), profile={'kind':'anonymous'}))
    result += [
        dict(case_id='E01',kind='empty_budget',query=dict(category='headphones',budget_usd=0,budget_op='lt',scenario='commuting',must=[],preferences=[]),profile={'kind':'anonymous'}),
        dict(case_id='E02',kind='empty_allowed_category',query=dict(category='gps',scenario='',must=[],preferences=[]),profile={'kind':'anonymous'}),
        dict(case_id='E03',kind='unsupported_category',query=dict(category='not_a_category',scenario='',must=[],preferences=[]),profile={'kind':'anonymous'}),
        dict(case_id='E04',kind='strict_required_attribute',query=dict(category='keyboard',budget_usd=60,budget_op='lt',scenario='shared office',must=[dict(field='number_pad',op='eq',value=True)],preferences=['quiet']),profile={'kind':'anonymous'}),
        dict(case_id='E05',kind='unknown_required_attribute',query=dict(category='headphones',scenario='commuting',must=[dict(field='unverified_waterproof',op='eq',value=True)],preferences=[]),profile={'kind':'anonymous'}),
        dict(case_id='E06',kind='verified_wireless_required',query=dict(category='headphones',budget_usd=80,budget_op='lt',scenario='commuting',must=[dict(field='wireless',op='eq',value=True)],preferences=[]),profile={'kind':'anonymous'}),
        dict(case_id='E07',kind='inclusive_budget',query=dict(category='headphones',budget_usd=80,budget_op='lte',scenario='commuting',must=[],preferences=[]),profile={'kind':'anonymous'}),
        dict(case_id='E08',kind='price_range',query=dict(category='keyboard',min_price_usd=20,min_price_op='gt',budget_usd=60,budget_op='lte',scenario='office',must=[],preferences=[]),profile={'kind':'anonymous'}),
    ]
    return result


if __name__=='__main__':
    root=Path(__file__).parents[1]
    write_json(root/'results/query_tasks_frozen.json',dict(
        protocol_version=3,
        development_revision='Cumulative components and rank-based reranker fusion after development score-scale bug fix; pre-fix results retained. No weight search or human/blind relevance labels.',
        scope='B development smoke cases, not C sealed blind tasks or human relevance evaluation',
        modes=['text','text_review','semantic','semantic_rerank','hybrid'],
        components=dict(text=['BM25'],text_review=['BM25','review'],semantic=['BM25','review','semantic'],
                        semantic_rerank=['BM25','review','semantic','reranker'],hybrid=['BM25','review','semantic','reranker','Item-KNN']),
        tasks=tasks(),hyperparameters=dict(retrieval_top_k=80,knn_k=50,knn_shrink=20,
        personalization_max_weight=.15,personalization_logit_margin=2.,reranker_weight=.85),
        tuning_policy='Fixed before query results; no selecting a winner by these tasks',
        historical_test_previously_seen=True))
    print(hashlib.sha256((root/'results/query_tasks_frozen.json').read_bytes()).hexdigest())
