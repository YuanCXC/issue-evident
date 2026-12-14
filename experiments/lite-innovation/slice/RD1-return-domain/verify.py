"""Recount the anonymous RD1 census and check the static rules on synthetic syntax."""
from pathlib import Path
import sys,ast,json
from collections import Counter
sys.path.insert(0,str(Path(__file__).resolve().parent))
import rd1
def toy():
 # All probes are authored inert examples; ast.parse only, never compiled or run.
 span=lambda text:rd1.domain(ast.parse(text).body[0])
 shape=('count',3)
 imposs=lambda t:rd1.impossible(t,'unpack',shape)
 a=span("def sample():\n    return (1, 2)")
 assert all(map(imposs,a))
 d=span("def sample(x):\n    if x: return (1, 2)\n    return (1, 2, 3)")
 assert any(map(imposs,d)) and not all(map(imposs,d))
 a=span("def sample(x):\n    return (*x, 1)")
 assert not any(map(imposs,a))
 a=span("def sample(x):\n    if x: return (1, 2, 3)")
 assert ('none',None)in a and not all(map(imposs,a))
 a=span("def sample(x):\n    return x == 3")
 assert a=={('?',None)}
 a=span("def sample(x):\n    return x is None")
 assert a=={('bool',True),('bool',False)}
 assert not rd1.impossible(('num',1),'equal',('bool',True))
 assert rd1.impossible(('num',1),'is',('bool',True))
 assert not rd1.impossible(('?',None),'seen',('bool',False))
 assert rd1.marks("aa, bb = example()")[0][:3]==('need','unpack',('example',))
 assert rd1.marks("assert example() == 2")[0][:3]==('need','assert',('example',))
 assert rd1.marks(">>> example()\n(2,3)")[0][:3]==('seen','repl',('example',))
 assert not rd1.marks("In [1]: example()\nOut[2]: True")
 assert rd1.marks(">>> print(example())\n2")[0][2]==('print',)
 assert not rd1.marks("example()\ntrue")
def main():
 assert __debug__
 for p in ('method.sha256','observations.sha256'):
  for line in Path(p).read_text().splitlines():
   h,f=line.split();rd1.b.check(Path(f),h)
 toy()
 raw=Path('observations.jl').read_text().splitlines();rows=list(map(json.loads,raw))
 assert len(rows)==177 and all(not r['records']for r in rows if r['blocked'])
 grouped={k:Counter()for k in ('unpack','assert','repl','statement')}
 for r in rows:
  for side,kind,nopt,nqual,sts in r['records']:
   assert len(sts)<=nopt and nqual<=nopt
   c=grouped[kind]
   c.update(records=1,matched=int(bool(sts)),defs=len(sts))
   for strict,closed,bad,conflict,coarse,fit in sts:
    assert not conflict or closed and bad
    assert not coarse or conflict
    c.update(strict=strict,closed=closed,strict_closed=strict*closed,any_bad=bad,conflict=conflict,bad_unclosed=bad*(1-closed),can_fit=fit)
 report=rd1.audit(rows)
 report['by_evidence']=grouped
 return report
if __name__=='__main__':print(json.dumps(main(),indent=1,sort_keys=True))
