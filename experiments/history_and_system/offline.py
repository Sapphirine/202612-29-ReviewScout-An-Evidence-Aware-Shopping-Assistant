from common import *
import ast, time, platform
from time import perf_counter as clock
cloud=ROOT/'app'
c=cloud/'interface'
sys.path.insert(0,str(c))
os.environ.pop('APP_CATALOG',None)
# Python 3.10 equivalent of the Python 3.11 streaming SHA check.
if not hasattr(hashlib,'file_digest'):
    def file_digest(f,name):
        h=hashlib.new(name)
        for block in iter(lambda:f.read(1<<20),b''): h.update(block)
        return h
    hashlib.file_digest=file_digest
from electronics import load_catalog
from serving import load_demo_backend,session_profile
from demo_query import route
tree=ast.parse((c/'app.py').read_text(encoding='utf8'))
node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='direct_filter_patch')
exec(compile(ast.Module(body=[node],type_ignores=[]),'app.py','exec'))
def start():
    t=clock()
    catalog=load_catalog()
    mid=clock()
    backend,_,label=load_demo_backend(catalog)
    print(label, len(catalog['products']),len(backend.knn_rating_items),flush=True)
    return catalog,backend,dict(catalog_s=mid-t,backend_s=clock()-mid)
def ask(cat,rank,text,state=None,mode='text',ratings=None,patch=None):
    return route(text,state,cat,None,ranker=rank,profile=session_profile(ratings or {}),config=mode,
                 query_patch=patch,fallback_patch=direct_filter_patch)
