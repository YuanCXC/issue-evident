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
def design(j,repo):
    t=first(j,repo);x=M[j];other=np.delete(x,t,axis=0)
    scores=np.round(other@rank(tuple(sorted({repo,repos[j]}))),7)
    order=np.argsort(-scores,kind='stable')
    assert len(order)>=10
    centers=dict(true=x[t],runner=other[order[0]],mean=other.mean(0),
                 median=np.median(other,axis=0),half=np.full(x.shape[1],.5))
    for seed in range(32):
        k=int(hashlib.sha256(('W23.'+str(seed)+'.'+str(j)).encode()).hexdigest(),16)%10
        centers['swap%02d'%seed]=other[order[k]]
    return t,other,centers,order
def create(other,origin):
    return np.column_stack([other]+([] if origin is None else [np.abs(other-origin)])+[np.ones(len(other))])
ARMS=dict(real='true',base=None,runner='runner',mean='mean',median='median',half='half')
for seed in range(32):
    s='swap%02d'%seed;ARMS[s]=s
out={};checks=[]
for repo in sorted(set(repos[j] for j in test)):
    observed=[j for j in train if repos[j]!=repo and outer[j]]
    evaluation=[j for j in test if repos[j]==repo]
    assert not set(observed)&set(evaluation)
    info={j:design(j,repo) for j in observed+evaluation}
    wk={}
    for mode,kind in ARMS.items():
        batch=[]
        for j in observed:
            t,other,anchors,order=info[j]
            targets=[k-int(k>t) for k in outer[j] if k!=t]
            if not targets:continue
            batch.append((create(other,anchors.get(kind)),targets))
        wk[mode]=fit(batch,False)
    checks.append(dict(group=codes[repo],training_with_prior_positive=len(observed),tested=len(evaluation),training_after_exclusion=len(batch)))
    for j in evaluation:
        f0,other,anchors,order=info[j]
        prior=A[R[j]['iid']]['picks'];assert set(prior['rank_anchor'])-set(prior['T7'])=={len(R[j]['pos'])+f0}
        ranked={}
        for mode,kind in dict(ARMS,switch_runner='runner',switch_mean='mean').items():
            coef=wk['real'] if mode.startswith('switch_') else wk[mode]
            v=int(np.argmax(np.round(create(other,anchors.get(kind))@coef,7)))
            ranked[mode]=[v+int(v>=f0),0]
        for m,k in [('second',int(order[0])),('geometry',int(other[:,14].argmax())),('literal',int(other[:,1].argmax()))]:
            ranked[m]=[k+int(k>=f0),0]
        out[j]=[codes[repo],f0,ranked]
assert set(test)==set(out)
def dump(name,x):
    (H/(phase+'-'+name+'.json')).write_text(json.dumps(x,separators=(',',':'),sort_keys=True)+'\n')
dump('offers',[out[j] for j in test]);dump('folds',checks)
dump('feedback',[outer[j] for j in test])
print(phase,len(out),'held-out predictions;',rank.cache_info().currsize,'nested fits')

