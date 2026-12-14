"""Post-hoc identity overlap. Not a terminal score."""
from select_votes import *
def overlap(intake,t22b):
 R=load();Y=parse(t22b/'projection.b64','cdf0ab545342dd77022a7271910f85d7000645cc8ffbdf34f14b1eac127162c0')
 ref=(intake/'reference.jsonl').read_bytes();outcomes=(intake/'score_only.jsonl').read_bytes()
 assert h(ref)=='2bc0e910813ca835160e89cf9aa8849f82ee7c0c2dd80d852ca8cda6d928ce23'
 assert h(outcomes)=='5c2ad095f14184a7ff7b395ff79ee8ba48e24d2aa0512668ebab923fb1470b7c'
 B={r['iid']:r for r in map(json.loads,ref.splitlines())};G={r['iid']:set(r['targets'])for r in map(json.loads,outcomes.splitlines())};result={}
 for k in ['AC.other_default','AA.full','AC.prior_top']:
  c=Counter()
  for r in R:
   i=r['iid'];D=B[i]['base'];T={r['allids'][j]for j in r['core']};g=G[i]
   ids,p,a=Y['issues'][i];A=D.copy()
   for j,t in p[a[Y['names'].index(k)]][2]:A[j]=ids[t]
   A=set(A);D=set(D);add=(A-D)&g;lost=(D-A)&g
   c.update(candidate=len(A&g),D=len(D&g),T21=len(T&g),union=len((T|A)&g),both=len(T&A&g),outside=len(T-A),outrows=bool(T-A),Dremoved=len((T&D)-A),Dadded=len((T&A)-D),removedGold=len((T&g)-A),newGold=len((A-T)&g),add=len(add),lost=len(lost),already=len(T&add),priorUncoverable=len((T&g)-D))
  result[k]=c
 seal('overlap.json',(js(result)+'\n').encode())
 print(result['AC.other_default'])
if __name__=='__main__':
 import sys
 overlap(Path(sys.argv[1]),Path(sys.argv[2]))
