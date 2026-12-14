from base import *
def admitted(t):return any(t[2][i]for i in [0,4,8])
def compact():
 R=rows('raw.jsonl')
 for z in R:
  C=z['members'];z['stats']=[len(C),int(z.get('external',False)),int(z.get('reachable',False))]
  if not any(map(admitted,C)):z['members']=[]
 seal('inputs.jsonl',''.join(dump(z)+'\n'for z in R))
def predict(r):
 p=r['prev'];C=r['members'];n=len(r['pos'])
 def rank(t,mode):
  j,W,valid,lex,f=t
  compare={'full':(0,4,8),'minus':range(9),'permuted':(1,5,6)}
  if mode in compare:
   def score(k):
    a,b=W[k//3][0],W[k%3][1]
    return (valid[k],min(a,b),a+b)
   return max(score(k)for k in compare[mode])+(lex,-f)
  if mode=='when':return max(a for a,b in W),lex,-f
  if mode=='effect':return max(b for a,b in W),lex,-f
  if mode=='lex':return lex,-f
  if mode=='rank':return -f,lex
  return -j,
 arms={k:p for k in ['full','minus','permuted','when','effect','lex','rank','library']};arms['T14']=p
 if C:
  assert p is None
  for k in arms:
   if k!='T14':arms[k]=n+max(C,key=lambda t:rank(t,k))[0]
 z=act(r,arms);z['eligible']=[n+t[0]for t in C if admitted(t)]
 if C:assert arms['full']in z['eligible']
 z['pool']=[n+t[0]for t in C]
 return z
def run():
 Z=[predict(v)for v in rows('inputs.jsonl')]
 f=[z for z in Z if z['picks']['full']!=z['picks']['minus']]
 print('activated',sum(bool(z['eligible'])for z in Z),'direct forks',len(f),len({z['repo']for z in f}))
 seal('prediction.jsonl',''.join(dump(z)+'\n'for z in Z))
 seal('freeze.json',dump({k:sha(k)for k in ['PLAN.md','observe.py','base.py','metadata.json','project.py','replay.py','inputs.jsonl','prediction.jsonl']})+'\n')
 print('sealed',sha('prediction.jsonl'))
if __name__=='__main__':compact();run()
