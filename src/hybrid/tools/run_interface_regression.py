"""Run C's existing tests using mocked completions and an explicit no-network guard."""
import argparse
import os
from pathlib import Path
import sys


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--c-dir',required=True);p.add_argument('--release',required=True);a=p.parse_args()
    os.environ['APP_CATALOG']=str(Path(a.release).resolve()/'catalog')
    for name in ('APP_B_RELEASE','B_RANKER_FACTORY','B_SERVING_MANIFEST','B_HYBRID_OFFLINE'):
        os.environ.pop(name,None)
    # Existing tests switch the online toggle and replace router.complete themselves.
    # This value only enables that test control; it is not a credential.
    os.environ['OPENROUTER_API_KEY']='offline-test-placeholder'
    import requests
    def forbidden(*args,**kwargs):raise AssertionError('Real HTTP is forbidden in C regression tests')
    requests.sessions.Session.request=forbidden
    sys.path.insert(0,str(Path(a.c_dir).resolve()))
    import pytest
    sys.exit(pytest.main([a.c_dir,'-q']))
