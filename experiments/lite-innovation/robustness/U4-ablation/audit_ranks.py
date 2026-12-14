"""Standard library audit of the anonymized per-case target positions, not feature fitting.
0 = target absent from the ten seats.  Order and set changes are two separate bitsets.
Optional 'derive <frontend> <private-runs>' rebuilds these ordinals from a local private replay.
"""
import json,sys,hashlib,statistics
from pathlib import Path
ROOT=Path(__file__).resolve().parent
def get(p):return json.loads(p.read_bytes())
def digest(b):return hashlib.sha256(b).hexdigest()
def read(p):return {digest(('consistency-2026:'+x['iid']).encode())[:12]:x for x in map(json.loads,open(p))}
def cases(tag):return [get(ROOT/(tag+'-'+part+'-summary.json')) for part in ['dev','check']]
def dist(v):return 1/v if v else 0.
def encode(vals):return ''.join(format(v,'x') for v in vals)
def value(v):
 x=int(v,16);assert 0<=x<=10
 return x
def bits(a):return hex(sum(1<<j for j,t in enumerate(a) if t))
def hits(x):return sum(bool(v) for v in x)
def count(b,n):
 z=int(b,16);assert z>>n==0
 return z.bit_count()
def same(x,y):assert abs(x-y)<5.01e-9,(x,y)
def produce(tag,root,local):
 pool=read(root/'pool.jl');Y=read(root/'truth.jl')
 out={}
 for part,report in zip(('dev','check'),cases(tag)):
  p=local/(tag+'-'+part+'.json');assert digest(p.read_bytes())==report.get('pred_sha256',report.get('prediction'))
  d=get(p)['rows'];I=sorted(d);assert len(I)==report['n']
  target={i:pool[i]['files'].index(Y[i]['file']) if Y[i]['file'] in pool[i]['files'] else -1 for i in I}
  out[part]=dict(ids=I)
  for mode in ('main','loro'):
   agg=report[mode];ranks={};changed={}
   def order(i,m,j):return d[i][mode][m] if j is None else d[i][mode][m][j]
   def rank(i,q):return q.index(target[i])+1 if target[i] in q else 0
   if tag=='U4':
    for m in agg['metrics']:
     ranks[m]=[encode(rank(i,order(i,m,j)) for i in I) for j in range(8)]
    for m in agg['paired']:
     changed[m]=[bits(set(order(i,'U4',j))!=set(order(i,m,j)) for i in I) for j in range(8)]
   else:
    for m in agg['metrics']:ranks[m]=encode(rank(i,order(i,m,None)) for i in I)
    for m,cmp in agg['comparisons'].items():
     changed[m]={}
     for c in cmp:
      changed[m][c]=[bits(f(order(i,m,None))!=f(order(i,c,None)) for i in I) for f in [tuple,set]]
   out[part][mode]=dict(ranks=ranks,changed=changed)
 p=ROOT/(tag+'-positions.json')
 raw=(json.dumps(out,separators=(',',':'),sort_keys=True)+'\n').encode()
 if p.exists():assert p.read_bytes()==raw
 else:p.write_bytes(raw)
 print(tag,'position-projection',digest(raw))
def verify(tag):
 z=get(ROOT/(tag+'-positions.json'));assert set(z)=={'dev','check'}
 assert not set(z['dev']['ids'])&set(z['check']['ids'])
 for part,report in zip(('dev','check'),cases(tag)):
  r=z[part];I=r['ids'];n=len(I)
  assert n==len(set(I))==report['n']==(177 if part=='dev' else 86)
  for mode in ['main','loro']:
   ag=report[mode];ordr=r[mode]['ranks'];ch=r[mode]['changed']
   assert set(ag['metrics'])==set(ordr)
   if tag=='U4':
    R={m:[[dist(value(v)) for v in seq] for seq in rows] for m,rows in ordr.items()}
    for m,w in ag['metrics'].items():
     assert len(R[m])==8 and all(len(a)==n for a in R[m])
     for j,V in enumerate(R[m]):
      same(statistics.mean(V),w['MRR'][j]);assert hits(V)==w['H10'][j]
     A=R[m][1:5];B=R[m][5:8]
     same(statistics.mean(sum(A,[])),w['mean_single']);same(statistics.mean(sum(B,[])),w['mean_pairs'])
     same(hits(sum(A,[]))/4,w['avg_single_hits']);assert round(hits(sum(B,[]))/3,4)==w['avg_pairs_hits']
     minima=list(map(min,zip(*A)));same(statistics.mean(minima),w['worst_single']);assert hits(minima)==w['joint_single_hits']
    for c,comp in ag['paired'].items():
     for j,label in enumerate(['A0','A1','A2','A3','A4','B1','B2','B3']):
      v=comp[label];assert count(ch[c][j],n)==v['changed_set']
      x=R['U4'][j];y=R[c][j];events(I,x,y,v['gain'],v['harm'],v['up'],v['down'])
     a=list(zip(*R['U4'][1:5]));b=list(zip(*R[c][1:5]))
     g=comp['single'];d=[statistics.mean(u)-statistics.mean(v) for u,v in zip(a,b)]
     same(statistics.mean(d),g['delta'])
     assert sum(v>1.e-10 for v in d)==g['better'] and sum(v< -1.e-10 for v in d)==g['worse']
     assert [i for i,x,y in zip(I,a,b) if min(x)>0 and min(y)==0]==g['gain_all']
     assert [i for i,x,y in zip(I,a,b) if min(y)>0 and min(x)==0]==g['harm_all']
   else:
    R={m:[dist(value(v)) for v in seq] for m,seq in ordr.items()}
    for m,w in ag['metrics'].items():
     x=R[m];assert len(x)==n and hits(x)==w['Hit10'] and x.count(1)==w['Hit1']
     same(statistics.mean(x),w['MRR10'])
    for m,cmp in ag['comparisons'].items():
     for c,v in cmp.items():
      x=R[m];y=R[c]
      same(statistics.mean(x)-statistics.mean(y),v['delta_mrr'])
      assert [count(b,n) for b in ch[m][c]]==[v['changed_order'],v['changed_set']]
      assert len(v['gain_ids'])==v['gain'] and len(v['harm_ids'])==v['harm']
      events(I,x,y,v['gain_ids'],v['harm_ids'],v['up'],v['down'])
  print(tag,part,n,'verified: MRR, hits, movement and paired recoveries')
def events(I,x,y,g,h,u,d):
 assert [i for i,a,b in zip(I,x,y) if a>0 and b==0]==g
 assert [i for i,a,b in zip(I,x,y) if b>0 and a==0]==h
 assert sum(a>b for a,b in zip(x,y))==u and sum(a<b for a,b in zip(x,y))==d
if __name__=='__main__':
 assert not sys.flags.optimize
 tags=[t for t in ['U','U4','U5','U5B'] if (ROOT/(t+'-dev-summary.json')).is_file()]
 assert tags
 for t in tags:
  if len(sys.argv)>1:
   assert len(sys.argv)==4 and sys.argv[1]=='derive'
   produce(t,Path(sys.argv[2]),Path(sys.argv[3]))
  verify(t)
