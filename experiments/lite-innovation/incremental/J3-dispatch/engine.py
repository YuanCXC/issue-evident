"""J3: static index entries, declaration-block certificates, and ordinary cache controls."""
import ast
from collections import Counter
from functools import lru_cache
from hashlib import sha256
import json
import re
from time import process_time_ns as cpu
from reference import digest,pack,SPLIT

ARMS=('rebuild','sha_lru','body','surface','drift','blocks','switch','any','gated_ast','lazy')
SCHEDULE=('lazy','gated_ast')
ADAPTIVE=(*SCHEDULE,'any')
TILES=('blocks',*ADAPTIVE)
LOCAL=(*TILES,'drift','switch')
MEMO=('body','surface')
TOKEN=re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
CAMEL=re.compile(r'([a-z0-9])([A-Z])')
FUNCTION=(ast.FunctionDef,ast.AsyncFunctionDef)
START=('def ','def\t','class ','class\t','async def ','async def\t')
DECL=FUNCTION+(ast.ClassDef,)

def units(raw):
    x=raw.lower()
    return (x,*(w for w in CAMEL.sub(r'\1_\2',raw).lower().split('_') if len(w)>1 and w!=x))

split=lru_cache(maxsize=8192)(units)
def terms(text,lru):
    decompose=split if lru else units
    for x in TOKEN.findall(text):
        if 2<=len(x)<=90:
            yield from decompose(x)

def signature(a):
    args=(*a.posonlyargs,*a.args)
    trim=int(bool(args) and args[0].arg in ('self','cls'))
    return ([x.arg for x in args[trim:]],max(0,len(a.posonlyargs)-trim),
            max(0,len(args)-len(a.defaults)-trim),sorted({x.arg for x in a.kwonlyargs}),
            sorted({x.arg for x,d in zip(a.kwonlyargs,a.kw_defaults) if d is None}),
            a.vararg is not None,a.kwarg is not None)

def declarations(n,scope=()):
    after=scope
    if isinstance(n,FUNCTION):
        yield scope,n
    if isinstance(n,DECL):
        after=(*scope,n.name)
    for field in n._fields:
        if field in ('body','orelse','handlers','finalbody','cases'):
            for sub in getattr(n,field):
                yield from declarations(sub,after)

def render(nums, lines):
    return '\n'.join(f'{j}: {lines[j-1]}' for j in nums)

def certifiable(node,physical):
    if not isinstance(node,DECL) or node.decorator_list or node.col_offset!=0:
        return False
    return (physical[node.lineno-1].startswith(START)
            and not physical[node.end_lineno-1].rstrip('\n').endswith('\\')
            and (node.lineno==1 or not physical[node.lineno-2].rstrip('\n').endswith('\\')))

def candidates(physical,aux,weigh):
    # Exact byte anchor + entire declaration verification; no token-based equality.
    heads={}
    for item in json.loads(aux):
        h=item[0]
        heads[h]=None if h in heads else item
    found={}
    saved=0
    at=1
    for line,raw in enumerate(physical,1):
        if line<at or not raw.startswith(START):
            continue
        if line>1 and physical[line-2].rstrip('\n').endswith('\\'):
            continue
        item=heads.get(digest(raw.encode()))
        if not item:
            continue
        h,checksum,oldline,count,i,n=item
        if line+count-1>len(physical):
            continue
        cell=''.join(physical[line-1:line-1+count]).encode()
        if checksum==digest(cell):
            found[line]=item
            if weigh:
                # Skeleton has five bytes for "pass" plus LF, one LF for each later line.
                saved+=len(cell)-(count+4)
            at=line+count
    return found,saved

def skeleton(physical,found):
    clean=list(physical)
    for line,item in found.items():
        n=item[3]
        clean[line-1:line-1+n]=['pass\n']+['\n']*(n-1)
    return ''.join(clean)

def inspect_tree(text,m,t):
    m['ast_calls']+=1
    m['ast_bytes']+=len(text.encode())
    z=cpu()
    try:
        return ast.parse(text)
    except (SyntaxError,ValueError,RecursionError):
        return None
    finally:
        t['parse']+=cpu()-z

def checked(tree,found,physical,surrogate):
    if tree is None:
        return False
    active={n.lineno:n for n in tree.body if n.lineno in found and n.col_offset==0}
    for line,entry in found.items():
        n=active.get(line)
        if surrogate:
            if not isinstance(n,ast.Pass) or n.end_lineno!=line or n.end_col_offset!=4:
                return False
        elif not n or not certifiable(n,physical) or n.end_lineno!=line+entry[3]-1:
            return False
    return True

class Index:
    """state[h] = (raw packed file payload, functions, failures, duplicates, auxiliary bytes)."""
    def __init__(self,arm,state,locations,m,t):
        self.arm,self.state,self.locations,self.m,self.t=arm,state,locations,m,t
        self.memo={}
        self.decoded={}
        self.use_lru=arm!='sha'
        if arm in MEMO:
            # Each content-key digest identifies one entry in an already stored ordered map.
            # This includes prior versions retained under exactly the same byte cap.
            for h,item in state.items():
                aux=item[4]
                assert len(aux)==item[1]*32
                for j in range(item[1]):
                    self.memo[aux[32*j:32*j+32]]=(h,j)
            m['initial_function_keys']=len(self.memo)

    def materialize(self,h):
        if h not in self.decoded:
            start=cpu()
            data=self.state[h][0]
            rows=json.loads(data)[2]
            self.decoded[h]=(rows,list(rows.items()))
            self.m['old_payload_decode_bytes']+=len(data)
            self.t['old_decode']+=cpu()-start
        return self.decoded[h]

    def compute(self,path,b):
        arm,m,t=self.arm,self.m,self.t
        prior_key=self.locations.get(path)
        local=self.state.get(prior_key) if arm in LOCAL else None
        # The cold path is exactly drift. We never consult a future version.
        if arm=='switch':
            arm='blocks' if self.state else 'drift'
        elif arm in ADAPTIVE and local is None:
            arm='drift'
        s=b.decode('utf8','replace')
        if 'def ' not in s and 'def\t' not in s:
            return b'[0,0,{}]',0,0,0,b''
        m['ast_eligible_files']+=1
        m['eligible_source_bytes']+=len(b)
        alternate=any(x in s for x in SPLIT)
        physical=s.splitlines(keepends=True) if arm=='body' or arm in TILES else None
        trusted=arm in TILES and '\r' not in s and not alternate and b==s.encode()
        found={}
        if trusted and local and local[4]:
            assert local[2]==local[3]==0
            found,saved=candidates(physical,local[4],arm in SCHEDULE)
            if found and arm in ADAPTIVE:
                m['matched_files']+=1
                if arm in SCHEDULE:
                    m['decision_source_bytes']+=len(b)
                    m['candidate_saved_bytes']+=saved
                    if saved<=len(b)-saved:
                        m['decline_files']+=1
                        m['declined_saved_bytes']+=saved
                        found={}
                if found:
                    m['accept_files']+=1
        surrogate=arm in ('blocks','lazy','any') and bool(found)
        tree=inspect_tree(skeleton(physical,found) if surrogate else s,m,t)
        if found and not checked(tree,found,physical,surrogate):
            m['boundary_fallback']+=1
            if surrogate:
                tree=inspect_tree(s,m,t)
            found={}
        if tree is None or alternate:
            return b'[1,0,{}]',0,1,0,b''
        assert found or not surrogate or m['boundary_fallback']>0
        lines=s.splitlines()
        drift={}
        history=[]
        if (arm=='drift' or arm in ADAPTIVE) and local:
            drift=self.materialize(prior_key)[0]
        if found:
            history=self.materialize(prior_key)[1]
        result={}
        keys={}
        certs=[]
        duplicates=0
        for node in tree.body:
            before=len(result)
            old=found.get(node.lineno)
            if old:
                headhash,blockhash,oldline,span,ix,n=old
                shift=node.lineno-oldline
                moved=history[ix:ix+n]
                assert n>0 and len(moved)==n
                m['confirmed_blocks']+=1
                m['block_function_uses']+=n
                if shift:
                    m['relocated_rows']+=n
                for name,r in moved:
                    assert oldline<=r[0]<=r[8]<oldline+span
                    if name in result:
                        duplicates+=1
                        result[name]=None
                    elif shift:
                        nums=[j+shift for j in r[2]]
                        result[name]=[r[0]+shift,r[1]+shift,nums,render(nums,lines),*r[4:8],r[8]+shift]
                    else:
                        result[name]=r
                certs.append([headhash,blockhash,node.lineno,span,before,n])
                continue
            for scope,fn in declarations(node):
                name='.'.join((*scope,fn.name))
                if name in result:
                    duplicates+=1
                    result[name]=None
                    continue
                lo=fn.lineno
                end=fn.end_lineno
                hi=min(lo+7,end)
                nums=[n for n in range(lo,hi+1) if lines[n-1].strip()]
                snippet=render(nums,lines)
                reuse=None
                if arm in MEMO:
                    payload=(''.join(physical[lo-1:end]) if arm=='body'
                             else '\n'.join(lines[n-1] for n in nums))
                    key=sha256((name+'\0'+payload).encode()).digest()
                    keys[name]=key
                    match=self.memo.get(key)
                    if match is not None:
                        h,j=match
                        if h is None:
                            reuse=j
                            m['same_snapshot_function_hits']+=1
                        else:
                            original,reuse=self.materialize(h)[1][j]
                            assert original==name
                            m['historic_function_hits']+=1
                            if self.locations.get(path)!=h:
                                m['not_prior_same_file']+=1
                elif arm=='drift' or arm in ADAPTIVE:
                    oldrow=drift.get(name)
                    if oldrow:
                        chunks=oldrow[3].split('\n')
                        if len(chunks)==len(nums) and all(
                              l.partition(': ')[2]==lines[n-1] for l,n in zip(chunks,nums)):
                            reuse=oldrow
                            m['historic_function_hits']+=1
                if reuse is not None and arm=='body':
                    who,sig=reuse[4:6]
                else:
                    who=scope[-1] if fn.name=='__init__' and scope else fn.name
                    sig=signature(fn.args)
                if reuse is not None:
                    tf,length=reuse[6:8]
                else:
                    tf=Counter(terms(name+' '+name+' '+snippet,self.use_lru))
                    length=max(1,sum(tf.values()))
                    m['tf_built']+=1
                result[name]=[lo,hi,nums,snippet,who,sig,tf,length,end]
                if arm in MEMO:
                    self.memo[key]=(None,result[name])
            if trusted and not duplicates and len(result)>before and certifiable(node,physical):
                i=node.lineno-1
                cell=''.join(physical[i:node.end_lineno])
                certs.append([digest(physical[i].encode()),digest(cell.encode()),
                              i+1,node.end_lineno-i,before,len(result)-before])
        if duplicates:
            result={k:v for k,v in result.items() if v is not None}
        aux=b''
        if arm in MEMO:
            aux=b''.join(keys[k] for k in result)
        elif trusted and not duplicates and certs:
            aux=pack(certs)
            m['certified_out']+=len(certs)
        return pack([0,duplicates,result]),len(result),0,duplicates,aux

