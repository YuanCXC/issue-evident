"""Rebuild de-identified W27 data from existing T14, T12 and pre-fix 194 packets."""
import json,hashlib,gzip,re,sys
from pathlib import Path
H=Path(__file__).resolve().parent
T=Path(sys.argv[1]);M=Path(sys.argv[2]);P=Path(sys.argv[3])
def get(p,h):
    b=p.read_bytes();assert hashlib.sha256(b).hexdigest()==h
    return b
def rows(p,h):return {r['iid']:r for r in map(json.loads,get(p,h).splitlines())}
R=rows(T/'input.jsonl','f5064202646c08cf43a6b7961678eba6c915c51bf12bb06c91f55ea5d60ddae8')
A=rows(T/'offer.jsonl','47a61b1f8463cd9c8487e3c22b9abc645f74a1dffb43f535c6cb199ded4e5395')
meta=json.loads(get(M/'metadata.json','d7f1d960c7a8b0044eb6944bdcbaf1aa3fc521dab4d2ba718e2cdc9c8ed91b37'))
assert set(R)==set(A)==set(meta) and len(R)==263
def victim(r):
    D,T=r['D'],r['T7']
    def cost(j):
        a,b,p=r['pos'][j]
        return ((a<=10)+(b<=10)+p,-b,-a,-D.index(j))
    return min(set(D[5:])&set(T),key=cost)
X={'discovery':[],'audit':[]};keep={}
for i in sorted(R,key=lambda i:hashlib.sha256(('anon12.'+i).encode()).hexdigest()):
    assert re.fullmatch(r'[A-Za-z0-9._-]+',i)
    r=R[i];sha,K,markers,snapshot,order_digest=meta[i]
    data=json.loads(gzip.decompress(get(P/(i+'.json.gz'),sha)))
    assert data['iid']==i and data['snapshot_id']==snapshot
    L=data['library'][:len(data['bound'])]
    assert len(L)==len(r['pos'])+r['n'] and len(K)==len(r['pos'])
    assert len(set(tuple(v['key']) for v in L))==len(L)
    ids=K+[j for j in range(len(L)) if j not in set(K)]
    assert len(set(ids))==len(ids)
    D=r['D'];B=r['T7'].copy();q=A[i]['arms']['full']
    if q is not None:B[B.index(victim(r))]=q
    assert len(set(B))==len(B)==10
    pool=list(dict.fromkeys(list(range(len(K)))+D+B+[r['arms'][a] for a in ('rank_anchor','D_near','rank_near')]))
    files=[L[ids[j]]['key'][0] for j in pool]
    starts=[min(L[ids[j]]['source_lines']) for j in pool]
    groups=[files.index(s) for s in files]
    lines=[v-min(n for n,g in zip(starts,groups) if g==k) for v,k in zip(starts,groups)]
    phase='audit' if r['audit'] else 'discovery'
    X[phase].append([groups,lines,[pool.index(j) for j in D],[pool.index(j) for j in B]])
    keep[i]=(phase,pool)
for phase,signal in X.items():
    (H/(phase+'-signal.json')).write_text(json.dumps(signal,separators=(',',':'))+'\n')
G=rows(T/'labels.jsonl','07aad6c4dd8f9d5ef50b7a40e1dcf9ee5c06dea27dfcf509d459779be6a74917')
assert set(G)==set(R)
Y={'discovery':[],'audit':[]}
for i,(phase,pool) in keep.items():
    Y[phase].append([G[i]['n'],sum(1<<k for k,v in enumerate(pool) if v in G[i]['gold'])])
for phase,truth in Y.items():
    (H/(phase+'-evaluation.json')).write_text(json.dumps(truth,separators=(',',':'))+'\n')

