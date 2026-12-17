"""Audit status flags separately from search filters, retaining the original exact-state checks."""
from ui import *
import logging
logging.disable(logging.DEBUG)
at=AppTest.from_file(str(c/'app.py'),default_timeout=180).run()
check(at)
at.radio[0].set_value('+ Product Reviews').run()
rows=[]
for script in read(OUT/'cases.json'):
    next(b for b in at.button if b.label=='New search').click().run()
    check(at)
    state=None
    for n,x in enumerate(script['turns'],1):
        before=state
        at.chat_input[0].set_value(x['text']).run()
        check(at)
        msg,z=at.session_state['turns'][-1]
        assert msg==x['text']
        state=at.session_state['query']
        delta=sorted(k for k in set(before or {})|set(state) if (before or {}).get(k)!=state.get(k))
        rows.append(dict(case=script['case'],turn=n,delta='|'.join(delta),status=z['status'],
            ranking_request=int('ranking_request' in z),ids='|'.join(i['item_id'] for i in z['cards']),
            state=json.dumps(state,sort_keys=True)))
save('ui_dialogue.csv',rows)
print('UI turns:',len(rows))
# Reuse an existing search through the demo button, with five different modes.
next(b for b in at.button if b.label=='New search').click().run()
at.chat_input[0].set_value('Find a quiet keyboard under $80').run()
check(at)
q=at.session_state['query']
replays=[]
for label in at.radio[0].options:
    at.radio[0].set_value(label).run()
    next(b for b in at.button if b.label=='Run this ranking').click().run()
    check(at)
    msg,z=at.session_state['turns'][-1]
    assert msg=='Run this ranking for my current search'
    replays.append(dict(mode=label,executed=z.get('executed_mode'),status=z['status'],
        same_state=int(q==at.session_state['query']),cards=len(z['cards']),
        ids='|'.join(x['item_id'] for x in z['cards'])))
save('mode_replay.csv',replays)
