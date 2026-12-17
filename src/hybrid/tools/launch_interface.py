"""Start C with this release. Requires interface_patch merged/applied first."""
import argparse
import os
from pathlib import Path
import subprocess
import sys


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--c-dir',required=True);p.add_argument('--port',default='8501');p.add_argument('--offline',action='store_true');a=p.parse_args()
    code=Path(__file__).parents[1].resolve();c_dir=Path(a.c_dir).resolve();release=code/'artifacts/b-hybrid-20261210-v1'
    env=os.environ.copy();env['APP_CATALOG']=str(release/'catalog');env['APP_B_RELEASE']=str(release);env['APP_VIEW']='demo'
    env.pop('B_RANKER_FACTORY',None);env.pop('B_SERVING_MANIFEST',None)
    env['HF_HUB_OFFLINE']='1';env['TRANSFORMERS_OFFLINE']='1'
    if a.offline:env['B_HYBRID_OFFLINE']='1';env['OPENROUTER_API_KEY']=''
    subprocess.run([sys.executable,'-m','streamlit','run',str(c_dir/'app.py'),'--server.port',a.port],cwd=c_dir,env=env,check=True)
