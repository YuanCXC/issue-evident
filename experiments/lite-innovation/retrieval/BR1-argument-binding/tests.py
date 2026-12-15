"""Synthetic parser contract checks only. Source strings are parsed and never executed."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from scan import *
from verify import choices
def method(s):return ast.parse(s).body[0]
def exp(s):return ast.parse(s,mode='eval').body
f=method('def f(x, /, y=1, *, z): return x+y')
assert bind(signature(f),callshape(exp('f(2,z=3)')))=={0:'x','z':'z'}
assert not bind(signature(f),callshape(exp('f(x=2,z=3)')))
assert not bind(signature(f),callshape(exp('f(2)')))
assert not bind(signature(f),callshape(exp('f(1,2,y=3,z=4)')))
assert shapes('>>> v.f(10, b=2)\n>>> v.f(10,b=3)\nf(**args)')==[('f',True,1,('b',))]
fm=method('def call(self, x, y=0): return x')
assert bind(signature(fm,True),callshape(exp('v.call(1)')))=={0:'x'}
assert not bind(signature(fm,True),callshape(exp('call(1)')))
for s in ['return x','return g(x)','z=x','x=2;return x+1']:
 assert not analyze(method('def f(x): '+s),False,set())[3]
for s in ['return x+1','return x.attr','return x[0]','return 1 if x else 2','return x<y']:
 assert analyze(method('def f(x): '+s),False,set())[3]=={'x'}
m=ast.parse('from .box import send as go\nimport area.tools as alias')
im=imports('area/a.py',m,bound(nodes(m.body)))
assert resolve(exp('go(value)'),im,set())==(('area','box'),'send')
assert resolve(exp('alias.send(value)'),im,set())==(('area','tools'),'send')
assert not resolve(exp('go(value)'),im,{'go'})
for v in ['from .box import send as go\ngo=other','from .box import send as go\nfrom .box import *']:
 m=ast.parse(v)
 assert 'go'not in imports('area/a.py',m,bound(nodes(m.body)))
x=dict(n=12,sizes=[1],named=[[0,2]],compatible=[[0,2]],links=[[0,2,1],[0,2,3],[0,2,4]],imports=[[2,1],[2,3],[2,4]],paths=[[0,2,1,1,[[0,0,0]]],[0,2,3,1,[[-1,1,0]]],[0,2,4,1,[[0,1,1]]]],bm=[0]*12)
a,w=choices(x)
assert w['full']==4 and w['no_use']==w['any_use']==1 and w['no_lineage']==3 and len(a['renamed'])==1
print('BR1 parser checks OK')
