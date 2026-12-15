"""Inert parser checks; not part of any dataset or evaluation."""
import sys,ast
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from scan import patterns,trace,points,witnesses
from replay import inspect,choose,top
from collections import Counter
q=patterns(">>> a = obj.value(thing)\nb = x.value(data)\nreturn obj.value(thing)\nobj.value(*items)")
assert q==[('value',0,'ref','assign',(1,())),('value',0,'ref','return',(1,()))]
q=patterns("x = p.convert(q(v),size=10)[0]\n>>> p.convert(q(v),size=20)[0]")
assert len(q)==3 and q[0][2:4]==('call','subscript')and q[1][2:4]==('literal','subscript')and q[2][2:4]==('ref','arg')
assert not patterns('f(*values)\nprint(x)\nf(**kw)')
qs=patterns('out = p.readmore(obj)')
qmap={'readmore':{0:[0]}}
def group(s):
 m=witnesses(s,qs,qmap,set(),Counter())
 return inspect([[0,*m[0]]])
a=group('def f():\n v=s.readmore(1)\n return s.readmore(x)')
assert a['same_func']==[0] and a['no_same_call']==[0] and a['full']==[]
a=group('def f():\n v=s.readmore(1)\ndef g():\n return s.readmore(x)')
assert a['same_func']==[] and a['no_same_call']==[0]and a['full']==[]
a=group('def f():\n z=s.readmore(x)')
assert a['full']==[0]
pair=[[1,0,[[5,6]]],[12,0,[[3]]]]
r=choose({'matches':[pair],'bm':[0]*20})
assert r[1]['full']==12 and r[1]['no_same_call']==1 and r[1]['same_func']==1 and r[1]['bm']is None
assert top(20,1,12)==[0,12,1,2,3,4,5,6,7,8]
for group in [pair[1:],pair+[[14,0,[[3]]]],[[11,0,[[5,6]]],pair[1]]]:
 assert choose({'matches':[group],'bm':[0]*20})is None
print('USE1 structural tests passed')
