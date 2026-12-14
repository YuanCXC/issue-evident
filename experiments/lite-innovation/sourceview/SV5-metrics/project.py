"""Project only the accepted pre-existing metadata, label and rank ledgers. No original data files."""
from pathlib import Path
import json,hashlib,re,sys
from collections import Counter
HERE=Path(__file__).resolve().parent
HASH={
 'cohort':'3ba94a4dfb61cb38ff5aa51736fe79efea52744e25446e7e80b8089ffb614499',
 'scope':'60283d7b8091bbd3426bdf855104d0b72a5c264df9656039922f5ee27bbb34c7',
 'archive':'8b09a9bb430f61d78a47f674e571e7070b7811a8aad373b14bae1f11a2ff901a',
 'short':'6ee56e17c87717fc1329cd852183dcb35aa4c996ee95d8ac3ea78c66e3a8e9ae',
 'labels':'5cd272d8608da83843d49e9ed8270281a9e63ecf1bb0c2315e66828a02063617',
 'score_only':'5c2ad095f14184a7ff7b395ff79ee8ba48e24d2aa0512668ebab923fb1470b7c',
 'history':'42bf2406ada445de7309361a2a0004c68feb0906b473e6ef6a49991f665eb992',
 'targets':'a7de9a143bdd7a8e39d27a696cb560926da2f1c46604be468472fe2e4f73db76',
 'pool':'6e14b8b8e32f8c5b7ec9c7d771d8cfb996ebb50b53e5c6f8c6f15a8fdf95c347',
 'truth':'128d2d7673602c207aa7e6c2722468cbabb3229ff9963cf1fb40b151bdf18fc7',
 'collision':'6df636db70159603616ea2cb4a89f9056d8067b66886f26288b33a3a8b7b0d5d',
 'w2':'f5ce05389fc59164dfb5e0038ebac3d70ca6cd16328d4e61f5008e96bfa47b12'}
ARMS=('125B','199','200','205','208','214D')
def h(x):return hashlib.sha256(x.encode() if isinstance(x,str) else x).hexdigest()
def js(x):return json.dumps(x,separators=(',',':'),ensure_ascii=False,sort_keys=True)
def get(f,name):
    data=f.read_bytes()
    assert h(data)==HASH[name],name
    return data
def filter_rows(path,name,dev,fields):
    out={}
    for row in get(path,name).splitlines():
        m=re.search(br'"iid"\s*:\s*"([A-Za-z0-9_-]+)"',row);assert m
        i=m[1].decode()
        if i not in dev:continue
        assert i not in out
        v=json.loads(row);assert v['iid']==i
        out[i]={k:v[k] for k in fields}
    assert out.keys()==dev.keys(),name
    return out
def project(W,H,R,C,T,K,U):
    scope=set(json.loads(get(HERE/'scope_ah.json','scope')))
    cohort=json.loads(get(C,'cohort'))
    dev={i:q for i,q in cohort.items() if h('AH|'+i) in scope}
    assert len(cohort)==263 and len(dev)==len(scope)==177 and all(x['split']=='discovery' for x in dev.values())
    A=filter_rows(W/'archive.jsonl','archive',dev,['arms'])
    B=filter_rows(W/'route_inputs.jsonl','short',dev,['b','bans','bh'])
    G=filter_rows(W/'labels.jsonl','labels',dev,['gold'])
    X=filter_rows(H/'score_only.jsonl','score_only',dev,['targets'])
    Y=filter_rows(H/'history.jsonl','history',dev,['known'])
    F=filter_rows(R/'pool.jl','pool',dev,['skip','files'])
    L=filter_rows(R/'truth.jl','truth',dev,['file'])
    V=filter_rows(U,'w2',dev,['cheap','expensive','hash125','hash214','fill'])
    # Retrieve only 177 matching keyed records from the masked T32 object.
    tb=get(T,'targets')
    needed={h('t32:'+i)[:20]:i for i in dev}
    targets={}
    for m in re.finditer(br'"([a-f0-9]{20})"\s*:\s*(\{[^{}]*\})',tb):
        a=m[1].decode()
        if a in needed:targets[needed[a]]=json.loads(m[2])
    assert targets.keys()==dev.keys()
    # K1 anonymous rows are aligned to the lexicographically sorted cohort.
    kb=get(K,'collision')
    rows=re.findall(br'\{\s*"counts"\s*:\s*\{[^{}]*\}\s*,\s*"split"\s*:\s*"[a-z]+"\s*\}',kb)
    assert len(rows)==len(cohort)
    meta={i:json.loads(v) for i,v in zip(sorted(cohort),rows,strict=True) if i in dev}
    repos=sorted({h('SV5|repo|'+v['repo']) for v in dev.values()})
    def klist(data):return [tuple(x) for x in data]
    projected=[]
    for i,d in sorted(dev.items(),key=lambda a:h('SV5|row|'+a[0])):
        file=L[i]['file'];pool=F[i]['files']
        assert not F[i]['skip'] and len(pool)>=10 and len(pool)==len(set(pool))
        gold=klist(G[i]['gold']);assert len(set(gold))==len(gold)
        assert all(len(k)==2 and k[0]==file for k in gold)
        t=targets[i];kc=meta[i]['counts']
        assert meta[i]['split']=='discovery'
        assert t['file']==h(js([i,file]))[:20] and t['n']==kc['targets']==len(gold)
        assert sorted(h(js([i,*k])) for k in gold)==sorted(X[i]['targets'])
        sets={'125B':klist(B[i]['b'])}
        final={'125B':klist(B[i]['bans'])}
        prompt={'125B':B[i]['bh']}
        assert len(sets['125B'])==20 and final['125B']==klist(V[i]['cheap']) and V[i]['hash125']==B[i]['bh']
        check={arm:(hash_,seq_,p) for arm,hash_,seq_,p in Y[i]['known']}
        for m in ARMS[1:]:
            rec=A[i]['arms'][m];s=klist(rec['keys'])
            assert len(s)==len(set(s))
            order=[h(js([i,*k])) for k in s]
            assert (rec['h'],h(js(order)),rec['sel'])==check[m]
            sets[m]=s;final[m]=[s[pos] for pos in rec['sel']];prompt[m]=rec['h']
        assert final['214D']==klist(V[i]['expensive']) and V[i]['hash214']==prompt['214D']
        assert t['hit']==kc['final']==len(set(gold)&set(final['214D']))
        duplicates={k for k,n in Counter(sets['125B']).items() if n>1}
        assert int(bool(duplicates))==kc['D_with_multiple_spans']
        assert duplicates<=set(sets['214D'])
        assert len(set(gold)&duplicates)==kc['covered_collapsed']
        assert all(len(v)==len(set(v))==10 and set(v)<=set(sets[m]) for m,v in final.items())
        # Dense IDs are local to one task and reveal neither path nor qualified name.
        ids={k:j for j,k in enumerate(dict.fromkeys([k for r in sets.values() for k in r]+gold))}
        paths={k:j for j,k in enumerate(dict.fromkeys(pool+[file]+[x[0] for x in ids]))}
        signatures={}
        arms={}
        for m in ARMS:
            cand=[ids[k] for k in sets[m]]
            sel=[ids[k] for k in final[m]]
            assert signatures.setdefault(prompt[m],(cand,sel))==(cand,sel)
            arms[m]=dict(candidates=cand,ten=sel,prompt=list(signatures).index(prompt[m]))
        projected.append(dict(repo=repos.index(h('SV5|repo|'+d['repo'])),
                file=paths[file],top10=[paths[p] for p in pool[:10]],
                parents=[paths[k[0]] for k in ids],gold=sorted(ids[k] for k in gold),
                new=t['new'],collision=int(bool(duplicates)),fill125=V[i]['fill'],arms=arms))
    return dict(rows=projected,pins=HASH)
if __name__=='__main__':
    assert __debug__ and len(sys.argv)==8
    print(js(project(*map(Path,sys.argv[1:]))))

