"""AQ: fixed slot and budgeted original-card selection on all 177 without labels."""
from common import *
A=('full','no_descriptor','pool_lex','pool_order','short','direct_call','decoration_only','issue_short','lex','near','interval','order')
def test(p,m,n,j):
 t=p['table'].copy();L=p['lib']
 assert n>=10 and not locked(p,n) and j<len(p['bound']) and p['keys'][j] not in p['base']
 cap=scalar(render(L[t[n]],n),m);units=scalar(render(L[j],n),m);assert units[0] and fits(units,cap)
 t[n]=j;assert len({p['keys'][x] for x in t})==len(t)
 h,z=m.meter(p['iid'],p['issue'],L,t)
 return dict(slot=n,j=j,digest=h,tokens=z,units=units)
def decide(p,m,r):
 out=dict(id=r['id'],steps={},arms={},installed=[]);st=Counter()
 L=p['lib'];t=p['table'];old=set(p['base']);pool=dict(r['pool'])
 if not pool:return out
 room={k:scalar(render(L[j],k),m) for k,j in enumerate(t) if k>=10 and not locked(p,k)}
 if not room:return out
 n=max(room,key=lambda v:(room[v][0],room[v][2],v));st['has_seat']=1
 memo={};valid={}
 for j,e in pool.items():
  card=render(L[j],n)
  if not card['lines'] or not fits(scalar(card,m),room[n]):continue
  z=test(p,m,n,j)
  if z['tokens']>p['estimate']:continue
  memo[j]=z;valid[j]=e;out['installed'].append(z)
  st['installed']+=1
  if e['kind']=='ordinary':st['plain']+=1
  else:
   st['getter']+=1;st[e['kind']]+=1
   st['visible']+=int(e['visible']>0);st['not_in_issue']+=int(not e['mentioned']);st['no_base']+=int(e['no_base'])
 st['both']=int(st['plain']>0 and st['getter']>0)
 out['steps']=dict(st)
 if not st['getter']:return out
 simple={j:(a,b) for j,a,b in r['simple']};aux={j:(a,b) for j,a,b in r['aux']}
 by=archived(p);lexw=dictionary(p,by);gaps=defaultdict(list)
 for k in p['base'][:10]:
  v=L[by[k][0]]['source_lines']
  if v:gaps[k[0]].append((min(v),max(v)))
 offers={}
 for j in range(len(p['bound'])):
  if p['keys'][j] in old:continue
  c=render(L[j],n)
  if not c['lines'] or len(c['lines'])>room[n][0] or not fits(scalar(c,m),room[n]):continue
  score=sum(lexw[v] for v in shown(c)&lexw.keys())
  start,end=min(c['lines']),max(c['lines']);pairs=gaps[c['path']]
  dist=min((abs(start-v) for v,w in pairs),default=10**7)
  interval=min((max(0,v-end,start-w) for v,w in pairs),default=10**7)
  w=simple.get(j,(0,0));u=aux.get(j,(0,0))
  offers[j]=dict(short=w[0],direct_call=u[0],decoration_only=u[1],issue_short=w[1],lex=score,near=-dist,interval=-interval,order=-j)
 st['outside_options']=len(offers);assert valid.keys()<=offers.keys()
 lex=lambda j:(offers[j]['lex'],-j)
 votes=lambda j:(valid[j]['votes'],*lex(j))
 chosen=dict(full=max((j for j,v in valid.items() if v['kind']!='ordinary'),key=votes),
            no_descriptor=max(valid,key=votes),pool_lex=max(valid,key=lex),pool_order=min(valid))
 for name in A[4:]:chosen[name]=max(offers,key=lambda j:(offers[j][name],*lex(j)))
 for j in set(chosen.values()):
  if j not in memo:memo[j]=test(p,m,n,j)
 if any(memo[j]['tokens']>p['estimate'] for j in chosen.values()):st['failed_budget']=1
 else:
  out['arms']={arm:memo[j] for arm,j in chosen.items()}
  e=valid[chosen['full']];st['absent_issue_winner']=int(not e['mentioned']);st['visible_winner']=int(bool(e['visible']));st['no_base_winner']=int(e['no_base'])
  for arm in ('short','direct_call','decoration_only','issue_short'):st['supports_'+arm]=int(offers[chosen[arm]][arm]>0)
 out['steps']=dict(st)
 return out
def run():
 verify_files()
 for f in ('AQ-concept.sha256','source.sha256','choose.sha256'):check_file(f)
 edges={x['id']:x for x in map(json.loads,Path('results/edges.jl').read_text().splitlines())}
 assert edges.keys()==SCOPE and json.loads(Path('results/source.json').read_text())['digest']==filehash('results/edges.jl')
 d=Reader();rows=[];tot=Counter();cases=Counter();diff=Counter();costs=defaultdict(Counter);prompts=set()
 for i in sorted(d.ref):
  p=d.packet(i);r=decide(p,d.m,edges[kh(i)]);rows.append(r);tot.update(r['steps']);cases.update(k for k,v in r['steps'].items() if v>0)
  if not r['arms']:continue
  cases['matched']+=1
  for arm,v in r['arms'].items():
   diff[arm]+=int(v['j']!=r['arms']['full']['j']);prompts.add((i,v['digest']))
   costs[arm].update(dict(prompt=v['tokens'],old_prompt=p['estimate'],lines=v['units'][0],source=v['units'][1],card=v['units'][2]))
 f=Path('results/decisions.jl');f.write_text(''.join(json.dumps(x,sort_keys=True,separators=(',',':'))+'\n' for x in rows))
 out=dict(n=len(rows),digest=filehash(f),counts=tot,cases=cases,difference=diff,distinct_prompts=len(prompts),sums=costs,
          pass_gate=cases['matched']>=8 and all(diff[k]>=4 for k in A[1:]) and cases['absent_issue_winner']>0)
 Path('results/forecast.json').write_text(json.dumps(out,indent=1,sort_keys=True)+'\n')
 print(dict(tot),dict(cases),dict(diff),len(prompts),out['digest'])
if __name__=='__main__':run()
