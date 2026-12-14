#!/usr/bin/env python3
"""W2: leave-repository-out test of the pre-plan switch; no online model request."""
import random, json,zlib, math
from collections import defaultdict
from resolve import ROOT,CACHE,OUT,save,emit,by_id,read,digest,download,PIN
from score import observed,sign_p
ARMS=('full','minus_link','risk','overlap','hash','all_214','all_125')
def project(row):
    # This allowlist excludes n_gold, base10, window20 and every response.
    return {a:[(c['path'],c['qname'],c['start'],c['end'],c['use_end']) for c in row['cand'][a]] for a in 'AB'},row['n_sub_queries']
def mean(v):return sum(v)/len(v)
def compute(cands,nq):
    A,B=cands['A'],cands['B']
    assert len(A)==len(B)==20
    base=[]; interaction=[]
    rank={x[:2]:n for n,x in enumerate(A)}
    for low in [0,10]:
        idx=range(low,low+10)
        # Disagreement: distance in A vs B, absent candidate has distance 20.
        g=[abs(j-rank[B[j][:2]])/20 if B[j][:2] in rank else 1 for j in idx]
        h=[(B[j][3]-B[j][4])/(B[j][3]-B[j][2]+1) for j in idx]
        assert all(0<=u<=1 for u in h)
        files=len({B[j][0] for j in idx})
        overlap=len({A[j][:2] for j in idx}&{B[j][:2] for j in idx})/10
        base.extend([overlap,mean(g),mean(h),files])
        interaction.append(mean([x*y for x,y in zip(g,h)])-mean(g)*mean(h))
    return base+[nq]+interaction
def solve(M,b):
    # Pivoted Gaussian elimination for a small ridge system.
    A=[list(v)+[x] for v,x in zip(M,b)];n=len(A)
    for j in range(n):
        u=max(range(j,n),key=lambda u:abs(A[u][j]))
        A[j],A[u]=A[u],A[j]
        scale=A[j][j]; assert abs(scale)>1e-10
        A[j]=[x/scale for x in A[j]]
        for i in range(n):
            if i!=j:A[i]=[x-A[i][j]*y for x,y in zip(A[i],A[j])]
    return [v[-1] for v in A]
def dot(x,y):return sum(a*b for a,b in zip(x,y))
def fit(train,d,target):
    n=len(train)
    X=[r['x'][:d] for r in train]; Y=[r[target] for r in train]; intercept=mean(Y)
    mu=list(map(mean,zip(*X)));sigma=[math.sqrt(mean([(v-m)**2 for v in z])) or 1 for z,m in zip(zip(*X),mu)]
    norm=lambda row:[(v-m)/s for v,m,s in zip(row,mu,sigma)]
    cols=list(zip(*[norm(x) for x in X]))
    b=[dot(x,[v-intercept for v in Y]) for x in cols]
    M=[[dot(x,y)+(.1*n if i==j else 0) for i,y in enumerate(cols)] for j,x in enumerate(cols)]
    params=solve(M,b)
    return dict(n=n,target=target,penalty=.1*n,coef=params,mu=mu,sigma=sigma,intercept=intercept)
def predict(model,x):
    return model['intercept']+dot(model['coef'],[(a-b)/c for a,b,c in zip(x,model['mu'],model['sigma'])])
def unpack(cands,iid,raw):
    order=list(range(20));random.Random(zlib.crc32(iid.encode('utf8'))).shuffle(order)
    out=[]
    for item in json.loads(raw['text'])['functions']:
        k=item['id'] if type(item)==dict else item
        if isinstance(k,int) and 1<=k<=20 and cands["B"][order[k-1]][:2] not in out:out.append(cands["B"][order[k-1]][:2])
    n=len(out)
    for j in range(20):
        if cands["B"][j][:2] not in out:out.append(cands["B"][j][:2])
    return [list(pair) for pair in out[:10]],10-n
def materialize():
    manifest=json.loads((ROOT/'w2_inputs.json').read_bytes())
    assert manifest['pin']==PIN
    for item in manifest['records'].items():download(item)
    raw={r['iid']:(n,r) for n,r in enumerate(read('125_requests.jsonl'),1) if r['stage']=='B' and r['status']=='ok'}
    assert len(raw)==299
    saved=by_id('125_rows.jsonl')
    feats={r['iid']:project(r) for r in read('125_candidates.jsonl')}
    out=[]
    for r in observed()[0]:
        i=r['iid']; c,nq=feats[i]; x=compute(c,nq)
        assert [list(q[:2]) for q in c['B'][:10]]==r['keys'][:10]
        j,req=raw[i];cheap,fill=unpack(c,i,req)
        assert cheap==saved[i]['arms']['B']['final']
        expensive=[r['keys'][j] for j in r['terminal_ids']]
        T=set(map(tuple,r['gold'])); cc=sum(tuple(k) in T for k in cheap);ec=sum(tuple(k) in T for k in expensive)
        out.append(dict(iid=i,repo=r['repo'],design=r['design'],transfer=r['transfer'],x=x,
                        raw125_line=j,hash125=req['prompt_sha256'],hash214=r['prompt_sha256'],
                        cheap=cheap,expensive=expensive,gold=sorted(T),fill=fill,
                        tokens125=req['prompt_tokens']+req['completion_tokens'],
                        tokens214=r['plan_tokens']+r['historical_terminal_tokens'],
                        cc=cc,ec=ec,budget_gain=ec-cc,risk125=len(T)-cc,cheap_route={},pred={}))
    return out
def route(rows):
    folds={}
    for repo in sorted({r['repo'] for r in rows}):
        train=[r for r in rows if r['repo']!=repo and not r['design']]
        assert all(r['repo']!=repo for r in train)
        folds[repo]={k:fit(train,d,t) for k,d,t in [('full',11,'budget_gain'),('minus_link',9,'budget_gain'),('risk',11,'risk125')]}
        for r in rows:
            if r['repo']!=repo:continue
            r['pred']={k:predict(m,r['x']) for k,m in folds[repo].items()}
            r['pred']['overlap']=1-r['x'][0];r['pred']['hash']=0
        for design in (True,False):
            group=[r for r in rows if r['repo']==repo and r['design']==design]
            for arm in ARMS:
                n=0 if arm=='all_214' else len(group) if arm=='all_125' else len(group)//3
                score=lambda r:(r['pred'].get(arm,0),digest(('W2-fixed:'+r['iid']).encode()))
                for j,r in enumerate(sorted(group,key=score)):r['cheap_route'][arm]=j<n
    return folds
def hits(r,a):
    T=set(map(tuple,r['gold']))
    return T&set(map(tuple,r['cheap'] if r['cheap_route'][a] else r['expensive']))
def report(rows):
    result=dict(issues=len(rows),gold=sum(len(r['gold']) for r in rows),n_labeled=sum(bool(r['gold']) for r in rows),
                n_single=sum(len(r['gold'])==1 for r in rows),n_multi=sum(len(r['gold'])>1 for r in rows),scores={},full_minus={})
    for a in ARMS:
        h=[len(hits(r,a)) for r in rows];assert h==[r['cc'] if r['cheap_route'][a] else r['ec'] for r in rows];n=[len(r['gold']) for r in rows]
        calls=sum(r['cheap_route'][a] for r in rows)
        cost=sum(r['tokens125'] if r['cheap_route'][a] else r['tokens214'] for r in rows)
        result['scores'][a]=dict(hits=sum(h),macro=mean([x/y for x,y in zip(h,n) if y]),single=sum(x for x,y in zip(h,n) if y==1),
             complete_multi=sum(x==y for x,y in zip(h,n) if y>=2),s3_tokens=cost,cheap_calls=calls,plans=len(rows)-calls,
             total_logical_calls=3*len(rows)-calls)
        dif=[];w=l=up=down=fork=0
        for r in rows:
            u,v=hits(r,'full'),hits(r,a)
            fork+=r['cheap_route']['full']!=r['cheap_route'][a]
            w+=len(u)>len(v);l+=len(u)<len(v);up+=len(u-v);down+=len(v-u)
            if u!=v:dif.append(dict(iid=r['iid'],gain=sorted(u-v),loss=sorted(v-u)))
        result['full_minus'][a]=dict(added=up,lost=down,fork=fork,win=w,loss=l,sign_p=sign_p(w,l),changed=dif)
    return result
def main():
    files=['workflow2.py','W2_DESIGN.md','w2_inputs.json','score.py','out/lock.json']
    lock={p:digest((ROOT/p).read_bytes()) for p in files}
    save(OUT/'w2_lock.json',lock)
    rows=materialize();assert sum(r['cc'] for r in rows)==195 and sum(r['ec'] for r in rows)==208;folds=route(rows)
    emit(OUT/'w2_rows.jsonl',rows)
    save(OUT/'w2_folds.json',folds)
    result={'pin':PIN,'new_model_requests':0,'issue_code_runs':0,'all':report(rows),
            'not_named':report([r for r in rows if not r['design']]),
            'other_repos_not_named':report([r for r in rows if r['transfer']])}
    for s in ('all','not_named','other_repos_not_named'):
        print(s, result[s]['issues'],result[s]['gold'])
        for a,v in result[s]['scores'].items():
            d=result[s]['full_minus'][a]
            print(a,v,'fork',d['fork'],'gain/loss',d['added'],d['lost'])
    assert result['all']['scores']['all_214']['hits']==208
    s=result['not_named']['scores'];f=s['full'];b=s['all_214']
    result['screen_pass']=(f['hits']>=b['hits'] and f['macro']>=b['macro'] and f['complete_multi']>=b['complete_multi']
      and f['s3_tokens']<b['s3_tokens'] and all(f['hits']>s[a]['hits'] for a in ('minus_link','risk','overlap')))
    print('W2 screen:',result['screen_pass'])
    save(OUT/'w2_summary.json',result)
if __name__=='__main__':main()
