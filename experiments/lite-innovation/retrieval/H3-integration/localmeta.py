"""Bounded, source-free Git metadata for exact pre-fix Lite roots only. No checkout, tags, default branches, or implicit fetches."""
from pathlib import Path
from collections import defaultdict,Counter
import os,subprocess,re,json
allow={'django/django','sympy/sympy','matplotlib/matplotlib','scikit-learn/scikit-learn','pytest-dev/pytest','sphinx-doc/sphinx','astropy/astropy','psf/requests','pydata/xarray','mwaskom/seaborn','pylint-dev/pylint','pallets/flask'}
def batches(case):
 groups=defaultdict(set);count=0
 for r in map(json.loads,case.open()):
  assert r['repo'] in allow and re.fullmatch('[a-f0-9]{40}',r['commit'])
  groups[r['repo']].add(r['commit']);count+=1
 assert count==263 and set(groups)==allow
 for repo,items in sorted(groups.items(),key=lambda t:(len(t[1]),t[0])):
  for k in range(0,len(items),24):
   roots=sorted(items)[k:k+24]
   yield repo,roots,repo.replace('/','-')+'-'+str(k//24)+'.git'
def git(d,*args,timeout=100):
 opts=['git','--no-lazy-fetch','-c', 'protocol.allow=never','-c','core.hooksPath=/dev/null','-c','maintenance.auto=false','-c','protocol.version=2']
 return subprocess.check_output([*opts,*args],cwd=d,env={**os.environ,'GIT_TERMINAL_PROMPT':'0','GIT_NO_LAZY_FETCH':'1','LC_ALL':'C'},timeout=timeout,stderr=subprocess.PIPE)
