"""Frozen 214 D joint selection replay."""
import ast, itertools as it, random, re, json, runpy, warnings
from pathlib import Path
from collections import Counter, defaultdict
import numpy as np
import psutil

d=runpy.run_path(str(Path(__file__).with_name("2026-12-08-s3-issue-fact-terminal.py")))
P,F,R,S,T=(d[k] for k in "PFRST")
F.memguard.watch(1600)
src=R.RUNS/"214-s3-issue-fact-priority/20261208-frozen-exchange"
out=R.RUNS/"219-joint-selection/20261213-replay"
out.mkdir(exist_ok=True,parents=True)
rows,prev,records,interface,_,_=d["inputs"](src)
old=R.read_jsonl(src/"terminal/scored.jsonl")
path=out/"rows.jsonl"
done=R.read_jsonl(path) if path.exists() else {}
warnings.filterwarnings("ignore",category=SyntaxWarning)
def parse(text):
    rd,wr,calls=set(),set(),set()
    for line in text.splitlines():
        x=line.strip()
        if not x or x.startswith(('#','def ','class ','@')): continue
        try: tree=ast.parse(x+' pass' if x.endswith(':') else x)
        except SyntaxError: continue
        for n in ast.walk(tree):
            if isinstance(n,ast.Attribute) and isinstance(n.value,ast.Name) and n.value.id=='self':
                if isinstance(n.ctx,ast.Store): wr.add(n.attr)
                if isinstance(n.ctx,ast.Load): rd.add(n.attr)
            if isinstance(n,ast.Call):
                f=n.func
                if isinstance(f,ast.Name): calls.add(f.id)
                if isinstance(f,ast.Attribute) and isinstance(f.value,ast.Name) and f.value.id=='self':
                    calls.add('self.'+f.attr)
    return rd,wr,calls

def one(iid):
    r=rows[iid]
    a=r["arms"]["D"]
    prompt,_=d["render"](iid,rows,prev,records,interface)
    assert R.digest(prompt)==a["sha256"]
    packet=json.loads(prompt[len(interface["instruction"]):])
    cards=packet["candidates"]
    keys=[(c['path'],c['qname']) for c in cards]
    orig=[keys.index(tuple(k)) for k in old[iid]['selected']]
    assert len(set(orig))==len(orig)==10
    facts=defaultdict(set)
    # Restore original table order before mapping frozen evidence.
    case=P.source_case(iid,records)
    case['library'].extend(prev[iid]['extra'])
    order=[keys.index(tuple(case['library'][j]['key'])) for j in a['table']]
    for i,j in zip(order,a['table']):
        for item in r['facts'].get(str(j),[]):
            f=tuple(item['fact'])
            if f[0] in ('frame','diagnostic'): facts[f].add(i)
    locked={next(iter(v)) for v in facts.values() if len(v)==1} & set(orig)
    issue=set(re.findall(r'\w+',packet['issue']))
    ops=[parse(c['source']) for c in cards]
    words=[set(re.findall(r'\w+',c['source'].lower())) for c in cards]
    edges=set()
    naive=set()
    sim={}
    for i,j in it.combinations(range(len(keys)),2):
        sim[i,j]=len(words[i]&words[j])/max(1,len(words[i]|words[j]))
        if keys[i][0]!=keys[j][0]: continue
        same=keys[i][1].rpartition('.')[0]==keys[j][1].rpartition('.')[0]
        if same: naive.add((i,j))
        for u,v in [(i,j),(j,i)]:
            parent,_,name=keys[v][1].rpartition('.')
            fields=(ops[u][1]&ops[v][0]) if same and parent else set()
            call=(('self.'+name in ops[u][2] and same) if parent else name in ops[u][2])
            if (fields or call) and issue & (fields|{name,keys[u][1].split('.')[-1]}):
                edges.add((i,j))
    sets=[]
    for n in range(3):
        for gone in it.combinations([i for i in orig if i not in locked],n):
            for add in it.combinations([i for i in order if i not in orig],n):
                sets.append([i for i in orig if i not in gone]+list(add))
    mat=np.zeros((len(sets),len(keys)),dtype=np.int16)
    mat[np.arange(len(sets))[:,None],np.array(sets)]=1
    base=mat[:,orig]@np.arange(10,0,-1)
    def pick(es,pair):
        score=base.copy()
        for i,j in es:
            score+=6*mat[:,i]*mat[:,j] if pair else 3*(mat[:,i]+mat[:,j])
        return sets[score.argmax()]
    def shuffle(seed):
        rng=random.Random(iid+str(seed))
        es=edges.copy()
        for _ in range(min(80,4*len(es))):
            if len(es)<2: break
            e,f=rng.sample(sorted(es),2)
            i,j=e
            k,l=f
            if len({i,j,k,l})!=4: continue
            options=[]
            for x,y in [(k,l),(l,k)]:
                b,c=tuple(sorted((i,x))),tuple(sorted((j,y)))
                if b in es or c in es: continue
                delta=sum(abs(int(u*10)-int(v*10)) for u,v in zip(sorted([sim[e],sim[f]]),sorted([sim[b],sim[c]])))
                options.append((delta,rng.random(),b,c))
            if options:
                _,_,b,c=min(options)
                if rng.random()<.5: es=es-{e,f}|{b,c}
        assert Counter(it.chain(*es))==Counter(it.chain(*edges))
        return es
    picks=dict(original=orig,group=pick(naive,True),individual=pick(edges,False),joint=pick(edges,True))
    sh=[]
    for seed in range(20):
        es=shuffle(seed)
        sh.append(sorted(es))
        assert pick(es,False)==picks['individual']
        picks['shuffle'+str(seed)]=pick(es,True)
    return dict(iid=iid,keys=keys,locked=sorted(locked),edges=sorted(edges),shuffled=sh,picks=picks)
for n,iid in enumerate(sorted(rows)):
    if iid not in done: S.append(path,one(iid))
    if n%50==0: print(n,psutil.Process().memory_info().rss//2**20,len(S.P0.Pool._cache),flush=True)
data=R.read_jsonl(path)
assert len(data)==299
R.freeze_json(out/'freeze.json',dict(rows=P.file_hash(path)))
gold=R.read_jsonl(R.SOURCES['gold'])
totals=defaultdict(Counter)
stats=Counter()
for iid,r in data.items():
    g=set(map(tuple,gold[iid]['targets']))
    keys=list(map(tuple,r['keys']))
    def hit(k): return g & {keys[i] for i in r['picks'][k]}
    o=hit('original')
    multi=len(g)>1
    full=g<=set(keys)
    changed=any(es!=r['edges'] for es in r['shuffled'])
    stats.update(gold=len(g),covered=len(g&set(keys)),multi=multi,eligible=multi and full,
                 edges=len(r['edges']),linked=bool(r['edges']),changed=changed,multi_changed=multi and changed,
                 multi_linked=multi and bool(r['edges']),single=len(g)==1)
    for k in r['picks']:
        h=hit(k)
        totals[k].update(complete=multi and h==g,rescue=multi and h==g and o!=g,harm=multi and o==g and h!=g,
            single=len(g)==1 and bool(h),single_loss=len(g)==1 and bool(o-h),single_gain=len(g)==1 and bool(h-o),
            hits=len(h),gain=len(h-o),loss=len(o-h),macro=len(h)/max(1,len(g)),moves=set(r['picks'][k])!=set(r['picks']['original']))
assert stats['gold']==321 and stats['covered']==236 and totals['original']['hits']==208
for v in totals.values(): v['macro']/=stats['single']+stats['multi']
avg={k:sum(totals['shuffle'+str(i)][k] for i in range(20))/20 for k in totals['joint']}
R.freeze_json(out/'summary.json',dict(stats=dict(stats),arms=dict(totals),shuffle_mean=avg))
print(stats)
for k in ['original','group','individual','joint']: print(k,totals[k])
print(avg)
