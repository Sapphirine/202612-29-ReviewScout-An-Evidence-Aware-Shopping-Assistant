from offline import *
import random
os.environ['STREAMLIT_BROWSER_GATHER_USAGE_STATS']='false'
os.environ.pop('APP_VIEW',None)
from streamlit.testing.v1 import AppTest
import streamlit
def check(at):
    if at.exception: raise RuntimeError(at.exception[0].message)
    if at.error: raise RuntimeError(at.error[0].value)
def measure():
    starttime=clock()
    at=AppTest.from_file(str(c/'app.py'),default_timeout=180).run()
    check(at)
    init=clock()-starttime
    modes=at.radio[0].options
    print(init,modes,flush=True)
    trials=[]
    # Each trial starts a new anonymous session state. Mode selection and reset excluded.
    prompts=['Find headphones under $80','Find a keyboard under $50','Find earbuds under $60',
             'Find a monitor under $160','Find a speaker under $100','Find cameras under $120']
    rng=random.Random(7)
    for cycle in range(5):
        order=list(modes)
        rng.shuffle(order)
        for mode in order:
            at.radio[0].set_value(mode).run()
            check(at)
            for text in prompts:
                next(btn for btn in at.button if btn.label=='New search').click().run()
                check(at)
                assert not at.session_state['turns']
                t=clock()
                at.chat_input[0].set_value(text).run()
                ms=(clock()-t)*1000
                check(at)
                msg,z=at.session_state['turns'][-1]
                assert msg==text
                trials.append(dict(cycle=cycle,mode=mode,query=text,ms=ms,status=z['status'],cards=len(z['cards']),
                    executed=z.get('executed_mode',''),algorithm=z.get('algorithm_status',''),feedback=z.get('valid_feedback_count',0),
                    ids='|'.join(p['item_id'] for p in z['cards'])))
        save('ui_trials.csv',trials)
        print(cycle,len(trials),flush=True)
    write('ui_environment.json',dict(streamlit=streamlit.__version__,first_page_s=init,offline=True,
        scope='Streamlit AppTest chat submission through server reruns, no browser, network, images or LLM. Cycle 0 warmup. Anonymous ALS and KNN without ratings.'))
if __name__=='__main__':measure()
