"""Descriptive diagnostics after evaluation; never used at selection time."""
from score31 import *
def run():
 verify('freeze.sha256');verify('sealed.sha256')
 R=get('candidate.b64');T=get('truth.b64');Q=get('results.json')
 out={}
 for name,rows in {'all':R,'dev':[r for r in R if r['dev']],'audit':[r for r in R if not r['dev']]}.items():
  n=Counter()
  for r in rows:
   i=r['id'];v=T[i];old=r['alias'][3];m=metrics(v[old])
   n.update(issues=1,records=len(v),hits=len(m),posthoc_all_four=sum([max(len(metrics(t))for t in v)]),pairs=len(r['pairs']),pair_issues=int(bool(r['pairs'])))
   for a,b,u,_,rel in r['pairs']:
    n.update(common_cards=len(rel),flips=((v[a][0]^v[b][0])&~(1<<u)).bit_count())
  out[name]=n
 for cond in ('budget','same_calls'):
  n=Counter()
  for r in Q[cond]['per_issue']:
   t=T[r['id']];a=t[r['old']];b=t[r['alternative']];n.update(alternatives=1)
   p=metrics(b)-metrics(a);m=metrics(a)-metrics(b)
   n.update(target_gain=len(p),target_loss=len(m),recovered_while_retained=len(p&vis(a)),lost_but_retained=len(m&vis(b)),actual_input_exceeds=int(b[2]>a[2]))
   for k in ARMS:
    n[k+'_decisions_different']=n[k+'_decisions_different']+int((k in r['activated'])!=('full'in r['activated']))
  out[cond]=n
 print(dump(out));store('opportunity.json',out)
if __name__=='__main__':run()
