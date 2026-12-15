"""Replay both stages of DIS1 and the controls on anonymous projections."""
from collections import Counter,defaultdict
from pathlib import Path
import json,math,sys
DIRECT=['no_rival','no_line','no_near']
ARMS=['full',*DIRECT,'no_reverse','near_idf','bm','original']
def bits(x):
 while x:
  k=x&(-x);yield k.bit_length()-1;x^=k
def solve(row):
 n=len(row['files']);q=int(row['qsize']);pairs=set(row['pairs'])
 assert 10<=n<=50 and 0<=q<=80 and all(0<=p//80<p%80<q for p in pairs)
 who=[0]*q;near=defaultdict(int)
 tf=[];length=[]
 for j,(L,counts,links)in enumerate(row['files']):
  assert len(counts)==len(dict(counts))and sum(c for k,c in counts)<=L
  tf.append(dict(counts));length.append(L)
  for k,c in counts:
   assert 0<=k<q and c>0;who[k]|=1<<j
  for p in links:
   a,b=divmod(p,80);assert 0<=a<b<q and a in tf[-1]and b in tf[-1]
   near[p]|=1<<j
 idf=[math.log((n+1)/(.5+x.bit_count()))for x in who];avg=sum(length)/n or 1
 bm=[round(sum(idf[k]*2.2*c/(c+1.2*(.25+.75*L/avg))for k,c in sorted(t.items())),8) for t,L in zip(tf,length)]
 shared=[0]*n;local=[0]*n;rare=[0.]*n;allwins=[0]*n;wins=[0]*n
 counts=Counter()
 for p in sorted(set(near)|pairs):
  a,b=divmod(p,80);w=who[a]&who[b];close=near.get(p,0);far=w&~close
  if p in pairs:
   if w:counts['shared']+=1
   if w.bit_count()>=2:counts['rival']+=1
   if close:counts['near']+=1
   if close and far:counts['dispute']+=1
   for i in bits(w):shared[i]+=1
   for i in bits(close):
    local[i]+=1;rare[i]+=idf[a]+idf[b];wins[i]|=far
  for i in bits(close):allwins[i]|=far
 def tournament(edges):
  defeat=[0]*n
  for i,u in enumerate(edges):
   for j in bits(u):defeat[j]|=1<<i
  assert all(not(a&(1<<i)) for i,a in enumerate(edges))
  net=[((a&~b).bit_count()-(b&~a).bit_count(),(a&~b).bit_count())for a,b in zip(edges,defeat)]
  assert sum(s for s,w in net)==0
  return net
 full=tournament(wins)
 counts['directed_wins']=sum(w.bit_count()for w in wins)
 counts['unopposed_wins']=sum(x[1]for x in full)
 counts['conflict_pairs']=(counts['directed_wins']-counts['unopposed_wins'])//2
 scores=dict(full=full,no_line=tournament(allwins),tie_total=[(s[0],w.bit_count())for s,w in zip(full,wins)])
 for k,v in [('no_rival',local),('no_near',shared),('no_reverse',[w.bit_count()for w in wins]),('near_idf',[round(s,8)for s in rare]),('bm',bm)]:
  scores[k]=[(s,0)for s in v]
 chosen={}
 for k,v in scores.items():
  j=max(range(n),key=lambda i:v[i]);chosen[k]=j if v[j][0]>0 else None
 chosen['original']=0
 return chosen,counts
def verify(rows):
 assert len(rows)==177 and [x['idx']for x in rows]==list(range(177))
 ct=Counter();g=defaultdict(set);totals=Counter()
 def add(k,r,flag=True):
  if flag:ct[k]+=1;g[k].add(r['group'])
 def stat(k):return [ct[k],len(g[k])]
 for r in rows:
  if r['guard']:add(r['guard'],r);continue
  add('eligible',r)
  add('cut',r,r['cut']);add('issue_pairs',r,r['pairs']);totals.update(r['stats'])
  choices,w=solve(r);assert choices==r['decisions']
  totals.update(w)
  for m in ['shared','rival','near','dispute','conflict_pairs','unopposed_wins']:add(m,r,w[m])
  j=choices['full'];active=j is not None
  add('active',r,active)
  add('tie_only',r,j!=choices['tie_total'])
  for k in ARMS:
   h=choices[k];raw=h if h is not None else 0
   add((k,'open'),r,raw!=0)
   if not active:continue
   add((k,'matched'),r,raw!=0)
   add((k,'top10'),r,raw>=10)
   add((k,'different'),r,j!=raw)
   add((k,'both_supported'),r,h is not None and j!=h)
   add((k,'set_diff'),r,j!=raw and max(j,raw)>=10)
 assert ct['prior']==6
 passed=ct['full','matched']>=8 and all(ct[k,'both_supported']>=6 and len(g[k,'both_supported'])>=2 for k in DIRECT)and all(ct[k,'both_supported']for k in ARMS if k!='full')
 return dict(positions=len(rows),gate=bool(passed),stages={k:stat(k)for k in ('prior','additional','eligible','cut','issue_pairs','shared','near','rival','dispute','conflict_pairs','unopposed_wins','active','tie_only')},
 totals=dict(totals),decisions={k:{p:stat((k,p))for p in ('open','matched','top10','different','both_supported','set_diff')}for k in ARMS})
if __name__=='__main__':
 assert __debug__
 rows=[json.loads(s)for s in (Path(__file__).resolve().parent/'rows.jl').read_text().splitlines()]
 print(json.dumps(verify(rows),indent=2,sort_keys=True))
