"""J1 experiment arms. No network, upstream imports, evaluation labels or target execution."""
from collections import Counter
import ast
import hashlib
import io
import json
import re
from time import process_time_ns as cpu, perf_counter_ns as wall
from reference import CAP, SPLIT, digest, pack, sources

ARMS = ('rebuild','path','sha','fixed','drift')
TOKEN = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
CAMEL = re.compile(r'([a-z0-9])([A-Z])')
FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)

def words(s):
    for x in TOKEN.findall(s):
        if 1 < len(x) <= 90:
            y=x.lower()
            yield y
            for part in CAMEL.sub(r'\1_\2',x).lower().split('_'):
                if len(part)>1 and part != y:
                    yield part

def signature(a):
    args = (*a.posonlyargs,*a.args)
    trim = int(bool(args) and args[0].arg in ('self','cls'))
    return ([x.arg for x in args[trim:]],max(0,len(a.posonlyargs)-trim),
            max(0,len(args)-len(a.defaults)-trim),sorted({x.arg for x in a.kwonlyargs}),
            sorted({x.arg for x,d in zip(a.kwonlyargs,a.kw_defaults) if d is None}),
            a.vararg is not None,a.kwarg is not None)

def declarations(stmts, scope=()):
    # No Python function or class declaration occurs inside an expression.
    # Visiting the statement lists in the source AST's field order also covers nested scopes.
    for n in stmts:
        where=scope
        if isinstance(n,FUNCTION):
            yield scope,n
            where=(*scope,n.name)
        elif isinstance(n,ast.ClassDef):
            where=(*scope,n.name)
        for field in n._fields:
            if field in ('body','orelse','handlers','finalbody','cases'):
                sub=getattr(n,field)
                if sub:
                    yield from declarations(sub,where)

def compute(b, old, arm, m, timers):
    text=b.decode('utf8','replace')
    if 'def ' not in text and 'def\t' not in text:
        return b'[0,0,{}]',0,0,0
    t=cpu()
    m['ast_files']+=1
    m['ast_bytes']+=len(b)
    try:
        tree=ast.parse(text)
    except (SyntaxError,ValueError,RecursionError):
        return b'[1,0,{}]',0,1,0
    finally:
        timers['ast']+=cpu()-t
    if any(sym in text for sym in SPLIT):
        return b'[1,0,{}]',0,1,0
    prior={}
    if old is not None and arm in ('fixed','drift'):
        t=cpu()
        prior=json.loads(old)[2]
        timers['old_decode']+=cpu()-t
        m['old_decode_bytes']+=len(old)
    lines=text.splitlines()
    rows={}
    duplicates=0
    for scope, fn in declarations(tree.body):
        name='.'.join((*scope,fn.name))
        if name in rows:
            rows[name]=None
            duplicates+=1
            continue
        lo=fn.lineno
        end=fn.end_lineno
        hi=min(lo+7,end)
        nums=[n for n in range(lo,hi+1) if lines[n-1].strip()]
        snippet='\n'.join(f'{n}: {lines[n-1]}' for n in nums)
        who=scope[-1] if fn.name=='__init__' and scope else fn.name
        matched=False
        before=prior.get(name)
        if before is not None:
            m['same_name']+=1
            if snippet==before[3]:
                matched=True
                m['same_display']+=1
            elif arm=='drift':
                # Compare the actual displayed text, not line numbers. No strips, token rewrites,
                # whitespace collapsing or case folding here. TF alone is position invariant.
                previous=before[3].split('\n')
                if len(nums)==len(previous) and all(
                    p.partition(': ')[2]==lines[n-1] for p,n in zip(previous,nums)):
                    matched=True
                    m['shifted_display']+=1
        if matched:
            tf,length=before[6],before[7]
            m['tf_reused']+=1
            m['tf_chars_skipped']+=len(snippet)+2*(len(name)+1)
        else:
            tf=Counter(words(name+' '+name+' '+snippet))
            length=max(1,sum(tf.values()))
            m['tf_built']+=1
        rows[name]=(lo,hi,nums,snippet,who,signature(fn.args),tf,length,end)
    if duplicates:
        rows={k:v for k,v in rows.items() if v is not None}
    return pack([0,duplicates,rows]),len(rows),0,duplicates

def step(a, row, arm, old):
    # One call returns both the measurable result and the sole admissible state for the next call.
    begin, start = wall(),cpu()
    m=Counter()
    timers=Counter()
    t=cpu()
    raw=(a/(row['iid']+'.tgz')).read_bytes()
    timers['read']=cpu()-t
    m['archive_bytes']=len(raw)
    t=cpu()
    assert digest(raw)==row['sha']
    timers['archive_hash']=cpu()-t
    t=cpu()
    members,m['source_bytes']=sources(raw,row)
    del raw
    timers['unpack']=cpu()-t
    t=cpu()
    files=[(p,b,hashlib.sha256(b).hexdigest()) for p,b in members]
    timers['source_hash']=cpu()-t
    del members
    m['files']=len(files)
    older,locations=old
    cache,lookup={},{}
    t=cpu()
    stream=io.BytesIO()
    stream.write(pack([row['repo'],row['commit'],row['snapshot']])+b'\n')
    for p,b,h in files:
        prev=locations.get(p)
        saved=None
        if arm!='rebuild':
            saved=older.get(h) if arm!='path' or prev==h else None
            if prev is not None and h!=prev:
                m['changed_path']+=1
        if saved is not None:
            m['file_hits']+=1
            m['file_hit_bytes']+=len(b)
            if prev!=h:
                m['cross_path_hits']+=1
            m['file_functions']+=saved[1]
        else:
            block=older[prev][0] if prev is not None and arm in ('fixed','drift') else None
            saved=compute(b,block,arm,m,timers)
        data,n,error,dups=saved
        m['functions']+=n
        m['failures']+=error
        m['duplicate_names']+=dups
        stream.write(b'['+pack(p)+b',"'+h.encode()+b'",')
        stream.write(data)
        stream.write(b']\n')
        if arm!='rebuild':
            cache[h]=saved
            lookup[p]=h
    result=stream.getvalue()
    m['serialized_bytes']=len(result)
    if m['serialized_bytes']>CAP:
        cache,lookup={},{}
        m['discard_oversize']=1
    m['cached_payload_bytes']=sum(len(x[0]) for x in cache.values())
    m['cached_sha_slots']=len(cache)
    m['cached_path_slots']=len(lookup)
    timers['build_other']=cpu()-t-timers['ast']-timers['old_decode']
    t=cpu()
    out=digest(result)
    timers['output_hash']=cpu()-t
    # Drop previous state before stopping the timer, including any refcounts the caller holds.
    older.clear()
    locations.clear()
    del files,stream
    cpu_ns,wall_ns=cpu()-start,wall()-begin
    timers['other']=cpu_ns-sum(timers.values())
    assert min(timers.values())>=0
    return result,(cache,lookup),dict(sha=out,counts=dict(m),cpu_ns=cpu_ns,wall_ns=wall_ns,timers=dict(timers))

