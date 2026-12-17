"""Explicit model token and initial category/budget supplied. Follow-ups use offline text routing."""
from offline import *
from model_filter import matches_model
tasks=read(ROOT/'src/review_search/blind/ai48_run/sealed.json')['tasks']
tree=ast.parse((ROOT/'src/review_search/ai_rule_replay.py').read_text(encoding='utf8'))
models=next(n.value for n in tree.body if isinstance(n,ast.Assign) and n.targets[0].id=='MODELS')
tokens={p.arg:ast.literal_eval(p.value) for p in models.keywords}
cat,ranker,init=start()
rows=[]
for t in tasks:
    if t['stratum']!='exact':continue
    model=tokens[t['case_id']]
    src=t['query']
    patch={k:src[k] for k in ['category','budget_usd','budget_op']}
    patch['required_model']=model
    state=None
    for j,(msg,amount,op,status) in enumerate([(t['request'],src['budget_usd'],src['budget_op'],'ok'),
        ('Make it under $1',1,'lt','no_matches'),('Make it under $2000',2000,'lt','ok')],1):
        state,z=ask(cat,ranker,msg,state,'text_review',patch=patch if j==1 else None)
        q=state or {}
        ids=[i['item_id'] for i in z['cards']]
        identity=q.get('required_model')==model and all(matches_model(cat['products'][i],model) for i in ids)
        correct=(identity and q.get('category')==src['category'] and q.get('budget_usd')==amount
                 and q.get('budget_op')==op and z['status']==status and bool(ids)==(status=='ok'))
        rows.append(dict(case=t['case_id'],turn=j,category=src['category'],text=msg,model=model,
            preserved=int(identity),budget=q.get('budget_usd'),expected_status=status,status=z['status'],
            passed=int(correct),ids='|'.join(ids)))
save('model_turns.csv',rows)
print(len(rows),sum(x['passed'] for x in rows),sum(x['preserved'] for x in rows))
