"""Cost of solving the same ordered tail queries. No network, model, prompt or label."""
import json,sys,gc,hashlib,platform,time,statistics
from collections import Counter
from pathlib import Path
def scan(c):
    a=tuple(enumerate(c))
    def solve(r,blocked):
        out=[]
        for j,w in a:
            if w<=r and j not in blocked:
                out.append(j);r-=w
        return tuple(out)
    return solve
def suffix(c):
    m=sum(c)+1;rows=[]
    for j in reversed(range(len(c))):
        w=c[j];m=min(m,w);rows.append((j,w,m))
    rows.reverse()
    def solve(r,blocked):
        out=[]
        for j,w,mn in rows:
            if mn>r:break
            if w<=r and j not in blocked:
                out.append(j);r-=w
        return tuple(out)
    return solve
def masks(c):
    mx=max(c,default=0)
    v=[0]*(1+mx)
    for j,w in enumerate(c):v[w]|=1<<j
    for i in range(1,len(v)):v[i]|=v[i-1]
    return v,mx
def postcheck(c,table=None):
    v,mx=masks(c) if table is None else table
    def solve(r,blocked):
        out=[]
        a=v[r if r<mx else mx]
        while a:
            b=a & -a;j=b.bit_length()-1;a^=b
            if j in blocked:continue
            out.append(j);r-=c[j]
            a &= v[r if r<mx else mx]
        return tuple(out)
    return solve
def preclear(c):
    v,mx=masks(c)
    def solve(r,blocked):
        out=[]
        a=v[r if r<mx else mx]
        if a and blocked:
            mask=0
            for j in blocked:mask|=1<<j
            a &= ~mask
        while a:
            b=a & -a;j=b.bit_length()-1;a^=b
            out.append(j);r-=c[j]
            a &= v[r if r<mx else mx]
        return tuple(out)
    return solve
def reuse(c):
    base=postcheck(c);free={};empty=frozenset()
    def solve(r,blocked):
        z=free.get(r)
        if z is None:z=free[r]=base(r,empty)
        if blocked.isdisjoint(z):return z
        return base(r,blocked)
    return solve
def memo(base):
    seen={}
    def solve(r,blocked):
        key=(r,blocked);out=seen.get(key)
        if out is None:out=seen[key]=base(r,blocked)
        return out
    return solve
def perform(data,kind,cached,check=False):
    cnt=0
    for costs,qs in data:
        if not qs:continue
        solve=kind(costs)
        if cached:solve=memo(solve)
        rows=[solve(r,b) for r,b,_ in qs]
        if check:assert all(got==q[-1] for got,q in zip(rows,qs,strict=True))
        cnt+=len(rows)
    return cnt
def structure(data):
    s=Counter()
    for c,qs in data:
        if not qs:continue
        s['active_cases']+=1
        m=sum(c)+1;minima=[0]*len(c)
        for j in reversed(range(len(c))):
            m=min(m,c[j]);minima[j]=m
        s['threshold_slots']+=1+max(c,default=0)
        s['wide_cards']+=len(c)
        free={}
        for r,b,y in qs:
            s['queries']+=1;s['scan_rows']+=len(c)
            s['blocked_rows']+=len(b)
            s['queries_with_block']+=int(bool(b))
            s['queries_selecting_any']+=int(bool(y))
            s['preclear_takes']+=len(y)
            s['preclear_visits_for_converting_blocked_to_mask']+=len(b) if minima and r>=minima[0] else 0
            if r not in free:free[r]=scan(c)(r,frozenset())
            s['reuse_needing_repair']+=int(not b.isdisjoint(free[r]))
            s['reuse_valid']+=int(b.isdisjoint(free[r]))
            a=[];hits=0
            for j,w in enumerate(c):
                s['suffix_rows']+=1
                if r<minima[j]:break
                if w>r:continue
                s['postcheck_takes']+=1
                if j in b:
                    s['postcheck_rejections']+=1;hits+=1
                else:a.append(j);r-=w
            assert tuple(a)==y
            s['queries_with_rejection']+=int(hits!=0)
        s['distinct_initial_budgets']+=len(free)
    return dict(s)
def run(directory):
    if not __debug__:raise ValueError('enable assertions')
    raw=(directory/'workload.json').read_bytes()
    digest=hashlib.sha256(raw).hexdigest()
    assert digest==json.loads((directory/'verification.json').read_bytes())['workload_sha256']
    data=[(tuple(c),[(r,frozenset(b),tuple(y)) for r,b,y in q]) for c,q in json.loads(raw)]
    assert len(data)==263 and sum(len(q) for c,q in data)==67130
    assert all(r>=0 and set(y).isdisjoint(b) for c,qs in data for r,b,y in qs)
    unique=[(c,list(dict.fromkeys(q))) for c,q in data]
    assert all(len(q)==len({(r,b) for r,b,y in q}) for c,q in unique)
    all_data={'all':data,'unique':unique}
    counts={k:structure(x) for k,x in all_data.items()}
    print(json.dumps(counts,sort_keys=True),flush=True)
    kinds=[scan,suffix,postcheck,preclear,reuse]
    timing={'python':platform.python_version(),'machine':platform.machine(),'implementation':platform.python_implementation(),'digest':digest}
    for scope,tasks in all_data.items():
        setups=[(k,v) for v in ([False,True] if scope=='all' else [False]) for k in kinds]
        keys=[k.__name__+('_memo' if v else '') for k,v in setups]
        values={k:[] for k in keys}
        for fn,m in setups:assert perform(tasks,fn,m,True)==counts[scope]['queries']
        # Balanced cyclic placement; no one-off data extraction in the timed region.
        gc.collect();enabled=gc.isenabled()
        try:
            gc.disable()
            for a in range(10):
                for j in range(len(setups)):
                    i=(j+a)%len(setups);fn,m=setups[i]
                    t=time.perf_counter_ns();n=perform(tasks,fn,m);dt=time.perf_counter_ns()-t
                    assert n==counts[scope]['queries']
                    values[keys[i]].append(dt)
        finally:
            if enabled:gc.enable()
        timing[scope]={'elapsed_ns':values,'median_ms':{k:round(statistics.median(v)/1e6,4) for k,v in values.items()}}
        print(scope,timing[scope]['median_ms'],flush=True)
    for name,obj in [('structure',counts),('timing',timing)]:
        (directory/(name+'.json')).write_text(json.dumps(obj,sort_keys=True,indent=2)+'\n',encoding='utf8')
if __name__=='__main__':run(Path(sys.argv[1]))

