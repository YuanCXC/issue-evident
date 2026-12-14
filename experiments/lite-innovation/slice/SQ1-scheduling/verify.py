"""Second implementation: rebuild the schedules from the completed prefix only."""
from pathlib import Path
from math import sqrt,ceil,log2
from collections import Counter,defaultdict
import hashlib,json
def read(f):return json.loads(Path(f+'.json').read_text())
def checklocks():
 for f in ('prelock','timing','model','run'):
  for row in Path(f+'.sha256').read_text().splitlines():
   h,p=row.split()
   assert hashlib.sha256(Path(p).read_bytes()).hexdigest()==h
def choose(x,past,flags,arm):
 # Independent list-based reconstruction. Never receives a cost for any unserved task.
 k=len(past);D=ceil(len(x)/4)
 cost=defaultdict(list);norm=[];done=set()
 for j,m in past:
  u=m/sqrt(x[j]);norm.append(u);done.add(j);cost[int(log2(x[j]))].append(u)
 pending=[i for i in range(len(x))if i not in done]
 if arm not in ('FIFO','token','SPT'):
  pending=[i for i in pending if abs(i-k)<=D]
  if pending[0]==k-D:pending=pending[:1]
 prior=3*sum(norm)/k if k else 0
 def value(i):
  group=cost[int(log2(x[i]))]
  return sqrt(x[i])*(sum(group)+prior)/(len(group)+3) if k else sqrt(x[i])
 if arm=='FIFO':j=pending[0]
 elif arm in ('token','fair_token'):j=min(pending,key=lambda i:(x[i],i))
 else:
  slow=len(flags)>=3 and sum(flags[-3:])>=2
  past_slow=len(flags)>=6 and sum(flags[-6:-3])>=2
  bare={'SQ1':slow,'SPT':True,'fair_SPT':True,'reverse':not slow,'periodic':k%2==0,'no_slow':False,'lag3':past_slow}[arm]
  j=min(pending,key=lambda i:(value(i)if bare else value(i)/(1+max(k-i,0)/D),x[i],i))
 return j,value(j)
def replay(rows,arm,s):
 N=len(rows);tokens=[r[1]for r in rows];flags=[];history=[];now=0;end=[];wait={}
 for k in range(N):
  j,p=choose(tokens,history,flags,arm)
  wait[j]=now
  # Only now is the selected task's environment response supplied.
  if s=='fixed':dt=1000*rows[j][2]
  elif s=='slot':dt=1000*rows[k][2]
  elif s=='mixed':dt=500*(rows[k][2]+rows[j][2])
  elif s in ('shock','mirror'):
   odd=int(hashlib.sha256(f'SQ1-shock:{j}'.encode()).hexdigest()[:2],16)%2==1
   dt=rows[j][2]*(1200 if odd==(s=='shock')else 800)
  else:raise AssertionError
  if k:flags.append(int(dt>p))
  history.append((j,dt));now+=dt;end.append(now)
 assert set(wait)==set(range(N))
 return list(wait),[wait[i]for i in range(N)],end
def main():
 assert __debug__
 checklocks()
 rows=read('timing');res=read('summary');trace=read('traces');N=len(rows)
 assert N==171 and len(res['experiment'])==5 and len(res['leave_out'])==12
 assert rows[0][3]==0 and all(r[3]>=0 for r in rows)
 arms=sorted(res['experiment']['fixed']['metrics'])
 assert len(arms)==10
 nstep=0;reruns=0;tests=0;diag={}
 for s,r in res['experiment'].items():
  waits={};tests+=r['prefix_checks']
  for a in arms:
   seq,wait,end=replay(rows,a,s);nstep+=N
   assert seq==trace[s]['order'][a]
   waits[a]=wait
   m=r['metrics'][a]
   assert max(abs(k-i)for k,i in enumerate(seq))==m['max_movement']
   assert sum(wait)==m['total_wait_us'] and max(wait)==m['max_wait_us']
   assert round(sum(wait)/len(rows)/1000000,6)==m['mean_wait_s']
   assert end[ceil(.95*N)-1]==m['p95_complete_us'] and end[-1]==m['end_us']
   assert sorted(wait)[ceil(.95*N)-1]==m['p95_wait_us']
  for a,items in r['comparison'].items():
   split=Counter();all_d=[]
   for (g,*_),t,c in zip(rows,waits[a],waits['SQ1']):
    split[str(g)]+=t-c;all_d.append(t-c)
   assert dict(split)==items['group_gain_us'] and sum(all_d)==items['wait_gain_us']
   assert (sum(x>0 for x in all_d),all_d.count(0),sum(x<0 for x in all_d))==(items['less'],items['equal'],items['more'])
   if s=='fixed' and a=='no_slow':
    diag=dict(net_us=sum(all_d),gross_earlier_us=sum(x for x in all_d if x>0),
              gross_later_us=-sum(x for x in all_d if x<0),largest_earlier_us=max(all_d),remaining_net_us=sum(all_d)-max(all_d))
 for g,r in res['leave_out'].items():
  batch=[row for row in rows if row[0]!=int(g)]
  assert len(batch)==r['n']
  wait={a:sum(replay(batch,a,'fixed')[1])for a in arms};reruns+=len(batch)*len(arms)
  assert {a:v-wait['SQ1']for a,v in wait.items()if a!='SQ1'}==r['wait_gain_us']
 assert tests==300
 return dict(main_and_stress_decisions=nstep,omission_decisions=reruns,prefix_probes_in_primary_run=tests,
             matched=True,posthoc_fixed_SQ1_vs_no_slow=diag)
if __name__=='__main__':print(json.dumps(main(),indent=1,sort_keys=True))
