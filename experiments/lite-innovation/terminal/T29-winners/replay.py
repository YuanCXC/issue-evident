from project import *
from design import *
from hindsight import minimum
import warnings
warnings.filterwarnings('ignore',message='Unrecognized options detected.*')
def solve_scope(rows,oracle):
 q=[v for r in rows for v in r['groups']]
 obs,Q=space(q);out={}
 for k in STRATEGIES:
  revealed=set()
  def show(h):
   assert h not in revealed;revealed.add(h);return oracle[h][0]
  winners,history=schedule(q,k,show);assert revealed==set(history)
  out[k]=dict(winners=winners,calls=len(revealed),tokens=sum(oracle[x][1]for x in revealed),order_sha=sha(dump(history).encode()))
 # Only now reveal the whole scope to check optimality and completeness.
 full={v['key']:oracle[v['key']][0]for v in q}
 s=[sum(full[v['key']]for v in q if v['mask']&(1<<j))for j in range(5)];truth=[j for j,v in enumerate(s)if v==max(s)]
 opt=minimum(q,full,truth)
 for row in out.values():assert row['winners']==truth and row['calls']>=opt
 return dict(n=len(rows),records=len(q),variable=sum(map(len,Q.values())),true_scores=s,winners=truth,posthoc_optimum=opt,policy=out)
def run():
 for line in Path('freeze.sha256').read_text().splitlines():
  d,f=line.split('  ');assert sha(Path(f).read_bytes())==d
 R=json.loads(Path('mask.json').read_text());oracle=json.loads(Path('answers.json').read_text())
 assert len(R)==263 and len(oracle)==706
 prior=set('django-16408 matplotlib-22835 matplotlib-23562 pytest-5413 sympy-13647 sympy-16988 matplotlib-23563 sympy-23117 sympy-14396 django-14534 sympy-22005 sympy-24909'.split())
 scopes=dict(all=R,audit=[r for r in R if r['audit']],transfer=[r for r in R if r['transfer']],stricter=[r for r in R if r['iid'].split('__')[-1]not in prior])
 result={}
 for k,S in scopes.items():
  r=solve_scope(S,oracle);result[k]=r
  print(k,r['true_scores'],r['records'],r['variable'],r['posthoc_optimum'],{m:[t['calls'],t['tokens']]for m,t in r['policy'].items()},flush=True)
 seal('results.json',(dump(result)+'\n').encode());print(sha(Path('results.json').read_bytes()))
if __name__=='__main__':run()
