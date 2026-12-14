"""Small deterministic unit test; no benchmark records are involved."""
from itertools import product
from bench import scan,suffix,postcheck,preclear,reuse,memo
def check():
    ncases=0
    for n in range(6):
        for c in product((1,2,3),repeat=n):
            controls=[f(c) for f in (suffix,postcheck,preclear,reuse)]
            solvers=controls+[memo(f) for f in controls]
            for sel in product((False,True),repeat=n):
                banned=frozenset(i for i,x in enumerate(sel) if x)
                for r in range(sum(c)+1):
                    left=r;chosen=[];blocked=0
                    for i,w in enumerate(c):
                        if w<=left:
                            if i in banned:blocked+=1
                            else:chosen.append(i);left-=w
                    z=tuple(chosen)
                    assert all(f(r,banned)==z for f in solvers)
                    assert blocked<=(len(banned) if c and r>=min(c) else 0)
                    ncases+=1
    print('unit checks:',ncases)
if __name__=='__main__':
    if not __debug__: raise ValueError('enable assertions')
    check()

