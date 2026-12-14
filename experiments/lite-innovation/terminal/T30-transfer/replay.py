from anchor.project import *
from schedule import *
def solve(rows,P,answers,bits,old=None):
 Q=[u for r in rows for u in r['groups']]
 result={}
 for k in KINDS:
  seen=set()
  def show(h):
   assert h not in seen;seen.add(h)
   return bits[h]
  winners,hist=Review(rows,P).schedule(k,show);assert set(hist)==seen
  out=dict(winners=winners,calls=len(hist),tokens=sum(answers[h][1]for h in hist),order_sha=sha(dump(hist).encode()))
  if k=='t29'and old is not None:assert out==old['policy']['direct'],(out,old['policy']['direct'])
  result[k]=out
 # No full response is opened for a run until all its strategies have stopped.
 truth=[sum(answers[u['key']][0]for u in Q if u['mask']&(1<<j))for j in range(5)]
 lead=[j for j,v in enumerate(truth)if v==max(truth)]
 assert all(z['winners']==lead for z in result.values())
 for u in Q:
  h=u['key'];assert u['lo']==0 and len(bits[h])==len(P[h])==u['hi'] and sum(bits[h])==answers[h][0]
 if old is not None:assert truth==old['true_scores']and min(z['calls']for z in result.values())>=old['posthoc_optimum']
 return dict(n=len(rows),records=len(Q),true_scores=truth,winners=lead,policy=result)
def run():
 for line in Path('freeze.sha256').read_text().splitlines():
  d,f=line.split('  ');assert sha(Path(f).read_bytes())==d
 def load(path):return json.loads(Path(path).read_bytes())
 R=load('anchor/mask.json');P=load('position.json');bits=load('bits.json');answers=load('anchor/answers.json');old=load('anchor/results.json')
 assert len(R)==263 and len(answers)==len(P)==len(bits)==706
 prior=set('django-16408 matplotlib-22835 matplotlib-23562 pytest-5413 sympy-13647 sympy-16988 matplotlib-23563 sympy-23117 sympy-14396 django-14534 sympy-22005 sympy-24909'.split())
 scopes=dict(all=R,audit=[r for r in R if r['audit']],transfer=[r for r in R if r['transfer']],stricter=[r for r in R if r['iid'].split('__')[-1]not in prior])
 scopes.update({'drop_'+x:[r for r in R if r['repo']!=x]for x in sorted(set(r['repo']for r in R))})
 assert len(scopes)==16
 result={}
 print('order',KINDS,flush=True)
 for k,S in scopes.items():
  z=solve(S,P,answers,bits,old.get(k));result[k]=z
  print(k,[(t['calls'],t['tokens'])if k=='all'else t['calls']for t in z['policy'].values()],flush=True)
 seal('results.json',(dump(result)+'\n').encode())
 print(sha(Path('results.json').read_bytes()))
if __name__=='__main__':run()
