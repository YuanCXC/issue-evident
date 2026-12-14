"""Project pre-fix candidate metadata. No classifier labels. Use only approved Lite rows."""
from collections import defaultdict,Counter
import re,math,keyword
IGNORE=set(keyword.kwlist)|set('self cls str none true false args kwargs print return issue code from with this than but that when can have not then into def for and function raise value python file all any class object'.split())
def words(text):
    s=re.sub('([a-z])([A-Z])',r'\1 \2',text)
    return {term for term in re.findall('[a-zA-Z][a-zA-Z0-9]+',s.lower()) if len(term)>=3 and term not in IGNORE}
def calls(text):
    text=re.sub(r'\bdef\s+[A-Za-z_]\w*\s*\(', '', text)
    return set(re.findall(r'\b([A-Za-z_]\w*)\s*\(',text))
def project(issue,lib,table,prior):
    # table in terminal-first order; prior is thirteen table indices (all-negative path)
    K=lambda c:tuple(c['key'])
    keys=list(map(K,table));n=len(keys);known=set(keys);first={};line={}
    for c in lib:
        k=K(c);first.setdefault(k,c)
        line[k]=min(line.get(k,10**12),min(c['source_lines']))
    outside=[k for k in first if k not in known]
    assert len(outside)>=10
    rows=table+[first[k] for k in outside];keys+=outside
    assert len(keys)==len(set(keys))==len(first)
    index=defaultdict(list)
    for j,(p,name) in enumerate(keys):index[p,name.split('.')[-1]].append(j)
    fwd=defaultdict(set);bwd=defaultdict(set);loose=defaultdict(set)
    for j,c in enumerate(rows):
        for mention in calls(c['text']):
            targets=index.get((keys[j][0],mention),[])
            for k in targets:
                if k==j:continue
                if k>=n:loose[k].add(j)
                if len(targets)==1:
                    if k>=n:fwd[k].add(j)
                    if j>=n:bwd[j].add(k)
    def close_key(j):
        k=keys[j]
        return min(((abs(line[k]-min(table[a]['source_lines'])),a,j) for a in range(10) if keys[a][0]==k[0]),default=(10**12,11,j))
    cand=list(range(n,len(rows)))
    rank={j:z for z,j in enumerate(sorted(cand,key=close_key))}
    q=words(issue)
    evidence={j:q & words(keys[j][1]+' '+rows[j]['text']) for j in cand}
    df=Counter(t for v in evidence.values() for t in v)
    lex={j:round(sum(math.log((1+len(cand))/(1+df[t])) for t in sorted(v)),10) for j,v in evidence.items()}
    literal={j:z for z,j in enumerate(sorted(cand,key=lambda j:(-lex[j],rank[j])))}
    # Action set compression: any possible winner is a neighbor, a leading spatial,
    # or a leading lexical candidate as long as <=10 off-table calls are made.
    reachable=set(prior)
    for _ in range(10):
        reachable.update([j for j in cand if (loose[j]|bwd[j]) & reachable or rank[j]<10 or literal[j]<10])
    active=[j for j in cand if j in reachable]
    compact={j:n+a for a,j in enumerate(active)}
    def src(s):return sorted(v if v<n else compact[v] for v in s if v<n or v in compact)
    data=[[rank[j],literal[j],src(fwd[j]),src(loose[j]),src(bwd[j])] for j in active]
    return data,[keys[j] for j in active]

