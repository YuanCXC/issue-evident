"""Self-authored syntax checks. Inputs are parsed, never run; not part of the benchmark."""
import ast,sys,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from contracts import analyze,Module,closed,collide
from observe import marks
def domains(s):
 tree=ast.parse(s)
 return analyze(Module(tree),tree.body[-1])['domains'][1:]
def check():
 a=domains('def g(): return (0, 1)\ndef h(): return g()\ndef item():\n y=h()\n return y')
 assert list(map(closed,a))==[False,False,True] and a[2]==[['tuple',2]]
 assert collide(a[2],('unpack',3))and not collide(a[2],('unpack',2))
 b=domains('def h(): return False\ndef item(): return h()')
 assert list(map(closed,b))==[False,True,True]and b[1]==b[2]
 c=domains('def h(): return False\ndef item(x): return h() if x else x')
 assert not closed(c[-1]) and not collide(c[-1],('tuple',2))
 d=domains('def h(): return False\ndef item(x):\n if x: return h()\n return (x,x)')
 assert not collide(d[-1],('tuple',2)) and collide(d[-1],('tuple',3))
 e=domains('def h(): raise ValueError()\ndef item(): return h()')
 assert e[-1]==[]and collide(e[-1],('bool',None))
 f=domains('def h(x):\n if x: return (x,x)\ndef item(y): return h(y)')
 assert ['NoneType',None]in f[-1]and not collide(f[-1],('NoneType',None))
 g=domains('def item(x):\n a=[1,2]\n a.append(x)\n return a')
 assert g[-1]==[['list',None]]and not collide(g[-1],('list',3))
 unknown=['def h(): return h()\ndef item(): return h()',
          'def h(): return 0\ndef item(self): return self.h()',
          'def h(): return 0\ndef item(h): return h()',
          'def h(): return 0\nh=other\ndef item(): return h()',
          '@wrapper\ndef h(): return 0\ndef item(): return h()',
          'def h(): yield 0\ndef item(): return h()',
          'async def h(): return 0\ndef item(): return h()',
          'def h(): return 0\ndef item():\n for t in seq: return h()',
          'def h(): return 0\ndef item(x): return h(*x)']
 for s in unknown:
  dom=domains(s)[-1];assert not closed(dom)and not collide(dom,('list',3))
 tests={'>>> item()\n(1,2)':'direct','>>> type(item())\n<class \'float\'>':'type',
        '>>> len(item())\n3':'len','>>> a=item()\n>>> a\n7':'assigned_plain',
        'In [2]: a=item()\nIn [3]: len(a)\nOut[3]: 7':'assigned_len',
        '>>> a,b=item()\n>>> a,b\n(1,2)':'unpack','item() returned 3':'actual'}
 for s,ch in tests.items():
  assert [c for _,c,_,v in marks(s)if v]==[ch]
 skip=['>>> item()\nNone','>>> item()\nTraceback','>>> print(item())\n7',
       'a,b=item()','assert item()==3','>>> a=item()\n>>> b\n2',
       'In [2]: item()\nOut[3]: 1','>>> item()\nobject()','item() should return True',
       '>>> a,b=item()\n>>> a\n1','>>> item(*values)\n7']
 for s in skip:assert not any(v for _,_,_,v in marks(s))
 return dict(shape_cases=7,open_cases=len(unknown),accepted_examples=len(tests),rejected_examples=len(skip))
if __name__=='__main__':
 assert __debug__
 print(json.dumps(check(),sort_keys=True))

