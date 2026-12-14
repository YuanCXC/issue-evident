"""W10: two-endpoint masked evaluation on a de-identified, frozen Lite score matrix."""
from pathlib import Path
from itertools import permutations
from collections import defaultdict
import hashlib,json
ROOT=Path(__file__).resolve().parent
NAMES=['199','200','205','208','214D']
METHODS=['typed','no_type','no_norm','exclusive_first','narrow_first','fixed_order']
def data():
    for line in (ROOT/'lock.txt').read_text().splitlines():
        sha,path=line.split()
        assert hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==sha
    rows=list(map(json.loads,(ROOT/'matrix.jsonl').open()))
    assert len(rows)==299 and sum(r[1] for r in rows)==321 and sum(r[0] for r in rows)==271
    return rows
def setup(rows,pairs):
    # The caller gets feature terms and a sealed lookup, never the realized outcomes.
    bank={};meta={};terms=defaultdict(dict)
    for row in rows:
        for n,w,g,y,c in row[2:]:
            assert w in (25,26) and w-g.bit_count()>=10 and g.bit_count()<=10
            assert y&~g==0 and g<2**row[1]
            assert n not in bank or (bank[n]==(y,c) and meta[n]==(g,w))
            bank[n]=(y,c);meta[n]=(g,w)
        for old,new in pairs:
            q1,_,g1,*_=row[old+2];q2,_,g2,*_=row[new+2]
            if q1==q2:continue
            for q,sgn,g,other in ((q1,-1,g1,g2),(q2,1,g2,g1)):
                for kind,mask in [('total',g),('exclusive',g&~other)]:
                    if mask:terms[old,new,kind][q]=(sgn,mask)
    return terms,bank.__getitem__
def masked(terms,reveal,pairs,mode):
    bounds={};unseen=defaultdict(dict)
    for u,v in pairs:
        for k in ('total','exclusive'):
            m=(u,v,k);lo=hi=0
            for q,(sgn,mask) in terms[m].items():
                w=mask.bit_count();unseen[q][m]=w
                if sgn<0:lo-=w
                else:hi+=w
            bounds[m]=[lo,hi]
    active=set(pairs);solved={};paid=0;tokens=0
    while active:
        pending=[]
        for u,v in sorted(active):
            ms=[(u,v,k) for k in ('total','exclusive')]
            state=False if any(bounds[m][1]<=0 for m in ms) else True if all(bounds[m][0]>0 for m in ms) else None
            if state is not None:
                solved[u,v]=dict(pass_both=state,at=paid,token_at=tokens,intervals=[bounds[m][:] for m in ms])
                active.remove((u,v))
            else:pending.extend(m for m in ms if bounds[m][0]<=0<bounds[m][1])
        if not pending:break
        widths={k:hi-lo for k,(lo,hi) in bounds.items()}
        relevant=set(pending)
        def rank(q):
            row=unseen[q];ms=[m for m in row if m in relevant]
            if not ms:return None
            ttl=sum(row[m] for m in ms)
            if mode=='typed':
                main=sum(row[m]/widths[m] for m in ms)
            elif mode=='no_type':
                # Use only total opportunity for scoring, for both outstanding questions.
                tm=[(m[0],m[1],'total') for m in ms]
                main=sum(row[t]/widths[t] for t in tm);ttl=sum(row[t] for t in tm)
            elif mode=='no_norm':main=ttl
            elif mode=='exclusive_first':main=sum(row[m] for m in ms if m[2]=='exclusive')
            elif mode=='narrow_first':main=-min(widths[m] for m in ms)
            elif mode=='fixed_order':main=ttl=0
            return -round(main,13),-ttl,q
        _,_,q=min(z for q in unseen if (z:=rank(q)) is not None)
        ans,cost=reveal(q)
        for m in unseen.pop(q):
            s,mask=terms[m][q];w=s*mask.bit_count();obs=s*(ans&mask).bit_count()
            bounds[m][0]+=obs-min(w,0);bounds[m][1]+=obs-max(w,0)
        tokens+=cost;paid+=1
    # No further predictions. Unmask for checking against exhaustive, exact archived choices.
    total={m:sum(s*(reveal(q)[0]&mask).bit_count() for q,(s,mask) in t.items()) for m,t in terms.items()}
    summary={}
    for (a,b),v in solved.items():
        y,e=[total[a,b,k] for k in ('total','exclusive')]
        assert v['pass_both']==(y>0 and e>0)
        assert all(lo<=actual<=hi for (lo,hi),actual in zip(v['intervals'],(y,e)))
        summary[NAMES[a]+'->'+NAMES[b]]=dict(v,total=y,exclusive=e,common=y-e)
    return dict(count=paid,tokens=tokens,stop_sum=sum(t['at'] for t in solved.values()),transitions=summary)
def run():
    rows=data();results={}
    for subset,x in [('all',rows),('outside28',[r for r in rows if r[0]])]:
        box=results[subset]={}
        for task,pairs in [('adjacent',[(i,i+1) for i in range(4)]),('all_pairs',list(permutations(range(5),2)))]:
            t,rev=setup(x,pairs);stats=box[task]={};print(subset,task)
            for mode in METHODS:
                s=stats[mode]=masked(t,rev,pairs,mode)
                print(mode,s['count'],s['tokens'],s['stop_sum'])
            if task=='adjacent':
                for p,v in stats['typed']['transitions'].items():print(p,v['total'],v['exclusive'],v['common'],v['pass_both'])
        hits=[sum(r[j+2][3].bit_count() for r in x) for j in range(5)]
        box.update(hits=hits,instances=len(x),n_gold=sum(r[1] for r in x))
    assert results['all']['hits']==[201,204,205,206,208]
    (ROOT/'results.json').write_text(json.dumps(results,indent=1)+'\n')
if __name__=='__main__':run()
