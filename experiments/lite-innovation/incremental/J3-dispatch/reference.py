"""J3. Trusted input selector + plain independent reference; no target imports."""
import ast
from collections import Counter, defaultdict
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import tarfile
import warnings

warnings.simplefilter('ignore', SyntaxWarning)
warnings.simplefilter('ignore', DeprecationWarning)
COMMIT = 'e136f62d289b4b92af3a233667f77d8f6e83e987'
MANIFEST = '60a7a6693b7022b498ad456baf3b35bab04ea7d51c326a833ba357809c3027bb'
REJECT = re.compile(r'(?i)(?:^|/)(?:security|auth|csrf|secrets|credentials|advisories|test(?:s|ing)?|examples?|vendor|third_party|external|build|_build|locale|locales|_static|_templates|news|docs?|benchmarks?)(?:/|[.\-_]|$)')
MIGRATION = re.compile(r'(?i)(?:^|/)migrations/[0-9]')
SPLIT = ("\v","\f","\x1c","\x1d","\x1e","\x85","\u2028","\u2029")
CAP = 64 << 20
def safe(p):
    return (p.endswith('.py') and not REJECT.search(p)
            and not p.rsplit('/',1)[-1].startswith(('test_', 'conftest'))
            and not p.endswith('_test.py') and not MIGRATION.search(p))

def digest(data):
    return sha256(data).hexdigest()

def pack(x):
    return json.dumps(x, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode()

def select(r, a, d):
    """Only project metadata; the projected digest pins all 263 rows."""
    assert json.loads((r/'lineage.json').read_bytes())['commit'] == COMMIT
    def read(p):
        with p.open() as f:
            for line in f:
                yield json.loads(line)
    ids = {x['iid'] for x in read(r/'cross.jl')}
    cases = {x['iid']:(x['repo'],x['commit'],x['snapshot_id']) for x in read(a/'cases.jl')}
    hashes = {x['iid']:x['sha256'] for p in sorted(d.glob('doc-*.jl')) for x in read(p)}
    parts = {x['iid']:x['split'] for x in read(r/'pool.jl') if not x['skip'] and x['iid'] in ids}
    assert len(ids) == 263 and set(cases) == set(hashes) == set(parts) == ids
    assert Counter(parts.values()) == {'discovery':177, 'audit':86}
    rows=[(i,*cases[i],parts[i],hashes[i]) for i in sorted(ids)]
    assert digest(pack(rows)) == MANIFEST
    groups = defaultdict(dict)
    for i, repo, commit, sid, split, h in rows:
        if split != 'discovery':
            continue
        assert re.fullmatch(r'[A-Za-z0-9_.-]+', i) and re.fullmatch('[0-9a-f]{40}',commit)
        # Only header for chronology. All selected bytes re-read, hashed and checked in each timed arm.
        with tarfile.open(a/(i+'.tgz'), 'r:gz') as tar:
            root = tar.next()
            assert root.name.endswith('-'+commit) and tar.pax_headers.get('comment') == commit
            date = int(root.mtime)
        rec = dict(iid=i, repo=repo, commit=commit, snapshot=sid, date=date, sha=h)
        old = groups[repo].get(date)
        if old is None or (commit, i) < (old['commit'],old['iid']):
            groups[repo][date]=rec
    first = [[g[t] for t in sorted(g)[:3]] for _,g in sorted(groups.items()) if len(g)>=3]
    assert digest(pack(first))=='2a9f04409ef3df7907fece307525a7159eeeeb785119b2528c3531e5f3335f05'
    old = {x['commit'] for z in first for x in z}
    pilots=[]
    for repo,g in sorted(groups.items()):
        used=set(old)
        choices=[]
        for date,rec in sorted(g.items()):
            if rec['commit'] in used: continue
            used.add(rec['commit'])
            choices.append(rec)
        if len(choices)>=2: pilots.append(choices[:3])
    assert not any(x['commit'] in old for z in pilots for x in z)
    assert all(len({x['commit'] for x in group}) == len(group) for group in pilots)
    assert digest(pack(pilots))=='0351642702d6476c46c7d068f1474391e282293c9f9f00bba1e650bffa8c1d1f'
    old.update(x['commit'] for z in pilots for x in z)
    assert len(old)==51
    next_series=[]
    for repo,g in sorted(groups.items()):
        seen=set(old)
        work=[]
        for date,rec in sorted(g.items()):
            if rec['commit'] not in seen:
                seen.add(rec['commit'])
                work.append(rec)
        if len(work)>=3:
            next_series.append(work[:7])
    assert len(next_series)==6 and sum(map(len,next_series))==35
    assert len({x['commit'] for z in next_series for x in z}-old)==35
    return next_series

def sources(raw, row):
    size = 0
    result=[]
    seen=set()
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:gz') as tar:
        assert tar.pax_headers.get('comment') == row['commit']
        for j,member in enumerate(tar):
            root,_,p=member.name.partition('/')
            assert root.endswith('-'+row['commit']) and not p.startswith('/') and '..' not in p.split('/')
            if not j:
                assert int(member.mtime)==row['date']
            if not member.isfile() or not safe(p) or member.size>3000000:
                continue
            assert p not in seen and member.size >= 0
            seen.add(p)
            size += member.size
            assert size <= 180000000
            data = tar.extractfile(member).read()
            assert len(data) == member.size
            result.append((p, data))
    return result, size

def ref_words(s):
    for token in re.findall('[A-Za-z_][A-Za-z0-9_]*',s):
        if 2 <= len(token) <= 90:
            yield token.lower()
            for word in re.sub(r'([a-z0-9])([A-Z])',r'\1_\2',token).lower().split('_'):
                if len(word)>1 and word != token.lower():
                    yield word

def ref_sig(fn):
    a=fn.args
    pos=[v.arg for v in (a.posonlyargs + a.args)]
    po=len(a.posonlyargs)
    need=len(pos)-len(a.defaults)
    if pos and pos[0] in ('self','cls'):
        pos=pos[1:]
        po=max(0,po-1)
        need=max(0,need-1)
    return (pos,po,need,sorted(set(v.arg for v in a.kwonlyargs)),
            sorted(set(v.arg for v,d in zip(a.kwonlyargs,a.kw_defaults) if d is None)),
            bool(a.vararg),bool(a.kwarg))

def reference(b):
    """Literal plain recursive definition order and duplicate policy of the frozen I1 index."""
    s=b.decode('utf8','replace')
    if 'def ' not in s and 'def\t' not in s:
        return [0,0,{}]
    try:
        root=ast.parse(s)
    except (SyntaxError,ValueError,RecursionError):
        return [1,0,{}]
    if any(t in s for t in SPLIT):
        return [1,0,{}]
    lines=s.splitlines()
    records={}
    duplicate=0
    def walk(node,qual):
        nonlocal duplicate
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
            if not isinstance(node,ast.ClassDef):
                name='.'.join((*qual,node.name))
                if name in records:
                    records[name]=None
                    duplicate+=1
                else:
                    lo=node.lineno
                    hi=min(lo+7,node.end_lineno)
                    nums=[n for n in range(lo,hi+1) if lines[n-1].strip()]
                    snippet='\n'.join(f'{n}: {lines[n-1]}' for n in nums)
                    who=qual[-1] if qual and node.name=='__init__' else node.name
                    tf=Counter(ref_words(name+' '+name+' '+snippet))
                    records[name]=(lo,hi,nums,snippet,who,ref_sig(node),tf,max(1,sum(tf.values())),node.end_lineno)
            qual=(*qual,node.name)
        for child in ast.iter_child_nodes(node):
            walk(child,qual)
    walk(root,())
    return [0,duplicate,{k:v for k,v in records.items() if v is not None}]

def oracle(a, row):
    raw=(a/(row['iid']+'.tgz')).read_bytes()
    assert digest(raw)==row['sha']
    members,_=sources(raw,row)
    out=io.BytesIO()
    out.write(pack([row['repo'],row['commit'],row['snapshot']])+b'\n')
    for p,b in members:
        out.write(pack([p,digest(b),reference(b)])+b'\n')
    return out.getvalue()

