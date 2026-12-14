"""Optional reconstruction from W17 and the four first T12 numeric shards.
Only constrained numerical fitting; no generative model or upstream source execution.
"""
import os
for k in ['OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS']:os.environ[k]='1'
from pathlib import Path
import sys,json,zlib,base64,hashlib,functools,collections
import numpy as np
from scipy.optimize import minimize
H=Path(__file__).resolve().parent;phase=sys.argv[1];W=Path(sys.argv[2]);T=Path(sys.argv[3])
assert phase in ['discovery','audit']
def read(path,digest):
    data=path.read_bytes()
    assert hashlib.sha256(data).hexdigest()==digest,path.name
    return data
f=json.loads(read(T/'freeze.json','3dfd41ab655bc9356a015f88484c4bea6db8c8e1e652fbf4a146fce53bd5c071'))
def load(name):return read(T/name,f[name])
R=list(map(json.loads,load('input.jsonl').splitlines()))
assert len(R)==263 and sum(v['n'] for v in R)==119738
chunks=[]
for k in range(4):
    data=base64.b64decode(b''.join(load('matrix%d.z64'%k).splitlines()),validate=True)
    z=zlib.decompressobj();b=z.decompress(data,119738*7+1);assert z.eof and not z.unused_data and len(b)==119738*7
    chunks.append(np.frombuffer(b,np.uint8).reshape(-1,7))
M=np.split(np.hstack(chunks).astype(float)/100,np.cumsum([r['n'] for r in R])[:-1])
assert all(v.min()>=0 and v.max()<=1 for v in M)
train=[j for j,r in enumerate(R) if not r['audit']]
test=[j for j,r in enumerate(R) if r['audit']==(phase=='audit')]
assert len(train)==177 and len(test)==(177 if phase=='discovery' else 86)
anon=lambda j:hashlib.sha256(('anon12.'+R[j]['iid']).encode()).hexdigest()
test=sorted(test,key=anon)
repos=[r['repo'] for r in R];codes={g:k for k,g in enumerate(sorted(set(repos)))}
assert len(codes)==12
def read_w(cut):
    d={'discovery':['7d681dbb974714d5901d623b58c70a45c120abec08c93c607acd6cff71292e2d','565f4337604a4d8073690031196657662dc825749a53729af341426b3fb3f319'],'audit':['b910053d19f7ba695a96b3ba662add4ce6be4e920f682908b8b3dcbb777e02b2','8774ca518367b3ba6530b3eb8e45777ea279546a35fa7042093d0dbc44e480a5']}[cut]
    return [json.loads(read(W/(cut+'-'+k+'.json'),sha)) for k,sha in zip(['signal','evaluation'],d)]
A={z['iid']:z for z in map(json.loads,load('prediction.jsonl').splitlines())}
L={z['iid']:z for z in map(json.loads,load('labels.jsonl').splitlines()) if z['iid'] in {R[j]['iid'] for j in train+test}}
X={};Y={};outer={};entry={}
for cut in dict.fromkeys(['discovery',phase]):
    a,b=read_w(cut)
    for j,x,y in zip(sorted((j for j,r in enumerate(R) if r['audit']==(cut=='audit')),key=anon),a,b):
        r=R[j];g=L[r['iid']];cnt=len(r['pos']);order=r['D']+[k for k in range(cnt) if k not in r['D']]
        assert y==[g['n'],sum(1<<l for l,k in enumerate(order) if k in g['gold'])]
        X[j]=x;Y[j]=y;outer[j]=[k-cnt for k in g['gold'] if k>=cnt]
        candidates=list(range(10))+sorted(range(10,cnt),key=lambda k:-len(x[3][k]))[:3]
        entry[j]=not any(y[1]>>k&1 for k in candidates)
def fit(samples,null=False):
    assert samples and all(len(x)>0 and (y or null) for x,y in samples)
    sizes=np.array([len(x) for x,y in samples]);idx=np.cumsum(sizes)-sizes
    matrix=np.vstack([x for x,y in samples]);dim=matrix.shape[1]
    goal=sum((x[y].mean(0) for x,y in samples if y),np.zeros(dim))
    offset=np.repeat(np.log(sizes),sizes) if null else 0.
    def obj(w):
        u=matrix@w-offset;mx=np.maximum.reduceat(u,idx)
        if null:mx=np.maximum(mx,0)
        a=np.exp(u-np.repeat(mx,sizes));z=np.add.reduceat(a,idx)
        if null:z+=np.exp(-mx)
        return (mx+np.log(z)).sum()-goal@w+.5*w@w,matrix.T@(a/np.repeat(z,sizes))-goal+w
    opt=minimize(obj,np.zeros(dim),jac=True,method='L-BFGS-B',options=dict(maxiter=180,gtol=1e-7,ftol=1e-12))
    assert opt.success and np.isfinite(opt.x).all()
    return opt.x
@functools.lru_cache(None)
def rank(exclusions):
    rows=[(M[j],outer[j]) for j in train if repos[j] not in exclusions and outer[j]]
    return fit(rows)
def first(j,repo):
    w=rank(tuple(sorted({repo,repos[j]})))
    return int(np.argmax(np.round(M[j]@w,7)))
def features(j,t,mode):
    x=M[j];keep=np.arange(len(x))!=t
    return np.column_stack([x[keep]]+([] if mode=='no_identity' else [abs(x[keep]-x[t])])+[np.ones(keep.sum())])
def order(score,null):
    u=score-(np.log(len(score)) if null else 0.)
    z=max(float(u.max()),0.)
    q=np.exp(u-z)
    probs=q/(q.sum()+(np.exp(-z) if null else 0.))
    p=int(np.argmax(np.round(score,7)))
    return p,round(float(probs[p]),10)
modes=['full','no_null','no_identity','no_state']
out={};checks=[]
for repo in sorted(set(repos[j] for j in test)):
    observed=[j for j in train if repos[j]!=repo]
    evaluation=[j for j in test if repos[j]==repo]
    assert not set(observed)&set(evaluation)
    t={j:first(j,repo) for j in observed}
    wk={}
    summary={}
    for mode in modes:
        batch=[]
        for j in observed:
            if mode!='no_state' and (not entry[j] or t[j] in outer[j]):continue
            targets=[k-int(k>t[j]) for k in outer[j] if k!=t[j]]
            if mode=='no_null' and not targets:continue
            batch.append((features(j,t[j],mode),targets))
        wk[mode]=fit(batch,mode!='no_null')
        summary[mode]=[len(batch),sum(bool(y) for x,y in batch)]
    checks.append(dict(group=codes[repo],eligible_training=len(observed),tested=len(evaluation),training=summary))
    for j in evaluation:
        f0=first(j,repo)
        prior=A[R[j]['iid']]['picks'];assert set(prior['rank_anchor'])-set(prior['T7'])=={len(R[j]['pos'])+f0}
        ranked={}
        for mode in modes:
            v,c=order(features(j,f0,mode)@wk[mode],mode!='no_null')
            ranked[mode]=[v+int(v>=f0),c]
        z=np.delete(M[j],f0,0)
        v,c=order(z@rank((repo,)),False)
        ranked['second']=[v+int(v>=f0),c]
        for k,b in [('geometry',14),('literal',1)]:
            v=int(np.argmax(z[:,b]))
            ranked[k]=[v+int(v>=f0),float(z[v,b])]
        out[j]=[codes[repo],f0,ranked]
assert set(test)==set(out)
def dump(name,x):
    (H/(phase+'-'+name+'.json')).write_text(json.dumps(x,separators=(',',':'),sort_keys=True)+'\n')
# Write the complete prediction slate before constructing held-out response masks.
dump('offers',[out[j] for j in test]);dump('folds',checks)
dump('feedback',[outer[j] for j in test])
print(phase,len(out),'held-out predictions;',rank.cache_info().currsize,'nested fits')

