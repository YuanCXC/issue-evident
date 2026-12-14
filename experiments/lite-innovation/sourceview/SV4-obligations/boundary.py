"""SV3: deterministic source-evidence comparison within a fixed 10-of-D decision."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from probe import *
from fractions import Fraction
def more(a):
    allowed=set(json.loads((ROOT/'scope_ah.json').read_bytes()))
    tree=json.loads(a.tree.read_bytes())
    pins={x['path']:x['sha'] for x in tree['tree'] if x['type']=='blob'}
    assert tree['sha']==REV and not tree['truncated'] and sha(sorted(pins.items()))==TREE
    def get(rel,fields):
        out={}
        for row in verified(a.repo/rel,pins[rel]).splitlines():
            i=ID.search(row)[1].decode()
            if h(('AH|'+i).encode()) not in allowed:continue
            x=json.loads(row);assert x['iid']==i and i not in out
            out[i]=tuple(x[k] for k in fields)
        assert len(out)==177
        return out
    return get(QUEUE,('scoped','unscoped')),get(FACTS,('facts',))
ARMS=('full','vote','checked','no_exclusive','raw_exclusive','raw','lexical','bm25','rrf')
def exclusive(A,locked,group):
    old=set().union(*(A[j] for j in locked))
    freq=Counter(x for j in group for x in A[j] if x not in old)
    return {j:{x for x in A[j] if x not in old and freq[x]==1} for j in group},old
def single(i,p,q,f,ex,ins,archive,meta,search,observations):
    c=Counter(tasks=1)
    issue=json.loads(p['terminal_prefix'].split('\n',1)[1])['issue']
    lib=p['library']+ex
    D=f['arms']['D']
    table=D['table'];c['cards']=len(table)
    pos={j:l for l,j in enumerate(table)}
    key={j:tuple(lib[j]['key']) for j in range(len(lib))}
    assert len(table) in (25,26) and len({key[j] for j in table})==len(table)
    assert table_hash(i,issue,lib,table,ins)==D['sha256']
    assert set(table)<=set(q['reference']+q['with_evidence'])
    scoped,global_=search
    assert len(scoped)==len(global_)==3
    c['queues']=len(scoped)+len(global_)
    score=Counter();rrf=defaultdict(Fraction)
    for z in (*scoped,*global_):
        seen=set()
        for rank,k in enumerate(z[:20],1):
            if key[k] in seen:continue
            seen.add(key[k]);score[key[k]]+=1
            rrf[key[k]]+=Fraction(1,60+rank)
    vote={j:score[key[j]] for j in table}
    base=sorted(table,key=lambda j:-vote[j])[:10]
    threshold=vote[base[-1]]
    locked=[j for j in table if vote[j]>threshold]
    group=[j for j in table if vote[j]==threshold]
    n=10-len(locked); assert 0<n<=len(group)
    assert set(locked+group[:n])==set(base)
    c['threshold_'+str(threshold)]=1
    c['base_not_D_first10']=int(set(base)!=set(table[:10]))
    c['vote_positive_cut']=int(threshold>0)
    out={arm:base for arm in ARMS}
    if len(group)>n:
        c['straddles']=1
        if threshold==0:c['straddle_zero']=1
        else:
            c['straddle_positive']=1
            if any(not safe(key[j][0]) for j in group):c['abstain']=1
            else:
                c['tested']=1; c['contenders']=len(group);c['seats']=n
                checked={};raw={}
                for j in table:
                    data=observations.get(str(j),[])
                    assert all(set(x['lines'])<=set(lib[j]['source_lines']) for x in data)
                    raw[j]={tuple(x['fact']) for x in data}
                    checked[j]={tuple(x['fact']) for x in data if x['lines']}
                exc,higher=exclusive(checked,locked,group)
                rawexc,_=exclusive(raw,locked,group)
                c['checked_present']=int(any(checked[j] for j in group))
                c['checked_varies']=int(len({frozenset(checked[j]) for j in group})>1)
                c['unique_nonzero']=int(any(exc.values()))
                c['unique_variation']=int(len(set(map(len,exc.values())))>1)
                c['unique_items']=sum(map(len,exc.values()))
                Q=set(terms(issue))
                bm=scores([(key[j],pos[j],body(lib[j])) for j in table],Q)
                rules={
                    'full':lambda j:len(exc[j]),
                    'vote':lambda j:0,
                    'checked':lambda j:len(checked[j]),
                    'no_exclusive':lambda j:len(checked[j]-higher),
                    'raw_exclusive':lambda j:len(rawexc[j]),
                    'raw':lambda j:len(raw[j]),
                    'lexical':lambda j:len(Q&set(terms(key[j][1]+'\n'+body(lib[j])))),
                    'bm25':lambda j:bm[key[j]],
                    'rrf':lambda j:rrf[key[j]]}
                assert set(rules)==set(ARMS)
                for arm,metric in rules.items():
                    chosen=sorted(group,key=lambda j:(-metric(j),pos[j]))[:n]
                    out[arm]=[j for j in base if j in locked]+chosen
                    assert len(set(out[arm]))==10 and set(out[arm])-set(locked)<=set(group)
                assert out['vote']==base
                c['extra_unique_vs_direct']=sum(len(exc[j]) for j in set(out['full'])-set(out['no_exclusive']))
    full=set(out['full'])
    assert len(full)==10
    c['full_not_D_first10']=int(full!=set(table[:10]))
    for arm in ARMS:
        assert len(set(out[arm]))==10 and set(out[arm])<=set(table)
        c['different_'+arm]=int(set(out[arm])!=full)
        c['changed_seats_'+arm]=len(set(out[arm])-full)
    return c,sha([i,table,sorted(vote.items()),out])
def main3():
    ap=argparse.ArgumentParser()
    for k in ('tree','cohort','repo'):ap.add_argument(k,type=Path)
    a=ap.parse_args();a.limit=None;a.snap=Path('.')
    ranks,facts=more(a);total=Counter();stats=defaultdict(Counter);rows=[]
    for inp in prepare(a):
        i=inp[0];repo=inp[-1]['repo']
        c,d=single(*inp,ranks[i],facts[i][0])
        total.update(c);stats[repo].update(c);rows.append([c,d])
    assert total['tasks']==177 and total['straddles']==total['straddle_positive']+total['straddle_zero']
    assert total['straddle_positive']==total['tested']+total['abstain']
    repos={arm:sum(c['different_'+arm]>0 for c in stats.values()) for arm in ARMS}
    gate=total['extra_unique_vs_direct']>0 and all(total['different_'+arm]>=6 and repos[arm]>=2 for arm in ARMS[1:])
    print(json.dumps(dict(totals=total,repos=len(stats),different_repos=repos,gate=gate,rows=rows,
                    groups=[stats[k] for k in sorted(stats)]),sort_keys=True,separators=(',',':')))
if __name__=='__main__':main3()

