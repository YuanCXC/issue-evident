"""No subject execution. Tiny strings verify extraction only, not experiment data."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from scan import qterms,project
from verify import solve
v,ps,tr=qterms('alpha beta\nalpha gamma')
assert ps==[1,2] and not tr
a=project('alpha\n\nbeta\n\n\ngamma',v)
b=project('alpha\n\n\ngamma\nbeta',v)
c=project('alpha\n\ngamma\n\n\nbeta',v)
assert a[2]==[1]and b[2]==[82]and c[2]==[2]
assert project('# alpha beta\n"alpha beta"',v)==[0,[],[]]
def decision(f):
 return solve(dict(qsize=3,pairs=ps,files=f+[[0,[],[]]]*(10-len(f))))
x,ct=decision([b,a]);assert x['full']==1 and x['no_line']is None and x['no_near']==0
x,ct=decision([a,c]);assert x['full']is None and ct['conflict_pairs']==1
x,ct=decision([a]);assert x['full']is None and x['no_rival']==0
x,ct=decision([a,b,c]);assert x['full']==0 and ct['unopposed_wins']==2
print('DIS1 unit checks OK')
