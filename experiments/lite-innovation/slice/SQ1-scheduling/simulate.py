"""SQ1 offline queue simulator. No answer content, model request, target execution or network."""
from pathlib import Path
import sys,math,hashlib,json,statistics
from collections import Counter
sys.path.insert(0,str(Path(__file__).resolve().parent))
from policy import Queue,ARMS,BOUND
ENV=('fixed','mixed','shock','mirror','slot')
PRIMARY=('no_slow','fair_SPT')
def h(b):return hashlib.sha256(b).hexdigest()
def check(file):
 for ln in Path(file).read_text().splitlines():
  a,f=ln.split();assert h(Path(f).read_bytes())==a,f
def inputs():
 assert __debug__
 check('prelock.sha256');check('timing.sha256');check('model.sha256')
 rows=json.loads(Path('timing.json').read_bytes())
 assert len(rows)==171 and all(len(r)==5 and all(type(k)==int for k in r)for r in rows)
 assert all(0<=g<12 and t>0 and d>0 and gap>=0 and span>0 and abs(span-1000*d)<25000 for g,t,d,gap,span in rows)
 assert rows[0][3]==0 and len({t[0]for t in rows})==12
 return rows
def environment(service,name,after=None):
 # The environment alone stores the potential service requirements.
 n=len(service);assert name in ENV
 d=tuple(service)
 if name in ('shock','mirror'):
  def altered(i):
   sign=1 if hashlib.sha256(('SQ1-shock:'+str(i)).encode()).digest()[0]%2 else -1
   if name=='mirror':sign=-sign
   return d[i]*(1000+200*sign)
  costs=tuple(altered(i)for i in range(n))
 else:costs=tuple(v*1000 for v in d)
 def response(pos,job):
  if name=='mixed':t=(costs[pos]+costs[job])//2
  elif name=='slot':t=costs[pos]
  else:t=costs[job]
  if after is not None and pos>=after:t+=111777*(pos+5)
  return t
 return response,sum(costs)
def play(tokens,policy,response,limit=None):
 # No group or service arrays supplied to the scheduler; service is queried after dispatch.
 sched=Queue(tokens,policy)
 order=[];w=[None]*len(tokens);finish=[];states=[]
 now=0
 for pos in range(len(tokens)if limit is None else limit):
  job,state=sched.issue()
  assert job not in order
  w[job]=now;order.append(job);states.append(state)
  elapsed=response(pos,job)
  sched.complete(elapsed)
  now+=elapsed;finish.append(now)
 return order,w,finish,states
def rank95(x):
 return sorted(x)[(95*len(x)+99)//100-1]
def batch(rows,env,prefix_test=False):
 n=len(rows);groups,tokens,service,_,_=zip(*rows)
 response,end=environment(service,env)
 out={};wait={};orders={};trace=[];tests=0
 for arm in ARMS:
  order,w,finish,states=play(tokens,arm,response)
  assert finish[-1]==end and sorted(order)==list(range(n))
  displacement=max(abs(j-k)for k,j in enumerate(order))
  assert arm not in BOUND or displacement<=(n+3)//4
  out[arm]=dict(total_wait_us=sum(w),mean_wait_s=round(sum(w)/n/1e6,6),p95_wait_us=rank95(w),p95_complete_us=rank95(finish),
               end_us=end,max_wait_us=max(w),max_movement=displacement)
  if arm=='SQ1':trace=states
  wait[arm]=w;orders[arm]=order
  if prefix_test:
   for cutoff in (0,5,n//4,n//2,3*n//4,n-1):
    # Change all unrevealed service requirements. Decision at 'cutoff' must not change either.
    changed,_=environment(service,env,after=cutoff)
    prefix,_,ends,changed_states=play(tokens,arm,changed,limit=cutoff+1)
    assert prefix==order[:cutoff+1] and changed_states==states[:cutoff+1]
    assert finish[:cutoff]==ends[:cutoff] and ends[-1]!=finish[cutoff]
    tests+=1
 assert orders['FIFO']==list(range(n))
 assert orders['token']==sorted(range(n),key=lambda i:(tokens[i],i))
 if env=='slot':
  for key in ('total_wait_us','p95_wait_us','p95_complete_us','end_us'):
   assert len({v[key]for v in out.values()})==1
 full=orders['SQ1'];forks={}
 for arm,col in zip(PRIMARY,(2,3)):
  ix=[i for i,(j,z)in enumerate(zip(full,trace))if j!=z[col]]
  forks[arm]=dict(events=len(ix),repo_groups=len({groups[full[i]]for i in ix}))
 pairs={}
 for arm in ARMS[1:]:
  delta=[a-b for a,b in zip(wait[arm],wait['SQ1'])]
  split={g:sum(v for v,r in zip(delta,groups)if r==g)for g in sorted(set(groups))}
  assert sum(delta)==sum(split.values())==out[arm]['total_wait_us']-out['SQ1']['total_wait_us']
  pairs[arm]=dict(less=sum(t>0 for t in delta),equal=delta.count(0),more=sum(t<0 for t in delta),
                  wait_gain_us=sum(delta),p95_complete_gain_us=out[arm]['p95_complete_us']-out['SQ1']['p95_complete_us'],
                  differing_positions=sum(a!=b for a,b in zip(full,orders[arm])),group_gain_us=split,
                  groups_lower=sum(v>0 for v in split.values()),groups_equal=sum(v==0 for v in split.values()))
 return dict(metrics=out,comparison=pairs,prefix_checks=tests,signal_positions=sum(t[0]for t in trace),
             forced=sum(t[1]for t in trace),same_state_forks=forks),dict(order=orders,SQ1_state=trace)
def report():
 rows=inputs();n=len(rows);groups=Counter(r[0]for r in rows)
 summary={};traces={}
 for e in ENV:
  summary[e],traces[e]=batch(rows,e,True)
 omitted={}
 for g in sorted(groups):
  subset=[r for r in rows if r[0]!=g]
  s,_=batch(subset,'fixed')
  omitted[g]=dict(n=len(subset),D=(len(subset)+3)//4,wait_gain_us={a:t['wait_gain_us']for a,t in s['comparison'].items()})
 f=summary['fixed'];cmp=f['comparison']
 checks=dict(all_lower=all(v['wait_gain_us']>0 for v in cmp.values()),
             tail=all(cmp[a]['p95_complete_gain_us']>=0 for a in (*PRIMARY,'FIFO')),
             forks=all(v['events']>=6 and v['repo_groups']>=2 for v in f['same_state_forks'].values()),
             perturbations=all(summary[e]['comparison'][a]['wait_gain_us']>=0 for a in PRIMARY for e in ('mixed','shock','mirror')),
             leave_one_group=all(v['wait_gain_us'][a]>=0 for a in PRIMARY for v in omitted.values()),
             majority=all(cmp[a]['groups_lower']>=7 for a in PRIMARY),
             negative_control=all(v['wait_gain_us']==v['p95_complete_gain_us']==0 for v in summary['slot']['comparison'].values()))
 time=dict(n=n,group_size=groups,shift_limit=(n+3)//4,peak_observed=1,removed_gap_us=sum(t[3]for t in rows),
           original_span_us=sum(t[3]+t[4]for t in rows),elapsed_ms=sum(t[2]for t in rows),
           max_clock_discrepancy_us=max(abs(t[4]-t[2]*1000)for t in rows))
 return dict(conditions=time,experiment=summary,leave_out=omitted,tests=checks,pass_all=all(checks.values())),traces
if __name__=='__main__':
 res,seq=report()
 if len(sys.argv)>1:Path(sys.argv[1]).write_text(json.dumps(seq,sort_keys=True,separators=(',',':'))+'\n')
 print(json.dumps(res,sort_keys=True,indent=1))
