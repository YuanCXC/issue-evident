"""SV4: unlabelled exact coverage within an actual fixed integer vote tie.
Use procedural data only; AST parsing is static. No target repository imports.
"""
import sys,re,ast
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from boundary import *
TEST=('full','endpoints','greedy','same_card','per_card','vote','exclusive','checked','lexical','bm25','rrf')
def symbol(expr):
    suffix=[]
    while isinstance(expr,ast.Attribute):
        suffix.append(expr.attr); expr=expr.value
    if isinstance(expr,ast.Name): return '.'.join([expr.id,*reversed(suffix)])
    return None
def obligations(issue):
    # Obligations are anchored to individual source-like lines, not guessed from prose.
    events={}
    for ln,line in enumerate(issue.splitlines(),1):
        z=line.strip()
        if '(' not in z or ')' not in z or len(z)>8192: continue
        z=re.sub(r'^(?:>>>|\.\.\.)\s*','',z)
        chunks=[z,*re.findall(r'(?<!\x60)\x60([^\x60]+)\x60(?!\x60)',z)]
        for chunk in chunks:
            try: tree=ast.parse(chunk.strip())
            except (ValueError,RecursionError,SyntaxError): continue
            for call in ast.walk(tree):
                if not isinstance(call,ast.Call): continue
                name=symbol(call.func)
                if not name or any(isinstance(x,ast.Starred) for x in call.args) or any(x.arg is None for x in call.keywords):continue
                direct=list(enumerate(call.args))+[(k.arg,k.value) for k in call.keywords]
                for role,x in direct:
                    if isinstance(x,ast.Constant) and type(x.value) is str and 0<len(x.value)<=200:
                        events.setdefault((('symbol',name),('literal',x.value)),(ln,role))
    return events
def choose_exact(parts,start,need,edges,mode):
    # Keep the earliest positions per exact union and seat count. For same_card,
    # record separately the completed obligations that have a one-card witness.
    def singles(mask):
        return sum(1<<i for i,b in enumerate(edges) if mask&b==b)
    inside=mode=='same_card'
    states=[{} for _ in range(need+1)]
    states[0][(start,0)]=()
    for j,m in enumerate(parts):
        for k in range(min(j,need-1),-1,-1):
            for (seen,present),seq in states[k].items():
                z=(seen|m,present|singles(m) if inside else 0)
                t=seq+(j,)
                older=states[k+1].get(z)
                if older is None or t<older:states[k+1][z]=t
    def cost(z):
        mask,present=z
        if mode=='full':count=singles(mask).bit_count()
        elif mode=='endpoints':count=0
        elif mode=='same_card':count=present.bit_count()
        else:raise ValueError
        return -count,-mask.bit_count(),states[need][z]
    return states[need][min(states[need],key=cost)]
def greedy(parts,start,need,edges):
    chosen=[];bits=start
    for _ in range(need):
        def score(j):
            s=bits|parts[j]
            return -sum(s&b==b for b in edges),-s.bit_count(),j
        j=min((j for j in range(len(parts)) if j not in chosen),key=score)
        chosen.append(j);bits|=parts[j]
    return tuple(sorted(chosen))
def unit_checks():
    sample=">>> f(x='a')\n\na.b('u', value='v')\nf(x='a')\nf('ignored', *xs)\nf(x)\n"
    assert obligations(sample)=={(('symbol','f'),('literal','a')):(1,'x'),
        (('symbol','a.b'),('literal','u')):(3,0),(('symbol','a.b'),('literal','v')):(3,'value')}
    # Endpoint order picks an unpaired pair at 0,1; complete alternatives include 0,2.
    p=[1,4,2,8];e=[3,12]
    assert choose_exact(p,0,2,e,'endpoints')==(0,1)
    assert choose_exact(p,0,2,e,'full')==(0,2)
    assert choose_exact(p,0,2,e,'same_card')==(0,1)
    assert greedy(p,0,2,e)==(0,2)
    assert choose_exact([4,2,8],1,1,e,'full')==(1,)
    assert choose_exact([1,2,3],0,1,[3],'same_card')==(2,)
def one4(i,p,q,f,ex,ins,archive,meta,search,observations):
    c=Counter(tasks=1); proof=None
    issue=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue']
    events=obligations(issue)
    c['operations']=len(events);c['issue_has_operation']=int(bool(events))
    lib=p['library']+ex;D=f['arms']['D'];table=D['table'];c['cards']=len(table)
    key={j:tuple(lib[j]['key']) for j in range(len(lib))}
    assert len(table) in (25,26) and len({key[j] for j in table})==len(table)
    assert table_hash(i,issue,lib,table,ins)==D['sha256']
    assert set(table)<=set(q['reference']+q['with_evidence'])
    scoped,global_=search;assert len(scoped)==len(global_)==3
    score=Counter();rrf=defaultdict(Fraction)
    for z in (*scoped,*global_):
        seen=set()
        for rank,k in enumerate(z[:20],1):
            if key[k] in seen:continue
            seen.add(key[k]);score[key[k]]+=1;rrf[key[k]]+=Fraction(1,60+rank)
    vote={j:score[key[j]] for j in table}
    base=sorted(table,key=lambda j:-vote[j])[:10]; threshold=vote[base[-1]]
    locked=[j for j in table if vote[j]>threshold]
    group=[j for j in table if vote[j]==threshold]
    n=10-len(locked); assert 0<n<=len(group)
    assert set(locked+group[:n])==set(base)
    out={arm:tuple(range(n)) for arm in TEST}
    if len(group)>n and threshold>0:
        c['straddle_positive']=1
        if any(not safe(key[j][0]) for j in group+locked):c['abstained']=1
        else:
            c['tested']=1;c['test_operations']=len(events);c['test_has_operation']=int(bool(events))
            checked={};endlines=[]
            for j in table:
                data=observations.get(str(j),[])
                assert all(set(x['lines'])<=set(lib[j]['source_lines']) for x in data)
                checked[j]={tuple(x['fact']) for x in data if x['lines']}
                endlines.extend((j,x['fact'],x['lines']) for x in data if x['lines'])
            high=set().union(*(checked[j] for j in locked))
            available=set().union(high,*(checked[j] for j in group))
            anycard=set().union(*checked.values())
            viable=[];totals=Counter()
            for e in events:
                req=set(e)
                totals['both_in_D']+=req<=anycard
                totals['symbol_at_boundary_or_above']+=e[0] in available
                totals['literal_at_boundary_or_above']+=e[1] in available
                if not req<=available:continue
                totals['both_boundary_or_above']+=1
                if req<=high:
                    totals['fixed_completed']+=1;continue
                single=any(req<=checked[j] for j in group)
                one=any(req<=high|checked[j] for j in group)
                if n==1 and not one:
                    totals['insufficient_slots']+=1;continue
                viable.append(e)
                totals['feasible']+=1
                totals['requires_joint']+=not single
                totals['requires_two_boundary']+=not one
            for k,v in totals.items():
                c[k]+=int(v);c['case_'+k]+=int(v>0)
            if viable:
                c['active']=1
                relevant=sorted(set().union(*map(set,viable)))
                index={v:1<<j for j,v in enumerate(relevant)}
                def bits(s):return sum(index.get(v,0) for v in s)
                start=bits(high)
                edges=[bits(e) for e in viable]
                parts=[bits(checked[j]) for j in group]
                out['full']=choose_exact(parts,start,n,edges,'full')
                out['endpoints']=choose_exact(parts,start,n,edges,'endpoints')
                out['greedy']=greedy(parts,start,n,edges)
                out['same_card']=choose_exact(parts,start,n,edges,'same_card')
                exc,_=exclusive(checked,locked,group)
                Q=set(terms(issue))
                bm=scores([(key[j],n0,body(lib[j])) for n0,j in enumerate(table)],Q)
                criteria={'per_card':lambda j:bits(checked[j]).bit_count(),
                       'exclusive':lambda j:len(exc[j]),'checked':lambda j:len(checked[j]),
                       'lexical':lambda j:len(Q&set(terms(key[j][1]+'\n'+body(lib[j])))),
                       'bm25':lambda j:bm[key[j]],'rrf':lambda j:rrf[key[j]]}
                for arm,func in criteria.items():
                    out[arm]=tuple(sorted(sorted(range(len(group)),key=lambda j:-func(group[j]))[:n]))
                def value(which):
                    b=start
                    for j in which:b|=parts[j]
                    return sum(b&e==e for e in edges)
                for arm,chosen in out.items():
                    v=value(chosen)
                    c['completed_'+arm]=v
                    c['superior_'+arm]=int(value(out['full'])>v)
                    assert v<=value(out['full'])
                proof=dict(n=n,start=start,parts=parts,edges=edges,selected=out,
                         witness_digest=sha([list(events.items()),endlines]))
    for arm in TEST:
        assert len({group[j] for j in out[arm]}|set(locked))==10
        c['different_'+arm]=int(out[arm]!=out['full'])
        c['changed_'+arm]=len(set(out['full'])-set(out[arm]))
    return c,sha([i,table,out]),proof
def main4():
    assert __debug__
    warnings.simplefilter('ignore',SyntaxWarning)
    unit_checks()
    ap=argparse.ArgumentParser()
    for k in ('tree','cohort','repo'):ap.add_argument(k,type=Path)
    a=ap.parse_args();a.limit=None;a.snap=Path('.')
    ranks,facts=more(a);total=Counter();stats=defaultdict(Counter);rows=[]
    for inp in prepare(a):
        i=inp[0];repo=inp[-1]['repo']
        c,d,p=one4(*inp,ranks[i],facts[i][0])
        total.update(c);stats[repo].update(c);rows.append([c,d,p])
    assert total['tasks']==177 and total['straddle_positive']==138
    assert total['straddle_positive']==total['tested']+total['abstained']
    repos={arm:sum(c['different_'+arm]>0 for c in stats.values()) for arm in TEST}
    gate=all(total['different_'+arm]>=6 and repos[arm]>=2 for arm in TEST[1:]) and all(
          total['completed_full']>total['completed_'+arm] for arm in ('endpoints','greedy','same_card'))
    print(json.dumps(dict(totals=total,repos=len(stats),different_repos=repos,gate=gate,rows=rows,
                    groups=[stats[k] for k in sorted(stats)]),sort_keys=True,separators=(',',':')))
if __name__=='__main__':main4()

