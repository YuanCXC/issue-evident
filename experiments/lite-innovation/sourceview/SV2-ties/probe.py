"""SV1: offline source-index representation probe. Stdlib only, no repo imports.
Python 3.12, assertions enabled. Output contains counts and digests, never raw rows.
"""
from pathlib import Path
from collections import Counter, defaultdict
import argparse, ast, functools, gzip, hashlib, json, math, random, re, tarfile, warnings
REV = 'e136f62d289b4b92af3a233667f77d8f6e83e987'
COHORT = '3ba94a4dfb61cb38ff5aa51736fe79efea52744e25446e7e80b8089ffb614499'
SCOPE = '60283d7b8091bbd3426bdf855104d0b72a5c264df9656039922f5ee27bbb34c7'
TREE = 'c025ad6b52323d8cd69a3547de63665a7e560872d9c498866796e7bb5a9adb7a'
ROOT = Path(__file__).resolve().parent
S3 = 'runs/s3-function-locator/'
PACK = S3+'194-s3-behavior-evidence-planning/20261206-bound-verified/packets/'
INSTR = S3+'168-s3-string-ids/20261203T143256-pilot/interface.json'
EXTRA = S3+'200-s3-evidence-queries/20261207-executable-checks/execution.jsonl'
QUEUE = S3+'213-s3-redundant-seat-review/20261208-same-width/rows.jsonl'
FACTS = S3+'214-s3-issue-fact-priority/20261208-frozen-exchange/rows.jsonl'
DENY = re.compile(r'(?i)(?:^|/)(?:security|auth|csrf|secret[s]?|crypt[o]?|credentials|advisories)(?:/|[.\-_]|$)')
SAFE_ID = re.compile(r'[\w-]+',re.ASCII)
ID = re.compile(rb'"iid"\s*:\s*"([A-Za-z0-9_-]+)"')
def js(x): return json.dumps(x,ensure_ascii=False,separators=(',',':'))
def h(b): return hashlib.sha256(b).hexdigest()
def sha(x): return h(js(x).encode())
def safe(p): return p.endswith('.py') and not DENY.search(p)
def verified(path,pin):
    b=path.read_bytes()
    assert hashlib.sha1(b'blob %d\0'%len(b)+b).hexdigest()==pin
    return b
def prepare(a):
    scope=(ROOT/'scope_ah.json').read_bytes()
    assert h(scope)==SCOPE
    allowed=set(json.loads(scope)); assert len(allowed)==177
    meta=a.cohort.read_bytes(); assert h(meta)==COHORT
    cases={i:v for i,v in json.loads(meta).items() if h(('AH|'+i).encode()) in allowed}
    assert len(cases)==177 and all(SAFE_ID.fullmatch(i) and r['split']=='discovery' for i,r in cases.items())
    if a.limit is not None:
        assert 1<=a.limit<=177
        cases={i:cases[i] for i in sorted(cases)[:a.limit]}
    tree=json.loads(a.tree.read_bytes()); assert tree['sha']==REV and not tree['truncated']
    pins={x['path']:x['sha'] for x in tree['tree'] if x['type']=='blob'}
    assert sha(sorted(pins.items()))==TREE
    def get(rel): return verified(a.repo/rel,pins[rel])
    def project(rel,fields):
        selected={}
        for row in get(rel).splitlines():
            m=ID.search(row); assert m
            i=m[1].decode()
            if i not in cases: continue
            z=json.loads(row); assert i==z['iid'] and i not in selected
            selected[i]={n:z[n] for n in fields}
        assert selected.keys()==cases.keys()
        return selected
    que=project(QUEUE,('reference','with_evidence','A_slots','core_slots'))
    facts=project(FACTS,('original','orders','checked_new','arms'))
    extras=project(EXTRA,('extra',))
    instruction=json.loads(get(INSTR))['instruction']
    for i in sorted(cases):
        p=json.loads(gzip.decompress(get(PACK+i+'.json.gz')))
        assert p['iid']==i and p['snapshot_id']==cases[i]['snapshot_id']
        yield i,p,que[i],facts[i],extras[i]['extra'],instruction,a.snap/(i+'.tgz'),cases[i]

def body(card):
    rows=[(int(k),v) for k,v in re.findall(r'^([0-9]+): (.*)$',card['text'],re.MULTILINE)]
    assert rows and [k for k,v in rows]==card['source_lines']
    return '\n'.join(v for k,v in rows)
def table_hash(i,issue,lib,positions,instruction):
    cards=[dict(id='LOC_'+chr(65+n),path=lib[j]['key'][0],qname=lib[j]['key'][1],
                lines=lib[j]['source_lines'],source=body(lib[j])) for n,j in enumerate(positions)]
    random.Random('198-source-final-'+i).shuffle(cards)
    return h((instruction+js(dict(issue=issue,candidates=cards))).encode())
def validate(p):
    keys=[tuple(x) for x in p['bound']]
    assert len(keys)==len(set(keys)) and keys==sorted(keys)
    n=len(keys); prior=p['fallback']; lib=p['library']
    assert prior==list(range(len(prior))) and len(prior) in (19,20)
    assert set(map(lambda c:tuple(c['key']),lib[:n]))==set(keys)
    assert n>=len(prior)+6
    for c in lib:
        assert c['id'][0]=='F' and int(c['id'][1:])>=1
        assert tuple(c['key'])==keys[int(c['id'][1:])-1]
    return lib[:n],len(prior)

# Only obtain complete bodies for issues whose entire function list can be scanned.
# Locate each function by file, definition start and leaf name. Require a unique
# AST span, exact/suffix qname match, and agreement with every primary excerpt.
FN=(ast.FunctionDef,ast.AsyncFunctionDef)
@functools.lru_cache(maxsize=480)
def parse(data):
    try:
        text=data.decode('utf-8-sig').replace('\r\n','\n').replace('\r','\n')
        tree=ast.parse(text)
    except (SyntaxError,ValueError,UnicodeError,RecursionError): return None
    lines=text.split('\n')
    out=defaultdict(list)
    def walk(node,scope):
        if isinstance(node,(*FN,ast.ClassDef)):
            scope=scope+(node.name,)
            if isinstance(node,FN):
                out[(node.lineno,node.name)].append(('.'.join(scope),node.end_lineno))
        for sub in ast.iter_child_nodes(node): walk(sub,scope)
    walk(tree,())
    return lines,out
def load_bodies(archive,r,prim):
    paths={c['key'][0] for c in prim}
    if any(not safe(f) for f in paths): return None,'sensitive_or_nonpy'
    assert archive.stat().st_size<80000000 and h(archive.read_bytes())==r['archive']
    data={}; total=0
    with tarfile.open(archive,'r:gz') as t:
        for member in t:
            prefix,_,path=member.name.partition('/')
            assert prefix==r['repo'].split('/')[-1]+'-'+r['commit'] and '..' not in path.split('/') and not path.startswith('/')
            if path not in paths: continue
            assert member.isfile() and not member.issym() and not member.islnk() and path not in data
            if member.size>4000000: return None,'size'
            total+=member.size; assert total<=180000000
            data[path]=parse(t.extractfile(member).read())
            if len(data)==len(paths): break
    if paths!=data.keys() or not all(data.values()): return None,'file_or_parse'
    result={}
    for c in prim:
        p,q=c['key']; ls,defs=data[p]
        assert len(c['ranges'])==1
        start,stop=c['ranges'][0]
        hits=defs.get((start,q.rsplit('.',1)[-1]),[])
        if len(hits)!=1: return None,'binding'
        full,end=hits[0]
        if not (full==q or full.endswith('.'+q)) or end<stop: return None,'qualification_or_span'
        nums=[x for x in range(start,stop+1) if ls[x-1].strip()]
        if nums!=c['source_lines'] or body(c)!='\n'.join(ls[x-1] for x in nums): return None,'snippet'
        result[p,q]='\n'.join(ls[start-1:end])
    return result,'complete'

# Independent implementation of the 004/009 lexical scoring specification used by 194.
# Deliberately deterministic query-term summation: the historical implementation uses
# set order. Strict original rank equality is checked, never assumed.
WORD=re.compile(r'[A-Za-z_][A-Za-z_0-9]*')
CAMEL=re.compile(r'[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+')
STOP=set(('the a an and or of to in is it for on be with this that as at by from but not are was '
          'were when which would should could can will if then than there these those we you i my '
          'our its have has had do does did so such also only some any all no self none true false '
          'return def class import print elif else while try except finally lambda yield pass raise '
          'assert global nonlocal del').split())
def terms(s):
    return [u for w in WORD.findall(s) for a in w.split('_') for z in CAMEL.findall(a)
            if len(z)>1 and (u:=z.lower()) not in STOP]
@functools.lru_cache(maxsize=16000)
def freq(q,txt):
    return Counter(2*terms(q)+terms(txt))
def scores(records,query):
    # Rows carry key, ordinals of the protected prefix (or -1), and exact bytes as text.
    docs={key:freq(key[1],txt) for key,prior,txt in records}
    assert len(docs)==len(records)
    N=len(docs); lengths={k:sum(c.values()) for k,c in docs.items()}
    avg=sum(lengths.values())/N; assert avg>0
    df=Counter(t for c in docs.values() for t in query & c.keys())
    weight={t:math.log(1+(N-v+.5)/(v+.5)) for t,v in df.items()}
    values={}
    for k,c in docs.items():
        s=0.0
        for t in sorted(query & c.keys()):
            tf=c[t]
            s+=weight[t]*(tf*(1.2+1))/(tf+1.2*(1-.75+.75*lengths[k]/avg))
        values[k]=s
    return values
def views(seq):
    # Only input envelopes are reordered. Payloads are immutable, and checked by identity.
    assert len({k for k,r,p in seq})==len(seq)
    originals={k:(r,p) for k,r,p in seq}
    def check(rows):
        assert len(rows)==len(seq)
        assert {k:(r,p) for k,r,p in rows}==originals
        return rows
    yield 'initial',check(seq)
    yield 'reverse',check(seq[::-1])
    yield 'path',check(sorted(seq,key=lambda z:z[0]))
    rows=sorted(seq,key=lambda z:sha(['SV1',z[0]]))
    yield 'sha',check(rows)
    # A column-oriented index over the same payloads; preserve all links.
    layout=[dict(payload=p,prior=r,identity=k) for k,r,p in rows[::2]+rows[1::2]]
    yield 'fields',check([(d['identity'],d['prior'],d['payload']) for d in layout])
def delta(a,b):
    return {'order':int(a!=b),'at6':int(set(a[:6])!=set(b[:6])),
            'at6_new':len(set(b[:6])-set(a[:6])),'at1':int(a[:1]!=b[:1])}
def merge(c,prefix,d):
    for k,v in d.items(): c[prefix+'_'+k]+=v
def lexical(prim,n0,source,Q,c,prefix):
    seq=[]
    for j,a in enumerate(prim):
        k=tuple(a['key'])
        if k in source: seq.append((k,j if j<n0 else -1,source[k]))
    prior=[k for k,j,_ in seq if j>=0]
    hist=[k for k,j,_ in seq if j<0]
    assert len(hist)>=6
    c[prefix+'_tasks']+=1; c[prefix+'_indexed']+=len(seq)
    c[prefix+'_eligible_tail']+=len(hist)
    initial={}; any_drift=Counter()
    for name,view in views(seq):
        assert sorted(((j,k) for k,j,_ in view if j>=0))==[(j,k) for k,j,_ in seq if j>=0]
        sc=scores(view,Q); remaining=[k for k,j,_ in view if j<0]
        rank={
            'keyed':sorted(remaining,key=lambda k:(-sc[k],k)),
            'arrival':sorted(remaining,key=lambda k:-sc[k]),
            'round12':sorted(remaining,key=lambda k:(-round(sc[k],12),k)),
            'path':sorted(remaining)}
        if name=='initial':
            initial=rank; orig_scores=sc
            if prefix=='whole':
                merge(c,'history_vs_rebuilt',delta(hist,rank['keyed']))
                merge(c,'history_vs_rounded',delta(hist,rank['round12']))
            merge(c,prefix+'_keyed_vs_path',delta(rank['keyed'],rank['path']))
            merge(c,prefix+'_keyed_vs_round12',delta(rank['keyed'],rank['round12']))
            vals=[sc[k] for k in rank['keyed']]
            c[prefix+'_tied_cut']+=vals[5]==vals[6] if len(vals)>6 else 0
            c[prefix+'_tied_any']+=len(vals)!=len(set(vals))
            c[prefix+'_tied_first']+=vals[0]==vals[1]
        assert sc==orig_scores
        for arm,output in rank.items():
            assert len(prior+output)==len(source)
            assert set(prior+output)==source.keys()
            if name=='initial': continue
            d=delta(initial[arm],output)
            for k,v in d.items(): any_drift[arm+'_'+k]=max(any_drift[arm+'_'+k],v)
        c[prefix+'_views']+=1
    merge(c,prefix,any_drift)
    return sha([prior,initial['keyed']])

def dq(q,f,lib,c):
    assert q['reference']==f['original']
    slots=q['A_slots']+q['core_slots']
    assert len(slots)==len(set(slots)) and all(0<=j<len(f['original']) for j in slots)
    queue=q['with_evidence']; checked=f['checked_new']; hist=f['orders']['D']
    assert len(set(queue))==len(queue) and set(map(int,checked))<=set(queue)
    assert all(checked.values()) and set(map(int,checked))==set(hist)
    c['with_evidence']+=len(queue); c['D_entries']+=len(hist)
    c['D_nonempty']+=bool(hist); c['D_competing']+=len(hist)>1
    c['D_distinct_identities']+=len({tuple(lib[k]['key']) for k in hist})
    a=f['arms']['D']; changed=[n for n,(i,j) in enumerate(zip(f['original'],a['table'],strict=True)) if i!=j]
    assert len(changed)<=1
    if changed:
        assert changed[0] in slots and a['table'][changed[0]] in hist
    c['D_original_moves']+=bool(changed)
    # Card position is a stable foreign key; storage view never changes this key.
    records=[((*lib[i]['key'],i),ordinal,(lib[i],checked.get(str(i),[]))) for ordinal,i in enumerate(queue)]
    def strength(record):
        facts=record[2][1]
        return (-sum(a[0] in {'frame','diagnostic','message'} for a in facts),
                -sum(a[0]=='literal' for a in facts),-len(facts))
    groups=Counter(strength(z) for z in records if z[2][1])
    c['D_tie_cases']+=any(x>1 for x in groups.values())
    c['D_tie_entries']+=sum(x for x in groups.values() if x>1)
    c['D_tie_groups']+=sum(x>1 for x in groups.values())
    c['D_top_tie_cases']+=bool(groups) and groups[min(groups)]>1
    seen=Counter()
    for name,view in views(records):
        c['D_views']+=1
        candidates=[z for z in view if z[2][1]]
        assert len({(strength(z),z[1]) for z in candidates})==len(hist)
        for arm,rule in [('keyed',lambda z:(strength(z),z[1])),
                         ('arrival',strength),('path',lambda z:(strength(z),z[0]))]:
            selected=[z[0][-1] for z in sorted(candidates,key=rule)]
            assert sorted(selected)==sorted(hist)
            if name=='initial' and arm=='keyed': assert selected==hist
            if name=='initial' and arm=='path':
                merge(c,'D_keyed_vs_path',delta(hist,selected))
            if name=='initial':
                if arm=='keyed': base={}
                base[arm]=selected
            else:
                d=delta(base[arm],selected)
                for k,v in d.items(): seen[arm+'_'+k]=max(seen[arm+'_'+k],v)
                seen[arm+'_at1_identity']=max(seen[arm+'_at1_identity'],
                    int([lib[i]['key'] for i in base[arm][:1]]!=[lib[i]['key'] for i in selected[:1]]))
    merge(c,'D',seen)
    return sha([hist,slots])
def one(i,p,q,f,ex,instruction,archive,meta):
    c=Counter(tasks=1)
    prim,n0=validate(p)
    c['primary']=len(prim); c['prior']=n0; c['all_cards']=len(p['library'])
    issue=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue']
    Q=set(terms(issue))
    visible={tuple(a['key']):body(a) for a in prim if safe(a['key'][0])}
    c['opaque']=len(prim)-len(visible)
    hv=lexical(prim,n0,visible,Q,c,'visible')
    src,reason=load_bodies(archive,meta,prim); c['case_'+reason]=1
    hw=None
    if src is not None:
        hw=lexical(prim,n0,src,Q,c,'whole')
        c['exact_historical_tasks']=int(c['history_vs_rebuilt_order']==0)
        c['exact_historical_defs']=len(prim)*c['exact_historical_tasks']
    lib=p['library']+ex
    ha=dq(q,f,lib,c)
    D=f['arms']['D']
    assert len({tuple(lib[j]['key']) for j in D['table']})==len(D['table'])==n0+6
    hd=table_hash(i,issue,lib,D['table'],instruction)
    assert hd==D['sha256']
    c['D_validated']=1; c['D_slots']=len(D['table']); c['D_estimate']=D['estimate']
    return dict(counts=dict(c),decision_hash=sha(['SV1',hv,hw,ha,hd]))
def main():
    assert __debug__
    warnings.simplefilter('ignore',SyntaxWarning)
    ap=argparse.ArgumentParser()
    for k in ('tree','cohort','snap','repo'): ap.add_argument(k,type=Path)
    ap.add_argument('--limit',type=int)
    a=ap.parse_args()
    rows=[]; totals=Counter()
    for args in prepare(a):
        row=one(*args); rows.append(row)
        totals.update(row['counts'])
    assert totals['tasks']==(a.limit or 177)
    print(json.dumps(dict(version=REV,scope=SCOPE,total=totals,
          rows=rows,row_hash=sha(rows)),sort_keys=True,separators=(',',':')))
if __name__=='__main__': main()

