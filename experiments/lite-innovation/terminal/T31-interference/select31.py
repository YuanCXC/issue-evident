"""Select complete archived prompts in isolated leave-repository-out folds."""
import os
for k in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS'):os.environ[k]='1'
import numpy as np
from data import *
ARMS=('full','direct','generic','mismatch','equal_direct','lexical','shortest','D','W11','W11_simple','M200','M205','M208')
def design(r,q):
 a,b,u,field,rel=q
 n=len(r['disp']);assert len(rel)==n-1
 js=np.array([j for j in range(n)if j!=u],int)
 w=np.array([r['tables'][a][2][j][0]for j in js])
 assert all(r['tables'][a][2][j]==r['tables'][b][2][j]for j in js)
 d=np.array(r['disp'],int);proximity=np.stack([np.ones(n-1),1/(1+np.abs(js-u)),1/(1+np.abs(d[js]-d[u])),w],axis=1)
 harms=np.array([field+x for x in rel],float)
 X=(harms[:,:,None]*proximity[:,None,:]).reshape((n-1,-1))
 return js,w,X
def train(data,primary,root):
 # Deliberately never opens the held-out repository, and never opens any audit records.
 allowed=sorted(set(r['repo']for r in data)-{primary});labels={}
 for name in allowed:
  assert re.fullmatch(r'[A-Za-z0-9_-]+',name)
  m=get(Path(root)/(name+'.json'))
  assert set(m)=={r['id']for r in data if r['repo']==name and r['dev']}
  labels.update(m)
 counts=np.zeros((8,2),int);X=[];y=[];n=0
 for r in data:
  if r['repo']==primary or not r['dev']:continue
  n+=1
  a=labels[r['id']];assert set(a)==set(t[0]for t in r['tables'])
  chosen=[]
  for h,t,cards in r['tables']:
   z=a[h];assert z.bit_count()==10 and z>>len(cards)==0
   selected=[(z>>j)&1 for j in range(len(cards))]
   chosen.append(np.array(selected,int))
   for (_,_,group),bit in zip(cards,selected):counts[group,bit]+=1
  for q in r['pairs']:
   js,w,F=design(r,q);k,l=q[:2];scale=len(r['pairs'])**-.5
   X.extend(F*scale);y.extend((chosen[k][js]-chosen[l][js])*scale)
 def ridge(f):
  return np.linalg.solve(f.T@f+np.eye(f.shape[1]),f.T@np.array(y))
 A=np.array(X);p=(1+counts[:,1])/(2+counts.sum(axis=1))
 assert A.shape[1]==44 and len(labels)==n
 return (p,ridge(A),ridge(A[:,:24])),dict(train_issues=n,trained_cards=len(y))
def score(r,model):
 p,beta,base=model;old=r['alias'][3]
 matches=[q for q in r['pairs'] if old in q[:2]]
 assert len(matches)<=1
 if not matches:return None
 q=matches[0];a,b,u=q[:3];h=a+b-old;sign=1 if h==a else -1
 cols=r['tables'];j,w,A=design(r,q)
 def val(k):
  z=cols[k][2][u]
  return z[0]*p[z[2]]
 direct=val(h)-val(old)
 y=sign*(A@beta);z=sign*(A[:,:24]@base)
 shift=1+int(sha('T31-wrong:'+r['id']),16)%(len(w)-1)
 ans=dict(full=direct+w@y,direct=direct,generic=direct+w@z,mismatch=direct+np.roll(w,shift)@y,lexical=cols[h][2][u][1]-cols[old][2][u][1],shortest=cols[old][1]-cols[h][1])
 return dict(alt=h,slot=u,score={k:round(float(x),10)for k,x in ans.items()},common=np.round(y,10).tolist(),generic=np.round(z,10).tolist())
def plan(r,pred,limited):
 D=r['alias'][3];opt={k:D for k in ARMS}
 if not pred or limited and pred['score']['shortest']<0:return [False,opt]
 h=pred['alt'];s=pred['score']
 for k in ('full','direct','generic','lexical','shortest'):
  if s[k]>0:opt[k]=h
 gate,pair,one,no_file,no_link,consensus=r['w']
 for k,v in [('W11',3 if gate else 0 if pair else 2 if one else 1),('W11_simple',3 if gate else 0 if consensus else 2),('M200',0),('M205',1),('M208',2)]:
  if r['alias'][v]==h:opt[k]=h
 return [True,opt]
def select(R,repo,root):
 model,log=train(R,repo,root)
 test=[r for r in R if r['repo']==repo];pred={r['id']:score(r,model)for r in test}
 result=dict(log=log,pred=pred)
 for name,limited in [('budget',True),('same_calls',False)]:
  v={r['id']:plan(r,pred[r['id']],limited)for r in test}
  live=[r['id']for r in test if v[r['id']][0]]
  qty=sum(v[i][1]['full']==pred[i]['alt']for i in live)
  for k,s in [('mismatch','mismatch'),('equal_direct','direct')]:
   ids=sorted(live,key=lambda i:(-pred[i]['score'][s],sha('T31-quota:'+i)))
   for i in ids[:qty]:v[i][1][k]=pred[i]['alt']
   assert sum(v[i][1][k]==pred[i]['alt']for i in live)==qty
  result[name]=v
 return result
def fold(repo,root,path):
 verify('freeze.sha256');R=get('candidate.b64')
 assert repo in {r['repo']for r in R}
 z=select(R,repo,root)
 store(str(path/(repo+'.json')),z)
def main(root,out):
 import subprocess,sys
 R=get('candidate.b64')
 assert len(R)==263 and sum(r['dev']for r in R)==177
 allrepos=sorted(set(r['repo']for r in R));assert len(allrepos)==12
 if not out.exists():out.mkdir()
 for name in allrepos:
  subprocess.run([sys.executable,'-B','select31.py',str(root),str(out),name],check=True)
 seal('sealed.sha256',''.join(sha((out/(s+'.json')).read_bytes())+'  '+str(out/(s+'.json'))+'\n'for s in allrepos).encode())
 for cond in ('budget','same_calls'):
  x={i:t for name in allrepos for i,t in get(out/(name+'.json'))[cond].items()}
  print(cond,'eligible',sum(r[0]for r in x.values()),'actual switches',{k:sum(v[1][k]!=v[1]['D']for v in x.values())for k in ARMS})
if __name__=='__main__':
 import sys
 if len(sys.argv)==4:fold(sys.argv[3],Path(sys.argv[1]),Path(sys.argv[2]))
 else:main(Path(sys.argv[1]),Path(sys.argv[2]))
