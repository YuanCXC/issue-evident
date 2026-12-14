#!/usr/bin/env python3
"""Verification from supplied rows alone, offline; assertions stay active without -O."""
import json,collections,hashlib
from pathlib import Path
root=Path(__file__).resolve().parent
def load(p):return json.loads((root/p).read_bytes())
def rows(p):return [json.loads(t) for t in (root/p).read_bytes().splitlines()]
def chk(expr):
    if not expr:raise ValueError('Data does not match the published replay.')
for lock in ('out/lock.json','out/w2_lock.json'):
    for name,h in load(lock).items():chk(hashlib.sha256((root/name).read_bytes()).hexdigest()==h)
for w2 in (False,True):
    stem='out/w2_' if w2 else 'out/';summary=load(stem+'summary.json');records=rows(stem+'rows.jsonl')
    chk(len(set(r['iid'] for r in records))==len(records)==299)
    for key,choose in [('all',lambda r:True),('not_named',lambda r:not r['design']),('other_repos_not_named',lambda r:r['transfer'])]:
        data=[r for r in records if choose(r)]
        for arm,scores in summary[key]['scores'].items():
            cnt=cost=calls=one=multi=0;ms=[]
            for r in data:
                if w2:
                    early=r['cheap_route'][arm]
                    picked=r['cheap'] if early else r['expensive']
                    cost+=r['tokens125'] if early else r['tokens214']
                else:
                    early=r['skip'][arm]
                    picked=r['keys'][:10] if early else [r['keys'][i] for i in r['terminal_ids']]
                    cost+=r['plan_tokens']+(0 if early else r['historical_terminal_tokens'])
                calls+=int(early)
                chk(len({tuple(k) for k in picked})==len(picked)==10)
                hit=sum(k in picked for k in r['gold']);n=len(r['gold']);cnt+=hit
                if n:ms.append(hit/n)
                if n==1:one+=hit
                if n>1:multi+=int(hit==n)
            chk(abs(sum(ms)/len(ms)-scores['macro'])<1e-10)
            chk((cnt,cost,calls,one,multi)==(scores['hits'],scores['s3_tokens' if w2 else 'S3_tokens'],scores['cheap_calls' if w2 else 'skipped'],scores['single'],scores['complete_multi' if w2 else 'multi_complete']))
    print(stem,'OK: 299 rows, all arms, three slices; independent hit/token tallies match.')
B=collections.defaultdict(list)
for r in rows('out/w2_rows.jsonl'):B[r['repo'],r['design']].append(r['cc']-r['ec'])
for label,choose in [('all',lambda k:True),('not_named',lambda k:not k[1])]:
    print('W2 offline bound only:',label,'max extra hits at same quota',sum(sum(sorted(v,reverse=True)[:len(v)//3]) for k,v in B.items() if choose(k)),'delta distribution',dict(collections.Counter(y for k,v in B.items() if choose(k) for y in v)))

