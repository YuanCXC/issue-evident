"""220/221 independent frozen replays."""
import ast, gc, json, re, runpy, sqlite3, warnings, sys
from pathlib import Path
from collections import defaultdict, Counter
import psutil
d=runpy.run_path(str(Path(__file__).with_name('2026-12-08-s3-issue-fact-terminal.py')))
P,F,R,S,T=(d[k] for k in 'PFRST')
F.memguard.watch(1600)
warnings.filterwarnings('ignore',category=SyntaxWarning)
src=R.RUNS/'214-s3-issue-fact-priority/20261208-frozen-exchange'
rows,prev,records,interface,_,_=d['inputs'](src)
old=R.read_jsonl(src/'terminal/scored.jsonl')
meter=R.S171.Meter(R.SOURCES['tokenizer'],S.SYSTEM)
db=sqlite3.connect(S.P0.DB,uri=True)
db.execute('pragma query_only=on')
dirs=[R.RUNS/name/'20261213-corrected' for name in ('220-branch-exchange','221-definition-lines')]
relax='--stopwords' in sys.argv
if relax: dirs[1]=dirs[1].with_name('20261213-stopwords')
for folder in dirs: folder.mkdir(exist_ok=True,parents=True)
def words(s): return set(re.findall(r'[a-z_]\w{2,}',s.lower()))
def branches(issue,source):
    try: tree=ast.parse(source)
    except (SyntaxError,ValueError): return []
    flags=set(re.findall(r'--[\w-]+',issue))
    vals=defaultdict(set)
    for k,v in re.findall(r"""\b(\w+)\s*=(?!=)\s*('[^'\n]*'|"[^"\n]*"|True\b|False\b|None\b|-?\d+\b)""",issue):
        try: vals[k].add(repr(ast.literal_eval(v)))
        except (ValueError,SyntaxError): pass
    opts={}
    for c in ast.walk(tree):
        if not isinstance(c,ast.Call): continue
        args=[a.value for a in c.args if isinstance(a,ast.Constant) and isinstance(a.value,str) and a.value.startswith('--')]
        kw={a.arg:a.value.value for a in c.keywords if isinstance(a.value,ast.Constant)}
        if args and kw.get('action')=='store_true':
            opts[kw.get('dest',args[0][2:].replace('-','_'))]=set(args)
    functions={f.name:f for f in tree.body if isinstance(f,ast.FunctionDef)}
    def names(body):
        found=set()
        for stmt in body:
            for c in ast.walk(stmt):
                if isinstance(c,ast.Call):
                    if isinstance(c.func,ast.Name): found.add(c.func.id)
                    elif isinstance(c.func,ast.Attribute) and isinstance(c.func.value,ast.Name) and c.func.value.id=='self':
                        found.add(c.func.attr)
                    found.update(a.id for a in c.args if isinstance(a,ast.Name) and a.id in functions)
        return found
    def expand(body):
        a=names(body)
        return a.union(*(names(functions[k].body) for k in a if k in functions))
    def test(t):
        if isinstance(t,ast.Compare) and len(t.ops)==1 and isinstance(t.ops[0],(ast.Eq,ast.Is)) and isinstance(t.comparators[0],ast.Constant):
            k=ast.unparse(t.left).split('.')[-1]
            if len(vals[k])==1: return repr(t.comparators[0].value) in vals[k]
        if isinstance(t,ast.Attribute) and t.attr in opts and flags & opts[t.attr]: return True
    result=[]
    for f in ast.walk(tree):
        if not isinstance(f,ast.FunctionDef): continue
        for i,node in enumerate(f.body):
            if not isinstance(node,ast.If): continue
            ok=test(node.test)
            if ok is None: continue
            yes,no=node.body,node.orelse
            if not no and yes and isinstance(yes[-1],(ast.Return,ast.Raise)) and ok:
                no=[s for s in f.body[i+1:] if isinstance(s,ast.If)]
            if not ok: yes,no=no,yes
            a,b=expand(yes),expand(no)
            if a: result.append((node.lineno,a,b-a))
    return result

def replay(iid):
    r=rows[iid]; ref=r['arms']['D']; table=ref['table']
    case=P.source_case(iid,records)
    lib=case['library']; lib.extend(prev[iid]['extra'])
    prompt,_=T.render(iid,case,table,interface)
    assert R.digest(prompt)==ref['sha256'] and meter.prompt(prompt)==ref['estimate']
    issue=json.loads(prompt[len(interface['instruction']):])['issue']
    terms=words(issue)
    keys=[tuple(lib[i]['key']) for i in table]
    by=defaultdict(list)
    for j,c in enumerate(lib): by[tuple(c['key'])].append(j)
    facts=r['facts']
    def bare(k): return k[1].split('.')[-1]
    protected={k for k,j in zip(keys,table) if facts.get(str(j)) or re.search(r'(?<!\w)'+re.escape(bare(k))+r'(?!\w)',issue)}
    paths={k[0] for k in keys if k not in protected}
    code=R.S163.sources_for(db,case['snapshot_id'],sorted(paths)) if paths else {}
    routes={p:branches(issue,code[p]) for p in code} if re.search(r'--\w|\w\s*=(?!=)',issue) else {}
    opts=defaultdict(list)
    for k,jj in by.items():
        if k in keys or k[0] not in paths: continue
        for line,yes,no in routes.get(k[0],[]):
            if bare(k) in yes: opts[k].append((line,no))
    a=dict(iid=iid,keys=keys,positive=list(opts),moves={})
    def lexical(k):
        return len(terms&words(k[1]))*3+len(terms&words(lib[by[k][0]]['text']))
    for arm in ['lex','positive','joint']:
        candidates=[k for k in by if k not in keys and k[0] in paths] if arm=='lex' else list(opts)
        for k in sorted(candidates,key=lexical,reverse=True):
            if arm=='lex' and not lexical(k): break
            for pos in reversed(range(len(keys))):
                z=keys[pos]
                if z in protected or z[0]!=k[0]: continue
                lines=[n for n,no in opts.get(k,[]) if bare(z) in no]
                if arm=='joint' and not lines: continue
                for j in by[k]:
                    if not F.block_rows(lib[j]): continue
                    t=table.copy(); t[pos]=j
                    msg,_=T.render(iid,case,t,interface)
                    size=meter.prompt(msg)
                    if size<=ref['estimate']:
                        a['moves'][arm]=dict(added=k,removed=z,slot=pos,index=j,lines=lines,size=size)
                        break
                if arm in a['moves']: break
            if arm in a['moves']: break
    b=dict(iid=iid,moves={},visible=[])
    options=[]
    for pos,(k,j) in enumerate(zip(keys,table)):
        base=dict(F.block_rows(lib[j]))
        b['visible'].append([k,list(base)])
        more={n:s for idx in by[k] for n,s in F.block_rows(lib[idx]) if n not in base}
        for n,s in more.items():
            match=re.match(r'\s*(?:self\.|cls\.)?([a-zA-Z_]\w*)\s*=(?!=)',s)
            if match and match[1].lower() in terms:
                options.append(((-int('.'+match[1] in issue),-len(words(s)&terms)),pos,n,base,more))
    for _,pos,n,base,more in sorted(options,key=lambda a:a[:3]):
        j=table[pos]
        keep={v for f in facts.get(str(j),[]) for v in f['lines']}
        freq=Counter(w for s in base.values() for w in words(s)&terms)
        def trial(drop,num):
            m={**base,num:more[num]}
            for x in drop: del m[x]
            card=lib[j].copy()
            card['source_lines']=sorted(m)
            card['text']=card['text'].splitlines()[0]+'\n'+'\n'.join(f'{x}: {m[x]}' for x in sorted(m))
            lib.append(card)
            t=table.copy();t[pos]=len(lib)-1
            msg,_=T.render(iid,case,t,interface)
            lib.pop()
            return meter.prompt(msg)
        eligible=[x for x in sorted(base,reverse=True) if x not in keep and x!=min(base) and not re.match(r'\s*(def |class |@)',base[x])]
        comments=[x for x in eligible if base[x].strip().startswith('#')]
        for drop in [[x] for x in eligible]+[comments[:i] for i in range(2,len(comments)+1)]:
            needed=(set(freq)-set().union(*(words(s) for x,s in base.items() if x not in drop)))
            if relax: needed-=set('the and are but not for set this that with from have was into its any all can will may only'.split())
            if not needed<=words(more[n]): continue
            size=trial(drop,n)
            if size>ref['estimate']: continue
            cand=[]
            for num in more:
                if not needed<=words(more[num]): continue
                cost=trial(drop,num)
                if cost<=size: cand.append((size-cost,-len(words(more[num])&terms),num))
            delta,_,lex=min(cand)
            b['moves']=dict(key=keys[pos],drop=drop,definition=n,lex=lex,size=size,delta=delta)
            break
        if b['moves']:break
    return a,b

paths=[p/'rows.jsonl' for p in dirs]
saved=[R.read_jsonl(p) if p.exists() else {} for p in paths]
for n,iid in enumerate(sorted(rows)):
    if all(iid in x for x in saved):continue
    for p,x,y in zip(paths,saved,replay(iid)):
        if iid not in x:S.append(p,y)
    if n%20==0:
        gc.collect()
        print(n,psutil.Process().memory_info().rss//2**20,len(S.P0.Pool._cache),flush=True)
db.close()
for folder,p in zip(dirs,paths):
    R.freeze_json(folder/'freeze.json',dict(rows=P.file_hash(p)))
truth=R.read_jsonl(R.SOURCES['gold'])
A,B=[R.read_jsonl(p) for p in paths]
assert len(A)==len(B)==299
ca,cb=Counter(),Counter()
details=[[],[]]
repos=defaultdict(set)
for iid,r in A.items():
    g=set(map(tuple,truth[iid]['targets']))
    o=set(map(tuple,old[iid]['selected']))&g
    u=set(map(tuple,r['keys']))&g
    ca.update(gold=len(g),covered=len(u),hits=len(o),positive_tasks=bool(r['positive']))
    for arm,m in r['moves'].items():
        add=tuple(m['added']) in g
        loss=tuple(m['removed']) in g
        ca[arm]+=1; ca[arm+'_gain']+=add;ca[arm+'_loss']+=loss
        if add or loss: details[0].append([iid,arm,add,loss])
    lines=defaultdict(set)
    for f in truth[iid]['files']:
        for e in f.get('edits',[]):
            if e.get('side')=='old' and e.get('target'):lines[tuple(e['target'])].add(e['line'])
    b=B[iid]
    for key,ns in b['visible']:
        k=tuple(key)
        if k in u-o:
            cb['miss']+=1
            cb['seen' if lines[k]&set(ns) else 'hidden' if lines[k] else 'none']+=1
    m=b['moves']
    if not m:continue
    k=tuple(m['key'])
    cb.update(changed=1,different=m['lex']!=m['definition'],loss=k in o and bool(set(m['drop']) & lines[k]))
    for arm in ('lex','definition'):
        gain=k in u-o and m[arm] in lines[k]
        cb[arm]+=gain
        if gain:repos[arm].add(truth[iid]['repo'])
        if gain or (k in o and set(m['drop']) & lines[k]):details[1].append([iid,arm,gain,k])
assert (ca['covered'],ca['hits'],ca['gold'])==(236,208,321)
cb['repos']=len(repos['definition'])
for folder,c,items in zip(dirs,[ca,cb],details):
    print(c,items[:12])
    R.freeze_json(folder/'summary.json',dict(counts=dict(c),details=items))
