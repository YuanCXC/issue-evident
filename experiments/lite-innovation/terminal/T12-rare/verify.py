"""By default check frozen decisions and paired results; use --refit for full checks after rebuild.py."""
from score import *
import sys
if __name__=='__main__':
 for line in Path('SHA256SUMS').read_text().splitlines():
  expected,p=line.split('  ');assert sha(p)==expected,p
 R=rows('input.jsonl');P=rows('prediction.jsonl');assert len(R)==len(P)==263
 for y,z in zip(R,P):
  a={k:p[y['T7'].index(z['victim'])]for k,p in z['picks'].items()if k not in ('D','T7')}
  assert all(a[k]==v for k,v in y['ref'].items())
  assert act(y,a)==z
 if '--refit' in sys.argv:
  from replay import apply
  apply();print('All fits and full predictions verified.')
 check();print('All top-ten decisions and paired results verified.')
