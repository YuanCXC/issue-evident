from am_static import *
def fn(s):return ast.parse(s).body[0]
def demo():
 a=fn('def one(x, /, y=False, *, z=None, **kw):\n if z is None: return x\n return y')
 assert omitted(a,False,0,('x',)) is None
 assert omitted(a,False,1,('x',)) is None
 assert omitted(a,False,2,('y',)) is None
 assert omitted(a,False,1,())=={'y':False,'z':None}
 assert omitted(a,False,1,('z',))=={'y':False}
 assert branch(a,{'y':False}) is None
 k,v,p,arms=branch(a,{'z':None});assert p(None) and not p(False) and not p(True) and arms
 k,v,p,arms=branch(fn('def two(*,y=False):\n if not y: return 1\n else: return 2'),{'y':False})
 assert p(False) and p(None) and not p(True)
 assert calls('I saw obj.f(1) in a release.')==[]
 assert calls('>>> from d.q import one as u\n>>> x = u(None)')==[('u',('d','q','one'),1,())]
 assert calls('>>> from d.q import one as u\n>>> u = f\n>>> u(1)')==[('u',(),1,())]
 assert not calls('>>> u(*things)\n>>> u(**opts)\n>>> u(...)')
 assert not actual_definitions(ast.parse('@dec\ndef f(x): return x\nclass K(Base):\n def __init__(self): pass\nasync def j(): pass\ndef g(): yield 3'))
 assert not actual_definitions(ast.parse('def f(): pass\nif cond: f=thing'))
 assert set(actual_definitions(ast.parse('class K:\n def __init__(self,n=None): pass')))=={'K.__init__'}
 print('AM synthetic controls OK')
if __name__=='__main__':demo()
