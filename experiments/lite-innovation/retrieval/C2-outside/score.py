"""Only after a complete lock: pair eval, original support diagnostic, opportunity limits."""
from pathlib import Path
import math,json,sys,hashlib
from bridge import read
def exact(a,b):
 n=a+b;return min(1.,2*sum(math.comb(n,k) for k in range(min(a,b)+1))/2**n)
def score(front):
 lock=json.loads(Path('sealed.json').read_text())
 assert lock['n']==263 and hashlib.sha256(Path('candidates.jl').read_bytes()).hexdigest()==lock['sha256']
 C=read('candidates.jl');pool=read(front/'pool.jl');Y=read(front/'truth.jl');learn=read(front/'learn.jl')
 result=dict(gate=lock)
 for split in ['all','audit','discovery']:
  ids=sorted(i for i in C if split=='all' or (i in learn)==(split=='discovery'))
  h={k:set() for k in ('original','chain','lex')}; selections={k:set() for k in ('chain','lex')}
  for i in ids:
   p=pool[i]['files'];f=Y[i]['file']
   if f in p:h['original'].add(i)
   for k in selections:
    c=C[i][k]['chosen'];fresh=p[:-1]+[c] if c else p
    assert len(fresh)==len(p)==len(set(fresh)) and (not c or c not in p)
    if c:selections[k].add(i)
    if f in fresh:h[k].add(i)
  stats=dict(n=len(ids),hits={k:len(v) for k,v in h.items()},outside=len(ids)-len(h['original']))
  for k in selections:
   other=set(ids)-h['original'];a=len(h[k]-h['original']);b=len(h['original']-h[k])
   gates={v:{i for i in other if Y[i]['file'] in C[i][k][v]} for v in ('doc','test','joint')}
   stats[k]=dict(selections=len(selections[k]),gains=a,losses=b,paired_p=exact(a,b),outside_doc=len(gates['doc']),outside_test=len(gates['test']),outside_intersection=len(gates['joint']),outside_union=len(gates['doc']|gates['test']))
  a=len(h['chain']-h['lex']);b=len(h['lex']-h['chain'])
  stats['chain_vs_lex']=dict(wins=a,losses=b,paired_p=exact(a,b),different_decisions=sum(C[i]['chain']['chosen']!=C[i]['lex']['chosen'] for i in ids))
  result[split]=stats
 print(json.dumps(result,indent=2,sort_keys=True))
 Path('summary.json').write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
if __name__=='__main__':score(Path(sys.argv[1]))
