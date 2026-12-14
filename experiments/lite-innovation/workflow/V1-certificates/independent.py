"""Independent V1 validation, using signed sparse sets and a two-stage MIP.
Requires Python 3.10+, SciPy with HiGHS for integral linear programs.
Run: python -B independent.py ../W10-typed/matrix.jsonl
No writes, no external services. All switches refer to audit cost, not localization.
"""
import json, sys, hashlib, itertools, collections
from pathlib import Path
from scipy.optimize import linprog
H = Path(__file__).resolve().parent
DIGEST = '07c56d165c038e0f995569ea8dcdfd8efd74e023547dab57505b39c832947b63'
MODES = ['full','no_history','no_direction','no_sharing','static_majority','same_positive','fixed_index']

def bits(mask):
    return {b for b in range(mask.bit_length()) if mask >> b & 1}

def build(rows, comparisons):
    # All targets are row-local; each response ID belongs to exactly one row.
    owners, facts = {}, {}
    views = collections.defaultdict(dict)
    for i, (_, n, *arms) in enumerate(rows):
        for q,w,g,y,t in arms:
            assert owners.setdefault(q,i)==i and 0<=y and 0<=g<2**n
            packed = (bits(g),bits(y),t)
            assert facts.setdefault(q,packed)==packed
            assert w in {25,26} and bits(y)<=bits(g) and len(bits(g))<=10<=w-len(bits(g))
        for k,(a,b) in enumerate(comparisons):
            l,r=arms[a][0],arms[b][0]
            if l==r:continue
            for q,other,sign in [(l,r,-1),(r,l,1)]:
                targets=facts[q][0]
                views[q][2*k]=(sign,targets)
                views[q][2*k+1]=(sign,targets-facts[other][0])
    by_id = {}
    def open_one(q):
        targets,hits,tokens=facts[q]
        terms={j:s*len(g & hits) for j,(s,g) in views[q].items() if g}
        return terms,len(hits),len(targets),tokens
    for q,entries in sorted(views.items()):
        by_id[q]={j:s*len(g) for j,(s,g) in entries.items() if g}
    return by_id, open_one

def replay(by_id, open_one, m, mode):
    # Maintain three separate ledgers: outcomes seen, unknown + slots, unknown - slots.
    seen=[0]*(2*m);plus=seen[:];minus=seen[:]
    left={q:d for q,d in by_id.items() if d}
    for d in left.values():
        for j,n in d.items():
            (plus if n>0 else minus)[j]+=abs(n)
    book={};a=b=1;tokens=steps=0
    while len(book)<m:
        target={}
        p=a/(a+b)
        if mode=='no_history':p=.5
        if mode in ('same_positive','static_majority'):p=.9
        for k in range(m):
            if k in book:continue
            cols=(2*k,2*k+1)
            if any(seen[j]+plus[j]<=0 for j in cols):
                book[k]=(False,steps);continue
            if all(seen[j]-minus[j]>0 for j in cols):
                book[k]=(True,steps);continue
            open_cols=[j for j in cols if seen[j]-minus[j]<=0]
            guesses=[(seen[j]-minus[j]+plus[j]*p+minus[j]*(1-p),seen[j]+plus[j],j) for j in open_cols]
            forecast,worst,j=min(guesses)
            if mode!='same_positive' and forecast<=0:
                target[j]=-worst
            else:
                for j in open_cols:target[j]=1-seen[j]+minus[j]
        if not target:break
        def weight(d):
            scored=[]
            for j,change in d.items():
                if j not in target:continue
                if mode=='fixed_index':return 1.
                factor=.5 if mode=='no_direction' else (p if change*target[j]>0 else 1-p)
                gap=1 if mode=='same_positive' else abs(target[j])
                scored.append(abs(change)*factor/gap)
            return round(max(scored,default=0.) if mode=='no_sharing' else sum(scored),12)
        q=max(left,key=lambda q:weight(left[q]))
        assert weight(left[q])>0
        answer,h,g,t=open_one(q)
        a+=h;b+=g-h;tokens+=t;steps+=1
        for j,change in left.pop(q).items():
            (plus if change>0 else minus)[j]-=abs(change)
            seen[j]+=answer[j]
    assert len(book)==m
    at=[book[k][1] for k in range(m)];passed=[book[k][0] for k in range(m)]
    return dict(count=steps,at=at,tokens=tokens,stop_sum=sum(at),passed=passed)

def certify(by_id,open_one,actual):
    # Exact post-hoc minimum, independent feasibility + cost objectives.
    keys=list(by_id);n=len(keys)
    prices=[open_one(q)[3] for q in keys]
    outcomes=[open_one(q)[0] for q in keys]
    options=[]
    for k,(x,y) in enumerate(actual):
        base=(2*k,2*k+1)
        if min(x,y)>0:options.append([[(j,1) for j in base]])
        else:options.append([[(j,-1)] for j,v in zip(base,[x,y]) if v<=0])
    stats=[]
    for tests in itertools.product(*options):
        A=[];B=[]
        for j,side in itertools.chain.from_iterable(tests):
            worst=[min(0,side*by_id[q].get(j,0)) for q in keys]
            A.append([w-side*v.get(j,0) for v,w in zip(outcomes,worst)])
            B.append(sum(worst)-int(side>0))
        def solve(c,count=None):
            terms={} if count is None else dict(A_eq=[[1]*n],b_eq=[count])
            opt=linprog(c,A_ub=A,b_ub=B,bounds=(0,1),integrality=1,method='highs',
                        options=dict(mip_rel_gap=0.),**terms)
            assert opt.success and abs(opt.fun-opt.mip_dual_bound)<1e-5
            x=list(map(round,opt.x))
            assert set(x)<={0,1} and (count is None or sum(x)==count)
            assert all(sum(a*r for a,r in zip(row,x))<=b for row,b in zip(A,B))
            obj=sum(a*r for a,r in zip(c,x))
            assert abs(obj-opt.fun)<1e-6
            return obj
        ncost=solve([1]*n)
        stats.append([ncost,solve(prices,ncost)])
    return dict(relevant=n,actual=actual,options=stats,minimum=min(stats))

def main():
    raw=Path(sys.argv[1]).read_bytes()
    assert hashlib.sha256(raw).hexdigest()==DIGEST
    data=[json.loads(row) for row in raw.splitlines()]
    prior=json.loads((H/'V1.masked.json').read_bytes())
    minima=json.loads((H/'V1.oracle.json').read_bytes())
    report={}
    for name,rows in [('all',data),('out28',[r for r in data if r[0]])]:
        assert len(rows)==({'all':299,'out28':271}[name])
        for family,pairs in [('adj',[(k,k+1) for k in range(4)]),('allpairs',list(itertools.permutations(range(5),2)))]:
            label=name+'_'+family
            by_id,open_one=build(rows,pairs)
            outputs={mode:replay(by_id,open_one,len(pairs),mode) for mode in MODES}
            assert outputs==prior[label], (label,{k:v for k,v in outputs.items() if v!=prior[label][k]})
            final=[sum(open_one(q)[0].get(j,0) for q in by_id) for j in range(2*len(pairs))]
            actual=[final[s:s+2] for s in range(0,len(final),2)]
            assert all(v['passed']==[min(t)>0 for t in actual] for v in outputs.values())
            report[label]=dict(modes_reproduced=len(outputs),verdict_checks=len(outputs)*len(pairs))
            if family=='adj':
                result=certify(by_id,open_one,actual)
                assert result==minima[name]
                report[label].update(posthoc=result)
    print(json.dumps(report,sort_keys=True,indent=1))

if __name__=='__main__':main()

