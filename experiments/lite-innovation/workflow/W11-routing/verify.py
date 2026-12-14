from route import sequence,HERE
from pathlib import Path
import hashlib,json,math
def compare(rows,decisions,arm):
    stat={'hits':0,'single':0,'multi':0,'terminal_tokens':0,'plan_tokens':0,'different_prompt':0,
          'full_added':0,'full_lost':0,'full_wins':0,'full_losses':0}
    macro=[]
    for row,d in zip(rows,decisions):
        _,n,pt,*paths=row
        q,m,t=paths[d[arm]];p,f,_=paths[d['full']]
        h=m.bit_count();assert h<=n and (p!=q or f==m)
        stat['hits']+=h
        stat['single']+=int(n==h==1)
        stat['multi']+=int(n>=2 and h==n)
        if n:macro.append(h/n)
        stat['terminal_tokens']+=t
        stat['plan_tokens']+=pt
        stat['different_prompt']+=int(p!=q)
        stat['full_added']+=(f&~m).bit_count()
        stat['full_lost']+=(m&~f).bit_count()
        stat['full_wins']+=int(f.bit_count()>h)
        stat['full_losses']+=int(f.bit_count()<h)
    stat['macro']=round(100*sum(macro)/len(macro),6)
    a,b=stat['full_wins'],stat['full_losses']
    stat['sign_p']=min(1,2*sum(math.comb(a+b,j) for j in range(min(a,b)+1))/2**(a+b)) if a+b else None
    stat['S3_tokens']=stat['terminal_tokens']+stat['plan_tokens']
    return stat
def main():
    for l in (HERE/'lock.txt').read_text().splitlines():
        h,p=l.split()
        assert hashlib.sha256((HERE/p).read_bytes()).hexdigest()==h
    routes=sequence()
    assert hashlib.sha256(json.dumps(routes,sort_keys=True,separators=(',',':')).encode()).hexdigest()==(HERE/'routing.sha256').read_text().strip()
    rows=json.loads((HERE/'score-data.json').read_bytes())
    assert len(routes)==len(rows)==299
    out={}
    for label,filtered in [('all',False),('outside28',True)]:
        inputs,chosen=zip(*[(r,d) for r,d in zip(rows,routes) if not filtered or r[0]])
        upper=sum(max(m.bit_count() for q,m,t in r[3:]) for r in inputs)
        res={a:compare(inputs,chosen,a) for a in routes[0]}
        for a,v in res.items():assert v['full_added']-v['full_lost']==res['full']['hits']-v['hits']
        n=sum(r[1] for r in inputs)
        assert (res['fixed_214D']['hits'],upper,n)==((190,192,283) if filtered else (208,214,321))
        print(label,len(inputs),n,upper,'calls',3*len(inputs))
        for a,t in res.items():print(a,t['hits'],t['single'],t['multi'],t['macro'],t['S3_tokens'],t['different_prompt'],t['full_added'],t['full_lost'])
        out[label]=dict(issues=len(inputs),goals=n,hindsight_upper=upper,logical_calls=3*len(inputs),methods=res)
    assert out['all']['methods']['fixed_214D']['S3_tokens']==2308944
    (HERE/'results.json').write_text(json.dumps(out,indent=1)+'\n')
if __name__=='__main__':main()
