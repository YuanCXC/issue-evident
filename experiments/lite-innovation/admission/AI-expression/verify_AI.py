"""Reconstruct prompts and unlabelled ranks without the result reader or selector."""
from common import *
def load():
 verify_files()
 for f in ['extract.sha256','design_AI.sha256','results/prediction.sha256']:check_file(f)
 assert filehash('results/support.jl')==Path('support.sha256').read_text().strip()
 support={q['id']:q for q in map(json.loads,Path('results/support.jl').read_text().splitlines())}
 rows={q['id']:q for q in map(json.loads,Path('results/decisions.jl').read_text().splitlines())}
 assert rows.keys()==support.keys()==SCOPE
 return rows,support
def compare(cs):
 modes=('full','whole','shape','forward','reverse')
 ranks={k:{} for k in modes}
 pairs=set();pool=set()
 for j,start,interval,lex,same,ev in cs:
  pool.add(j)
  if ev:pairs.add(j)
  for k,transform in enumerate((lambda h:h[4] if h[5]==0 else 0,lambda h:h[6],lambda h:1,lambda h:h[4],lambda h:h[5] if h[4]==0 else 0)):
   valid=[h for h in ev if transform(h)>0]
   if not valid:continue
   value=max((transform(h),h[2],-h[3],-h[1]) for h in valid)
   ranks[modes[k]][j]=(value[0],len({h[1] for h in valid}),*value[1:],lex,-start,-j)
 if not ranks['full'] or len(pairs)<2:return None,None
 for pref in ('','paired_'):
  for n in ('near','interval','lex','same','order'):
   ranks[pref+n]={j:({'near':-start,'interval':-gap,'lex':lex,'same':same,'order':-j}[n],lex,-j) for j,start,gap,lex,same,ev in cs if not pref or ev}
 winners={n:sorted(((rank,j) for j,rank in (v or ranks['shape']).items()))[-1][1] for n,v in ranks.items()}
 return winners,{'positive':sorted(ranks['full']),'paired':sorted(pairs),'ordinary':sorted(pool)}
def manual(m,p,table):
 cards=[]
 for loc,idx in enumerate(table):
  c=p['lib'][idx];r=[s for s in c['text'].split('\n') if re.match(r'^\d+: ',s)]
  rows=[int(x.split(': ',1)[0]) for x in r];contents='\n'.join(x.split(': ',1)[1] for x in r)
  cards.append(dict(id='LOC_'+chr(65+loc),path=c['key'][0],qname=c['key'][1],lines=rows,source=contents))
 order=list(range(len(table)));random.Random('198-source-final-'+p['iid']).shuffle(order)
 z=m.instruction+json.dumps(dict(issue=p['issue'],candidates=[cards[n] for n in order]),ensure_ascii=False,separators=(',',':'))
 return digest(z),m.count(m.header+z+m.end),cards
def main():
 R,C=load();d=Reader();m=d.m
 totals=defaultdict(Counter);counts=Counter();arms=set()
 for i in sorted(d.ref):
  p=d.packet(i);r=R[kh(i)];s=C[kh(i)]
  h,c,original=manual(m,p,p['table'])
  assert h==r['sha']==s['hash'] and c==r['cost']==s['tokens'] and len(original)==r['n']==s['n']
  assert digest(p['snapshot_id'])==r['snapshot']
  counts['original']+=1
  allowed=[]
  for n,idx in enumerate(p['table']):
   if n<len(p['fallback']) or idx in p['fallback'] or str(idx) in p['facts']:continue
   if re.search(r'(?<!\w)'+re.escape(original[n]['qname'].split('.')[-1])+r'(?!\w)',p['issue']):continue
   allowed.append(n)
  assert s['slot']==max(allowed,key=lambda n:(scalar(original[n],m),n),default=None)
  expected,pools=compare(s['candidates'])
  if not expected:assert not r['draw'];continue
  assert r['draw'] and pools==r['pools'] and len(expected)==len(r['draw'])==15
  assert {k:v['j'] for k,v in r['draw'].items()}==expected
  slot=r['slot'];assert slot==s['slot']
  cap=scalar(original[slot],m);assert list(cap)==r['caps']==s['caps']
  counts['active']+=1;arms.update(r['draw'])
  base=total(scalar(c,m) for c in original)
  def account(a,b,t):
   totals[a].update(dict(lines=b[0],code=b[1],serialized=b[2],prompt=t))
  account('D',base,c);memo={}
  for name,a in r['draw'].items():
   j=a['j'];assert j in pools['ordinary'] and 0<=j<len(p['bound']) and p['keys'][j] not in p['base']
   if j not in memo:
    table=p['table'].copy();table[slot]=j
    hh,tt,cards=manual(m,p,table)
    assert [n for n,(u,v) in enumerate(zip(cards,original)) if u!=v]==[slot]
    assert len({(c['path'],c['qname']) for c in cards})==r['n']
    cost=scalar(cards[slot],m)
    assert fits(cost,cap) and tt<=c
    memo[j]=(hh,tt,cost);counts['different_changed_prompts']+=1
   hh,tt,cost=memo[j]
   assert a['sha']==hh and a['cost']==tt and list(cost)==a['units']
   counts['active_arm_checks']+=1
   account(name,[x-y+z for x,y,z in zip(base,cap,cost)],tt)
 assert counts['original']==177 and counts['active']==82 and counts['active_arm_checks']==1230
 out=dict(prediction=filehash('results/decisions.jl'),counts=dict(counts),active_totals=dict(totals))
 Path('results/verification.json').write_text(json.dumps(out,sort_keys=True,indent=1)+'\n')
 print(dict(counts))
if __name__=='__main__':main()
